"""Suggestions for the template wizard: page labels, header/footer lines, columns, date fields, lab name.

Everything here is a proposal the user sees and can change. The one hard rule: an anchor text (label, lab name) is never
patient data -- every candidate goes through `anker_ok`.
"""
from __future__ import annotations

import re

from labor_app.pipeline import rahmen, werte
from labor_app.pipeline.boxes import Box, Seite, beginnt_mit, norm
from labor_app.pipeline.pruefung import name_im_text
from labor_app.pipeline.tabelle import reihen_bilden
from labor_app.pipeline.werte import parse_referenz, parse_wert

KOPF_ANTEIL = 0.35        # the patient header lives in the upper part of the page
KOPF_SPIEL = 0.005        # a line sits this far below/above the text it separates
FUSS_AB = 0.8             # footer candidates start in the lower fifth
FUSS_LUECKE = 0.03        # rows closer than this belong to one footer block
ERGEBNIS_MIN = 3          # result rows needed for a table page
ERGEBNIS_ANTEIL = 0.3     # ... and their share of the text rows
GEMISCHT_ANTEIL = 0.7     # a result block shorter than this share of the page leaves room for other content
KOMMENTAR_MAX = 10      # one-box rows (comments under a value) that still belong to the table
ZEILEN_LUECKE = 1         # rows without a result between two result rows that still count as one block
UEBERSCHRIFT_ABSTAND = 0.02  # a one-box row this close above a result block is its group heading
ANKER_MIN = 4

KOPF_BESCHRIFTUNGEN = ["geb", "geburtsdatum", "patient", "name", "labornummer", "auftrag", "barcode", "eingang",
                       "ausgang", "probenahme", "probenabnahme", "befund"]
FELD_BESCHRIFTUNGEN = {
    "probendatum": ["probenahme", "probenabnahme", "probenentnahme", "abnahme", "abnahmedatum", "abnahmezeit",
                    "entnahme", "entnahmedatum", "probeneingang", "eingang", "eingangsdatum"],
    "geburtsdatum": ["geb", "geburtsdatum"],
    "befunddatum": ["befunddatum", "befund vom", "endbefund", "befundausgang", "befunderstellung", "berichtsdatum", "ausgang",
                    "ausgangsdatum", "druckdatum", "erstellt", "freigabe", "validiert"],
}
DATUM = werte.DATUM
ZIFFERNFOLGE = re.compile(r"\d{4,}")
# Page numbers ("Seite 5 von 15", "Page 1 of 4", "Seite 2/3") repeat on every page with another number.
SEITENZAHL = re.compile(r"(?i)\b(?:seite|blatt|page|s\.)\s*\d+\s*(?:von|of|/)\s*\d+|\b\d+\s*(?:von|of)\s*\d+\b")
WEG = re.compile(r"\b(?:produktempfehlung|empfehlung|bestellung|werbung|anzeige)(?:en|n|e)?\b")
LABOR_WORT = re.compile(r"\b(?:labor\w*|mvz|gmbh|praxis\w*)\b")


def anker_ok(text: str, verboten: list[str], mindest: int = ANKER_MIN) -> bool:
    """May this text serve as an anchor? Never when it is (or contains) patient data."""
    n = norm(text)
    if len(n) < mindest or not re.search(r"[a-z]", n):
        return False
    if DATUM.search(text) or ZIFFERNFOLGE.search(text) or SEITENZAHL.search(text):
        return False
    wortfolge = f" {n} "
    for v in verboten:
        nv = norm(v)
        if len(nv) >= 2 and f" {nv} " in wortfolge:
            return False
        # Name parts with the same tolerance as the release check (OCR slip, torn word).
        if any(len(teil) >= 3 and name_im_text(teil, text) for teil in nv.split()):
            return False
    return True


def _reihen(boxen: list[Box]) -> list[list[Box]]:
    return [rahmen._fragmente_fuegen(r) for r in reihen_bilden(boxen)]


def _y0(reihe: list[Box]) -> float:
    return min(b.y0 for b in reihe)


def _y1(reihe: list[Box]) -> float:
    return max(b.y1 for b in reihe)


