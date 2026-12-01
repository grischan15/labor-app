"""Rule keys and groups of check points.

A rule key (`Fund.regel`) names a template check point independently of the report: kind, sub case and the table
index `tN` (index in `vorlage.bereiche`) or a field role. It never holds values, row numbers or message texts, so it
may be stored in a template (`Vorlage.akzeptiert`) and in the browser.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from labor_app.pipeline.funde import EINHEIT, Fund

if TYPE_CHECKING:
    from labor_app.pipeline.tabelle import Zeile

REGEL_MUSTER: re.Pattern = re.compile(
    r"^((bereich|struktur|einheit|name|datum|zuordnung|grafik)\|[a-z_]+(\|[a-z0-9_]+)?"
    r"|einheit\|ungewoehnlich\|[a-z0-9_]+\|[^|\s]+)$")

# Sub cases with a table index: use `mit_tabelle(KONSTANTE, idx)` -> e.g. "bereich|start_fehlt|t0".
START_FEHLT = "bereich|start_fehlt"
ENDE_FEHLT = "bereich|ende_fehlt"
ENDE_IN_ZEILE = "bereich|ende_in_zeile"
START_MEHRDEUTIG = "bereich|start_mehrdeutig"
WERTE_NACH_ENDE = "bereich|werte_nach_ende"
TEXT_AUSSERHALB = "struktur|text_ausserhalb"
IGNORIERTE_SPALTE = "struktur|ignorierte_spalte"
EINHEIT_SAMMEL = "einheit|sammel"
# Third segment is a parameter id of the parameter table (not a table index), fourth the unit (lower case, no
# blanks): use `mit_parameter` twice.
EINHEIT_UNGEWOEHNLICH = "einheit|ungewoehnlich"
# Third segment is the key of the truncated name (norm, blanks as "_"): use `mit_parameter`.
NAME_UNVOLLSTAENDIG = "name|unvollstaendig"
# Sub cases without a table index.
BRIEFKOPF_FEHLT = "bereich|briefkopf_fehlt"
AUSSCHLUSS_FEHLT = "bereich|ausschluss_fehlt"
AUSSCHLUSS_MEHRDEUTIG = "bereich|ausschluss_mehrdeutig"
AUSSERHALB_BEREICH = "struktur|ausserhalb_bereich"
DATUM_PROBENDATUM = "datum|probendatum"
DATUM_BEFUNDDATUM = "datum|befunddatum"
KEIN_GEBURTSDATUM = "zuordnung|kein_geburtsdatum"

GRUPPE_VORLAGE = "vorlage"
GRUPPE_BERICHT = "bericht"

SAMMEL_SCHWELLE = 0.8


def mit_tabelle(regel: str, idx: int) -> str:
    return f"{regel}|t{idx}"


def mit_parameter(regel: str, parameter_id: str) -> str:
    return f"{regel}|{parameter_id}"


def gruppe(f: Fund) -> str:
    """Template check points carry a rule key and are never hard (customer data); everything else is per report."""
    return GRUPPE_VORLAGE if f.regel and not f.hart else GRUPPE_BERICHT


def akzeptierbar(f: Fund) -> bool:
    """Only template check points may be accepted in a template; hard and value check points never."""
    return gruppe(f) == GRUPPE_VORLAGE


def _tabelle_von(regel: str) -> int | None:
    if regel.startswith((EINHEIT_UNGEWOEHNLICH + "|", NAME_UNVOLLSTAENDIG + "|")):
        return None  # a parameter id or name key such as "t3" is no table index
    m = re.search(r"\|t(\d+)$", regel)
    return int(m.group(1)) if m else None


def _einheit_fehlt(f: Fund, zeilen: list[Zeile]) -> bool:
    """A single "unit missing" check point (not an unknown unit): its row has no unit at all."""
    from labor_app.pipeline.tabelle import einheit_von

    if f.art != EINHEIT or f.regel is not None or f.zeile is None or not 0 <= f.zeile < len(zeilen):
        return False
    z = zeilen[f.zeile]
    return z.art == "ergebnis" and not einheit_von(z)


def sammel_einheit(funde: list[Fund], zeilen: list[Zeile], schwelle: float = SAMMEL_SCHWELLE) -> list[Fund]:
    """Per table where the unit is missing in at least `schwelle` of the value rows: one template check point replaces
    the single "unit missing" check points of that table. Unknown units stay single check points."""
    from labor_app.pipeline.tabelle import einheit_von, wert_von

    je_tabelle: dict[int, tuple[int, int]] = {}  # table -> (value rows, rows without unit)
    for z in zeilen:
        if z.entfernt or z.art != "ergebnis" or wert_von(z).zahl is None:
            continue
        n, ohne = je_tabelle.get(z.abschnitt, (0, 0))
        je_tabelle[z.abschnitt] = (n + 1, ohne + (0 if einheit_von(z) else 1))
    sammeln = {t for t, (n, ohne) in je_tabelle.items() if ohne and ohne / n >= schwelle}
    if not sammeln:
        return funde
    ergebnis: list[Fund] = []
    erledigt: set[int] = set()
    for f in funde:
        if not _einheit_fehlt(f, zeilen) or zeilen[f.zeile].abschnitt not in sammeln:
            ergebnis.append(f)
            continue
        t = zeilen[f.zeile].abschnitt
        if t in erledigt:
            continue
        erledigt.add(t)
        n, ohne = je_tabelle[t]
        # Placed where the first single check point was; seite/bbox point at that row.
        ergebnis.append(Fund(EINHEIT, f"In Tabelle {t + 1} fehlt in fast allen Zeilen die Einheit ({ohne} von {n}). "
                                      f"Steht die Einheit im Wert oder hat der Wert keine, klicke 'Passt so, Einheit "
                                      f"steht im Wert'. Sonst lege im Schritt 3 die Einheiten-Spalte fest.",
                             seite=f.seite, bbox=f.bbox, regel=mit_tabelle(EINHEIT_SAMMEL, t)))
    return ergebnis


def akzeptierte_anwenden(funde: list[Fund], zeilen: list[Zeile], akzeptiert: list[str]) -> list[Fund]:
    """Template check points whose rule key the template accepts count as confirmed. An accepted unit collection
    `einheit|sammel|tN` drops every single "unit missing" check point of that table."""
    akz = set(akzeptiert)
    tabellen = {_tabelle_von(r) for r in akz if r.startswith(EINHEIT_SAMMEL + "|")} - {None}
    if tabellen:
        funde = [f for f in funde if not (_einheit_fehlt(f, zeilen) and zeilen[f.zeile].abschnitt in tabellen)]
    for f in funde:
        if akzeptierbar(f) and f.regel in akz:
            f.status = "bestaetigt"
    return funde
