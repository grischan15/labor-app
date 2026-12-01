"""The release gate of the PDF path must never search less than the leak tests: same reading, same matching, and
every personal value of the synthetic reports that comes from the customer record is caught by the gate."""
import json
from datetime import date

import pytest

import helfer
from conftest import SYNTH_DIR
from labor_app import db
from labor_app.pipeline import leck

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))


def _kunde(k: dict) -> db.Kunde:
    return db.Kunde("K-2026-0001-XYZ", k["vorname"], k["nachname"], date.fromisoformat(k["geburtsdatum"]),
                    k["geschlecht"], "2026-10-22")


def _aus_kundendaten(wert: str, k: dict) -> bool:
    g = date.fromisoformat(k["geburtsdatum"])
    teile = [k["vorname"], k["nachname"], g.strftime("%d.%m.%Y"), g.strftime("%d.%m.%y"), g.isoformat()]
    return any(t.lower() in wert.lower() for t in teile)


@pytest.mark.parametrize("fall", sorted(WAHR))
def test_freigabe_findet_jeden_kundenwert_des_leak_tests(fall):
    k = WAHR[fall]["kunde"]
    werte = [w for w in WAHR[fall]["pii"] if _aus_kundendaten(w, k)]
    assert werte, "jeder synthetische Bericht nennt die Kundin"
    gate = leck.kunden_werte(_kunde(k))
    for wert in werte:
        assert leck.treffer(f"xx {wert} xx", gate), f"Freigabe uebersieht einen Wert, den der Leak-Test sucht ({fall})"


def test_leak_test_nutzt_dieselbe_suche(tmp_path, monkeypatch):
    aufrufe = []
    echt = leck.inhalt
    monkeypatch.setattr(leck, "inhalt", lambda p: aufrufe.append(p) or echt(p))

    class P:
        claude_arbeit = tmp_path
    (tmp_path / "a.md").write_text("Wert: MUSTERWERT", encoding="utf-8")
    assert helfer.leck_suche(P, ["musterwert"]) == ["Inhalt von 'a.md' enthaelt verbotenen Wert"]
    assert aufrufe == [tmp_path / "a.md"]
