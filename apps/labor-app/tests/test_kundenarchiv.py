from datetime import date

import pytest

from labor_app import db, kundenarchiv
from labor_app.einstellungen import Einstellungen
from labor_app.kunden import neuer_kunde

from conftest import HEUTE


@pytest.fixture
def conn(tmp_path):
    c = db.verbinden(tmp_path / "t.db")
    yield c
    c.close()


@pytest.fixture
def archiv(tmp_path):
    a = tmp_path / "Kunden"
    a.mkdir()
    return a


def _einst(archiv, tmp_path):
    return Einstellungen(kundenarchiv=archiv, labordaten=tmp_path / "LABOR")


def _kunde(conn, vorname="Jörg", nachname="Müller"):
    return db.kunde_anlegen(conn, vorname, nachname, date(1980, 1, 2), "m", HEUTE)


def test_kandidat_tolerant(conn, archiv):
    (archiv / "Müller_Jörg").mkdir()
    (archiv / "00_Muster_Kunde").mkdir()
    (archiv / "Meier_Anna").mkdir()
    k = _kunde(conn, "Joerg", "Mueller")
    assert kundenarchiv.kandidaten(archiv, k, set()) == ["Müller_Jörg"]


def test_vergebener_ordner_kein_kandidat(conn, archiv):
    (archiv / "Mueller_Joerg").mkdir()
    k = _kunde(conn, "Joerg", "Mueller")
    assert kundenarchiv.kandidaten(archiv, k, {"Mueller_Joerg"}) == []


def test_aus_muster_kopiert_unterordner(conn, archiv):
    muster = archiv / "00_Muster_Kunde"
    (muster / "30_Protokolle").mkdir(parents=True)
    (muster / "readme.txt").write_text("x", encoding="utf-8")
    k = _kunde(conn)
    name = kundenarchiv.aus_muster_anlegen(archiv, "00_Muster_Kunde", k)
    assert name == "Müller_Jörg"
    assert (archiv / name / "30_Protokolle").is_dir()
    assert (archiv / name / "readme.txt").read_text(encoding="utf-8") == "x"


def test_aus_muster_ueberschreibt_nicht(conn, archiv):
    (archiv / "00_Muster_Kunde").mkdir()
    (archiv / "00_Muster_Kunde" / "neu.txt").write_text("m", encoding="utf-8")
    k = _kunde(conn)
    ziel = archiv / "Müller_Jörg"
    ziel.mkdir()
    (ziel / "alt.txt").write_text("a", encoding="utf-8")
    assert kundenarchiv.aus_muster_anlegen(archiv, "00_Muster_Kunde", k) == "Müller_Jörg"
    assert not (ziel / "neu.txt").exists()
    assert (ziel / "alt.txt").read_text(encoding="utf-8") == "a"


def test_aus_muster_ohne_muster_leerer_ordner(conn, archiv):
    name = kundenarchiv.aus_muster_anlegen(archiv, "gibt-es-nicht", _kunde(conn))
    assert (archiv / name).is_dir() and not list((archiv / name).iterdir())


def test_verknuepfung_nur_mit_zuordnung(conn, archiv, tmp_path):
    e = _einst(archiv, tmp_path)
    k = _kunde(conn)
    aufrufe = []
    claude = tmp_path / "Claude_Arbeit" / k.kunden_id
    kundenarchiv.verknuepfung_sicherstellen(e, k, claude, lambda lnk, ziel: aufrufe.append((lnk, ziel)))
    assert aufrufe == []
    (archiv / "Müller_Jörg").mkdir()
    db.kundenordner_setzen(conn, k.kunden_id, "Müller_Jörg")
    k = db.kunde_laden(conn, k.kunden_id)
    kundenarchiv.verknuepfung_sicherstellen(e, k, claude, lambda lnk, ziel: aufrufe.append((lnk, ziel)))
    assert aufrufe == [(archiv / "Müller_Jörg" / "40_Claude.lnk", claude)]


