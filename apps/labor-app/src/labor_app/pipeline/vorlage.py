from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from rapidfuzz import fuzz

from labor_app.pipeline import werte
from labor_app.pipeline.boxes import Box, Seite, beginnt_mit, norm
from labor_app.pipeline.pruefpunkte import REGEL_MUSTER

ROLLEN = ("parameter", "wert", "einheit", "referenz", "flag", "vorwert", "hinweis", "ignorieren")
# Types a drawn frame can be proposed as (rahmen.vorschlag). A graphic ("bild") is never proposed from a frame:
# it comes from the Einteilung, so the frame proposal keeps rejecting it.
TYPEN = ("tabelle", "text")
BEREICH_TYPEN = TYPEN + ("bild",)  # all valid section types in a template
SIGNATUR_SCHWELLE = 90
MIN_SIGNATUR_ZEICHEN = 4
FELD_ROLLEN = ("probendatum", "geburtsdatum", "befunddatum")
KOPF_SEITEN = ("erste", "folge", "alle")
KOPF_TOLERANZ = 0.08  # how far (page fraction) a header label may sit from where it was taught
DATUM = werte.DATUM
log = logging.getLogger(__name__)


def _pruefen(d, schluessel: dict, optional: set, wo: str) -> None:
    if not isinstance(d, dict):
        raise ValueError(f"{wo}: Objekt erwartet.")
    unbekannt = set(d) - set(schluessel)
    if unbekannt:
        raise ValueError(f"{wo}: unbekannte Schluessel {sorted(unbekannt)}.")
    fehlend = set(schluessel) - set(d) - optional
    if fehlend:
        raise ValueError(f"{wo}: Schluessel fehlen {sorted(fehlend)}.")
    for k, v in d.items():
        t = schluessel[k]
        if t == "zahl":
            ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        elif t == "zahl?":
            ok = v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))
        elif t == "text":
            ok = isinstance(v, str)
        elif t == "bool":
            ok = isinstance(v, bool)
        elif t == "ganz?":
            ok = v is None or (isinstance(v, int) and not isinstance(v, bool))
        elif t == "texte":
            ok = isinstance(v, list) and all(isinstance(x, str) for x in v)
        elif t == "textzuordnung":
            ok = isinstance(v, dict) and all(isinstance(a, str) and isinstance(b, str) for a, b in v.items())
        elif t == "rechtecke":
            ok = isinstance(v, list) and all(
                isinstance(r, list) and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in r)
                for r in v)
        else:  # "objekte"
            ok = isinstance(v, list) and all(isinstance(x, dict) for x in v)
        if not ok:
            raise ValueError(f"{wo}: Feld '{k}' hat den falschen Typ.")


@dataclass
class Spalte:
    rolle: str
    x0: float
    x1: float


@dataclass
class Feld:
    rolle: str  # probendatum | geburtsdatum
    anker: str


