from __future__ import annotations

import ctypes
import dataclasses
import json
import re
from pathlib import Path

import pdfplumber
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from labor_app.pipeline import farbe, ocr
from labor_app.pipeline.boxes import Box, Seite

RENDER_DPI = 300
MIN_TEXT_ZEICHEN = 30


def _yc(w: dict) -> float:
    return (w["top"] + w["bottom"]) / 2


def _segment_box(seg: list[dict], breite: float, hoehe: float, seite: int) -> Box:
    return Box(
        seite=seite,
        x0=min(w["x0"] for w in seg) / breite,
        y0=min(w["top"] for w in seg) / hoehe,
        x1=max(w["x1"] for w in seg) / breite,
        y1=max(w["bottom"] for w in seg) / hoehe,
        text=" ".join(w["text"] for w in seg),
        konfidenz=1.0,
        quelle="text",
        farbe=farbe.mehrheit([(farbe.klassifizieren(w.get("non_stroking_color")), len(w["text"])) for w in seg]),
    )


def woerter_zu_zeilen(woerter: list[dict], breite: float, hoehe: float, seite: int) -> list[Box]:
    """pdfplumber-Woerter zu Zeilensegmenten zusammenfassen (aehnlich den OCR-Zeilen).

    Gleiche Hoehe (Mittelpunkt-Abstand < halbe Zeichenhoehe) = gleiche Reihe.
    Innerhalb einer Reihe trennt eine Luecke >= 1 Zeichenhoehe zwei Segmente (Spaltenwechsel).
    """
    reihen: list[list[dict]] = []
    for w in sorted(woerter, key=_yc):
        h = w["bottom"] - w["top"]
        if reihen:
            r = reihen[-1]
            ryc = sum(_yc(v) for v in r) / len(r)
            if abs(_yc(w) - ryc) < h * 0.5:
                r.append(w)
                continue
        reihen.append([w])
    boxen: list[Box] = []
    for r in reihen:
        r.sort(key=lambda w: w["x0"])
        segment = [r[0]]
        for w in r[1:]:
            h = w["bottom"] - w["top"]
            if w["x0"] - segment[-1]["x1"] < h * 1.0:
                segment.append(w)
            else:
                boxen.append(_segment_box(segment, breite, hoehe, seite))
                segment = [w]
        boxen.append(_segment_box(segment, breite, hoehe, seite))
    return boxen


Rechteck = tuple[float, float, float, float]  # (links, unten, rechts, oben)
Matrix = tuple[float, float, float, float, float, float]  # PDF-Matrix (a, b, c, d, e, f)
EINHEIT: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
MAX_FORM_TIEFE = 15  # tiefer verschachtelte Formulare: Erkennung bricht ab -> OCR (fail closed)


def _clip_rechteck(raw) -> Rechteck | None:
    """Grenzrechteck des Clip-Pfads (Schnitt der Teilpfade) oder None ohne Clip-Pfad.

    Koordinaten im Raum des Elternelements (Seite bzw. umschliessendes Formular)."""
    clip = pdfium_c.FPDFPageObj_GetClipPath(raw)
    if not clip:
        return None
    anzahl = pdfium_c.FPDFClipPath_CountPaths(clip)  # -1: kein Clip-Pfad gesetzt
    rechteck = None
    for i in range(anzahl):
        xs, ys = [], []
        for j in range(pdfium_c.FPDFClipPath_CountPathSegments(clip, i)):
            seg = pdfium_c.FPDFClipPath_GetPathSegment(clip, i, j)
            x, y = ctypes.c_float(), ctypes.c_float()
            pdfium_c.FPDFPathSegment_GetPoint(seg, x, y)
            xs.append(x.value)
            ys.append(y.value)
        if not xs:
            continue
        r = (min(xs), min(ys), max(xs), max(ys))
        rechteck = r if rechteck is None else _schnitt(rechteck, r)
    return rechteck


