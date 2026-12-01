"""Redaction path: paint the mask, find machine-readable codes, build an image-only PDF and run the two final checks.

Fail closed throughout: rectangles to blacken are rounded outward, released areas inward; a text box only counts as
covered when every mask pixel in its bounding box is black.
"""
from __future__ import annotations

import io
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image

from labor_app.db import Kunde
from labor_app.pipeline import ocr
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.extract import RENDER_DPI
from labor_app.pipeline.pruefung import echtwerte_im_text
from labor_app.pipeline.schwaerzung import Flaeche

Rechteck = tuple[float, float, float, float]  # x0, y0, x1, y1 as page fraction 0..1

# Plausibility of a detected code that could not be decoded (page fractions, without CODE_RAND).
QR_MAX_BREITE = 0.25
QR_SEITENVERHAELTNIS = (0.7, 1.4)
BARCODE_MAX_BREITE = 0.5
BARCODE_MAX_HOEHE = 0.2

MIN_OCR_ZEICHEN = 40     # fewer OCR characters on a result page -> page counts as not readable
CODE_RAND = 0.01         # margin around detected QR codes / barcodes (page fraction)
FAST_SCHWARZ = 0.95      # share of dark pixels from which a page counts as (almost) fully black
DUNKEL = 40              # grey value below which a pixel counts as dark
JPEG_QUALITAET = 90


@dataclass
class Treffer:
    seite: int
    bbox: list[float]
    art: str     # "Vorname" | "Nachname" | "Geburtsdatum"
    quelle: str  # "lesung" (text/OCR of the original) | "ergebnis" (OCR of the redacted image)

    @property
    def schluessel(self) -> str:
        return f"{self.quelle}|{self.seite}|{self.art}|{','.join(str(round(v, 3)) for v in self.bbox)}"

    @property
    def ausnahme_moeglich(self) -> bool:
        """Every hit, birth date included, can be accepted consciously (pdfweg demands an explicit confirmation)."""
        return True


# ---------------------------------------------------------------- mask

def _aussen(r: Rechteck, breite: int, hoehe: int) -> tuple[int, int, int, int]:
    """Pixel slice rounded outward (covers at least the rectangle)."""
    return (max(0, math.floor(r[0] * breite)), max(0, math.floor(r[1] * hoehe)),
            min(breite, math.ceil(r[2] * breite)), min(hoehe, math.ceil(r[3] * hoehe)))


def _innen(r: Rechteck, breite: int, hoehe: int) -> tuple[int, int, int, int]:
    """Pixel slice rounded inward (never more than the rectangle)."""
    return (max(0, math.ceil(r[0] * breite)), max(0, math.ceil(r[1] * hoehe)),
            min(breite, math.floor(r[2] * breite)), min(hoehe, math.floor(r[3] * hoehe)))


KOPF_FUSS = ("kopf", "fuss")  # area kinds a released spot (`frei`) may cut into


def maske_bauen(flaechen: list[Flaeche], frei: list[Rechteck], breite: int, hoehe: int) -> np.ndarray:
    """Bool mask (True = black) from the effective (switched on) areas: header and footer, minus released spots,
    plus boxes and codes (which always win over released spots)."""
    m = np.zeros((hoehe, breite), dtype=bool)
    for f in flaechen:
        if f.art in KOPF_FUSS:
            x0, y0, x1, y1 = _aussen(f.rechteck, breite, hoehe)
            m[y0:y1, x0:x1] = True
    for r in frei:
        x0, y0, x1, y1 = _innen(r, breite, hoehe)
        if x1 > x0 and y1 > y0:
            m[y0:y1, x0:x1] = False
    for f in flaechen:
        if f.art not in KOPF_FUSS:  # kasten, code and anything unknown: black, never released
            x0, y0, x1, y1 = _aussen(f.rechteck, breite, hoehe)
            m[y0:y1, x0:x1] = True
    return m


def anwenden(bild: Image.Image, maske: np.ndarray) -> Image.Image:
    arr = np.array(bild.convert("RGB"))
    if maske.shape != arr.shape[:2]:
        raise ValueError(f"Maske {maske.shape} passt nicht zum Bild {arr.shape[:2]}")
    arr[maske] = 0
    return Image.fromarray(arr)


# ---------------------------------------------------------------- codes