@dataclass
class Bereich:
    typ: str  # tabelle | text | bild
    titel: str
    start_anker: str
    ende_anker: list[str]
    start_anker_x: float = 0.0
    spalten: list[Spalte] = field(default_factory=list)
    x0: float = 0.0  # horizontal section bounds (page fraction, as drawn; shift with the start anchor)
    x1: float = 1.0
    bis_ende: bool = False  # no end text needed: content runs to the end of the document
    ab_anfang: bool = False  # no start text needed: content starts at the first box below the page header
    nach_vorherigem: bool = False  # search the start only after the end of the previous section (template order)
    spalten_trenner: float | None = None  # text only: two-column text, split at this x (page fraction, 0 < x < 1)
    nur_seite: int | None = None  # bild only: 0-based page number; None = every page the section is found on
    abdeckungen: list[list[float]] = field(default_factory=list)  # bild only: [x0, y0, x1, y1] relative, filled white

    def _phase3_fehler(self, name: str) -> list[str]:
        fehler: list[str] = []
        if self.spalten_trenner is not None:
            if self.typ != "text":
                fehler.append(f"Bereich '{name}': Eine Trennlinie zwischen zwei Spalten gibt es nur bei einem "
                              f"Text-Bereich. Entferne die Trennlinie.")
            elif not (0 < self.spalten_trenner < 1):
                fehler.append(f"Bereich '{name}': Die Trennlinie zwischen den zwei Spalten liegt nicht auf der Seite. "
                              f"Zieh die Linie neu.")
        if self.nur_seite is not None:
            if self.typ != "bild":
                fehler.append(f"Bereich '{name}': 'Nur auf dieser Seite' gibt es nur bei einem Grafik-Bereich. "
                              f"Nimm den Haken heraus.")
            elif self.nur_seite < 0:
                fehler.append(f"Bereich '{name}': Die Seitenzahl für 'nur auf dieser Seite' ist ungültig. "
                              f"Nimm den Haken heraus und setze ihn auf der richtigen Seite neu.")
        if self.abdeckungen and self.typ != "bild":
            fehler.append(f"Bereich '{name}': Abdeckungen gibt es nur bei einem Grafik-Bereich. Lösche sie.")
        elif any(len(r) != 4 or not (0 <= r[0] < r[2] <= 1 and 0 <= r[1] < r[3] <= 1) for r in self.abdeckungen):
            fehler.append(f"Bereich '{name}': Eine Abdeckung liegt nicht richtig in der Grafik. Lösche sie mit dem "
                          f"× und zieh sie neu auf.")
        return fehler

    def validieren(self) -> list[str]:
        fehler: list[str] = []
        name = self.titel or "(ohne Titel)"
        if self.typ not in BEREICH_TYPEN:
            fehler.append(f"Bereich '{name}': Der Typ '{self.typ}' ist unbekannt. Waehle 'Tabelle', 'Text' oder "
                          f"'Grafik'.")
        fehler.extend(self._phase3_fehler(name))
        if not self.titel.strip():
            fehler.append("Ein Bereich hat noch keinen Titel. Trage im Feld 'Titel' einen Namen ein.")
        if not self.ab_anfang and not self.start_anker.strip():
            fehler.append(f"Bereich '{name}': Es fehlt noch der Start. Klicke auf 'Start waehlen' und dann im Bericht "
                          f"auf die erste Zeile des Bereichs.")
        if not self.bis_ende and not [e for e in self.ende_anker if e.strip()]:
            fehler.append(f"Bereich '{name}': Es fehlt noch das Ende. Klicke auf 'Ende waehlen' und dann im Bericht "
                          f"auf die erste Zeile nach dem Bereich - oder setze den Haken 'bis zum Ende des Berichts'.")
        if not (0 <= self.x0 < self.x1 <= 1):
            fehler.append(f"Bereich '{name}': Die seitlichen Grenzen sind vertauscht (links muss vor rechts liegen). "
                          f"Ziehe den Rahmen neu auf.")
        elif not self.ab_anfang and not (0 <= self.start_anker_x < self.x1):
            # Left of x0 is fine: a wide start box may overhang the frame (the search uses min(x0, start_anker_x)).
            fehler.append(f"Bereich '{name}': Der Start-Text liegt ausserhalb des Rahmens. Klicke auf 'Start waehlen' "
                          f"und waehle eine Zeile im Rahmen - oder ziehe den Rahmen breiter.")
        if self.typ != "tabelle":
            return fehler
        rollen = [s.rolle for s in self.spalten]
        for i, s in enumerate(self.spalten, 1):
            if s.rolle not in ROLLEN:
                fehler.append(f"Bereich '{name}': Die Rolle '{s.rolle}' gibt es nicht. Waehle unter 'Spalte {i}' "
                              f"eine Rolle aus der Liste.")
            if not (0 <= s.x0 < s.x1 <= 1):
                fehler.append(f"Bereich '{name}': Zwei Spaltenlinien liegen aufeinander (Spalte {i}, {s.rolle}). "
                              f"Ziehe eine weg oder loesche sie mit dem \u00d7 oben an der Linie.")
        for pflicht in ("parameter", "wert"):
            if rollen.count(pflicht) != 1:
                fehler.append(f"Bereich '{name}': Es braucht genau eine Spalte mit der Rolle '{pflicht}'. "
                              f"Waehle die Rolle unter 'Spalte N' oder loesche eine ueberfluessige Linie "
                              f"(\u00d7 oben an der Linie).")
        sortiert = sorted(self.spalten, key=lambda s: s.x0)
        for a, b in zip(sortiert, sortiert[1:]):
            if b.x0 < a.x1 - 1e-6:
                fehler.append(f"Bereich '{name}': Die Spalten '{a.rolle}' und '{b.rolle}' ueberlappen sich. "
                              f"Ziehe eine Spaltenlinie weg oder loesche sie mit dem \u00d7 oben an der Linie.")
        return fehler