def _schnitt(a: Rechteck, b: Rechteck) -> Rechteck:
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def _verketten(innen: Matrix, aussen: Matrix) -> Matrix:
    """Erst `innen`, dann `aussen` anwenden (PDF-Zeilenvektor-Konvention: innen x aussen)."""
    a, b, c, d, e, f = innen
    aa, bb, cc, dd, ee, ff = aussen
    return (a * aa + b * cc, a * bb + b * dd, c * aa + d * cc, c * bb + d * dd,
            e * aa + f * cc + ee, e * bb + f * dd + ff)


def _abbilden(r: Rechteck, m: Matrix) -> Rechteck:
    """Grenzrechteck des mit `m` abgebildeten Rechtecks."""
    a, b, c, d, e, f = m
    punkte = [(a * x + c * y + e, b * x + d * y + f) for x in (r[0], r[2]) for y in (r[1], r[3])]
    return (min(p[0] for p in punkte), min(p[1] for p in punkte),
            max(p[0] for p in punkte), max(p[1] for p in punkte))


def _matrix(raw) -> Matrix:
    m = pdfium_c.FS_MATRIX()
    if not pdfium_c.FPDFPageObj_GetMatrix(raw, m):
        raise ValueError("Matrix nicht lesbar")
    return (m.a, m.b, m.c, m.d, m.e, m.f)


def _grenzen(raw) -> Rechteck:
    links, unten, rechts, oben = (ctypes.c_float() for _ in range(4))
    if not pdfium_c.FPDFPageObj_GetBounds(raw, links, unten, rechts, oben):
        raise ValueError("Grenzen nicht lesbar")
    return (links.value, unten.value, rechts.value, oben.value)


def _alpha(funktion, raw) -> int:
    r, g, b, a = (ctypes.c_uint() for _ in range(4))
    if not funktion(raw, r, g, b, a):
        raise ValueError("Farbe nicht lesbar")
    return a.value


def _skala(m: Matrix) -> tuple[float, float]:
    """Laenge der abgebildeten Einheitsvektoren in x- und y-Richtung."""
    a, b, c, d, _, _ = m
    return (a * a + b * b) ** 0.5, (c * c + d * d) ** 0.5


CLIP_TOLERANZ_PT = 1.0  # so weit darf Text ueber seinen Clip-Pfad bzw. die CropBox hinausragen
MIN_SCHRIFT_PT = 1.0  # kleinere wirksame Schrift (inkl. Tz-Stauchung) gilt als versteckt
MIN_ZEICHEN_PT = 0.5  # pdfplumber-Zeichen (kein Leerraum) schmaler oder flacher als das gilt als versteckt
# Tr 0-2 zeichnen Text sichtbar. Tr 3 zeichnet nichts, Tr 7 nur einen Clip; Tr 4-6 fuegen den Text dem Clip
# hinzu, der spaeteren Text als Glyphenform beschneiden kann (pdfium legt solche Text-Clips nicht offen).
SICHTBARE_MODI = {pdfium_c.FPDF_TEXTRENDERMODE_FILL, pdfium_c.FPDF_TEXTRENDERMODE_STROKE,
                  pdfium_c.FPDF_TEXTRENDERMODE_FILL_STROKE}


def _drehen_norm(u: float, v: float, drehung: int) -> tuple[float, float]:
    """Normierte Lage auf der ungedrehten Seite (u von links, v von oben) -> Lage auf der angezeigten Seite."""
    return {0: (u, v), 90: (1 - v, u), 180: (1 - u, 1 - v), 270: (v, 1 - u)}[drehung % 360]


