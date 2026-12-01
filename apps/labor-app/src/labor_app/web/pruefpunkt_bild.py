"""Geometry helpers for the check point card: which strip of the page the crop shows, and the frames of the value cells.

Pure functions on page fractions (0..1); the drawing itself lives in the crop endpoint of `app.py`."""
from __future__ import annotations

from labor_app.pipeline.tabelle import Zeile

ZEILEN_DARUEBER = 4  # at most this many row heights above the row (heading limit)
ZEILEN_DARUNTER = 2


def _klemmen(x: float) -> float:
    return min(1.0, max(0.0, x))


def kontext_bereich(zeilen: list[Zeile], idx: int | None, bbox: list[float]) -> tuple[float, float]:
    """-> (y0, y1) of the strip around the row: from the nearest group heading above (same page), but at most 4 row
    heights above the row, down to 2 row heights below it. Clamped to 0..1."""
    hoehe = max(bbox[3] - bbox[1], 0.005)
    oben = bbox[1] - ZEILEN_DARUEBER * hoehe
    if idx is not None and 0 <= idx < len(zeilen):
        seite = zeilen[idx].seite
        for z in reversed(zeilen[:idx]):
            rahmen = z.bbox
            if rahmen is None or z.seite != seite:
                continue
            if z.ueberschrift:
                if rahmen[1] >= oben:
                    oben = rahmen[1]
                break
    unten = bbox[3] + ZEILEN_DARUNTER * hoehe
    y0, y1 = _klemmen(oben), _klemmen(unten)
    if y1 <= y0:  # degenerate input: keep a valid, non-empty strip
        y0, y1 = _klemmen(bbox[1]), min(1.0, _klemmen(bbox[1]) + hoehe)
    return y0, y1


def zellen_rahmen(zeile: Zeile) -> dict:
    """-> {"wert": [x0,y0,x1,y1], "vorwert": [...]} of the cells that exist; only boxes of the row's own page."""
    seite = zeile.seite
    ergebnis: dict[str, list[float]] = {}
    for rolle in ("wert", "vorwert"):
        zelle = zeile.zellen.get(rolle)
        if zelle is None:
            continue
        boxen = [b for b in zelle.boxen if b.seite == seite]
        if not boxen:
            continue
        ergebnis[rolle] = [min(b.x0 for b in boxen), min(b.y0 for b in boxen),
                           max(b.x1 for b in boxen), max(b.y1 for b in boxen)]
    return ergebnis
