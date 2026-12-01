import shutil
import zipfile
from datetime import date, datetime, timedelta

import pytest
from docx import Document

from conftest import HEUTE
from labor_app import db, sicherung
from labor_app.einstellungen import Einstellungen
from labor_app.kunden import claude_ordner, neuer_kunde
from labor_app.rueckweg import berichte_einsetzen

JETZT = datetime(2026, 10, 28, 9, 30)


@pytest.fixture
def mit_daten(pfade):
    conn = db.verbinden(pfade.db)
    try:
        k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    finally:
        conn.close()
    md = claude_ordner(pfade, k.kunden_id) / "berichte" / "b.md"
    md.write_text("# Bericht {{2026-10-EMU.NAME}}\n\nFerritin niedrig.\n", encoding="utf-8")
    (pfade.dokumente / "x.txt").write_text("dokument", encoding="utf-8")
    return k


def test_sichern_enthaelt_tresor_und_claude_arbeit(pfade, mit_daten, tmp_path):
    zip_pfad = sicherung.sichern(pfade, tmp_path / "ziel", JETZT)
    assert zip_pfad.name == "Labor-Sicherung_2026-10-28_0930.zip"
    with zipfile.ZipFile(zip_pfad) as zf:
        namen = zf.namelist()
    assert "_tresor/labor.db" in namen and "_tresor/dokumente/x.txt" in namen
    assert "Claude_Arbeit/2026-10-EMU/berichte/b.md" in namen
    assert not any(n.startswith("/") or ".." in n for n in namen)


def test_sichern_ins_cloud_ziel_abgelehnt(pfade, mit_daten, tmp_path):
    ziel = tmp_path / "OneDrive" / "Sicherung"
    with pytest.raises(ValueError, match="Cloud"):
        sicherung.sichern(pfade, ziel, JETZT)
    assert not ziel.exists()


def test_rundreise_sichern_loeschen_wiederherstellen(pfade, mit_daten, tmp_path):
    zip_pfad = sicherung.sichern(pfade, tmp_path / "ziel", JETZT)
    # no name in the Cowork-visible part of the backup
    with zipfile.ZipFile(zip_pfad) as zf:
        for n in zf.namelist():
            if n.startswith("Claude_Arbeit/"):
                assert b"Musterfrau" not in zf.read(n) and b"Erika" not in zf.read(n)
                assert "Musterfrau" not in n
    shutil.rmtree(pfade.tresor)
    shutil.rmtree(pfade.claude_arbeit)
    sicherung.wiederherstellen(pfade, zip_pfad, JETZT)
    conn = db.verbinden(pfade.db)
    try:
        (e,) = berichte_einsetzen(pfade, conn)
    finally:
        conn.close()
    assert e.fehler == [] and e.ziel.exists()
    assert "Bericht Erika Musterfrau" in [p.text for p in Document(str(e.ziel)).paragraphs]
    for datei in pfade.claude_arbeit.rglob("*"):
        if datei.is_file():
            assert b"Musterfrau" not in datei.read_bytes()


