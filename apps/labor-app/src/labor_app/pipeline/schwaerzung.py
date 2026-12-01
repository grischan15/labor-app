"""Redaction templates (PDF path): what gets blacked out on which page. Kept apart from table templates
(`vorlage.Vorlage`) in their own folder, so `vorlage.passende()` and the table path stay untouched."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from rapidfuzz import fuzz

from labor_app.pipeline.boxes import Seite, beginnt_mit, norm
from labor_app.pipeline.vorlage import (
    DATUM,
    FELD_ROLLEN,
    KOPF_SEITEN,
    KOPF_TOLERANZ,
    MIN_SIGNATUR_ZEICHEN,
    SIGNATUR_SCHWELLE,
    Feld,
    Kopfzone,
    _pruefen,
)
from labor_app.pipeline.vorlage import dateiname as _vorlage_dateiname

Rechteck = tuple[float, float, float, float]  # x0, y0, x1, y1 as page fraction 0..1

KASTEN_SUCHE = 0.25  # how far (page fraction, vertically) a box label may sit from where it was taught
_BUCHSTABE = re.compile(r"[A-Za-zÄÖÜäöüß]")
log = logging.getLogger(__name__)


@dataclass
class Kasten:
    """A black box (or, in `freigaben`, a released spot inside header/footer). With `anker` it follows that label:
    the offset of the found label against (anker_x, anker_y) is applied to the taught position."""
    x0: float
    y0: float
    x1: float
    y1: float
    seiten: str = "alle"  # "erste" (page index 0) | "folge" (index >= 1) | "letzte" (last page) | "alle"
    anker: str = ""  # label the box hangs on ("" = fixed position); never patient data
    anker_x: float = 0.0  # x0 of the label when taught
    anker_y: float = 0.0  # y0 of the label when taught
    nur_seite: int | None = None  # extra box of one report: exactly this page index
    optional: bool = False  # only where the label is found (no label -> no box, no hint)

    def gilt_fuer(self, nr: int, anzahl: int) -> bool:
        """Does the box apply to page index `nr` of a report with `anzahl` pages?"""
        if self.nur_seite is not None:
            return nr == self.nur_seite
        if self.seiten == "erste":
            return nr == 0
        if self.seiten == "folge":
            return nr >= 1
        if self.seiten == "letzte":
            return nr == anzahl - 1
        return True  # "alle" (an unknown value is a validation error; blacking out more never leaks)

    def validieren(self, wo: str) -> list[str]:
        fehler: list[str] = []
        if not (0 <= self.x0 < self.x1 <= 1 and 0 <= self.y0 < self.y1 <= 1):
            fehler.append(f"{wo}: Der Kasten hat keine Flaeche oder liegt nicht auf der Seite. Zieh ihn neu auf.")
        if self.seiten not in KASTEN_SEITEN:
            fehler.append(f"{wo}: Die Seitenart '{self.seiten}' gibt es nicht. Erlaubt sind 'erste' (nur Seite 1), "
                          f"'folge' (ab Seite 2), 'letzte' (letzte Seite) oder 'alle'.")
        if self.anker.strip():
            if not _BUCHSTABE.search(self.anker) or DATUM.search(self.anker) or any(c.isdigit() for c in self.anker):
                fehler.append(f"{wo}: Die Beschriftung '{self.anker}' sieht wie ein Wert aus. Waehle eine feste "
                              f"Beschriftung wie 'Patient' - nie einen Namen, eine Nummer oder ein Datum.")
            if not (0 <= self.anker_x <= 1 and 0 <= self.anker_y <= 1):
                fehler.append(f"{wo}: Die Beschriftung liegt nicht auf der Seite. Zieh den Kasten neu auf.")
        if self.optional and not self.anker.strip():
            fehler.append(f"{wo}: 'Nur auf Seiten schwaerzen, auf denen ... steht' geht nur mit einer Beschriftung. Haenge den "
                          f"Kasten an eine feste Beschriftung oder nimm den Haken weg.")
        if self.nur_seite is not None and (not isinstance(self.nur_seite, int) or self.nur_seite < 0):
            fehler.append(f"{wo}: Die Seitenzahl ist ungueltig. Zieh den Kasten auf der richtigen Seite neu auf.")
        return fehler


KASTEN_SEITEN = (*KOPF_SEITEN, "letzte")
_KASTEN_SCHLUESSEL = {"x0": "zahl", "y0": "zahl", "x1": "zahl", "y1": "zahl", "seiten": "text", "anker": "text",
                      "anker_x": "zahl", "anker_y": "zahl", "arzt": "bool", "nur_seite": "zahl?",
                      "optional": "bool"}


def _kasten_aus_dict(d: dict, wo: str) -> tuple[Kasten, bool]:
    """Box from a template file and whether it was a physician box. `arzt` is a legacy key (the physician switch is
    gone); it is read so older templates still load."""
    _pruefen(d, _KASTEN_SCHLUESSEL, set(_KASTEN_SCHLUESSEL) - {"x0", "y0", "x1", "y1"}, wo)
    d = dict(d)
    arzt = bool(d.pop("arzt", False))
    return Kasten(**d), arzt


RAND_ARTEN = ("kopf", "fuss")


@dataclass
class Seitenrand:
    """One learned header or footer kind. Black area: header 0..grenze, footer grenze..1."""
    art: str  # "kopf" | "fuss"
    grenze: float  # kopf: bis (0 = this kind has no header); fuss: ab (1 = no footer)
    anker: str = ""  # label that marks pages of this kind ("" = none found; never patient data)
    anker_y: float = 0.0  # y0 of the label when taught

    def leer(self) -> bool:
        """This kind has no black area (header ends at 0, footer starts at 1)."""
        return self.grenze <= 0 if self.art == "kopf" else self.grenze >= 1

    def treffer(self, seite: Seite) -> float | None:
        """Margin line on this page if the label is found (shifted like `Kopfzone.treffer`), else None.
        A kind without black area stays without black area (no shift)."""
        if not self.anker.strip():
            return None
        dys = [b.y0 - self.anker_y for b in seite.boxes
               if abs(b.y0 - self.anker_y) <= KOPF_TOLERANZ and beginnt_mit(b.text, self.anker)]
        if not dys:
            return None
        if self.leer():
            return self.grenze
        werte = [_begrenzen(self.grenze + dy) for dy in dys]
        return max(werte) if self.art == "kopf" else min(werte)  # several hits: the more black one

    def validieren(self, wo: str) -> list[str]:
        fehler: list[str] = []
        if self.art not in RAND_ARTEN:
            fehler.append(f"{wo}: Die Randart '{self.art}' gibt es nicht. Erlaubt sind 'kopf' oder 'fuss'.")
        if not (0 <= self.grenze <= 1):
            fehler.append(f"{wo}: Die Linie liegt nicht auf der Seite. Zieh die Linie neu.")
        if self.anker.strip():
            if not _BUCHSTABE.search(self.anker) or DATUM.search(self.anker):
                fehler.append(f"{wo}: Die Beschriftung '{self.anker}' sieht wie ein Wert aus. Waehle eine feste "
                              f"Beschriftung wie 'Patient' - nie einen Namen, eine Nummer oder ein Datum.")
            if not (0 <= self.anker_y <= 1):
                fehler.append(f"{wo}: Die Beschriftung liegt nicht auf der Seite. Zieh die Linie neu.")
            elif self.art in RAND_ARTEN and not self.leer():
                # header: label above the line or just below it; footer: label inside the footer or just above it
                nah = (self.anker_y - self.grenze <= KOPF_TOLERANZ if self.art == "kopf"
                       else self.grenze - self.anker_y <= KOPF_TOLERANZ)
                if not nah:
                    fehler.append(f"{wo}: Die Beschriftung liegt nicht nah genug an der Linie. Zieh die Linie neu.")
        return fehler


_RAND_SCHLUESSEL = {"art": "text", "grenze": "zahl", "anker": "text", "anker_y": "zahl"}


@dataclass
class RandLage:
    kopf: float  # header bottom on this page (0 = none)
    fuss: float  # footer top on this page (1 = none)
    kopf_erkannt: bool  # a learned kopf kind was recognised (or the template has no kopf label to look for)
    fuss_erkannt: bool  # same for fuss


@dataclass
class SchwaerzVorlage:
    name: str
    labor: str
    signatur: list[str]
    felder: list[Feld]  # probendatum required
    kopfzonen: list[Kopfzone] = field(default_factory=list)
    seitenkopf_bis: float = 0.0
    seitenfuss_ab: float = 1.0
    kaesten: list[Kasten] = field(default_factory=list)
    freigaben: list[Kasten] = field(default_factory=list)
    ohne_name: bool = False  # the lab prints no patient name (assignment via the birth date); key only saved if set
    raender: list[Seitenrand] = field(default_factory=list)  # header/footer kinds; empty = old format, key only if set

    def to_dict(self) -> dict:
        d = asdict(self)
        if not self.ohne_name:
            del d["ohne_name"]  # templates without the key keep their shape (and their preview hash)
        if not self.raender:
            del d["raender"]
        return d

    @staticmethod
    def from_dict(d: dict) -> SchwaerzVorlage:
        _pruefen(d, {"name": "text", "labor": "text", "signatur": "texte", "felder": "objekte",
                     "kopfzonen": "objekte", "seitenkopf_bis": "zahl", "seitenfuss_ab": "zahl",
                     "kaesten": "objekte", "freigaben": "objekte", "arzt_schwaerzen": "bool",
                     "ohne_name": "bool", "raender": "objekte"},
                 {"kopfzonen", "seitenkopf_bis", "seitenfuss_ab", "kaesten", "freigaben", "arzt_schwaerzen",
                  "ohne_name", "raender"},
                 "Schwaerz-Vorlage")
        for r in d.get("raender", []):
            _pruefen(r, _RAND_SCHLUESSEL, {"anker", "anker_y"}, "Seitenrand")
        for f in d["felder"]:
            _pruefen(f, {"rolle": "text", "anker": "text"}, set(), "Feld")
        for k in d.get("kopfzonen", []):
            _pruefen(k, {"anker": "text", "anker_y": "zahl", "bis": "zahl", "seiten": "text"}, {"seiten"}, "Kopfzone")
        d = dict(d)
        d.pop("arzt_schwaerzen", None)  # legacy physician switch: no longer used
        d["felder"] = [Feld(**f) for f in d["felder"]]
        d["kopfzonen"] = [Kopfzone(**k) for k in d.get("kopfzonen", [])]
        d["raender"] = [Seitenrand(**r) for r in d.get("raender", [])]
        # Legacy physician boxes: a black box now always applies (more black never leaks); a released spot that
        # only applied with the switch on is dropped (the header stays black there).
        d["kaesten"] = [k for k, _ in (_kasten_aus_dict(k, "Kasten") for k in d.get("kaesten", []))]
        d["freigaben"] = [k for k, arzt in (_kasten_aus_dict(k, "Freigabe") for k in d.get("freigaben", []))
                          if not arzt]
        return SchwaerzVorlage(**d)

    def validieren(self, einzel: bool = False) -> list[str]:
        """`einzel` (one report without a template): name, lab, signature and the sample date field are not needed;
        everything that decides what is black is checked as always."""
        fehler: list[str] = []
        if not einzel:
            if not self.name.strip():
                fehler.append("Die Vorlage hat noch keinen Namen. Trage im Feld 'Name' einen Namen ein.")
            if not self.labor.strip():
                fehler.append("Es fehlt der Laborname. Trage im Feld 'Labor' ein, von wem der Bericht kommt.")
            if not [s for s in self.signatur if s.strip()]:
                fehler.append("Es fehlt noch ein Erkennungsmerkmal. Waehle im Bericht mindestens einen Text, der nur "
                              "bei diesem Labor vorkommt.")
            if any(len(norm(x)) < MIN_SIGNATUR_ZEICHEN for x in self.signatur):
                fehler.append(f"Ein Erkennungsmerkmal ist zu kurz oder leer. Es braucht mindestens "
                              f"{MIN_SIGNATUR_ZEICHEN} Zeichen - waehle einen laengeren Text oder loesche den Eintrag.")
        for k in self.kopfzonen:
            fehler.extend(k.validieren())
        for i, r in enumerate(self.raender, 1):
            fehler.extend(r.validieren(f"Seitenrand {i}"))
        if not (0 <= self.seitenkopf_bis < self.seitenfuss_ab <= 1):
            fehler.append("Der Seitenkopf muss oberhalb des Seitenfusses liegen. Ziehe die Kopflinie nach oben oder "
                          "die Fusslinie nach unten.")
        for f in self.felder:
            if f.rolle not in FELD_ROLLEN:
                fehler.append(f"Feld '{f.rolle}': Diese Rolle gibt es nicht. Waehle Probendatum, Befunddatum oder "
                              f"Geburtsdatum.")
            if not f.anker.strip():
                fehler.append(f"Feld {f.rolle}: Es fehlt die Beschriftung. Tippe im Bericht auf das Datum, damit die "
                              f"Beschriftung davor erkannt wird.")
            elif not _BUCHSTABE.search(f.anker) or DATUM.search(f.anker):
                fehler.append(f"Feld {f.rolle}: Beschriftung '{f.anker}' sieht wie ein Wert aus - bitte im Bericht "
                              f"auf das Datum tippen, damit die Beschriftung davor erkannt wird.")
        if not einzel and not any(f.rolle == "probendatum" and f.anker.strip() for f in self.felder):
            fehler.append("Es fehlt das Probendatum. Tippe im Bericht auf das Datum der Probenentnahme.")
        for i, k in enumerate(self.kaesten, 1):
            fehler.extend(k.validieren(f"Kasten {i}"))
        for i, k in enumerate(self.freigaben, 1):
            fehler.extend(k.validieren(f"Freigegebene Stelle {i}"))
        return fehler


FLAECHEN_ARTEN = ("kopf", "fuss", "kasten", "code")


@dataclass
class Flaeche:
    """One black area of a page that can be switched off for a single report. Stable key:
    "<seite>|kopf", "<seite>|fuss", "<seite>|kasten|<i>" (i = position among the boxes that apply on this page,
    order template boxes + report boxes) or "<seite>|code|<i>" (i = detection order)."""
    schluessel: str
    art: str  # one of FLAECHEN_ARTEN
    rechteck: Rechteck


@dataclass
class SeitenMaske:
    seite: int
    schwarz: list[Rechteck]  # header and footer area (full width)
    frei: list[Rechteck]  # released spots (only effective inside `schwarz`)
    kaesten: list[Rechteck]  # boxes, always win
    flaechen: list[Flaeche] = field(default_factory=list)  # header, footer and boxes as switchable areas


def _kopf_bis(v: SchwaerzVorlage, seite: Seite) -> float:
    """Header bottom on this page, same rule as `vorlage.kopf_je_seite`."""
    werte = [w for w in (z.treffer(seite) for z in v.kopfzonen) if w is not None]
    return max(werte) if werte else v.seitenkopf_bis


def _begrenzen(x: float) -> float:
    return min(1.0, max(0.0, x))


def _lage(k: Kasten, seite: Seite) -> tuple[Rechteck, bool]:
    """Position of the box on this page and whether its label was found (a fixed box counts as found).
    Not found -> the taught position (blacking out where it was taught beats dropping the box).
    A box blacked out only where its label is (`optional`) looks on the whole page: a line pushed far down by more
    values must still be found, because not found means no box there."""
    taught = (k.x0, k.y0, k.x1, k.y1)
    if not k.anker.strip():
        return taught, True
    kandidaten = [b for b in seite.boxes if (k.optional or abs(b.y0 - k.anker_y) <= KASTEN_SUCHE)
                  and beginnt_mit(b.text, k.anker)]
    if not kandidaten:
        return taught, False
    b = min(kandidaten, key=lambda b: (abs(b.y0 - k.anker_y), abs(b.x0 - k.anker_x)))
    dx, dy = b.x0 - k.anker_x, b.y0 - k.anker_y
    return (_begrenzen(k.x0 + dx), _begrenzen(k.y0 + dy), _begrenzen(k.x1 + dx), _begrenzen(k.y1 + dy)), True


def _hinweis(seite: int, k: Kasten, art: str) -> dict:
    return {"seite": seite, "text": f"Seite {seite + 1}: Die Beschriftung '{k.anker}' wurde nicht gefunden. "
                                    f"{art} bleibt an der angelernten Stelle - schau dir die Seite genau an."}


def _rand_art(sorten: list[Seitenrand], seite: Seite, kopf: bool) -> tuple[float, bool]:
    """Margin line of one art on this page and whether a kind was recognised. Found kinds: the most black one.
    None found: the most black of all kinds; not recognised only if some kind has a label to look for."""
    waehle = max if kopf else min
    gefunden = [w for w in (r.treffer(seite) for r in sorten) if w is not None]
    if gefunden:
        return waehle(gefunden), True
    return waehle(r.grenze for r in sorten), not any(r.anker.strip() for r in sorten)


def rand_je_seite(v: SchwaerzVorlage, seite: Seite) -> RandLage:
    """Header bottom and footer top on this page. Old format (no `raender`) and an art without kinds: the old rule
    (`kopfzonen`/`seitenkopf_bis`, `seitenfuss_ab`), always recognised."""
    koepfe = [r for r in v.raender if r.art == "kopf"]
    fuesse = [r for r in v.raender if r.art != "kopf"]  # an unknown art is a validation error
    kopf, kopf_erkannt = _rand_art(koepfe, seite, True) if koepfe else (_kopf_bis(v, seite), True)
    fuss, fuss_erkannt = _rand_art(fuesse, seite, False) if fuesse else (v.seitenfuss_ab, True)
    return RandLage(kopf=kopf, fuss=fuss, kopf_erkannt=kopf_erkannt, fuss_erkannt=fuss_erkannt)


def _hier(rand_hier: dict | None, nr: int) -> dict:
    """Report margin for this page ({"kopf": float|None, "fuss": float|None}), keys as int or str."""
    if not rand_hier:
        return {}
    wert = rand_hier.get(nr, rand_hier.get(str(nr)))
    return wert if isinstance(wert, dict) else {}


def _rand_lage(v: SchwaerzVorlage, s: Seite, rand_hier: dict | None) -> RandLage:
    """`rand_je_seite` with the report's own margin for this page on top. An overridden side counts as recognised;
    a side left at None keeps the template's line and its recognition."""
    lage = rand_je_seite(v, s)
    hier = _hier(rand_hier, s.nr)
    if isinstance(hier.get("kopf"), (int, float)) and not isinstance(hier.get("kopf"), bool):
        lage.kopf, lage.kopf_erkannt = _begrenzen(float(hier["kopf"])), True
    if isinstance(hier.get("fuss"), (int, float)) and not isinstance(hier.get("fuss"), bool):
        lage.fuss, lage.fuss_erkannt = _begrenzen(float(hier["fuss"])), True
    return lage


