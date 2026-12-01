"""Graphic areas (section type "bild"): a crop of the page image goes to Claude as PNG.

Fail closed: only sections the template names as "bild" give graphics (positive list); the page header and footer
band are never part of a crop; covers (`Bereich.abdeckungen`) and excluded boxes are filled white; every graphic is
read by OCR before the release. A customer value in a graphic is a hard check point, something that only looks like a
date or a number is a soft template check point (rule `grafik|format|bN`).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Callable, Iterable

from PIL import Image

from labor_app.db import Kunde
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.funde import GRAFIK, Fund
from labor_app.pipeline.pruefung import ECHTWERT_ARTEN, FORMAT_MUSTER, echtwerte_im_text
from labor_app.pipeline.tabelle import _grenzen, _starts_ab
from labor_app.pipeline.vorlage import Vorlage, kopf_je_seite

ZIEL_DPI = 150  # resolution of the PNG for Claude
QUELL_DPI = 300  # resolution of the stored page images (extract.RENDER_DPI)
MAX_GRAFIKEN = 20  # more per report: the template probably catches too much (check point)
MIN_HOEHE = 0.005  # page fraction: thinner crops are dropped (nothing to see)
ZU_VIELE = "grafik|zu_viele"


def regel_format(bereich_index: int) -> str:
    return f"grafik|format|b{bereich_index}"


def regel_start(bereich_index: int) -> str:
    return f"grafik|start_fehlt|b{bereich_index}"


@dataclass
class GrafikAusschnitt:
    bereich_index: int  # index in vorlage.bereiche
    titel: str  # section title from the template (never text from the report)
    seite: int  # 0-based page
    bbox: list[float]  # [x0, y0, x1, y1] page fraction

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> GrafikAusschnitt:
        return GrafikAusschnitt(int(d["bereich_index"]), str(d["titel"]), int(d["seite"]),
                                [float(x) for x in d["bbox"]])


def ausschnitte(vorlage: Vorlage, seiten: list[Seite], funde: list[Fund] | None = None) -> list[GrafikAusschnitt]:
    """Crops of all "bild" sections, in template order, one per page the section covers. Located like a text section:
    start text (content below its row), end text (content above it), horizontal frame shifted with the start text,
    `nur_seite` restricts to one page. Header and footer band are cut off. No start found -> no graphic; if `funde`
    is given, a soft template check point is appended for it (not silently skipped)."""
    if not any(b.typ == "bild" for b in vorlage.bereiche) or not seiten:
        return []
    kopf = kopf_je_seite(vorlage, seiten)
    ab_je = _starts_ab(vorlage, seiten, kopf)
    alle = sorted((b for s in seiten for b in s.boxes), key=lambda b: (b.seite, b.yc))
    nummern = sorted(s.nr for s in seiten)
    ergebnis: list[GrafikAusschnitt] = []
    for idx, bereich in enumerate(vorlage.bereiche):
        if bereich.typ != "bild":
            continue
        g = _grenzen(alle, vorlage, bereich.start_anker, bereich.start_anker_x, bereich.x0, bereich.x1,
                     bereich.ende_anker, bereich.ab_anfang, bereich.bis_ende, nur_seite=bereich.nur_seite,
                     kopf=kopf, ab=ab_je.get(idx))
        if g is None:
            if funde is not None and not bereich.ab_anfang:
                funde.append(Fund(GRAFIK, f"Grafik-Bereich '{bereich.titel}': Der Start-Text '{bereich.start_anker}' "
                                          f"kommt in diesem Bericht nicht vor, deshalb geht von hier keine Grafik an "
                                          f"Claude. Oeffne 'Labor anlernen' Schritt 3 und waehle den Start neu.",
                                  regel=regel_start(idx)))
            continue
        x0 = max(0.0, bereich.x0 + g.dx)
        x1 = min(1.0, bereich.x1 + g.dx)
        if x1 - x0 <= 0:
            continue
        letzte = g.ende.seite if g.ende is not None else nummern[-1]
        for nr in nummern:
            if nr < g.start.seite or nr > letzte:
                continue
            if bereich.nur_seite is not None and nr != bereich.nur_seite:
                continue
            oben = kopf.get(nr, vorlage.seitenkopf_bis)
            if nr == g.start.seite:
                oben = max(oben, g.start_unten)
            unten = vorlage.seitenfuss_ab
            if g.ende is not None and nr == g.ende.seite:
                unten = min(unten, g.ende.y0)
            oben, unten = max(0.0, oben), min(1.0, unten)
            if unten - oben < MIN_HOEHE:
                continue
            ergebnis.append(GrafikAusschnitt(idx, bereich.titel, nr, [x0, oben, x1, unten]))
    return ergebnis


def relativ(a: GrafikAusschnitt, box: Box) -> list[float] | None:
    """Rectangle of `box` relative to the crop (clipped), or None if it does not overlap."""
    x0, y0, x1, y1 = a.bbox
    w, h = x1 - x0, y1 - y0
    if box.seite != a.seite or w <= 0 or h <= 0:
        return None
    r = [max(0.0, (box.x0 - x0) / w), max(0.0, (box.y0 - y0) / h),
         min(1.0, (box.x1 - x0) / w), min(1.0, (box.y1 - y0) / h)]
    return r if r[0] < r[2] and r[1] < r[3] else None


def abdeckungen_fuer(a: GrafikAusschnitt, abdeckungen: Iterable[list[float]],
                     gesperrt: Iterable[Box] = ()) -> list[list[float]]:
    """The section's covers plus every excluded box that reaches into the crop (both filled white)."""
    ergebnis = [list(r) for r in abdeckungen]
    for b in gesperrt:
        r = relativ(a, b)
        if r is not None:
            ergebnis.append(r)
    return ergebnis


