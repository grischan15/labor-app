import html
import json as _json
import re
import shutil

import pytest
from fastapi.testclient import TestClient

from labor_app import db
from labor_app.pipeline import verarbeiten as v
from labor_app.web.app import create_app

from conftest import SYNTH_DIR, TEST_HOSTS


@pytest.fixture
def client(pfade):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def kunde_anlegen(client, vorname="Erika", nachname="Musterfrau", geb="1981-08-12", g="w"):
    r = client.post("/kunden", data={"vorname": vorname, "nachname": nachname, "geburtsdatum": geb,
                                      "geschlecht": g}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"]


def hochladen(client, kunde_url, stamm):
    r = client.post(f"{kunde_url}/dokumente", files={"datei": (f"Mueller_{stamm}.pdf",
                    (SYNTH_DIR / f"{stamm}.pdf").read_bytes(), "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"]


def test_kunde_anlegen_und_liste(client):
    url = kunde_anlegen(client)
    assert re.fullmatch(r"/kunden/\d{4}-\d{2}-EMU\d*", url)
    seite = client.get("/").text
    assert url.rsplit("/", 1)[1] in seite and "Musterfrau" in seite


def test_ungueltiger_kunde_zeigt_fehler(client):
    r = client.post("/kunden", data={"vorname": "", "nachname": "X", "geburtsdatum": "1980-01-01",
                                     "geschlecht": "w"})
    assert r.status_code == 200 and "Pflicht" in r.text


def test_ungueltiger_kunde_zeigt_liste_und_eingaben(client):
    erste = kunde_anlegen(client, vorname="Paula", nachname="Probe").rsplit("/", 1)[1]
    r = client.post("/kunden", data={"vorname": "Hanna", "nachname": "Fiktiv", "geburtsdatum": "kaputt",
                                     "geschlecht": "w"})
    assert r.status_code == 200 and "Geburtsdatum ungültig" in r.text
    assert erste in r.text and "Probe, Paula" in r.text  # existing customers stay visible
    assert 'value="Hanna"' in r.text and 'value="Fiktiv"' in r.text


def test_upload_freigabe_durchlauf(client, pfade):
    kunde = kunde_anlegen(client)
    kid = kunde.rsplit("/", 1)[1]
    doc = hochladen(client, kunde, "labor_a_basis")
    assert re.fullmatch(r"/dokumente/[0-9a-f]{32}", doc)
    seite = client.get(doc).text
    assert "Bereit zur Freigabe" in seite and "Ferritin" in seite
    assert "Mueller" not in seite
    r = client.post(f"{doc}/freigeben", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/kunden/{kid}?freigegeben={doc.rsplit('/', 1)[1]}&weg=tabelle"
    assert "ist an Claude übergeben" in client.get(r.headers["location"]).text
    assert (pfade.claude_arbeit / kid / "anonym" / f"{kid}_2025-03-14_01.md").is_file()


def test_pruefansicht_und_bestaetigen(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_gross")
    seite = client.get(doc).text
    assert "Bitte prüfen" in seite and "Datum" in seite
    assert '<datalist id="einheiten">' in seite and '<option value="µg/l">' in seite
    assert "/static/korrektur.js" in seite
    schluessel = html.unescape(re.search(r'name="schluessel" value="([^"]+)"', seite)[1])
    bild = re.search(r'src="(/dokumente/[0-9a-f]{32}/ausschnitt\.png\?[^"]+)"', seite)[1].replace("&amp;", "&")
    r = client.get(bild)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    r = client.post(f"{doc}/funde/bestaetigen", data={"schluessel": schluessel})
    assert "Bereit zur Freigabe" in r.text


def test_zelle_korrigieren_und_zeile_entfernen(client, pfade):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    zeilen = v.zustand_laden(pfade, doc.rsplit("/", 1)[1])["zeilen"]
    i = next(i for i, z in enumerate(zeilen) if z.art == "ergebnis" and z.zellen["parameter"].text == "Glucose")
    r = client.post(f"{doc}/zellen", data={"zeile": str(i), "rolle": "wert", "text": "93"})
    assert "| Glucose | 93 |" in r.text
    r = client.post(f"{doc}/zellen", data={"zeile": str(i), "rolle": "einheit", "text": "µmol/l"})
    assert "µmol/l" in r.text
    r = client.post(f"{doc}/zeilen/{i}/entfernen")
    assert "| Glucose |" not in r.text


def test_kein_pdf_und_unbekannte_ids(client):
    kunde = kunde_anlegen(client)
    r = client.post(f"{kunde}/dokumente", files={"datei": ("x.pdf", b"hallo", "application/pdf")})
    assert "keine PDF" in r.text
    assert client.get("/dokumente/../../etc").status_code == 404
    assert client.get("/dokumente/" + "0" * 32).status_code == 404
    assert client.get("/kunden/2026-10-ZZZ").status_code == 404


def test_echtdaten_einsetzen(client, pfade):
    kid = kunde_anlegen(client).rsplit("/", 1)[1]
    (pfade.claude_arbeit / kid / "berichte" / f"{kid}_Bericht.md").write_text(
        f"# Bericht fuer {{{{{kid}.NAME}}}}\n", encoding="utf-8")
    r = client.post("/echtdaten")
    assert r.status_code == 200 and f"{kid}_Bericht.docx" in r.text


def test_echtdaten_zeigt_kunden_und_stand_vor_dem_einsetzen(client, pfade):
    kid = kunde_anlegen(client).rsplit("/", 1)[1]
    seite = client.get("/echtdaten").text
    assert kid in seite and "noch keine Auswertung" in seite  # every customer is listed, also without a report
    (pfade.claude_arbeit / kid / "berichte" / "a.md").write_text(f"# {{{{{kid}.NAME}}}}\n", encoding="utf-8")
    seite = client.get("/echtdaten").text
    assert "a.md" in seite and "neu" in seite and "1 neue Auswertung" in seite
    client.post("/echtdaten")
    assert "schon eingesetzt" in client.get("/echtdaten").text
    (pfade.claude_arbeit / kid / "berichte" / "a.md").write_text(f"# geaendert {{{{{kid}.NAME}}}}\n", encoding="utf-8")
    assert "geändert" in client.get("/echtdaten").text


def test_menue_nach_ablauf_mit_aktiver_seite_und_zahl(client, pfade):
    seite = client.get("/").text
    assert seite.index(">Kunden<") < seite.index("Auswertungen → Word") < seite.index("Labore") < seite.index("App beenden")
    assert 'href="/" class="haupt aktiv" aria-current="page"' in seite
    assert 'class="zahl"' not in seite
    kid = kunde_anlegen(client).rsplit("/", 1)[1]
    (pfade.claude_arbeit / kid / "berichte" / "a.md").write_text("# x\n", encoding="utf-8")
    seite = client.get("/vorlagen").text
    assert '<span class="zahl" aria-label="1 neue">1</span>' in seite
    assert 'href="/vorlagen" class=" aktiv" aria-current="page"' in seite


def test_auswertung_einfuegen_legt_md_in_berichte(client, pfade):
    url = kunde_anlegen(client)
    kid = url.rsplit("/", 1)[1]
    seite = client.get("/echtdaten").text
    assert "Antwort aus einem Chat einfügen" in seite and f'<option value="{kid}">' in seite
    text = f"# Auswertung fuer {{{{{kid}.NAME}}}}\n\nFerritin niedrig.\n"
    r = client.post("/echtdaten/einfuegen", data={"kunden_id": kid, "text": text}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/echtdaten?meldung=")
    dateien = sorted((pfade.claude_arbeit / kid / "berichte").glob("*.md"))
    assert len(dateien) == 1 and dateien[0].read_text(encoding="utf-8") == text
    client.post("/echtdaten/einfuegen", data={"kunden_id": kid, "text": text})  # second paste: new file, nothing overwritten
    assert len(list((pfade.claude_arbeit / kid / "berichte").glob("*.md"))) == 2
    assert "neu" in client.get("/echtdaten").text


def test_auswertung_mit_klarnamen_wird_nicht_gespeichert(client, pfade):
    url = kunde_anlegen(client)
    kid = url.rsplit("/", 1)[1]
    for text in ("Frau Erika Musterfrau hat niedriges Ferritin.", "geboren 12.08.1981", "   "):
        r = client.post("/echtdaten/einfuegen", data={"kunden_id": kid, "text": text}, follow_redirects=False)
        assert r.status_code == 303 and "fehler=" in r.headers["location"]
    assert not list((pfade.claude_arbeit / kid / "berichte").glob("*.md"))
    for fremd in ("2026-01-XYZ", "../x", ""):
        assert client.post("/echtdaten/einfuegen", data={"kunden_id": fremd, "text": "x"}).status_code == 404
    assert client.post(f"{url}/auswertung", data={"text": "x"}).status_code in (404, 405)


def test_keine_externen_ressourcen(client):
    seite = client.get("/").text
    assert "http://" not in seite.replace("http://127.0.0.1", "") and "https://" not in seite


def test_kaputte_pdf_ohne_500(client):
    kunde = kunde_anlegen(client)
    r = client.post(f"{kunde}/dokumente", files={"datei": ("x.pdf", b"%PDF-1.4 kaputt", "application/pdf")})
    assert r.status_code == 200 and "konnte nicht gelesen werden" in r.text
    dok = re.search(r'/dokumente/([0-9a-f]{32})', r.text)
    if dok is None:
        dok = re.search(r'/dokumente/([0-9a-f]{32})', client.get(kunde).text)
    assert dok is not None
    assert client.get(f"/dokumente/{dok[1]}/seite/0.png").status_code == 404


def test_dokument_mit_lesefehler_zeigt_keine_freigabe(client):
    kunde = kunde_anlegen(client)
    client.post(f"{kunde}/dokumente", files={"datei": ("x.pdf", b"%PDF-1.4 kaputt", "application/pdf")})
    dok = re.search(r'/dokumente/([0-9a-f]{32})', client.get(kunde).text)[1]
    seite = client.get(f"/dokumente/{dok}").text
    assert "Fehler beim Einlesen" in seite
    assert "konnte nicht eingelesen werden" in seite
    assert f"/dokumente/{dok}/freigeben" not in seite and "An Claude übergeben</button>" not in seite


def test_mehrere_passende_vorlagen_auf_der_dokumentseite(client, pfade):
    roh = _json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    (pfade.vorlagen / "labor_a_kopie.json").write_text(_json.dumps({**roh, "name": "Labor A Kopie"}), encoding="utf-8")
    seite = client.get(hochladen(client, kunde_anlegen(client), "labor_a_basis")).text
    assert "Mehrere Vorlagen passen" in seite and "doppelte Vorlage entfernen" in seite
    assert "Dieses Labor ist noch unbekannt" not in seite


def _ohne_schwaerz_vorlage_bericht(client):
    return hochladen(client, kunde_anlegen(client), "labor_f")


def test_berichtsseite_keine_vorlage_bietet_anlernen_und_ohne_vorlage(client):
    doc = _ohne_schwaerz_vorlage_bericht(client)
    did = doc.rsplit("/", 1)[1]
    seite = client.get(f"{doc}?pdf=keine_vorlage").text
    assert "Vorlage für dieses Labor anlernen" in seite and f'href="/dokumente/{did}/schwaerzen"' in seite
    assert "Nur diesen Bericht schwärzen (ohne Vorlage)" in seite and f'data-ohne-vorlage="{did}"' in seite
    assert "/pdf/ohne-vorlage" in seite  # target of the button script
    assert seite.count("Was passiert:") >= 3 and seite.count("Warum:") >= 2  # both choices explain themselves
    assert 'class="ablauf"' in seite  # flow rail
    assert "Nur diesen Bericht schwärzen" not in client.get(doc).text  # only after the start found no template


def test_berichtsseite_start_ohne_vorlage_leitet_zur_wahl(client):
    doc = _ohne_schwaerz_vorlage_bericht(client)
    r = client.post(f"{doc}/pdf/start", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"{doc}?pdf=keine_vorlage"


def test_berichtsseite_ohne_vorlage_knopf_startet_modus_ohne(client, pfade):
    doc = _ohne_schwaerz_vorlage_bericht(client)
    did = doc.rsplit("/", 1)[1]
    r = client.post(f"/api/dokumente/{did}/pdf/ohne-vorlage", json={"uebernehmen": False})
    assert r.status_code == 200 and r.json().get("ohne_vorlage") is True
    assert not list(pfade.schwaerz_vorlagen.glob("*.json"))  # never writes a template
    seite = client.get(doc).text
    assert "Ohne Vorlage – nur dieser Bericht" in seite  # rail: lane "ohne"


def test_berichtsseite_mehrere_vorlagen_je_passender_ein_knopf(client, pfade, tmp_path):
    from labor_app.pipeline.extract import seiten_extrahieren
    from labor_app.pipeline.schwaerzung import speichern
    from test_pdfweg import vorlage_f
    lehr = seiten_extrahieren(SYNTH_DIR / "labor_f.pdf", tmp_path / "lehr")
    speichern(vorlage_f(lehr, name="Ampel A"), pfade.schwaerz_vorlagen)
    speichern(vorlage_f(lehr, name="Ampel B"), pfade.schwaerz_vorlagen)
    doc = _ohne_schwaerz_vorlage_bericht(client)
    r = client.post(f"{doc}/pdf/start", follow_redirects=False)
    assert r.headers["location"] == f"{doc}?pdf=mehrere"
    seite = client.get(f"{doc}?pdf=mehrere").text
    assert seite.count("Diese nehmen") == 2
    assert 'data-vorlage-waehlen="Ampel A"' in seite and 'data-vorlage-waehlen="Ampel B"' in seite
    assert "Ohne Vorlage</button>" in seite and 'class="ablauf"' in seite
    assert "Was passiert:" in seite and "Warum:" in seite


def test_berichtsseite_musterbericht_ohne_ohne_vorlage_knopf(client, pfade, tmp_path):
    from labor_app import kundenkreis
    from datetime import date
    conn = db.verbinden(pfade.db)
    try:
        muster = kundenkreis.muster_anlegen(conn, "Max", "Beispiel", date(1980, 1, 1))
        did = v.importieren(pfade, conn, muster.kunden_id, (SYNTH_DIR / "labor_f.pdf").read_bytes())
    finally:
        conn.close()
    seite = client.get(f"/dokumente/{did}?pdf=keine_vorlage").text
    assert "Vorlage für dieses Labor anlernen" in seite
    assert "(ohne Vorlage)" not in seite and 'data-ohne-vorlage="' not in seite and 'class="ablauf"' in seite


def test_freigabe_knopf_sperrt_sich_beim_absenden(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    seite = client.get(doc).text
    assert 'id="freigabe"' in seite and re.search(r'<script src="/static/freigabe\.js\?v=\d+"></script>', seite)
    js = client.get("/static/freigabe.js")
    assert js.status_code == 200 and "disabled = true" in js.text




def test_dokumentseite_unveraendert_mit_partial(client):
    # labor_e leaves a graphic page and advertising out, so the "not to Claude" list is shown
    doc = hochladen(client, kunde_anlegen(client, "Jonas", "Fiktivberg", "1985-09-21", "m"), "labor_e")
    seite = client.get(doc).text
    assert "Das bekommt Claude – im Vergleich zum Original" in seite and "Das geht NICHT an Claude" in seite
    assert 'id="freigabe"' in seite and f"{doc}/anlernen" in seite


def test_pruefpunkte_erst_nach_tabelle_pruefen(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_gross")
    seite = client.get(doc).text
    assert 'id="tabelle-zeigen"' in seite and "/static/tabelle_weg.js" in seite
    # Check points and preview are rendered but hidden until "Tabelle pruefen" (tabelle_weg.js) opens them.
    start = seite.index('<div id="tabelle-inhalt"')
    assert seite[start:seite.index(">", start)].endswith(" hidden")
    assert start < seite.index("<h2>Prüfpunkte</h2>") and start < seite.index("Das bekommt Claude")


def test_editor_und_vorlage_anlegen(pfade):
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))  # ohne Vorlagen -> Labor unbekannt
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    seite = client.get(doc).text
    assert "Labor unbekannt" in seite and f"{doc}/anlernen" in seite and f"{doc}/editor" not in seite
    assert 'id="editor"' in client.get(f"{doc}/editor").text  # the editor stays reachable (fine-tuning)
    api = doc.replace("/dokumente/", "/api/dokumente/")
    daten = client.get(f"{api}/seiten").json()
    assert daten["vorlage"] is None
    assert daten["seiten"][0]["bild"].endswith("/seite/0.png")
    assert any(b["text"] == "Ferritin" for b in daten["seiten"][0]["boxen"])
    vorlage = _json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    r = client.post(f"{api}/vorlage", json={"vorlage": {**vorlage, "bereiche": []}, "speichern": True})
    assert r.status_code == 400 and "Bereich" in r.json()["fehler"]
    r = client.post(f"{api}/vorlage", json={"vorlage": vorlage, "speichern": True})
    assert r.status_code == 200 and r.json() == {"status": "bereit", "weiter": doc}
    assert list(pfade.vorlagen.glob("*.json"))
    assert client.get(f"{api}/seiten").json()["vorlage"]["name"] == "Labor A Basis"


def test_seiten_json_kennzeichnet_datum(pfade):
    from labor_app.pipeline.extract import seiten_laden, seiten_speichern
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    dok_id = doc.rsplit("/", 1)[1]
    pfad = v.dokument_ordner(pfade, dok_id) / "seiten.json"
    seiten = seiten_laden(pfad)
    from dataclasses import replace
    seiten[0].boxes[0] = replace(seiten[0].boxes[0], text="2026-6-11")
    seiten[0].boxes[1] = replace(seiten[0].boxes[1], text="Name")
    seiten_speichern(seiten, pfad)
    boxen = client.get(f"/api/dokumente/{dok_id}/seiten").json()["seiten"][0]["boxen"]
    assert boxen[0]["datum"] is True and boxen[1]["datum"] is False


def test_fremde_origin_wird_abgewiesen(client):
    r = client.post("/kunden", data={"vorname": "A", "nachname": "B", "geburtsdatum": "1980-01-01",
                                     "geschlecht": "w"}, headers={"Origin": "https://boese.example"})
    assert r.status_code == 403
    r = client.post("/kunden", data={"vorname": "A", "nachname": "B", "geburtsdatum": "1980-01-01",
                                     "geschlecht": "w"}, headers={"Origin": "http://127.0.0.1:5188"},
                    follow_redirects=False)
    assert r.status_code == 303


def test_fremder_host_wird_abgewiesen(client):
    assert client.get("/gesund", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/gesund", headers={"Host": "127.0.0.1:5188"}).status_code == 200


def test_kundenordner_anzeigen_und_oeffnen(pfade):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    geoeffnet = []
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, oeffner=geoeffnet.append))
    kunde = kunde_anlegen(client)
    hochladen(client, kunde, "labor_a_basis")
    seite = client.get(kunde).text
    assert "Ordner dieser Person" in seite and "Claude-Zugriff" in seite
    for art in ("original", "claude", "fertig"):
        r = client.post(f"{kunde}/ordner/{art}")
        assert r.status_code == 200 and "Ordner im Explorer geöffnet" in r.text
    original, claude, fertig = geoeffnet
    assert claude == pfade.claude_arbeit / kunde.rsplit("/", 1)[1]
    assert fertig.parent == pfade.fertig and original.parent == pfade.tresor / "originale"
    assert len(list(original.glob("*.pdf"))) == 1
    assert client.post(f"{kunde}/ordner/quatsch").status_code == 404


def test_vergleich_zeigt_original_mit_markierungen(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    seite = client.get(doc).text
    assert 'class="vergleich"' in seite and f"{doc}/seite/0.png" in seite
    assert 'class="treffer' in seite


def test_bereich_vorschlag_api(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    dok_id = doc.rsplit("/", 1)[1]
    seiten = client.get(f"/api/dokumente/{dok_id}/seiten").json()["seiten"]
    start = next(b for b in seiten[0]["boxen"] if b["text"].startswith("Untersuchung"))
    r = client.post(f"/api/dokumente/{dok_id}/bereich-vorschlag", json={
        "typ": "tabelle", "seitenkopf_bis": 0.0, "seitenfuss_ab": 1.0,
        "rahmen": {"seite_von": 0, "y_von": start["y0"] - 0.002, "seite_bis": 0, "y_bis": 0.7, "x0": 0.02, "x1": 0.98}})
    assert r.status_code == 200
    daten = r.json()
    assert daten["bereich"]["start_anker"] == "Untersuchung" and len(daten["bereich"]["spalten"]) >= 2
    assert isinstance(daten["hinweise"], list)
    schlecht = client.post(f"/api/dokumente/{dok_id}/bereich-vorschlag", json={"typ": "tabelle", "rahmen": {"x": 1}})
    assert schlecht.status_code == 400 and "fehler" in schlecht.json()


def test_api_ausschluss_vorschlag(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    dok_id = doc.rsplit("/", 1)[1]
    seiten = client.get(f"/api/dokumente/{dok_id}/seiten").json()["seiten"]
    b = seiten[0]["boxen"][0]
    r = client.post(f"/api/dokumente/{dok_id}/bereich-vorschlag", json={
        "typ": "ausschluss",
        "rahmen": {"seite_von": 0, "y_von": b["y0"] - 0.002, "seite_bis": 0, "y_bis": b["y1"] + 0.002,
                   "x0": 0.0, "x1": 1.0}})
    assert r.status_code == 200
    daten = r.json()
    assert "ausschluss" in daten and daten["ausschluss"]["nur_seite"] == 0 and isinstance(daten["hinweise"], list)


def test_api_ganzer_bericht(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    dok_id = doc.rsplit("/", 1)[1]
    r = client.post(f"/api/dokumente/{dok_id}/ganzer-bericht", json={"seitenkopf_bis": 0.1, "seitenfuss_ab": 0.95})
    assert r.status_code == 200 and r.json()["bereich"]["bis_ende"] is True


def test_hinweis_entfernen_route(client, pfade):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_gross")
    dok_id = doc.rsplit("/", 1)[1]
    zeilen = v.zustand_laden(pfade, dok_id)["zeilen"]
    i = next(i for i, z in enumerate(zeilen) if z.art == "ergebnis" and z.zellen["kommentar"].text.strip())
    r = client.post(f"{doc}/zeilen/{i}/hinweis-entfernen")
    assert r.status_code == 200
    assert v.zustand_laden(pfade, dok_id)["zeilen"][i].zellen["kommentar"].text == ""
    assert client.get(doc).status_code == 200


def test_pruefansicht_listet_weggelassenes_je_seite(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    seite = client.get(doc).text
    assert "Das geht NICHT an Claude" in seite
    assert "Seite 1:" in seite
    assert "Laborgemeinschaft Nordstadt" in seite


def test_grafikseite_wird_genannt(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_d")
    seite = client.get(doc).text
    assert "Seite 15: nur Grafik" in seite


def _box(seite, y, text):
    from labor_app.pipeline.boxes import Box
    return Box(seite=seite, x0=0.1, y0=y, x1=0.5, y1=y + 0.01, text=text)


def test_weggelassen_vorschau_kuerzung_und_rest():
    from labor_app.pipeline.boxes import Seite
    from labor_app.web.app import _weggelassen
    lang = "x" * 80
    aussen = [_box(0, 0.5, "unten"), _box(0, 0.1, lang), _box(0, 0.2, "zwei"), _box(0, 0.3, "drei"),
              _box(0, 0.4, "vier")]
    seiten = [Seite(nr=0, boxes=list(aussen), bild="", quelle=""), Seite(nr=1, boxes=[], bild="", quelle="")]
    zeilen, _ = _weggelassen(seiten, aussen, [aussen[2]])
    assert zeilen[0]["seite"] == 1 and zeilen[0]["anzahl"] == 5 and zeilen[0]["ausgeschlossen"] == 1
    assert zeilen[0]["vorschau"] == ["x" * 59 + "…", "zwei", "drei"]
    assert zeilen[0]["rest"] == 2 and not zeilen[0]["grafik"]
    assert zeilen[1] == {"seite": 2, "anzahl": 0, "vorschau": [], "rest": 0, "grafik": True, "ausgeschlossen": 0}


def test_weggelassen_offen_ab_zwanzig_prozent():
    from labor_app.pipeline.boxes import Seite
    from labor_app.web.app import _weggelassen
    boxen = [_box(0, i / 100, f"t{i}") for i in range(10)]
    seiten = [Seite(nr=0, boxes=boxen, bild="", quelle="")]
    assert _weggelassen(seiten, boxen[:2], [])[1] is False   # exactly 20 %
    assert _weggelassen(seiten, boxen[:3], [])[1] is True
    assert _weggelassen([], [], [])[1] is False


def test_skripte_und_styles_tragen_versionsnummer(client):
    seite = client.get("/").text
    assert re.search(r'href="/static/app\.css\?v=\d+"', seite)


def test_veraltete_lesung_wird_beim_oeffnen_neu_gelesen(client, pfade):
    dok_url = hochladen(client, kunde_anlegen(client), "labor_b")
    marke = v.dokument_ordner(pfade, dok_url.rsplit("/", 1)[1]) / v.LESE_MARKE
    marke.unlink()
    assert "verbesserten Texterkennung neu gelesen" in client.get(dok_url).text
    assert marke.exists()
    assert "verbesserten Texterkennung" not in client.get(dok_url).text  # only once


def _archiv_client(pfade, tmp_path, waehler=None):
    from labor_app.einstellungen import Einstellungen

    archiv = tmp_path / "Kunden"
    (archiv / "00_Muster_Kunde").mkdir(parents=True)
    e = Einstellungen(kundenarchiv=archiv, labordaten=tmp_path / "LABOR")
    lnks = []
    app = create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=e,
                     ordner_waehler=waehler or (lambda titel, start: None),
                     verknuepfung_schreiber=lambda lnk, ziel: lnks.append((lnk, ziel)))
    return TestClient(app), archiv, lnks


def _neu(client, vorname, nachname):
    # "Trotzdem neu anlegen": a fitting archive folder no longer stops the creation (the question is tested in
    # test_archiv_web); these tests cover the customer page suggestion that follows
    r = client.post("/kunden", data={"vorname": vorname, "nachname": nachname, "geburtsdatum": "1981-08-12",
                                     "geschlecht": "w", "trotzdem": "ja"}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"]


def test_kundenseite_bestaetigen_ordnet_zu(pfade, tmp_path):
    client, archiv, lnks = _archiv_client(pfade, tmp_path)
    (archiv / "Musterfrau_Erika").mkdir()
    url = _neu(client, "Erika", "Musterfrau")
    assert lnks == []  # a matching folder exists: nothing assigned silently
    seite = client.get(url).text
    assert "Ja, das ist der Ordner" in seite and "Musterfrau_Erika" in seite
    r = client.post(f"{url}/kundenordner", data={"ordnername": "Musterfrau_Erika"}, follow_redirects=False)
    assert r.status_code == 303
    assert len(lnks) == 1 and lnks[0][0] == archiv / "Musterfrau_Erika" / "40_Claude.lnk"
    assert "Kundenordner öffnen" in client.get(url).text


def test_ordner_auswaehlen_ausserhalb_archiv_abgelehnt(pfade, tmp_path):
    fremd = tmp_path / "Woanders" / "Fiktiv_Hanna"
    fremd.mkdir(parents=True)
    client, archiv, lnks = _archiv_client(pfade, tmp_path, waehler=lambda titel, start: fremd)
    (archiv / "Fiktiv_Hanna").mkdir()  # a candidate exists, so the customer starts without a folder
    url = _neu(client, "Hanna", "Fiktiv")
    r = client.post(f"{url}/kundenordner", data={"aktion": "waehlen"}, follow_redirects=True)
    assert "liegt nicht direkt im Kundenarchiv" in r.text
    assert "Ja, das ist der Ordner" in r.text and lnks == []


def test_cowork_pfad_ohne_namen(pfade, tmp_path):
    client, archiv, lnks = _archiv_client(pfade, tmp_path)
    url = _neu(client, "Erika", "Musterfrau")
    seite = client.get(url).text
    m = re.search(r'id="claude-pfad"[^>]*value="([^"]+)"', seite)
    assert m and 'data-kopieren-von="claude-pfad"' in seite
    pfad = html.unescape(m.group(1))
    assert "Erika" not in pfad and "Musterfrau" not in pfad and pfad.endswith(url.rsplit('/', 1)[1])
    assert "Projektname in Cowork" not in seite


def test_kunde_neu_oserror_raeumt_auf_und_zeigt_fehler(pfade, tmp_path, monkeypatch):
    client, archiv, lnks = _archiv_client(pfade, tmp_path)

    def kaputt(*a, **k):
        raise OSError("kein Zugriff")
    monkeypatch.setattr("labor_app.kunden.kundenarchiv.cowork_anleitung_schreiben", kaputt)
    r = client.post("/kunden", data={"vorname": "Erika", "nachname": "Musterfrau", "geburtsdatum": "1981-08-12",
                                     "geschlecht": "w"})
    assert r.status_code == 200 and "konnte nicht angelegt werden" in r.text and "Musterfrau" in r.text
    assert client.get("/").text.count("/kunden/") == 0  # no ghost customer in the list


def test_kunde_neu_oserror_aufraeumen_scheitert_nennt_rest(pfade, tmp_path, monkeypatch):
    client, archiv, lnks = _archiv_client(pfade, tmp_path)

    def kaputt(*a, **k):
        raise OSError("kein Zugriff")

    def loeschen_scheitert(*a, **k):
        return ["C:/rest/halb"]
    monkeypatch.setattr("labor_app.kunden.kundenarchiv.cowork_anleitung_schreiben", kaputt)
    monkeypatch.setattr("labor_app.web.app.kunde_loeschen", loeschen_scheitert)
    r = client.post("/kunden", data={"vorname": "Erika", "nachname": "Musterfrau", "geburtsdatum": "1981-08-12",
                                     "geschlecht": "w"})
    assert "konnte nicht angelegt werden" in r.text and "C:/rest/halb" in r.text
    assert "Es wurde nichts angelegt" not in r.text


def test_kundenordner_muster_halber_ordner_wird_genannt(pfade, tmp_path, monkeypatch):
    client, archiv, lnks = _archiv_client(pfade, tmp_path)
    (archiv / "Musterfrau_Erika").mkdir()
    url = _neu(client, "Erika", "Musterfrau")
    (archiv / "Musterfrau_Erika").rmdir()

    def halb(kundenarchiv_pfad, muster, kunde):
        (kundenarchiv_pfad / "Musterfrau_Erika").mkdir()
        raise OSError("Platte voll")

    def rmtree_kaputt(*a, **k):
        raise OSError("gesperrt")
    monkeypatch.setattr("labor_app.web.app.kundenarchiv.aus_muster_anlegen", halb)
    monkeypatch.setattr("labor_app.web.app.shutil.rmtree", rmtree_kaputt)
    r = client.post(f"{url}/kundenordner", data={"aktion": "muster"}, follow_redirects=True)
    assert "Lösche ihn von Hand" in r.text and "Musterfrau_Erika" in r.text


def test_kundenordner_muster_oserror_zeigt_fehler(pfade, tmp_path, monkeypatch):
    client, archiv, lnks = _archiv_client(pfade, tmp_path)
    (archiv / "Musterfrau_Erika").mkdir()
    url = _neu(client, "Erika", "Musterfrau")
    (archiv / "Musterfrau_Erika").rmdir()

    def kaputt(*a, **k):
        raise OSError("kein Zugriff")
    monkeypatch.setattr("labor_app.web.app.kundenarchiv.aus_muster_anlegen", kaputt)
    r = client.post(f"{url}/kundenordner", data={"aktion": "muster"}, follow_redirects=True)
    assert "nicht angelegt werden" in r.text and "Neu aus Muster anlegen" in r.text


def test_verknuepfung_fehler_mit_erneut_versuchen(pfade, tmp_path):
    from labor_app.einstellungen import Einstellungen

    archiv = tmp_path / "Kunden"
    (archiv / "Musterfrau_Erika").mkdir(parents=True)
    e = Einstellungen(kundenarchiv=archiv, labordaten=tmp_path / "LABOR")
    versuche = []

    def schreiber(lnk, ziel):
        versuche.append(lnk)
        if len(versuche) == 1:
            raise RuntimeError("shell")
        lnk.write_text("x")
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=e, verknuepfung_schreiber=schreiber))
    url = _neu(client, "Erika", "Musterfrau")
    r = client.post(f"{url}/kundenordner", data={"ordnername": "Musterfrau_Erika"}, follow_redirects=True)
    assert "Die Verknüpfung konnte nicht angelegt werden" in r.text and "Erneut versuchen" in r.text
    r = client.post(f"{url}/verknuepfung", follow_redirects=True)
    assert "Verknüpfung angelegt" in r.text and "Erneut versuchen" not in r.text


def test_kunde_loeschen_zeigt_nicht_geloeschte_pfade(client, monkeypatch):
    url = kunde_anlegen(client)
    kid = url.rsplit("/", 1)[1]

    def kaputt(*a, **k):
        raise OSError("gesperrt")
    monkeypatch.setattr("labor_app.kunden.shutil.rmtree", kaputt)
    r = client.post(f"{url}/loeschen", data={"bestaetigung": kid}, follow_redirects=True)
    assert "konnten nicht gelöscht werden" in r.text and "Lösche sie von Hand" in r.text and kid in r.text


def test_falscher_kunde_zeigt_kopf_von_seite_1_mit_abgleich(client):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")
    did = doc.rsplit("/", 1)[1]
    seite = client.get(doc).text
    teil = seite.split("Falscher Kunde?</h2>")[1].split("</section>")[0]
    assert "Im Bericht gefunden: Name von Erika Musterfrau ✓ ja" in teil and "Geburtsdatum ✓ ja" in teil
    assert f'src="/dokumente/{did}/kopf.png"' in teil
    bild = client.get(f"/dokumente/{did}/kopf.png")
    assert bild.status_code == 200 and bild.headers["content-type"] == "image/png"


def test_falscher_kunde_warnt_bei_anderem_namen(client):
    doc = hochladen(client, kunde_anlegen(client, vorname="Otto", nachname="Anders", geb="1970-01-01", g="m"),
                    "labor_a_basis")
    teil = client.get(doc).text.split("Falscher Kunde?</h2>")[1].split("</section>")[0]
    assert "kunden-abgleich--warn" in teil and "✗ nein" in teil and "Gehört der Bericht zu diesem Kunden?" in teil


def test_berichtsseite_sperrt_knoepfe_waehrend_der_arbeit(client):
    seite = client.get(hochladen(client, kunde_anlegen(client), "labor_a_basis")).text
    assert 'f.querySelectorAll("button:not([type=button])")' in seite and "event.defaultPrevented" in seite
    doc = hochladen(client, kunde_anlegen(client, nachname="Zweite"), "labor_f")
    wahl = client.get(f"{doc}?pdf=keine_vorlage").text
    assert "function sperren(an)" in wahl and "if (knoepfe.length && knoepfe[0].disabled) return;" in wahl


def test_kundenseite_reihenfolge_und_startprompt(client):
    url = kunde_anlegen(client)
    kid = url.rsplit("/", 1)[1]
    hochladen(client, url, "labor_a_basis")
    seite = client.get(url).text
    assert "Projektname in Cowork" not in seite and "Weg 1" not in seite
    i = [seite.index(s) for s in ('id="hinzufuegen"', 'id="berichte"', 'id="ordner"', 'id="loeschen"')]
    assert i == sorted(i)
    assert f"Werte bitte den neuesten Laborbericht von {kid} aus (Ordner {kid}\\anonym\\, .md oder .pdf)." in seite
    assert 'href="/hilfe#notloesungen"' in seite and "/static/kopieren.js" in seite


def test_echtdaten_ohne_kunden_kein_einfuegen(client):
    assert "/echtdaten/einfuegen" not in client.get("/echtdaten").text
