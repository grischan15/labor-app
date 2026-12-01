from pathlib import Path

import pytest

from labor_app import windows
from labor_app.einstellungen import Einstellungen
from labor_app.web import einrichtung


@pytest.fixture
def eigener_name(tmp_path, monkeypatch):
    datei = tmp_path / "marke" / "marke.json"
    datei.parent.mkdir()
    datei.write_text('{"app_name": "Meine-Labor-App"}', encoding="utf-8")
    monkeypatch.setenv("LABOR_MARKE", str(datei))


@pytest.fixture
def standard_name(tmp_path, monkeypatch):
    monkeypatch.setenv("LABOR_MARKE", str(tmp_path / "fehlt.json"))


def test_namen(eigener_name):
    assert windows.verknuepfung_name() == "Meine-Labor-App.lnk"
    assert windows.ALTER_AUTOSTART_NAME == "Labor-App.lnk"


def test_name_ohne_marke(standard_name):
    assert windows.verknuepfung_name() == "Labor-App.lnk"


def test_aufraeumliste_enthaelt_alte_verknuepfung(tmp_path, eigener_name):
    assert windows.aufraeumen_liste(tmp_path) == []
    alt = tmp_path / "Labor-App.lnk"
    alt.write_text("x", encoding="utf-8")
    neu = tmp_path / "Meine-Labor-App.lnk"
    neu.write_text("x", encoding="utf-8")
    assert windows.aufraeumen_liste(tmp_path) == [alt]


def test_aufraeumliste_nie_die_eigene_verknuepfung(tmp_path, standard_name):
    (tmp_path / "Labor-App.lnk").write_text("x", encoding="utf-8")
    assert windows.aufraeumen_liste(tmp_path) == []


def test_autostart_entfernt_alte_und_setzt_neue(tmp_path, monkeypatch, eigener_name):
    monkeypatch.setattr(windows, "_autostart_ordner", lambda: tmp_path)
    geschrieben = []
    monkeypatch.setattr(windows, "verknuepfung_schreiben", lambda lnk, ziel: geschrieben.append((lnk, ziel)))
    (tmp_path / "Labor-App.lnk").write_text("x", encoding="utf-8")
    windows.autostart_setzen(True, Path("C:/x/Labor-App.exe"))
    assert not (tmp_path / "Labor-App.lnk").exists()
    assert geschrieben == [(tmp_path / "Meine-Labor-App.lnk", Path("C:/x/Labor-App.exe"))]


def test_nicht_frozen_kein_aufruf(tmp_path, monkeypatch):
    aufrufe = []
    monkeypatch.setattr(windows, "desktop_setzen", lambda an, exe: aufrufe.append(an))
    monkeypatch.setattr(windows, "autostart_setzen", lambda an, exe: aufrufe.append(an))
    monkeypatch.delattr("sys.frozen", raising=False)
    assert einrichtung.anlegen_und_speichern(
        Einstellungen(kundenarchiv=tmp_path, labordaten=tmp_path / "l"), tmp_path / "e.json") == []
    assert aufrufe == []


def test_spec_hat_icon():
    spec = Path(__file__).parent.parent / "packaging" / "labor_app.spec"
    assert "labor-app.ico" in spec.read_text(encoding="utf-8")