def _abgedeckt(a: GrafikAusschnitt, box: Box, abdeckungen: Iterable[list[float]]) -> bool:
    x0, y0, x1, y1 = a.bbox
    rx, ry = (box.xc - x0) / (x1 - x0), (box.yc - y0) / (y1 - y0)
    return any(r[0] <= rx <= r[2] and r[1] <= ry <= r[3] for r in abdeckungen)


def texte_im_ausschnitt(a: GrafikAusschnitt, boxen: Iterable[Box], abdeckungen: Iterable[list[float]]) -> list[str]:
    """Text-layer (or page OCR) lines whose centre lies in the crop and not under a cover: checked like the OCR."""
    x0, y0, x1, y1 = a.bbox
    abdeckungen = list(abdeckungen)
    return [b.text for b in boxen if b.seite == a.seite and x0 <= b.xc <= x1 and y0 <= b.yc <= y1
            and not _abgedeckt(a, b, abdeckungen)]


def rendern(seitenbild: Image.Image, a: GrafikAusschnitt, abdeckungen: Iterable[list[float]],
            quell_dpi: int = QUELL_DPI) -> Image.Image:
    """The crop of the page image at ZIEL_DPI, covers (relative to the crop) filled white. A fresh RGB image: no
    metadata of the source travels along."""
    seite = seitenbild.convert("RGB")
    breite, hoehe = seite.size
    x0, y0, x1, y1 = a.bbox
    links, oben = round(x0 * breite), round(y0 * hoehe)
    rechts, unten = max(links + 1, round(x1 * breite)), max(oben + 1, round(y1 * hoehe))
    bild = Image.new("RGB", (rechts - links, unten - oben), "white")
    bild.paste(seite.crop((links, oben, rechts, unten)), (0, 0))
    w, h = bild.size
    weiss = Image.new("RGB", bild.size, "white")
    for r in abdeckungen:
        kasten = (int(r[0] * w), int(r[1] * h), min(w, int(r[2] * w + 0.999)), min(h, int(r[3] * h + 0.999)))
        if kasten[0] < kasten[2] and kasten[1] < kasten[3]:
            bild.paste(weiss.crop(kasten), kasten[:2])
    faktor = ZIEL_DPI / quell_dpi
    if faktor != 1:
        bild = bild.resize((max(1, round(w * faktor)), max(1, round(h * faktor))), Image.LANCZOS)
    return bild


