"""Web part of 'Kunden aus dem Kundenarchiv': list, setup assistant, hide/show, missing folders.
Only synthetic folders in tmp_path."""
import re
import shutil
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from labor_app import archiv, db
from labor_app.einstellungen import Einstellungen
from labor_app.web.app import create_app

from conftest import APP_DIR, TEST_HOSTS

ORDNER = "Schulz_Peter"


@pytest.fixture
def umgebung(tmp_path, pfade):
    a = tmp_path / "Kunden"
    m = a / "00_Muster_Kunde"
    (m / "20_Anamnese_Labor").mkdir(parents=True)
    (m / "30_Protokolle").mkdir()
    (m / "vorlage.docx").write_bytes(b"muster")
    k = a / ORDNER
    (k / "30_Protokolle").mkdir(parents=True)
    (k / "notiz.txt").write_bytes(b"eigene notiz")
    e = Einstellungen(kundenarchiv=a, labordaten=tmp_path / "LABOR")
    lnks = []

    def schreiber(lnk, ziel):
        lnks.append(lnk)
        Path(lnk).write_bytes(b"lnk")

    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=e,
                                   verknuepfung_schreiber=schreiber))
    return client, e, pfade


def _bild(a: Path) -> dict:
    return {p.relative_to(a).as_posix(): (p.read_bytes() if p.is_file() else None) for p in sorted(a.rglob("*"))}


def _kunden(pfade) -> list:
    conn = db.verbinden(pfade.db)
    try:
        return db.kunden_liste(conn)
    finally:
        conn.close()


DATEN = {"vorname": "Peter", "nachname": "Schulz", "geburtsdatum": "1975-04-03", "geschlecht": "m",
         "buchstaben": "PSC", "ordner_anlegen": ""}


def _post(client, token, schritt, aktion="weiter", **mehr):
    daten = dict(DATEN, schritt=str(schritt), aktion=aktion)
    daten.update(mehr)
    return client.post(f"/archiv/einrichten/{token}", data=daten, follow_redirects=False)


def test_liste_zeigt_uneingerichtete(umgebung):
    client, e, _ = umgebung
    seite = client.get("/").text
    assert "Im Kundenarchiv, noch nicht eingerichtet (1)" in seite
    assert ORDNER in seite and "Einrichten" in seite and "Ist kein Kunde" in seite
    assert f"/archiv/einrichten/{archiv.token(ORDNER)}" in seite
    assert "00_Muster_Kunde" not in seite
    assert 'id="zu-tun"' in seite  # the to-do box sits on the list


