import shutil
from datetime import date

import pytest

from labor_app import archiv, db, kunden, kundenarchiv
from labor_app.einstellungen import Einstellungen

from conftest import HEUTE


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


@pytest.fixture
def e(tmp_path):
    a = tmp_path / "Kunden"
    a.mkdir()
    return Einstellungen(kundenarchiv=a, labordaten=tmp_path / "LABOR")


def _kunde(conn, vorname="Max", nachname="Muster"):
    return db.kunde_anlegen(conn, vorname, nachname, date(1980, 1, 2), "m", heute=HEUTE)


def _muster(e):
    m = e.kundenarchiv / e.muster
    (m / "20_Anamnese_Labor" / "alt").mkdir(parents=True)
    (m / "30_Protokolle").mkdir()
    (m / "vorlage.docx").write_bytes(b"muster")
    return m


# --- token and name suggestion ----------------------------------------------------------------------------------

def test_token_stabil_und_ohne_namen():
    t = archiv.token("Schulz_Peter")
    assert len(t) == 16 and all(c in "0123456789abcdef" for c in t)
    assert "schulz" not in t.lower()
    assert archiv.token("Schulz_Peter") == t
    assert archiv.token("Meier_Anna") != t


def test_name_vorschlag():
    assert archiv.name_vorschlag("Schulz_Peter") == ("Peter", "Schulz")
    assert archiv.name_vorschlag("Mueller-Luedenscheidt_Hans_Peter") == ("Hans Peter", "Mueller-Luedenscheidt")
    assert archiv.name_vorschlag("ABC") == ("", "ABC")
    assert archiv.name_vorschlag("Schulz__Peter") == ("Peter", "Schulz")
    assert archiv.name_vorschlag("Müller_Jörg") == ("Jörg", "Müller")


# --- listing ----------------------------------------------------------------------------------------------------

def test_uneingerichtete_ohne_muster_unterstrich_zugeordnete_ausgeblendete(e, conn):
    for name in ("00_Muster_Kunde", "_alt", "Muster_Max", "Schulz_Peter", "Archiv_2019"):
        (e.kundenarchiv / name).mkdir()
    (e.kundenarchiv / "notiz.txt").write_text("x", encoding="utf-8")
    k = _kunde(conn)
    db.kundenordner_setzen(conn, k.kunden_id, "Muster_Max")
    db.ausgeblendet_merken(conn, "Archiv_2019")
    liste = archiv.uneingerichtete(e, conn)
    assert [o.name for o in liste] == ["Schulz_Peter"]
    o = liste[0]
    assert (o.vorname, o.nachname, o.token) == ("Peter", "Schulz", archiv.token("Schulz_Peter"))
    assert [o.name for o in archiv.ausgeblendet_liste(e, conn)] == ["Archiv_2019"]


def test_uneingerichtete_sortiert_und_ohne_00(e, conn):
    for name in ("b_Zweite", "00_Vorlagen", "A_Erste", "C_Dritte"):
        (e.kundenarchiv / name).mkdir()
    assert [o.name for o in archiv.uneingerichtete(e, conn)] == ["A_Erste", "b_Zweite", "C_Dritte"]


def test_uneingerichtete_ohne_archiv(tmp_path, conn):
    e = Einstellungen(kundenarchiv=tmp_path / "fehlt", labordaten=tmp_path / "LABOR")
    assert archiv.uneingerichtete(e, conn) == []
    assert archiv.ausgeblendet_liste(e, conn) == []
    assert archiv.finden(e, conn, archiv.token("x")) is None


def test_ausgeblendet_liste_nur_vorhandene(e, conn):
    (e.kundenarchiv / "Archiv_2019").mkdir()
    db.ausgeblendet_merken(conn, "Archiv_2019")
    db.ausgeblendet_merken(conn, "Weg_Ordner")
    assert [o.name for o in archiv.ausgeblendet_liste(e, conn)] == ["Archiv_2019"]


def test_finden(e, conn):
    (e.kundenarchiv / "Schulz_Peter").mkdir()
    (e.kundenarchiv / "Archiv_2019").mkdir()
    db.ausgeblendet_merken(conn, "Archiv_2019")
    assert archiv.finden(e, conn, archiv.token("Schulz_Peter")).name == "Schulz_Peter"
    assert archiv.finden(e, conn, archiv.token("Archiv_2019")) is None
    assert archiv.finden(e, conn, archiv.token("Archiv_2019"), auch_ausgeblendet=True).name == "Archiv_2019"
    assert archiv.finden(e, conn, "0000000000000000") is None
    assert archiv.finden(e, conn, archiv.token(e.muster)) is None