def test_cowork_anleitung_ohne_namen_und_nicht_ueberschrieben(tmp_path):
    ordner = tmp_path / "2026-10-JMU"
    kundenarchiv.cowork_anleitung_schreiben(ordner, "2026-10-JMU")
    text = (ordner / "CLAUDE.md").read_text(encoding="utf-8")
    assert "{{2026-10-JMU.VORNAME}}" in text and "{ID}" not in text
    assert "Müller" not in text and "Jörg" not in text
    (ordner / "CLAUDE.md").write_text("eigene", encoding="utf-8")
    kundenarchiv.cowork_anleitung_schreiben(ordner, "2026-10-JMU")
    assert (ordner / "CLAUDE.md").read_text(encoding="utf-8") == "eigene"


def test_neuer_kunde_ohne_kandidat_legt_aus_muster_an(conn, archiv, pfade, tmp_path):
    (archiv / "00_Muster_Kunde" / "30_Protokolle").mkdir(parents=True)
    e = _einst(archiv, tmp_path)
    aufrufe = []
    k = neuer_kunde(pfade, conn, "Jörg", "Müller", date(1980, 1, 2), "m", HEUTE, e=e,
                    schreiber=lambda lnk, ziel: aufrufe.append((lnk, ziel)))
    assert k.kundenordner == "Müller_Jörg"
    assert (archiv / "Müller_Jörg" / "30_Protokolle").is_dir()
    assert len(aufrufe) == 1
    assert (pfade.claude_arbeit / k.kunden_id / "CLAUDE.md").is_file()


def test_neuer_kunde_mit_kandidat_ordnet_nicht_still_zu(conn, archiv, pfade, tmp_path):
    (archiv / "Mueller_Joerg").mkdir()
    e = _einst(archiv, tmp_path)
    aufrufe = []
    k = neuer_kunde(pfade, conn, "Joerg", "Mueller", date(1980, 1, 2), "m", HEUTE, e=e,
                    schreiber=lambda lnk, ziel: aufrufe.append(1))
    assert k.kundenordner is None and aufrufe == []
    assert db.kunde_laden(conn, k.kunden_id).kundenordner is None


def test_neuer_kunde_ohne_einstellungen_wie_bisher(conn, pfade):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    assert k.kundenordner is None
    assert (pfade.claude_arbeit / k.kunden_id / "anonym").is_dir()


def test_aus_muster_ohne_archiv_root_legt_nichts_an(conn, tmp_path):
    fehlt = tmp_path / "gibt-es-nicht"
    with pytest.raises(ValueError, match="gibt es nicht"):
        kundenarchiv.aus_muster_anlegen(fehlt, "00_Muster_Kunde", _kunde(conn))
    assert not fehlt.exists()


def test_verknuepfung_fehler_wird_gemeldet(conn, archiv, tmp_path):
    e = _einst(archiv, tmp_path)
    k = _kunde(conn)
    (archiv / "Müller_Jörg").mkdir()
    db.kundenordner_setzen(conn, k.kunden_id, "Müller_Jörg")
    k = db.kunde_laden(conn, k.kunden_id)

    def kaputt(lnk, ziel):
        raise OSError("kein Zugriff")

    fehler = kundenarchiv.verknuepfung_sicherstellen(e, k, tmp_path / "c", kaputt)
    assert fehler and "erneut" in fehler
    assert kundenarchiv.verknuepfung_sicherstellen(e, k, tmp_path / "c", lambda lnk, ziel: None) is None


def test_cowork_wurzel_regeln_angelegt_und_nicht_ueberschrieben(tmp_path):
    arbeit = tmp_path / "Claude_Arbeit"
    kundenarchiv.cowork_wurzel_schreiben(arbeit)
    text = (arbeit / "CLAUDE.md").read_text(encoding="utf-8")
    assert "Genau ein Kuerzel" in text and "berichte" in text
    (arbeit / "CLAUDE.md").write_text("eigene", encoding="utf-8")
    kundenarchiv.cowork_wurzel_schreiben(arbeit)
    assert (arbeit / "CLAUDE.md").read_text(encoding="utf-8") == "eigene"