def _kopf_fuss(v: SchwaerzVorlage, s: Seite, rand_hier: dict | None = None) -> list[tuple[str, Rechteck]]:
    """Header and footer area of this page (full width) as (art, rectangle)."""
    return _flaechen_aus_lage(_rand_lage(v, s, rand_hier))


def _flaechen_aus_lage(lage: RandLage) -> list[tuple[str, Rechteck]]:
    aus: list[tuple[str, Rechteck]] = []
    if lage.kopf > 0:
        aus.append(("kopf", (0, 0, 1, min(1.0, lage.kopf))))
    if lage.fuss < 1:
        aus.append(("fuss", (0, max(0.0, lage.fuss), 1, 1)))
    return aus


def _rand_hinweis(nr: int, lage: RandLage) -> dict:
    teile = [t for t, offen in (("den Seitenkopf", not lage.kopf_erkannt), ("den Seitenfuss", not lage.fuss_erkannt))
             if offen]
    return {"seite": nr, "art": "rand_nicht_erkannt", "kopf": not lage.kopf_erkannt, "fuss": not lage.fuss_erkannt,
            "text": f"Seite {nr + 1}: Die App hat {' und '.join(teile)} nicht wiedererkannt. Sie schwaerzt deshalb den "
                    f"groessten angelernten Rand - schau dir die Seite genau an."}