# --- missing folders --------------------------------------------------------------------------------------------

def test_fehlende_ordner_alle_ebenen_nur_ordner(e):
    _muster(e)
    (e.kundenarchiv / "Schulz_Peter" / "30_Protokolle").mkdir(parents=True)
    assert archiv.fehlende_ordner(e, "Schulz_Peter") == ["20_Anamnese_Labor", "20_Anamnese_Labor/alt"]


def test_fehlende_ordner_ohne_muster(e):
    (e.kundenarchiv / "Schulz_Peter").mkdir()
    assert archiv.fehlende_ordner(e, "Schulz_Peter") == []


def test_fehlende_ordner_unzulaessiger_name(e):
    _muster(e)
    assert archiv.fehlende_ordner(e, "..") == []
    assert archiv.fehlende_ordner(e, "a/b") == []
    assert archiv.fehlende_ordner(e, "gibt_es_nicht") == []


def test_ordner_anlegen_ueberschreibt_nie_und_kopiert_keine_dateien(e, tmp_path):
    _muster(e)
    kunde = e.kundenarchiv / "Schulz_Peter"
    (kunde / "30_Protokolle").mkdir(parents=True)
    (kunde / "30_Protokolle" / "bericht.docx").write_bytes(b"eigener Inhalt")
    offen = archiv.ordner_anlegen(e, "Schulz_Peter", ["20_Anamnese_Labor", "20_Anamnese_Labor/alt",
                                                      "30_Protokolle", "../x", "neu_erfunden"])
    assert offen == []
    assert (kunde / "20_Anamnese_Labor" / "alt").is_dir()
    assert not list((kunde / "20_Anamnese_Labor" / "alt").iterdir())
    assert (kunde / "30_Protokolle" / "bericht.docx").read_bytes() == b"eigener Inhalt"
    assert not (kunde / "vorlage.docx").exists()
    assert not (e.kundenarchiv / "x").exists() and not (tmp_path / "x").exists()
    assert not (kunde / "neu_erfunden").exists()
    assert archiv.fehlende_ordner(e, "Schulz_Peter") == []


def test_ordner_anlegen_meldet_nicht_angelegte(e):
    _muster(e)
    kunde = e.kundenarchiv / "Schulz_Peter"
    kunde.mkdir()
    (kunde / "20_Anamnese_Labor").write_bytes(b"eine Datei mit Ordnernamen")
    offen = archiv.ordner_anlegen(e, "Schulz_Peter", archiv.fehlende_ordner(e, "Schulz_Peter"))
    assert offen == ["20_Anamnese_Labor", "20_Anamnese_Labor/alt"]
    assert (kunde / "20_Anamnese_Labor").read_bytes() == b"eine Datei mit Ordnernamen"
    assert (kunde / "30_Protokolle").is_dir()


def test_benoetigte_fehlen(e, conn):
    k = _kunde(conn)
    assert archiv.benoetigte_fehlen(e, k) == []
    (e.kundenarchiv / "Muster_Max" / "30_Protokolle").mkdir(parents=True)
    db.kundenordner_setzen(conn, k.kunden_id, "Muster_Max")
    k = db.kunde_laden(conn, k.kunden_id)
    assert archiv.benoetigte_fehlen(e, k) == ["20_Anamnese_Labor"]
    (e.kundenarchiv / "Muster_Max" / "20_Anamnese_Labor").mkdir()
    assert archiv.benoetigte_fehlen(e, k) == []


# --- kunde_einrichten -------------------------------------------------------------------------------------------

def _texte(ordner):
    for p in ordner.rglob("*"):
        yield p.name
        if p.is_file():
            yield p.read_text(encoding="utf-8", errors="ignore")