def _text_versteckt(raw, ctm: Matrix, clips: list[Rechteck]) -> bool:
    """Ist das Textobjekt versteckt? Seine Grenzen liegen im Raum seines Formulars, `ctm` bildet diesen Raum
    auf die Seite ab, `clips` sind die bereits auf die Seite abgebildeten Clips umschliessender Formulare.
    - Darstellungsmodus nicht Tr 0-2 (Tr 3-7, unbekannt),
    - ganz transparent (Alpha 0) in einem Modus, der fuellt (Tr 0/2) bzw. zieht (Tr 1/2),
    - winzig: wirksame Schrift (Groesse x Text-Matrix x Formular-Matrizen, inkl. Tz) < MIN_SCHRIFT_PT,
    - ragt (auch nur teilweise) ueber den Schnitt des eigenen und aller umschliessenden Clip-Pfade hinaus."""
    modus = pdfium_c.FPDFTextObj_GetTextRenderMode(raw)
    if modus not in SICHTBARE_MODI:
        return True
    fuellt = modus in (pdfium_c.FPDF_TEXTRENDERMODE_FILL, pdfium_c.FPDF_TEXTRENDERMODE_FILL_STROKE)
    zieht = modus in (pdfium_c.FPDF_TEXTRENDERMODE_STROKE, pdfium_c.FPDF_TEXTRENDERMODE_FILL_STROKE)
    if fuellt and _alpha(pdfium_c.FPDFPageObj_GetFillColor, raw) == 0:
        return True
    if zieht and _alpha(pdfium_c.FPDFPageObj_GetStrokeColor, raw) == 0:
        return True
    groesse = ctypes.c_float()
    if not pdfium_c.FPDFTextObj_GetFontSize(raw, groesse):
        raise ValueError("Schriftgroesse nicht lesbar")
    sx, sy = _skala(_verketten(_matrix(raw), ctm))
    if abs(groesse.value) * min(sx, sy) < MIN_SCHRIFT_PT:
        return True
    eigener = _clip_rechteck(raw)
    alle = clips + ([_abbilden(eigener, ctm)] if eigener is not None else [])
    if not alle:
        return False
    clip = alle[0]
    for r in alle[1:]:
        clip = _schnitt(clip, r)
    links, unten, rechts, oben = _abbilden(_grenzen(raw), ctm)
    t = CLIP_TOLERANZ_PT
    return links < clip[0] - t or unten < clip[1] - t or rechts > clip[2] + t or oben > clip[3] + t


def _objekte_versteckt(handles: list, ctm: Matrix, clips: list[Rechteck], tiefe: int) -> bool:
    """Seiten- bzw. Formularobjekte rekursiv pruefen. Ein Clip-Pfad am Formularobjekt (z. B.
    `q 40 600 1 200 re W n /F1 Do Q`) gilt fuer alles darin: er wird mit der Matrix des Elternraums auf die
    Seite abgebildet und an alle enthaltenen (auch tiefer verschachtelten) Textobjekte weitergereicht."""
    if tiefe > MAX_FORM_TIEFE:
        raise ValueError("Formulare zu tief verschachtelt")
    for raw in handles:
        typ = pdfium_c.FPDFPageObj_GetType(raw)
        if typ == pdfium_c.FPDF_PAGEOBJ_TEXT:
            if _text_versteckt(raw, ctm, clips):
                return True
        elif typ == pdfium_c.FPDF_PAGEOBJ_FORM:
            eigener = _clip_rechteck(raw)
            innen = clips + ([_abbilden(eigener, ctm)] if eigener is not None else [])
            kinder = [pdfium_c.FPDFFormObj_GetObject(raw, i) for i in range(pdfium_c.FPDFFormObj_CountObjects(raw))]
            if _objekte_versteckt(kinder, _verketten(_matrix(raw), ctm), innen, tiefe + 1):
                return True
    return False


