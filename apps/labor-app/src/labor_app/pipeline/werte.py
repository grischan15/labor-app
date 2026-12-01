from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

EINHEITEN = [
    "mg/dl", "mg/l", "g/dl", "g/l", "µg/l", "µg/dl", "ng/ml", "ng/l", "pg/ml", "pg", "fl", "%",
    "U/l", "mU/l", "mIU/l", "µIU/ml", "IU/ml", "kU/l", "U/ml", "mmol/l", "µmol/l", "nmol/l", "pmol/l",
    "mmol/mol", "G/l", "T/l", "Tsnd/µl", "Mio./µl", "/µl", "ml/min/1.73qm", "ml/min/1.73m²", "GFR",
    "s", "mm/h", "Ratio", "Index", "mg/g", "Quotient", "Tag(e)",
    # stool and tissue diagnostics (per gram)
    "g/100g", "µg/g", "ng/g", "µmol/g", "µU/g", "U/g", "µg/ml",
]
_EXAKT = set(EINHEITEN)
_KLEIN: dict[str, list[str]] = {}
for _e in EINHEITEN:
    _KLEIN.setdefault(_e.lower(), []).append(_e)

HOCH = {"↑", "+", "h", "t", "个", "^", "hh", "++"}
TIEF = {"↓", "-", "l", "j", "−", "–", "ll", "--"}
VERGLEICHE = {"<", ">", "<=", ">=", "≤", "≥"}
_VGL_NORM = {"≤": "<=", "≥": ">="}
_MARKIERUNG_HINTEN = {"H", "L", "+", "↑", "↓"}
_ZAHL_RE = re.compile(r"^(?P<vgl><=|>=|<|>|≤|≥)?\s*(?P<zahl>[0-9OoIlS][0-9OoIlS.,]*)\s*(?P<rest>.*)$")
_FLAG_VERKLEBT_RE = re.compile(r"^(?P<flag>[HL↑↓+\-−–])(?P<rest>\d.*)$")
_VERWECHSLUNG = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "S": "5"})


def einheit_normalisieren(text: str, bekannt: list[str] | None = None) -> str | None:
    """Canonical unit or None (unknown). `bekannt`: the units the app knows (built-in plus own); None: built-in only."""
    t = text.strip().replace("μ", "µ").replace(" ", "")
    if not t:
        return ""
    exakt, klein = _EXAKT, _KLEIN
    if bekannt is not None:
        exakt, klein = set(), {}
        for e in dict.fromkeys([*EINHEITEN, *bekannt]):
            e = e.strip().replace("μ", "µ").replace(" ", "")
            if e:
                exakt.add(e)
                if e not in klein.setdefault(e.lower(), []):
                    klein[e.lower()].append(e)
    kandidaten = [t, re.sub(r"(?<![A-Za-z])u(?=[lg])", "µ", t)]
    kandidaten += [k.replace("moi", "mol").replace("/dI", "/dl").replace("/I", "/l") for k in list(kandidaten)]
    for k in kandidaten:
        if k in exakt:
            return k
    for k in kandidaten:
        treffer = klein.get(k.lower(), [])
        if len(treffer) == 1:
            return treffer[0]
    return None


@dataclass(frozen=True)
class Wert:
    vergleich: str
    zahl: float | None
    zahl_text: str
    flag: str
    rest: str
    verdacht: str | None
    roh: str
    # Sign as printed ("-" or "+") whose meaning is unclear (negative value or flag?); never decided silently.
    vorzeichen_unklar: str = ""


def _flag_token(tok: str) -> str:
    t = tok.strip().lower()
    if not t:
        return ""
    if t in HOCH:
        return "H"
    if t in TIEF:
        return "L"
    return "?"


def flag_aus_text(text: str) -> str:
    return _flag_token(text)