def test_kunde_einrichten_kuerzel_und_zuordnung(e, conn, pfade):
    (e.kundenarchiv / "Schulz_Peter" / "20_Anamnese_Labor").mkdir(parents=True)
    (e.kundenarchiv / "Schulz_Peter" / "30_Protokolle").mkdir()
    aufrufe = []
    kunde, warnungen = kunden.kunde_einrichten(
        pfade, conn, e, archiv.token("Schulz_Peter"), "Peter", "Schulz", date(1970, 3, 4), "m", "psc",
        fehlende_anlegen=False, schreiber=lambda lnk, ziel: aufrufe.append((lnk, ziel)), heute=HEUTE)
    assert kunde.kunden_id == "2026-10-PSC"
    assert kunde.kundenordner == "Schulz_Peter"
    assert db.kunde_laden(conn, "2026-10-PSC").kundenordner == "Schulz_Peter"
    claude = pfade.claude_arbeit / "2026-10-PSC"
    assert (claude / "CLAUDE.md").is_file()
    assert (claude / "anonym").is_dir() and (claude / "berichte").is_dir()
    assert not any("schulz" in t.lower() for t in _texte(pfade.claude_arbeit))
    assert aufrufe == [(e.kundenarchiv / "Schulz_Peter" / "40_Claude.lnk", claude)]
    assert warnungen == []
    assert archiv.uneingerichtete(e, conn) == []


def test_kunde_einrichten_legt_fehlende_an_und_warnt(e, conn, pfade):
    _muster(e)
    (e.kundenarchiv / "Schulz_Peter").mkdir()
    kunde, warnungen = kunden.kunde_einrichten(
        pfade, conn, e, archiv.token("Schulz_Peter"), "Peter", "Schulz", date(1970, 3, 4), "m", "PSC",
        fehlende_anlegen=True, schreiber=lambda lnk, ziel: None, heute=HEUTE)
    assert (e.kundenarchiv / "Schulz_Peter" / "20_Anamnese_Labor" / "alt").is_dir()
    assert not (e.kundenarchiv / "Schulz_Peter" / "vorlage.docx").exists()
    assert warnungen == []


def test_kunde_einrichten_ohne_anlegen_warnt_vor_fehlendem_eingang(e, conn, pfade):
    _muster(e)
    (e.kundenarchiv / "Schulz_Peter").mkdir()

    def kaputt(lnk, ziel):
        raise OSError("kein Zugriff")

    kunde, warnungen = kunden.kunde_einrichten(
        pfade, conn, e, archiv.token("Schulz_Peter"), "Peter", "Schulz", date(1970, 3, 4), "m", "PSC",
        fehlende_anlegen=False, schreiber=kaputt, heute=HEUTE)
    assert kunde.kundenordner == "Schulz_Peter"
    assert not (e.kundenarchiv / "Schulz_Peter" / "20_Anamnese_Labor").exists()
    assert len(warnungen) == 3
    assert any("Verknüpfung" in w for w in warnungen)
    assert any("20_Anamnese_Labor" in w for w in warnungen)
    assert any("30_Protokolle" in w for w in warnungen)


def test_kunde_einrichten_ordner_weg_legt_nichts_an(e, conn, pfade):
    (e.kundenarchiv / "Schulz_Peter").mkdir()
    t = archiv.token("Schulz_Peter")
    (e.kundenarchiv / "Schulz_Peter").rmdir()
    with pytest.raises(ValueError, match="Diesen Ordner gibt es nicht mehr"):
        kunden.kunde_einrichten(pfade, conn, e, t, "Peter", "Schulz", date(1970, 3, 4), "m", "PSC",
                                fehlende_anlegen=True, schreiber=lambda lnk, ziel: None, heute=HEUTE)
    assert db.kunden_liste(conn) == []
    assert not list(pfade.claude_arbeit.iterdir())


def test_kunde_einrichten_ordner_schon_vergeben(e, conn, pfade):
    (e.kundenarchiv / "Schulz_Peter").mkdir()
    t = archiv.token("Schulz_Peter")
    k = _kunde(conn)
    db.kundenordner_setzen(conn, k.kunden_id, "Schulz_Peter")
    with pytest.raises(ValueError, match="gehoert schon einem Kunden"):
        kunden.kunde_einrichten(pfade, conn, e, t, "Peter", "Schulz", date(1970, 3, 4), "m", "PSC",
                                fehlende_anlegen=True, schreiber=lambda lnk, ziel: None, heute=HEUTE)
    assert [x.kunden_id for x in db.kunden_liste(conn)] == [k.kunden_id]


