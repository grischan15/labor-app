from datetime import date

import pytest

from labor_app import db
from labor_app.db import ID_REGEX, NEUE_ID, alte_ids, initialen
from conftest import HEUTE
from labor_app.kunden import claude_ordner, fertig_ordner, neuer_kunde, ordnername


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


def test_schema_version(conn):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 5


def test_ids_jahr_monat_initialen(conn):
    a = db.kunde_anlegen(conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", heute=HEUTE)
    b = db.kunde_anlegen(conn, "Max", "Testmann", date(1975, 2, 3), "m", heute=HEUTE)
    assert (a.kunden_id, b.kunden_id) == ("2026-10-EMU", "2026-10-MTE")
    assert db.kunde_laden(conn, "2026-10-EMU") == a
    assert [k.kunden_id for k in db.kunden_liste(conn)] == ["2026-10-EMU", "2026-10-MTE"]
    assert a.name == "Erika Musterfrau"


@pytest.mark.parametrize("vorname,nachname,geb,g", [
    ("", "X", date(1980, 1, 1), "w"),
    ("A", "  ", date(1980, 1, 1), "w"),
    ("A", "B", date(1980, 1, 1), "x"),
    ("A", "B", date(2999, 1, 1), "m"),
])
def test_ungueltige_kunden(conn, vorname, nachname, geb, g):
    with pytest.raises(ValueError):
        db.kunde_anlegen(conn, vorname, nachname, geb, g)


def test_dokument_crud(conn):
    k = db.kunde_anlegen(conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", heute=HEUTE)
    d = db.dokument_anlegen(conn, "abc", k.kunden_id, "text")
    assert d.status == "neu"
    db.dokument_aktualisieren(conn, "abc", status="bereit", vorlage="Labor A Basis", probendatum="2025-03-14")
    d2 = db.dokument_laden(conn, "abc")
    assert (d2.status, d2.vorlage, d2.probendatum) == ("bereit", "Labor A Basis", "2025-03-14")
    assert [x.dokument_id for x in db.dokumente_von(conn, k.kunden_id)] == ["abc"]
    with pytest.raises(ValueError):
        db.dokument_aktualisieren(conn, "abc", kunden_id="2026-10-ZZZ")


def test_neuer_kunde_legt_ordner_an_ohne_namen_in_claude_arbeit(pfade, conn):
    k = neuer_kunde(pfade, conn, "Jürgen", "Müller-Lüdenscheidt", date(1970, 5, 1), "m", HEUTE)
    assert ordnername(k) == "Mueller_Luedenscheidt_Juergen_2026-10-JMU"
    assert (claude_ordner(pfade, k.kunden_id) / "anonym").is_dir()
    assert (claude_ordner(pfade, k.kunden_id) / "berichte").is_dir()
    assert fertig_ordner(pfade, k).is_dir()
    alle = [str(p) for p in pfade.claude_arbeit.rglob("*")]
    assert alle and not any("ller" in p or "rgen" in p for p in alle)


@pytest.mark.parametrize("vn,nn,erwartet", [
    ("Johanna", "Jonas", "JJO"), ("Oerjan", "Mueller", "OMU"), ("Li", "Wu", "LWU"), ("Anna Maria", "von Berg", "AVO"),
    ("Ann", "Li", "ALI"), ("X", "Y", "XYX"), ("Uwe", "Weber", "UWB"), ("Ben", "Endres", "BED"), ("Uwe", "We", "UWX"),
    ("Jan-Hendrik", "Anders", "JAD"), ("Uwe-Jens", "Weber", "UWB"),
])
def test_initialen(vn, nn, erwartet):
    assert initialen(vn, nn) == erwartet


def test_doppelung_haengt_zaehler_an(conn):
    ids = [db.kunde_anlegen(conn, "Johanna", "Jonas", date(1980, 1, 1), "w", heute=HEUTE).kunden_id for _ in range(3)]
    assert ids == ["2026-10-JJO", "2026-10-JJO2", "2026-10-JJO3"]


def test_naechster_monat_beginnt_ohne_zaehler(conn):
    db.kunde_anlegen(conn, "Johanna", "Jonas", date(1980, 1, 1), "w", heute=HEUTE)
    k = db.kunde_anlegen(conn, "Johanna", "Jonas", date(1980, 1, 1), "w", heute=date(2026, 11, 2))
    assert k.kunden_id == "2026-11-JJO"


def test_kunde_anlegen_nutzt_monat_von_heute(conn):
    k = db.kunde_anlegen(conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", heute=date(2026, 10, 17))
    assert k.kunden_id.startswith("2026-10-")


def test_neue_id_muster():
    assert NEUE_ID.fullmatch("2026-10-JJO2")
    assert not NEUE_ID.fullmatch("K0001") and not NEUE_ID.fullmatch("2026-10-15")


def test_id_regex_fuer_pfade():
    assert ID_REGEX.fullmatch("K0001") and ID_REGEX.fullmatch("2026-10-JJO")
    assert not ID_REGEX.fullmatch("../x")


def test_alte_ids(conn):
    conn.execute("INSERT INTO kunde (kunden_id, vorname, nachname, geburtsdatum, geschlecht, angelegt) "
                 "VALUES ('K0001','A','B','1980-01-01','w','2026-01-01')")
    db.kunde_anlegen(conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", heute=HEUTE)
    assert alte_ids(conn) == ["K0001"]
