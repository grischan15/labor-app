from __future__ import annotations

import math
from datetime import date
from typing import TYPE_CHECKING

from labor_app.pipeline.abweichung import abweichung
from labor_app.pipeline.tabelle import AUFFAELLIG, Zeile, einheit_von, flag_von, wert_von
from labor_app.pipeline.werte import einheit_normalisieren, parse_referenz

if TYPE_CHECKING:
    from labor_app.parameter import Tabelle

KOPF = ["| Parameter | Wert | Einheit | Referenz | Flag | Abweichung | Umgerechnet | Vorwert | Hinweis |",
        "|---|---|---|---|---|---|---|---|---|"]


def _zelle(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


SPALTEN = ("Parameter", "Wert", "Einheit", "Referenz", "Flag", "Abweichung", "Umgerechnet", "Vorwert", "Hinweis")


def _zahl_text(zahl: float) -> str:
    """Number for the converted column: 3 significant digits, whole numbers from 1000 on, decimal comma. '' if the
    number has no sensible short form (tiny or not finite)."""
    if not math.isfinite(zahl):
        return ""
    s = format(zahl, ".3g")
    if "e" in s:  # exponent form: whole number if large, nothing if tiny
        s = f"{zahl:.0f}" if abs(zahl) >= 1 else ""
    return s.replace(".", ",")


def _umgerechnet(z: Zeile, tabelle: Tabelle | None) -> str:
    """Value in the table's standard unit, derived from the taken-over value only (never text from the report).
    '' for the same unit, no factor, a comparison value (<5), an unclear sign or an unknown parameter."""
    if tabelle is None:
        return ""
    w = wert_von(z)
    if w.zahl is None or w.vergleich or w.vorzeichen_unklar:
        return ""
    eintrag = tabelle.finden(z.zellen["parameter"].text.strip())
    if eintrag is None:
        return ""
    ergebnis = tabelle.umrechnen(eintrag, w.zahl, einheit_von(z))
    if ergebnis is None:
        return ""
    text = _zahl_text(ergebnis[0])
    return f"{text} {ergebnis[1]}" if text else ""


def ergebnis_spalten(z: Zeile, rot_als_markierung: bool = True, tabelle: Tabelle | None = None) -> tuple[str, ...]:
    """One result row as it goes to Claude, in the order of SPALTEN. `tabelle`: the parameter table (fills
    "Umgerechnet"; None: that column stays empty)."""
    w = wert_von(z)
    wert = f"{w.vergleich}{w.zahl_text}" if w.zahl_text else z.zellen["wert"].text
    if w.vorzeichen_unklar and w.zahl_text:
        wert = f"{w.vorzeichen_unklar}{wert}"  # an ambiguous sign stays on the number as printed
    e = einheit_von(z)
    flag = flag_von(z, rot_als_markierung)
    return (z.zellen["parameter"].text, wert, einheit_normalisieren(e) or e, z.zellen["referenz"].text,
            flag if flag in ("H", "L", AUFFAELLIG) else "", abweichung(w, parse_referenz(z.zellen["referenz"].text)),
            _umgerechnet(z, tabelle), z.zellen["vorwert"].text,
            z.zellen["kommentar"].text if "kommentar" in z.zellen else "")


def _bild_text(text: str) -> str:
    """Alt text / file name inside a Markdown image link: no brackets, no line breaks."""
    return " ".join(text.translate(str.maketrans("", "", "[]()")).split())


def rendern(kunden_id: str, labor: str, probendatum: date | None, alter: int | None, geschlecht: str,
            abschnitte: list[str], zeilen: list[Zeile], befunddatum: date | None = None,
            rot_als_markierung: bool = True, grafiken: list[tuple[int, int, str]] | None = None,
            tabelle: Tabelle | None = None) -> str:
    """`grafiken`: (section index, number, file name) per graphic, placed where its section stands in the template.
    `tabelle`: parameter table for the "Umgerechnet" column."""
    out = [
        f"# Laborbericht [{kunden_id}]",
        "",
        f"- Labor: {labor}",
        f"- Probendatum: {probendatum.isoformat() if probendatum else 'unbekannt'}",
        f"- Befunddatum: {befunddatum.isoformat() if befunddatum else 'unbekannt'}",
        f"- Alter bei Probenahme: {alter if alter is not None else 'unbekannt'}",
        f"- Geschlecht: {geschlecht}",
    ]
    aktuell: int | None = None
    in_tabelle = False
    offen = sorted(grafiken or [], key=lambda g: (g[0], g[1]))

    def titel_von(i: int) -> str:
        return abschnitte[i] if i < len(abschnitte) else f"Abschnitt {i + 1}"

    def grafiken_bis(grenze: int | None) -> None:
        nonlocal aktuell, in_tabelle
        while offen and (grenze is None or offen[0][0] < grenze):
            idx, nummer, datei = offen.pop(0)
            if idx != aktuell:
                aktuell = idx
                out.extend(["", f"## {titel_von(idx)}"])
            in_tabelle = False
            out.extend(["", f"![Grafik {nummer}: {_bild_text(titel_von(idx))}]({_bild_text(datei)})"])

    for z in zeilen:
        if z.entfernt:
            continue
        grafiken_bis(z.abschnitt)
        if z.abschnitt != aktuell:
            aktuell = z.abschnitt
            in_tabelle = False
            titel = abschnitte[aktuell] if aktuell < len(abschnitte) else f"Abschnitt {aktuell + 1}"
            out += ["", f"## {titel}", ""]
        if z.art == "ergebnis":
            if not in_tabelle:
                if out[-1] != "":
                    out.append("")
                out += KOPF
                in_tabelle = True
            out.append("| " + " | ".join(_zelle(s) for s in ergebnis_spalten(z, rot_als_markierung, tabelle)) + " |")
        else:
            if in_tabelle:
                out.append("")
                in_tabelle = False
            text = _zelle(z.zellen["text"].text)
            if z.absatz and out[-1] != "":
                out.append("")
            out.append(f"**{text}**" if z.ueberschrift and text else text)
    grafiken_bis(None)
    return "\n".join(out).rstrip() + "\n"