class _Anzeige:
    """Umrechnung pdfplumber-Punkte -> normierte Lage 0..1 im sichtbaren Bereich (CropBox) der angezeigten,
    ggf. gedrehten Seite - dieselbe Lage wie im gerenderten Bild."""

    def __init__(self, p_seite, seite: pdfium.PdfPage):
        mx0, my0, mx1, my1 = seite.get_mediabox()
        cx0, cy0, cx1, cy1 = seite.get_cropbox()
        u0, u1 = (cx0 - mx0) / (mx1 - mx0), (cx1 - mx0) / (mx1 - mx0)
        v0, v1 = (my1 - cy1) / (my1 - my0), (my1 - cy0) / (my1 - my0)
        ecken = [_drehen_norm(u0, v0, seite.get_rotation()), _drehen_norm(u1, v1, seite.get_rotation())]
        self.x0, self.x1 = min(e[0] for e in ecken), max(e[0] for e in ecken)
        self.y0, self.y1 = min(e[1] for e in ecken), max(e[1] for e in ecken)
        self.breite, self.hoehe = float(p_seite.width), float(p_seite.height)
        self.breite_pt = (self.x1 - self.x0) * self.breite  # sichtbarer Bereich in Punkten
        self.hoehe_pt = (self.y1 - self.y0) * self.hoehe

    def norm(self, x: float, y: float) -> tuple[float, float]:
        return ((x / self.breite - self.x0) / (self.x1 - self.x0), (y / self.hoehe - self.y0) / (self.y1 - self.y0))

    def ganz_sichtbar(self, c: dict) -> bool:
        """Liegt das Zeichen (bis auf CLIP_TOLERANZ_PT) komplett im sichtbaren Bereich?"""
        tx, ty = CLIP_TOLERANZ_PT / self.breite_pt, CLIP_TOLERANZ_PT / self.hoehe_pt
        x0, top = self.norm(c["x0"], c["top"])
        x1, bottom = self.norm(c["x1"], c["bottom"])
        return x0 >= -tx and top >= -ty and x1 <= 1 + tx and bottom <= 1 + ty

    def wort(self, w: dict) -> dict:
        x0, top = self.norm(w["x0"], w["top"])
        x1, bottom = self.norm(w["x1"], w["bottom"])
        return {**w, "x0": x0 * self.breite_pt, "x1": x1 * self.breite_pt,
                "top": top * self.hoehe_pt, "bottom": bottom * self.hoehe_pt}


def textebene_vertrauenswuerdig(p_seite, seite: pdfium.PdfPage) -> bool:
    """Darf die Textebene dieser Seite gelesen werden? Nein, sobald sie Text enthaelt, der nicht sichtbar ist:
    - Textobjekte im unsichtbaren oder Clip-Darstellungsmodus (Tr 3-7),
    - ganz transparente (Alpha 0) und winzige Textobjekte (wirksame Schrift < MIN_SCHRIFT_PT),
    - Textobjekte, die (auch nur teilweise) ausserhalb ihres Clip-Pfads oder des Clip-Pfads eines
      umschliessenden Formulars (Form-XObject, beliebig verschachtelt) liegen,
    - Zeichen, die (auch nur teilweise) ausserhalb der CropBox liegen oder winzig sind (< MIN_ZEICHEN_PT).
    Solche Seiten werden stattdessen per OCR aus dem gerenderten Bild gelesen: das Bild enthaelt nur, was
    sichtbar gezeichnet wird. Jeder Fehler bei der Erkennung zaehlt ebenfalls als "nein" (fail closed)."""
    try:
        anzeige = _Anzeige(p_seite, seite)
        for c in p_seite.chars:
            if not anzeige.ganz_sichtbar(c):
                return False
            if c["text"].strip() and (c["width"] < MIN_ZEICHEN_PT or c["height"] < MIN_ZEICHEN_PT):
                return False
        anzahl = pdfium_c.FPDFPage_CountObjects(seite.raw)
        handles = [pdfium_c.FPDFPage_GetObject(seite.raw, i) for i in range(anzahl)]
        return not _objekte_versteckt(handles, EINHEIT, [], 0)
    except Exception:  # noqa: BLE001 - fail closed: jeder Erkennungsfehler fuehrt zur OCR
        return False


# Bekannte Grenzen der Erkennung (auf Textseiten unerkannt):
# - Text in Hintergrundfarbe (z. B. weiss auf weiss) und Text unter einem deckenden (z. B. weissen) Rechteck,
# - Text unter nicht rechteckigen Clip-Pfaden und unter Vereinigungen mehrerer Rechtecke in einem Clip-Pfad
#   (verglichen wird jeweils das Grenzrechteck); ebenso gedrehte oder gescherte Clips (Grenzrechteck nach
#   der Abbildung auf die Seite),
# - Transparenz ueber Soft-Masks, Blend-Modi oder Gruppen-Alpha (geprueft wird nur Alpha 0 des Textobjekts).
# Dort greifen weiter die Positivliste der Vorlage (nur Vorlagen-Bereiche gehen an Claude) und die
# Echtwerte-Pruefung vor der Freigabe. Auf OCR-Seiten ist versteckter Text dagegen per Konstruktion ausgeschlossen.


