from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING

from rapidfuzz.distance import Levenshtein

from labor_app.db import Kunde
from labor_app.pipeline.boxes import Box, norm
from labor_app.pipeline.funde import (ECHTWERT, EINHEIT, FLAG, FORMAT, OCR_UNSICHER, PLAUSIBEL, REFERENZ,
                                      VOLLSTAENDIGKEIT, ZEICHEN, ZUORDNUNG, Fund)
from labor_app.pipeline.pruefpunkte import (AUSSERHALB_BEREICH, EINHEIT_UNGEWOEHNLICH, NAME_UNVOLLSTAENDIG,
                                          mit_parameter)
from labor_app.pipeline.tabelle import AUSGABE_ROLLEN, Zeile, einheit_von, flag_von, wert_von
from labor_app.pipeline.vorlage import Vorlage
from labor_app.pipeline.werte import einheit_normalisieren, flag_berechnen, parse_datum, parse_referenz

if TYPE_CHECKING:
    from labor_app.parameter import Tabelle

KONF_ZELLE_MIN = 0.85
KONF_PARAMETER_MIN = 0.7

FORMAT_MUSTER = [
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,3})?\b")),
    ("E-Mail", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("Telefon", re.compile(r"(?:\+49|\b0)\d{1,4}[\s/-]?\d{3,}(?:[\s-]?\d+)*")),
    ("Versichertennummer", re.compile(r"\b[A-Z]\d{9}\b")),
    ("PLZ und Ort", re.compile(r"\b\d{5}\s+[A-ZÄÖÜ][a-zäöüß]{2,}")),
    ("Datum", re.compile(r"\b\d{1,2}\s*\.\s*\d{1,2}\s*\.\s*(?:\d{4}|\d{2})\b")),
]
_EINHEIT_IM_TEXT = re.compile(r"(\d+(?:[.,]\d+)?)\s*([^\s\d,;:()]{1,14})")


def _bbox(boxen: list[Box]) -> tuple[int | None, list[float] | None]:
    if not boxen:
        return None, None
    s = boxen[0].seite
    bs = [b for b in boxen if b.seite == s]
    return s, [min(b.x0 for b in bs), min(b.y0 for b in bs), max(b.x1 for b in bs), max(b.y1 for b in bs)]


def _namensteile(kunde: Kunde) -> list[tuple[str, str]]:
    teile = []
    for art, wert in (("Vorname", kunde.vorname), ("Nachname", kunde.nachname)):
        for t in norm(wert).split():
            if len(t) >= 3:
                teile.append((art, t))
    return teile


def _ziffern(z: str) -> str:
    """Ziffernfolge, zwischen deren Ziffern beliebige Leerzeichen stehen duerfen (OCR)."""
    return r"\s*".join(z)


def _alt(*formen: str) -> str:
    return "(?:" + "|".join(_ziffern(f) for f in dict.fromkeys(formen)) + ")"


def _datum_muster(d: date) -> re.Pattern:
    """Geburtsdatum in gaengigen Schreibweisen, nur an Zifferngrenzen (keine Teile laengerer Nummern)."""
    sep = r"\s*[./-]\s*"
    tag, monat = _alt(f"{d.day:02d}", f"{d.day}"), _alt(f"{d.month:02d}", f"{d.month}")
    jahr = _alt(f"{d.year}", f"{d.year % 100:02d}")
    tt, mm = _ziffern(f"{d.day:02d}"), _ziffern(f"{d.month:02d}")
    varianten = [
        tag + sep + monat + sep + jahr,                                   # TT.MM.JJJJ, T.M.JJ, 12/08/1981, 12-08-1981
        _ziffern(f"{d.year}") + sep + monat + sep + tag,                  # ISO 1981-08-12
        tt + r"\s*" + mm + r"\s*" + jahr,                                 # TTMMJJJJ, TTMMJJ
    ]
    return re.compile(r"(?<!\d)(?:" + "|".join(varianten) + r")(?!\d)")


def name_im_text(teil: str, text: str) -> bool:
    """Is the (normalised) name part in the text: as a word, with one OCR slip (parts of 5+ letters), or torn in two by
    the text layer ("T om", "Muster mann")? The single test for releases and for wizard anchors."""
    woerter = norm(text).split()
    if any(w == teil or (len(teil) >= 5 and Levenshtein.distance(w, teil) <= 1) for w in woerter):
        return True
    return any(a + b == teil for a, b in zip(woerter, woerter[1:]))


