"""Turn a rectangle drawn in the editor into a template section (anchors + columns), never into fixed pixels."""
from __future__ import annotations

import re
from dataclasses import dataclass

from labor_app.pipeline.boxes import Box, Seite, beginnt_mit, norm
from labor_app.pipeline.tabelle import reihen_bilden
from labor_app.pipeline.vorlage import TYPEN, Ausschluss, Bereich, Spalte
from labor_app.pipeline.werte import einheit_normalisieren, flag_aus_text, parse_referenz, parse_wert

BREIT = 0.35          # boxes wider than this share of the frame are comment lines, not column content
LUECKE_MIN = 0.004    # slack between a box's left edge and the end of a column's narrowest entry
MERGE_ABSTAND = 0.03   # clusters this close (or overlapping) that never share a row are one column
KOPF_ROLLEN = [       # header word -> role; order matters ("vorwert" before "wert")
    ("vorwert", r"vorwert|vorbefund|vorergebnis|letzter"),
    ("einheit", r"einheit|dimension"),
    ("referenz", r"referenz|norm|richtwert|zielbereich|bereich"),
    ("flag", r"flag|markierung|kennung"),
    ("parameter", r"untersuchung|parameter|analyse|bezeichnung|test"),
    ("wert", r"ergebnis|wert|befund|resultat"),
]


@dataclass
class Rahmen:
    seite_von: int
    y_von: float
    seite_bis: int
    y_bis: float
    x0: float
    x1: float

    def normalisiert(self) -> Rahmen:
        a, b = sorted([(self.seite_von, self.y_von), (self.seite_bis, self.y_bis)])
        return Rahmen(a[0], a[1], b[0], b[1], min(self.x0, self.x1), max(self.x0, self.x1))


def _kurz(text: str) -> str:
    vor = text.split(":")[0] if ":" in text else text
    return " ".join(vor.split()[:3])


def _innen(b: Box, r: Rahmen) -> bool:
    return (r.seite_von, r.y_von) <= (b.seite, b.yc) <= (r.seite_bis, r.y_bis) and r.x0 <= b.xc <= r.x1


def _zahl(text: str) -> bool:
    return parse_wert(text).zahl is not None


NUR_ZAHL = re.compile(r"[<>≤≥]?=?\s*\d+[.,]?\d*")
VERGLEICH = re.compile(r"[<>≤≥]|<=|>=")
BEREICH_ANFANG = re.compile(r"\d[\d.,]*\s*[-–]")  # "22.9 -": a number then the dash (a lone "-" is a flag, not a range start)
ERGEBNISZEILEN_MIN = 3  # fewer result rows: too little evidence, every row with >= 2 boxes defines columns (old way)


def _fuegen(a: Box, b: Box) -> Box:
    return Box(a.seite, a.x0, min(a.y0, b.y0), b.x1, max(a.y1, b.y1), f"{a.text.strip()} {b.text.strip()}",
               min(a.konfidenz, b.konfidenz), a.quelle)


def _fragmente_fuegen(reihe: list[Box]) -> list[Box]:
    """Glue split typewriter fragments of one row: '(CLIA)' to the parameter, '>' to '2.5', '22.9 -' to '53.3'."""
    boxen = sorted(reihe, key=lambda b: b.x0)
    if len(boxen) >= 2 and re.fullmatch(r"\(.*\)", boxen[1].text.strip()):
        boxen[:2] = [_fuegen(boxen[0], boxen[1])]
    aus: list[Box] = []
    i = 0
    while i < len(boxen):
        b = boxen[i]
        rechts = boxen[i + 1] if i + 1 < len(boxen) else None
        text = b.text.strip()
        if rechts is not None and (VERGLEICH.fullmatch(text) or
                                   (BEREICH_ANFANG.fullmatch(text) and rechts.text.strip()[:1].isdigit())):
            aus.append(_fuegen(b, rechts))
            i += 2
        else:
            aus.append(b)
            i += 1
    return aus


def _ergebniszeile(reihe: list[Box]) -> bool:
    """A number-only box, or a reference range next to a unit (a pending result like '-folgt-' has no number)."""
    if any(NUR_ZAHL.fullmatch(b.text.strip()) and parse_wert(b.text).zahl_text for b in reihe):
        return True
    return (any(parse_referenz(b.text) is not None for b in reihe)
            and any(einheit_normalisieren(b.text) not in (None, "") for b in reihe))