def test_sicherung_aus_v3_wird_beim_oeffnen_v4(pfade, mit_daten, tmp_path):
    # a backup made by the v3 app: same files, database with user_version 3 and without the v4 table
    conn = db.verbinden(pfade.db)
    db.ausgeblendet_merken(conn, "Archiv_2019")
    conn.execute("DROP TABLE archiv_ausgeblendet")
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.close()
    zip_pfad = sicherung.sichern(pfade, tmp_path / "ziel", JETZT)
    shutil.rmtree(pfade.tresor)
    shutil.rmtree(pfade.claude_arbeit)
    sicherung.wiederherstellen(pfade, zip_pfad, JETZT)
    conn = db.verbinden(pfade.db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 5
        assert db.ausgeblendete(conn) == []
        assert db.kunde_laden(conn, mit_daten.kunden_id) is not None
    finally:
        conn.close()
    assert len(list(pfade.db.parent.glob("labor_vor_v4_*.db"))) == 1


def test_wiederherstellen_defektes_zip_aendert_nichts(pfade, mit_daten, tmp_path):
    zip_pfad = sicherung.sichern(pfade, tmp_path / "ziel", JETZT)
    roh = bytearray(zip_pfad.read_bytes())
    with zipfile.ZipFile(zip_pfad) as zf:  # flip one byte of a file's stored data, the directory stays intact
        info = zf.getinfo("_tresor/dokumente/x.txt")
    roh[info.header_offset + 30 + len(info.filename.encode()) + 2] ^= 0xFF
    defekt = tmp_path / "defekt.zip"
    defekt.write_bytes(bytes(roh))
    kein_zip = tmp_path / "kein.zip"
    kein_zip.write_bytes(b"das ist kein zip")
    db_vorher = pfade.db.read_bytes()
    for kaputt in (defekt, kein_zip):
        with pytest.raises(sicherung.SicherungDefekt):
            sicherung.wiederherstellen(pfade, kaputt, JETZT)
    assert pfade.db.read_bytes() == db_vorher
    assert (pfade.dokumente / "x.txt").exists()
    assert not (pfade.tresor.parent / "_sicherung").exists()


def test_wiederherstellen_zip_slip_abgelehnt(pfade, mit_daten, tmp_path):
    zip_pfad = sicherung.sichern(pfade, tmp_path / "ziel", JETZT)
    boese = tmp_path / "boese.zip"
    shutil.copy(zip_pfad, boese)
    with zipfile.ZipFile(boese, "a") as zf:
        zf.writestr("../boese.txt", "x")
    with pytest.raises(sicherung.SicherungDefekt):
        sicherung.wiederherstellen(pfade, boese, JETZT)
    assert not (pfade.tresor.parent / "boese.txt").exists()
    assert (pfade.dokumente / "x.txt").exists()


def test_wiederherstellen_legt_vorher_sicherung_an(pfade, mit_daten, tmp_path):
    zip_pfad = sicherung.sichern(pfade, tmp_path / "ziel", JETZT)
    (pfade.dokumente / "neu.txt").write_text("nach der Sicherung", encoding="utf-8")
    auto = sicherung.wiederherstellen(pfade, zip_pfad, JETZT)
    assert auto.parent == pfade.tresor.parent / "_sicherung" and auto.exists()
    sicherung.pruefen(auto)
    with zipfile.ZipFile(auto) as zf:
        assert "_tresor/dokumente/neu.txt" in zf.namelist()
    assert not (pfade.dokumente / "neu.txt").exists()  # restored state
    assert (pfade.dokumente / "x.txt").exists()
    assert not list(pfade.tresor.parent.glob("*.alt")) and not list(pfade.tresor.parent.glob("*.neu"))


@pytest.mark.parametrize("name", ["_tresor", "Claude_Arbeit"])
def test_wiederherstellen_wurzelname_als_datei_vor_auto_sicherung_abgelehnt(pfade, mit_daten, tmp_path, name):
    zip_pfad = sicherung.sichern(pfade, tmp_path / "ziel", JETZT)
    boese = tmp_path / "boese.zip"
    shutil.copy(zip_pfad, boese)
    with zipfile.ZipFile(boese, "a") as zf:
        zf.writestr(name, "x")
    with pytest.raises(sicherung.SicherungDefekt):
        sicherung.wiederherstellen(pfade, boese, JETZT)
    assert not (pfade.tresor.parent / "_sicherung").exists()
    assert (pfade.dokumente / "x.txt").exists()


def test_erinnerung_nach_7_tagen(tmp_path):
    e = Einstellungen(kundenarchiv=tmp_path, labordaten=tmp_path)
    assert sicherung.erinnerung(None, JETZT) is None
    assert sicherung.erinnerung(e, JETZT)  # never backed up
    e.sicherung_zuletzt = (JETZT - timedelta(days=6)).isoformat()
    assert sicherung.erinnerung(e, JETZT) is None
    e.sicherung_zuletzt = (JETZT - timedelta(days=8)).isoformat()
    assert sicherung.erinnerung(e, JETZT)


def _client(tmp_path, pfade, monkeypatch, **kw):
    from fastapi.testclient import TestClient

    from conftest import TEST_HOSTS
    from labor_app.web.app import create_app

    monkeypatch.setenv("LABOR_EINSTELLUNGEN", str(tmp_path / "einst" / "einstellungen.json"))
    e = Einstellungen(kundenarchiv=tmp_path, labordaten=tmp_path / "05_LABOR")
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=e, **kw)), e


def test_seite_ziel_cloud_abgelehnt_und_sichern(tmp_path, pfade, monkeypatch):
    ziel = tmp_path / "usb"
    waehl = {"pfad": tmp_path / "OneDrive" / "x"}
    client, e = _client(tmp_path, pfade, monkeypatch, ordner_waehler=lambda t, s: waehl["pfad"])
    assert client.get("/sicherung").status_code == 200
    assert "noch keine Sicherung" in client.get("/").text
    r = client.post("/sicherung/ziel", follow_redirects=True)
    assert "Cloud" in r.text and e.sicherung_ziel is None
    waehl["pfad"] = ziel
    client.post("/sicherung/ziel")
    assert e.sicherung_ziel == ziel
    client.post("/sicherung/jetzt")
    assert e.sicherung_zuletzt and len(list(ziel.glob("Labor-Sicherung_*.zip"))) == 1
    assert "noch keine Sicherung" not in client.get("/").text
