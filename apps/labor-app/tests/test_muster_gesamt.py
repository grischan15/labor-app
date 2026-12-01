"""Whole-picture test of the sample person: next to a real customer it shows up on no list, no release goes
through with a sample report, and nothing reaches Claude_Arbeit."""
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import HEUTE, SYNTH_DIR, TEST_HOSTS
from labor_app import archiv, db, kundenkreis, rueckweg, zu_tun
from labor_app.einstellungen import Einstellungen
from labor_app.kunden import neuer_kunde
from labor_app.web.app import create_app

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))
MUSTER_KUNDE = WAHR["labor_e"]["kunde"]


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


def _conn(client):
    return db.verbinden(client.app.state.pfade.db)


@pytest.fixture
def lage(client, pfade, archiv_ordner):
    """A real customer (own name, a report) and a sample person with a sample report."""
    conn = _conn(client)
    try:
        echt = neuer_kunde(pfade, conn, "Quirin", "Zebrowski", date(1975, 2, 3), "m", HEUTE)
        db.dokument_anlegen(conn, "a" * 32, echt.kunden_id, "echt.pdf")
        db.kundenordner_setzen(conn, echt.kunden_id, "Zebrowski_Quirin")
    finally:
        conn.close()
    (archiv_ordner / "Zebrowski_Quirin").mkdir()
    (pfade.claude_arbeit / echt.kunden_id / "berichte").mkdir(parents=True, exist_ok=True)
    (pfade.claude_arbeit / echt.kunden_id / "berichte" / "b.md").write_text("# Bericht\n", encoding="utf-8")
    k = MUSTER_KUNDE
    geb = date.fromisoformat(k["geburtsdatum"])
    r = client.post("/labore/anlernen",
                    data={"vorname": k["vorname"], "nachname": k["nachname"], "geburtsdatum": f"{geb:%d.%m.%Y}"},
                    files={"datei": ("labor_e.pdf", (SYNTH_DIR / "labor_e.pdf").read_bytes(), "application/pdf")},
                    follow_redirects=False)
    assert r.status_code == 303
    muster_dok = r.headers["location"].split("/")[2]
    conn = _conn(client)
    try:
        muster_id = db.dokument_laden(conn, muster_dok).kunden_id
    finally:
        conn.close()
    return {"echt": echt, "echt_dok": "a" * 32, "muster_id": muster_id, "muster_dok": muster_dok}


def _ohne_muster(text: str, lage) -> None:
    assert lage["muster_id"] not in text
    assert MUSTER_KUNDE["nachname"] not in text


def test_startseite_zeigt_nur_den_echten_kunden(client, lage):
    text = client.get("/").text
    assert lage["echt"].kunden_id in text and "Zebrowski" in text
    _ohne_muster(text, lage)


def test_zu_tun_zaehlt_nur_echte(client, pfade, lage):
    conn = _conn(client)
    try:
        z = zu_tun.berechnen(conn, pfade, None, kundenkreis.echte(conn), [], [])
    finally:
        conn.close()
    assert z.pruefung_offen == 1
    assert z.naechster == f"/dokumente/{lage['echt_dok']}"


def test_vorlagen_und_echtdaten_zeigen_kein_muster(client, pfade, lage):
    for url in ("/vorlagen", "/echtdaten"):
        r = client.get(url)
        assert r.status_code == 200, url
        _ohne_muster(r.text, lage)
    conn = _conn(client)
    try:
        assert [s.kunde.kunden_id for s in rueckweg.uebersicht(pfade, conn)] == [lage["echt"].kunden_id]
    finally:
        conn.close()


def test_archiv_abgleich_und_id_hinweis_nur_echt(client, lage):
    conn = _conn(client)
    try:
        assert archiv._zugeordnet(conn) == {archiv._norm("Zebrowski_Quirin")}
        assert db.alte_ids(conn) == []
    finally:
        conn.close()
    _ohne_muster(client.get("/").text, lage)


def test_jede_freigabe_route_lehnt_das_muster_ab(client, pfade, lage):
    dok = lage["muster_dok"]
    vorher = _alle_dateien(pfade.claude_arbeit)
    fertig_vorher = _alle_dateien(pfade.fertig)

    r = client.post(f"/dokumente/{dok}/freigeben", follow_redirects=False)  # table path
    assert r.status_code == 303 and "freigabe_fehler" in r.headers["location"]
    assert "freigegeben=" not in r.headers["location"]

    r = client.post(f"/api/dokumente/{dok}/pdf/freigeben", json={"bestaetigt_risiko": True})  # PDF path
    assert r.status_code == 409 and r.json()["fehler"] == kundenkreis.MUSTER_GESPERRT

    conn = _conn(client)
    try:
        assert db.dokument_laden(conn, dok).status != "freigegeben"
    finally:
        conn.close()
    assert _alle_dateien(pfade.claude_arbeit) == vorher
    assert _alle_dateien(pfade.fertig) == fertig_vorher


def test_claude_arbeit_bleibt_ohne_muster(client, pfade, lage):
    namen = {p.name for p in pfade.claude_arbeit.iterdir()}
    assert lage["muster_id"] not in namen
    assert not any(lage["muster_id"] in p for p in _alle_dateien(pfade.claude_arbeit))
    assert not any(lage["muster_id"] in p for p in _alle_dateien(pfade.fertig))
