from __future__ import annotations

import re
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from labor_app.pipeline.boxes import Box, Seite, beginnt_mit
from labor_app.pipeline import pruefpunkte as pp
from labor_app.pipeline.funde import BEREICH, FARBE, VOLLSTAENDIGKEIT, Fund
from labor_app.pipeline.vorlage import Ausschluss, Bereich, Spalte, Vorlage, kopf_je_seite
from labor_app.pipeline.werte import (Wert, einheit_normalisieren, flag_aus_text, parse_datum, parse_referenz,
                                     parse_wert)

AUSGABE_ROLLEN = ("parameter", "wert", "einheit", "referenz", "flag", "vorwert")
UNLESERLICH = "[unleserlich]"
KONF_TEXT_MIN = 0.7
RAUSCHEN_KONF = 0.8
RAGT_MIN = 0.005  # so weit muss Text aus einer ignorierten Spalte in eine verwendete reichen


@dataclass
class Zelle:
    text: str = ""
    boxen: list[Box] = field(default_factory=list)

    @property
    def konfidenz(self) -> float:
        return min((b.konfidenz for b in self.boxen), default=1.0)

    def to_dict(self) -> dict:
        return {"text": self.text, "boxen": [b.to_dict() for b in self.boxen]}

    @staticmethod
    def from_dict(d: dict) -> Zelle:
        return Zelle(d["text"], [Box.from_dict(b) for b in d["boxen"]])


@dataclass
class Zeile:
    art: str  # ergebnis | text
    zellen: dict[str, Zelle]
    abschnitt: int = 0
    entfernt: bool = False
    absatz: bool = False  # text row starts a new paragraph
    ueberschrift: bool = False  # text row is a group heading inside a table section (rendered bold)

    @property
    def _boxen(self) -> list[Box]:
        return [b for z in self.zellen.values() for b in z.boxen]

    @property
    def seite(self) -> int | None:
        boxen = self._boxen
        return boxen[0].seite if boxen else None

    @property
    def bbox(self) -> list[float] | None:
        boxen = [b for b in self._boxen if b.seite == self.seite]
        if not boxen:
            return None
        return [min(b.x0 for b in boxen), min(b.y0 for b in boxen), max(b.x1 for b in boxen), max(b.y1 for b in boxen)]

    def to_dict(self) -> dict:
        return {"art": self.art, "zellen": {k: v.to_dict() for k, v in self.zellen.items()},
                "abschnitt": self.abschnitt, "entfernt": self.entfernt, "absatz": self.absatz,
                "ueberschrift": self.ueberschrift}

    @staticmethod
    def from_dict(d: dict) -> Zeile:
        zellen = {k: Zelle.from_dict(v) for k, v in d["zellen"].items()}
        if d["art"] == "ergebnis":
            zellen.setdefault("kommentar", Zelle())  # state files from before the hint column
        return Zeile(d["art"], zellen, d["abschnitt"], d["entfernt"], d.get("absatz", False),
                     d.get("ueberschrift", False))


@dataclass
class Extraktion:
    zeilen: list[Zeile]
    aussen: list[Box]
    funde: list[Fund]
    ausgeschlossen: list[Box] = field(default_factory=list)


def wert_von(zeile: Zeile) -> Wert:
    return parse_wert(zeile.zellen["wert"].text)


AUFFAELLIG = "auffällig"
FARBE_UNKLAR_MELDUNG = ("Die App erkennt nicht sicher, ob dieser Wert rot gedruckt ist. Darum geht er ohne „auffällig“ "
                        "an Claude, bis du entscheidest.")
# The colour check point on the report page (table path): what each answer does, shown next to the buttons.
FARBE_WAS_PASSIERT = ("„Ist rot“: Claude bekommt bei diesem Wert das Wort „auffällig“. „Passt so“: Der Wert ist im "
                      "Original nicht rot und geht ohne „auffällig“ an Claude. Beides gilt nur für diesen Bericht.")
FARBE_WARUM = "Claude wertet „auffällig“ als Hinweis auf einen Wert außerhalb des Bereichs."


def flag_von(zeile: Zeile, rot_als_markierung: bool = False, funde: list[Fund] | None = None,
             idx: int | None = None) -> str:
    """H/L (lab marker, wins) or, only when `rot_als_markierung`, "auffällig" (all number boxes of the value cell
    printed red). The default is the lab marker alone (checks compare it with the reference); output callers pass the
    template setting explicitly. Unclear colour: no flag, and a soft finding appended to `funde` (row `idx`)."""
    t = zeile.zellen["flag"].text.strip()
    if t.casefold() == AUFFAELLIG:  # set by "Ist rot" on the report page: output only, the checks ignore it
        return AUFFAELLIG if rot_als_markierung else ""
    if t:
        return flag_aus_text(t)
    w = wert_von(zeile)
    # An ambiguous sign is never read as the "low"/"high" marker; the value keeps its sign instead.
    lab = "" if w.vorzeichen_unklar else w.flag
    if lab or not rot_als_markierung or not w.zahl_text:
        return lab
    farben = [b.farbe for b in zeile.zellen["wert"].boxen if any(c.isdigit() for c in b.text)]
    if not farben:
        return ""
    if "unklar" in farben:
        if funde is not None:
            funde.append(Fund(FARBE, FARBE_UNKLAR_MELDUNG, zeile=idx, rolle="wert", seite=zeile.seite))
        return ""
    return AUFFAELLIG if all(f == "rot" for f in farben) else ""


def farbe_beantwortet(funde: list[Fund], zeilen: list[Zeile]) -> list[Fund]:
    """Drop colour check points whose row got an explicit marker meanwhile ("Ist rot" or a correction): the marker
    wins over the colour (see `flag_von`). A new extraction empties the cell again, so the question comes back."""
    def offen(f: Fund) -> bool:
        if f.art != FARBE or f.zeile is None or not 0 <= f.zeile < len(zeilen):
            return True
        zelle = zeilen[f.zeile].zellen.get("flag")
        return zelle is None or not zelle.text.strip()
    return [f for f in funde if offen(f)]


# Sample date typed by hand on the report page (table path), when the template cannot read it from this report.
PROBENDATUM_FORM = re.compile(r"\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*")
PROBENDATUM_WAS_PASSIERT = ("Trag das Probendatum so ein, wie es im Original steht (TT.MM.JJJJ). Die App nimmt es "
                            "für diesen Bericht, die Vorlage bleibt unverändert.")