ECHTWERT_ARTEN = ("Vorname", "Nachname", "Geburtsdatum")  # kinds `echtwerte_im_text` reports


def echtwerte_im_text(text: str, kunde: Kunde) -> list[str]:
    treffer: list[str] = []
    text = text.replace(kunde.kunden_id, " ")  # own id is never a finding
    for art, teil in _namensteile(kunde):
        if name_im_text(teil, text):
            if art not in treffer:
                treffer.append(art)
    nachname_kompakt = norm(kunde.nachname).replace(" ", "")
    if (len(nachname_kompakt) >= 5 and "Nachname" not in treffer
            and nachname_kompakt in norm(text).replace(" ", "")):
        treffer.append("Nachname")
    if _datum_muster(kunde.geburtsdatum).search(text):
        treffer.append("Geburtsdatum")
    return treffer


def _aktive(zeilen: list[Zeile]):
    return [(i, z) for i, z in enumerate(zeilen) if not z.entfernt]


def echtwerte(zeilen: list[Zeile], kunde: Kunde) -> list[Fund]:
    funde = []
    for i, z in _aktive(zeilen):
        for rolle, zelle in z.zellen.items():
            for art in echtwerte_im_text(zelle.text, kunde):
                seite, bbox = _bbox(zelle.boxen)
                funde.append(Fund(ECHTWERT, f"{art} der Kundin/des Kunden in '{zelle.text}'. Die Zeile darf so nicht an Claude - "
                                  f"aendere den Text oder lasse die Zeile bzw. den Hinweis weg.", zeile=i, rolle=rolle,
                                  seite=seite, bbox=bbox, hart=True))
    return funde


def format_erkenner(zeilen: list[Zeile]) -> list[Fund]:
    """Sucht persoenliche Angaben in jeder Ausgabezelle (nicht nur im Parameter): eine Telefonnummer kann z.B. auch
    in der Referenzspalte landen. Ein Datum ist nur in der Vorwert-Spalte normal ("9.2/25.04.24")."""
    funde = []
    for i, z in _aktive(zeilen):
        rollen = ("text",) if z.art == "text" else (*AUSGABE_ROLLEN, "kommentar")
        for rolle in rollen:
            zelle = z.zellen.get(rolle)
            if zelle is None:
                continue
            for name, muster in FORMAT_MUSTER:
                if name == "Datum" and rolle == "vorwert":
                    continue
                if muster.search(zelle.text):
                    seite, bbox = _bbox(zelle.boxen)
                    funde.append(Fund(FORMAT, f"Hier steht moeglicherweise eine persoenliche Angabe ({name}): '{zelle.text}'. "
                                      f"Ist sie das, korrigiere oder lasse sie weg - sonst klicke 'Passt so'.", zeile=i,
                                      rolle=rolle, seite=seite, bbox=bbox))
                    break
    return funde


def zuordnung(geburtsdatum_text: str | None, kunde: Kunde) -> list[Fund]:
    if not geburtsdatum_text:
        return []
    d = parse_datum(geburtsdatum_text)
    if d is None:
        return [Fund(ZUORDNUNG, "Das Geburtsdatum im Bericht ist nicht lesbar. Pruefe, ob der richtige Kunde gewaehlt ist, und klicke dann 'Passt so'.")]
    if d != kunde.geburtsdatum:
        return [Fund(ZUORDNUNG, f"Geburtsdatum im Bericht ({d:%d.%m.%Y}) passt nicht zu {kunde.kunden_id} "
                                f"- falscher Kunde gewaehlt? Pruefe den Kunden, bevor du weitermachst.")]
    return []


def zuordnung_regel(geburtsdatum_text: str | None, kunde: Kunde) -> str | None:
    """Rule of the assignment check without any value: "unlesbar" (text not a date), "abweichung" (other birth
    date) or None (no text, or the birth date matches). Same reading as `zuordnung`."""
    if not geburtsdatum_text:
        return None
    d = parse_datum(geburtsdatum_text)
    if d is None:
        return "unlesbar"
    return "abweichung" if d != kunde.geburtsdatum else None


