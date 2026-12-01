import os
from datetime import date
from pathlib import Path

import pytest

from labor_app.config import Pfade

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parents[1]
SYNTH_DIR = REPO_ROOT / "50_testdaten" / "synthetisch"
ECHT_DIR = REPO_ROOT / "50_testdaten" / "echt"
os.environ["LABOR_MARKE"] = str(APP_DIR / "tests" / "keine_marke.json")  # tests run with the neutral default
# TestClient sends Host "testserver"; production allows only 127.0.0.1/localhost.
HEUTE = date(2026, 10, 17)  # fixed "today" so generated customer ids are deterministic
TEST_HOSTS = ["127.0.0.1", "localhost", "testserver"]


@pytest.fixture
def pfade(tmp_path: Path) -> Pfade:
    p = Pfade(
        tresor=tmp_path / "_tresor",
        claude_arbeit=tmp_path / "Claude_Arbeit",
        fertig=tmp_path / "Fertig",
    )
    p.anlegen()
    return p