def _punkte_zu_rechteck(punkte, breite: int, hoehe: int) -> Rechteck:
    xs = [float(p[0]) for p in punkte]
    ys = [float(p[1]) for p in punkte]
    return (max(0.0, min(xs) / breite - CODE_RAND), max(0.0, min(ys) / hoehe - CODE_RAND),
            min(1.0, max(xs) / breite + CODE_RAND), min(1.0, max(ys) / hoehe + CODE_RAND))


def _gruppen(punkte) -> list:
    if punkte is None:
        return []
    arr = np.asarray(punkte, dtype=float)
    return list(arr.reshape(-1, 4, 2)) if arr.size else []


@dataclass
class Code:
    """A detected code. `sicher`: decodable or plausible shape -> blacked out automatically; otherwise a suspicion
    that the user has to answer. Iterates like its rectangle (x0, y0, x1, y1)."""
    rechteck: Rechteck
    sicher: bool
    art: str  # "qr" | "barcode"

    def __iter__(self):
        return iter(self.rechteck)

    def __getitem__(self, i):
        return self.rechteck[i]

    def __len__(self) -> int:
        return len(self.rechteck)


def _texte(ergebnis, anzahl: int) -> list[bool]:
    """Which of `anzahl` groups were decoded (non-empty text); anything unexpected counts as not decoded."""
    if not isinstance(ergebnis, (tuple, list)) or not ergebnis or not ergebnis[0]:
        return [False] * anzahl
    texte = ergebnis[1] if len(ergebnis) > 1 else []
    if isinstance(texte, str):
        texte = [texte]
    texte = list(texte or [])
    return [bool(texte[i]) if i < len(texte) else False for i in range(anzahl)]


def _qr_treffer(grau: np.ndarray) -> list[tuple[np.ndarray, bool]]:
    """QR candidates as (4 corner points in pixels, decoded?) in detection order."""
    import cv2  # comes with rapidocr

    detektor = cv2.QRCodeDetector()
    gruppen: list = []
    try:
        ok, punkte = detektor.detectMulti(grau)
        if ok:
            gruppen = _gruppen(punkte)
    except cv2.error:
        pass
    if gruppen:
        try:
            dekodiert = _texte(detektor.decodeMulti(grau, np.asarray(gruppen, dtype=np.float32)), len(gruppen))
        except (cv2.error, TypeError, ValueError):
            dekodiert = [False] * len(gruppen)
        return list(zip(gruppen, dekodiert))
    try:
        ok, punkte = detektor.detect(grau)
        if ok:
            gruppen = _gruppen(punkte)
    except cv2.error:
        pass
    treffer = []
    for g in gruppen:
        try:
            text = detektor.decode(grau, np.asarray(g, dtype=np.float32).reshape(1, 4, 2))[0]
        except (cv2.error, TypeError, ValueError, IndexError):
            text = ""
        treffer.append((g, bool(text)))
    return treffer


def _barcode_treffer(grau: np.ndarray) -> list[tuple[np.ndarray, bool]]:
    """1D barcode candidates as (4 corner points in pixels, decoded?) in detection order."""
    import cv2

    try:
        detektor = cv2.barcode.BarcodeDetector()
        ergebnis = detektor.detect(grau)
    except (cv2.error, AttributeError):
        return []
    if not ergebnis[0]:
        return []
    gruppen = _gruppen(ergebnis[1])
    try:
        dekodiert = _texte(detektor.decodeMulti(grau, np.asarray(gruppen, dtype=np.float32)), len(gruppen))
    except (cv2.error, AttributeError, TypeError, ValueError):
        dekodiert = [False] * len(gruppen)
    return list(zip(gruppen, dekodiert))


def _abstand(a, b) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def _im_bereich(wert: float, bereich: tuple[float, float]) -> bool:
    return bereich[0] <= wert <= bereich[1]


def _qr_plausibel(punkte, breite: int, hoehe: int) -> bool:
    """Roughly square (hull and opposite sides) and small compared to the page."""
    xs = [float(p[0]) for p in punkte]
    ys = [float(p[1]) for p in punkte]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    if w <= 0 or h <= 0 or w / breite > QR_MAX_BREITE:
        return False
    if not _im_bereich(w / h, QR_SEITENVERHAELTNIS):
        return False
    p = list(punkte)
    seiten = [_abstand(p[i], p[(i + 1) % 4]) for i in range(4)]
    if min(seiten) <= 0:
        return False
    return _im_bereich(seiten[0] / seiten[2], QR_SEITENVERHAELTNIS) and \
        _im_bereich(seiten[1] / seiten[3], QR_SEITENVERHAELTNIS)