def vollstaendigkeit(aussen: list[Box], ausgeschlossen: list[Box] | None = None,
                     bekannt: list[str] | None = None) -> list[Fund]:
    """Boxes the template deliberately excludes stay in `aussen` for tracing, but are never a missing value."""
    funde = []
    skip = set(ausgeschlossen or ())
    for b in aussen:
        if b in skip:
            continue
        if any(einheit_normalisieren(m[2], bekannt) not in (None, "") for m in _EINHEIT_IM_TEXT.finditer(b.text)):
            funde.append(Fund(VOLLSTAENDIGKEIT, f"Hier steht moeglicherweise ein Messwert, der in keinem Bereich liegt: '{b.text}'. "
                              f"Gehoert er zu den Ergebnissen, waehle in 'Labor anlernen' den Bereich neu - sonst klicke 'Passt so'.",
                              seite=b.seite, bbox=[b.x0, b.y0, b.x1, b.y1], regel=AUSSERHALB_BEREICH))
    return funde


def plausibilitaet(zeilen: list[Zeile], vorlage: Vorlage | None = None, bekannt: list[str] | None = None,
                   tabelle: Tabelle | None = None) -> list[Fund]:
    """`vorlage`: its unit memory (`einheiten`, `ohne_einheit`) quiets or pre-fills the unit check points.
    `bekannt`: the units the app knows (built-in plus own); None: built-in only.
    `tabelle`: the parameter table; its units count as known, and it adds the soft checks "unit unusual for this
    parameter" and "value implausible". None: behaviour without the table."""
    if tabelle is not None:
        bekannt = [*(bekannt or []), *tabelle.bekannte_einheiten()]
    einheiten = vorlage.einheiten if vorlage else {}
    ohne_einheit = set(vorlage.ohne_einheit) if vorlage else set()
    ergebnisse = [(i, z) for i, z in _aktive(zeilen) if z.art == "ergebnis"]
    labor_markiert = any(flag_von(z) in ("H", "L") for _, z in ergebnisse)
    funde = []
    for i, z in ergebnisse:
        name = z.zellen["parameter"].text or "(ohne Name)"
        name_roh = z.zellen["parameter"].text.strip()
        eintrag = tabelle.finden(name_roh) if tabelle is not None else None

        def fund(art, meldung, rolle, vorschlag=None):
            seite, bbox = _bbox(z.zellen[rolle].boxen) if z.zellen[rolle].boxen else _bbox(
                [bx for c in z.zellen.values() for bx in c.boxen])
            funde.append(Fund(art, meldung, zeile=i, rolle=rolle, seite=seite, bbox=bbox, vorschlag=vorschlag))

        if not z.zellen["parameter"].text.strip():
            fund(VOLLSTAENDIGKEIT, f"Zum Wert '{z.zellen['wert'].text}' fehlt der Parameter-Name. Trage ihn ein oder lasse die Zeile weg.", "parameter")
        unsicher: set[str] = set()
        for rolle in AUSGABE_ROLLEN:
            c = z.zellen[rolle]
            grenze = KONF_PARAMETER_MIN if rolle == "parameter" else KONF_ZELLE_MIN
            if c.boxen and c.konfidenz < grenze:
                unsicher.add(rolle)
                fund(OCR_UNSICHER, f"{name}: '{c.text}' wurde nur unsicher gelesen ({c.konfidenz:.0%}). Vergleiche mit dem Original, korrigiere den Text oder klicke 'Passt so'.", rolle)
        w = wert_von(z)
        if w.vorzeichen_unklar == "-" and w.zahl is not None:
            fund(ZEICHEN, f"{name}: Minus vor dem Wert '{z.zellen['wert'].text}' - geht so mit Minus an Claude. "
                          f"Ist das Minus die Markierung 'niedrig', bitte zu 'L {w.zahl_text}' korrigieren.", "wert")
        elif w.vorzeichen_unklar == "+" and w.zahl is not None:
            fund(ZEICHEN, f"{name}: Plus vor dem Wert '{z.zellen['wert'].text}' - geht so an Claude. "
                          f"Ist das Plus die Markierung 'hoch', bitte zu 'H {w.zahl_text}' korrigieren.", "wert")
        if w.verdacht:
            fund(ZEICHEN, f"{name}: Der Wert '{w.zahl_text}' enthaelt Buchstaben. Meinst du {w.verdacht}? Dann klicke 'Korrigieren', sonst trage den richtigen Wert ein.", "wert", w.verdacht)
        elif w.zahl_text and w.zahl is None and "wert" not in unsicher:
            # Looks like a number but is none (e.g. a date "27.03.2025" in the value column).
            fund(ZEICHEN, f"{name}: Der Wert '{z.zellen['wert'].text}' ist keine lesbare Zahl. Steht im Bericht doch eine Zahl, trage sie ein - sonst klicke 'Passt so'.", "wert")
        e = einheit_von(z)
        e_rolle = "einheit" if z.zellen["einheit"].text else "wert"
        # One check point per cell: an uncertain cell is already shown to the user.
        if e and einheit_normalisieren(e, bekannt) is None and e_rolle not in unsicher:
            fund(EINHEIT, f"{name}: Die Einheit '{e}' kennt die App nicht. Trage die richtige Einheit ein oder klicke 'Passt so', wenn sie stimmt.", e_rolle)
        # Every numeric result needs a unit (unit column or unit inside the value cell); unitless ones (pH, INR,
        # ratios) are confirmed by hand. No exemption when the whole report lacks units - that case matters most.
        # Exception: the lab's template says this parameter has no unit; a remembered unit is only proposed (the
        # cell stays empty until the user corrects).
        elif not e and w.zahl is not None and z.zellen["parameter"].text.strip() not in ohne_einheit:
            # Lab memory first; the table only when it knows exactly one usual unit.
            vorschlag = einheiten.get(name_roh)
            if vorschlag is None and eintrag is not None and len(eintrag.einheiten) == 1:
                vorschlag = eintrag.einheiten[0]
            fund(EINHEIT, f"{name}: Einheit fehlt - trage sie ein oder bestaetige mit 'Passt so', wenn der Wert keine Einheit hat.", "einheit",
                 vorschlag)
        elif e and eintrag is not None and e_rolle not in unsicher:
            kanon = einheit_normalisieren(e, bekannt)
            ueblich = {einheit_normalisieren(u, bekannt) for u in eintrag.einheiten}
            if kanon not in ueblich:
                seite, bbox = _bbox(z.zellen[e_rolle].boxen) if z.zellen[e_rolle].boxen else _bbox(
                    [bx for c in z.zellen.values() for bx in c.boxen])
                funde.append(Fund(EINHEIT, f"{name}: Die Einheit '{e}' ist fuer diesen Parameter ungewoehnlich. Pruefe sie im "
                                           f"Original oder klicke 'Passt so', wenn sie stimmt.", zeile=i, rolle=e_rolle,
                                  seite=seite, bbox=bbox, regel=mit_parameter(mit_parameter(EINHEIT_UNGEWOEHNLICH, eintrag.id), "".join(e.lower().split()))))
            elif eintrag.plausibel is not None and w.zahl is not None and "wert" not in unsicher:
                lo, hi = eintrag.plausibel
                standard = w.zahl if kanon == eintrag.standard else None
                if standard is None:
                    umgerechnet = tabelle.umrechnen(eintrag, w.zahl, kanon)
                    standard = umgerechnet[0] if umgerechnet else None
                if standard is not None and not lo <= standard <= hi:
                    fund(PLAUSIBEL, f"{name}: Der Wert '{z.zellen['wert'].text}' {e} ist unplausibel (in {eintrag.standard} "
                                    f"ausserhalb von {lo:g} bis {hi:g}). Vergleiche mit dem Original, korrigiere den Wert "
                                    f"oder klicke 'Passt so'.", "wert")
        f = flag_von(z)
        if f == "?":
            fund(FLAG, f"{name}: Die Markierung (H/L) ist nicht lesbar. Trage 'H' oder 'L' vor den Wert ein oder lasse das Feld leer, wenn der Wert normal ist.", "flag" if z.zellen["flag"].text else "wert")
        elif labor_markiert and not w.vorzeichen_unklar:
            soll = flag_berechnen(w, parse_referenz(z.zellen["referenz"].text))
            if soll is not None and soll != f:
                fund(FLAG, f"{name}: Markierung '{f or 'keine'}' passt nicht zu {w.zahl_text} "
                           f"(Referenz {z.zellen['referenz'].text}). Pruefe Wert und Markierung im Original und korrigiere, was nicht stimmt - sonst klicke 'Passt so'.", "wert")
    return funde