def _ergebniszeilen(reihen: list[list[Box]]) -> list[list[Box]]:
    return [r for r in reihen if _ergebniszeile(r)]


def _spalten(innen: list[Box], kopf: list[Box], r: Rahmen) -> tuple[list[Spalte], list[str]]:
    breite = r.x1 - r.x0
    reihen = [_fragmente_fuegen(x) for x in reihen_bilden(innen)]
    kopf = reihen[0]  # merged like the rows, so identity checks below hold
    ergebnis = _ergebniszeilen(reihen)
    # Only the header and the result rows define columns (comment lines, group headings and the date line below the
    # table would add bogus columns); too few result rows: the old way.
    massgeblich = [x for x in reihen if x is kopf or x in ergebnis] if len(ergebnis) >= ERGEBNISZEILEN_MIN else reihen
    innen = [b for x in reihen for b in x]
    iv = sorted((b.x0, b.x1, i) for i, reihe in enumerate(massgeblich) if len(reihe) >= 2
                for b in reihe if b.w <= BREIT * breite)
    # First pass, by left edge: a box that starts inside the narrowest entry of a cluster belongs to it. Clustering by
    # full x-extent would let a merged box ("+ 35.5 g/dl": flag glued to the value) fuse the flag column and the
    # value column into one.
    cluster: list[list[tuple[float, float, int]]] = []
    for e in iv:
        if cluster and e[0] <= min(x[1] for x in cluster[-1]) + LUECKE_MIN:
            cluster[-1].append(e)
        else:
            cluster.append([e])
    # Second pass: right-aligned values (or one left-aligned entry) start at different left edges although they are one
    # column. Adjacent clusters whose extents overlap and that never share a row (two boxes of one row are never one
    # column) are merged (also when only a short left-aligned header sits next to them); overlapping clusters that do
    # share rows stay apart and get a hint.
    hinweise: list[str] = []
    k = 0
    while k + 1 < len(cluster):
        a_, b_ = cluster[k], cluster[k + 1]
        luecke = min(x[0] for x in b_) - max(x[1] for x in a_)  # negative: the extents overlap
        if luecke < MERGE_ABSTAND:
            if {x[2] for x in a_}.isdisjoint(x[2] for x in b_):
                cluster[k:k + 2] = [a_ + b_]
                continue
        if luecke < 0:
            hinweise.append(f"Spalte {k + 1} und {k + 2} liegen sehr dicht beieinander. Ist das in Wirklichkeit "
                            f"eine Spalte? Dann loesche die Linie dazwischen (× oben an der Linie).")
        k += 1
    if len(cluster) < 2:
        return [], ["Die App hat keine Spalten erkannt. Setze die Spaltenlinien selbst im Seitenbild."]
    starts = [min(x[0] for x in c) for c in cluster]
    enden = []  # right end of a column: widest entry that does not reach into the next column (merged boxes do)
    for c, naechster in zip(cluster, starts[1:]):
        eigene = [x[1] for x in c if x[1] <= naechster] or [min(x[1] for x in c)]
        enden.append(max(eigene))
    grenzen = [r.x0] + [(e + st) / 2 for e, st in zip(enden, starts[1:])] + [r.x1]
    grenzen = [round(g, 4) for g in grenzen]
    spalten_boxen = [[b for b in innen if g0 <= b.xc < g1 and b.w <= BREIT * breite]
                     for g0, g1 in zip(grenzen, grenzen[1:])]
    rollen: list[str | None] = []
    for k, (g0, g1) in enumerate(zip(grenzen, grenzen[1:])):
        # A wide (OCR-merged) header box spans several columns: its words would all land on the column of its centre.
        kopftext = norm(" ".join(b.text for b in kopf if g0 <= b.xc < g1 and b.w <= BREIT * breite))
        rollen.append(next((rolle for rolle, muster in KOPF_ROLLEN if re.search(muster, kopftext)), None))
    for k, boxen in enumerate(spalten_boxen):  # content fallback for columns without a known header word
        inhalt = [b for b in boxen if b not in kopf]
        if rollen[k] or not inhalt:
            continue
        anteil = lambda pruef: sum(1 for b in inhalt if pruef(b.text)) / len(inhalt)
        if anteil(lambda t: flag_aus_text(t) in ("H", "L")) >= 0.6:
            rollen[k] = "flag"
        elif anteil(lambda t: einheit_normalisieren(t) not in (None, "")) >= 0.6:
            rollen[k] = "einheit"
        elif anteil(lambda t: parse_referenz(t) is not None) >= 0.6:
            rollen[k] = "referenz"
        elif anteil(_zahl) >= 0.6:
            if "wert" in rollen:  # never guess: only a header word makes a column 'vorwert'
                hinweise.append(f"In Spalte {k + 1} stehen auch Zahlen. Die App weiss nicht, ob das Vorwerte sind. "
                                f"Waehle unter 'Spalte {k + 1}' die passende Rolle - oder 'ignorieren', wenn die "
                                f"Zahlen nicht an Claude sollen.")
                rollen[k] = "ignorieren"
            else:
                rollen[k] = "wert"
        elif "parameter" not in rollen:
            rollen[k] = "parameter"
        else:  # free text without a known role: it goes to Claude as a hint, never silently dropped
            rollen[k] = "hinweis"
            hinweise.append(f"Spalte {k + 1} enthaelt Text - er geht als Hinweis an Claude. Soll die Spalte "
                            f"wegfallen, waehle 'ignorieren'.")
    gesehen: set[str] = set()
    fertig: list[str] = []
    for rolle in rollen:
        if rolle is None or (rolle in gesehen and rolle in ("parameter", "wert")):
            fertig.append("ignorieren")
        else:
            fertig.append(rolle)
            gesehen.add(rolle)
    for pflicht in ("parameter", "wert"):
        if pflicht not in fertig:
            hinweise.append(f"Keine Spalte hat die Rolle '{pflicht}'. Waehle unter den Spalten die Rolle '{pflicht}' fuer die "
                f"passende Spalte.")
    return [Spalte(rolle, g0, g1) for rolle, g0, g1 in zip(fertig, grenzen, grenzen[1:])], hinweise


