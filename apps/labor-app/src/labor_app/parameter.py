"""Parameter table: names, usual units, standard unit, linear conversion factors and a very wide plausibility range.

Shipped table: `vorlagen_text/parameter.json` (read-only, replaced by updates). The user's changes live in
`<tresor>/parameter.json` as a list of own entries plus deletion markers `{"id": ..., "geloescht": true}`.
Overlay: an own entry beats the shipped entry with the same id; a name used by an own entry is taken away from
any shipped entry. Lookup is by `norm()` on the names; no hit or more than one hit -> no statement (fail quiet).

The table never supplies reference ranges for the evaluation: `plausibel` only catches reading errors.
"""
from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import lru_cache
from importlib import resources
from typing import Iterable

from labor_app.config import Pfade
from labor_app.pipeline.boxes import norm
from labor_app.pipeline.werte import einheit_normalisieren

log = logging.getLogger(__name__)

ID_MUSTER = re.compile(r"[a-z0-9_]+")
DATEI = "parameter.json"
# Specimen suffixes a lab may append to a name ("Eisen i.S."); stripped only when the full name finds nothing.
_PROBE_SUFFIX = re.compile(r"\s+(?:i s|i p|im serum|im plasma|i serum|i plasma|serum|plasma|vollblut)$")


class Ungueltig(ValueError):
    """Entry failed validation; `fehler` holds the German messages from validieren()."""

    def __init__(self, fehler: list[str]):
        super().__init__(" ".join(fehler))
        self.fehler = fehler


@dataclass(frozen=True)
class Eintrag:
    id: str
    namen: tuple[str, ...]
    einheiten: tuple[str, ...]
    standard: str
    faktoren: dict[str, float] = field(default_factory=dict)
    plausibel: tuple[float, float] | None = None
    quelle: str = ""
    eigen: bool = False

    def to_dict(self) -> dict:
        return {"id": self.id, "namen": list(self.namen), "einheiten": list(self.einheiten),
                "standard": self.standard, "faktoren": dict(self.faktoren),
                "plausibel": list(self.plausibel) if self.plausibel is not None else None, "quelle": self.quelle}


def _zahl(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _aus_dict(d, eigen: bool) -> Eintrag:
    """Strict reader: raises ValueError on any wrong shape (content rules are checked by validieren)."""
    if not isinstance(d, dict):
        raise ValueError("Eintrag: Objekt erwartet.")
    erlaubt = {"id", "namen", "einheiten", "standard", "faktoren", "plausibel", "quelle"}
    if set(d) - erlaubt or not {"id", "namen", "einheiten", "standard"} <= set(d):
        raise ValueError("Eintrag: falsche Schluessel.")
    texte = lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v)  # noqa: E731
    faktoren = d.get("faktoren", {})
    plausibel = d.get("plausibel")
    if not (isinstance(d["id"], str) and texte(d["namen"]) and texte(d["einheiten"])
            and isinstance(d["standard"], str) and isinstance(d.get("quelle", ""), str)
            and isinstance(faktoren, dict) and all(isinstance(k, str) and _zahl(v) for k, v in faktoren.items())
            and (plausibel is None or (isinstance(plausibel, list) and len(plausibel) == 2
                                       and all(_zahl(x) for x in plausibel)))):
        raise ValueError("Eintrag: Feld mit falschem Typ.")
    return Eintrag(id=d["id"], namen=tuple(d["namen"]), einheiten=tuple(d["einheiten"]), standard=d["standard"],
                   faktoren={k: float(v) for k, v in faktoren.items()},
                   plausibel=(float(plausibel[0]), float(plausibel[1])) if plausibel is not None else None,
                   quelle=d.get("quelle", ""), eigen=eigen)


@dataclass(frozen=True)
class Tabelle:
    eintraege: tuple[Eintrag, ...]

    def finden(self, parametername: str) -> Eintrag | None:
        """Exactly one entry whose name matches (via norm), else None. Retries once without a specimen suffix."""
        gesucht = norm(parametername or "")
        if not gesucht:
            return None
        for kandidat in dict.fromkeys([gesucht, _PROBE_SUFFIX.sub("", gesucht)]):
            treffer = [e for e in self.eintraege if any(norm(n) == kandidat for n in e.namen)]
            if len(treffer) == 1:
                return treffer[0]
            if len(treffer) > 1:
                return None
        return None

    def bekannte_einheiten(self) -> list[str]:
        return list(dict.fromkeys(u for e in self.eintraege for u in e.einheiten))

    def umrechnen(self, e: Eintrag, zahl: float, einheit: str) -> tuple[float, str] | None:
        """Value in the entry's standard unit; None if the unit already is the standard or has no factor."""
        if not _zahl(zahl) or not math.isfinite(zahl):
            return None
        kanon = einheit_normalisieren(einheit or "", [*self.bekannte_einheiten(), *e.einheiten])
        if not kanon or kanon == e.standard:
            return None
        faktor = e.faktoren.get(kanon)
        if faktor is None or not (faktor > 0 and math.isfinite(faktor)):
            return None
        return zahl * faktor, e.standard