def _ergebnis(reihe: list[Box]) -> bool:
    """A result row: the strict test of the editor, or value and unit in one box next to a reference range
    ("8.0 Tsd/ul | 3.8 - 10.8")."""
    if rahmen._ergebniszeile(reihe):
        return True
    if len(reihe) < 3:
        return False
    links = min(reihe, key=lambda b: b.x0)
    return (any(parse_referenz(b.text) is not None for b in reihe)
            and any(b is not links and len(b.text) <= 20 and parse_referenz(b.text) is None
                    and parse_wert(b.text).zahl is not None for b in reihe))


def _tabellenbeginn(reihen: list[list[Box]]) -> float:
    """Top of the first result row, else the page end. A header line with a label and a number ("Auftrag: | 123456")
    looks like a result row but is patient data, so rows with a header label never count."""
    return next((_y0(r) for r in reihen if _ergebnis(r) and not any(_kopfbeschriftung(b) for b in r)), 1.0)


def _kopfbeschriftung(b: Box) -> bool:
    return any(beginnt_mit(b.text, wort) for wort in KOPF_BESCHRIFTUNGEN)


def _kopfbox(b: Box) -> bool:
    """A box with a header label, a date or a digit run >= 4."""
    return _kopfbeschriftung(b) or bool(DATUM.search(b.text) or ZIFFERNFOLGE.search(b.text))


def _kopf_unten(s: Seite) -> float | None:
    """Line below the lowest header entry in the upper page part (above the first table rows), or None."""
    reihen = _reihen(s.boxes)
    grenze = _tabellenbeginn(reihen)
    treffer = [b for r in reihen for b in r if b.y0 < KOPF_ANTEIL and b.yc < grenze and _kopfbox(b)]
    return round(max(b.y1 for b in treffer) + KOPF_SPIEL, 4) if treffer else None


def _fuss_schluessel(text: str) -> str:
    n = " ".join(re.sub(r"\d+", " ", norm(text)).split())
    return n if len(n.replace(" ", "")) >= 3 else ""


def _fuss(seiten: list[Seite]) -> float:
    """Above the lowest block that repeats (ignoring digits, e.g. page numbers) on >= 2 pages; else 1.0."""
    unten = [(i, b, _fuss_schluessel(b.text)) for i, s in enumerate(seiten) for b in s.boxes if b.y0 >= FUSS_AB]
    seiten_je_text: dict[str, set[int]] = {}
    for i, _, k in unten:
        if k:
            seiten_je_text.setdefault(k, set()).add(i)
    ys = sorted({round(b.y0, 3) for _, b, k in unten if k and len(seiten_je_text[k]) >= 2}, reverse=True)
    if not ys:
        return 1.0
    oben = ys[0]
    for y in ys[1:]:
        if oben - y > FUSS_LUECKE:
            break
        oben = y
    return round(oben - KOPF_SPIEL, 4)


def kopf_vorschlag(seiten: list[Seite]) -> tuple[dict, float]:
    eigen = [_kopf_unten(s) for s in seiten]
    folge = None
    ohne: list[int] = []
    for i in range(1, len(seiten)):
        if eigen[i] is None:
            ohne.append(i)
        elif folge is None:
            folge = eigen[i]
    kopf = {"erste": eigen[0] if eigen else None, "folge": folge, "folge_ohne_kopf": ohne}
    return kopf, _fuss(seiten)


def _bloecke(erg: list[int], reihen: list[list[Box]] | None = None) -> list[tuple[int, int]]:
    """Contiguous runs of result rows (first, last row index); a single stray row between two runs does not split,
    nor does a run of one-box rows (comment lines and group headings inside a table, up to KOMMENTAR_MAX rows)."""
    bloecke: list[list[int]] = []
    for k in erg:
        luecke = range(bloecke[-1][1] + 1, k) if bloecke else range(0)
        kommentar = (reihen is not None and 0 < len(luecke) <= KOMMENTAR_MAX
                     and all(len(reihen[j]) == 1 for j in luecke))
        if bloecke and (k - bloecke[-1][1] <= ZEILEN_LUECKE + 1 or kommentar):
            bloecke[-1][1] = k
        else:
            bloecke.append([k, k])
    wichtig = [b for b in bloecke if sum(1 for k in erg if b[0] <= k <= b[1]) >= ERGEBNIS_MIN]
    return [(b[0], b[1]) for b in wichtig] or [(erg[0], erg[-1])]