PROBENDATUM_WARUM = "Claude ordnet die Werte nach dem Datum der Probe. Ohne Datum kann der Bericht nicht an Claude."


def probendatum_von_hand(text: str, geburtsdatum: date | None, heute: date | None = None) -> str:
    """Typed sample date -> "TT.MM.JJJJ", or ValueError with a sentence for the page. Never the customer's birth
    date (it would go to Claude), never in the future."""
    m = PROBENDATUM_FORM.fullmatch(text or "")
    if m is None:
        raise ValueError("Das Probendatum braucht die Form TT.MM.JJJJ, z. B. 03.02.2026.")
    try:
        d = date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        raise ValueError("Dieses Datum gibt es nicht. Prüfe Tag und Monat.") from None
    if d > (heute or date.today()):
        raise ValueError("Das Probendatum kann nicht in der Zukunft liegen. Prüfe das Jahr.")
    if d.year < 1900:
        raise ValueError("Dieses Probendatum ist zu alt. Prüfe das Jahr.")
    if geburtsdatum is not None and d == geburtsdatum:
        raise ValueError("Das ist das Geburtsdatum, nicht das Probendatum. Das Geburtsdatum geht nie an Claude.")
    return f"{d:%d.%m.%Y}"


def von_hand_behalten(alt: dict, neu: dict) -> None:
    """A new application of the template keeps what the user settled by hand for this report: a typed sample date
    (only while the template still reads none) and the note on confirmations given while teaching (only for keys still
    confirmed). Never across a new reading of the PDF (the caller passes nothing then)."""
    hand = alt.get("probendatum_von_hand")
    if hand and parse_datum(neu["felder"].get("probendatum") or "") is None:
        neu["felder"]["probendatum"] = hand
        neu["probendatum_von_hand"] = hand
    vermerk = {k: g for k, g in (alt.get("bestaetigt_beim_anlernen") or {}).items() if k in neu.get("bestaetigt", [])}
    if vermerk:
        neu["bestaetigt_beim_anlernen"] = vermerk


def einheit_von(zeile: Zeile) -> str:
    e = zeile.zellen["einheit"].text.strip()
    return e if e else wert_von(zeile).rest


FUSSNOTEN_ZEICHEN = "¹²³⁰⁴-⁹°*'’`。"  # "。" (ideographic full stop): OCR reading of a second "°"


def fussnote_entfernen(text: str) -> str:
    t = re.sub(rf"[{FUSSNOTEN_ZEICHEN}]+$", "", text.strip())
    t = re.sub(rf"[{FUSSNOTEN_ZEICHEN}]+(?= \()", "", t)  # mark in front of the method: "Ferritin° (CLIA)"
    t = re.sub(r"(?<=[a-zäöüß)])[1{}]$", "", t)
    return t.strip()


def _bbox(b: Box) -> list[float]:
    return [b.x0, b.y0, b.x1, b.y1]


def reihen_bilden(boxen: list[Box]) -> list[list[Box]]:
    if not boxen:
        return []
    schwelle = statistics.median(b.h for b in boxen) * 0.5
    reihen: list[list[Box]] = []
    for b in sorted(boxen, key=lambda b: (b.seite, b.yc)):
        if reihen and reihen[-1][0].seite == b.seite:
            r = reihen[-1]
            if abs(b.yc - sum(x.yc for x in r) / len(r)) < schwelle:
                r.append(b)
                continue
        reihen.append([b])
    for r in reihen:
        r.sort(key=lambda b: b.x0)
    return reihen


def _reihe_von(boxen: list[Box], anker: Box) -> list[Box]:
    return [b for b in boxen if b.seite == anker.seite and abs(b.yc - anker.yc) < anker.h * 0.6]


def _im_band(b: Box, vorlage: Vorlage, kopf: dict[int, float]) -> bool:
    """Page header (per page, see `kopf_je_seite`; pages missing in `kopf` use the global line) or page footer."""
    return b.yc < kopf.get(b.seite, vorlage.seitenkopf_bis) or b.yc >= vorlage.seitenfuss_ab


def _hinter(b: Box, ab: tuple[int, float] | None) -> bool:
    """`b` lies at or after the position `ab` = (page, y) in document order (None: no restriction)."""
    return ab is None or b.seite > ab[0] or (b.seite == ab[0] and b.yc >= ab[1])


@dataclass
class _Grenzen:
    """Start, horizontal shift and end of a section or an exclusion (shared mechanics)."""
    start: Box
    dx: float
    x0: float
    x1: float
    kopfreihe: list[Box]  # start row: consumed, never content (empty for ab_anfang)
    start_unten: float  # content starts below this y on the start page
    ende: Box | None = None
    ende_in_ergebniszeile: bool = False  # the end text sits in a result row (check point already raised)
    blockiert: set[Box] = field(default_factory=set)  # not consumed (stay in `aussen`), but off-limits for later sections
    # Column shift per page (tables): pages with a repeated header measure their own shift, pages without one inherit
    # the shift of the page before. Missing pages: see `dx_von`.
    dx_je_seite: dict[int, float] = field(default_factory=dict)
    # Further lines of a multi-line header on the start page: never part of a result row (rendered as text rows).
    kopf_text: set[Box] = field(default_factory=set)

    def dx_von(self, seite: int) -> float:
        """Column shift of a page: its own entry, else the nearest page before it, else the section's `dx`."""
        if seite in self.dx_je_seite:
            return self.dx_je_seite[seite]
        frueher = [s for s in self.dx_je_seite if s < seite]
        return self.dx_je_seite[max(frueher)] if frueher else self.dx

    def in_breite(self, b: Box) -> bool:
        return self.x0 + self.dx <= b.xc <= self.x1 + self.dx

    def nach_start(self, b: Box) -> bool:
        return b.seite > self.start.seite or (b.seite == self.start.seite and b.yc > self.start_unten)

    def vor_ende(self, b: Box) -> bool:
        e = self.ende
        return e is None or b.seite < e.seite or (b.seite == e.seite and b.yc < e.y0)

    @property
    def danach(self) -> tuple[int, float]:
        """Where a following `nach_vorherigem` section may start: from the end text on (it may be that section's own
        start), without an end text below the start row."""
        if self.ende is not None:
            return self.ende.seite, self.ende.y0
        return self.start.seite, max(self.start_unten, self.start.y1)


