"""Own units (file `einheiten.json` in the vault): units the user added on top of the built-in list."""
from __future__ import annotations

import json

from labor_app.config import Pfade
from labor_app.pipeline.werte import EINHEITEN


def _datei(pfade: Pfade):
    return pfade.tresor / "einheiten.json"


def _sauber(liste) -> list[str]:
    ergebnis: list[str] = []
    for e in liste:
        if isinstance(e, str):
            e = e.strip().replace("μ", "µ")
            if e and e not in ergebnis:
                ergebnis.append(e)
    return ergebnis


def eigene_laden(pfade: Pfade) -> list[str]:
    try:
        roh = json.loads(_datei(pfade).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return _sauber(roh) if isinstance(roh, list) else []


def eigene_speichern(pfade: Pfade, liste: list[str]) -> None:
    ziel = _datei(pfade)
    ziel.parent.mkdir(parents=True, exist_ok=True)
    tmp = ziel.with_name(ziel.name + ".tmp")
    tmp.write_text(json.dumps(_sauber(liste), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ziel)


def bekannt(pfade: Pfade) -> list[str]:
    return [*EINHEITEN, *[e for e in eigene_laden(pfade) if e not in EINHEITEN]]
