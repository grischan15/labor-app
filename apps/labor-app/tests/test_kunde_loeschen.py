import shutil
from datetime import date

import pytest
from fastapi.testclient import TestClient

from labor_app import db
from labor_app.einstellungen import Einstellungen
from labor_app.kunden import (claude_ordner, fertig_ordner, kunde_loeschen, neuer_kunde, originale_ordner,
                              originale_spiegeln)
from labor_app.web.app import create_app

from conftest import HEUTE, TEST_HOSTS

NACHNAME = "Zimmermannsen"
VORNAME = "Quirinus"


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


@pytest.fixture
def einst(tmp_path):
    archiv = tmp_path / "Kunden"
    (archiv / "00_Muster_Kunde" / "30_Protokolle").mkdir(parents=True)
    return Einstellungen(kundenarchiv=archiv, labordaten=tmp_path / "LABOR")


def _schreiber(lnk, ziel):
    lnk.write_text(str(ziel), encoding="utf-8")


def _aufbau(pfade, conn, einst):
    """A customer with a document, mirrored original, finished folder, Cowork folder and customer folder."""
    kunde = neuer_kunde(pfade, conn, VORNAME, NACHNAME, date(1980, 1, 2), "m", HEUTE, e=einst, schreiber=_schreiber)
    dok_id = "a" * 32
    ordner = pfade.dokumente / dok_id
    ordner.mkdir(parents=True)
    (ordner / "original.pdf").write_bytes(b"%PDF-1.4 synthetic")
    conn.execute("INSERT INTO dokument (dokument_id, kunden_id, quelle, status, importiert) VALUES (?, ?, ?, ?, ?)",
                 (dok_id, kunde.kunden_id, "bericht.pdf", "neu", "2026-10-17T10:00:00"))
    conn.commit()
    originale_spiegeln(pfade, conn, kunde)
    (fertig_ordner(pfade, kunde) / "auswertung.docx").write_bytes(b"x")
    (claude_ordner(pfade, kunde.kunden_id) / "anonym" / "bericht.md").write_text("anonym", encoding="utf-8")
    kunde = db.kunde_laden(conn, kunde.kunden_id)
    k_ordner = einst.kundenarchiv / kunde.kundenordner
    (k_ordner / "10_Admin").mkdir(exist_ok=True)
    (k_ordner / "10_Admin" / "vertrag.txt").write_text("v", encoding="utf-8")
    (k_ordner / "30_Protokolle" / "auswertung.docx").write_bytes(b"w")
    return kunde, dok_id, k_ordner


def test_loeschen_entfernt_app_daten(pfade, conn, einst):
    kunde, dok_id, _ = _aufbau(pfade, conn, einst)
    original, fertig = originale_ordner(pfade, kunde), fertig_ordner(pfade, kunde)
    assert original.is_dir() and fertig.is_dir()
    kunde_loeschen(pfade, conn, kunde.kunden_id, einst)
    assert db.kunde_laden(conn, kunde.kunden_id) is None
    assert db.dokument_laden(conn, dok_id) is None
    assert not (pfade.dokumente / dok_id).exists()
    assert not original.exists()
    assert not fertig.exists()
    assert not claude_ordner(pfade, kunde.kunden_id).exists()


def test_loeschen_laesst_kundenarchiv_bis_auf_lnk(pfade, conn, einst):
    kunde, _, k_ordner = _aufbau(pfade, conn, einst)
    lnk = k_ordner / f"{einst.verknuepfung}.lnk"
    assert lnk.exists()
    kunde_loeschen(pfade, conn, kunde.kunden_id, einst)
    assert not lnk.exists()
    assert (k_ordner / "10_Admin" / "vertrag.txt").read_text(encoding="utf-8") == "v"
    assert (k_ordner / "30_Protokolle" / "auswertung.docx").read_bytes() == b"w"


def test_loeschfehler_wird_gemeldet(pfade, conn, einst, monkeypatch):
    kunde, _, _ = _aufbau(pfade, conn, einst)
    fertig = fertig_ordner(pfade, kunde)
    echt = shutil.rmtree

    def rmtree(pfad, *a, **k):
        if pfad == fertig:
            raise PermissionError("gesperrt")
        return echt(pfad, *a, **k)

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    assert kunde_loeschen(pfade, conn, kunde.kunden_id, einst) == [str(fertig)]
    assert not claude_ordner(pfade, kunde.kunden_id).exists()


def test_loeschen_ohne_einstellungen_und_ohne_ordner(pfade, conn):
    kunde = neuer_kunde(pfade, conn, VORNAME, NACHNAME, date(1980, 1, 2), "m", HEUTE)
    kunde_loeschen(pfade, conn, kunde.kunden_id, None)
    assert db.kunde_laden(conn, kunde.kunden_id) is None


def test_falsche_bestaetigung_loescht_nichts(pfade, conn, einst):
    kunde, dok_id, k_ordner = _aufbau(pfade, conn, einst)
    conn.close()
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=einst,
                                   verknuepfung_schreiber=_schreiber))
    r = client.post(f"/kunden/{kunde.kunden_id}/loeschen", data={"bestaetigung": "falsch"}, follow_redirects=False)
    assert r.status_code == 303 and "fehler=" in r.headers["location"]
    c = db.verbinden(pfade.db)
    try:
        assert db.kunde_laden(c, kunde.kunden_id) is not None
    finally:
        c.close()
    assert claude_ordner(pfade, kunde.kunden_id).is_dir()
    assert (pfade.dokumente / dok_id).is_dir()
    assert (k_ordner / f"{einst.verknuepfung}.lnk").exists()


def test_route_loescht_mit_richtiger_bestaetigung(pfade, conn, einst):
    kunde, _, _ = _aufbau(pfade, conn, einst)
    conn.close()
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=einst,
                                   verknuepfung_schreiber=_schreiber))
    r = client.post(f"/kunden/{kunde.kunden_id}/loeschen", data={"bestaetigung": kunde.kunden_id},
                    follow_redirects=True)
    assert r.status_code == 200
    assert f"Lösche auch das Cowork-Projekt {kunde.kunden_id}" in r.text
    assert "Sicherungen enthalten den Kunden weiter." in r.text
    assert client.get(f"/kunden/{kunde.kunden_id}").status_code == 404


def test_leak_suche_nach_loeschen_leer(pfade, conn, einst):
    kunde, _, _ = _aufbau(pfade, conn, einst)
    kunde_loeschen(pfade, conn, kunde.kunden_id, einst)
    namen = (NACHNAME.lower(), VORNAME.lower())
    for wurzel in (pfade.tresor, pfade.claude_arbeit, pfade.fertig):
        for p in wurzel.rglob("*"):
            assert not any(n in str(p.relative_to(wurzel)).lower() for n in namen), p
            if p.is_file() and p != pfade.db and p.suffix != ".db":
                inhalt = p.read_bytes().lower()
                assert not any(n.encode() in inhalt for n in namen), p
    for tabelle in ("kunde", "dokument", "eingesetzt", "ignoriert"):
        zeilen = [tuple(r) for r in conn.execute(f"SELECT * FROM {tabelle}")]
        assert not any(n in str(z).lower() for z in zeilen for n in namen)
