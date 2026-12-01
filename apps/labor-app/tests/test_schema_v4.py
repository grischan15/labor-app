import sqlite3
from datetime import date

import pytest

from labor_app import db
from conftest import HEUTE


def _v3_db(pfad):
    """A database as the v3 app left it: v3 schema, one customer with a folder."""
    c = sqlite3.connect(pfad)
    c.executescript(db.SCHEMA + db.SCHEMA_V3)
    c.execute("INSERT INTO kunde VALUES ('2026-09-EMU','Erika','Musterfrau','1981-08-12','w',"
              "'2026-09-01T10:00:00','Musterfrau_Erika')")
    c.execute("PRAGMA user_version = 3")
    c.commit()
    c.close()


def test_frische_db_hat_v4_tabelle(pfade):
    conn = db.verbinden(pfade.db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert db.ausgeblendete(conn) == []
    finally:
        conn.close()
    assert not list(pfade.db.parent.glob("labor_vor_v4_*.db"))


def test_v3_db_wird_v4_mit_sicherung(pfade):
    _v3_db(pfade.db)
    conn = db.verbinden(pfade.db)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION  # v3 -> v4 -> v5
        sicherungen = list(pfade.db.parent.glob("labor_vor_v4_*.db"))
        assert len(sicherungen) == 1
        assert len(sicherungen[0].stem) == len("labor_vor_v4_20261028_101500")
        alt = sqlite3.connect(sicherungen[0])
        assert alt.execute("PRAGMA user_version").fetchone()[0] == 3
        alt.close()
        k = db.kunde_laden(conn, "2026-09-EMU")
        assert k.name == "Erika Musterfrau" and k.kundenordner == "Musterfrau_Erika"
        assert [x.kunden_id for x in db.kunden_liste(conn)] == ["2026-09-EMU"]
        assert db.ausgeblendete(conn) == []
    finally:
        conn.close()
    db.verbinden(pfade.db).close()  # no second migration or backup
    assert len(list(pfade.db.parent.glob("labor_vor_v4_*.db"))) == 1


def test_v4_migration_wiederholbar(pfade):
    conn = db.verbinden(pfade.db)
    db.ausgeblendet_merken(conn, "Archiv_2019")
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.close()
    c = db.verbinden(pfade.db)
    assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert db.ausgeblendete(c) == ["Archiv_2019"]
    c.close()


def test_ausgeblendet_rundreise(pfade):
    conn = db.verbinden(pfade.db)
    try:
        db.ausgeblendet_merken(conn, "B_Ordner")
        db.ausgeblendet_merken(conn, "A_Ordner")
        db.ausgeblendet_merken(conn, "A_Ordner")  # twice is fine
        assert db.ausgeblendete(conn) == ["A_Ordner", "B_Ordner"]
        db.ausgeblendet_entfernen(conn, "A_Ordner")
        db.ausgeblendet_entfernen(conn, "gibt_es_nicht")
        assert db.ausgeblendete(conn) == ["B_Ordner"]
    finally:
        conn.close()


@pytest.mark.parametrize("buchstaben,fehlerhaft", [
    ("ab", True), ("abcd", True), ("a1c", True), ("äbc", True), ("", True),
    ("max", True), ("MAX", True),("psc", False), (" psc ", False), ("MXX", False),
])
def test_kuerzel_fehler(buchstaben, fehlerhaft):
    fehler = db.kuerzel_fehler("Max", "Muster", buchstaben)
    assert (fehler is not None) == fehlerhaft
    if fehler:
        assert isinstance(fehler, str) and fehler.endswith(".")


def test_kuerzel_fehler_namensteil_satz():
    assert "Namen" in db.kuerzel_fehler("Max", "Muster", "max")


def test_kunde_mit_eigenem_kuerzel(pfade):
    conn = db.verbinden(pfade.db)
    try:
        a = db.kunde_anlegen(conn, "Peter", "Schulz", date(1970, 3, 4), "m", heute=HEUTE, buchstaben="psc")
        b = db.kunde_anlegen(conn, "Paula", "Schuster", date(1971, 3, 4), "w", heute=HEUTE, buchstaben="PSC")
        assert (a.kunden_id, b.kunden_id) == ("2026-10-PSC", "2026-10-PSC2")
        assert db.neue_kunden_id(conn, "Peter", "Schulz", HEUTE, buchstaben="psc") == "2026-10-PSC3"
        with pytest.raises(ValueError, match="Namen"):
            db.kunde_anlegen(conn, "Uwe", "Schulz", date(1970, 3, 4), "m", heute=HEUTE, buchstaben="UWE")
        assert len(db.kunden_liste(conn)) == 2
    finally:
        conn.close()
