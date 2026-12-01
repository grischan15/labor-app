from pathlib import Path

import pytest

from labor_app.einstellungen import (Einstellungen, einstellungs_datei, ist_cloud, kundenarchiv_pruefen, laden,
                                     labordaten_pruefen, labordaten_vorschlag, speichern)


@pytest.fixture
def hq(tmp_path):
    archiv = tmp_path / "HQ" / "04_KUNDEN"
    archiv.mkdir(parents=True)
    prog = tmp_path / "prog"
    prog.mkdir()
    return archiv, prog


def test_speichern_laden_rundreise(tmp_path):
    datei = tmp_path / "cfg" / "einstellungen.json"
    e = Einstellungen(kundenarchiv=tmp_path / "a", labordaten=tmp_path / "l", muster="M", labor_eingang="E",
                      protokolle="P", verknuepfung="V", autostart=False, sicherung_ziel=tmp_path / "s",
                      sicherung_zuletzt="2026-10-28T10:00")
    speichern(e, datei)
    geladen = laden(datei)
    assert geladen == e
    assert isinstance(geladen.kundenarchiv, Path)
    assert isinstance(geladen.labordaten, Path)
    assert isinstance(geladen.sicherung_ziel, Path)
    assert not list(datei.parent.glob("*.tmp"))


def test_speichern_laden_defaults(tmp_path):
    datei = tmp_path / "einstellungen.json"
    e = Einstellungen(kundenarchiv=tmp_path / "a", labordaten=tmp_path / "l")
    speichern(e, datei)
    assert laden(datei) == e


def test_desktop_default_und_alte_datei(tmp_path):
    assert Einstellungen(kundenarchiv=tmp_path, labordaten=tmp_path).desktop is True
    datei = tmp_path / "alt.json"
    datei.write_text('{"kundenarchiv": "a", "labordaten": "l", "autostart": false}', encoding="utf-8")
    e = laden(datei)
    assert e is not None and e.desktop is True and e.autostart is False
    datei.write_text('{"kundenarchiv": "a", "labordaten": "l", "desktop": "ja"}', encoding="utf-8")
    assert laden(datei) is None


def test_einstellungs_datei_aus_umgebung(tmp_path, monkeypatch):
    monkeypatch.setenv("LABOR_EINSTELLUNGEN", str(tmp_path / "x.json"))
    assert einstellungs_datei() == tmp_path / "x.json"
    monkeypatch.delenv("LABOR_EINSTELLUNGEN")
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    assert einstellungs_datei() == tmp_path / "roaming" / "Labor-App" / "einstellungen.json"


def test_laden_ohne_datei_none(tmp_path):
    assert laden(tmp_path / "fehlt.json") is None


def test_laden_kaputtes_json_none(tmp_path):
    datei = tmp_path / "einstellungen.json"
    datei.write_text("{kaputt", encoding="utf-8")
    assert laden(datei) is None
    datei.write_text('{"labordaten": "x"}', encoding="utf-8")
    assert laden(datei) is None


def test_vorschlag_neben_archiv(hq):
    archiv, _ = hq
    assert labordaten_vorschlag(archiv) == archiv.parent / "05_LABOR"
    belegt = archiv.parent / "05_LABOR"
    belegt.mkdir()
    (belegt / "fremd.txt").write_text("x", encoding="utf-8")
    assert labordaten_vorschlag(archiv) == archiv.parent / "06_LABOR"


def test_vorschlag_ueberspringt_belegte_nummern(hq):
    # Customer layout: 05 and 06 already used by other folders -> 07_LABOR.
    archiv, _ = hq
    for name in ("00_INBOX", "05_BUCHHALTUNG", "06_WERKZEUGE", "98_FUNDBUERO"):
        (archiv.parent / name).mkdir()
    assert labordaten_vorschlag(archiv) == archiv.parent / "07_LABOR"


def test_vorschlag_nimmt_eigene_labordaten(hq):
    archiv, _ = hq
    (archiv.parent / "05_BUCHHALTUNG").mkdir()
    eigen = archiv.parent / "09_LABOR"
    (eigen / "_tresor").mkdir(parents=True)
    assert labordaten_vorschlag(archiv) == eigen


def test_labordaten_im_archiv_abgelehnt(hq):
    archiv, prog = hq
    assert labordaten_pruefen(archiv / "x", archiv, prog)


def test_labordaten_im_programmordner_abgelehnt(hq):
    archiv, prog = hq
    assert labordaten_pruefen(prog / "daten", archiv, prog)


def test_labordaten_cloud_abgelehnt(tmp_path, hq):
    archiv, prog = hq
    assert labordaten_pruefen(tmp_path / "OneDrive" / "labor", archiv, prog)


def test_labordaten_gleich_archiv_abgelehnt(hq):
    archiv, prog = hq
    assert labordaten_pruefen(archiv, archiv, prog)


def test_labordaten_ueber_archiv_abgelehnt(hq):
    archiv, prog = hq
    assert labordaten_pruefen(archiv.parent, archiv, prog)


def test_labordaten_gueltig(hq):
    archiv, prog = hq
    assert labordaten_pruefen(archiv.parent / "05_LABOR", archiv, prog) == []


def test_kundenarchiv_fehlt_abgelehnt(tmp_path):
    assert kundenarchiv_pruefen(tmp_path / "fehlt")


def test_kundenarchiv_cloud_abgelehnt(tmp_path):
    archiv = tmp_path / "OneDrive - Firma" / "04_KUNDEN"
    archiv.mkdir(parents=True)
    assert kundenarchiv_pruefen(archiv)


def test_kundenarchiv_gueltig(hq):
    archiv, _ = hq
    assert kundenarchiv_pruefen(archiv) == []


def test_ist_cloud_userprofile_onedrive(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    assert ist_cloud(tmp_path / "user" / "OneDrive - X" / "a") is True
    assert ist_cloud(tmp_path / "user" / "Dokumente") is False
