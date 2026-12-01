"""Risk value of a report (design 2026-11-18 section 6): what the user took on her own judgement.

Only what was confirmed instead of fixed counts. A box over the spot, a corrected customer, a typed sample date are
fixed and count 0. The value is computed on the server from the stored confirmations, never sent by the client;
when a confirmation expires (new reading, other customer, other images) the value drops by itself.

A posten holds kind, rule, page, weight, key, time and place of the confirmation - never a name, a date or read
text (keys are the stable keys of the PDF path, hashes instead of plain values).
"""
from __future__ import annotations

# Weight per confirmed deviation (design 6.1). Key: "<art>" or "<art>|<regel>".
RISIKO_GEWICHT: dict[str, int] = {
    "schwaerz_treffer": 8,           # name / birth date visible, accepted as "kein Kundendatum"
    "schlusspruefung": 8,            # same, found by the final check before writing
    "aus_bestaetigt": 8,             # locked area (name / birth date below) switched off
    "zuordnung|kein_beleg": 8,       # birth date differs and the name is missing
    "zuordnung|abweichung": 5,       # birth date differs, name matches
    "name_fehlt|ohne_datum": 4,      # name missing, no birth date to compare
    "zuordnung|ohne_namensbeleg": 4,  # birth date unreadable / missing and the name is missing
    "name_schreibweise": 3,          # tapped name spelled differently (confirmed while teaching)
    "lesbarkeit": 3,                 # per page, checked by eye only
    "zuordnung|unlesbar": 2,         # birth date unreadable, name matches
    "zuordnung|kein_geburtsdatum": 2,
    "code_verdacht": 2,              # answered "kein_code"
    "name_fehlt": 1,                 # name missing, birth date matches (normally settled automatically)
    "beschriftung_fehlt": 1,         # "Kasten sitzt richtig"
    "rand_nicht_erkannt": 1,         # header/footer not recognised, "hier geprüft"
    "beschriftung_nirgends": 1,      # box "only where X is", X nowhere, checked by eye
    "rand_bestaetigt": 8,            # line "only here" uncovers name / birth date, confirmed
    "befunddatum": 0,                # no data protection risk
    "probendatum": 0,                # typed by hand = fixed
}
HOCH_EINZELN = 8  # one posten with this weight makes the value "hoch" on its own
STUFEN = ("kein", "niedrig", "mittel", "hoch")


def gewicht(art: str, regel: str | None = None) -> int:
    """Weight of kind `art` with rule `regel`; unknown kinds count like a visible customer value (fail closed)."""
    if regel and f"{art}|{regel}" in RISIKO_GEWICHT:
        return RISIKO_GEWICHT[f"{art}|{regel}"]
    return RISIKO_GEWICHT.get(art, HOCH_EINZELN)


def stufe(summe: int, posten: list[dict]) -> str:
    if any(p["gewicht"] >= HOCH_EINZELN for p in posten) or summe >= 8:
        return "hoch"
    if summe >= 4:
        return "mittel"
    if summe >= 1:
        return "niedrig"
    return "kein"


def berechnen(posten: list[dict]) -> dict:
    """{stufe, summe, posten} from the posten (only those with weight > 0 are kept)."""
    zaehlt = [p for p in posten if p["gewicht"] > 0]
    summe = sum(p["gewicht"] for p in zaehlt)
    return {"stufe": stufe(summe, zaehlt), "summe": summe, "posten": zaehlt}


def leer() -> dict:
    return berechnen([])