def _grenzen(alle: list[Box], vorlage: Vorlage, start_anker: str, start_anker_x: float, x0: float, x1: float,
             ende_anker: list[str], ab_anfang: bool = False, bis_ende: bool = False,
             nur_seite: int | None = None, kopf: dict[int, float] | None = None,
             ab: tuple[int, float] | None = None) -> _Grenzen | None:
    """Locate start and end in `alle` (sorted by page, yc). None: no start. `ende` None: runs to the end.
    `kopf`: header bottom per page (None: the global line). `ab`: the start is only searched from there on."""
    kopf = kopf or {}

    def erlaubt(b: Box) -> bool:
        # Page header/footer repeat on every page: an anchor there must neither start nor cut the section.
        return not _im_band(b, vorlage, kopf) and (nur_seite is None or b.seite == nur_seite)

    if ab_anfang:
        # No start text: the first box below the page header (in document order) that lies in the frame.
        start = next((b for b in alle if erlaubt(b) and _hinter(b, ab) and x0 <= b.xc <= x1), None)
        if start is None:
            return None
        g = _Grenzen(start, 0.0, x0, x1, [], float("-inf"))
    else:
        # Start must sit inside the horizontal range (as drawn; 0.05 slack for a shifted print). A wide start box may
        # overhang the frame on the left: its saved left edge (start_anker_x) counts too, the frame stays as drawn.
        links = min(x0, start_anker_x) - 0.05
        start = next((b for b in alle if erlaubt(b) and _hinter(b, ab) and links <= b.x0 <= x1
                      and beginnt_mit(b.text, start_anker)), None)
        if start is None:
            return None
        g = _Grenzen(start, start.x0 - start_anker_x, x0, x1, [], 0.0)
        # The start box itself always belongs to the header row (a wide merged OCR box may overhang the frame).
        g.kopfreihe = [b for b in _reihe_von(alle, start) if g.in_breite(b) or b is start]
        g.start_unten = max(b.y1 for b in g.kopfreihe)
    if not bis_ende and ende_anker:
        g.ende = next((b for b in alle if g.nach_start(b) and erlaubt(b)
                       and b.x1 >= x0 + g.dx and b.x0 <= x1 + g.dx
                       and any(beginnt_mit(b.text, e) for e in ende_anker)), None)
    return g


def _ausschluss_boxen(seiten: list[Seite], vorlage: Vorlage, ausschluss: Ausschluss,
                      kopf: dict[int, float] | None = None) -> tuple[set[Box], list[Fund]]:
    """-> (boxes of an exclusion, check points). Boxes: start row up to before the end row, within its width. No end
    text: up to the end of the document - or of the page with `nur_seite`.

    Fail closed: a start text that is not found excludes nothing, so the block it should cover would silently reach a
    section - that is an open check point (unless the start text only sits in the page header/footer band, whose boxes
    are dropped anyway). A start text with several matches is a check point too: the first one may be the wrong row.
    `kopf`: header bottom per page (None: computed from `seiten`)."""
    kopf = kopf_je_seite(vorlage, seiten) if kopf is None else kopf
    alle = sorted((b for s in seiten for b in s.boxes), key=lambda b: (b.seite, b.yc))
    titel, start = ausschluss.titel or ausschluss.start_anker, ausschluss.start_anker
    seite_ok = (lambda b: True) if ausschluss.nur_seite is None else (lambda b: b.seite == ausschluss.nur_seite)
    # Same search window as the start search in _grenzen (page, left edge, start text).
    links = min(ausschluss.x0, ausschluss.start_anker_x) - 0.05
    treffer = [b for b in alle if seite_ok(b) and links <= b.x0 <= ausschluss.x1
               and beginnt_mit(b.text, start)]
    g = _grenzen(alle, vorlage, start, ausschluss.start_anker_x, ausschluss.x0, ausschluss.x1,
                 ausschluss.ende_anker, nur_seite=ausschluss.nur_seite, kopf=kopf)
    if g is None:
        if any(_im_band(b, vorlage, kopf) for b in treffer):
            return set(), []
        return set(), [Fund(BEREICH, f"Die ausgeschlossene Stelle '{titel}' (Start-Text '{start}') wurde in diesem "
                                     f"Bericht nicht gefunden. Pruefe in der Liste 'Das geht NICHT an Claude', ob der "
                                     f"Patientenblock trotzdem draussen ist, oder waehle in 'Labor anlernen' einen "
                                     f"anderen Start-Text fuer den Ausschluss.", regel=pp.AUSSCHLUSS_FEHLT)]
    funde: list[Fund] = []
    if len([b for b in treffer if not _im_band(b, vorlage, kopf)]) > 1:
        funde.append(Fund(BEREICH, f"Die ausgeschlossene Stelle '{titel}': Der Start-Text '{start}' kommt mehrmals "
                                   f"vor. Die App hat den ersten genommen - bitte pruefen.", regel=pp.AUSSCHLUSS_MEHRDEUTIG))
    boxen = set(g.kopfreihe) | {b for b in alle if g.nach_start(b) and g.vor_ende(b)
                                and not _im_band(b, vorlage, kopf) and g.in_breite(b) and seite_ok(b)}
    return boxen, funde


VERSATZ_MAX = 0.03  # page fraction: a per-page column shift further from the start page's shift is OCR noise
KOPF_ABSTAND = 1.5  # line heights: a further header line sits at most this far below the line above


def _kopf_fortsetzung(boxen: list[Box], kopf: list[Box], spalten: list[Spalte], dx: float) -> set[Box]:
    """Rows of `boxen` directly below the header row `kopf` (gap at most KOPF_ABSTAND line heights, row by row) that
    hold no digit and no text in the parameter column: further lines of a multi-line header ("Referenzbereich /" +
    "Entscheidungswert"). A row with digits or a parameter name always ends the header."""
    if not kopf:
        return set()
    seite = kopf[0].seite
    unten = max(b.y1 for b in kopf)
    hoehe = statistics.median(b.h for b in kopf)
    mitte = max(b.yc for b in kopf)
    dazu: set[Box] = set()
    for r in reihen_bilden([b for b in boxen if b.seite == seite and b.yc > mitte and b not in kopf]):
        if min(b.y0 for b in r) - unten > KOPF_ABSTAND * hoehe:
            break
        if any(c.isdigit() for b in r for c in b.text) or any(_spalte(b, spalten, dx) == "parameter" for b in r):
            break
        dazu |= set(r)
        unten = max(b.y1 for b in r)
    return dazu


