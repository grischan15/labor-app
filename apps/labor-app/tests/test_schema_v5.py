import shutil
import sqlite3
from datetime import date, datetime

from labor_app import db, kundenkreis, sicherung

JETZT = datetime(2026, 11, 20, 9, 30)


def _v4_db(pfad):
    """A database as the v4 app left it: v4 schema (no kunde.muster), one customer with a folder."""
    c = sqlite3.connect(pfad)
    c.executescript(db.SCHEMA + db.SCHEMA_V3 + db.SCHEMA_V4)
    c.execute("INSERT INTO kunde VALUES ('2026-09-EMU','Erika','Musterfrau','1981-08-12','w',"
              "'2026-09-01T10:00:00','Musterfrau_Erika')")
    c.execute("INSERT INTO dokument (dokument_id, kunden_id, quelle, status, importiert) "
              "VALUES ('d1','2026-09-EMU','x.pdf','neu','2026-09-01T10:00:00')")
    c.execute("PRAGMA user_version = 4")
    c.commit()
    c.close()


def test_frische_db_ist_v5(pfade):
    conn = db.verbinden(pfade.db)
    try:
        assert db.SCHEMA_VERSION == 5
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 5
        k = db.kunde_anlegen(conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", heute=date(2026, 11, 20))
        assert k.muster is False
    finally:
        conn.close()
    assert not list(pfade.db.parent.glob("labor_vor_v5_*.db"))  # nothing to back up for a fresh database


def test_v4_db_wird_v5_mit_sicherung(pfade):
    _v4_db(pfade.db)
    conn = db.verbinden(pfade.db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 5
        sicherungen = list(pfade.db.parent.glob("labor_vor_v5_*.db"))
        assert len(sicherungen) == 1
        alt = sqlite3.connect(sicherungen[0])
        assert alt.execute("PRAGMA user_version").fetchone()[0] == 4
        assert "muster" not in {r[1] for r in alt.execute("PRAGMA table_info(kunde)")}
        alt.close()
        assert conn.execute("SELECT muster FROM kunde WHERE kunden_id = '2026-09-EMU'").fetchone()[0] == 0
        k = db.kunde_laden(conn, "2026-09-EMU")
        assert k.muster is False and k.kundenordner == "Musterfrau_Erika"
        assert [x.kunden_id for x in kundenkreis.echte(conn)] == ["2026-09-EMU"]
        assert db.dokument_laden(conn, "d1").kunden_id == "2026-09-EMU"
    finally:
        conn.close()
    db.verbinden(pfade.db).close()  # no second migration or backup
    assert len(list(pfade.db.parent.glob("labor_vor_v5_*.db"))) == 1


def test_v5_migration_wiederholbar(pfade):
    conn = db.verbinden(pfade.db)
    m = kundenkreis.muster_anlegen(conn, "Mia", "Probe", date(1990, 1, 1))
    conn.execute("PRAGMA user_version = 4")  # column already there: the step must not fail
    conn.commit()
    conn.close()
    c = db.verbinden(pfade.db)
    try:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 5
        assert kundenkreis.ist_muster(c, m.kunden_id)
    finally:
        c.close()


def test_sicherung_aus_v4_wird_wiederhergestellt_und_migriert(pfade, tmp_path):
    _v4_db(pfade.db)
    zip_pfad = sicherung.sichern(pfade, tmp_path / "ziel", JETZT)
    shutil.rmtree(pfade.tresor)
    shutil.rmtree(pfade.claude_arbeit)
    sicherung.wiederherstellen(pfade, zip_pfad, JETZT)
    conn = db.verbinden(pfade.db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 5
        k = db.kunde_laden(conn, "2026-09-EMU")
        assert k is not None and k.muster is False
        assert [x.kunden_id for x in kundenkreis.echte(conn)] == ["2026-09-EMU"]
    finally:
        conn.close()
    assert len(list(pfade.db.parent.glob("labor_vor_v5_*.db"))) == 1
