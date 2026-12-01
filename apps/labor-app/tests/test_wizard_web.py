"""Wizard routes: page, assistant data, check/save of a page layout (Einteilung), preview fragment, entry links."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from conftest import SYNTH_DIR, TEST_HOSTS
from labor_app.web.app import create_app
from test_assistent import einteilung_e

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))


@pytest.fixture
def client(pfade):
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))  # no templates: every lab is unknown


def importieren(client, stamm="labor_e"):
    k = WAHR[stamm]["kunde"]
    r = client.post("/kunden", data=k, follow_redirects=False)
    assert r.status_code == 303
    r = client.post(f"{r.headers['location']}/dokumente", files={"datei": (
        f"{stamm}.pdf", (SYNTH_DIR / f"{stamm}.pdf").read_bytes(), "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"]


def api_von(doc):
    return doc.replace("/dokumente/", "/api/dokumente/")


def test_anlernen_seite_200(client):
    doc = importieren(client)
    r = client.get(f"{doc}/anlernen?schritt=3")
    assert r.status_code == 200 and f'data-dokument="{doc.rsplit("/", 1)[1]}"' in r.text and 'data-schritt="3"' in r.text
    assert 'data-schritt="1"' in client.get(f"{doc}/anlernen").text
    assert 'data-schritt="5"' in client.get(f"{doc}/anlernen?schritt=99").text
    assert client.get(f"/dokumente/{'0' * 32}/anlernen").status_code == 404


def test_assistent_liefert_einteilung_und_seiten(client):
    doc = importieren(client)
    daten = client.get(f"{api_von(doc)}/assistent").json()
    assert daten["aus_vorlage"] is False and daten["feinarbeit"] is False and daten["freigegeben"] is False
    assert len(daten["seiten"]) == 5 and daten["seiten"][0]["bild"].endswith("/seite/0.png")
    assert any(b["text"] for b in daten["seiten"][0]["boxen"])
    e = daten["einteilung"]
    assert {s["seite"] for s in e["streifen"]} == set(range(5))
    assert {"kopf", "fuss", "tabellen", "felder", "labor", "name", "erkennungsmerkmal"} <= set(e)
    spalten = client.post(f"{api_von(doc)}/assistent/spalten", json={"einteilung": einteilung_e()})
    assert spalten.status_code == 200 and len(spalten.json()["tabellen"]) == 2
    assert client.post(f"{api_von(doc)}/assistent/spalten", json={"einteilung": 5}).status_code == 400


def zustand_bytes(pfade, doc):
    return (pfade.dokumente / doc.rsplit("/", 1)[1] / "zustand.json").read_bytes()


def status_von(client, doc):
    from labor_app import db
    conn = db.verbinden(client.app.state.pfade.db)
    try:
        d = db.dokument_laden(conn, doc.rsplit("/", 1)[1])
        return d.status, d.vorlage
    finally:
        conn.close()


def test_pruefen_aendert_nichts_und_vorschau_zeigt_vergleich(client, pfade):
    doc = importieren(client)
    vorher, status = zustand_bytes(pfade, doc), status_von(client, doc)
    r = client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": einteilung_e()})
    assert r.status_code == 200 and isinstance(r.json()["hinweise"], list)
    for f in r.json()["funde"]:
        assert {"gruppe", "satz", "knoepfe"} <= set(f)
    assert zustand_bytes(pfade, doc) == vorher and status_von(client, doc) == status  # no write access
    assert not list(pfade.vorlagen.glob("*.json"))  # nothing saved
    vorschau = client.get(f"{doc}/anlernen/vorschau")
    assert vorschau.status_code == 200
    assert "Das bekommt Claude – im Vergleich zum Original" in vorschau.text
    assert "Das geht NICHT an Claude" in vorschau.text
    assert "<html" not in vorschau.text and 'id="freigabe"' not in vorschau.text  # a fragment, no release button
    assert "Fiktivberg" not in vorschau.text.split('<pre class="vorschau">')[1].split("</pre>")[0]
    assert zustand_bytes(pfade, doc) == vorher  # the fragment writes nothing either
    assert client.get(f"{api_von(doc)}/assistent").json()["aus_vorlage"] is False


def test_speichern_schreibt_vorlage_und_leitet_weiter(client, pfade):
    doc = importieren(client)
    r = client.post(f"{api_von(doc)}/assistent/speichern", json={"einteilung": einteilung_e(), "einmalig": False})
    assert r.status_code == 200 and r.json() == {"weiter": doc}
    assert len(list(pfade.vorlagen.glob("*.json"))) == 1
    # a second report of the same lab is recognized on its own
    doc2 = importieren(client)
    assert client.get(doc2).status_code == 200 and "Labor unbekannt" not in client.get(doc2).text
    r = client.post(f"{api_von(doc2)}/assistent/speichern", json={"einteilung": einteilung_e(), "einmalig": True})
    assert r.status_code == 200 and len(list(pfade.vorlagen.glob("*.json"))) == 1


def test_freigegeben_400(client):
    doc = importieren(client)
    api = api_von(doc)
    assert client.post(f"{api}/assistent/speichern", json={"einteilung": einteilung_e()}).status_code == 200
    from labor_app.pipeline import verarbeiten as v
    from labor_app import db
    from helfer import wie_anwenderin_pruefen
    app = client.app
    conn = db.verbinden(app.state.pfade.db)
    try:
        wie_anwenderin_pruefen(app.state.pfade, conn, doc.rsplit("/", 1)[1])
        v.freigeben(app.state.pfade, conn, doc.rsplit("/", 1)[1])
    finally:
        conn.close()
    assert client.get(f"{api}/assistent").json()["freigegeben"] is True
    for pfad in ("pruefen", "speichern"):
        r = client.post(f"{api}/assistent/{pfad}", json={"einteilung": einteilung_e()})
        assert r.status_code == 400
        assert "schon an Claude uebergeben" in r.json()["fehler"][0]["text"]


def test_ungueltige_einteilung_400_mit_schritt(client):
    doc = importieren(client)
    e = einteilung_e(erkennungsmerkmal=["Fiktivberg, Jonas"])
    r = client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": e})
    assert r.status_code == 400
    fehler = r.json()["fehler"]
    assert fehler and all({"schritt", "text"} <= set(f) and 1 <= f["schritt"] <= 5 for f in fehler)
    assert any(f["schritt"] == 5 for f in fehler)
    assert client.post(f"{api_von(doc)}/assistent/speichern", json={"nix": 1}).status_code == 400


KAPUTT = [
    {"kopf": 5}, {"kopf": {"folge_ohne_kopf": 3}}, {"streifen": 7}, {"streifen": [5]},
    {"streifen": [{"etikett": "text", "seite": "x", "y_von": 0, "y_bis": 1}]},
    {"streifen": [{"etikett": "text", "seite": 0, "y_von": None, "y_bis": 1}]},
    {"tabellen": [5]}, {"tabellen": [{"grenzen": "a", "rollen": []}]}, {"felder": {"probendatum": 5}},
    {"felder": [1]}, {"erkennungsmerkmal": "labor"},
]


@pytest.mark.parametrize("einteilung", KAPUTT)
def test_strukturell_kaputte_einteilung_400(client, einteilung):
    doc = importieren(client)
    for pfad in ("pruefen", "speichern"):
        r = client.post(f"{api_von(doc)}/assistent/{pfad}", json={"einteilung": einteilung})
        assert r.status_code == 400
        fehler = r.json()["fehler"]
        assert fehler and all(1 <= f["schritt"] <= 5 and f["text"] for f in fehler)


def test_initialen_sind_verboten(client):
    from labor_app import db
    from labor_app.pipeline import vorschlag
    doc = importieren(client)
    conn = db.verbinden(client.app.state.pfade.db)
    try:
        kunde = db.kunde_laden(conn, db.dokument_laden(conn, doc.rsplit("/", 1)[1]).kunden_id)
    finally:
        conn.close()
    verboten = client.app.state.verbotene_werte(kunde)
    v, n = kunde.vorname.split()[0][0], kunde.nachname.split()[0][0]
    for text in (f"Patient {v}{n}", f"Patient {v}.{n}.", f"Patient {v}. {n}.", f"Patient {n}{v}", f"Patient {v} {n}"):
        assert not vorschlag.anker_ok(text, verboten), text


def test_initialen_mehrteiliger_namen_sind_verboten(client):
    from datetime import date
    from types import SimpleNamespace
    from labor_app.pipeline import vorschlag
    kunde = SimpleNamespace(vorname="Jonas Peter", nachname="Fiktivberg", geburtsdatum=date(1980, 1, 2),
                            kunden_id="K-000000-000")
    verboten = client.app.state.verbotene_werte(kunde)
    for text in ("Patient JF", "Patient J. F.", "Patient J.F.", "Patient FJ", "Patient JPF", "Patient J F"):
        assert not vorschlag.anker_ok(text, verboten), text


def test_dokumentseite_verlinkt_anlernen_statt_editor(client):
    doc = importieren(client)
    seite = client.get(doc).text
    assert f"{doc}/anlernen" in seite and f"{doc}/editor" not in seite
    client.post(f"{api_von(doc)}/assistent/speichern", json={"einteilung": einteilung_e()})
    seite = client.get(doc).text
    assert f"{doc}/anlernen" in seite and f"{doc}/editor" not in seite
    for m in re.findall(r'href="[^"]*anlernen\?schritt=(\d)"', seite):
        assert m in "134"


def test_einteilung_mit_unbekannter_seite_ist_400_nicht_500(client):
    doc = importieren(client)
    e = einteilung_e()
    e["streifen"][0]["seite"] = 99
    assert client.post(f"{api_von(doc)}/assistent/spalten", json={"einteilung": e}).status_code in (200, 400)
    assert client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": e}).status_code in (200, 400)
    e["streifen"][0]["seite"] = -1
    assert client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": e}).status_code == 400
    e["streifen"][0]["seite"] = 0
    e["fuss"] = float("nan")
    roh = '{"einteilung": ' + __import__("json").dumps(e) + "}"  # json.dumps writes NaN
    assert client.post(f"{api_von(doc)}/assistent/pruefen", content=roh,
                       headers={"Content-Type": "application/json"}).status_code in (200, 400)  # NaN line: ignored


def test_tabellen_vorschau_zeigt_erste_zeilen_wie_an_claude(client):
    doc = importieren(client)
    e = einteilung_e()
    e["felder"] = {"probendatum": None, "geburtsdatum": None}  # step 3 comes before the dates
    r = client.post(f"{api_von(doc)}/assistent/tabellen-vorschau", json={"einteilung": e})
    assert r.status_code == 200
    tabellen = r.json()["tabellen"]
    assert [t["tabelle"] for t in tabellen] == list(range(len(e["tabellen"])))
    erste = WAHR["labor_e"]["zeilen"][0]
    assert tabellen[0]["zeilen"][0][:4] == [erste["parameter"], erste["wert"], erste["einheit"], erste["referenz"]]
    assert all(len(t["zeilen"]) <= 5 for t in tabellen)
    assert sum(t["anzahl"] for t in tabellen) == len(WAHR["labor_e"]["zeilen"])
    assert "Fiktivberg" not in r.text


def test_tabellen_vorschau_ohne_wert_spalte_erklaert_warum(client):
    doc = importieren(client)
    e = einteilung_e()
    e["tabellen"][0]["rollen"] = ["parameter" if r == "parameter" else "ignorieren" for r in e["tabellen"][0]["rollen"]]
    t = client.post(f"{api_von(doc)}/assistent/tabellen-vorschau", json={"einteilung": e}).json()["tabellen"][0]
    assert t["zeilen"] == [] and "Wert" in t["hinweis"]
    assert client.post(f"{api_von(doc)}/assistent/tabellen-vorschau", json={"einteilung": 5}).status_code == 400


# --- Phase 2: accepted rules, save questions ------------------------------------------------------------------------

REGEL_ENDE = "bereich|werte_nach_ende|t0"


def einteilung_ende(**aenderungen):
    """labor_e with the first two pages as the only sections: leaves values after the end text (a template check point)."""
    streifen = [{"seite": n, "y_von": 0.0, "y_bis": 1.0, "etikett": "tabellen", "neu": False} for n in (0, 1)]
    return einteilung_e(streifen=streifen, **aenderungen)


def test_offener_vorlagenfund_beim_speichern_ist_400_schritt_5(client, pfade):
    doc = importieren(client)
    funde = client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": einteilung_ende()}).json()["funde"]
    assert [f["regel"] for f in funde if f["status"] == "offen" and f["gruppe"] == "vorlage"] == [REGEL_ENDE]
    r = client.post(f"{api_von(doc)}/assistent/speichern", json={"einteilung": einteilung_ende()})
    assert r.status_code == 400 and r.json()["fehler"][0]["schritt"] == 5
    assert not list(pfade.vorlagen.glob("*.json"))
    # one-off use is allowed: nothing is stored for later reports
    r = client.post(f"{api_von(doc)}/assistent/speichern", json={"einteilung": einteilung_ende(), "einmalig": True})
    assert r.status_code == 200 and not list(pfade.vorlagen.glob("*.json"))


def test_akzeptierte_regel_landet_in_vorlage_und_schaltet_folgebericht_frei(client, pfade):
    doc = importieren(client)
    e = einteilung_ende(akzeptiert=[REGEL_ENDE, "kaputt", "bereich|x|y|z"])
    funde = client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": e}).json()["funde"]
    assert [f["status"] for f in funde if f["regel"] == REGEL_ENDE] == ["bestaetigt"]
    assert client.post(f"{api_von(doc)}/assistent/speichern", json={"einteilung": e}).status_code == 200
    gespeichert = json.loads(next(pfade.vorlagen.glob("*.json")).read_text(encoding="utf-8"))
    assert gespeichert["akzeptiert"] == [REGEL_ENDE]  # malformed keys are dropped
    doc2 = importieren(client)
    zustand = json.loads((pfade.dokumente / doc2.rsplit("/", 1)[1] / "zustand.json").read_text(encoding="utf-8"))
    ende = [f for f in zustand["funde"] if f["regel"] == REGEL_ENDE]
    assert ende and all(f["status"] == "bestaetigt" for f in ende)
    # the wizard hands the accepted keys back
    assert client.get(f"{api_von(doc2)}/assistent").json()["einteilung"]["akzeptiert"] == [REGEL_ENDE]


def vorlagen_namen(pfade):
    return sorted(json.loads(p.read_text(encoding="utf-8"))["name"] for p in pfade.vorlagen.glob("*.json"))


def gespeichert_und_zweiter_bericht(client):
    doc1 = importieren(client)
    assert client.post(f"{api_von(doc1)}/assistent/speichern", json={"einteilung": einteilung_e()}).status_code == 200
    return importieren(client)  # recognized by the template just saved


def test_speichern_gleicher_name_aktualisiert(client, pfade):
    doc2 = gespeichert_und_zweiter_bericht(client)
    r = client.post(f"{api_von(doc2)}/assistent/speichern", json={"einteilung": einteilung_e()})
    assert r.status_code == 200 and vorlagen_namen(pfade) == ["Fiktivlabor Ostufer Standard"]


def test_speichern_neuer_name_fragt_nach_dann_kopie_laesst_basis_unveraendert(client, pfade):
    doc2 = gespeichert_und_zweiter_bericht(client)
    basis = next(pfade.vorlagen.glob("*.json"))
    vorher = basis.read_bytes()
    e = einteilung_e(name="Fiktivlabor Ostufer Kurz")
    api = f"{api_von(doc2)}/assistent/speichern"
    r = client.post(api, json={"einteilung": e})
    assert r.status_code == 409
    assert r.json() == {"rueckfrage": "umbenennen_oder_kopie", "name": "Fiktivlabor Ostufer Kurz",
                        "basis": "Fiktivlabor Ostufer Standard"}
    assert vorlagen_namen(pfade) == ["Fiktivlabor Ostufer Standard"]  # asking writes nothing
    assert client.post(api, json={"einteilung": e, "entscheidung": "ersetzen"}).status_code == 409  # wrong answer
    assert client.post(api, json={"einteilung": e, "entscheidung": "blabla"}).status_code == 400
    r = client.post(api, json={"einteilung": e, "entscheidung": "kopie"})
    assert r.status_code == 200
    assert vorlagen_namen(pfade) == ["Fiktivlabor Ostufer Kurz", "Fiktivlabor Ostufer Standard"]
    assert basis.read_bytes() == vorher


def test_speichern_neuer_name_umbenennen_benennt_basis_um(client, pfade):
    doc2 = gespeichert_und_zweiter_bericht(client)
    e = einteilung_e(name="Fiktivlabor Ostufer Kurz")
    r = client.post(f"{api_von(doc2)}/assistent/speichern", json={"einteilung": e, "entscheidung": "umbenennen"})
    assert r.status_code == 200 and vorlagen_namen(pfade) == ["Fiktivlabor Ostufer Kurz"]
    assert status_von(client, doc2)[1] == "Fiktivlabor Ostufer Kurz"


def test_speichern_belegter_dateiname_fragt_nach_dann_ersetzen(client, pfade):
    doc2 = gespeichert_und_zweiter_bericht(client)
    e = einteilung_e(name="Fiktivlabor-Ostufer-Standard")  # same file name as the start template, other name
    api = f"{api_von(doc2)}/assistent/speichern"
    r = client.post(api, json={"einteilung": e})
    assert r.status_code == 409 and r.json()["rueckfrage"] == "ersetzen_oder_anderer_name"
    assert r.json()["name"] == "Fiktivlabor-Ostufer-Standard" and r.json()["basis"] == "Fiktivlabor Ostufer Standard"
    assert client.post(api, json={"einteilung": e, "entscheidung": "kopie"}).status_code == 409
    r = client.post(api, json={"einteilung": e, "entscheidung": "ersetzen"})
    assert r.status_code == 200 and vorlagen_namen(pfade) == ["Fiktivlabor-Ostufer-Standard"]
    assert len(list((pfade.vorlagen / "_papierkorb").glob("*.json"))) == 1  # the old one is in the trash


def test_vorschau_listet_grafiken_und_zeigt_abweichung_flag(client):
    from test_assistent import einteilung_e_bild
    doc = importieren(client)
    r = client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": einteilung_e_bild()})
    assert r.status_code == 200, r.text
    vorschau = client.get(f"{doc}/anlernen/vorschau")
    assert vorschau.status_code == 200
    assert 'id="grafiken-vorschau"' in vorschau.text and "Grafik 1: Grafik" in vorschau.text
    assert f"{doc}/anlernen/grafik/1.png" in vorschau.text
    kopf = vorschau.text.split('<pre class="vorschau">')[1].split("</pre>")[0]
    assert "Flag" in kopf and "Abweichung" in kopf
    bild = client.get(f"{doc}/anlernen/grafik/1.png")
    assert bild.status_code == 200 and bild.headers["content-type"] == "image/png"
    assert client.get(f"{doc}/anlernen/grafik/9.png").status_code == 404


def test_ohne_grafik_bereich_keine_grafikvorschau(client):
    doc = importieren(client)
    client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": einteilung_e()})
    assert 'id="grafiken-vorschau"' not in client.get(f"{doc}/anlernen/vorschau").text


def test_assistent_liefert_grafik_vorschlag_und_rot_schalter(client):
    doc = importieren(client)
    e = client.get(f"{api_von(doc)}/assistent").json()["einteilung"]
    assert e["rot_als_markierung"] is True
    assert all(v["als_bild_moeglich"] for v in e["grafik_vorschlaege"])
    assert not any(t.get("typ") == "bild" for t in e["tabellen"])  # suggested, not adopted


def test_speichern_leert_letzte_pruefung_und_grafik_cache(client):
    from test_assistent import einteilung_e_bild
    doc = importieren(client)
    kid = doc.rsplit("/", 1)[1]
    client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": einteilung_e_bild()})
    assert client.get(f"{doc}/anlernen/grafik/1.png").status_code == 200
    assert kid in client.app.state.assistent_zuletzt and client.app.state.grafik_cache
    r = client.post(f"{api_von(doc)}/assistent/speichern", json={"einteilung": einteilung_e_bild(), "einmalig": True})
    assert r.status_code == 200, r.text
    assert kid not in client.app.state.assistent_zuletzt and not client.app.state.grafik_cache


def test_vorschau_nutzt_funde_trocken_und_tabelle(client, monkeypatch):
    from labor_app.pipeline import markdown
    from labor_app.pipeline import verarbeiten as v
    from test_assistent import einteilung_e_bild
    doc = importieren(client)
    client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": einteilung_e_bild()})
    aufrufe = {"trocken": 0, "tabelle": []}
    echt_trocken, echt_rendern = v._funde_berechnen, markdown.rendern

    def trocken(*a, **k):
        aufrufe["trocken"] += 1
        return echt_trocken(*a, **k)

    def rendern(*a, **k):
        aufrufe["tabelle"].append(k.get("tabelle"))
        return echt_rendern(*a, **k)
    monkeypatch.setattr(v, "_funde_berechnen", trocken)
    monkeypatch.setattr(markdown, "rendern", rendern)
    assert client.get(f"{doc}/anlernen/vorschau").status_code == 200
    assert aufrufe["trocken"] == 1 and aufrufe["tabelle"] and aufrufe["tabelle"][0] is not None


def test_trockener_zustand_extrahiert_einmal(client, monkeypatch):
    from labor_app.pipeline import verarbeiten as v
    from test_assistent import einteilung_e_bild
    doc = importieren(client)
    client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": einteilung_e_bild()})
    echt, zaehler = v.extrahieren, []

    def zaehlen(*a, **k):
        zaehler.append(1)
        return echt(*a, **k)
    monkeypatch.setattr(v, "extrahieren", zaehlen)
    assert client.get(f"{doc}/anlernen/vorschau").status_code == 200
    assert len(zaehler) == 1


def test_grafik_png_wird_je_einteilung_gecacht(client, monkeypatch):
    from labor_app.pipeline import verarbeiten as v
    from test_assistent import einteilung_e_bild
    doc = importieren(client)
    client.post(f"{api_von(doc)}/assistent/pruefen", json={"einteilung": einteilung_e_bild()})
    echt, zaehler = v._grafik_bilder, []

    def zaehlen(*a, **k):
        zaehler.append(1)
        return echt(*a, **k)
    monkeypatch.setattr(v, "_grafik_bilder", zaehlen)
    erste = client.get(f"{doc}/anlernen/grafik/1.png")
    zweite = client.get(f"{doc}/anlernen/grafik/1.png")
    assert erste.status_code == 200 and erste.content == zweite.content and len(zaehler) == 1


def test_tabellen_vorschau_bekommt_die_parameter_tabelle(client, monkeypatch):
    """The preview shows rows exactly as they go to Claude, so 'Umgerechnet' needs the parameter table too."""
    from labor_app.parameter import Tabelle
    from labor_app.pipeline import assistent
    gesehen = {}
    echt = assistent.tabellen_vorschau

    def spion(*args, **kwargs):
        gesehen["tabelle"] = kwargs.get("tabelle")
        return echt(*args, **kwargs)

    monkeypatch.setattr(assistent, "tabellen_vorschau", spion)
    doc = importieren(client)
    e = einteilung_e()
    e["felder"] = {"probendatum": None, "geburtsdatum": None}
    assert client.post(f"{api_von(doc)}/assistent/tabellen-vorschau", json={"einteilung": e}).status_code == 200
    assert isinstance(gesehen["tabelle"], Tabelle)
