import importlib.util
import re
from pathlib import Path

import pytest

SKRIPT = Path(__file__).resolve().parents[1] / "scripts" / "hilfe_bilder.py"


@pytest.fixture(scope="module")
def bilder():
    spec = importlib.util.spec_from_file_location("hilfe_bilder", SKRIPT)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "50_testdaten" / "synthetisch").mkdir(parents=True)
    (tmp_path / "50_testdaten" / "echt").mkdir(parents=True)
    return tmp_path


def test_quelle_echt_bricht_ab(bilder, repo):
    echt = repo / "50_testdaten" / "echt"
    with pytest.raises(SystemExit):
        bilder.quelle_pruefen(echt, repo)
    with pytest.raises(SystemExit):
        bilder.quelle_pruefen(echt / "x.pdf", repo)


def test_quelle_echt_unter_synthetisch_bricht_ab(bilder, repo):
    versteckt = repo / "50_testdaten" / "synthetisch" / "echt"
    versteckt.mkdir()
    with pytest.raises(SystemExit):
        bilder.quelle_pruefen(versteckt, repo)


def test_quelle_ausserhalb_bricht_ab(bilder, repo, tmp_path_factory):
    fremd = tmp_path_factory.mktemp("fremd")
    with pytest.raises(SystemExit):
        bilder.quelle_pruefen(fremd, repo)
    with pytest.raises(SystemExit):
        bilder.quelle_pruefen(repo / "50_testdaten", repo)


def test_quelle_synthetisch_ok(bilder, repo):
    pdf = repo / "50_testdaten" / "synthetisch" / "labor_b.pdf"
    pdf.write_bytes(b"%PDF")
    assert bilder.quelle_pruefen(pdf, repo) == pdf.resolve()


def test_umgebung_liegt_unter_ziel(bilder, tmp_path):
    env = bilder.umgebung_anlegen(tmp_path)
    assert set(env) == {"LABOR_EINSTELLUNGEN", "LABOR_BASIS", "APPDATA", "USERPROFILE"}
    for wert in env.values():
        Path(wert).resolve().relative_to(tmp_path.resolve())
    assert (tmp_path / "Praxis" / "04_KUNDEN" / "00_Muster_Kunde" / "30_Protokolle").is_dir()
    assert (tmp_path / "Praxis" / "04_KUNDEN" / "00_Muster_Kunde" / "10_Admin").is_dir()
    assert (tmp_path / "Praxis" / "04_KUNDEN" / "00_Muster_Kunde" / "20_Anamnese_Labor").is_dir()
    assert (tmp_path / "Praxis" / "07_LABOR").is_dir()
    assert not Path(env["LABOR_EINSTELLUNGEN"]).exists()
    bilder.umgebung_pruefen(env, tmp_path)


def test_umgebung_pruefen_bricht_bei_fremdem_pfad_ab(bilder, tmp_path, tmp_path_factory):
    env = bilder.umgebung_anlegen(tmp_path)
    env["APPDATA"] = str(tmp_path_factory.mktemp("fremd"))
    with pytest.raises(SystemExit):
        bilder.umgebung_pruefen(env, tmp_path)


def test_bilder_json_hat_seite_und_datum(bilder):
    verzeichnis = bilder.bilder_verzeichnis([("kunde.png", "/kunden/1"), ("einrichtung.png", "/")], "2026-10-29")
    eintraege = {e["datei"]: e for e in verzeichnis["bilder"]}
    assert set(eintraege) == {"kunde.png", "einrichtung.png"}
    assert eintraege["kunde.png"] == {"datei": "kunde.png", "quelle": "synthetisch", "seite": "/kunden/1",
                                      "erzeugt": "2026-10-29"}
    assert eintraege["einrichtung.png"]["seite"] == "/"
    for e in verzeichnis["bilder"]:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", e["erzeugt"])
