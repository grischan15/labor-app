import sqlite3
from datetime import date

import pytest

from labor_app import db
from conftest import HEUTE

V2_SCHEMA = """
CREATE TABLE kunde (
  kunden_id    TEXT PRIMARY KEY,
  vorname      TEXT NOT NULL,
  nachname     TEXT NOT NULL,
  geburtsdatum TEXT NOT NULL,
  geschlecht   TEXT NOT NULL CHECK (geschlecht IN ('m','w','d')),
  angelegt     TEXT NOT NULL
);
CREATE TABLE dokument (
  dokument_id  TEXT PRIMARY KEY,
  kunden_id    TEXT NOT NULL REFERENCES kunde(kunden_id),
  vorlage      TEXT,
  quelle       TEXT NOT NULL,
  probendatum  TEXT,
  status       TEXT NOT NULL,
  ausgabe      TEXT,
  importiert   TEXT NOT NULL
);
"""


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


def _kunde(conn, vorname="Erika", nachname="Musterfrau"):
    return db.kunde_anlegen(conn, vorname, nachname, date(1981, 8, 12), "w", heute=HEUTE)


def _alte_db(pfad, version):
    c = sqlite3.connect(pfad)
    c.executescript(V2_SCHEMA)
    c.execute("INSERT INTO kunde VALUES ('2026-09-EMU','Erika','Musterfrau','1981-08-12','w','2026-09-01T10:00:00')")
    c.execute("INSERT INTO dokument VALUES ('d1','2026-09-EMU',NULL,'x.pdf',NULL,'neu',NULL,'2026-09-01T10:00:00')")
    c.execute(f"PRAGMA user_version = {version}")
    c.commit()
    c.close()


def test_frische_db_hat_v3_spalten(conn, pfade):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    k = _kunde(conn)
    assert k.kundenordner is None
    d = db.dokument_anlegen(conn, "abc", k.kunden_id, "x.pdf")
    assert d.datei_hash is None
    assert not list(pfade.db.parent.glob("labor_vor_v3_*.db"))  # nothing to back up for a fresh database


@pytest.mark.parametrize("version", [1, 2])
def test_v2_db_wird_migriert_mit_sicherung(pfade, version):
    _alte_db(pfade.db, version)
    conn = db.verbinden(pfade.db)
    try:
        sicherungen = list(pfade.db.parent.glob("labor_vor_v3_*.db"))
        assert len(sicherungen) == 1
        assert len(sicherungen[0].stem) == len("labor_vor_v3_20261028_101500")
        alt = sqlite3.connect(sicherungen[0])
        assert alt.execute("PRAGMA user_version").fetchone()[0] == version
        assert alt.execute("SELECT COUNT(*) FROM kunde").fetchone()[0] == 1
        alt.close()
        # v1/v2 -> v3 -> v4 -> v5 in one open; the v4 step backs up the freshly migrated v3 file
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        v4 = list(pfade.db.parent.glob("labor_vor_v4_*.db"))
        assert len(v4) == 1
        alt = sqlite3.connect(v4[0])
        assert alt.execute("PRAGMA user_version").fetchone()[0] == 3
        alt.close()
        k = db.kunde_laden(conn, "2026-09-EMU")
        assert k.name == "Erika Musterfrau" and k.kundenordner is None
        assert db.dokument_laden(conn, "d1").datei_hash is None
        assert db.eingesetzt_hash(conn, "x") is None and not db.ist_ignoriert(conn, "h")
    finally:
        conn.close()
    # a second open does not migrate (or back up) again
    db.verbinden(pfade.db).close()
    assert len(list(pfade.db.parent.glob("labor_vor_v3_*.db"))) == 1
    assert len(list(pfade.db.parent.glob("labor_vor_v4_*.db"))) == 1


def test_v1_db_alte_ids_bleiben_lesbar(pfade):
    c = sqlite3.connect(pfade.db)
    c.executescript(V2_SCHEMA)
    c.execute("INSERT INTO kunde VALUES ('K0001','Erika','Musterfrau','1981-08-12','w','2026-01-01T10:00:00')")
    c.execute("PRAGMA user_version = 1")
    c.commit()
    c.close()
    conn = db.verbinden(pfade.db)
    assert db.alte_ids(conn) == ["K0001"]
    assert db.kunde_laden(conn, "K0001").kundenordner is None
    conn.close()


def test_migration_ist_wiederholbar_bei_vorhandenen_spalten(conn, pfade):
    # a v3 database whose version was reset (e.g. by tests or an old id migration) must open without error
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    c = db.verbinden(pfade.db)
    assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    c.close()


def test_ordner_nur_einmal_vergeben(conn):
    a = _kunde(conn)
    b = _kunde(conn, "Max", "Testmann")
    db.kundenordner_setzen(conn, a.kunden_id, "Musterfrau_Erika")
    assert db.kunde_laden(conn, a.kunden_id).kundenordner == "Musterfrau_Erika"
    assert db.kunde_mit_ordner(conn, "Musterfrau_Erika") == a.kunden_id
    with pytest.raises(ValueError, match=f"Ordner gehoert schon zu {a.kunden_id}"):
        db.kundenordner_setzen(conn, b.kunden_id, "Musterfrau_Erika")
    assert db.kunde_laden(conn, b.kunden_id).kundenordner is None
    db.kundenordner_setzen(conn, a.kunden_id, "Musterfrau_Erika")  # same customer again: fine
    db.kundenordner_setzen(conn, a.kunden_id, None)
    assert db.kunde_mit_ordner(conn, "Musterfrau_Erika") is None
    db.kundenordner_setzen(conn, b.kunden_id, "Musterfrau_Erika")
    assert db.kunde_mit_ordner(conn, "Musterfrau_Erika") == b.kunden_id
    assert db.kunde_mit_ordner(conn, "gibt_es_nicht") is None