@pytest.mark.parametrize("buchstaben,vorname,geb", [
    ("uwe", "Uwe", date(1970, 3, 4)),       # name part
    ("AB", "Peter", date(1970, 3, 4)),      # too short
    ("PSC", "", date(1970, 3, 4)),          # first name missing
    ("PSC", "Peter", date(2999, 1, 1)),     # birth date in the future
])
def test_kunde_einrichten_ungueltig_legt_nichts_an(e, conn, pfade, buchstaben, vorname, geb):
    _muster(e)
    (e.kundenarchiv / "Schulz_Peter").mkdir()
    with pytest.raises(ValueError):
        kunden.kunde_einrichten(pfade, conn, e, archiv.token("Schulz_Peter"), vorname, "Schulz", geb, "m",
                                buchstaben, fehlende_anlegen=True, schreiber=lambda lnk, ziel: None, heute=HEUTE)
    assert db.kunden_liste(conn) == []
    assert not list(pfade.claude_arbeit.iterdir())
    assert not list((e.kundenarchiv / "Schulz_Peter").iterdir())  # no folder created before the checks


def test_kunde_einrichten_oserror_entfernt_kunden(e, conn, pfade, monkeypatch):
    (e.kundenarchiv / "Schulz_Peter").mkdir()

    def kaputt(ordner, kid):
        raise OSError("Platte voll")

    monkeypatch.setattr(kundenarchiv, "cowork_anleitung_schreiben", kaputt)
    with pytest.raises(OSError):
        kunden.kunde_einrichten(pfade, conn, e, archiv.token("Schulz_Peter"), "Peter", "Schulz",
                                date(1970, 3, 4), "m", "PSC", fehlende_anlegen=False,
                                schreiber=lambda lnk, ziel: None, heute=HEUTE)
    assert db.kunden_liste(conn) == []
    assert not (pfade.claude_arbeit / "2026-10-PSC").exists()
    assert (e.kundenarchiv / "Schulz_Peter").is_dir()
    assert [o.name for o in archiv.uneingerichtete(e, conn)] == ["Schulz_Peter"]


def test_kunde_einrichten_aus_ausgeblendet(e, conn, pfade):
    (e.kundenarchiv / "Schulz_Peter").mkdir()
    db.ausgeblendet_merken(conn, "Schulz_Peter")
    kunde, _ = kunden.kunde_einrichten(pfade, conn, e, archiv.token("Schulz_Peter"), "Peter", "Schulz",
                                       date(1970, 3, 4), "m", "PSC", fehlende_anlegen=False,
                                       schreiber=lambda lnk, ziel: None, heute=HEUTE)
    assert kunde.kundenordner == "Schulz_Peter"
    assert db.ausgeblendete(conn) == []


# --- neuer_kunde leftovers (b, e) -------------------------------------------------------------------------------

def test_neuer_kunde_raeumt_halbe_musterkopie_auf(e, conn, pfade, monkeypatch):
    _muster(e)

    def halb(quelle, ziel, *args, **kwargs):
        (ziel / "20_Anamnese_Labor").mkdir(parents=True, exist_ok=True)
        (ziel / "teil.txt").write_text("halb", encoding="utf-8")
        raise OSError("abgebrochen")

    monkeypatch.setattr(shutil, "copytree", halb)
    k = kunden.neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE, e=e,
                           schreiber=lambda lnk, ziel: None)
    assert not (e.kundenarchiv / "Musterfrau_Erika").exists()
    assert k.kundenordner is None
    assert (e.kundenarchiv / e.muster / "vorlage.docx").read_bytes() == b"muster"


def test_neuer_kunde_mit_kuerzel_und_meldung(e, conn, pfade):
    meldungen: list[str] = []

    def kaputt(lnk, ziel):
        raise OSError("kein Zugriff")

    k = kunden.neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE, e=e,
                           schreiber=kaputt, buchstaben="emf", meldungen=meldungen)
    assert k.kunden_id == "2026-10-EMF"
    assert k.kundenordner == "Musterfrau_Erika"
    assert len(meldungen) == 1 and "Verknüpfung" in meldungen[0]


def test_neuer_kunde_ungueltiges_kuerzel(e, conn, pfade):
    with pytest.raises(ValueError):
        kunden.neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE, e=e,
                           schreiber=lambda lnk, ziel: None, buchstaben="e1x")
    assert db.kunden_liste(conn) == []