def _nirgends_hinweise(v: SchwaerzVorlage, seiten: list[Seite]) -> list[dict]:
    """Template boxes with `optional` whose label is on none of the pages they apply to (they are black nowhere)."""
    aus: list[dict] = []
    for i, k in enumerate(v.kaesten):
        if not k.optional:
            continue
        geltend = [s for s in seiten if k.gilt_fuer(s.nr, len(seiten))]
        if geltend and not any(_lage(k, s)[1] for s in geltend):
            aus.append({"seite": None, "art": "beschriftung_nirgends", "kasten": i,
                        "text": f"Die Beschriftung '{k.anker}' steht auf keiner Seite. Der Kasten daran wird deshalb "
                                f"nirgends geschwaerzt - schau dir den Bericht genau an."})
    return aus


def _kasten_lagen(v: SchwaerzVorlage, s: Seite, anzahl: int,
                  extra: list[Kasten]) -> list[tuple[int, Kasten, Rechteck, bool]]:
    """Boxes that apply on this page as (index in template boxes + `extra`, box, position, label found).
    One rule for the mask and the wizard preview: a box with `optional` whose label is missing is black nowhere."""
    aus: list[tuple[int, Kasten, Rechteck, bool]] = []
    for i, k in enumerate([*v.kaesten, *extra]):
        if not k.gilt_fuer(s.nr, anzahl):
            continue
        lage, gefunden = _lage(k, s)
        aus.append((i, k, lage, gefunden))
    return aus


