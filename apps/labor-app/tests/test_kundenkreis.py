import re
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import HEUTE
from labor_app import archiv, db, kundenkreis, rueckweg, vorlagen_verwaltung, waechter
from labor_app.einstellungen import Einstellungen
from labor_app.kunden import claude_ordner, neuer_kunde
from labor_app.web import vorlagen_web

SRC = Path(__file__).resolve().parents[1] / "src" / "labor_app"


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


def _echt(pfade, conn):
    return neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)


def _muster(conn):
    return kundenkreis.muster_anlegen(conn, "Mia", "Probehaus", date(1990, 5, 6))


def test_echte_ohne_muster(pfade, conn):
    echt = _echt(pfade, conn)
    m = _muster(conn)
    assert m.muster is True and m.geschlecht == "d" and m.kundenordner is None
    assert [k.kunden_id for k in kundenkreis.echte(conn)] == [echt.kunden_id]
    assert [k.kunden_id for k, _ in kundenkreis.muster_liste(conn)] == [m.kunden_id]
    assert kundenkreis.ist_muster(conn, m.kunden_id) and not kundenkreis.ist_muster(conn, echt.kunden_id)
    assert not kundenkreis.ist_muster(conn, "2026-10-ZZZ")


def test_echter_kunde_none_fuer_muster(pfade, conn):
    echt = _echt(pfade, conn)
    m = _muster(conn)
    assert kundenkreis.echter_kunde(conn, echt.kunden_id) == echt
    assert kundenkreis.echter_kunde(conn, m.kunden_id) is None
    assert kundenkreis.echter_kunde(conn, "2026-10-ZZZ") is None


def test_muster_id_kein_neue_id(pfade, conn):
    vorher = {p.name for p in pfade.claude_arbeit.iterdir()}
    ids = {_muster(conn).kunden_id for _ in range(5)}
    assert len(ids) == 5
    for kid in ids:
        assert re.fullmatch(r"MUSTER-[0-9A-F]{8}", kid)
        assert kid.startswith(kundenkreis.MUSTER_PRAEFIX)
        assert db.NEUE_ID.fullmatch(kid) is None and db.ID_REGEX.fullmatch(kid)
    assert {p.name for p in pfade.claude_arbeit.iterdir()} == vorher  # no folders created
    assert not any(pfade.fertig.iterdir())


def test_muster_anlegen_prueft_daten(conn):
    with pytest.raises(ValueError):
        kundenkreis.muster_anlegen(conn, " ", "Probehaus", date(1990, 5, 6))
    with pytest.raises(ValueError):
        kundenkreis.muster_anlegen(conn, "Mia", "Probehaus", date(2999, 1, 1))
    assert kundenkreis.muster_liste(conn) == []


def test_alte_ids_ohne_muster(pfade, conn):
    _echt(pfade, conn)
    _muster(conn)
    assert db.alte_ids(conn) == []


def test_muster_loeschen_nur_muster(pfade, conn):
    echt = _echt(pfade, conn)
    m = _muster(conn)
    db.dokument_anlegen(conn, "a" * 32, m.kunden_id, "muster.pdf")
    db.dokument_anlegen(conn, "b" * 32, echt.kunden_id, "echt.pdf")
    (pfade.dokumente / ("a" * 32)).mkdir(parents=True)
    with pytest.raises(ValueError):
        kundenkreis.muster_loeschen(pfade, conn, echt.kunden_id)
    assert db.kunde_laden(conn, echt.kunden_id) == echt
    assert db.dokument_laden(conn, "b" * 32) is not None
    assert claude_ordner(pfade, echt.kunden_id).is_dir()
    with pytest.raises(ValueError):
        kundenkreis.muster_loeschen(pfade, conn, "2026-10-ZZZ")
    assert kundenkreis.muster_loeschen(pfade, conn, m.kunden_id) is None
    assert db.kunde_laden(conn, m.kunden_id) is None and db.dokument_laden(conn, "a" * 32) is None
    assert not (pfade.dokumente / ("a" * 32)).exists()
    assert db.kunde_laden(conn, echt.kunden_id) == echt


