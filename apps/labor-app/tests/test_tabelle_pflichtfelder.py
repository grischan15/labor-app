"""Table path, mandatory fields: tap checks in "Labor anlernen" step 4, a birth date deviation confirmed while tapping,
"Ist rot" at an unclear colour, the sample date typed on the report page, help section. Synthetic data only."""
import json
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import SYNTH_DIR, TEST_HOSTS
from labor_app import db
from labor_app.pipeline import assistent
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.funde import FARBE, PROBENDATUM, ZUORDNUNG, Fund
from labor_app.pipeline.tabelle import (AUFFAELLIG, FARBE_UNKLAR_MELDUNG, AUSGABE_ROLLEN, Zeile, Zelle,
                                        farbe_beantwortet, flag_von, probendatum_von_hand, von_hand_behalten)
from labor_app.web.app import create_app
from test_assistent import einteilung_e

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))
WEB = Path(__file__).parent.parent / "src" / "labor_app" / "web"
GEB = {"seite": 0, "x": 0.26, "y": 0.144}  # birth date of labor_e (synthetic)
PROBE = {"seite": 0, "x": 0.73, "y": 0.127}  # sample date of labor_e


# --- pure helpers -------------------------------------------------------------------------------------------------

def seiten(*texte):
    boxen = [Box(0, 0.1, 0.1 + 0.05 * i, 0.5, 0.13 + 0.05 * i, t) for i, t in enumerate(texte)]
    return [Seite(0, boxen, "s.png", "text")]


def punkt(i):
    return {"seite": 0, "x": 0.3, "y": 0.115 + 0.05 * i}


def test_feld_pruefen_kein_datum():
    s = seiten("Hämatologie")
    r = assistent.feld_pruefen(s, "probendatum", punkt(0), date(1990, 2, 1))
    assert r["datum"] is None and [p["art"] for p in r["pruefungen"]] == ["kein_datum"]
    p = r["pruefungen"][0]
    assert p["was_passiert"] and p["warum"] and p["aktionen"]


def test_feld_pruefen_geburtsdatum_passt_und_weicht_ab():
    s = seiten("geb.: 01.02.1990")
    assert assistent.feld_pruefen(s, "geburtsdatum", punkt(0), date(1990, 2, 1))["pruefungen"] == []
    r = assistent.feld_pruefen(s, "geburtsdatum", punkt(0), date(1990, 2, 2))
    p, = r["pruefungen"]
    assert p["art"] == "geburtsdatum_abweichend" and p["stufe"] == "stopp"
    assert [a["art"] for a in p["aktionen"]] == ["bericht_entfernen", "anderes_feld", "labor_vertippt"]
    # server texts carry no values: the page puts the dates in
    assert not re.search(r"\d", p["titel"] + p["was_passiert"] + p["warum"])
    assert r["datum"] == "01.02.1990"


def test_feld_pruefen_geburtsdatum_als_probendatum():
    s = seiten("Entnahme: 01.02.1990")
    for rolle in ("probendatum", "befunddatum"):
        p, = assistent.feld_pruefen(s, rolle, punkt(0), date(1990, 2, 1))["pruefungen"]
        assert p["art"] == f"{rolle}_wie_geburtsdatum"
    assert assistent.feld_pruefen(s, "probendatum", punkt(0), date(1991, 2, 1))["pruefungen"] == []
    with pytest.raises(ValueError):
        assistent.feld_pruefen(s, "name", punkt(0), None)


def test_anlernen_bestaetigt_nur_fuer_genau_dieses_datum():
    s = seiten("geb.: 01.02.1990", "geb.: 03.04.1991")
    e = {"felder": {"geburtsdatum": punkt(0)}, "felder_geprueft": {"geburtsdatum": "abweichung"}}
    kunde = date(1980, 1, 1)
    assert assistent.anlernen_bestaetigt(s, e, "01.02.1990", kunde)
    assert not assistent.anlernen_bestaetigt(s, e, "03.04.1991", kunde)  # the template reads another date
    assert not assistent.anlernen_bestaetigt(s, e, "01.02.1990", date(1990, 2, 1))  # no deviation at all
    assert not assistent.anlernen_bestaetigt(s, {**e, "felder_geprueft": {}}, "01.02.1990", kunde)
    assert not assistent.anlernen_bestaetigt(s, {**e, "felder_geprueft": ["geburtsdatum"]}, "01.02.1990", kunde)