@dataclass
class Ausschluss:
    """Subtractive section: its boxes are removed from all sections (same start/end mechanics as a Bereich)."""
    titel: str
    start_anker: str
    ende_anker: list[str]
    start_anker_x: float = 0.0
    x0: float = 0.0
    x1: float = 1.0
    nur_seite: int | None = None  # 0-based page number; None = wherever the start is found first

    def validieren(self) -> list[str]:
        fehler: list[str] = []
        name = self.titel or "(ohne Titel)"
        if not self.start_anker.strip():
            fehler.append(f"Ausgeschlossene Stelle '{name}': Es fehlt noch der Start-Text. Loesche die Stelle mit dem "
                          f"\u00d7 und ziehe sie neu auf, oder klicke auf 'Start waehlen'.")
        if not (0 <= self.x0 < self.x1 <= 1):
            fehler.append(f"Ausgeschlossene Stelle '{name}': Die seitlichen Grenzen sind vertauscht "
                          f"(links muss vor rechts liegen). Ziehe den Rahmen neu auf.")
        if self.nur_seite is not None and self.nur_seite < 0:
            fehler.append(f"Ausgeschlossene Stelle '{name}': Die Seitenzahl fuer 'nur auf dieser Seite' ist ungueltig. "
                          f"Nimm den Haken heraus und setze ihn auf der richtigen Seite neu.")
        return fehler


@dataclass
class Kopfzone:
    """Page header recognised by a label: on every page it admits whose label is found, the header (never content)
    runs down to `bis`, shifted by how far the label moved against where it was taught."""
    anker: str  # label in the header or just below its line (never patient data)
    anker_y: float  # y0 of the label when taught (page fraction)
    bis: float  # header ends here (page fraction); shifts with the found label
    seiten: str = "alle"  # "erste" (page index 0 only) | "folge" (index >= 1) | "alle"

    def gilt_fuer(self, nr: int) -> bool:
        if self.seiten == "erste":
            return nr == 0
        if self.seiten == "folge":
            return nr >= 1
        return True  # "alle" (an unknown value is a validation error; cutting more never leaks)

    def treffer(self, seite: Seite) -> float | None:
        """Header bottom on this page, or None if the zone does not apply here or its label is not found."""
        if not self.gilt_fuer(seite.nr):
            return None
        return max((self.bis + (b.y0 - self.anker_y) for b in seite.boxes
                    if abs(b.y0 - self.anker_y) <= KOPF_TOLERANZ and beginnt_mit(b.text, self.anker)), default=None)

    def validieren(self) -> list[str]:
        fehler: list[str] = []
        name = self.anker or "(ohne Beschriftung)"
        if self.seiten not in KOPF_SEITEN:
            fehler.append(f"Seitenkopf '{name}': Die Seitenart '{self.seiten}' gibt es nicht. Erlaubt sind 'erste' "
                          f"(nur Seite 1), 'folge' (ab Seite 2) oder 'alle'.")
        if not self.anker.strip():
            fehler.append("Ein Seitenkopf hat keine Beschriftung, an der die App ihn erkennt. Lerne den Kopf neu an.")
        elif not re.search(r"[A-Za-zÄÖÜäöüß]", self.anker) or DATUM.search(self.anker):
            fehler.append(f"Seitenkopf '{name}': Die Beschriftung sieht wie ein Wert aus. Waehle eine feste "
                          f"Beschriftung wie 'Patient' - nie einen Namen, eine Nummer oder ein Datum.")
        # The label may also sit just below the line (scans often have nothing usable above it, so the wizard takes
        # the report title right under the line); it only marks where the header is, the black area is still 0..bis.
        if not (0 <= self.anker_y <= 1 and 0 < self.bis <= 1 and self.anker_y - self.bis <= KOPF_TOLERANZ):
            fehler.append(f"Seitenkopf '{name}': Die Beschriftung liegt nicht nah genug an der Kopflinie oder die "
                          f"Linie liegt nicht auf der Seite. Zieh die Linie neu.")
        return fehler