def test_waechter_archiv_vorlagen_rueckweg_ohne_muster(pfade, conn, tmp_path, monkeypatch):
    archiv_ordner = tmp_path / "Kunden"
    archiv_ordner.mkdir()
    e = Einstellungen(kundenarchiv=archiv_ordner, labordaten=tmp_path / "LABOR")
    echt = _echt(pfade, conn)
    db.kundenordner_setzen(conn, echt.kunden_id, "Musterfrau_Erika")
    echt = db.kunde_laden(conn, echt.kunden_id)
    m = _muster(conn)
    # even a sample person that somehow had a folder never shows up in the watcher
    m_mit_ordner = replace(m, kundenordner="Probehaus_Mia")
    for ordner in ("Musterfrau_Erika", "Probehaus_Mia"):
        (archiv_ordner / ordner / e.labor_eingang).mkdir(parents=True)
        (archiv_ordner / ordner / e.labor_eingang / "bericht.pdf").write_bytes(b"%PDF-1.4 " + ordner.encode())
    neu = waechter.neue_berichte(conn, e, [echt, m_mit_ordner])
    assert [b.kunden_id for b in neu] == [echt.kunden_id]
    (archiv_ordner / "Musterfrau_Erika" / e.labor_eingang / "bericht.pdf").unlink()
    (archiv_ordner / "Musterfrau_Erika" / e.labor_eingang).rmdir()
    (archiv_ordner / "Probehaus_Mia" / e.labor_eingang / "bericht.pdf").unlink()
    (archiv_ordner / "Probehaus_Mia" / e.labor_eingang).rmdir()
    assert waechter.eingang_fehlt(e, [echt, m_mit_ordner]) == [echt.kunden_id]

    # archive: only folders of real customers count as taken
    assert archiv._zugeordnet(conn) == {archiv._norm("Musterfrau_Erika")}

    # templates overview: only reports of real customers are listed
    db.dokument_anlegen(conn, "a" * 32, m.kunden_id, "muster.pdf")
    db.dokument_anlegen(conn, "b" * 32, echt.kunden_id, "echt.pdf")
    monkeypatch.setattr(vorlagen_web.pdfweg, "zustand", lambda _pfade, _did: {"vorlage": {"name": "Labor X"}})
    monkeypatch.setattr(vorlagen_web.sz, "alle_laden",
                        lambda _ordner: [SimpleNamespace(name="Labor X", labor="Labor X")])
    gruppen = vorlagen_web.schwaerz_je_labor(pfade, conn)
    assert [d.dokument_id for d in gruppen["Labor X"][0]["dokumente"]] == ["b" * 32]
    db.dokument_aktualisieren(conn, "a" * 32, vorlage="Tabelle X")
    db.dokument_aktualisieren(conn, "b" * 32, vorlage="Tabelle X")
    assert vorlagen_verwaltung.nutzungen(conn, "Tabelle X") == 1

    # way back: only real customers are offered
    for kid in (echt.kunden_id, m.kunden_id):
        (pfade.claude_arbeit / kid / "berichte").mkdir(parents=True, exist_ok=True)
        (pfade.claude_arbeit / kid / "berichte" / "b.md").write_text("# Bericht\n", encoding="utf-8")
    assert [s.kunde.kunden_id for s in rueckweg.uebersicht(pfade, conn)] == [echt.kunden_id]


ERLAUBT = {"db.py", "kundenkreis.py", "migration.py"}


def test_keine_kundenliste_ausserhalb():
    muster = re.compile(r"db\.kunden_liste\(|FROM kunde\b")
    treffer = []
    for datei in sorted(SRC.rglob("*.py")):
        rel = datei.relative_to(SRC).as_posix()
        if rel in ERLAUBT:
            continue
        if muster.search(datei.read_text(encoding="utf-8")):
            treffer.append(rel)
    assert treffer == [], f"Customer lists outside labor_app.kundenkreis: {treffer}"