GEKLEBT = re.compile(r"[a-zäöüß]{2}[A-ZÄÖÜ]|[A-Za-zäöüß]{3}\d{2}")  # "MikrobiotaSulfat", "Nummer12"
GEKLEBT_ANTEIL = 0.05   # this share of glued words: the text layer has narrow spaces
GEKLEBT_MIN_WOERTER = 20  # too few words for a share (graphic pages)
ENGE_TOLERANZ = 1.5     # pdfplumber default is 3; narrower splits glued words but tears kerned ones ("T estosteron")
FARB_ATTRIBUTE = ["non_stroking_color"]


def _woerter(p_seite) -> list[dict]:
    """Words of the text layer. Some PDFs set spaces narrower than the default tolerance, so whole lines come out
    glued ("Abnahmeam01.02.2000", "SeltenePilzeMikrobiota"): labels then never stand alone as anchors. Only such
    pages are read with a narrower tolerance; ordinary pages keep the default, where it would tear kerned words."""
    # The fill colour rides along per word (a colour change also ends a word); see farbe.klassifizieren.
    woerter = p_seite.extract_words(extra_attrs=FARB_ATTRIBUTE)
    geklebt = sum(1 for w in woerter if GEKLEBT.search(w["text"]))
    if len(woerter) >= GEKLEBT_MIN_WOERTER and geklebt / len(woerter) >= GEKLEBT_ANTEIL:
        return p_seite.extract_words(x_tolerance=ENGE_TOLERANZ, extra_attrs=FARB_ATTRIBUTE)
    return woerter


def seiten_extrahieren(pdf_pfad: Path, ziel_ordner: Path) -> list[Seite]:
    """Je Seite: Bild speichern, Zeilen-Boxen aus der Textebene oder per OCR aus dem gerenderten Bild.

    OCR bei Scans (zu wenig Text) und bei Seiten, deren Textebene versteckten Text enthaelt."""
    ziel_ordner.mkdir(parents=True, exist_ok=True)
    seiten: list[Seite] = []
    pdf = pdfium.PdfDocument(str(pdf_pfad))
    try:
        with pdfplumber.open(str(pdf_pfad)) as plumber:
            for i, p_seite in enumerate(plumber.pages):
                bild_name = f"seite_{i + 1}.png"
                bild = pdf[i].render(scale=RENDER_DPI / 72).to_pil().convert("RGB")
                boxen, quelle = None, "ocr"
                if textebene_vertrauenswuerdig(p_seite, pdf[i]):
                    anzeige = _Anzeige(p_seite, pdf[i])
                    woerter = [anzeige.wort(w) for w in _woerter(p_seite)]
                    if sum(len(w["text"]) for w in woerter) >= MIN_TEXT_ZEICHEN:
                        boxen = woerter_zu_zeilen(woerter, anzeige.breite_pt, anzeige.hoehe_pt, i)
                        quelle = "text"
                if boxen is None:
                    bild, boxen = ocr.erkennen_begradigt(bild, seite=i)
                    # Colour from the stored (deskewed) image, the same one the boxes refer to.
                    boxen = [dataclasses.replace(b, farbe=farbe.aus_bild(bild, b)) for b in boxen]
                bild.save(ziel_ordner / bild_name)
                seiten.append(Seite(nr=i, boxes=boxen, bild=bild_name, quelle=quelle))
    finally:
        pdf.close()
    return seiten


def seiten_speichern(seiten: list[Seite], pfad: Path) -> None:
    pfad.write_text(json.dumps([s.to_dict() for s in seiten], ensure_ascii=False), encoding="utf-8")


def seiten_laden(pfad: Path) -> list[Seite]:
    return [Seite.from_dict(d) for d in json.loads(pfad.read_text(encoding="utf-8"))]
