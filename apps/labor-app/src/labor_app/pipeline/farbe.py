"""Colour of a box: red print marks abnormal values at some labs.

Text layer: fill colour of the characters (pdfplumber `non_stroking_color`). Scans: share of red pixels among the
dark pixels of the OCR box on the stored (deskewed) page image. Only red carries meaning; blue and other colours are
layout, never a finding."""
from __future__ import annotations

import numpy as np
from PIL import Image

from labor_app.pipeline.boxes import Box

ROT = "rot"
SCHWARZ = "schwarz"
ANDERE = "andere"
UNKLAR = "unklar"

ROT_MIN_R = 0.55  # red: R at least this ...
ROT_MAX_GB = 0.4  # ... and G, B at most this (all 0..1, after conversion to RGB)
SCHWARZ_MAX = 0.3  # nearly black: every RGB channel at most this

# Scans. Fixed on synthetic images (tests/test_farbe.py: digits drawn with PIL at 48 px in red (210,30,30),
# black (20,20,20), blue (30,40,200) and half/half): red digits give a red share of 0.98 (0.94 after JPEG q75),
# black and blue 0.0, half/half 0.46 (0.44 JPEG). Anti-aliased edges and JPEG noise stay inside the margins below.
DUNKEL_MAX = 0.6  # a pixel is dark (ink) below this luminance (ITU-R 601, 0..1)
ROT_ANTEIL_SICHER = 0.7  # red share among the dark pixels at least this -> "rot"
ROT_ANTEIL_KEIN = 0.15  # at most this -> "schwarz"; in between -> "unklar" (soft check point)
MIN_DUNKLE_PUNKTE = 20  # fewer dark pixels: no judgement (None)


def _rgb(farbe_pdf) -> tuple[float, float, float] | None:
    """pdfplumber colour value -> RGB 0..1; None for unknown shapes (pattern names, 2-tuples ...)."""
    if farbe_pdf is None:
        return (0.0, 0.0, 0.0)  # PDF default fill colour: DeviceGray 0 (black)
    if isinstance(farbe_pdf, bool):
        return None
    if isinstance(farbe_pdf, (int, float)):
        werte = [float(farbe_pdf)]
    elif isinstance(farbe_pdf, (tuple, list)) and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) for x in farbe_pdf):
        werte = [float(x) for x in farbe_pdf]
    else:
        return None
    if len(werte) == 1:
        return (werte[0], werte[0], werte[0])
    if len(werte) == 3:
        return (werte[0], werte[1], werte[2])
    if len(werte) == 4:
        c, m, y, k = werte
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return None


def klassifizieren(farbe_pdf) -> str:
    """"rot" | "schwarz" | "andere" for a pdfplumber colour value (grey number/1-tuple, RGB 3-tuple, CMYK 4-tuple)."""
    rgb = _rgb(farbe_pdf)
    if rgb is None:
        return ANDERE
    r, g, b = rgb
    if r >= ROT_MIN_R and g <= ROT_MAX_GB and b <= ROT_MAX_GB:
        return ROT
    if max(rgb) <= SCHWARZ_MAX:
        return SCHWARZ
    return ANDERE


def aus_bild(bild: Image.Image, box: Box) -> str | None:
    """Colour of the ink inside the box on the page image: "rot" | "schwarz" | "unklar", None without enough ink."""
    breite, hoehe = bild.size
    x0, x1 = max(0, int(box.x0 * breite)), min(breite, int(round(box.x1 * breite)))
    y0, y1 = max(0, int(box.y0 * hoehe)), min(hoehe, int(round(box.y1 * hoehe)))
    if x1 <= x0 or y1 <= y0:
        return None
    # Crop first: converting the whole 300 dpi page per box is far too slow.
    arr = np.asarray(bild.crop((x0, y0, x1, y1)).convert("RGB"), dtype=np.float32) / 255.0
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    dunkel = (0.299 * r + 0.587 * g + 0.114 * b) < DUNKEL_MAX
    anzahl = int(dunkel.sum())
    if anzahl < MIN_DUNKLE_PUNKTE:
        return None
    rot = dunkel & (r >= ROT_MIN_R) & (g <= ROT_MAX_GB) & (b <= ROT_MAX_GB)
    anteil = int(rot.sum()) / anzahl
    if anteil >= ROT_ANTEIL_SICHER:
        return ROT
    if anteil <= ROT_ANTEIL_KEIN:
        return SCHWARZ
    return UNKLAR


def mehrheit(farben: list[tuple[str, int]]) -> str:
    """Colour of a segment from (colour, character count) per word: red and black mixed -> "unklar",
    otherwise the colour of most characters."""
    zaehlung: dict[str, int] = {}
    for f, n in farben:
        zaehlung[f] = zaehlung.get(f, 0) + n
    if zaehlung.get(ROT) and zaehlung.get(SCHWARZ):
        return UNKLAR
    return max(zaehlung, key=lambda f: zaehlung[f]) if zaehlung else SCHWARZ
