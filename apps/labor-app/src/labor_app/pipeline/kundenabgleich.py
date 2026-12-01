"""Does this report belong to this customer? Where the customer's name and birth date stand on the read pages.

Only for the report page ("Falscher Kunde?"): the user sees the top of page 1 with frames on the hits. Reads the text
the app already has (seiten.json), stores nothing and never sends anything out.
"""
from __future__ import annotations

from dataclasses import dataclass

from labor_app.db import Kunde
from labor_app.pipeline.boxes import Seite
from labor_app.pipeline.pruefung import echtwerte_im_text

NAME = "Name"
GEBURTSDATUM = "Geburtsdatum"
AUSSCHNITT_MIN = 0.34  # top third of page 1
AUSSCHNITT_MAX = 0.6


@dataclass(frozen=True)
class Treffer:
    art: str  # NAME | GEBURTSDATUM
    seite: int
    bbox: tuple[float, float, float, float]


def treffer(seiten: list[Seite], kunde: Kunde) -> list[Treffer]:
    """Every read line that shows the customer's name or birth date (same test as the release check)."""
    out = []
    for s in seiten:
        for b in s.boxes:
            arten = echtwerte_im_text(b.text, kunde)
            if not arten:
                continue
            art = GEBURTSDATUM if arten == ["Geburtsdatum"] else NAME
            out.append(Treffer(art, s.nr, (b.x0, b.y0, b.x1, b.y1)))
    return out


def ausschnitt_unten(treffer_seite1: list[Treffer]) -> float:
    """Lower edge of the page-1 preview: the top third, longer if a hit sits just below it."""
    tiefste = max((t.bbox[3] for t in treffer_seite1), default=0.0)
    return min(AUSSCHNITT_MAX, max(AUSSCHNITT_MIN, tiefste + 0.03))


def zusammenfassung(seiten: list[Seite], kunde: Kunde) -> dict:
    """For the report page: found where, and the preview height."""
    alle = treffer(seiten, kunde)
    seite1 = [t for t in alle if t.seite == 0]
    return {"name": any(t.art == NAME for t in alle), "geburtsdatum": any(t.art == GEBURTSDATUM for t in alle),
            "seite1": seite1, "unten": ausschnitt_unten(seite1), "hat_seiten": bool(seiten)}