@dataclass
class Vorlage:
    name: str
    labor: str
    signatur: list[str]
    bereiche: list[Bereich]
    felder: list[Feld] = field(default_factory=list)
    seitenkopf_bis: float = 0.0
    seitenfuss_ab: float = 1.0
    fussnoten_marker: bool = False
    einmalig: bool = False
    ausschluesse: list[Ausschluss] = field(default_factory=list)
    kopfzonen: list[Kopfzone] = field(default_factory=list)
    akzeptiert: list[str] = field(default_factory=list)  # rule keys accepted for this lab (pruefpunkte.REGEL_MUSTER)
    rot_als_markierung: bool = True  # red printed value -> flag "auffaellig"
    einheiten: dict[str, str] = field(default_factory=dict)  # unit memory: parameter -> unit
    ohne_einheit: list[str] = field(default_factory=list)  # parameters known to have no unit
    referenzen: dict[str, str] = field(default_factory=dict)  # learned reference ranges: parameter -> reference text
    kein_messwert: list[str] = field(default_factory=list)  # row names that are rating text, not a value (-> hint)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> Vorlage:
        _pruefen(d, {"name": "text", "labor": "text", "signatur": "texte", "bereiche": "objekte",
                     "felder": "objekte", "seitenkopf_bis": "zahl", "seitenfuss_ab": "zahl",
                     "fussnoten_marker": "bool", "einmalig": "bool", "ausschluesse": "objekte", "kopfzonen": "objekte",
                     "akzeptiert": "texte", "rot_als_markierung": "bool", "einheiten": "textzuordnung",
                     "ohne_einheit": "texte", "referenzen": "textzuordnung", "kein_messwert": "texte"},
                 {"felder", "seitenkopf_bis", "seitenfuss_ab", "fussnoten_marker", "einmalig", "ausschluesse",
                  "kopfzonen", "akzeptiert", "rot_als_markierung", "einheiten", "ohne_einheit", "referenzen",
                  "kein_messwert"},
                 "Vorlage")
        for b in d["bereiche"]:
            _pruefen(b, {"typ": "text", "titel": "text", "start_anker": "text", "ende_anker": "texte",
                         "start_anker_x": "zahl", "spalten": "objekte", "x0": "zahl", "x1": "zahl",
                         "bis_ende": "bool", "ab_anfang": "bool", "nach_vorherigem": "bool",
                         "spalten_trenner": "zahl?", "nur_seite": "ganz?", "abdeckungen": "rechtecke"},
                     {"start_anker_x", "spalten", "x0", "x1", "bis_ende", "ab_anfang", "nach_vorherigem",
                      "spalten_trenner", "nur_seite", "abdeckungen"}, "Bereich")
            for sp in b.get("spalten", []):
                _pruefen(sp, {"rolle": "text", "x0": "zahl", "x1": "zahl"}, set(), "Spalte")
        for f in d.get("felder", []):
            _pruefen(f, {"rolle": "text", "anker": "text"}, set(), "Feld")
        for a in d.get("ausschluesse", []):
            _pruefen(a, {"titel": "text", "start_anker": "text", "ende_anker": "texte", "start_anker_x": "zahl",
                         "x0": "zahl", "x1": "zahl", "nur_seite": "zahl?"},
                     {"start_anker_x", "x0", "x1", "nur_seite"}, "Ausschluss")
        for k in d.get("kopfzonen", []):
            _pruefen(k, {"anker": "text", "anker_y": "zahl", "bis": "zahl", "seiten": "text"}, {"seiten"}, "Kopfzone")
        d = dict(d)
        d["ausschluesse"] = [Ausschluss(**a) for a in d.get("ausschluesse", [])]
        d["kopfzonen"] = [Kopfzone(**k) for k in d.get("kopfzonen", [])]
        d["bereiche"] = [
            Bereich(**{**b, "spalten": [Spalte(**s) for s in b.get("spalten", [])]}) for b in d["bereiche"]
        ]
        d["felder"] = [Feld(**f) for f in d.get("felder", [])]
        return Vorlage(**d)

    def validieren(self) -> list[str]:
        fehler: list[str] = []
        if not self.name.strip():
            fehler.append("Die Vorlage hat noch keinen Namen. Trage im Feld 'Name' einen Namen ein.")
        if not self.labor.strip():
            fehler.append("Es fehlt der Laborname. Trage im Feld 'Labor' ein, von wem der Bericht kommt.")
        if not self.einmalig and not [s for s in self.signatur if s.strip()]:
            fehler.append("Es fehlt noch ein Erkennungstext (Signatur). Waehle im Bericht mindestens einen Text, der nur bei "
                          "diesem Labor vorkommt.")
        if any(len(norm(x)) < MIN_SIGNATUR_ZEICHEN for x in self.signatur):
            fehler.append(f"Ein Erkennungstext (Signatur) ist zu kurz oder leer. Er braucht mindestens {MIN_SIGNATUR_ZEICHEN} "
                          f"Zeichen - waehle einen laengeren Text oder loesche den Eintrag.")
        if not self.bereiche:
            fehler.append("Es fehlt noch ein Bereich. Ziehe im Bericht einen Rahmen um eine Tabelle oder einen Text auf.")
        for b in self.bereiche:
            fehler.extend(b.validieren())
        for a in self.ausschluesse:
            fehler.extend(a.validieren())
        for k in self.kopfzonen:
            fehler.extend(k.validieren())
        if not (0 <= self.seitenkopf_bis < self.seitenfuss_ab <= 1):
            fehler.append("Der Seitenkopf muss oberhalb des Seitenfusses liegen. Ziehe die Kopflinie nach oben oder die Fusslinie nach unten.")
        for f in self.felder:
            if f.rolle not in FELD_ROLLEN:
                fehler.append(f"Feld '{f.rolle}': Diese Rolle gibt es nicht. Waehle Probendatum, Befunddatum oder Geburtsdatum.")
            if not f.anker.strip():
                fehler.append(f"Feld {f.rolle}: Es fehlt die Beschriftung. Klicke im Bericht auf das Datum, damit die Beschriftung davor erkannt wird.")
            elif not re.search(r"[A-Za-zÄÖÜäöüß]", f.anker) or DATUM.search(f.anker):
                fehler.append(f"Feld {f.rolle}: Beschriftung '{f.anker}' sieht wie ein Wert aus - bitte im Bericht "
                              f"auf das Datum klicken, damit die Beschriftung davor erkannt wird.")
        if not any(f.rolle == "probendatum" and f.anker.strip() for f in self.felder):
            fehler.append("Es fehlt das Probendatum. Klicke im Bericht auf das Datum der Probenentnahme.")
        if any(not REGEL_MUSTER.fullmatch(r) for r in self.akzeptiert):
            # Never echo the entry: it is not a rule key, so it might hold anything.
            fehler.append("Die Vorlage enthält einen ungültigen Eintrag in der Liste der als passend markierten "
                          "Prüfpunkte. Markiere die Prüfpunkte im Assistenten neu.")
        if any(not p.strip() or not e.strip() for p, e in self.einheiten.items()) or any(
                not p.strip() for p in self.ohne_einheit):
            fehler.append("Die Vorlage enthält einen leeren Eintrag in der Liste der Einheiten. Öffne die Seite "
                          "'Einheiten' und trage die Einheit ein oder lösche den Eintrag.")
        if any(not p.strip() or not r.strip() for p, r in self.referenzen.items()):
            fehler.append("Die Vorlage enthält einen leeren Eintrag in der Liste der gemerkten Referenzbereiche. "
                          "Öffne die Seite 'Einheiten & Grenzwerte' und trage den Bereich ein oder lösche den "
                          "Eintrag.")
        return fehler