def _bereich_boxen(seiten: list[Seite], vorlage: Vorlage, bereich: Bereich, gesperrt: set[Box] | None = None,
                   original: list[Seite] | None = None, kopf: dict[int, float] | None = None,
                   ab: tuple[int, float] | None = None, *, idx: int):
    """-> (Inhalt, verbrauchte Boxen, Funde, Grenzen or None)

    `gesperrt` (excluded boxes) may still serve as start/end text - the user may have taught the start on a line
    inside the excluded block - but they are never content and never consumed. They do count as a further start: an
    earlier non-excluded match would otherwise win silently. `original`: the unfiltered pages (end-row check).
    `kopf`: header bottom per page (None: computed from `original` or `seiten`). `ab`: start search (and the count of
    further starts) only from this position on - set for a `nach_vorherigem` section."""
    gesperrt = gesperrt or set()
    kopf = kopf_je_seite(vorlage, original or seiten) if kopf is None else kopf
    alle = sorted((b for s in seiten for b in s.boxes), key=lambda b: (b.seite, b.yc))
    g = _grenzen(alle, vorlage, bereich.start_anker, bereich.start_anker_x, bereich.x0, bereich.x1,
                 bereich.ende_anker, bereich.ab_anfang, bereich.bis_ende, kopf=kopf, ab=ab)
    if g is None:
        if bereich.ab_anfang:
            return [], set(), [], None  # nothing below the page header in the frame: nothing to take
        return [], set(), [Fund(BEREICH, f"Bereich '{bereich.titel}': Der Start-Text '{bereich.start_anker}' kommt in "
                                         f"diesem Bericht nicht vor. Oeffne 'Labor anlernen' und waehle den Start neu.",
                                    regel=pp.mit_tabelle(pp.START_FEHLT, idx))], None
    start, dx, ende = g.start, g.dx, g.ende
    in_breite, nach_start, vor_ende = g.in_breite, g.nach_start, g.vor_ende

    def im_band(b: Box) -> bool:
        return _im_band(b, vorlage, kopf)

    # The end row is judged on the original pages (minus excluded boxes): values an earlier section already consumed
    # still make it a result row, so the check point does not depend on the processing order.
    voll = [b for s in (original or seiten) for b in s.boxes if b not in gesperrt]
    funde: list[Fund] = []
    if ende is None and not bereich.bis_ende:
        funde.append(Fund(BEREICH, f"Bereich '{bereich.titel}': Der Ende-Text kommt in diesem Bericht nicht vor. Die App "
                                   f"hat deshalb alles bis zum Schluss genommen. Pruefe unten in der Liste 'Das geht an "
                                   f"Claude', ob zu viel dabei ist.", regel=pp.mit_tabelle(pp.ENDE_FEHLT, idx)))
    elif ende is not None and bereich.typ == "tabelle" and any(
            _rolle(x, bereich.spalten, dx) == "wert" and parse_wert(x.text).zahl_text
            for x in _reihe_von(voll, ende) if x is not ende):
        # The end anchor is a parameter name (its row is a result row, same test as in _tabelle): in this report the
        # section may stop mid-table and every result after it would silently stay outside.
        g.ende_in_ergebniszeile = True
        anker = next(e for e in bereich.ende_anker if beginnt_mit(ende.text, e))
        funde.append(Fund(BEREICH, f"Bereich '{bereich.titel}': Der Ende-Text '{anker}' steht in einer Zeile mit einem "
                                   f"Messwert. Der Bericht geht dort vielleicht weiter. Ziehe in 'Labor anlernen' den "
                                   f"Rahmen bis unter die letzte Zeile oder waehle ein spaeteres Ende.",
                          regel=pp.mit_tabelle(pp.ENDE_IN_ZEILE, idx)))

    # Boxes outside the section's width are not consumed and so stay in `aussen`. Excluded boxes are never content.
    kandidaten = [b for b in alle if nach_start(b) and vor_ende(b) and not im_band(b) and in_breite(b)
                  and b not in gesperrt]
    if bereich.ab_anfang:
        # No start text, so no further start matches and no repeated headers to look for.
        return kandidaten, set(kandidaten), funde, g

    # Further start matches are searched in the whole start search window, not only in the frame width: the start
    # search itself accepts boxes from `links` on (left of the frame), so a second match there is just as ambiguous.
    # Example: a shortened start text "Unter" whose real header was OCR-split into "Unter" (left of the frame) |
    # "suchung" - an earlier "Unter" above the patient block wins the first-match search and the real header lies
    # outside `in_breite`. The left-edge window is the union of the unshifted search window (every box that could have
    # been the start) and the same window moved by `dx` (a repeated header in a shifted print). `dx` alone is not
    # enough: it is measured from the chosen start, which may be the wrong box, so a shifted-only window could miss the
    # real one. The old centre check `in_breite` stays as well: a wide OCR-merged header line may start far left of the
    # window while its centre lies inside the frame. Only ever widen this set, never narrow it.
    links = min(bereich.x0, bereich.start_anker_x) - 0.05
    such_links = min(links, links + dx)
    such_rechts = max(bereich.x1, bereich.x1 + dx)
    weitere_starts = [b for b in alle if nach_start(b) and vor_ende(b) and not im_band(b) and _hinter(b, ab)
                      and (in_breite(b) or such_links <= b.x0 <= such_rechts)
                      and beginnt_mit(b.text, bereich.start_anker)]
    wiederholt: set[Box] = set()
    if bereich.typ == "tabelle":
        for b in weitere_starts:
            reihe = _reihe_von(kandidaten, b)
            # A result row (digit in the value column) that merely starts with the anchor is content, not a header.
            if not any(_rolle(x, bereich.spalten, dx) == "wert" and any(c.isdigit() for c in x.text) for x in reihe):
                # The match itself may lie outside the frame width (not in `kandidaten`): it is marked too so that the
                # repeated-header exception below can apply; it is never consumed and stays in `aussen`.
                wiederholt |= set(reihe) | {b}
        kandidaten = [b for b in kandidaten if b not in wiederholt]
        # C1: column shift per page, measured at the repeated header (start anchor box) of a later page.
        koepfe: dict[int, Box] = {}
        for b in weitere_starts:
            if b in wiederholt and b.seite > start.seite:
                koepfe.setdefault(b.seite, b)
        aktuell = dx
        for nr in sorted({b.seite for b in alle if b.seite >= start.seite}):
            if nr in koepfe:
                dx_seite = koepfe[nr].x0 - bereich.start_anker_x
                if abs(dx_seite - dx) <= VERSATZ_MAX:  # else OCR noise: keep the shift of the page before
                    aktuell = dx_seite
            g.dx_je_seite[nr] = aktuell
        # C2: further header lines directly below the start row and below every repeated header.
        g.kopf_text = _kopf_fortsetzung(kandidaten, g.kopfreihe, bereich.spalten, dx)
        for b in [x for x in weitere_starts if x in wiederholt]:
            reihe = [x for x in wiederholt if x.seite == b.seite and abs(x.yc - b.yc) < b.h * 0.6]
            wiederholt |= _kopf_fortsetzung(kandidaten, reihe, bereich.spalten, g.dx_von(b.seite))
        kandidaten = [b for b in kandidaten if b not in wiederholt]
        # Further header lines on the start page belong to the header row: consumed, never content.
        kandidaten = [b for b in kandidaten if b not in g.kopf_text]

    def ergebnis_davor(b: Box) -> bool:
        # A repeated header only excuses a second anchor match if result rows already lie between start and it.
        return any(_rolle(x, bereich.spalten, dx) == "wert" and any(c.isdigit() for c in x.text)
                   and (x.seite, x.yc) < (b.seite, b.yc) for x in kandidaten)

    # The first match won; any further match means the anchor may have picked the wrong row - e.g. a heading above
    # the patient block that starts with the same word. Exception: a removed repeated table header on a later page.
    mehrdeutig = [b for b in weitere_starts if b not in wiederholt or b.seite == start.seite or not ergebnis_davor(b)]
    if mehrdeutig:
        seiten_nr = sorted({start.seite + 1} | {b.seite + 1 for b in mehrdeutig})
        seiten_text = ("Seite " if len(seiten_nr) == 1 else "Seiten ") + ", ".join(map(str, seiten_nr))
        funde.append(Fund(BEREICH, f"Bereich '{bereich.titel}': Der Start-Text '{bereich.start_anker}' kommt mehrmals vor "
                                   f"({seiten_text}). Die App hat den ersten genommen. Stimmt das nicht, waehle in "
                                   f"'Labor anlernen' einen eindeutigeren Start.",
                          regel=pp.mit_tabelle(pp.START_MEHRDEUTIG, idx)))
    # Removed repeated headers are not consumed: they stay in `aussen` (traceable).
    # Excluded boxes are never consumed: they stay in `aussen` (and in `Extraktion.ausgeschlossen`).
    verbraucht = (set(g.kopfreihe) | set(g.kopf_text) | set(kandidaten)) - gesperrt
    # Removed repeated headers must not turn up as text in a later (e.g. whole-report) section either.
    g.blockiert = wiederholt - gesperrt
    return kandidaten, verbraucht, funde, g


