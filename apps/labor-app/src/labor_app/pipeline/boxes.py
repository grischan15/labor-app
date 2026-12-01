from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass

from rapidfuzz import fuzz


@dataclass(frozen=True)
class Box:
    """Eine Textzeile (oder ein Zeilensegment) mit Lage als Seitenanteil 0..1."""

    seite: int
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    konfidenz: float = 1.0
    quelle: str = "text"
    farbe: str | None = None  # "rot" | "schwarz" | "andere" | "unklar"; None = unknown (older data, too little ink)

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> Box:
        return Box(**d)


@dataclass
class Seite:
    nr: int
    boxes: list[Box]
    bild: str
    quelle: str

    def to_dict(self) -> dict:
        return {"nr": self.nr, "boxes": [b.to_dict() for b in self.boxes], "bild": self.bild, "quelle": self.quelle}

    @staticmethod
    def from_dict(d: dict) -> Seite:
        return Seite(nr=d["nr"], boxes=[Box.from_dict(b) for b in d["boxes"]], bild=d["bild"], quelle=d["quelle"])


def norm(text: str) -> str:
    """Vergleichsform: klein, Umlaute gefaltet, nur a-z0-9 und einzelne Leerzeichen."""
    t = unicodedata.normalize("NFKC", text).lower()
    t = t.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _wortgrenze(nt: str, n: int) -> bool:
    return n == len(nt) or nt[n] == " "


def beginnt_mit(text: str, anker: str, schwelle: int = 80) -> bool:
    """Beginnt der Text mit dem Anker als ganzem Wort/ganzen Woertern? Unscharf (toleriert OCR-Fehler) bei Ankern
    > 5 Zeichen, bei kurzen Ankern (<= 5 normalisierte Zeichen) exakter normalisierter Praefix. In beiden Faellen muss
    der Praefix an einer Wortgrenze enden: "Untersuchungsauftrag" beginnt nicht mit "Untersuchung"."""
    nt, na = norm(text), norm(anker)
    if not nt or not na:
        return False
    if len(na) <= 5:
        return nt.startswith(na) and _wortgrenze(nt, len(na))
    # OCR kann Zeichen verschmelzen/aufspalten (m -> rn): Praefixe leicht abweichender Laenge pruefen,
    # aber nur solche, die an einer Wortgrenze des Textes enden.
    laengen = [n for n in range(max(1, len(na) - 2), min(len(nt), len(na) + 2) + 1) if _wortgrenze(nt, n)]
    return any(fuzz.ratio(nt[:n], na) >= schwelle for n in laengen)