def validieren(e: Eintrag, andere: Iterable[Eintrag]) -> list[str]:
    fehler: list[str] = []
    if not ID_MUSTER.fullmatch(e.id or ""):
        fehler.append("Die Kennung ist ungültig. Erlaubt sind nur Kleinbuchstaben, Ziffern und _ "
                      "(zum Beispiel vitamin_d).")
    if not e.namen:
        fehler.append("Trag mindestens einen Namen ein, so wie das Labor den Parameter druckt.")
    elif any(not norm(n) for n in e.namen):
        fehler.append("Ein Name ist leer oder besteht nur aus Zeichen ohne Buchstaben und Ziffern. Lösch ihn oder "
                      "trag den Namen ein.")
    eigene_namen = {norm(n): n for n in e.namen if norm(n)}
    for o in andere:
        if o.id == e.id:
            continue
        for n in o.namen:
            if norm(n) in eigene_namen:
                fehler.append(f"Der Name '{eigene_namen[norm(n)]}' steht schon beim Parameter "
                              f"'{o.namen[0]}'. Ein Name darf nur bei einem Parameter stehen, sonst weiß die App "
                              f"nicht, welcher gemeint ist. Lösch ihn hier oder dort.")
    if not e.einheiten:
        fehler.append("Trag mindestens eine übliche Einheit ein.")
    for u in e.einheiten:
        kanon = einheit_normalisieren(u)
        if not u.strip() or u != u.strip() or " " in u:
            fehler.append(f"Die Einheit '{u}' ist leer oder enthält Leerzeichen. Schreib sie ohne Leerzeichen, "
                          f"zum Beispiel mg/dl.")
        elif kanon and kanon != u:
            fehler.append(f"Die Einheit '{u}' kennt die App als '{kanon}'. Schreib sie so, damit Bericht und "
                          f"Tabelle zusammenpassen.")
    if e.standard not in e.einheiten:
        fehler.append(f"Die Standard-Einheit '{e.standard}' fehlt in der Liste der Einheiten. Trag sie dort ein.")
    for u, f in e.faktoren.items():
        if u not in e.einheiten:
            fehler.append(f"Für '{u}' gibt es einen Faktor, aber die Einheit steht nicht in der Liste der Einheiten. "
                          f"Trag sie ein oder lösch den Faktor.")
        if not _zahl(f) or not math.isfinite(f) or f <= 0:
            fehler.append(f"Der Faktor für '{u}' muss eine Zahl größer als 0 sein. Die App rechnet nur mit festen "
                          f"Multiplikatoren; gibt es keinen, lass den Faktor leer.")
        elif u == e.standard and f != 1:
            fehler.append("Die Standard-Einheit braucht keinen Faktor (er wäre immer 1). Lösch ihn.")
    if e.plausibel is not None:
        lo, hi = e.plausibel
        if not (_zahl(lo) and _zahl(hi) and math.isfinite(lo) and math.isfinite(hi) and lo < hi):
            fehler.append("Der Plausibilitätsbereich ist ungültig: Die untere Grenze muss kleiner als die obere sein.")
    return fehler


@lru_cache(maxsize=1)
def _mitgeliefert_roh() -> tuple[Eintrag, ...]:
    text = (resources.files("labor_app") / "vorlagen_text" / DATEI).read_text(encoding="utf-8")
    return tuple(_aus_dict(d, eigen=False) for d in json.loads(text))


def mitgeliefert() -> list[Eintrag]:
    return list(_mitgeliefert_roh())


def _datei(pfade: Pfade):
    return pfade.tresor / DATEI


def _eigene_roh(pfade: Pfade) -> list[dict]:
    """Raw own list; raises ValueError/OSError if the file is broken. Missing file -> []."""
    pfad = _datei(pfade)
    if not pfad.exists():
        return []
    roh = json.loads(pfad.read_text(encoding="utf-8"))
    if not isinstance(roh, list) or not all(isinstance(x, dict) for x in roh):
        raise ValueError("parameter.json: Liste von Objekten erwartet.")
    for x in roh:
        if x.get("geloescht") is True:
            if set(x) != {"id", "geloescht"} or not isinstance(x["id"], str):
                raise ValueError("parameter.json: Loeschmarkierung mit falscher Form.")
        else:
            _aus_dict(x, eigen=True)
    return roh