def masken(v: SchwaerzVorlage, seiten: list[Seite], extra: list[Kasten],
           rand_hier: dict[int, dict] | None = None) -> tuple[list[SeitenMaske], list[dict]]:
    """Mask per page plus hints {"seite": page index (0-based), "text"} (e.g. a label that was not found).
    A hint about a template box also carries "kasten" (its index in `v.kaesten`); `extra` are the report's own
    boxes. `rand_hier[seite] = {"kopf": float|None, "fuss": float|None}` is the report's own margin for a page.
    Further hints: "art" "rand_nicht_erkannt" (per page, with "kopf"/"fuss" bools) and "beschriftung_nirgends"
    ("seite" None, "kasten")."""
    ergebnis: list[SeitenMaske] = []
    hinweise: list[dict] = []
    for s in seiten:
        schwarz: list[Rechteck] = []
        flaechen: list[Flaeche] = []
        lage = _rand_lage(v, s, rand_hier)
        if not (lage.kopf_erkannt and lage.fuss_erkannt):
            hinweise.append(_rand_hinweis(s.nr, lage))
        for art, rechteck in _flaechen_aus_lage(lage):
            schwarz.append(rechteck)
            flaechen.append(Flaeche(f"{s.nr}|{art}", art, rechteck))
        kaesten: list[Rechteck] = []
        for i, k, lage, gefunden in _kasten_lagen(v, s, len(seiten), extra):
            if k.optional and not gefunden:
                continue
            flaechen.append(Flaeche(f"{s.nr}|kasten|{len(kaesten)}", "kasten", lage))
            kaesten.append(lage)
            if not gefunden:
                hinweise.append({**_hinweis(s.nr, k, "Der Kasten"), **({"kasten": i} if i < len(v.kaesten) else {})})
        frei: list[Rechteck] = []
        for k in v.freigaben:
            if not k.gilt_fuer(s.nr, len(seiten)):
                continue
            lage, gefunden = _lage(k, s)
            frei.append(lage)
            if not gefunden:
                hinweise.append(_hinweis(s.nr, k, "Die freigegebene Stelle"))
        ergebnis.append(SeitenMaske(seite=s.nr, schwarz=schwarz, frei=frei, kaesten=kaesten, flaechen=flaechen))
    hinweise.extend(_nirgends_hinweise(v, seiten))
    return ergebnis, hinweise