def zeile(flag="", farben=("unklar",)):
    texte = dict(zip(AUSGABE_ROLLEN, ("Ferritin", "25", "ng/ml", "10 - 20", flag, "")))
    zellen = {r: Zelle(t) for r, t in texte.items()}
    zellen["wert"].boxen = [Box(0, 0.4, 0.1, 0.45, 0.12, "25", farbe=f) for f in farben]
    return Zeile("ergebnis", zellen, 0)


def test_ist_rot_markierung_nur_in_der_ausgabe():
    z = zeile(flag=AUFFAELLIG)
    assert flag_von(z, True) == AUFFAELLIG
    assert flag_von(z) == ""  # the checks compare lab markers only: no "unreadable marker" for this word
    funde = []
    assert flag_von(zeile(), True, funde, 0) == "" and funde[0].meldung == FARBE_UNKLAR_MELDUNG


def test_farbe_beantwortet_laesst_nur_offene_farbfragen():
    f = Fund(FARBE, FARBE_UNKLAR_MELDUNG, zeile=0, rolle="wert")
    andere = Fund(PROBENDATUM, "m")
    assert farbe_beantwortet([f, andere], [zeile()]) == [f, andere]
    assert farbe_beantwortet([f, andere], [zeile(flag=AUFFAELLIG)]) == [andere]
    assert farbe_beantwortet([Fund(FARBE, "m", zeile=5)], [zeile()])  # row gone: the question stays


def test_probendatum_von_hand_prueft():
    heute = date(2026, 11, 18)
    assert probendatum_von_hand(" 3.2.2026 ", date(1990, 2, 1), heute) == "03.02.2026"
    for text, teil in (("2026-02-03", "TT.MM.JJJJ"), ("31.02.2026", "gibt es nicht"), ("01.01.2027", "Zukunft"),
                       ("01.02.1990", "Geburtsdatum"), ("", "TT.MM.JJJJ")):
        with pytest.raises(ValueError, match=teil):
            probendatum_von_hand(text, date(1990, 2, 1), heute)


def test_von_hand_behalten():
    alt = {"probendatum_von_hand": "03.02.2026", "bestaetigt_beim_anlernen": {"a": "x", "b": "x"}}
    neu = {"felder": {"probendatum": None}, "bestaetigt": ["a"]}
    von_hand_behalten(alt, neu)
    assert neu["felder"]["probendatum"] == "03.02.2026" and neu["bestaetigt_beim_anlernen"] == {"a": "x"}
    gelesen = {"felder": {"probendatum": "05.10.2026"}, "bestaetigt": []}
    von_hand_behalten(alt, gelesen)  # the template reads a date again: that one wins
    assert gelesen["felder"]["probendatum"] == "05.10.2026" and "bestaetigt_beim_anlernen" not in gelesen


# --- routes -------------------------------------------------------------------------------------------------------