def _spalte(b: Box, spalten: list[Spalte], dx: float) -> str | None:
    x = b.x0 + 0.002
    for s in spalten:
        if s.x0 + dx <= x < s.x1 + dx:
            return s.rolle
    return None


def _rolle(b: Box, spalten: list[Spalte], dx: float) -> str | None:
    rolle = _spalte(b, spalten, dx)
    # Text layer merges a flag sign with the value ("+ 35.5 g/dl"); a flag cell never holds digits,
    # so such a box is the value cell (parse_wert reads the leading flag sign).
    if rolle == "flag" and any(c.isdigit() for c in b.text):
        return "wert"
    return rolle


def _rauschen(rolle: str | None, b: Box) -> bool:
    return len(b.text.strip()) <= 2 and b.konfidenz < RAUSCHEN_KONF and rolle not in ("wert", "flag")


def _textzeile(boxen: list[Box], abschnitt: int) -> Zeile | None:
    teile: list[str] = []
    for b in sorted(boxen, key=lambda b: b.x0):
        t = UNLESERLICH if b.konfidenz < KONF_TEXT_MIN else b.text.strip()
        if t and not (t == UNLESERLICH and teile and teile[-1] == UNLESERLICH):
            teile.append(t)
    if not teile:
        return None
    return Zeile("text", {"text": Zelle(" ".join(teile), list(boxen))}, abschnitt)


ABSATZ_ABSTAND = 1.5  # gap (in median line heights) that starts a new paragraph


VOLLE_BREITE_MIN = 0.3  # a box wider than this (page fraction) that crosses the divider spans both columns
GETEILT_LUECKE = 0.02  # two boxes on one row, gap and distance to the divider below this: one split heading


def _spaltengruppen(boxen: list[Box], trenner: float) -> list[list[Box]]:
    """Reading order groups for two-column text: per page, full-width boxes split the page into bands (in y order);
    inside a band the left column (xc < divider) comes before the right one. Every full-width row is its own group."""
    gruppen: list[list[Box]] = []
    for nr in sorted({b.seite for b in boxen}):
        seite = sorted((b for b in boxen if b.seite == nr), key=lambda b: b.yc)
        voll = [b for b in seite if b.x0 < trenner < b.x1 and b.w > VOLLE_BREITE_MIN]
        # A heading split by OCR into two boxes around the divider spans the full width as well.
        paare: dict[int, list[Box]] = {}
        for a in seite:
            for c in seite:
                if (a.xc < trenner <= c.xc and a not in voll and c not in voll and id(a) not in paare
                        and id(c) not in paare and abs(a.yc - c.yc) < 0.5 * min(a.h, c.h)
                        and c.x0 - a.x1 < GETEILT_LUECKE and c.x1 - a.x0 > VOLLE_BREITE_MIN
                        and a.x1 > trenner - GETEILT_LUECKE and c.x0 < trenner + GETEILT_LUECKE):
                    paare[id(a)] = [a, c]
                    paare[id(c)] = []
        bande: list[Box] = []

        def bande_leeren() -> None:
            for seiten_teil in ([b for b in bande if b.xc < trenner], [b for b in bande if b.xc >= trenner]):
                if seiten_teil:
                    gruppen.append(seiten_teil)
            bande.clear()

        for b in seite:
            if b in voll:
                bande_leeren()
                gruppen.append([b])
            elif id(b) in paare:
                bande_leeren()
                if paare[id(b)]:
                    gruppen.append(paare[id(b)])
            else:
                bande.append(b)
        bande_leeren()
    return gruppen


def _text(inhalt: list[Box], abschnitt: int, trenner: float | None = None) -> list[Zeile]:
    boxen = [b for b in inhalt if not _rauschen(None, b)]
    if not boxen:
        return []
    schwelle = ABSATZ_ABSTAND * statistics.median(b.h for b in boxen)
    gruppen = [boxen] if trenner is None else _spaltengruppen(boxen, trenner)
    zeilen = []
    erste = True
    for gruppe in gruppen:
        vorher: list[Box] | None = None  # paragraph logic per column group
        for r in reihen_bilden(gruppe):
            z = _textzeile(r, abschnitt)
            if not z:
                continue
            if vorher is not None:
                z.absatz = r[0].seite != vorher[0].seite or min(b.y0 for b in r) - max(b.y1 for b in vorher) > schwelle
            elif not erste:
                z.absatz = True  # a new column or band starts a new paragraph
            vorher = r
            erste = False
            zeilen.append(z)
    return zeilen


