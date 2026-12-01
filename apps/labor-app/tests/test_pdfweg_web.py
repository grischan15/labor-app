"""PDF path routes: wizard, check page, release, both ways for one report (synthetic `labor_f` only)."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from conftest import SYNTH_DIR, TEST_HOSTS
from helfer import wie_anwenderin_pruefen
from labor_app import db
from labor_app.kunden import claude_ordner
from labor_app.pipeline import schwaerz_assistent as sa
from labor_app.pipeline.extract import seiten_extrahieren
from labor_app.pipeline.schwaerzung import speichern
from labor_app.pipeline.vorlage import Bereich, Feld, Kopfzone, Vorlage
from labor_app.pipeline.vorlage import speichern as tabelle_speichern
from labor_app.web.app import create_app
from test_pdfweg import LABOR, _box, vorlage_f

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))
KUNDE = WAHR["labor_f"]["kunde"]
ZUSTAND_SCHLUESSEL = {"status", "seiten", "funde", "extra", "geaendert", "vorlage", "ausgabe", "risiko",
                      "kunden_id", "freigegeben_am", "muster"}


@pytest.fixture
def lehr(tmp_path):
    return seiten_extrahieren(SYNTH_DIR / "labor_f.pdf", tmp_path / "lehr")


@pytest.fixture
def client(pfade):
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def importieren(client) -> str:
    r = client.post("/kunden", data=KUNDE, follow_redirects=False)
    assert r.status_code == 303
    r = client.post(f"{r.headers['location']}/dokumente", files={"datei": (
        "labor_f.pdf", (SYNTH_DIR / "labor_f.pdf").read_bytes(), "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"]


def api_von(doc: str) -> str:
    return doc.replace("/dokumente/", "/api/dokumente/")


def vorbereitet(client, pfade, lehr, **vorlage) -> str:
    speichern(vorlage_f(lehr, **vorlage), pfade.schwaerz_vorlagen)
    doc = importieren(client)
    r = client.post(f"{doc}/pdf/start", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"{doc}/pdf"
    return doc


def wie_anwenderin_pdf(client, doc: str) -> None:
    api = f"{api_von(doc)}/pdf"
    zustand = client.get(api).json()
    for s in zustand["seiten"]:
        zustand = client.post(f"{api}/angesehen", json={"seite": s["nr"]}).json()
    for f in [f for f in zustand["funde"] if f["status"] == "offen"]:
        assert not f["hart"], f"harter Fund im Test: {f['art']}"
        assert client.post(f"{api}/bestaetigen", json={"schluessel": f["schluessel"]}).status_code == 200


def test_start_ohne_vorlage_zeigt_wahl(client):
    doc = importieren(client)
    r = client.post(f"{doc}/pdf/start", follow_redirects=False)
    # no template: the report page offers "Vorlage anlegen" or "Ohne Vorlage"
    assert r.status_code == 303 and r.headers["location"] == f"{doc}?pdf=keine_vorlage"
    seite = client.get(f"{doc}/schwaerzen")
    assert seite.status_code == 200 and f'data-dokument="{doc.rsplit("/", 1)[1]}"' in seite.text
    assert client.get(f"/dokumente/{'0' * 32}/schwaerzen").status_code == 404
    assert client.get(f"{doc}/pdf", follow_redirects=False).status_code == 303  # nothing to check yet


def test_wizard_vorschau_dann_speichern(client, pfade, lehr):
    doc = importieren(client)
    api = f"{api_von(doc)}/schwaerz-assistent"
    daten = client.get(api).json()
    assert daten["quelle"] == "vorschlag" and daten["freigegeben"] is False and len(daten["seiten"]) == 2
    assert daten["muster"] is False
    verboten = [KUNDE["vorname"], KUNDE["nachname"], "14.03.1979", "14.03.79", "1979-03-14"]
    einteilung = sa.einteilung_aus_vorlage(vorlage_f(lehr), lehr, verboten)
    assert client.post(f"{api}/speichern", json={"einteilung": einteilung}).status_code == 400  # no preview yet
    assert not list(pfade.schwaerz_vorlagen.glob("*.json"))
    r = client.post(f"{api}/vorschau", json={"einteilung": einteilung})
    assert r.status_code == 200, r.text
    assert ZUSTAND_SCHLUESSEL <= set(r.json()) and isinstance(r.json()["hinweise"], list)
    assert not list(pfade.schwaerz_vorlagen.glob("*.json"))  # a preview saves nothing
    andere = {**einteilung, "fuss": 0.5}
    assert client.post(f"{api}/speichern", json={"einteilung": andere}).status_code == 400  # not the previewed layout
    r = client.post(f"{api}/speichern", json={"einteilung": einteilung})
    assert r.status_code == 200 and r.json() == {"weiter": f"{doc}/pdf"}
    assert len(list(pfade.schwaerz_vorlagen.glob("*.json"))) == 1
    assert client.get(api).json()["quelle"] == "schwaerz"
    assert client.post(f"{api}/vorschau", json={"einteilung": 5}).status_code == 400


def test_pdf_zustand_form(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    z = client.get(f"{api_von(doc)}/pdf").json()
    assert set(z) == ZUSTAND_SCHLUESSEL
    assert z["status"] == "pruefen" and z["vorlage"] == LABOR and z["ausgabe"] is None and z["geaendert"] is False
    assert [s["nr"] for s in z["seiten"]] == [0, 1] and not any(s["angesehen"] for s in z["seiten"])
    dok_id = doc.rsplit("/", 1)[1]
    assert z["seiten"][0]["bild"].startswith(f"/dokumente/{dok_id}/geschwaerzt/1.png?h=")
    assert z["seiten"][0]["original"] == f"/dokumente/{dok_id}/seite/0.png"
    bild = client.get(z["seiten"][1]["bild"])
    assert bild.status_code == 200 and bild.headers["content-type"] == "image/png"
    assert client.get(f"{doc}/geschwaerzt/9.png").status_code == 404
    assert client.get(f"{doc}/pdf").status_code == 200 and 'id="pdf"' in client.get(f"{doc}/pdf").text
    assert "pdf_pruefung.js?v=" in client.get(f"{doc}/pdf").text
    # a box of this report -> changed; removing it again -> unchanged
    z = client.post(f"{api_von(doc)}/pdf/kasten", json={"kasten": {"seite": 0, "x0": 0.1, "y0": 0.5, "x1": 0.3, "y1": 0.52}}).json()
    assert len(z["extra"]) == 1 and z["geaendert"] is True and z["status"] == "pruefen"
    z = client.post(f"{api_von(doc)}/pdf/kasten/0/entfernen").json()
    assert z["extra"] == [] and z["geaendert"] is False
    assert client.post(f"{api_von(doc)}/pdf/kasten", json={"kasten": {"seite": 0}}).status_code == 400
    assert client.post(f"{api_von(doc)}/pdf/arzt", json={"an": False}).status_code in (404, 405)  # switch is gone


def test_freigeben_erst_nach_angesehen(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    r = client.post(f"{api_von(doc)}/pdf/freigeben")
    assert r.status_code == 409 and r.json()["fehler"] and set(r.json()["zustand"]) == ZUSTAND_SCHLUESSEL
    wie_anwenderin_pdf(client, doc)
    assert client.get(f"{api_von(doc)}/pdf").json()["status"] == "bereit"
    dok_id = doc.rsplit("/", 1)[1]
    conn = db.verbinden(pfade.db)
    try:
        kunden_id = db.dokument_laden(conn, dok_id).kunden_id
    finally:
        conn.close()
    vorher = client.get(f"{api_von(doc)}/pdf").json()
    assert vorher["kunden_id"] == kunden_id and vorher["freigegeben_am"] is None and vorher["muster"] is False
    r = client.post(f"{api_von(doc)}/pdf/freigeben")
    assert r.status_code == 200
    datei = r.json()["datei"]
    # after the release the page goes to the customer, who shows the done message once
    assert r.json()["weiter"] == f"/kunden/{kunden_id}?freigegeben={dok_id}&weg=pdf"
    assert (claude_ordner(pfade, kunden_id) / "anonym" / datei).is_file() and datei.endswith(".pdf")
    z = client.get(f"{api_von(doc)}/pdf").json()
    assert z["status"] == "freigegeben"
    assert re.fullmatch(r"\d\d\.\d\d\.\d{4}", z["freigegeben_am"])
    assert client.post(f"{api_von(doc)}/pdf/freigeben").status_code == 409  # only once


def test_ausnahme_nur_mit_bestaetigung(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr, patient=False)
    api = f"{api_von(doc)}/pdf"
    z = client.get(api).json()
    harte = [f for f in z["funde"] if f["hart"] and f["status"] == "offen"]
    assert harte and all(f["ausnahme_moeglich"] for f in harte)
    assert any("Geburtsdatum" in f["meldung"] for f in harte)
    for f in harte:
        for body in ({"schluessel": f["schluessel"]}, {"schluessel": f["schluessel"], "bestaetigt": False}):
            r = client.post(f"{api}/ausnahme", json=body)
            assert r.status_code == 400 and r.json()["fehler"][0]["text"] == "Bitte bestätige das Akzeptieren."
        r = client.post(f"{api}/ausnahme", json={"schluessel": f["schluessel"], "bestaetigt": "ja"})
        assert r.status_code == 400  # only a real boolean counts
        assert client.post(f"{api}/bestaetigen", json={"schluessel": f["schluessel"]}).status_code == 400
    assert all(f["status"] == "offen" for f in client.get(api).json()["funde"] if f["hart"])
    for f in harte:  # birth date included
        r = client.post(f"{api}/ausnahme", json={"schluessel": f["schluessel"], "bestaetigt": True})
        assert r.status_code == 200, r.text
        assert next(g for g in r.json()["funde"] if g["schluessel"] == f["schluessel"])["status"] == "ausnahme"


def test_freigabe_schlusspruefung_409_mit_zustand(client, pfade, lehr, monkeypatch):
    from labor_app.pipeline import pdfweg
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/pdf"
    wie_anwenderin_pdf(client, doc)
    assert client.get(api).json()["status"] == "bereit"
    monkeypatch.setattr(pdfweg.leck, "pdf_pruefen", lambda pfad, k: ["Name"])
    r = client.post(f"{api}/freigeben")
    assert r.status_code == 409
    daten = r.json()
    assert isinstance(daten["fehler"], str) and "Nichts wurde geschrieben" in daten["fehler"]
    z = daten["zustand"]
    assert set(z) == ZUSTAND_SCHLUESSEL and z["status"] == "pruefen" and z["ausgabe"] is None
    (fund,) = [f for f in z["funde"] if f["art"] == "schlusspruefung"]
    assert fund["hart"] and fund["status"] == "offen" and fund["seite"] is None and fund["bbox"] is None
    assert KUNDE["nachname"] not in fund["meldung"] and KUNDE["vorname"] not in fund["meldung"]
    assert client.post(f"{api}/ausnahme", json={"schluessel": fund["schluessel"]}).status_code == 400
    r = client.post(f"{api}/ausnahme", json={"schluessel": fund["schluessel"], "bestaetigt": True})
    assert r.status_code == 200 and r.json()["status"] == "bereit" and r.json()["risiko"]["stufe"] == "hoch"
    assert client.post(f"{api}/freigeben").status_code == 409  # risk "hoch": only after the risk window
    r = client.post(f"{api}/freigeben", json={"bestaetigt_risiko": True})
    assert r.status_code == 200 and r.json()["datei"].endswith(".pdf")


def flaechen_von(z: dict) -> list[dict]:
    return [f for s in z["seiten"] for f in s["flaechen"]]


def test_zustand_hat_flaechen(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    z = client.get(f"{api_von(doc)}/pdf").json()
    assert all(isinstance(s["flaechen"], list) and s["flaechen"] for s in z["seiten"])
    assert all(set(f) == {"schluessel", "art", "rechteck", "an", "gesperrt", "verdacht"} for f in flaechen_von(z))
    assert all("flaeche" in f for f in z["funde"])


def test_flaeche_schalten_endpunkt(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/pdf"
    frei = next(f for f in flaechen_von(client.get(api).json()) if not f["gesperrt"] and not f["verdacht"])
    r = client.post(f"{api}/flaeche", json={"schluessel": frei["schluessel"]})
    assert r.status_code == 200, r.text
    assert next(f for f in flaechen_von(r.json()) if f["schluessel"] == frei["schluessel"])["an"] is False
    r = client.post(f"{api}/flaeche", json={"schluessel": frei["schluessel"]})
    assert next(f for f in flaechen_von(r.json()) if f["schluessel"] == frei["schluessel"])["an"] is True
    assert r.json()["geaendert"] is False  # the template stays as it was
    assert client.post(f"{api}/flaeche", json={"schluessel": 5}).status_code == 400
    assert client.post(f"{api}/flaeche", json={}).status_code == 400
    assert client.post(f"{api}/flaeche", json={"schluessel": "9|kasten|9"}).status_code == 400


def sperren(pfade, doc: str, schluessel: str) -> None:
    from labor_app.pipeline import pdfweg
    did = doc.rsplit("/", 1)[1]
    z = pdfweg.zustand(pfade, did)
    for seite in z["kontrolle"]["flaechen"]:
        for e in seite:
            if e["schluessel"] == schluessel:
                e["gesperrt"] = True
    pdfweg._speichern(pfade, did, z)


def test_flaeche_gesperrt_400(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/pdf"
    frei = next(f for f in flaechen_von(client.get(api).json()) if not f["gesperrt"] and not f["verdacht"])
    sperren(pfade, doc, frei["schluessel"])
    r = client.post(f"{api}/flaeche", json={"schluessel": frei["schluessel"]})
    assert r.status_code == 400 and "Bestätige" in r.json()["fehler"][0]["text"]
    assert next(f for f in flaechen_von(client.get(api).json()) if f["schluessel"] == frei["schluessel"])["an"] is True
    assert client.post(f"{api}/flaeche", json={"schluessel": frei["schluessel"], "bestaetigt": 1}).status_code == 400
    r = client.post(f"{api}/flaeche", json={"schluessel": frei["schluessel"], "bestaetigt": True})
    assert r.status_code == 200, r.text
    # the lock was set by hand here (the repaint recomputes it), so check the stored confirmation
    from labor_app.pipeline import pdfweg
    assert pdfweg.zustand(pfade, doc.rsplit("/", 1)[1])["aus_bestaetigt"] == [frei["schluessel"]]


def test_code_auf_gesperrter_flaeche_nur_mit_bestaetigung(client, pfade, lehr):
    from labor_app.pipeline import pdfweg
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/pdf"
    code = next(f for f in flaechen_von(client.get(api).json()) if f["art"] == "code")
    did = doc.rsplit("/", 1)[1]
    z = pdfweg.zustand(pfade, did)
    for seite in z["kontrolle"]["flaechen"]:
        for e in seite:
            if e["schluessel"] == code["schluessel"]:
                e["verdacht"] = e["gesperrt"] = True
    pdfweg._speichern(pfade, did, z)
    r = client.post(f"{api}/code", json={"schluessel": code["schluessel"], "antwort": "kein_code"})
    assert r.status_code == 400 and r.json()["fehler"][0]["text"]
    assert pdfweg.zustand(pfade, did)["code_antwort"] == {}
    r = client.post(f"{api}/code", json={"schluessel": code["schluessel"], "antwort": "kein_code", "bestaetigt": True})
    assert r.status_code == 200, r.text
    assert pdfweg.zustand(pfade, did)["code_antwort"] == {code["schluessel"]: "kein_code"}


def test_code_antwort_endpunkt(client, pfade, lehr):
    from labor_app.pipeline import pdfweg
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/pdf"
    code = next(f for f in flaechen_von(client.get(api).json()) if f["art"] == "code")
    did = doc.rsplit("/", 1)[1]
    z = pdfweg.zustand(pfade, did)
    for seite in z["kontrolle"]["flaechen"]:
        for e in seite:
            if e["schluessel"] == code["schluessel"]:
                e["verdacht"] = True
    pdfweg._speichern(pfade, did, z)
    assert any(f["art"] == "code_verdacht" and f["status"] == "offen" for f in
               client.post(f"{api}/angesehen", json={"seite": 0}).json()["funde"])
    r = client.post(f"{api}/code", json={"schluessel": code["schluessel"], "antwort": "kein_code"})
    assert r.status_code == 200, r.text
    # the repaint reads the real detection again (a sure QR is no suspect), but the answer is stored
    assert pdfweg.zustand(pfade, did)["code_antwort"] == {code["schluessel"]: "kein_code"}


def test_code_antwort_ungueltig_400(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/pdf"
    frei = next(f for f in flaechen_von(client.get(api).json()) if not f["verdacht"])
    for body in ({"schluessel": frei["schluessel"], "antwort": "vielleicht"},
                 {"schluessel": frei["schluessel"], "antwort": "schwaerzen"},  # not a suspected code
                 {"schluessel": 3, "antwort": "schwaerzen"}, {"antwort": "kein_code"},
                 {"schluessel": frei["schluessel"], "antwort": 1}):
        r = client.post(f"{api}/code", json=body)
        assert r.status_code == 400 and r.json()["fehler"][0]["text"], body


def test_nach_freigabe_nicht_schaltbar(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/pdf"
    frei = next(f for f in flaechen_von(client.get(api).json()) if not f["gesperrt"] and not f["verdacht"])
    wie_anwenderin_pdf(client, doc)
    assert client.post(f"{api}/freigeben").status_code == 200
    r = client.post(f"{api}/flaeche", json={"schluessel": frei["schluessel"]})
    assert r.status_code == 400 and r.json()["fehler"][0]["text"]
    r = client.post(f"{api}/code", json={"schluessel": frei["schluessel"], "antwort": "schwaerzen"})
    assert r.status_code == 400
    assert client.get(api).json()["status"] == "freigegeben"


def test_fremder_origin_403(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    for pfad, body in ((f"{api_von(doc)}/pdf/freigeben", None), (f"{api_von(doc)}/pdf/kasten", {"kasten": {}}),
                       (f"{doc}/pdf/start", None), (f"{api_von(doc)}/schwaerz-assistent/vorschau", {"einteilung": {}})):
        r = client.post(pfad, json=body, headers={"Origin": "https://boese.example"})
        assert r.status_code == 403, pfad
    assert client.get(f"{api_von(doc)}/pdf").json()["status"] == "pruefen"


def tabellen_vorlage(lehr) -> Vorlage:
    kopf = _box(lehr[1], "Patient(in)")
    return Vorlage(name="Ampel Tabelle", labor=LABOR, signatur=[LABOR],
                   bereiche=[Bereich("text", "Bericht", "", [], ab_anfang=True, bis_ende=True)],
                   felder=[Feld("probendatum", "Probennahme"), Feld("geburtsdatum", "Geburtsdatum")],
                   seitenkopf_bis=0.21,
                   kopfzonen=[Kopfzone("Patient(in):", kopf.y0, kopf.y1 + 0.03, "folge")])


def test_beide_wege_fuer_einen_bericht(client, pfade, lehr):
    tabelle_speichern(tabellen_vorlage(lehr), pfade.vorlagen)
    speichern(vorlage_f(lehr), pfade.schwaerz_vorlagen)
    doc = importieren(client)
    dok_id = doc.rsplit("/", 1)[1]
    conn = db.verbinden(pfade.db)
    try:
        assert db.dokument_laden(conn, dok_id).vorlage == "Ampel Tabelle"
        wie_anwenderin_pruefen(pfade, conn, dok_id)
        # the table release ends at the customer page (goal 6)
        r = client.post(f"{doc}/freigeben", follow_redirects=False)
        assert r.status_code == 303
        kid = db.dokument_laden(conn, dok_id).kunden_id
        assert r.headers["location"] == f"/kunden/{kid}?freigegeben={dok_id}&weg=tabelle"
        assert client.post(f"{doc}/pdf/start", follow_redirects=False).headers["location"] == f"{doc}/pdf"
        wie_anwenderin_pdf(client, doc)
        assert client.post(f"{api_von(doc)}/pdf/freigeben").status_code == 200
        dok = db.dokument_laden(conn, dok_id)
        anonym = claude_ordner(pfade, dok.kunden_id) / "anonym"
    finally:
        conn.close()
    assert dok.status == "freigegeben"
    assert client.get(f"{api_von(doc)}/pdf").json()["status"] == "freigegeben"
    assert len(list(anonym.glob("*.md"))) == 1 and len(list(anonym.glob("*.pdf"))) == 1


def test_dokumentseite_zeigt_zwei_wege(client, pfade, lehr):
    speichern(vorlage_f(lehr), pfade.schwaerz_vorlagen)
    doc = importieren(client)
    text = client.get(doc).text
    assert "Als Tabelle an Claude" in text and "Als geschwärztes PDF an Claude" in text
    assert "Noch nicht vorbereitet" in text and f"{doc}/pdf/start" in text
    client.post(f"{doc}/pdf/start", follow_redirects=False)
    text = client.get(doc).text
    assert "Bitte prüfen" in text and f'href="{doc}/pdf"' in text
    kunde = client.get(f"/kunden/{kunden_id_von(client)}").text
    assert f'href="{doc}/pdf"' in kunde and "PDF: bitte prüfen" in kunde


def test_dokumentseite_pdf_oben(client, pfade, lehr):
    speichern(vorlage_f(lehr), pfade.schwaerz_vorlagen)
    doc = importieren(client)
    text = client.get(doc).text
    assert text.index("Als geschwärztes PDF an Claude") < text.index("Als Tabelle an Claude")


def kunden_id_von(client) -> str:
    return next(z for z in client.get("/").text.split('href="/kunden/')[1:]).split('"')[0]


def test_vorlagen_seite_zeigt_schwaerz_vorlagen(client, pfade, lehr):
    text = client.get("/vorlagen").text
    assert "Schwärz-Vorlagen" in text and "Noch keine Schwärz-Vorlage" in text
    doc = vorbereitet(client, pfade, lehr)
    text = client.get("/vorlagen").text
    assert LABOR in text and "Im Wizard ändern" in text and f'href="{doc}/schwaerzen"' in text


def test_tabellen_wizard_uebernimmt_aus_schwaerz_vorlage(client, pfade, lehr):
    speichern(vorlage_f(lehr), pfade.schwaerz_vorlagen)
    doc = importieren(client)
    daten = client.get(f"{api_von(doc)}/assistent").json()
    verboten = [KUNDE["vorname"], KUNDE["nachname"], "14.03.1979", "14.03.79", "1979-03-14"]
    erwartet = sa.einteilung_aus_vorlage(vorlage_f(lehr), lehr, verboten)
    e = daten["einteilung"]
    assert daten["aus_vorlage"] is False
    assert e["felder"]["probendatum"] == erwartet["felder"]["probendatum"]
    assert e["felder"]["geburtsdatum"] == erwartet["felder"]["geburtsdatum"]
    assert e["kopf"] == erwartet["kopf"] and e["fuss"] == erwartet["fuss"]
    assert e["erkennungsmerkmal"] == [LABOR] and e["labor"] == LABOR
    assert "streifen" in e and "tabellen" in e  # the table layout stays


def test_wizard_beschriftung_eines_gezogenen_kastens(client, lehr):
    doc = importieren(client)
    api = f"{api_von(doc)}/schwaerz-assistent/beschriftung"
    p0 = lehr[0]
    pat = _box(p0, "Patient(in)")
    rechts = {"seite": 0, "x0": round(pat.x1 + 0.02, 4), "y0": pat.y0, "x1": 0.95, "y1": pat.y1, "seiten": "erste"}
    r = client.post(api, json={"kasten": rechts})
    assert r.status_code == 200 and r.json()["beschriftung"].startswith("Patient(in)")
    # a box with no text left of it or just above it: no label
    leer = {"seite": 1, "x0": 0.02, "y0": 0.985, "x1": 0.06, "y1": 0.995}
    assert client.post(api, json={"kasten": leer}).json() == {"beschriftung": None}
    # the nearest text is the customer's name: no label, never the name
    name = next(b for b in p0.boxes if KUNDE["nachname"] in b.text)
    neben_name = {"seite": 0, "x0": round(name.x1 + 0.005, 4), "y0": name.y0, "x1": min(1.0, name.x1 + 0.2),
                  "y1": name.y1}
    antwort = client.post(api, json={"kasten": neben_name}).json()
    assert antwort == {"beschriftung": None}
    for teil in (KUNDE["vorname"], KUNDE["nachname"]):
        assert teil not in json.dumps(antwort)
    for body in ({"kasten": 5}, {"kasten": [1, 2]}, {"kasten": None}, {}, [1]):
        r = client.post(api, json=body)
        assert r.status_code == 400 and r.json()["fehler"][0]["text"], body
    assert client.post(f"/api/dokumente/{'0' * 32}/schwaerz-assistent/beschriftung",
                       json={"kasten": rechts}).status_code == 404
    r = client.post(api, json={"kasten": rechts}, headers={"Origin": "https://boese.example"})
    assert r.status_code == 403


# ---------------------------------------------------------------- sample reports (goal 8)

def zum_muster(pfade, doc: str) -> str:
    """Turns the (synthetic) customer of `doc` into a sample person; returns the report id."""
    dok_id = doc.rsplit("/", 1)[1]
    conn = db.verbinden(pfade.db)
    try:
        kunden_id = db.dokument_laden(conn, dok_id).kunden_id
        conn.execute("UPDATE kunde SET muster = 1 WHERE kunden_id = ?", (kunden_id,))
        conn.commit()
    finally:
        conn.close()
    return dok_id


def test_get_antworten_tragen_muster(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    assert client.get(f"{api_von(doc)}/schwaerz-assistent").json()["muster"] is False
    assert client.get(f"{api_von(doc)}/pdf").json()["muster"] is False
    zum_muster(pfade, doc)
    assert client.get(f"{api_von(doc)}/schwaerz-assistent").json()["muster"] is True
    z = client.get(f"{api_von(doc)}/pdf").json()
    assert z["muster"] is True and set(z) == ZUSTAND_SCHLUESSEL
    # the check page itself still opens (to look), the release stays refused by the server
    assert client.get(f"{doc}/pdf").status_code == 200
    wie_anwenderin_pdf(client, doc)
    r = client.post(f"{api_von(doc)}/pdf/freigeben")
    assert r.status_code == 409 and "Musterbericht" in r.json()["fehler"] and "weiter" not in r.json()
    assert not list(pfade.claude_arbeit.rglob("*.pdf"))


def test_muster_speichern_fuehrt_zum_anlernen(client, pfade, lehr):
    doc = importieren(client)
    dok_id = zum_muster(pfade, doc)
    api = f"{api_von(doc)}/schwaerz-assistent"
    verboten = [KUNDE["vorname"], KUNDE["nachname"], "14.03.1979", "14.03.79", "1979-03-14"]
    einteilung = sa.einteilung_aus_vorlage(vorlage_f(lehr), lehr, verboten)
    assert client.post(f"{api}/vorschau", json={"einteilung": einteilung}).status_code == 200
    r = client.post(f"{api}/speichern", json={"einteilung": einteilung})
    assert r.status_code == 200 and r.json() == {"weiter": f"/labore/anlernen/{dok_id}"}
    assert len(list(pfade.schwaerz_vorlagen.glob("*.json"))) == 1


def test_alte_aenderung_route_weg(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    r = client.post(f"{api_von(doc)}/pdf/aenderung", json={"modus": "nur_bericht"})
    assert r.status_code in (404, 405)


def test_kasten_in_vorlage_routen(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/pdf"
    wie_anwenderin_pdf(client, doc)
    kasten = {"seite": 1, "x0": 0.1, "y0": 0.6, "x1": 0.3, "y1": 0.65, "seiten": "folge"}
    r = client.post(f"{api}/kasten/vorlage", json={"kasten": kasten})
    assert r.status_code == 200, r.text
    z = r.json()
    assert z["uebernahme"] == {"status": "pruefen", "neu_ansehen": [1], "umgestellt": False}
    assert ZUSTAND_SCHLUESSEL <= set(z) and z["extra"] == []
    assert [s["angesehen"] for s in z["seiten"]] == [True, False]
    datei = json.loads(next(pfade.schwaerz_vorlagen.glob("*.json")).read_text(encoding="utf-8"))
    assert len(datei["kaesten"]) == 4
    r = client.post(f"{api}/kasten/3/vorlage", json={"kasten": {**kasten, "y0": 0.7, "y1": 0.75}})
    assert r.status_code == 200, r.text
    datei = json.loads(next(pfade.schwaerz_vorlagen.glob("*.json")).read_text(encoding="utf-8"))
    assert len(datei["kaesten"]) == 4 and datei["kaesten"][3]["y0"] == 0.7
    r = client.post(f"{api}/kasten/vorlage", json={"kasten": {**kasten, "seiten": "letzte"}})
    assert r.status_code == 400 and r.json()["fehler"] and set(r.json()["zustand"]) == ZUSTAND_SCHLUESSEL
    assert client.post(f"{api}/kasten/vorlage", json={"kasten": 5}).status_code == 400
    assert client.post(f"{api}/kasten/9/vorlage", json={"kasten": kasten}).status_code == 400


def test_pdf_zustand_frischt_nach_neuer_lesung_auf(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    wie_anwenderin_pdf(client, doc)
    api = f"{api_von(doc)}/pdf"
    assert all(s["angesehen"] for s in client.get(api).json()["seiten"])
    pfad = pfade.dokumente / doc.rsplit("/", 1)[1] / "seiten.json"
    pfad.write_text(json.dumps(json.loads(pfad.read_text(encoding="utf-8")), indent=1), encoding="utf-8")
    z = client.get(api).json()
    assert not any(s["angesehen"] for s in z["seiten"]) and z["status"] == "pruefen"


# --- wizard: lines per page, boxes "only here", mode "Ohne Vorlage" (T7) ----------------------------------------

def _ordner_stand(pfade) -> dict:
    ordner = pfade.schwaerz_vorlagen
    return {str(p.relative_to(ordner)): p.read_bytes() for p in ordner.rglob("*") if p.is_file()} \
        if ordner.exists() else {}


def test_wizard_seite_traegt_leiste_und_modus(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    seite = client.get(f"{doc}/schwaerzen").text
    assert 'data-modus="vorlage"' in seite and 'class="ablauf"' in seite
    assert "Du arbeitest an der Vorlage für" in seite and "Schwärzen anlernen" in seite
    assert client.post(f"{api_von(doc)}/pdf/ohne-vorlage", json={"uebernehmen": True}).status_code == 200
    seite = client.get(f"{doc}/schwaerzen").text
    assert 'data-modus="ohne"' in seite and 'class="ablauf"' in seite
    assert "Was du hier änderst, gilt nur für ihn." in seite and "Ohne Vorlage – nur dieser Bericht" in seite


def test_wizard_liefert_linien_je_seite(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    daten = client.get(f"{api_von(doc)}/schwaerz-assistent").json()
    e = daten["einteilung"]
    assert daten["ohne_vorlage"] is False and daten["quelle"] == "schwaerz"
    assert len(e["kopf_seiten"]) == len(e["fuss_seiten"]) == 2
    assert "kopf" not in e and "fuss" not in e  # one form only: the wizard sends back lines per page


def test_vorschau_und_speichern_behalten_bericht_kasten(client, pfade, lehr):
    doc = importieren(client)
    api = f"{api_von(doc)}/schwaerz-assistent"
    verboten = [KUNDE["vorname"], KUNDE["nachname"], "14.03.1979", "14.03.79", "1979-03-14"]
    einteilung = sa.einteilung_aus_vorlage(vorlage_f(lehr), lehr, verboten)
    for alt in ("kopf", "fuss"):
        einteilung.pop(alt)
    hier = {"seite": 1, "x0": 0.1, "y0": 0.6, "x1": 0.3, "y1": 0.62, "seiten": "folge", "nur_hier": True}
    einteilung["kaesten"] = [*einteilung["kaesten"], hier]
    r = client.post(f"{api}/vorschau", json={"einteilung": einteilung})
    assert r.status_code == 200, r.text
    assert [(k["nur_seite"], k["y0"]) for k in r.json()["extra"]] == [(1, 0.6)]
    r = client.post(f"{api}/speichern", json={"einteilung": einteilung})
    assert r.status_code == 200, r.text
    datei = json.loads(next(pfade.schwaerz_vorlagen.glob("*.json")).read_text(encoding="utf-8"))
    assert len(datei["kaesten"]) == len(vorlage_f(lehr).kaesten)  # the box "only here" never reaches the template
    assert [k["nur_seite"] for k in client.get(f"{api_von(doc)}/pdf").json()["extra"]] == [1]


def test_beschriftung_angetippt(client, pfade, lehr):
    doc = importieren(client)
    api = f"{api_von(doc)}/schwaerz-assistent/beschriftung"
    kasten = {"seite": 0, "x0": 0.5, "y0": 0.5, "x1": 0.6, "y1": 0.52, "seiten": "erste"}
    r = client.post(api, json={"kasten": {**kasten, "anker_punkt": {"seite": 0, "x": 0.999, "y": 0.999}}})
    assert r.status_code == 400 and r.json()["fehler"][0]["schritt"] == 2  # no line there: a reason, never quiet
    verboten = [KUNDE["vorname"], KUNDE["nachname"], "14.03.1979", "14.03.79", "1979-03-14"]
    for b in lehr[0].boxes:
        d = {**kasten, "anker_punkt": {"seite": 0, "x": b.x0 + 0.001, "y": (b.y0 + b.y1) / 2}}
        try:
            erwartet = sa.kasten_lesen(lehr, d, verboten).anker
        except sa.EinteilungUngueltig:
            continue
        r = client.post(api, json={"kasten": d})
        assert r.status_code == 200 and r.json() == {"beschriftung": erwartet}
        assert not any(c.isdigit() for c in erwartet)
        break
    else:
        pytest.fail("no tappable label line in the synthetic report")


def test_einzel_schreibt_keine_vorlage_und_behaelt_bericht_kaesten(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = api_von(doc)
    assert client.post(f"{api}/schwaerz-assistent/einzel", json={"einteilung": {}}).status_code == 400  # with template
    assert client.post(f"{api}/pdf/ohne-vorlage", json={"uebernehmen": True}).status_code == 200
    r = client.post(f"{api}/pdf/kasten", json={"kasten": {"seite": 1, "x0": 0.1, "y0": 0.7, "x1": 0.3, "y1": 0.72}})
    assert r.status_code == 200, r.text
    extra_vorher = r.json()["extra"]
    vorher = _ordner_stand(pfade)
    daten = client.get(f"{api}/schwaerz-assistent").json()
    e = daten["einteilung"]
    assert daten["ohne_vorlage"] is True and daten["quelle"] == "ohne_vorlage"
    assert not {"kopf", "fuss", "labor", "name", "erkennungsmerkmal"} & set(e)
    assert all(k["nur_hier"] for k in e["kaesten"]) and len(e["kaesten"]) == len(extra_vorher)
    assert any(k["seite"] == 1 and k["y0"] == 0.7 for k in e["kaesten"])  # the box drawn on the check page
    # never a template from this report
    assert client.post(f"{api}/schwaerz-assistent/vorschau", json={"einteilung": e}).status_code == 400
    e["felder"] = {**e["felder"], "name": False, "befunddatum": None}
    r = client.post(f"{api}/schwaerz-assistent/einzel", json={"einteilung": e})
    assert r.status_code == 200, r.text
    assert r.json() == {"weiter": f"{doc}/pdf"}
    assert _ordner_stand(pfade) == vorher  # template folder untouched (names and content)
    z = client.get(f"{api}/pdf").json()
    assert z["ohne_vorlage"] is True
    # every report box comes back, never smaller (taken over boxes are rounded outwards)
    assert len(z["extra"]) == len(extra_vorher)
    for alt in extra_vorher:
        assert any(k["nur_seite"] == alt["nur_seite"] and k["x0"] <= alt["x0"] and k["y0"] <= alt["y0"]
                   and k["x1"] >= alt["x1"] and k["y1"] >= alt["y1"] for k in z["extra"]), alt
    kaputt = {**e, "kopf_seiten": [0.1]}  # one page without a line: refused, nothing changed
    assert client.post(f"{api}/schwaerz-assistent/einzel", json={"einteilung": kaputt}).status_code == 400
    assert _ordner_stand(pfade) == vorher


def test_leiste_auf_jeder_seite_des_ablaufs(client, pfade, lehr):
    """The flow rail is the user's guide: every page of a report's flow shows it, never only some."""
    doc = vorbereitet(client, pfade, lehr)
    for url in (doc, f"{doc}/pdf", f"{doc}/schwaerzen", f"{doc}/anlernen", f"{doc}/editor"):
        seite = client.get(url).text
        assert 'class="ablauf"' in seite and "Dieser Bericht" in seite, url
        assert 'class="ablauf-zeile__inhalt"' in seite, url  # rail beside the content, not above it
    pruef = client.get(f"{doc}/pdf").text
    assert "Erkannt: " in pruef and "gilt nur für ihn" in pruef


def test_assistent_liefert_fundstellen_von_name_und_geburtsdatum(client):
    doc = importieren(client)
    daten = client.get(f"{api_von(doc)}/schwaerz-assistent").json()
    arten = {t["art"] for t in daten["treffer"]}
    assert arten == {"Name", "Geburtsdatum"}  # the synthetic report prints both for its customer
    assert all(len(t["bbox"]) == 4 and isinstance(t["seite"], int) for t in daten["treffer"])