def flaechen_je_seite(vorlage: SchwaerzVorlage, seiten: list[Seite],
                      rand_hier: dict[int, dict] | None = None) -> list[list[dict]]:
    """Black areas per page from the same rule as `masken` (wizard preview, so the browser never recomputes it).
    Entry: {"art": "kopf"|"fuss"|"kasten", "kasten": index in `vorlage.kaesten` or None, "bbox": [x0, y0, x1, y1]
    (page fraction), "schwarz": bool, "beschriftung": label or None}. `schwarz` is False only for a box with
    `optional` whose label is missing on that page; `bbox` is then the drawn position (dashed outline). A box that
    does not apply on a page is not listed there. Released spots are not areas (they only cut header/footer)."""
    aus: list[list[dict]] = []
    for s in seiten:
        liste = [{"art": art, "kasten": None, "bbox": list(r), "schwarz": True, "beschriftung": None}
                 for art, r in _kopf_fuss(vorlage, s, rand_hier)]
        for i, k, lage, gefunden in _kasten_lagen(vorlage, s, len(seiten), []):
            liste.append({"art": "kasten", "kasten": i, "bbox": list(lage), "schwarz": gefunden or not k.optional,
                          "beschriftung": k.anker.strip() or None})
        aus.append(liste)
    return aus


