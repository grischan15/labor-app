import sys

from labor_app.config import APP_DIR, pfade_aus_umgebung, pfade_bestimmen, pfade_fuer
from labor_app.einstellungen import Einstellungen


def _ohne_umgebung(monkeypatch):
    monkeypatch.delenv("LABOR_BASIS", raising=False)
    monkeypatch.delenv("LABOR_TRESOR", raising=False)


def test_pfade_fuer_struktur(tmp_path):
    p = pfade_fuer(tmp_path / "05_LABOR")
    assert p.tresor == tmp_path / "05_LABOR" / "_tresor"
    assert p.claude_arbeit == tmp_path / "05_LABOR" / "Claude_Arbeit"
    assert p.fertig == tmp_path / "05_LABOR" / "_tresor" / "fertig"


def test_bestimmen_umgebung_hat_vorrang(tmp_path, monkeypatch):
    _ohne_umgebung(monkeypatch)
    monkeypatch.setenv("LABOR_BASIS", str(tmp_path / "basis"))
    e = Einstellungen(kundenarchiv=tmp_path / "a", labordaten=tmp_path / "l")
    p = pfade_bestimmen(e)
    assert p.tresor == tmp_path / "basis" / "_tresor"
    assert p.claude_arbeit == tmp_path / "basis" / "Claude_Arbeit"
    assert p.fertig == tmp_path / "basis" / "Fertig"


def test_bestimmen_einstellungen(tmp_path, monkeypatch):
    _ohne_umgebung(monkeypatch)
    e = Einstellungen(kundenarchiv=tmp_path / "a", labordaten=tmp_path / "l")
    assert pfade_bestimmen(e) == pfade_fuer(tmp_path / "l")


def test_bestimmen_gefroren_ohne_einstellungen_none(monkeypatch):
    _ohne_umgebung(monkeypatch)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert pfade_bestimmen(None) is None


def test_bestimmen_quellcode_ohne_einstellungen_sandbox(monkeypatch):
    _ohne_umgebung(monkeypatch)
    monkeypatch.delattr(sys, "frozen", raising=False)
    p = pfade_bestimmen(None)
    assert p.tresor == APP_DIR / ".sandbox" / "_tresor"
    assert p == pfade_aus_umgebung()