def parse_wert(text: str) -> Wert:
    roh = text.strip()
    rest_text = roh
    flag = ""
    vorzeichen = ""
    teile = roh.split(maxsplit=1)
    if (len(teile) == 2 and len(teile[0]) <= 2 and teile[0] not in VERGLEICHE
            and not any(c.isdigit() for c in teile[0])):
        flag = _flag_token(teile[0])
        rest_text = teile[1]
        # A free-standing minus may be a negative sign; a free-standing plus is the "high" marker (e.g. "+ 35.5").
        vorzeichen = "-" if teile[0] in ("-", "−", "–") else ""
    elif (g := _FLAG_VERKLEBT_RE.match(roh)):
        # OCR drops the space between a printed flag (letter or arrow) and the number ("H11.2", "L18", "↑242").
        flag = _flag_token(g["flag"])
        rest_text = g["rest"]
        # A glued sign ("-2.1", "+1.5") may belong to the number (base excess) or be a flag: never decided here.
        vorzeichen = "-" if g["flag"] in ("-", "−", "–") else "+" if g["flag"] == "+" else ""
    m = _ZAHL_RE.match(rest_text)
    if not m or not any(c.isdigit() for c in m["zahl"]):
        return Wert("", None, "", flag, rest_text, None, roh, vorzeichen_unklar=vorzeichen)
    vgl = _VGL_NORM.get(m["vgl"] or "", m["vgl"] or "")
    zahl_roh = m["zahl"].replace(",", ".")
    if any(c in zahl_roh for c in "OoIlS"):
        return Wert(vgl, None, zahl_roh, flag, m["rest"].strip(), zahl_roh.translate(_VERWECHSLUNG), roh, vorzeichen_unklar=vorzeichen)
    try:
        zahl = float(zahl_roh)
    except ValueError:
        return Wert(vgl, None, zahl_roh, flag, m["rest"].strip(), None, roh, vorzeichen_unklar=vorzeichen)
    rest = m["rest"].strip()
    if not flag and rest in _MARKIERUNG_HINTEN:
        # Marker printed behind the number ("12 H") without a marker column: same as in front, never a unit.
        flag, rest = _flag_token(rest), ""
    return Wert(vgl, zahl, zahl_roh, flag, rest, None, roh, vorzeichen_unklar=vorzeichen)


_BEREICH_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[-–—]\s*(\d+(?:\.\d+)?)\s*$")
_GRENZE_RE = re.compile(r"^\s*(<=|>=|<|>|≤|≥)\s*(\d+(?:\.\d+)?)\s*$")


def parse_referenz(text: str) -> tuple[float | None, float | None] | None:
    t = text.replace(",", ".")
    m = _BEREICH_RE.match(t)
    if m:
        return float(m[1]), float(m[2])
    m = _GRENZE_RE.match(t)
    if m:
        grenze = float(m[2])
        return (None, grenze) if m[1] in ("<", "<=", "≤") else (grenze, None)
    return None


def flag_berechnen(wert: Wert, referenz: tuple[float | None, float | None] | None) -> str | None:
    if wert.zahl is None or wert.vergleich or referenz is None:
        return None
    lo, hi = referenz
    if hi is not None and wert.zahl > hi:
        return "H"
    if lo is not None and wert.zahl < lo:
        return "L"
    return ""


_DATUM_DE = re.compile(r"(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*(\d{4}|\d{2})(?!\d)")
_DATUM_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")

# The one date pattern of the app (German TT.MM.JJ[JJ] and ISO JJJJ-M-T, month/day without leading zero allowed).
# Group 1 is the whole date. Pattern only: use ist_datum() to also check that it is a real calendar date.
DATUM = re.compile(r"(?<!\d)(\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})|\d{4}-\d{1,2}-\d{1,2})(?!\d)")


def ist_datum(text: str) -> bool:
    return parse_datum(text) is not None


def parse_datum(text: str) -> date | None:
    m = _DATUM_ISO.search(text)
    if m:
        jahr, monat, tag = int(m[1]), int(m[2]), int(m[3])
    else:
        m = _DATUM_DE.search(text)
        if not m:
            return None
        tag, monat, jahr = int(m[1]), int(m[2]), int(m[3])
        if jahr < 100:
            jahr += 2000 if jahr <= date.today().year % 100 else 1900
    try:
        return date(jahr, monat, tag)
    except ValueError:
        return None


def alter(geburtsdatum: date, stichtag: date) -> int:
    return stichtag.year - geburtsdatum.year - ((stichtag.month, stichtag.day) < (geburtsdatum.month, geburtsdatum.day))