def _alle_innen(seiten: list[Seite], rahmen: Rahmen, seitenkopf_bis: float,
                seitenfuss_ab: float) -> tuple[Rahmen, list[Box], list[Box]]:
    r = rahmen.normalisiert()
    nummern = {s.nr for s in seiten}
    if r.seite_von not in nummern or r.seite_bis not in nummern:
        raise ValueError("Der Rahmen liegt ausserhalb des Berichts.")
    if not (0 <= r.x0 < r.x1 <= 1 and 0 <= r.y_von <= 1 and 0 <= r.y_bis <= 1):
        raise ValueError("Der Rahmen hat ungueltige Koordinaten.")
    alle = sorted((b for s in seiten for b in s.boxes if seitenkopf_bis <= b.yc < seitenfuss_ab),
                  key=lambda b: (b.seite, b.yc, b.x0))
    innen = [b for b in alle if _innen(b, r)]
    if not innen:
        raise ValueError("Im Rahmen liegt kein Text. Bitte den Rahmen um den Bereich ziehen.")
    return r, alle, innen


def _start_und_ende(alle: list[Box], innen: list[Box], r: Rahmen,
                    ausschluss: bool = False) -> tuple[Box, list[str], list[str]]:
    """Start box, end anchors and hints shared by sections and exclusions."""
    hinweise: list[str] = []
    erste_reihe = reihen_bilden(innen)[0]
    start = min(erste_reihe, key=lambda b: b.x0)
    start_anker = _kurz(start.text)
    frueher = next((b for b in alle if (b.seite, b.yc) < (start.seite, start.yc)
                    and beginnt_mit(b.text, start_anker)), None)
    if frueher is not None:
        hinweise.append(f"Der Start-Text '{start_anker}' steht auch schon auf Seite {frueher.seite + 1}. Die App "
                        f"wuerde dort anfangen. Klicke auf 'Start waehlen' und waehle eine Zeile, die nur einmal "
                        f"vorkommt - oder ergaenze den Start-Text im Feld um ein weiteres Wort.")
    darunter = [b for b in alle if (b.seite, b.yc) > (r.seite_bis, r.y_bis) and b.x1 >= r.x0 and b.x0 <= r.x1]
    ende_anker: list[str] = []
    if darunter:
        # Leftmost box of the first row below the frame (like the start): with y-jitter the first box by yc alone
        # may be a value.
        ende = min(reihen_bilden(darunter)[0], key=lambda b: b.x0)
        ende_anker = [_kurz(ende.text)]
        reihe = [b for b in darunter if b.seite == ende.seite and abs(b.yc - ende.yc) < ende.h * 0.6]
        if any(_zahl(b.text) for b in reihe if b is not ende):
            hinweise.append(f"Der Ende-Text '{ende_anker[0]}' ist eine Ergebniszeile. Ziehe den Rahmen bis unter die "
                            f"letzte Zeile der Tabelle - sonst fehlt sie beim naechsten Bericht.")
    elif ausschluss:
        hinweise.append("Unter dem Rahmen kommt nichts mehr. Der Ausschluss gilt deshalb bis zum Ende des Berichts. "
                        "Soll er frueher enden, klicke auf 'Ende waehlen' und dann auf die erste Zeile, die wieder "
                        "an Claude gehen soll.")
    else:
        hinweise.append("Unter dem Rahmen kommt nichts mehr. Wenn der Bereich wirklich bis zum Schluss geht, setze "
                        "den Haken 'bis zum Ende des Berichts'. Sonst klicke auf 'Ende waehlen' und dann auf die "
                        "erste Zeile, die nicht mehr dazugehoert.")
    return start, ende_anker, hinweise