def _blockanfang(reihen: list[list[Box]], erste: int, vorher: int) -> int:
    """Row where a result block starts, including its header row (several boxes, not a result row itself). Without a
    header row, a one-box group heading sitting right above the first result row belongs to the block; with a header
    row the cut stays above the header, so a close paragraph above it remains text."""
    if erste - 1 > vorher and len(reihen[erste - 1]) >= 2:
        return erste - 1
    oben = erste
    if oben - 1 > vorher and len(reihen[oben - 1]) == 1 and _y0(reihen[oben]) - _y1(reihen[oben - 1]) <= UEBERSCHRIFT_ABSTAND:
        oben -= 1
    return oben


def _tabellen_streifen(reihen: list[list[Box]], erg: list[int], kopf: float, fuss: float) -> list[tuple]:
    bloecke = _bloecke(erg, reihen)
    if len(bloecke) == 1:
        oben = _blockanfang(reihen, bloecke[0][0], -1)
        if (_y1(reihen[bloecke[0][1]]) - _y0(reihen[oben])) / max(fuss - kopf, 1e-6) >= GEMISCHT_ANTEIL:
            return [(0.0, 1.0, "tabellen")]
    streifen: list[tuple] = []
    cursor = 0.0
    tab_start: float | None = None
    vorher = -1
    for n, (erste, letzte) in enumerate(bloecke):
        oben = _blockanfang(reihen, erste, vorher)
        if tab_start is None:
            if oben > vorher + 1:
                schnitt = round(_y0(reihen[oben]) - KOPF_SPIEL, 4)
                if schnitt > cursor:
                    streifen.append((cursor, schnitt, "text"))
                    cursor = schnitt
            tab_start = cursor
        folge = letzte + 1
        if folge >= len(reihen):
            streifen.append((tab_start, 1.0, "tabellen"))
            cursor, tab_start = 1.0, None
        elif not (n + 1 < len(bloecke) and _blockanfang(reihen, bloecke[n + 1][0], letzte) == folge):
            ende = round(_y0(reihen[folge]) - KOPF_SPIEL, 4)
            streifen.append((tab_start, ende, "tabellen"))
            cursor, tab_start = ende, None
        vorher = letzte
    if cursor < 1.0:
        streifen.append((cursor, 1.0, "text"))
    return streifen


def _seiten_streifen(i: int, s: Seite, kopf: float, fuss: float) -> list[tuple]:
    ganz = lambda etikett: [(0.0, 1.0, etikett)]  # noqa: E731
    aussen = [b for b in s.boxes if kopf <= b.yc < fuss]
    reihen = _reihen(aussen)
    if reihen and WEG.match(norm(" ".join(b.text for b in reihen[0]))):  # only at the start of the page
        return ganz("weg")
    if i == 0 and s.boxes and len(reihen) < 3:
        return ganz("briefkopf")
    if len(aussen) < 5:
        return ganz("grafik")
    erg = [k for k, r in enumerate(reihen) if _ergebnis(r)]
    if len(erg) >= ERGEBNIS_MIN and len(erg) / len(reihen) >= ERGEBNIS_ANTEIL:
        return _tabellen_streifen(reihen, erg, kopf, fuss)
    return ganz("text")


def etiketten_vorschlag(seiten: list[Seite]) -> list[dict]:
    _, fuss = kopf_vorschlag(seiten)
    streifen: list[dict] = []
    for i, s in enumerate(seiten):
        for von, bis, etikett in _seiten_streifen(i, s, _kopf_unten(s) or 0.0, fuss):
            streifen.append({"seite": i, "y_von": von, "y_bis": bis, "etikett": etikett, "neu": False})
    return streifen


def _abschnitte(streifen: list[dict]) -> list[list[dict]]:
    """Maximal runs of consecutive strips with the same label and no `neu`."""
    abschnitte: list[list[dict]] = []
    for st in sorted(streifen, key=lambda x: (x["seite"], x["y_von"])):
        if abschnitte and abschnitte[-1][0]["etikett"] == st["etikett"] and not st.get("neu"):
            abschnitte[-1].append(st)
        else:
            abschnitte.append([st])
    return abschnitte


def _wizard_sprache(text: str) -> str:
    return (text.replace("'ignorieren'", "'weglassen'").replace("Rolle", "Bedeutung")
            .replace("Spaltenlinien", "Linien"))


