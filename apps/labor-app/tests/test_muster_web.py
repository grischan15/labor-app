"""Training a lab without a customer (sample report): pages, upload, delete, and the table wizard for samples."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import SYNTH_DIR, TEST_HOSTS
from labor_app import db, kundenkreis, waechter
from labor_app.einstellungen import Einstellungen
from labor_app.web.app import create_app
from test_assistent import einteilung_e

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))


@pytest.fixture
def archiv_ordner(tmp_path):
    ordner = tmp_path / "Kunden"
    ordner.mkdir()
    return ordner


@pytest.fixture
def client(pfade, archiv_ordner, tmp_path):
    e = Einstellungen(kundenarchiv=archiv_ordner, labordaten=tmp_path / "LABOR")
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=e))


def _alle_dateien(ordner):
    return sorted(p.relative_to(ordner).as_posix() for p in ordner.rglob("*"))


def _pdf(stamm="labor_e"):
    return (SYNTH_DIR / f"{stamm}.pdf").read_bytes()


def _formular(stamm="labor_e", **aenderungen):
    k = WAHR[stamm]["kunde"]
    geb = date.fromisoformat(k["geburtsdatum"])
    daten = {"vorname": k["vorname"], "nachname": k["nachname"], "geburtsdatum": f"{geb:%d.%m.%Y}"}
    daten.update(aenderungen)
    return daten


def anlegen(client, stamm="labor_e", **aenderungen):
    return client.post("/labore/anlernen", data=_formular(stamm, **aenderungen),
                       files={"datei": (f"{stamm}.pdf", _pdf(stamm), "application/pdf")}, follow_redirects=False)


def _conn(client):
    return db.verbinden(client.app.state.pfade.db)


def _echter_kunde(client, stamm="labor_e"):
    r = client.post("/kunden", data=WAHR[stamm]["kunde"], follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"].rsplit("/", 1)[1]


def _echter_bericht(client) -> str:
    kid = _echter_kunde(client)
    r = client.post(f"/kunden/{kid}/dokumente", files={"datei": ("labor_e.pdf", _pdf(), "application/pdf")},
                    follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"].split("?")[0].rsplit("/", 1)[1]


def test_seite_mit_pflichtfenster_und_formular(client):
    r = client.get("/labore/anlernen")
    assert r.status_code == 200
    assert "data-pflichtfenster" in r.text and "Was du tust" in r.text and "Warum" in r.text
    assert "Verstanden" in r.text
    assert "Name und Geburtsdatum der Person im Musterbericht" in r.text
    assert "genau diese Angaben schwarz werden" in r.text
    assert "mit dem Musterbericht gelöscht" in r.text
    for feld in ('name="datei"', 'name="vorname"', 'name="nachname"', 'name="geburtsdatum"'):
        assert feld in r.text
    assert "Offene Musterberichte" not in r.text  # nothing open yet


def test_menue_hat_labor_anlernen(client):
    r = client.get("/")
    assert 'href="/labore/anlernen"' in r.text and "Labor anlernen (ohne Kunde)" in r.text


def test_anlegen_legt_muster_und_bericht_an_ohne_ordner(client, pfade, archiv_ordner, monkeypatch):
    aufrufe = []
    monkeypatch.setattr(waechter, "kopie_in_eingang", lambda *a, **k: aufrufe.append(a) or "abgelegt")
    claude_vorher = _alle_dateien(pfade.claude_arbeit)
    fertig_vorher = _alle_dateien(pfade.fertig)
    r = anlegen(client)
    assert r.status_code == 303
    ziel = r.headers["location"]
    assert ziel.startswith("/dokumente/") and ziel.endswith("/anlernen")
    dokument_id = ziel.split("/")[2]
    conn = _conn(client)
    try:
        dok = db.dokument_laden(conn, dokument_id)
        assert dok is not None and kundenkreis.ist_muster(conn, dok.kunden_id)
        kunde = db.kunde_laden(conn, dok.kunden_id)
        k = WAHR["labor_e"]["kunde"]
        assert (kunde.vorname, kunde.nachname, kunde.geburtsdatum) == (
            k["vorname"], k["nachname"], date.fromisoformat(k["geburtsdatum"]))
        assert kundenkreis.echte(conn) == []
    finally:
        conn.close()
    assert aufrufe == []  # no copy into an intake folder
    assert _alle_dateien(pfade.claude_arbeit) == claude_vorher
    assert _alle_dateien(pfade.fertig) == fertig_vorher
    assert _alle_dateien(archiv_ordner) == []
    assert (pfade.dokumente / dokument_id / "original.pdf").is_file()
    # the sample person is in no customer list
    assert dok.kunden_id not in client.get("/").text


@pytest.mark.parametrize("aenderung", [{"geburtsdatum": "1981-08-12"}, {"geburtsdatum": "31.02.1981"},
                                       {"vorname": " "}, {"nachname": ""}, {"geburtsdatum": "01.01.2999"}])
def test_anlegen_ungueltige_angaben_legt_nichts_an(client, aenderung):
    r = anlegen(client, **aenderung)
    assert r.status_code == 400
    conn = _conn(client)
    try:
        assert kundenkreis.muster_liste(conn) == []
    finally:
        conn.close()


def test_anlegen_keine_pdf_legt_nichts_an(client, pfade):
    r = client.post("/labore/anlernen", data=_formular(),
                    files={"datei": ("x.pdf", b"kein pdf", "application/pdf")}, follow_redirects=False)
    assert r.status_code == 400 and "keine PDF" in r.text
    conn = _conn(client)
    try:
        assert kundenkreis.muster_liste(conn) == []
    finally:
        conn.close()
    assert not any(pfade.dokumente.iterdir())


def test_offene_musterberichte_liste_mit_loeschen(client):
    dokument_id = anlegen(client).headers["location"].split("/")[2]
    r = client.get("/labore/anlernen")
    assert "Offene Musterberichte" in r.text
    assert f'action="/labore/anlernen/{dokument_id}/loeschen"' in r.text
    assert f'href="/labore/anlernen/{dokument_id}"' in r.text


def test_loeschen_entfernt_zeile_bericht_originale(client, pfade):
    dokument_id = anlegen(client).headers["location"].split("/")[2]
    conn = _conn(client)
    try:
        kid = db.dokument_laden(conn, dokument_id).kunden_id
    finally:
        conn.close()
    r = client.post(f"/labore/anlernen/{dokument_id}/loeschen", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/labore/anlernen")
    conn = _conn(client)
    try:
        assert db.kunde_laden(conn, kid) is None and db.dokument_laden(conn, dokument_id) is None
    finally:
        conn.close()
    assert not (pfade.dokumente / dokument_id).exists()
    assert "Offene Musterberichte" not in client.get("/labore/anlernen").text
    assert client.get(f"/labore/anlernen/{dokument_id}").status_code == 404


def test_loeschen_echter_kunde_404(client, pfade):
    dokument_id = _echter_bericht(client)
    conn = _conn(client)
    try:
        kid = db.dokument_laden(conn, dokument_id).kunden_id
    finally:
        conn.close()
    assert client.post(f"/labore/anlernen/{dokument_id}/loeschen").status_code == 404
    assert client.get(f"/labore/anlernen/{dokument_id}").status_code == 404
    assert client.post(f"/labore/anlernen/{'0' * 32}/loeschen").status_code == 404
    assert client.post("/labore/anlernen/kaputt/loeschen").status_code == 404
    conn = _conn(client)
    try:
        assert db.kunde_laden(conn, kid) is not None and db.dokument_laden(conn, dokument_id) is not None
    finally:
        conn.close()
    assert (pfade.dokumente / dokument_id / "original.pdf").is_file()


def test_vorlage_gespeichert_seite(client):
    dokument_id = anlegen(client).headers["location"].split("/")[2]
    r = client.get(f"/labore/anlernen/{dokument_id}")
    assert r.status_code == 200
    assert "Vorlage gespeichert" in r.text
    assert "Weitere Vorlage an diesem Bericht anlernen" in r.text
    assert "Fertig – Musterbericht löschen" in r.text
    assert f'action="/labore/anlernen/{dokument_id}/loeschen"' in r.text
    assert f'href="/dokumente/{dokument_id}/schwaerzen"' in r.text or \
        f'href="/dokumente/{dokument_id}/anlernen"' in r.text


def test_assistent_meldet_muster(client):
    dokument_id = anlegen(client).headers["location"].split("/")[2]
    assert client.get(f"/api/dokumente/{dokument_id}/assistent").json()["muster"] is True
    echt_id = _echter_bericht(client)
    assert client.get(f"/api/dokumente/{echt_id}/assistent").json()["muster"] is False


def test_tabelle_speichern_bei_muster_weiter_zur_anlernseite(client, pfade):
    dokument_id = anlegen(client).headers["location"].split("/")[2]
    r = client.post(f"/api/dokumente/{dokument_id}/assistent/speichern",
                    json={"einteilung": einteilung_e(), "einmalig": False})
    assert r.status_code == 200 and r.json() == {"weiter": f"/labore/anlernen/{dokument_id}"}
    assert len(list(pfade.vorlagen.glob("*.json"))) == 1
    # after a table template, the other way (PDF) is offered
    seite = client.get(f"/labore/anlernen/{dokument_id}").text
    assert f'href="/dokumente/{dokument_id}/schwaerzen"' in seite


def test_einmalige_tabellen_vorlage_bei_muster_400(client, pfade):
    dokument_id = anlegen(client).headers["location"].split("/")[2]
    conn = _conn(client)
    try:
        vorher = db.dokument_laden(conn, dokument_id)
    finally:
        conn.close()
    r = client.post(f"/api/dokumente/{dokument_id}/assistent/speichern",
                    json={"einteilung": einteilung_e(), "einmalig": True})
    assert r.status_code == 400 and "Musterbericht" in r.json()["fehler"][0]["text"]
    assert not list(pfade.vorlagen.glob("*.json"))
    conn = _conn(client)
    try:
        assert db.dokument_laden(conn, dokument_id) == vorher
    finally:
        conn.close()