def test_ist_kein_kunde_und_wieder_einblenden(umgebung):
    client, e, _ = umgebung
    t = archiv.token(ORDNER)
    r = client.post(f"/archiv/ausblenden/{t}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].split("?")[0] == "/"
    seite = client.get("/").text
    assert "noch nicht eingerichtet (0)" in seite and "Ausgeblendet (1)" in seite and "Wieder einblenden" in seite
    r = client.post(f"/archiv/einblenden/{t}", follow_redirects=False)
    assert r.status_code == 303
    seite = client.get("/").text
    assert "noch nicht eingerichtet (1)" in seite and "Ausgeblendet" not in seite
    assert client.post("/archiv/ausblenden/0000000000000000").status_code == 404


def test_assistent_schreibt_vor_schritt_5_nichts(umgebung):
    client, e, pfade = umgebung
    t = archiv.token(ORDNER)
    vorher = _bild(e.kundenarchiv)
    claude_vorher = sorted(p.name for p in pfade.claude_arbeit.iterdir())

    def nichts():
        assert _kunden(pfade) == []
        assert sorted(p.name for p in pfade.claude_arbeit.iterdir()) == claude_vorher
        assert _bild(e.kundenarchiv) == vorher

    r = client.get(f"/archiv/einrichten/{t}")
    assert r.status_code == 200 and "Schritt 1 von 5" in r.text
    nichts()
    for schritt in (1, 2, 3):
        assert _post(client, t, schritt).status_code == 200
        nichts()
    for wahl in ("ja", "nein"):
        r = _post(client, t, 4, ordner_anlegen=wahl)
        assert r.status_code == 200 and "Schritt 5 von 5" in r.text
        nichts()
    for schritt in (5, 4, 3, 2):
        assert _post(client, t, schritt, aktion="zurueck").status_code == 200
        nichts()
    # einrichten outside step 5 does nothing
    _post(client, t, 3, aktion="einrichten")
    nichts()


def test_assistent_kompletter_lauf(umgebung):
    client, e, pfade = umgebung
    t = archiv.token(ORDNER)
    r = client.get(f"/archiv/einrichten/{t}")
    assert 'value="Peter"' in r.text and 'value="Schulz"' in r.text and "Vertauschen" in r.text
    assert 'data-pflichtfenster="archiv-1"' in r.text and "/static/pflichtfenster.js" in r.text
    r = _post(client, t, 1)
    assert "Schritt 2 von 5" in r.text and 'data-pflichtfenster="archiv-2"' in r.text
    r = _post(client, t, 2)
    assert "Schritt 3 von 5" in r.text
    r = _post(client, t, 3)
    assert "Schritt 4 von 5" in r.text and "20_Anamnese_Labor" in r.text
    assert "Fehlende Ordner anlegen" in r.text and "Nicht anlegen" in r.text
    r = _post(client, t, 4, ordner_anlegen="ja")
    assert "Schritt 5 von 5" in r.text
    kid = f"{date.today():%Y-%m}-PSC"
    assert kid in r.text
    r = _post(client, t, 5, aktion="einrichten", ordner_anlegen="ja")
    assert r.status_code == 200 and "Fertig" in r.text and "Pfad für Cowork kopieren" not in r.text
    assert "In deinem Cowork-Projekt ist der Kunde ab jetzt unter seinem Kürzel da." in r.text
    assert f'href="/kunden/{kid}"' in r.text
    (k,) = _kunden(pfade)
    assert k.kunden_id == kid and k.kundenordner == ORDNER
    claude = pfade.claude_arbeit / kid
    assert (claude / "CLAUDE.md").is_file()
    for p in claude.rglob("*"):
        assert "schulz" not in p.name.lower()
        if p.is_file():
            assert b"Schulz" not in p.read_bytes()
    kordner = e.kundenarchiv / ORDNER
    assert (kordner / "20_Anamnese_Labor").is_dir()
    assert not (kordner / "vorlage.docx").exists()  # template files are never copied into existing folders
    assert (kordner / "notiz.txt").read_bytes() == b"eigene notiz"
    assert (kordner / "40_Claude.lnk").is_file()
    assert ORDNER not in client.get("/").text.split("Im Kundenarchiv")[-1]


def test_assistent_nicht_anlegen_warnt(umgebung):
    client, e, pfade = umgebung
    t = archiv.token(ORDNER)
    r = _post(client, t, 4, ordner_anlegen="nein")
    assert "Schritt 5 von 5" in r.text and "20_Anamnese_Labor" in r.text and "findet die App" in r.text
    r = _post(client, t, 5, aktion="einrichten", ordner_anlegen="nein")
    assert "Fertig" in r.text
    assert not (e.kundenarchiv / ORDNER / "20_Anamnese_Labor").exists()


def test_assistent_validiert_je_schritt(umgebung):
    client, _, pfade = umgebung
    t = archiv.token(ORDNER)
    r = _post(client, t, 1, vorname=" ")
    assert "Schritt 1 von 5" in r.text and 'role="alert"' in r.text
    r = _post(client, t, 2, geburtsdatum="kaputt")
    assert "Schritt 2 von 5" in r.text and "Geburtsdatum" in r.text
    r = _post(client, t, 3, buchstaben="SCH")  # part of the name 'Schulz'? no: 'SCHULZ' != 'SCH' -> allowed
    assert "Schritt 4 von 5" in r.text
    r = _post(client, t, 3, buchstaben="äbc")
    assert "Schritt 3 von 5" in r.text and "drei Buchstaben" in r.text
    r = _post(client, t, 4, ordner_anlegen="")
    assert "Schritt 4 von 5" in r.text and 'role="alert"' in r.text
    assert _kunden(pfade) == []


def test_alle_ordner_da(umgebung):
    client, e, _ = umgebung
    (e.kundenarchiv / ORDNER / "20_Anamnese_Labor").mkdir()
    r = _post(client, archiv.token(ORDNER), 3)
    assert "Schritt 4 von 5" in r.text and "Alle Ordner sind da." in r.text
    r = _post(client, archiv.token(ORDNER), 4)
    assert "Schritt 5 von 5" in r.text


def test_kein_ordnername_in_url(umgebung):
    client, e, _ = umgebung
    t = archiv.token(ORDNER)
    seiten = [client.get("/").text, client.get(f"/archiv/einrichten/{t}").text]
    seiten += [_post(client, t, s, ordner_anlegen="ja").text for s in (1, 2, 3, 4)]
    orte = []
    for s in seiten:
        orte += re.findall(r'(?:href|action|src)="([^"]*)"', s)
    for r in (client.post(f"/archiv/ausblenden/{t}", follow_redirects=False),
              client.post(f"/archiv/einblenden/{t}", follow_redirects=False)):
        orte.append(r.headers["location"])
    seiten.append(_post(client, t, 5, aktion="einrichten", ordner_anlegen="ja").text)
    orte += re.findall(r'(?:href|action|src)="([^"]*)"', seiten[-1])
    assert orte
    for o in orte:
        assert "schulz" not in o.lower() and "peter" not in o.lower()


def test_unbekanntes_token_404(umgebung):
    client, _, pfade = umgebung
    r = client.get("/archiv/einrichten/0123456789abcdef")
    assert r.status_code == 404 and "Diesen Ordner gibt es nicht mehr" in r.text and "Zurück zur Kundenliste" in r.text
    r = _post(client, "0123456789abcdef", 5, aktion="einrichten")
    assert r.status_code == 404 and _kunden(pfade) == []


def test_ordner_vergeben_zwischen_schritten(umgebung):
    client, e, pfade = umgebung
    t = archiv.token(ORDNER)
    assert "Schritt 5 von 5" in _post(client, t, 4, ordner_anlegen="ja").text
    # second tab: the same folder is set up meanwhile
    assert "Fertig" in _post(client, t, 5, aktion="einrichten", ordner_anlegen="ja").text
    vorher = _bild(e.kundenarchiv)
    r = _post(client, t, 5, aktion="einrichten", ordner_anlegen="ja", buchstaben="PSZ")
    assert r.status_code == 404 and "Diesen Ordner gibt es nicht mehr" in r.text
    assert len(_kunden(pfade)) == 1 and _bild(e.kundenarchiv) == vorher
    # folder removed in the Explorer between the steps
    (e.kundenarchiv / "Beispiel_Hans").mkdir()
    t2 = archiv.token("Beispiel_Hans")
    assert _post(client, t2, 1, vorname="Hans", nachname="Beispiel").status_code == 200
    shutil.rmtree(e.kundenarchiv / "Beispiel_Hans")
    r = _post(client, t2, 5, aktion="einrichten", vorname="Hans", nachname="Beispiel", buchstaben="HBX")
    assert r.status_code == 404 and len(_kunden(pfade)) == 1


def test_kuerzel_vorschau_mit_zahl(umgebung):
    client, _, pfade = umgebung
    conn = db.verbinden(pfade.db)
    try:
        db.kunde_anlegen(conn, "Paula", "Sch", date(1990, 1, 1), "w", buchstaben="PSC")
    finally:
        conn.close()
    t = archiv.token(ORDNER)
    r = _post(client, t, 2)
    assert "Schritt 3 von 5" in r.text and f"{date.today():%Y-%m}-" in r.text
    assert f"{date.today():%Y-%m}-PSC2" in r.text
    r = _post(client, t, 3, buchstaben="psc")
    assert f"{date.today():%Y-%m}-PSC2" in r.text
    r = _post(client, t, 3, vorname="Uwe", buchstaben="uwe")
    assert "Schritt 3 von 5" in r.text and "Teil des Namens" in r.text


def test_neuer_kunde_mit_passendem_ordner_fragt(umgebung):
    client, _, pfade = umgebung
    daten = {"vorname": "Peter", "nachname": "Schulz", "geburtsdatum": "1975-04-03", "geschlecht": "m",
             "buchstaben": ""}
    r = client.post("/kunden", data=daten, follow_redirects=False)
    assert r.status_code == 200 and "Diesen Ordner gibt es schon im Kundenarchiv. Einrichten?" in r.text
    assert f'action="/archiv/einrichten/{archiv.token(ORDNER)}"' in r.text and "Trotzdem neu anlegen" in r.text
    assert _kunden(pfade) == []
    r = client.post(f"/archiv/einrichten/{archiv.token(ORDNER)}",
                    data=dict(daten, schritt="1", aktion="weiter"))
    assert "Schritt 2 von 5" in r.text and 'value="1975-04-03"' in r.text
    r = client.post("/kunden", data=dict(daten, trotzdem="ja"), follow_redirects=False)
    assert r.status_code == 303 and len(_kunden(pfade)) == 1


def test_neuer_kunde_mit_kuerzel(umgebung):
    client, _, pfade = umgebung
    r = client.post("/kunden", data={"vorname": "Erika", "nachname": "Musterfrau", "geburtsdatum": "1981-08-12",
                                     "geschlecht": "w", "buchstaben": "emq"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/kunden/{date.today():%Y-%m}-EMQ")
    r = client.post("/kunden", data={"vorname": "Uwe", "nachname": "Weber", "geburtsdatum": "1981-08-12",
                                     "geschlecht": "m", "buchstaben": "uwe"})
    assert r.status_code == 200 and "Teil des Namens" in r.text and len(_kunden(pfade)) == 1


def test_neuer_kunde_kuerzel_vorschlag(umgebung):
    client, _, _ = umgebung
    seite = client.get("/").text
    # fixed year-month prefix in front of the editable letters, filled by the suggestion script
    assert f'<span class="kuerzel-fest">{date.today():%Y-%m}-</span>' in seite
    assert 'id="neu-buchstaben"' in seite and "kuerzel_vorschlag.js" in seite
    r = client.post("/kunden/kuerzel-vorschlag", data={"vorname": "Erika", "nachname": "Musterfrau"})
    assert r.json() == {"buchstaben": db.initialen("Erika", "Musterfrau")} == {"buchstaben": "EMU"}
    # suggestion never contains a name part (same rule as the server check)
    r = client.post("/kunden/kuerzel-vorschlag", data={"vorname": "Uwe", "nachname": "Weber"})
    assert db.kuerzel_fehler("Uwe", "Weber", r.json()["buchstaben"]) is None
    assert client.post("/kunden/kuerzel-vorschlag", data={"vorname": "Erika", "nachname": ""}).json() == {
        "buchstaben": ""}
    # names only in the body: there is no GET variant that would take them in the URL
    assert client.get("/kunden/kuerzel-vorschlag?vorname=Erika&nachname=Musterfrau").status_code in (404, 405)


def test_fehlender_eingang_frage_und_anlegen(umgebung):
    client, e, pfade = umgebung
    _post(client, archiv.token(ORDNER), 5, aktion="einrichten", ordner_anlegen="nein")
    (k,) = _kunden(pfade)
    seite = client.get(f"/kunden/{k.kunden_id}").text
    assert "Der Ordner 20_Anamnese_Labor fehlt. Anlegen?" in seite
    assert f'action="/kunden/{k.kunden_id}/fehlende-ordner"' in seite
    assert f"Bei {k.kunden_id} fehlt der Ordner 20_Anamnese_Labor" in client.get("/").text
    r = client.post(f"/kunden/{k.kunden_id}/fehlende-ordner", data={"ordner": "../boese"}, follow_redirects=False)
    assert r.status_code == 303 and not (e.kundenarchiv / "boese").exists()
    r = client.post(f"/kunden/{k.kunden_id}/fehlende-ordner", data={"ordner": "20_Anamnese_Labor"},
                    follow_redirects=False)
    assert r.status_code == 303 and ORDNER not in r.headers["location"]
    assert (e.kundenarchiv / ORDNER / "20_Anamnese_Labor").is_dir()
    assert list((e.kundenarchiv / ORDNER / "20_Anamnese_Labor").iterdir()) == []
    assert "fehlt. Anlegen?" not in client.get(f"/kunden/{k.kunden_id}").text


def test_fehlender_ordner_ohne_muster_eintrag(umgebung):
    client, e, pfade = umgebung
    shutil.rmtree(e.kundenarchiv / ORDNER / "30_Protokolle")
    shutil.rmtree(e.kundenarchiv / "00_Muster_Kunde" / "30_Protokolle")
    _post(client, archiv.token(ORDNER), 5, aktion="einrichten", ordner_anlegen="nein")
    (k,) = _kunden(pfade)
    assert "Der Ordner 30_Protokolle fehlt. Anlegen?" in client.get(f"/kunden/{k.kunden_id}").text
    client.post(f"/kunden/{k.kunden_id}/fehlende-ordner", data={"ordner": "30_Protokolle"})
    assert (e.kundenarchiv / ORDNER / "30_Protokolle").is_dir()


def test_word_ohne_protokolle_web(umgebung):
    client, e, pfade = umgebung
    shutil.rmtree(e.kundenarchiv / ORDNER / "30_Protokolle")
    _post(client, archiv.token(ORDNER), 5, aktion="einrichten", ordner_anlegen="nein")
    (k,) = _kunden(pfade)
    (pfade.claude_arbeit / k.kunden_id / "berichte" / "b.md").write_text(
        f"# Bericht {{{{{k.kunden_id}.NAME}}}}\n", encoding="utf-8")
    r = client.post("/echtdaten")
    assert "Der Ordner 30_Protokolle fehlt. Anlegen und Word hineinlegen?" in r.text
    assert not (e.kundenarchiv / ORDNER / "30_Protokolle").exists()
    r = client.post("/echtdaten/ablegen", data={"kunden_id": k.kunden_id, "datei": "b.docx"})
    assert r.status_code == 200 and (e.kundenarchiv / ORDNER / "30_Protokolle" / "b.docx").is_file()


def test_pflichtfenster_schluessel_im_hilfe_reset():
    js = (APP_DIR / "src" / "labor_app" / "web" / "static" / "hilfe.js").read_text(encoding="utf-8")
    for n in range(1, 6):
        assert f"pflichtfenster-archiv-{n}" in js
    pf = (APP_DIR / "src" / "labor_app" / "web" / "static" / "pflichtfenster.js").read_text(encoding="utf-8")
    assert '"pflichtfenster-"' in pf and '"cancel"' in pf and "showModal" in pf