def _spalten_fuer(seiten: list[Seite], st: dict, kopf: dict, fuss: float) -> dict:
    i = st["seite"]
    if not 0 <= i < len(seiten):
        return {"grenzen": [0.0, 1.0], "rollen": [None], "hinweise": ["Diese Seite gibt es im Bericht nicht."]}
    s = seiten[i]
    if i == 0:
        kopf_y = kopf.get("erste")
    else:
        kopf_y = None if i in (kopf.get("folge_ohne_kopf") or []) else kopf.get("folge")
    von, bis = max(st["y_von"], kopf_y or 0.0), min(st["y_bis"], fuss)
    innen = [b for b in s.boxes if von <= b.yc < bis]
    # Start at the table's header row (or its first result row): headings above it ("PERSOENLICHE DATEN") would
    # stand in for the header and hide the column words.
    reihen = _reihen(innen)
    k = next((n for n, r in enumerate(reihen) if _ergebnis(r)), None)
    if k is not None:
        kopfreihe = next((reihen[j] for j in range(k - 1, max(-1, k - 4), -1)
                          if len(reihen[j]) >= 2 and not _ergebnis(reihen[j])), reihen[k])
        oben = _y0(kopfreihe)
        innen = [b for b in innen if b.yc >= oben]
    if not innen:
        return {"grenzen": [0.0, 1.0], "rollen": [None],
                "hinweise": ["In diesem Teil der Seite steht kein Text. Setze die Spaltenlinien selbst im Seitenbild."]}
    spalten, hinweise = rahmen._spalten(innen, [], rahmen.Rahmen(s.nr, von, s.nr, bis, 0.0, 1.0))
    if not spalten:
        return {"grenzen": [0.0, 1.0], "rollen": [None], "hinweise": [_wizard_sprache(h) for h in hinweise]}
    rollen = [None if sp.rolle == "ignorieren" else sp.rolle for sp in spalten]
    if "parameter" not in rollen:
        # No header word for it (a table without header row): the names stand in the leftmost column.
        if rollen[0] == "wert":
            rollen[0] = None
        rollen[0] = "parameter"
        if "wert" not in rollen and None in rollen:
            rollen[rollen.index(None)] = "wert"
    return {"grenzen": [spalten[0].x0] + [sp.x1 for sp in spalten],
            "rollen": rollen,
            "hinweise": [_wizard_sprache(h) for h in hinweise]}


def spalten_vorschlag(seiten: list[Seite], einteilung: dict) -> list[dict]:
    kopf = einteilung.get("kopf") or {}
    fuss = einteilung.get("fuss") or 1.0
    return [_spalten_fuer(seiten, ab[0], kopf, fuss) for ab in _abschnitte(einteilung["streifen"])
            if ab[0]["etikett"] == "tabellen"]


TRENNER_MIN_BOXEN = 3   # boxes per column needed before a gap counts as two-column text
TRENNER_MIN_ABSTAND = 0.25  # the two column starts lie at least this far apart (page fraction)
TRENNER_STREUUNG = 0.04  # column starts of one column scatter at most this much
TRENNER_VOLLE_BREITE = 0.6  # wider boxes (headings) span both columns and say nothing about the gap


