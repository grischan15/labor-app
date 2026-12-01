from __future__ import annotations

import math
import statistics
from functools import lru_cache

import numpy as np
from PIL import Image

from labor_app.pipeline.boxes import Box


@lru_cache(maxsize=1)
def _engine():
    from rapidocr import RapidOCR  # spaet importieren: Modell-Laden dauert

    return RapidOCR(params={"Global.log_level": "critical"})


SCHRAEG_MIN_GRAD = 0.3  # kleinere Schraeglagen bleiben unveraendert
SCHRAEG_MAX_GRAD = 5.0
SCHRAEG_MIN_BREITE = 0.05  # nur Textzeilen ab 5 % Seitenbreite tragen zur Winkelschaetzung bei


def schraeglage(polygone, breite: float) -> float:
    """Median-Neigung (Grad, Bildkoordinaten mit y nach unten) der Oberkanten breiter OCR-Zeilen."""
    winkel = []
    for p in polygone:
        (x0, y0), (x1, y1) = (float(p[0][0]), float(p[0][1])), (float(p[1][0]), float(p[1][1]))
        if x1 - x0 >= SCHRAEG_MIN_BREITE * breite:
            winkel.append(math.degrees(math.atan2(y1 - y0, x1 - x0)))
    return statistics.median(winkel) if winkel else 0.0


def _drehen(punkte, grad: float, mitte: tuple[float, float]):
    """Punkte so drehen wie PIL Image.rotate(grad, center=mitte) das Bild dreht."""
    a = math.radians(grad)
    cx, cy = mitte
    return [(cx + (x - cx) * math.cos(a) + (y - cy) * math.sin(a),
             cy - (x - cx) * math.sin(a) + (y - cy) * math.cos(a)) for x, y in punkte]


def erkennen(bild: Image.Image, seite: int) -> list[Box]:
    return erkennen_begradigt(bild, seite)[1]


def erkennen_begradigt(bild: Image.Image, seite: int) -> tuple[Image.Image, list[Box]]:
    """OCR; bei schiefem Scan werden Bild und Boxen gemeinsam begradigt, damit Zeilen auf einer Hoehe liegen
    (die Zeilenbildung der Tabellen vergleicht Hoehen) und die Markierungen im gespeicherten Bild passen."""
    arr = np.asarray(bild.convert("RGB"))
    ergebnis = _engine()(arr)
    if ergebnis.boxes is None:
        return bild, []
    breite, hoehe = bild.size
    mitte = (breite / 2, hoehe / 2)
    grad = schraeglage(ergebnis.boxes, breite)
    if not SCHRAEG_MIN_GRAD <= abs(grad) <= SCHRAEG_MAX_GRAD:
        grad = 0.0
    if grad:
        bild = bild.rotate(grad, resample=Image.BICUBIC, center=mitte, fillcolor="white")
    boxen: list[Box] = []
    for punkte, text, score in zip(ergebnis.boxes, ergebnis.txts, ergebnis.scores):
        gedreht = _drehen([(float(p[0]), float(p[1])) for p in punkte], grad, mitte)
        xs = [x for x, _ in gedreht]
        ys = [y for _, y in gedreht]
        boxen.append(
            Box(
                seite=seite,
                x0=max(0.0, min(xs) / breite),
                y0=max(0.0, min(ys) / hoehe),
                x1=min(1.0, max(xs) / breite),
                y1=min(1.0, max(ys) / hoehe),
                text=str(text),
                konfidenz=float(score),
                quelle="ocr",
            )
        )
    return bild, boxen