def _barcode_plausibel(punkte, breite: int, hoehe: int) -> bool:
    xs = [float(p[0]) for p in punkte]
    ys = [float(p[1]) for p in punkte]
    return (max(xs) - min(xs)) / breite <= BARCODE_MAX_BREITE and (max(ys) - min(ys)) / hoehe <= BARCODE_MAX_HOEHE


def codes_finden(bild: Image.Image) -> list[Code]:
    """QR codes and 1D barcodes in detection order (QR first), each rectangle with a margin of CODE_RAND.
    A hit is `sicher` when it could be decoded or its shape is plausible; otherwise it is a suspicion."""
    grau = np.asarray(bild.convert("L"))
    breite, hoehe = bild.size
    codes: list[Code] = []
    for art, treffer, plausibel in (("qr", _qr_treffer(grau), _qr_plausibel),
                                    ("barcode", _barcode_treffer(grau), _barcode_plausibel)):
        for punkte, dekodiert in treffer:
            sicher = bool(dekodiert) or plausibel(punkte, breite, hoehe)
            codes.append(Code(_punkte_zu_rechteck(punkte, breite, hoehe), sicher, art))
    return codes


# ---------------------------------------------------------------- image-only PDF

def _jpeg(bild: Image.Image) -> bytes:
    puffer = io.BytesIO()
    bild.save(puffer, "JPEG", quality=JPEG_QUALITAET)  # fresh RGB image: JFIF header only, no EXIF/comments
    return puffer.getvalue()


def _pdf_schreiben(seiten: list[Image.Image], ziel: Path, dpi: int) -> None:
    """Minimal PDF writer: one JPEG image per page, nothing else (no /Info, no outlines, no annotations).
    Pillow always writes Title/dates and pdfium always adds an info dictionary, hence the own writer."""
    objekte: list[bytes] = []  # object n has index n - 1
    kinder = []
    for i, bild in enumerate(seiten):
        seite_nr, inhalt_nr, bild_nr = 3 + 3 * i, 4 + 3 * i, 5 + 3 * i
        kinder.append(f"{seite_nr} 0 R")
        b, h = bild.width * 72 / dpi, bild.height * 72 / dpi
        inhalt = f"q {b:.2f} 0 0 {h:.2f} 0 0 cm /Im0 Do Q".encode("ascii")
        daten = _jpeg(bild)
        objekte += [
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {b:.2f} {h:.2f}] "
             f"/Resources << /XObject << /Im0 {bild_nr} 0 R >> >> /Contents {inhalt_nr} 0 R >>").encode("ascii"),
            b"<< /Length %d >>\nstream\n" % len(inhalt) + inhalt + b"\nendstream",
            (f"<< /Type /XObject /Subtype /Image /Width {bild.width} /Height {bild.height} /ColorSpace /DeviceRGB "
             f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(daten)} >>\nstream\n").encode("ascii")
            + daten + b"\nendstream",
        ]
    objekte[:0] = [b"<< /Type /Catalog /Pages 2 0 R >>",
                   f"<< /Type /Pages /Kids [{' '.join(kinder)}] /Count {len(seiten)} >>".encode("ascii")]
    aus = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for nr, obj in enumerate(objekte, start=1):
        offsets.append(len(aus))
        aus += b"%d 0 obj\n" % nr + obj + b"\nendobj\n"
    xref = len(aus)
    aus += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objekte) + 1)
    aus += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    aus += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objekte) + 1, xref)
    ziel.write_bytes(bytes(aus))


def _nur_bilder(pfad: Path, seitenzahl: int) -> bool:
    """Read the written PDF back: right page count, no text, no metadata."""
    pdf = pdfium.PdfDocument(str(pfad))
    try:
        if len(pdf) != seitenzahl or any(v for v in pdf.get_metadata_dict().values()):
            return False
        return all(seite.get_textpage().get_text_range() == "" for seite in pdf)
    finally:
        pdf.close()