def test_ordner_eindeutig_auch_in_der_db(conn):
    a = _kunde(conn)
    b = _kunde(conn, "Max", "Testmann")
    conn.execute("UPDATE kunde SET kundenordner = 'X' WHERE kunden_id = ?", (a.kunden_id,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE kunde SET kundenordner = 'X' WHERE kunden_id = ?", (b.kunden_id,))


def test_datei_hash(conn):
    a = _kunde(conn)
    b = _kunde(conn, "Max", "Testmann")
    db.dokument_anlegen(conn, "d1", a.kunden_id, "x.pdf")
    db.datei_hash_setzen(conn, "d1", "h1")
    assert db.dokument_laden(conn, "d1").datei_hash == "h1"
    assert db.dokument_mit_hash(conn, a.kunden_id, "h1").dokument_id == "d1"
    assert db.dokument_mit_hash(conn, b.kunden_id, "h1") is None
    assert db.dokument_mit_hash(conn, a.kunden_id, "h2") is None


def test_eingesetzt_rundreise(conn):
    assert db.eingesetzt_hash(conn, "2026-10-EMU/bericht.md") is None
    db.eingesetzt_merken(conn, "2026-10-EMU/bericht.md", "h1", "Protokolle/bericht.docx")
    assert db.eingesetzt_hash(conn, "2026-10-EMU/bericht.md") == "h1"
    db.eingesetzt_merken(conn, "2026-10-EMU/bericht.md", "h2", "Protokolle/bericht.docx")
    assert db.eingesetzt_hash(conn, "2026-10-EMU/bericht.md") == "h2"
    row = conn.execute("SELECT ziel, zeit FROM eingesetzt WHERE quelle = ?", ("2026-10-EMU/bericht.md",)).fetchone()
    assert row["ziel"] == "Protokolle/bericht.docx" and row["zeit"]


def test_ignoriert(conn):
    k = _kunde(conn)
    assert not db.ist_ignoriert(conn, "h1")
    db.ignoriert_merken(conn, "h1", k.kunden_id)
    db.ignoriert_merken(conn, "h1", k.kunden_id)  # twice is fine
    assert db.ist_ignoriert(conn, "h1")
    assert not db.ist_ignoriert(conn, "h2")


def test_kunde_entfernen_raeumt_alles(conn):
    a = _kunde(conn)
    b = _kunde(conn, "Max", "Testmann")
    db.kundenordner_setzen(conn, a.kunden_id, "Ordner_A")
    for did, kid in (("d1", a.kunden_id), ("d2", a.kunden_id), ("d3", b.kunden_id)):
        db.dokument_anlegen(conn, did, kid, "x.pdf")
    db.eingesetzt_merken(conn, f"{a.kunden_id}/bericht.md", "h1", "z1")
    db.eingesetzt_merken(conn, f"{a.kunden_id}/unter/b2.md", "h2", "z2")
    db.eingesetzt_merken(conn, f"{b.kunden_id}/bericht.md", "h3", "z3")
    db.eingesetzt_merken(conn, f"{a.kunden_id}X/bericht.md", "h4", "z4")  # other id with the same start
    db.ignoriert_merken(conn, "i1", a.kunden_id)
    db.ignoriert_merken(conn, "i2", b.kunden_id)

    weg = db.kunde_entfernen(conn, a.kunden_id)

    assert sorted(weg) == ["d1", "d2"]
    assert db.kunde_laden(conn, a.kunden_id) is None
    assert db.kunde_mit_ordner(conn, "Ordner_A") is None
    assert db.dokumente_von(conn, a.kunden_id) == []
    assert db.eingesetzt_hash(conn, f"{a.kunden_id}/bericht.md") is None
    assert db.eingesetzt_hash(conn, f"{a.kunden_id}/unter/b2.md") is None
    assert db.eingesetzt_hash(conn, f"{b.kunden_id}/bericht.md") == "h3"
    assert db.eingesetzt_hash(conn, f"{a.kunden_id}X/bericht.md") == "h4"
    assert not db.ist_ignoriert(conn, "i1") and db.ist_ignoriert(conn, "i2")
    assert [d.dokument_id for d in db.dokumente_von(conn, b.kunden_id)] == ["d3"]
    assert db.kunde_laden(conn, b.kunden_id) is not None


def test_kunde_entfernen_mit_like_zeichen_in_id(conn):
    # LIKE wildcards in an (old) id must not delete other customers' rows
    conn.execute("INSERT INTO kunde (kunden_id, vorname, nachname, geburtsdatum, geschlecht, angelegt) "
                 "VALUES ('K_1','A','B','1980-01-01','w','2026-01-01')")
    conn.commit()
    db.eingesetzt_merken(conn, "KX1/bericht.md", "h", "z")
    db.eingesetzt_merken(conn, "K_1/bericht.md", "h", "z")
    db.kunde_entfernen(conn, "K_1")
    assert db.eingesetzt_hash(conn, "KX1/bericht.md") == "h"
    assert db.eingesetzt_hash(conn, "K_1/bericht.md") is None
