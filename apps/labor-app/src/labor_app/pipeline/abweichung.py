"""Ratio of a value to the reference limit it exceeds. No judgement, never a percentage of the range width (wide
ranges are often logarithmic). Output is built from numbers only, never from report text."""
from __future__ import annotations

from labor_app.pipeline.werte import Wert

IM_BEREICH = "im Bereich"


def _faktor(f: float) -> str:
    if round(f, 2) < 10:
        return f"{f:.2f}".replace(".", ",")
    return str(int(f + 0.5))


def abweichung(wert: Wert, referenz: tuple[float | None, float | None] | None) -> str:
    """"" (not computable), "im Bereich", "<f> × OG" or "<f> × UG" (f = value / limit)."""
    if wert.zahl is None or wert.vergleich or referenz is None:
        return ""
    lo, hi = referenz
    if hi is not None and wert.zahl > hi:
        grenze, art = hi, "OG"
    elif lo is not None and wert.zahl < lo:
        grenze, art = lo, "UG"
    else:
        return IM_BEREICH
    if grenze <= 0:
        return ""
    if wert.zahl == 0:
        return f"0 × {art}"
    return f"{_faktor(wert.zahl / grenze)} × {art}"