def kopf_je_seite(vorlage: Vorlage, seiten: list[Seite]) -> dict[int, float]:
    """Header bottom per page index. Per zone whose `seiten` admits the page: a box starting with `anker` and
    |box.y0 - anker_y| <= KOPF_TOLERANZ -> bis + (box.y0 - anker_y). Several hits: the largest. None: seitenkopf_bis."""
    kopf: dict[int, float] = {}
    for s in seiten:
        werte = [w for w in (z.treffer(s) for z in vorlage.kopfzonen) if w is not None]
        kopf[s.nr] = max(werte) if werte else vorlage.seitenkopf_bis
    return kopf


def dateiname(name: str) -> str:
    return (re.sub(r"[^A-Za-z0-9]+", "_", norm(name)).strip("_") or "vorlage") + ".json"


def speichern(vorlage: Vorlage, ordner: Path) -> Path:
    fehler = vorlage.validieren()
    if fehler:
        raise ValueError(" ".join(fehler))
    ordner.mkdir(parents=True, exist_ok=True)
    pfad = ordner / dateiname(vorlage.name)
    tmp = pfad.with_name(pfad.name + ".tmp")
    tmp.write_text(json.dumps(vorlage.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(pfad)
    return pfad


def alle_laden(ordner: Path) -> list[Vorlage]:
    if not ordner.is_dir():
        return []
    ergebnis: list[Vorlage] = []
    for p in sorted(ordner.glob("*.json")):
        try:
            v = Vorlage.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except (ValueError, OSError) as e:  # JSONDecodeError und UnicodeDecodeError sind ValueError
            log.warning("Vorlage %s uebersprungen: %s", p.name, e)
            continue
        fehler = v.validieren()
        if fehler:
            log.warning("Vorlage %s ungueltig, uebersprungen: %s", p.name, " ".join(fehler))
            continue
        ergebnis.append(v)
    return ergebnis


def passende(vorlagen: list[Vorlage], seiten: list[Seite]) -> list[Vorlage]:
    if not seiten:
        return []
    text = norm(" ".join(b.text for b in seiten[0].boxes))
    treffer = [
        v for v in vorlagen
        if not v.einmalig and [x for x in v.signatur if x.strip()]
        and all(fuzz.partial_ratio(norm(s), text) >= SIGNATUR_SCHWELLE for s in v.signatur)
    ]
    if not treffer:
        return []
    def anzahl(v: Vorlage) -> int:
        return len([x for x in v.signatur if x.strip()])

    meiste = max(anzahl(v) for v in treffer)
    return [v for v in treffer if anzahl(v) == meiste]


def _rest_nach_anker(text: str, anker: str) -> str:
    if ":" in text:
        vor, nach = text.split(":", 1)
        return nach.strip() if beginnt_mit(vor, anker) else ""
    rest = text[len(anker):].strip(" .:-")
    return rest if any(c.isdigit() for c in rest) else ""


def _rechter_nachbar(boxes: list[Box], b: Box) -> Box | None:
    kandidaten = [o for o in boxes if o is not b and o.x0 >= b.x1 - 0.005 and abs(o.yc - b.yc) < b.h * 0.6]
    return min(kandidaten, key=lambda o: o.x0, default=None)


FELD_SENKRECHT = 0.03  # a label right above / below its value is at most this far away (page fraction)


def senkrechter_nachbar(boxes: list[Box], b: Box, unten: bool) -> Box | None:
    """Nearest box directly below (unten) or above b: overlapping it horizontally and at most FELD_SENKRECHT away.
    Used for layouts where a label stands above (or below) its value instead of left of it."""
    kandidaten = []
    for o in boxes:
        if o is b or o.x1 <= b.x0 or o.x0 >= b.x1:
            continue
        abstand = (o.y0 - b.y1) if unten else (b.y0 - o.y1)
        if -0.005 <= abstand <= FELD_SENKRECHT:
            kandidaten.append((abstand, abs(o.x0 - b.x0), o))
    return min(kandidaten, key=lambda t: (t[0], t[1]))[2] if kandidaten else None


def feld_finden(seiten: list[Seite], anker: str) -> tuple[str, Box] | None:
    """Value of a date field: text after the label, else the right neighbour if it holds a date, else the box right
    below or above the label if that holds a date, else the right neighbour as it is (it may still be a date in
    another format). Below/above only with a date, so a label row never hands over a neighbouring label."""
    for s in seiten:
        for b in sorted(s.boxes, key=lambda b: (b.y0, b.x0)):
            if not beginnt_mit(b.text, anker):
                continue
            rest = _rest_nach_anker(b.text, anker)
            if rest:
                return rest, b
            nachbar = _rechter_nachbar(s.boxes, b)
            if nachbar is not None and DATUM.search(nachbar.text):
                return nachbar.text, nachbar
            for unten in (True, False):
                senkrecht = senkrechter_nachbar(s.boxes, b, unten)
                if senkrecht is not None and DATUM.search(senkrecht.text):
                    return senkrecht.text, senkrecht
            if nachbar is not None:
                return nachbar.text, nachbar
    return None


def felder_lesen(vorlage: Vorlage, seiten: list[Seite]) -> dict[str, tuple[str, Box]]:
    ergebnis: dict[str, tuple[str, Box]] = {}
    for f in vorlage.felder:
        gefunden = feld_finden(seiten, f.anker)
        if gefunden is not None:
            ergebnis[f.rolle] = gefunden
    return ergebnis