def pdf_bauen(bilder: list[Path], ziel: Path, dpi: int = 200) -> None:
    """Image-only PDF from the given page images (scaled to `dpi`), written atomically via `<ziel>.tmp`.
    No text layer, no metadata; raises (and leaves nothing behind) if the read-back check fails."""
    if not bilder:
        raise ValueError("Keine Seiten fuer das PDF.")
    seiten = []
    for pfad in bilder:
        with Image.open(pfad) as b:
            quelle_dpi = float((b.info.get("dpi") or (RENDER_DPI, RENDER_DPI))[0]) or RENDER_DPI
            bild = b.convert("RGB")
        if abs(quelle_dpi - dpi) > 1:
            faktor = dpi / quelle_dpi
            bild = bild.resize((max(1, round(bild.width * faktor)), max(1, round(bild.height * faktor))),
                               Image.LANCZOS)
        seiten.append(bild)
    tmp = ziel.with_name(ziel.name + ".tmp")
    try:
        _pdf_schreiben(seiten, tmp, dpi)
        if not _nur_bilder(tmp, len(seiten)):
            raise RuntimeError("PDF enthaelt Text oder Metadaten.")
        os.replace(tmp, ziel)
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- final checks

def _zeilen(boxen: list[Box]) -> list[list[Box]]:
    """Group boxes into text lines (vertical centre inside the line's first box), sorted left to right."""
    zeilen: list[list[Box]] = []
    for b in sorted(boxen, key=lambda b: (b.yc, b.x0)):
        for z in zeilen:
            if z[0].y0 <= b.yc <= z[0].y1:
                z.append(b)
                break
        else:
            zeilen.append([b])
    return [sorted(z, key=lambda b: b.x0) for z in zeilen]


def _bbox(boxen: list[Box]) -> list[float]:
    return [min(b.x0 for b in boxen), min(b.y0 for b in boxen), max(b.x1 for b in boxen), max(b.y1 for b in boxen)]


def _treffer(boxen: list[Box], seite: int, kunde: Kunde, quelle: str) -> list[Treffer]:
    """Hits per box; a line is also checked as a whole (a name torn across two boxes), reported on the line."""
    treffer: list[Treffer] = []
    for zeile in _zeilen(boxen):
        in_boxen: set[str] = set()
        for b in zeile:
            for art in echtwerte_im_text(b.text, kunde):
                in_boxen.add(art)
                treffer.append(Treffer(seite, [b.x0, b.y0, b.x1, b.y1], art, quelle))
        if len(zeile) > 1:
            for art in echtwerte_im_text(" ".join(b.text for b in zeile), kunde):
                if art not in in_boxen:
                    treffer.append(Treffer(seite, _bbox(zeile), art, quelle))
    return treffer


def _bedeckt(b: Box, maske: np.ndarray) -> bool:
    hoehe, breite = maske.shape
    x0, y0, x1, y1 = _aussen((b.x0, b.y0, b.x1, b.y1), breite, hoehe)
    if x1 <= x0 or y1 <= y0:
        return False
    return bool(maske[y0:y1, x0:x1].all())


def endkontrolle_a(seite: Seite, maske: np.ndarray, kunde: Kunde) -> list[Treffer]:
    """Check A: every text box of the original reading (text layer or OCR) that is not fully black is searched for
    the customer's name and birth date."""
    sichtbar = [b for b in seite.boxes if not _bedeckt(b, maske)]
    return _treffer(sichtbar, seite.nr, kunde, "lesung")


def _fast_schwarz(bild: Image.Image) -> bool:
    grau = np.asarray(bild.convert("L"))
    return grau.size > 0 and float((grau < DUNKEL).mean()) >= FAST_SCHWARZ


def endkontrolle_b(bild: Image.Image, seite_nr: int, kunde: Kunde) -> tuple[list[Treffer], bool]:
    """Check B: OCR of the redacted image. Returns the hits and whether the page was readable enough to trust the
    check (at least MIN_OCR_ZEICHEN characters, or the page is almost entirely black)."""
    boxen = ocr.erkennen(bild, seite_nr)
    zeichen = sum(len(b.text.strip()) for b in boxen)
    lesbar = zeichen >= MIN_OCR_ZEICHEN or _fast_schwarz(bild)
    return _treffer(boxen, seite_nr, kunde, "ergebnis"), lesbar
