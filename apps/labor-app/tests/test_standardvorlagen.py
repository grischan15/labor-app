import json
from pathlib import Path

import pytest

from labor_app.config import Pfade
from labor_app.standardvorlagen import einspielen, quelle_im_paket


def _pfade(tmp_path: Path) -> Pfade:
    return Pfade(tresor=tmp_path / "tresor", claude_arbeit=tmp_path / "arbeit", fertig=tmp_path / "fertig")


def _quelle(tmp_path: Path) -> Path:
    q = tmp_path / "quelle"
    (q / "vorlagen").mkdir(parents=True)
    (q / "schwaerz_vorlagen").mkdir()
    (q / "vorlagen" / "a.json").write_text('{"v": 1}', encoding="utf-8")
    (q / "schwaerz_vorlagen" / "b.json").write_text('{"s": 1}', encoding="utf-8")
    return q


def test_erstes_einspielen_kopiert_alle(tmp_path):
    p = _pfade(tmp_path)
    neu = einspielen(_quelle(tmp_path), p)
    assert sorted(neu) == ["a.json", "b.json"]
    assert (p.vorlagen / "a.json").read_text(encoding="utf-8") == '{"v": 1}'
    assert (p.schwaerz_vorlagen / "b.json").exists()
    merk = json.loads((p.tresor / "standardvorlagen.json").read_text(encoding="utf-8"))
    assert merk == {"vorlagen": ["a.json"], "schwaerz_vorlagen": ["b.json"]}


def test_vorhandene_datei_nie_ueberschrieben(tmp_path):
    p = _pfade(tmp_path)
    p.vorlagen.mkdir(parents=True)
    (p.vorlagen / "a.json").write_text('{"eigen": true}', encoding="utf-8")
    neu = einspielen(_quelle(tmp_path), p)
    assert neu == ["b.json"]
    assert (p.vorlagen / "a.json").read_text(encoding="utf-8") == '{"eigen": true}'


def test_geloeschte_vorlage_kommt_nicht_wieder(tmp_path):
    p = _pfade(tmp_path)
    q = _quelle(tmp_path)
    einspielen(q, p)
    (p.vorlagen / "a.json").unlink()
    assert einspielen(q, p) == []
    assert not (p.vorlagen / "a.json").exists()


def test_neue_vorlage_im_update_kommt_dazu(tmp_path):
    p = _pfade(tmp_path)
    q = _quelle(tmp_path)
    einspielen(q, p)
    (q / "vorlagen" / "c.json").write_text('{"v": 2}', encoding="utf-8")
    assert einspielen(q, p) == ["c.json"]
    assert (p.vorlagen / "c.json").exists()


def test_ohne_quelle_nichts(tmp_path):
    p = _pfade(tmp_path)
    assert einspielen(tmp_path / "gibt_es_nicht", p) == []
    assert not (p.tresor / "standardvorlagen.json").exists()
    assert quelle_im_paket() is None


def test_merkliste_atomar_bei_fehler_beim_ersetzen(tmp_path, monkeypatch):
    p = _pfade(tmp_path)
    p.tresor.mkdir(parents=True)
    merk = p.tresor / "standardvorlagen.json"
    merk.write_text('{"vorlagen": [], "schwaerz_vorlagen": []}', encoding="utf-8")

    def kaputt(*a, **k):
        raise OSError("platte voll")

    monkeypatch.setattr("labor_app.standardvorlagen.os.replace", kaputt)
    with pytest.raises(OSError):
        einspielen(_quelle(tmp_path), p)
    assert merk.read_text(encoding="utf-8") == '{"vorlagen": [], "schwaerz_vorlagen": []}'
    assert not list(p.tresor.glob("*.tmp"))