def ocr_lesen(bild: Image.Image) -> list[str]:
    """Text lines of a graphic by OCR (the image is enlarged first: small labels at 150 dpi are hard to read)."""
    from labor_app.pipeline import ocr

    gross = bild.resize((bild.width * 2, bild.height * 2), Image.LANCZOS)
    return [b.text for b in ocr.erkennen(gross, 0)]


def pruefen(bild: Image.Image, kunde: Kunde, ocr: Callable[[Image.Image], list] | None = None,
            a: GrafikAusschnitt | None = None, nummer: int = 1, texte: Iterable[str] = ()) -> list[Fund]:
    """Check points of one graphic. `ocr(bild)` -> text lines (or boxes with `.text`); None: `ocr_lesen`. `texte`:
    further lines that lie in the graphic (text layer). Customer value -> hard; date/number pattern -> soft template
    check point `grafik|format|bN`. Messages stay in the vault (they name the kind, not the value)."""
    lesen = ocr if ocr is not None else ocr_lesen
    zeilen = [z if isinstance(z, str) else str(getattr(z, "text", "")) for z in lesen(bild)]
    text = "\n".join([*zeilen, *texte])
    idx = a.bereich_index if a is not None else 0
    titel = a.titel if a is not None else ""
    seite, bbox = (a.seite, list(a.bbox)) if a is not None else (None, None)
    wo = f"Grafik {nummer} ('{titel}'{f', Seite {seite + 1}' if seite is not None else ''})"
    funde: list[Fund] = []
    treffer = echtwerte_im_text(text, kunde)
    if treffer:
        funde.append(Fund(GRAFIK, f"{', '.join(treffer)} der Kundin/des Kunden in {wo}. Die Grafik darf so nicht an "
                                  f"Claude - zieh in 'Labor anlernen' Schritt 3 eine Abdeckung darueber oder entferne "
                                  f"den Grafik-Bereich.", seite=seite, bbox=bbox, hart=True))
    for name, muster in FORMAT_MUSTER:
        if muster.search(text):
            funde.append(Fund(GRAFIK, f"In {wo} steht etwas, das wie eine persoenliche Angabe aussieht ({name}). Ist "
                                      f"es eine, zieh in 'Labor anlernen' Schritt 3 eine Abdeckung darueber - sonst "
                                      f"klicke 'Passt so'.", seite=seite, bbox=bbox, regel=regel_format(idx)))
    return funde


def echtwert_arten(f: Fund) -> list[str]:
    """Kinds of customer data ("Vorname", "Nachname", "Geburtsdatum") a hard graphic check point of `pruefen` names
    (its message starts with them). Unknown format: one generic kind, so nothing is silently dropped."""
    kopf = f.meldung.split(" der Kundin", 1)[0]
    arten = [a for a in kopf.split(", ") if a in ECHTWERT_ARTEN]
    return arten or ["Name/Geburtsdatum"]


def anzahl_pruefen(liste: list[GrafikAusschnitt]) -> list[Fund]:
    """More than MAX_GRAFIKEN graphics per report: the template probably catches too much (soft template point)."""
    if len(liste) <= MAX_GRAFIKEN:
        return []
    return [Fund(GRAFIK, f"Die Vorlage liefert {len(liste)} Grafiken aus diesem Bericht (mehr als {MAX_GRAFIKEN}). "
                         f"Pruefe in 'Labor anlernen' Schritt 3, ob die Grafik-Bereiche zu viel erfassen.",
                 regel=ZU_VIELE)]