def _ragt_in_inhalt(b: Box, spalten: list[Spalte], dx: float) -> bool:
    """Positivliste: Text, der in einer ignorierten Spalte beginnt, zaehlt nur, wenn er in eine verwendete Spalte
    hineinreicht (breite Kommentar- oder Legendenzeile). Was ganz in der ignorierten Spalte liegt, bleibt draussen."""
    return any(s.rolle != "ignorieren" and s.x0 + dx > b.x0 and b.x1 > s.x0 + dx + RAGT_MIN for s in spalten)


def _wert_fehlt(zug: list[tuple[str | None, Box]]) -> bool:
    """Parameter plus bekannte Einheit oder lesbare Referenz, aber kein Wert: vermutlich nicht erkannter Wert."""
    rollen = {rolle for rolle, _ in zug}
    if "parameter" not in rollen or "wert" in rollen:
        return False
    einheit = " ".join(b.text for rolle, b in zug if rolle == "einheit")
    referenz = " ".join(b.text for rolle, b in zug if rolle == "referenz")
    return bool(einheit and einheit_normalisieren(einheit)) or parse_referenz(referenz) is not None


def _satz(text: str) -> bool:
    """Free text rather than a unit: no known unit and at least three words with letters."""
    return einheit_normalisieren(text) is None and sum(1 for w in text.split() if re.search(r"[A-Za-zÄÖÜäöüß]{2}", w)) >= 3


EINRUECKUNG_MIN = 0.01  # page fraction a comment line must sit right of the parameter column


BEURTEILUNG_EINRUECKUNG = 0.02  # page fraction a rating row ("Kein Diabetes mellitus < 5.7") sits right of the median
VERGLEICHSZEICHEN = ("<", ">", "≤", "≥")
HINWEIS_TRENNER = " · "
_HINWEIS_ROLLEN = ("parameter", "flag", "wert", "einheit", "referenz", "kommentar")


def name_schluessel(text: str) -> str:
    """Normalised row name for name lists of a template (`Vorlage.kein_messwert`): lower case, single spaces."""
    return re.sub(r"\s+", " ", text).strip().lower()


def _beurteilung(z: Zeile, grenze: float, namen: set[str]) -> bool:
    """A result row that is really a rating line of the result above (B1/B2): its name is listed in the template, or
    it is indented and has no own number (value empty or starting with a comparison sign) and no previous value."""
    if name_schluessel(z.zellen["parameter"].text) in namen:
        return True
    boxen = z.zellen["parameter"].boxen
    if not boxen or min(b.x0 for b in boxen) < grenze:
        return False
    wert = z.zellen["wert"].text.strip()
    return (not wert or wert.startswith(VERGLEICHSZEICHEN)) and not z.zellen["vorwert"].text.strip()


def _hinweis_aus(z: Zeile) -> Zelle:
    zellen = [z.zellen[r] for r in _HINWEIS_ROLLEN if r in z.zellen]
    return Zelle(" ".join(c.text.strip() for c in zellen if c.text.strip()), [b for c in zellen for b in c.boxen])


def _kommentare_anhaengen(zeilen: list[Zeile], kein_messwert: list[str] | tuple[str, ...] = ()) -> None:
    """Indented text rows below a result row become that result's comment (in place). Rating rows (`_beurteilung`)
    become a hint of the result above, joined by HINWEIS_TRENNER; without a result above (first row, or after a
    group heading) they become a text row. Anything else stays a text row; a non-indented single-box text row is
    flagged as a group heading."""
    # Per result row the leftmost parameter box counts: a name split into several boxes ("Ferritin" + "(CLIA)")
    # must not push the threshold to the right.
    x0s = [min(b.x0 for b in z.zellen["parameter"].boxen) for z in zeilen
           if z.art == "ergebnis" and z.zellen["parameter"].boxen]
    median = statistics.median(x0s) if x0s else float("inf")
    grenze = median + EINRUECKUNG_MIN - 1e-9
    grenze_beurteilung = median + BEURTEILUNG_EINRUECKUNG - 1e-9
    namen = {name_schluessel(n) for n in kein_messwert} - {""}
    letzte: Zeile | None = None
    rest: list[Zeile] = []
    for z in zeilen:
        if z.art == "ergebnis" and _beurteilung(z, grenze_beurteilung, namen):
            hinweis = _hinweis_aus(z)
            if letzte is not None:
                k = letzte.zellen["kommentar"]
                k.text = f"{k.text}{HINWEIS_TRENNER}{hinweis.text}" if k.text else hinweis.text
                k.boxen += hinweis.boxen
                continue
            if hinweis.text:
                rest.append(Zeile("text", {"text": hinweis}, z.abschnitt))
            continue
        if z.art == "ergebnis":
            letzte = z
        elif letzte is not None and z.zellen["text"].boxen and min(b.x0 for b in z.zellen["text"].boxen) >= grenze:
            k = letzte.zellen["kommentar"]
            k.text = f"{k.text} {z.zellen['text'].text}".strip()
            k.boxen += z.zellen["text"].boxen
            continue
        else:
            letzte = None
            boxen = z.zellen["text"].boxen if z.art == "text" else []
            if len(boxen) == 1 and boxen[0].x0 < grenze:
                z.ueberschrift = True
        rest.append(z)
    zeilen[:] = rest