def dateiname(name: str) -> str:
    return _vorlage_dateiname(name)


def speichern(v: SchwaerzVorlage, ordner: Path) -> Path:
    fehler = v.validieren()
    if fehler:
        raise ValueError(" ".join(fehler))
    ordner.mkdir(parents=True, exist_ok=True)
    pfad = ordner / dateiname(v.name)
    tmp = pfad.with_name(pfad.name + ".tmp")
    tmp.write_text(json.dumps(v.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(pfad)
    return pfad


def alle_laden(ordner: Path) -> list[SchwaerzVorlage]:
    if not ordner.is_dir():
        return []
    ergebnis: list[SchwaerzVorlage] = []
    for p in sorted(ordner.glob("*.json")):
        try:
            v = SchwaerzVorlage.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except (ValueError, TypeError, OSError) as e:  # JSONDecodeError and UnicodeDecodeError are ValueError
            log.warning("Schwaerz-Vorlage %s uebersprungen: %s", p.name, e)
            continue
        fehler = v.validieren()
        if fehler:
            log.warning("Schwaerz-Vorlage %s ungueltig, uebersprungen: %s", p.name, " ".join(fehler))
            continue
        ergebnis.append(v)
    return ergebnis


def passende(vorlagen: list[SchwaerzVorlage], seiten: list[Seite]) -> list[SchwaerzVorlage]:
    """Same signature rule as `vorlage.passende` (there is no `einmalig` here): all signature texts on page 1,
    among the hits only those with the most signature texts. More than one result = ambiguous."""
    if not seiten:
        return []
    text = norm(" ".join(b.text for b in seiten[0].boxes))
    treffer = [
        v for v in vorlagen
        if [x for x in v.signatur if x.strip()]
        and all(fuzz.partial_ratio(norm(s), text) >= SIGNATUR_SCHWELLE for s in v.signatur)
    ]
    if not treffer:
        return []

    def anzahl(v: SchwaerzVorlage) -> int:
        return len([x for x in v.signatur if x.strip()])

    meiste = max(anzahl(v) for v in treffer)
    return [v for v in treffer if anzahl(v) == meiste]