def _praefixe(name: str) -> list[str]:
    """Word-boundary prefixes of a raw name (without the full name itself)."""
    return [name[:m.start()].strip() for m in re.finditer(r"\s+", name.strip()) if name[:m.start()].strip()]


def name_unvollstaendig(zeilen: list[Zeile], bekannte: list[str]) -> list[Fund]:
    """Soft check point where a parameter name looks cut off at the start: it is the end of a known name that lacks
    1-3 leading characters. Known: `bekannte` plus the word prefixes of the other parameter names of this report."""
    ergebnisse = [(i, z) for i, z in _aktive(zeilen) if z.art == "ergebnis"]
    namen = [z.zellen["parameter"].text.strip() for _, z in ergebnisse]
    bekannt: dict[str, str] = {}  # norm -> raw spelling (first wins)
    for n in [*bekannte, *namen]:
        bekannt.setdefault(norm(n), n)
    for n in namen:
        for p in _praefixe(n):
            bekannt.setdefault(norm(p), p)
    # A name is known if the table/template knows it, another row prefixes it, or it occurs more than once.
    eigene = [norm(n) for n in namen]
    fremd = {norm(n) for n in bekannte} | {norm(p) for n in namen for p in _praefixe(n)}
    funde = []
    for (i, z), name in zip(ergebnisse, namen):
        n = norm(name)
        if len(n) < 5 or n in fremd or eigene.count(n) > 1:
            continue
        for k, roh in bekannt.items():
            if 1 <= len(k) - len(n) <= 3 and k.endswith(n):
                zelle = z.zellen["parameter"]
                seite, bbox = _bbox(zelle.boxen)
                schluessel = n.replace(" ", "_")
                funde.append(Fund(PLAUSIBEL, f"{name}: Der Name ist vielleicht abgeschnitten (bekannt: '{roh}'). Vergleiche "
                                             f"mit dem Original oder klicke 'Passt so', wenn er stimmt.",
                                  zeile=i, rolle="parameter", seite=seite, bbox=bbox, vorschlag=roh,
                                  regel=mit_parameter(NAME_UNVOLLSTAENDIG, schluessel)))
                break
    return funde