def _tabelle(bereich: Bereich, inhalt: list[Box], abschnitt: int, dx: float | Callable[[int], float],
             fussnoten: bool, kopf_text: set[Box] | frozenset[Box] = frozenset(),
             kein_messwert: list[str] | tuple[str, ...] = ()):
    """`dx`: column shift, a float for every page or a function page -> shift (`_Grenzen.dx_von`). `kopf_text`:
    further header lines on the start page (text rows, never part of a result). `kein_messwert`: row names that are
    hints of the result above (`Vorlage.kein_messwert`)."""
    dx_von: Callable[[int], float] = dx if callable(dx) else (lambda _seite: dx)

    def rolle_von(b: Box) -> str | None:
        return _rolle(b, bereich.spalten, dx_von(b.seite))

    funde: list[Fund] = []
    eintraege: list[tuple[str, float, list[tuple[str | None, Box]]]] = []  # (art, yc, [(rolle, box)])
    ignoriert: dict[int, list[Box]] = {}  # Eintrag -> Boxen aus ignorierten Spalten (alle)
    weggelassen: list[Box] = []  # Boxen aus ignorierten Spalten, die nicht ausgegeben werden
    for r in reihen_bilden(inhalt):
        alle = [(rolle_von(b), b) for b in r if not _rauschen(rolle_von(b), b)]
        zug = [(rolle, b) for rolle, b in alle if rolle != "ignorieren"]
        if not zug:
            weggelassen += [b for _, b in alle]
            continue
        ignoriert[len(eintraege)] = [b for rolle, b in alle if rolle == "ignorieren"]
        yc = sum(b.yc for _, b in zug) / len(zug)
        # Only a number in the value column makes a result row (not e.g. "E2 oral (0,5-1mg)" in a reference legend).
        if any(rolle == "wert" and parse_wert(b.text).zahl_text for rolle, b in zug):
            art = "ergebnis"
        elif any(b in kopf_text for _, b in zug):
            art = "text"  # second header line: never the reference of the next result
        elif all(rolle in ("referenz", "einheit", "vorwert") for rolle, _ in zug):
            art = "fortsetzung"
        else:
            art = "text"
            if _wert_fehlt(zug):
                boxen = [b for _, b in zug]
                funde.append(Fund(VOLLSTAENDIGKEIT, f"In dieser Zeile steht keine Zahl im Wert-Feld: "
                                                    f"'{' '.join(b.text for b in boxen)}'. Steht im Bericht doch ein "
                                                    f"Wert, trage ihn ein. Steht dort z. B. 'folgt' oder 'siehe "
                                                    f"unten', ist das in Ordnung – klicke 'Passt so'.",
                                  seite=boxen[0].seite, bbox=[min(b.x0 for b in boxen), min(b.y0 for b in boxen),
                                                              max(b.x1 for b in boxen), max(b.y1 for b in boxen)]))
        eintraege.append((art, yc, zug))

    # Teile je Ergebniszeile: rolle -> [(yc, box)]
    teile: dict[int, dict[str, list[tuple[float, Box]]]] = {}
    for i, (art, yc, zug) in enumerate(eintraege):
        if art != "ergebnis":
            continue
        teile[i] = {r: [] for r in (*AUSGABE_ROLLEN, "hinweis")}
        for rolle, b in zug:
            if rolle is None:
                funde.append(Fund(VOLLSTAENDIGKEIT, f"Text außerhalb der Spalten: '{b.text}'",
                                  seite=b.seite, bbox=_bbox(b), regel=pp.mit_tabelle(pp.TEXT_AUSSERHALB, abschnitt)))
            else:
                teile[i][rolle].append((yc, b))
    ergebnis_idx = list(teile)
    ersetzt_durch_text: set[int] = set()
    erster_inhalt = next((i for i, (art, _, _) in enumerate(eintraege) if art != "fortsetzung"), len(eintraege))
    for i, (art, yc, zug) in enumerate(eintraege):
        if art != "fortsetzung":
            continue
        if i < erster_inhalt:
            # Directly under the table header (e.g. its second line): not part of the next result's reference.
            ersetzt_durch_text.add(i)
            continue
        seite_nr = zug[0][1].seite
        kandidaten = [j for j in ergebnis_idx if eintraege[j][2][0][1].seite == seite_nr]
        if not kandidaten:
            ersetzt_durch_text.add(i)
            continue
        ziel = min(kandidaten, key=lambda j: (abs(eintraege[j][1] - yc), j > i))
        for rolle, b in zug:
            # A sentence starting in the unit column ("Bitte beachten Sie ...") is a note on the row, not its unit.
            teile[ziel]["hinweis" if rolle == "einheit" and _satz(b.text) else rolle].append((yc, b))

    zeilen: list[Zeile] = []
    for i, (art, yc, zug) in enumerate(eintraege):
        if art == "ergebnis":
            zellen = {}
            for rolle in AUSGABE_ROLLEN:
                gruppen: dict[float, list[Box]] = {}
                for y, b in sorted(teile[i][rolle], key=lambda t: (t[0], t[1].x0)):
                    gruppen.setdefault(y, []).append(b)
                text = " / ".join(" ".join(b.text.strip() for b in g) for g in gruppen.values())
                zellen[rolle] = Zelle(text, [b for g in gruppen.values() for b in g])
            if fussnoten:
                zellen["parameter"].text = fussnote_entfernen(zellen["parameter"].text)
            gruppen = {}
            for y, b in sorted(teile[i]["hinweis"], key=lambda t: (t[0], t[1].x0)):
                gruppen.setdefault(y, []).append(b)
            zellen["kommentar"] = Zelle(" ".join(" ".join(b.text.strip() for b in g) for g in gruppen.values()),
                                        [b for g in gruppen.values() for b in g])
            zeilen.append(Zeile("ergebnis", zellen, abschnitt))
        behalten: list[Box] = []
        if art == "text" or i in ersetzt_durch_text:
            # Free text (comments, reference legends) may start in an ignored column and run into a used one.
            behalten = [b for b in ignoriert[i] if _ragt_in_inhalt(b, bereich.spalten, dx_von(b.seite))]
            z = _textzeile([b for _, b in zug] + behalten, abschnitt)
            if z:
                zeilen.append(z)
        weggelassen += [b for b in ignoriert[i] if b not in behalten]
    _kommentare_anhaengen(zeilen, kein_messwert)
    # No silent data change: a number dropped from an ignored column becomes a check point.
    for b in weggelassen:
        if any(c.isdigit() for c in b.text):
            funde.append(Fund(VOLLSTAENDIGKEIT, f"Zahl aus ignorierter Spalte weggelassen: '{b.text}' – bitte prüfen",
                              seite=b.seite, bbox=_bbox(b), regel=pp.mit_tabelle(pp.IGNORIERTE_SPALTE, abschnitt)))
    return zeilen, funde


WERT_TEXT = re.compile(r"[<>≤≥]?=?\s*\d+[.,]?\d*")
_SEITE_TEXT = re.compile(r"(?i)(?:seite|page|s\.)?\s*\d+\s*(?:von|of|/)\s*\d+")
FUSSBAND_AB = 0.9  # page fraction: below it a page counter may sit even if the template has no footer line
_SEITE_WORT =re.compile(r"(?i)seite|page|von|of|s\.|-|–|\d+\s*/\s*\d+|\d+")