def _ueberlagern(shipped: list[Eintrag], roh: list[dict]) -> Tabelle:
    eigene: dict[str, Eintrag] = {}
    geloescht: set[str] = set()
    for x in roh:
        if x.get("geloescht") is True:
            geloescht.add(x["id"])
        else:
            e = _aus_dict(x, eigen=True)
            eigene[e.id] = e  # last one wins
    # Own entries among themselves: a later one that clashes with an accepted one is skipped.
    angenommen: list[Eintrag] = []
    for e in eigene.values():
        fehler = validieren(e, angenommen)
        if fehler:
            log.warning("Eigener Parameter %s uebersprungen: %s", e.id, " ".join(fehler))
            continue
        angenommen.append(e)
    eigene = {e.id: e for e in angenommen}
    eigene_namen = {norm(n) for e in angenommen for n in e.namen}
    ergebnis: list[Eintrag] = []
    for s in shipped:
        if s.id in eigene:
            ergebnis.append(eigene.pop(s.id))
            continue
        if s.id in geloescht:
            continue
        namen = tuple(n for n in s.namen if norm(n) not in eigene_namen)
        if not namen:
            continue  # every name went to own entries: nothing left to find it by
        ergebnis.append(s if namen == s.namen else replace(s, namen=namen))
    ergebnis.extend(eigene.values())  # own entries without a shipped twin (also after an update removed it)
    return Tabelle(tuple(ergebnis))


def laden(pfade: Pfade) -> Tabelle:
    shipped = mitgeliefert()
    try:
        roh = _eigene_roh(pfade)
    except (OSError, ValueError) as e:  # JSONDecodeError/UnicodeDecodeError are ValueError
        log.warning("Eigene Parameter-Tabelle nicht lesbar, nur die mitgelieferte gilt: %s", e)
        return Tabelle(tuple(shipped))
    return _ueberlagern(shipped, roh)


def _roh_fuer_aenderung(pfade: Pfade) -> list[dict]:
    """Own list for a change. A broken file is moved aside (never lost) and the change starts from an empty list."""
    try:
        return _eigene_roh(pfade)
    except (OSError, ValueError) as e:
        pfad = _datei(pfade)
        ziel = pfad.with_name(f"{pfad.name}.kaputt-{datetime.now():%Y%m%d-%H%M%S-%f}")
        try:
            pfad.replace(ziel)
        except OSError:
            raise ValueError("Deine Änderungen an der Parameter-Tabelle lassen sich nicht lesen und nicht "
                             "beiseitelegen. Schließ andere Programme, die die Datei offen haben, und versuch es "
                             "noch einmal.") from e
        log.warning("Eigene Parameter-Tabelle kaputt, beiseitegelegt als %s: %s", ziel.name, e)
        return []


def _schreiben(pfade: Pfade, roh: list[dict]) -> None:
    pfad = _datei(pfade)
    pfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = pfad.with_name(pfad.name + ".tmp")
    tmp.write_text(json.dumps(roh, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(pfad)


def eintrag_speichern(pfade: Pfade, e: Eintrag) -> None:
    """Store an own entry (replaces an own entry or deletion marker with the same id). Raises Ungueltig."""
    andere = [o for o in laden(pfade).eintraege if o.id != e.id]
    fehler = validieren(e, andere)
    if fehler:
        raise Ungueltig(fehler)
    roh = [x for x in _roh_fuer_aenderung(pfade) if x.get("id") != e.id]
    roh.append(e.to_dict())
    _schreiben(pfade, roh)


def eintrag_loeschen(pfade: Pfade, id: str) -> None:
    """Hide an entry: a shipped id gets a deletion marker, an own-only entry is simply removed."""
    shipped_ids = {s.id for s in mitgeliefert()}
    roh = _roh_fuer_aenderung(pfade)
    vorhanden = any(x.get("id") == id for x in roh)
    if id not in shipped_ids and not vorhanden:
        raise ValueError("Diesen Parameter gibt es nicht (mehr). Lade die Seite neu.")
    roh = [x for x in roh if x.get("id") != id]
    if id in shipped_ids:
        roh.append({"id": id, "geloescht": True})
    _schreiben(pfade, roh)


def zuruecksetzen(pfade: Pfade, id: str) -> None:
    """Remove the own entry or deletion marker for this id: the shipped entry (if any) applies again."""
    roh = _roh_fuer_aenderung(pfade)
    neu = [x for x in roh if x.get("id") != id]
    if neu != roh:
        _schreiben(pfade, neu)