def _norm_referenz(text: str) -> str:
    return re.sub(r"\s+", "", text).replace(",", ".")


def referenz_funde(zeilen: list[Zeile], vorlage: Vorlage) -> list[Fund]:
    """Soft check point where a row's reference range differs from the one remembered for this lab (compared after
    removing blanks and unifying comma/point). Parameters that occur more than once are skipped: no clear reference."""
    if not vorlage.referenzen:
        return []
    ergebnisse = [(i, z) for i, z in _aktive(zeilen) if z.art == "ergebnis"]
    anzahl: dict[str, int] = {}
    for _, z in ergebnisse:
        n = z.zellen["parameter"].text.strip()
        anzahl[n] = anzahl.get(n, 0) + 1
    funde = []
    for i, z in ergebnisse:
        n = z.zellen["parameter"].text.strip()
        bisher = vorlage.referenzen.get(n)
        zelle = z.zellen["referenz"]
        if not bisher or anzahl[n] != 1 or not zelle.text.strip():
            continue
        if _norm_referenz(zelle.text) != _norm_referenz(bisher):
            seite, bbox = _bbox(zelle.boxen)
            funde.append(Fund(REFERENZ, f"{n}: Referenzbereich anders als bisher bei diesem Labor (bisher: {bisher}). "
                                        f"Vergleiche mit dem Original oder klicke 'Passt so', wenn er stimmt.",
                              zeile=i, rolle="referenz", seite=seite, bbox=bbox))
    return funde


def alle_pruefungen(zeilen: list[Zeile], kunde: Kunde, aussen: list[Box], geburtsdatum_text: str | None,
                    ausgeschlossen: list[Box] | None = None, vorlage: Vorlage | None = None,
                    bekannt: list[str] | None = None, tabelle: Tabelle | None = None) -> list[Fund]:
    funde = (echtwerte(zeilen, kunde) + format_erkenner(zeilen) + zuordnung(geburtsdatum_text, kunde)
             + vollstaendigkeit(aussen, ausgeschlossen, bekannt) + plausibilitaet(zeilen, vorlage, bekannt, tabelle))
    if vorlage is not None:
        funde += referenz_funde(zeilen, vorlage)
    namen: list[str] = []
    if tabelle is not None:
        namen += [n for e in tabelle.eintraege for n in e.namen]
    if vorlage is not None:
        namen += [*vorlage.referenzen, *vorlage.einheiten]
    funde += name_unvollstaendig(zeilen, namen)
    return funde