def vorschlag(seiten: list[Seite], rahmen: Rahmen, typ: str, seitenkopf_bis: float = 0.0,
              seitenfuss_ab: float = 1.0) -> tuple[Bereich, list[str]]:
    if typ not in TYPEN:
        raise ValueError(f"Unbekannter Bereichstyp '{typ}'.")
    r, alle, innen = _alle_innen(seiten, rahmen, seitenkopf_bis, seitenfuss_ab)
    start, ende_anker, hinweise = _start_und_ende(alle, innen, r)
    start_anker = _kurz(start.text)
    erste_reihe = reihen_bilden(innen)[0]
    spalten: list[Spalte] = []
    if typ == "tabelle":
        spalten, h = _spalten(innen, erste_reihe, r)
        hinweise += h
    titel = "Ergebnisse" if typ == "tabelle" else start_anker
    # The frame is never widened: a wide (OCR-merged) start box overhanging it on the left is found at extraction time
    # via start_anker_x, while text in the strip left of the frame stays outside (Positivliste).
    bereich = Bereich(typ, titel, start_anker, ende_anker, round(start.x0, 4), spalten,
                      round(r.x0, 4), round(r.x1, 4))
    return bereich, hinweise


def ausschluss_vorschlag(seiten: list[Seite], rahmen: Rahmen, seitenkopf_bis: float = 0.0,
                         seitenfuss_ab: float = 1.0) -> tuple[Ausschluss, list[str]]:
    r, alle, innen = _alle_innen(seiten, rahmen, seitenkopf_bis, seitenfuss_ab)
    start, ende_anker, hinweise = _start_und_ende(alle, innen, r, ausschluss=True)
    start_anker = _kurz(start.text)
    if ":" not in start.text:
        # A start on the name itself ("Paula Probe") never matches the next report: the label ("Name:") does.
        hinweise.append("Der Start der ausgeschlossenen Stelle sieht nicht wie eine Beschriftung aus. Waehle als Start "
                        "besser die Beschriftung (z. B. 'Name:'), nicht den Namen selbst - sonst passt der Ausschluss "
                        "beim naechsten Bericht nicht.")
    nur_seite = r.seite_von if r.seite_von == r.seite_bis else None
    return Ausschluss(start_anker, start_anker, ende_anker, round(start.x0, 4), round(r.x0, 4), round(r.x1, 4),
                      nur_seite), hinweise


def ganzer_bericht(seiten: list[Seite], seitenkopf_bis: float = 0.0, seitenfuss_ab: float = 1.0) -> Bereich:
    """Anchor-free text section covering the whole report (page header/footer limits are applied at extraction)."""
    if not seiten:
        raise ValueError("Der Bericht hat keine Seiten.")
    return Bereich("text", "Bericht", "", [], 0.0, [], 0.0, 1.0, bis_ende=True, ab_anfang=True)