def _median(werte: list[float]) -> float:
    s = sorted(werte)
    return s[len(s) // 2]


def spalten_trenner_vorschlag(seiten: list[Seite], grenzen: list[dict]) -> float | None:
    """Two-column text: gap in the x-distribution of the line starts of a text area -> split line (page fraction).
    `grenzen`: the area's strips [{"seite", "y_von", "y_bis"}]. Two clusters of line starts, each tight, clearly apart,
    and no box of the left cluster reaching into the right one -> the middle of the gap, else None."""
    boxen = [b for s in seiten for b in s.boxes if b.w < TRENNER_VOLLE_BREITE and any(
        b.seite == g["seite"] and g["y_von"] <= b.yc and (b.yc < g["y_bis"] or g["y_bis"] >= 1.0) for g in grenzen)]
    if len(boxen) < 2 * TRENNER_MIN_BOXEN:
        return None
    mitte = (min(b.x0 for b in boxen) + max(b.x0 for b in boxen)) / 2
    links = [b for b in boxen if b.x0 < mitte]
    rechts = [b for b in boxen if b.x0 >= mitte]
    if min(len(links), len(rechts)) < TRENNER_MIN_BOXEN:
        return None
    ml, mr = _median([b.x0 for b in links]), _median([b.x0 for b in rechts])
    if mr - ml < TRENNER_MIN_ABSTAND:
        return None
    if any(abs(b.x0 - m) > TRENNER_STREUUNG for gruppe, m in ((links, ml), (rechts, mr)) for b in gruppe):
        return None
    lo, hi = max(b.x1 for b in links), min(b.x0 for b in rechts)
    if lo >= hi:
        return None
    return round((lo + hi) / 2, 4)


def grafik_vorschlaege(streifen: list[dict]) -> list[dict]:
    """A hint per strip labelled "grafik": it could go to Claude as an image. Only a proposal -- the label stays
    "grafik" (discarded) until the user agrees."""
    return [{"seite": s["seite"], "y_von": s["y_von"], "y_bis": s["y_bis"], "als_bild_moeglich": True,
             "grenzen": [0.0, 1.0]} for s in streifen if s.get("etikett") == "grafik"]


def feld_vorschlag(seiten: list[Seite], rolle: str) -> dict | None:
    """Tapped point (page fraction) on the date next to the label; labels are tried in priority order."""
    for wort in FELD_BESCHRIFTUNGEN.get(rolle, []):
        for i, s in enumerate(seiten):
            for b in sorted(s.boxes, key=lambda x: (x.yc, x.x0)):
                if not beginnt_mit(b.text, wort):
                    continue
                if DATUM.search(b.text):  # label and date in one box: that box is the date box
                    return {"seite": i, "x": round(b.xc, 4), "y": round(b.yc, 4)}
                rechts = [c for c in s.boxes if c is not b and abs(c.yc - b.yc) < b.h * 0.6 and c.x0 >= b.x1 - 0.01
                          and DATUM.search(c.text)]
                if rechts:
                    c = min(rechts, key=lambda x: x.x0)
                    return {"seite": i, "x": round(c.xc, 4), "y": round(c.yc, 4)}
    return None


def erkennungsmerkmal_vorschlag(seiten: list[Seite], verboten: list[str]) -> list[str]:
    """Lab name from the head of page 1: lab-like words first, then the largest text; never patient data."""
    if not seiten:
        return []
    def name(text: str) -> str:
        # The lab name before its address: "Beispiellabor GmbH - Hauptstrasse 1 - 12345 Ort" -> "Beispiellabor GmbH"
        return " ".join(re.split(r"\s[-–|·]\s|,|\d", text, maxsplit=1)[0].split())

    kopf = [b for b in seiten[0].boxes if b.y0 < KOPF_ANTEIL]
    treffer = [b for b in kopf if LABOR_WORT.search(norm(b.text)) and not _kopfbeschriftung(b)
               and anker_ok(name(b.text), verboten)]
    if treffer:
        return [name(max(treffer, key=lambda b: (round(b.h, 3), -b.y0)).text)]
    # Nothing that looks like a lab: the user picks the text in step 5. The largest text could be a name, and the lab
    # name goes into every later report.
    return []


def einteilung_vorschlag(seiten: list[Seite], verboten: list[str]) -> dict:
    kopf, fuss = kopf_vorschlag(seiten)
    einteilung = {
        "streifen": etiketten_vorschlag(seiten),
        "kopf": kopf,
        "fuss": fuss,
        "tabellen": [],
        "felder": {rolle: feld_vorschlag(seiten, rolle) for rolle in FELD_BESCHRIFTUNGEN},
        "labor": "",
        "name": "",
        "erkennungsmerkmal": erkennungsmerkmal_vorschlag(seiten, verboten),
        "fussnoten": False,
        "rot_als_markierung": True,
    }
    einteilung["grafik_vorschlaege"] = grafik_vorschlaege(einteilung["streifen"])
    einteilung["tabellen"] = [{"grenzen": t["grenzen"], "rollen": t["rollen"]}
                              for t in spalten_vorschlag(seiten, einteilung)]
    if einteilung["erkennungsmerkmal"]:
        einteilung["labor"] = einteilung["erkennungsmerkmal"][0]
        einteilung["name"] = f"{einteilung['labor']} Standard"
    return einteilung