@pytest.fixture
def client(pfade):
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def importieren(client, **kunde):
    r = client.post("/kunden", data={**WAHR["labor_e"]["kunde"], **kunde}, follow_redirects=False)
    assert r.status_code == 303
    r = client.post(f"{r.headers['location']}/dokumente", files={"datei": (
        "labor_e.pdf", (SYNTH_DIR / "labor_e.pdf").read_bytes(), "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"], r.headers["location"].rsplit("/", 1)[1]


def api(doc):
    return doc.replace("/dokumente/", "/api/dokumente/") + "/assistent"


def roh(pfade, did):
    return json.loads((pfade.dokumente / did / "zustand.json").read_text(encoding="utf-8"))


def roh_schreiben(client, did, aendern):
    pfade = client.app.state.pfade
    r = roh(pfade, did)
    aendern(r)
    v._roh_speichern(pfade, did, r)
    conn = db.verbinden(pfade.db)
    try:
        v._neu_pruefen(pfade, conn, did)
    finally:
        conn.close()


def funde(pfade, did):
    return [Fund.from_dict(f) for f in roh(pfade, did)["funde"]]


def vorschau(pfade, did):
    conn = db.verbinden(pfade.db)
    try:
        return v.vorschau(pfade, conn, did)
    finally:
        conn.close()


def test_feld_pruefen_route(client):
    doc, _ = importieren(client, geburtsdatum="1985-09-12")
    r = client.post(f"{api(doc)}/feld-pruefen", json={"rolle": "probendatum", "punkt": PROBE})
    assert r.status_code == 200 and r.json()["pruefungen"] == [] and "kunde" not in r.json()
    r = client.post(f"{api(doc)}/feld-pruefen", json={"rolle": "geburtsdatum", "punkt": GEB}).json()
    assert r["pruefungen"][0]["art"] == "geburtsdatum_abweichend"
    assert r["kunde"]["geburtsdatum"] == "12.09.1985" and r["kunden_id"]
    for kaputt in ({"rolle": "geburtsdatum"}, {"rolle": "x", "punkt": GEB}, {"rolle": "geburtsdatum", "punkt": {"seite": "0"}},
                   {"rolle": "geburtsdatum", "punkt": {"seite": 0, "x": True, "y": 0.1}}):
        assert client.post(f"{api(doc)}/feld-pruefen", json=kaputt).status_code == 400


def test_abweichung_beim_anlernen_bestaetigt_fragt_die_pruefseite_nicht_noch_einmal(client, pfade):
    doc, did = importieren(client, geburtsdatum="1985-09-12")
    e = einteilung_e(felder={"probendatum": PROBE, "geburtsdatum": GEB}, felder_geprueft={"geburtsdatum": "abweichung"})
    # the wizard preview already shows it as settled
    assert client.post(f"{api(doc)}/pruefen", json={"einteilung": e}).status_code == 200
    assert 'data-schluessel="zuordnung|' not in client.get(f"{doc}/anlernen/vorschau").text
    assert client.post(f"{api(doc)}/speichern", json={"einteilung": e, "einmalig": False}).status_code == 200
    z = roh(pfade, did)
    zuordnung = [f for f in funde(pfade, did) if f.art == ZUORDNUNG]
    assert zuordnung and all(f.status == "bestaetigt" for f in zuordnung)
    assert list(z["bestaetigt_beim_anlernen"].values()) == ["geburtsdatum_abweichung"]
    protokoll = (pfade.dokumente / did / v.PROTOKOLL).read_text(encoding="utf-8")
    assert "beim Anlernen bestaetigt" in protokoll and "1985" not in protokoll
    seite = client.get(doc).text
    assert "beim Antippen im Assistenten bestätigt" in seite
    # applied again (e.g. after "Ist kein Messwert"): the confirmation and its note stay
    conn = db.verbinden(pfade.db)
    try:
        v.auswerten(pfade, conn, did)
    finally:
        conn.close()
    assert all(f.status == "bestaetigt" for f in funde(pfade, did) if f.art == ZUORDNUNG)
    assert roh(pfade, did)["bestaetigt_beim_anlernen"]


def test_ohne_bestaetigung_bleibt_die_abweichung_offen(client, pfade):
    doc, did = importieren(client, geburtsdatum="1985-09-12")
    for geprueft in (None, {"geburtsdatum": "ja"}):
        e = einteilung_e(felder={"probendatum": PROBE, "geburtsdatum": GEB}, felder_geprueft=geprueft)
        assert client.post(f"{api(doc)}/speichern", json={"einteilung": e, "einmalig": True}).status_code == 200
        assert any(f.art == ZUORDNUNG and f.status == "offen" for f in funde(pfade, did))
        assert "bestaetigt_beim_anlernen" not in roh(pfade, did)


def test_bestaetigung_gilt_nicht_fuer_den_richtigen_kunden(client, pfade):
    doc, did = importieren(client)  # birth date matches: nothing to confirm, nothing noted
    e = einteilung_e(felder={"probendatum": PROBE, "geburtsdatum": GEB}, felder_geprueft={"geburtsdatum": "abweichung"})
    assert client.post(f"{api(doc)}/speichern", json={"einteilung": e, "einmalig": True}).status_code == 200
    assert not [f for f in funde(pfade, did) if f.art == ZUORDNUNG]
    assert "bestaetigt_beim_anlernen" not in roh(pfade, did)


def test_probendatum_von_hand_auf_der_pruefseite(client, pfade):
    doc, did = importieren(client)
    assert client.post(f"{api(doc)}/speichern", json={"einteilung": einteilung_e(), "einmalig": True}).status_code == 200
    roh_schreiben(client, did, lambda r: r["felder"].update(probendatum=""))
    assert any(f.art == PROBENDATUM and f.status == "offen" for f in funde(pfade, did))
    seite = client.get(doc).text
    assert f'action="/dokumente/{did}/probendatum"' in seite and 'placeholder="TT.MM.JJJJ"' in seite
    assert "Claude ordnet die Werte nach dem Datum der Probe." in seite
    r = client.post(f"{doc}/probendatum", data={"datum": "31.02.2025"})
    assert r.status_code == 200 and "Dieses Datum gibt es nicht" in r.text
    r = client.post(f"{doc}/probendatum", data={"datum": "21.09.1985"})  # the customer's birth date
    assert "nicht das Probendatum" in r.text
    assert any(f.art == PROBENDATUM and f.status == "offen" for f in funde(pfade, did))
    assert client.post(f"{doc}/probendatum", data={"datum": "3.2.2025"}).status_code == 200
    assert not [f for f in funde(pfade, did) if f.art == PROBENDATUM]
    z = roh(pfade, did)
    assert z["felder"]["probendatum"] == z["probendatum_von_hand"] == "03.02.2025"
    conn = db.verbinden(pfade.db)
    try:
        assert db.dokument_laden(conn, did).probendatum == "2025-02-03"
    finally:
        conn.close()
    assert "Probendatum: 2025-02-03" in vorschau(pfade, did)


def test_ist_rot_markiert_den_wert_auffaellig(client, pfade):
    doc, did = importieren(client)
    assert client.post(f"{api(doc)}/speichern", json={"einteilung": einteilung_e(), "einmalig": True}).status_code == 200
    z = roh(pfade, did)
    i = next(k for k, x in enumerate(z["zeilen"]) if x["art"] == "ergebnis" and not Zeile.from_dict(x).zellen["flag"].text
             and flag_von(Zeile.from_dict(x), True) == "")
    name = Zeile.from_dict(z["zeilen"][i]).zellen["parameter"].text
    j = next(k for k, x in enumerate(z["zeilen"]) if x["art"] == "ergebnis" and k != i)
    roh_schreiben(client, did, lambda r: r["bereichs_funde"].append(
        Fund(FARBE, FARBE_UNKLAR_MELDUNG, zeile=i, rolle="wert").to_dict()))
    seite = client.get(doc).text
    assert f'action="/dokumente/{did}/zeilen/{i}/ist-rot"' in seite and ">Ist rot</button>" in seite
    assert "Claude wertet „auffällig“ als Hinweis" in seite
    vorher = roh(pfade, did)["zeilen"][j]
    r = client.post(f"{doc}/zeilen/{j}/ist-rot")  # no colour question in that row
    assert "keine offene Frage" in r.text and roh(pfade, did)["zeilen"][j] == vorher
    assert client.post(f"{doc}/zeilen/{i}/ist-rot").status_code == 200
    assert not [f for f in funde(pfade, did) if f.art == FARBE]
    zeile_md = next(l for l in vorschau(pfade, did).splitlines() if name in l)
    assert f"| {AUFFAELLIG} |" in zeile_md
    assert "ist rot" in (pfade.dokumente / did / v.PROTOKOLL).read_text(encoding="utf-8")


def test_hilfe_abschnitt_pflichtfelder():
    text = (WEB / "templates" / "hilfe" / "tabelle-oder-pdf.html").read_text(encoding="utf-8")
    assert "Name, Geburtsdatum, Probendatum fehlen oder sind anders" in text
    teil = text.split("Name, Geburtsdatum, Probendatum fehlen oder sind anders")[1].split("<h3>Akzeptieren")[0]
    for t in ("Was du tust", "Warum", "Was passiert", "„Dieses Labor druckt keinen Namen“",
              "„Dieses Labor druckt kein Geburtsdatum“", "„Kein Probendatum im Bericht“",
              "„Falscher Kunde – Bericht hier entfernen“", "„Richtiger Kunde – so bestätigen“", "„TT.MM.JJJJ“",
              "„Übernehmen“", "„Ist rot“", "„Passt so“", "beiden Assistenten"):
        assert t in teil, t
    for nachbar in ("Linie je Seite", "Zwei Fragen nach jedem Kasten", "<h3>Akzeptieren"):
        assert nachbar in text, nachbar
    assert "Für welche Seiten ein Kasten gilt" not in text  # replaced by the box questions