def _seitenzahl(b: Box, boxen: list[Box], vorlage: Vorlage) -> bool:
    """Page counter, not a measurement: "Seite 2 von 4", "2/4", or a number whose row holds nothing but page words.
    Only in the footer band (a template without footer line: the lower tenth of the page): a lone number in the
    body after the end text is a value."""
    if b.yc < min(vorlage.seitenfuss_ab, FUSSBAND_AB):
        return False
    if _SEITE_TEXT.fullmatch(b.text.strip()):
        return True
    nachbarn = [x.text.strip() for x in _reihe_von(boxen, b) if x is not b]
    return all(_SEITE_WORT.fullmatch(t) for t in nachbarn) and (not nachbarn or any(not t[0].isdigit() for t in nachbarn))


BRIEFKOPF_FEHLT = ("Den Briefkopf hat die App in diesem Bericht nicht gefunden. Prüfe in der Liste „Das geht NICHT an "
                   "Claude“, ob die Patientendaten draußen sind, oder lerne das Labor neu an.")


def _starts_ab(vorlage: Vorlage, seiten: list[Seite], kopf: dict[int, float]) -> dict[int, tuple[int, float] | None]:
    """Per section index: from where its start is searched. Template order on the original pages: a `nach_vorherigem`
    section starts only behind the previous section (behind its end text, without one behind its start row). A
    previous section without a start passes its own restriction on."""
    alle = sorted((b for s in seiten for b in s.boxes), key=lambda b: (b.seite, b.yc))
    ab_je: dict[int, tuple[int, float] | None] = {}
    vorher: tuple[int, float] | None = None
    for i, b in enumerate(vorlage.bereiche):
        ab = vorher if b.nach_vorherigem else None
        ab_je[i] = ab
        g = _grenzen(alle, vorlage, b.start_anker, b.start_anker_x, b.x0, b.x1, b.ende_anker, b.ab_anfang, b.bis_ende,
                     kopf=kopf, ab=ab)
        if g is not None:
            vorher = g.danach
        elif ab is not None:
            vorher = ab
    return ab_je


def extrahieren(vorlage: Vorlage, seiten: list[Seite]) -> Extraktion:
    zeilen: list[Zeile] = []
    funde: list[Fund] = []
    # 0. Page header per page (header zones, else the global line), always on the original pages.
    kopf = kopf_je_seite(vorlage, seiten)
    erste = [z for z in vorlage.kopfzonen if z.seiten == "erste"]
    if erste and seiten and all(z.treffer(seiten[0]) is None for z in erste):
        # The letterhead with the patient block was taught on page 1 but is missing here: it may reach a section.
        funde.append(Fund(BEREICH, BRIEFKOPF_FEHLT, regel=pp.BRIEFKOPF_FEHLT))
    # 1. Exclusions first, each on the original pages; their boxes are never content of any section.
    ausgeschlossen: set[Box] = set()
    for a in vorlage.ausschluesse:
        boxen, f = _ausschluss_boxen(seiten, vorlage, a, kopf)
        ausgeschlossen |= boxen
        funde += f
    ab_je = _starts_ab(vorlage, seiten, kopf)
    # 2. Tables before text, each in template order: a box is consumed by the first section that claims it, so a text
    # section spanning the whole report never repeats the table rows. `abschnitt` stays the template index.
    reihenfolge = [i for i, b in enumerate(vorlage.bereiche) if b.typ == "tabelle"] +                   [i for i, b in enumerate(vorlage.bereiche) if b.typ != "tabelle"]
    verbraucht: set[Box] = set()
    blockiert: set[Box] = set()  # repeated table headers: never content of a later section, but stay in `aussen`
    tabellen_enden: list[tuple[int, Bereich, _Grenzen]] = []
    for idx in reihenfolge:
        bereich = vorlage.bereiche[idx]
        arbeit = [Seite(s.nr, [b for b in s.boxes if b not in verbraucht and b not in blockiert], s.bild, s.quelle)
                  for s in seiten]
        inhalt, verbr, f, g = _bereich_boxen(arbeit, vorlage, bereich, ausgeschlossen, seiten, kopf, ab_je[idx], idx=idx)
        funde += f
        verbraucht |= verbr
        if g is None:
            continue
        blockiert |= g.blockiert
        if bereich.typ == "tabelle":
            z, f2 = _tabelle(bereich, inhalt, idx, g.dx_von, vorlage.fussnoten_marker, g.kopf_text,
                             vorlage.kein_messwert)
            zeilen += z
            funde += f2
            if g.ende is not None and not g.ende_in_ergebniszeile:  # else the same advice is already a check point
                tabellen_enden.append((idx, bereich, g))
        else:
            zeilen += _text(inhalt, idx, bereich.spalten_trenner)
    zeilen.sort(key=lambda z: z.abschnitt)  # stable: output keeps the template order of the sections
    if vorlage.rot_als_markierung:  # unclear colour of a value: soft per-report check point (no rule key)
        for i, z in enumerate(zeilen):
            if z.art == "ergebnis" and not z.entfernt:
                flag_von(z, True, funde, i)
    aussen = [b for s in seiten for b in s.boxes if b not in verbraucht]
    # 3. After all sections: values left behind after a table's end text (not taken by any later section).
    for idx, bereich, g in tabellen_enden:
        rest = next((b for b in aussen if b not in ausgeschlossen and not _im_band(b, vorlage, kopf)
                     and (b.seite, b.yc) > (g.ende.seite, g.ende.y1) and g.in_breite(b)
                     and _rolle(b, bereich.spalten, g.dx_von(b.seite)) == "wert" and WERT_TEXT.fullmatch(b.text.strip())
                     and not _seitenzahl(b, aussen, vorlage)), None)
        if rest is not None:
            anker = next(e for e in bereich.ende_anker if beginnt_mit(g.ende.text, e))
            funde.append(Fund(BEREICH, f"Bereich '{bereich.titel}': Nach dem Ende-Text '{anker}' stehen noch Werte "
                                       f"(z. B. '{rest.text.strip()}' auf Seite {rest.seite + 1}). Ziehe in 'Labor "
                                       f"anlernen' den Rahmen bis unter die letzte Zeile oder waehle ein spaeteres "
                                       f"Ende.", regel=pp.mit_tabelle(pp.WERTE_NACH_ENDE, idx)))
    return Extraktion(zeilen, aussen, funde, sorted(ausgeschlossen, key=lambda b: (b.seite, b.yc, b.x0)))
