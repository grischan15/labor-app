"""Translate the wizard's page layout (Einteilung) into a text-anchored template and back.

The user labels pages/strips and draws lines; the template stays anchored on texts so that it also fits the next report
with a different page count. Hard rule: no anchor (section start/end, header label, field label, lab name) is ever
patient data -- every candidate goes through `vorschlag.anker_ok`. Hints and errors are in wizard language (no
"Anker", "Bereich", "Signatur", "Box", "Rolle") and name the wizard step that can fix them.
"""
from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING

from labor_app.pipeline import grafik, tabelle, vorschlag
from labor_app.pipeline.boxes import Box, Seite, beginnt_mit, norm
from labor_app.pipeline.markdown import ergebnis_spalten
from labor_app.pipeline.pruefpunkte import REGEL_MUSTER
from labor_app.pipeline.pruefung import name_im_text
from labor_app.pipeline.rahmen import _ergebniszeile, _kurz
from labor_app.pipeline.tabelle import extrahieren, reihen_bilden
from labor_app.pipeline.vorlage import (Bereich, Feld, Kopfzone, Spalte, Vorlage, feld_finden, kopf_je_seite,
                                        senkrechter_nachbar)
from labor_app.pipeline.werte import parse_datum

if TYPE_CHECKING:
    from labor_app.parameter import Tabelle

ETIKETTEN = ("briefkopf", "tabellen", "text", "grafik", "weg")
TYP = {"tabellen": "tabelle", "text": "text"}
FELD_ROLLEN = ("probendatum", "geburtsdatum", "befunddatum")
FELD_NAMEN = {"probendatum": "Probendatum", "geburtsdatum": "Geburtsdatum", "befunddatum": "Befunddatum"}
VOLL_LINKS = 0.02   # a section starting right of this (or ending left of 1 - this) was narrowed in the editor
FELD_NAEHE = 0.03   # a tap this close to a box still means that box
RUNDEN = 4
TEXT_TITEL = "Erklaertext"
BILD_TITEL = "Grafik"
FELD_ANKER_MIN = 3   # date labels are short ("geb.:"); the date itself never passes anker_ok

KEINE_KOPF_BESCHRIFTUNG = "Die App findet hier keine feste Beschriftung. Die Linie gilt fuer alle Seiten."
PERSOENLICH = ("Unter der Linie steht noch etwas Persoenliches (Seite {seite}). Zieh die Linie unter den Namen der "
               "Person - sonst geht es an Claude.")


class EinteilungUngueltig(ValueError):
    """The layout does not give a valid template. `fehler`: [{"schritt": 1..5, "text": ...}] in wizard language."""

    def __init__(self, fehler: list[dict]):
        self.fehler = fehler
        super().__init__(" ".join(f["text"] for f in fehler))


def _hinweis(schritt: int, text: str, seite: int | None = None, bbox: list[float] | None = None,
             regel: str | None = None) -> dict:
    """Wizard hint; `seite` (0-based), `bbox` and `regel` only where known (never values, see pruefpunkte)."""
    h: dict = {"schritt": schritt, "text": text}
    if seite is not None:
        h["seite"] = seite
    if bbox is not None:
        h["bbox"] = bbox
    if regel is not None:
        h["regel"] = regel
    return h


def _ort(b: Box) -> dict:
    return {"seite": b.seite, "bbox": [round(b.x0, RUNDEN), round(b.y0, RUNDEN), round(b.x1, RUNDEN),
                                       round(b.y1, RUNDEN)]}


def _akzeptiert(einteilung: dict, basis: Vorlage | None) -> list[str]:
    """Accepted rule keys of the layout (only well-formed keys, no duplicates); without the entry the template being
    changed keeps its own."""
    roh = einteilung.get("akzeptiert")
    if roh is None:
        return list(basis.akzeptiert) if basis else []
    if not isinstance(roh, list):
        return []
    aus: list[str] = []
    for r in roh:
        if isinstance(r, str) and REGEL_MUSTER.fullmatch(r) and r not in aus:
            aus.append(r)
    return aus


def _rot(einteilung: dict, basis: Vorlage | None) -> bool:
    """Red printed values count as "auffaellig": the layout's switch, else the template being changed, else on."""
    if "rot_als_markierung" in einteilung and einteilung["rot_als_markierung"] is not None:
        return bool(einteilung["rot_als_markierung"])
    return basis.rot_als_markierung if basis else True


def _eindeutig(liste: list[dict]) -> list[dict]:
    aus: list[dict] = []
    for h in liste:
        if h not in aus:
            aus.append(h)
    return aus


def abschnitte(einteilung: dict) -> list[dict]:
    """Maximal runs of consecutive strips with the same label and no `neu`, in document order.
    -> [{"etikett", "streifen": [...], "tabelle": index into einteilung["tabellen"] or None,
         "text": index into einteilung["texte"] or None}]"""
    streifen = einteilung.get("streifen") or []
    for s in streifen:
        if s.get("etikett") not in ETIKETTEN:
            raise EinteilungUngueltig([_hinweis(1, "Eine Seite hat ein unbekanntes Etikett. Tippe auf das Etikett und "
                                                   "waehle eines aus der Liste.")])
    aus: list[dict] = []
    tabellen = texte = 0
    for s in sorted(streifen, key=lambda x: (x["seite"], x["y_von"])):
        if aus and aus[-1]["etikett"] == s["etikett"] and not s.get("neu"):
            aus[-1]["streifen"].append(s)
            continue
        nr = text = None
        if s["etikett"] == "tabellen":
            nr, tabellen = tabellen, tabellen + 1
        elif s["etikett"] == "text":
            text, texte = texte, texte + 1
        aus.append({"etikett": s["etikett"], "streifen": [s], "tabelle": nr, "text": text})
    return aus


def _im_streifen(b: Box, s: dict) -> bool:
    return b.seite == s["seite"] and s["y_von"] <= b.yc and (b.yc < s["y_bis"] or s["y_bis"] >= 1.0)


def _persoenlich(text: str, verboten: list[str]) -> bool:
    """Patient data in the text: a forbidden value as words, or a name part with the release check's tolerance."""
    wortfolge = f" {norm(text)} "
    if any(len(norm(v)) >= 2 and f" {norm(v)} " in wortfolge for v in verboten):
        return True
    return any(len(t) >= 3 and name_im_text(t, text) for v in verboten for t in norm(v).split())


def _beschriftungsform(b: Box) -> bool:
    return ":" in b.text or vorschlag._kopfbeschriftung(b)


KOPF_NAEHE = 0.08  # same tolerance as kopf_je_seite: a label this far from its taught height still counts
UNTER_LINIE = 0.08  # a label right below the line (e.g. "Endbefund, Seite 3 von 15") may mark the header too


def _erstes_wort(text: str) -> str:
    """Leading letters-only word of a box ("Endbefund,Seite3von15" -> "Endbefund"), '' if it has digits glued on."""
    m = re.match(r"\s*([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß.\-/]*)", text)
    if not m:
        return ""
    wort = m.group(1).rstrip(".-/")
    return wort if beginnt_mit(text, wort) else ""


def _kopf_anker(seite: Seite, linie: float, verboten: list[str], merkmale: list[str],
                andere: list[Seite] | None = None) -> tuple[str, float] | None:
    """Label for a header line, never patient data: the lowest label above the line, else the lab name, else the first
    word of a box near the line. With `andere` (pages of another kind, e.g. follow pages without header) a label that
    also sits there at that height is no use: it would cut those pages too."""
    andere = andere or []

    def eindeutig(text: str, y: float) -> bool:
        return not any(beginnt_mit(b.text, text) and abs(b.y0 - y) <= KOPF_NAEHE for s in andere for b in s.boxes)

    oben = [b for b in seite.boxes if b.yc < linie]
    form = [b for b in oben if _beschriftungsform(b) and vorschlag.anker_ok(_kurz(b.text), verboten)
            and eindeutig(_kurz(b.text), b.y0)]
    if form:
        b = max(form, key=lambda x: (x.y0, -x.x0))
        return _kurz(b.text), round(b.y0, RUNDEN)
    for m in merkmale:
        if not vorschlag.anker_ok(m, verboten):
            continue
        treffer = [b for b in oben if beginnt_mit(b.text, m) and eindeutig(m, b.y0)]
        if treffer:
            return m, round(max(treffer, key=lambda x: x.y0).y0, RUNDEN)
    # Labels glued to their values ("Barcode12345678") give nothing above; take a plain first word near the line.
    nah = sorted((b for b in seite.boxes if b.yc < linie + UNTER_LINIE), key=lambda b: abs(b.yc - linie))
    for b in nah:
        wort = _erstes_wort(b.text)
        if wort and vorschlag.anker_ok(wort, verboten) and eindeutig(wort, b.y0):
            return wort, round(b.y0, RUNDEN)
    return None


def _linie(wert) -> float | None:
    if isinstance(wert, (int, float)) and not isinstance(wert, bool) and 0 < wert <= 1:
        return round(float(wert), RUNDEN)
    return None


def _kopf(seiten: list[Seite], einteilung: dict, verboten: list[str]) -> tuple[list[Kopfzone], float, list[dict]]:
    kopf = einteilung.get("kopf") or {}
    ohne = kopf.get("folge_ohne_kopf") or []
    merkmale = [m for m in einteilung.get("erkennungsmerkmal") or [] if isinstance(m, str) and m.strip()]
    erste, folge = _linie(kopf.get("erste")), _linie(kopf.get("folge"))
    zonen: list[Kopfzone] = []
    hinweise: list[dict] = []
    seitenkopf = folge if folge is not None and not ohne else 0.0
    beispiele = []
    if erste is not None and seiten:
        beispiele.append(("erste", erste, seiten[0]))
    if folge is not None and len(seiten) > 1:
        mit_kopf = [s for s in seiten[1:] if s.nr not in ohne]
        beispiele.append(("folge", folge, (mit_kopf or seiten[1:])[0]))
    for art, linie, seite in beispiele:
        # The follow label must not fire on follow pages without header (the first-page zone only ever applies to
        # page 1, so its label needs no such check).
        andere = [] if art == "erste" else [s for s in seiten if s.nr in ohne]
        anker = _kopf_anker(seite, linie, verboten, merkmale, andere)
        if anker is None:
            seitenkopf = max(seitenkopf, linie)
            hinweise.append(_hinweis(2, KEINE_KOPF_BESCHRIFTUNG))
        else:
            zonen.append(Kopfzone(anker[0], anker[1], linie, art))
    return zonen, seitenkopf, hinweise


def _spalten(t: dict | None, nr: int) -> list[Spalte]:
    grenzen = (t or {}).get("grenzen")
    rollen = (t or {}).get("rollen")
    if (not isinstance(grenzen, list) or not isinstance(rollen, list) or len(grenzen) < 2
            or len(rollen) != len(grenzen) - 1):
        raise EinteilungUngueltig([_hinweis(3, f"Die Spalten der Tabelle {nr} sind unvollstaendig. Setz die Linien "
                                               f"neu.")])
    return [Spalte(r or "ignorieren", round(g0, RUNDEN), round(g1, RUNDEN))
            for r, g0, g1 in zip(rollen, grenzen, grenzen[1:])]


def _bild(t: dict | None) -> bool:
    return isinstance(t, dict) and t.get("typ") == "bild"


def _zahlen(liste) -> bool:
    return all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in liste)


def _bild_rahmen(t: dict, nr: int) -> tuple[float, float]:
    """Horizontal bounds of a graphic area: first and last of its `grenzen`."""
    grenzen = t.get("grenzen")
    if not isinstance(grenzen, list) or len(grenzen) < 2 or not _zahlen(grenzen):
        raise EinteilungUngueltig([_hinweis(3, f"Der Rahmen der Grafik {nr} ist unvollstaendig. Zieh den Rahmen neu "
                                               f"auf.")])
    return round(float(grenzen[0]), RUNDEN), round(float(grenzen[-1]), RUNDEN)


def _bild_abdeckungen(t: dict, nr: int) -> list[list[float]]:
    roh = t.get("abdeckungen") or []
    if not isinstance(roh, list) or any(not isinstance(r, list) or len(r) != 4 or not _zahlen(r) for r in roh):
        raise EinteilungUngueltig([_hinweis(3, f"Eine Abdeckung der Grafik {nr} ist unvollstaendig. Loesche sie mit "
                                               f"dem × und zieh sie neu auf.")])
    return [[round(float(x), RUNDEN) for x in r] for r in roh]


def _trenner(t: dict | None) -> float | None:
    wert = (t or {}).get("spalten_trenner")
    if wert is None:
        return None
    if not isinstance(wert, (int, float)) or isinstance(wert, bool):
        raise EinteilungUngueltig([_hinweis(3, "Die Trennlinie zwischen den zwei Spalten ist ungueltig. Zieh sie "
                                               "neu.")])
    return round(float(wert), RUNDEN)


DATUMS_WORT = re.compile(r"datum|entnahme|abnahme|eingang|probe|geb|befund|bericht|erstell|ausgang|validier",
                         re.IGNORECASE)


def _beschriftung_ok(text: str) -> bool:
    """A label: letters, no digits (so never a date or a number)."""
    return bool(re.search(r"[A-Za-zÄÖÜäöüß]", text)) and not re.search(r"\d", text)


def _feld_anker(seiten: list[Seite], punkt: dict) -> tuple[str, Box | None]:
    """Tapped point -> box under it -> first label candidate (see `_feld_anker_kandidaten`)."""
    kandidaten, box = _feld_anker_kandidaten(seiten, punkt)
    return (kandidaten[0] if kandidaten else ""), box


def _feld_anker_kandidaten(seiten: list[Seite], punkt: dict) -> tuple[list[str], Box | None]:
    """Tapped point -> box under it -> possible labels, most likely first: text before ':' in the box, text before
    the date in the box, left neighbour, then the box right above and right below (labels above their value, as in
    header tables). `_felder` takes the one that leads back to the tapped date."""
    seite = next((s for s in seiten if s.nr == punkt.get("seite")), None)
    if seite is None or not seite.boxes:
        return [], None
    x, y = punkt.get("x", -1), punkt.get("y", -1)
    unter = [b for b in seite.boxes if b.x0 <= x <= b.x1 and b.y0 <= y <= b.y1]
    if unter:
        box = min(unter, key=lambda b: b.w * b.h)
    else:
        box = min(seite.boxes, key=lambda b: (b.xc - x) ** 2 + (b.yc - y) ** 2)
        if ((box.xc - x) ** 2 + (box.yc - y) ** 2) ** 0.5 > FELD_NAEHE + max(box.w, box.h) / 2:
            return [], None
    if ":" in box.text:
        vor, nach = box.text.split(":", 1)
        vor = vor.strip()
        if re.search(r"[A-Za-zÄÖÜäöüß]", vor) and not re.search(r"\d", vor) and re.search(r"\d", nach):
            return [vor], box
    datum = vorschlag.DATUM.search(box.text)
    if datum:  # label and date in one box without a colon: "Probenabnahme am 01.02.2026"
        vor = box.text[:datum.start()].strip(" .-")
        if re.search(r"[A-Za-zÄÖÜäöüß]", vor) and not re.search(r"\d", vor):
            return [vor], box
    kandidaten: list[str] = []
    links = [o for o in seite.boxes if o is not box and o.x1 <= box.x0 + 0.005 and abs(o.yc - box.yc) < box.h * 0.6]
    if links:
        kandidaten.append(_kurz(max(links, key=lambda o: o.x1).text))
    for unten in (False, True):  # label above the value first (header tables), then below
        nachbar = senkrechter_nachbar(seite.boxes, box, unten)
        if nachbar is not None and _beschriftung_ok(_kurz(nachbar.text)):
            kandidaten.append(_kurz(nachbar.text))
    return kandidaten, box


def _felder(seiten: list[Seite], einteilung: dict, verboten: list[str]) -> tuple[list[Feld], list[dict], list[dict]]:
    """-> (fields, hints, errors)"""
    felder: list[Feld] = []
    hinweise: list[dict] = []
    fehler: list[dict] = []
    for rolle in FELD_ROLLEN:
        punkt = (einteilung.get("felder") or {}).get(rolle)
        if not punkt:
            continue
        kandidaten, box = _feld_anker_kandidaten(seiten, punkt)
        name = FELD_NAMEN[rolle]
        erlaubt = [k for k in kandidaten if k and vorschlag.anker_ok(k, verboten, mindest=FELD_ANKER_MIN)]
        if not erlaubt:
            text = (f"Beim {name} steht keine feste Beschriftung davor, darüber oder darunter, an der die App es im "
                    f"nächsten Bericht wiederfindet. Tippe auf ein Datum mit einer Beschriftung wie „Entnahme:“.")
            (fehler if rolle == "probendatum" else hinweise).append(_hinweis(4, text))
            continue
        # the label that leads back to the tapped date; among those, one that sounds like a date label
        zurueck = [k for k in erlaubt if (g := feld_finden(seiten, k)) is not None and g[1] is box]
        anker = sorted(zurueck, key=lambda k: not DATUMS_WORT.search(k))[0] if zurueck else erlaubt[0]
        gefunden = feld_finden(seiten, anker)
        if gefunden is None or gefunden[1] is not box:
            hinweise.append(_hinweis(4, f"Über die Beschriftung „{anker}“ findet die App ein anderes Datum als das "
                                        f"angetippte. Prüfe das {name} in Schritt 5."))
        felder.append(Feld(rolle, anker))
    return felder, hinweise, fehler


# Tap check in step 4 ("Daten antippen"): the server looks at the tapped text, so the wizard can stop at once
# instead of asking at the end. Texts carry no values; the page puts the dates in from the live answer.
def _getippte_box(seiten: list[Seite], punkt: dict | None) -> Box | None:
    if not isinstance(punkt, dict):
        return None
    return _feld_anker_kandidaten(seiten, punkt)[1]


def getipptes_datum(seiten: list[Seite], punkt: dict | None) -> date | None:
    """The date in the text tapped at `punkt` ({seite, x, y}), or None."""
    box = _getippte_box(seiten, punkt)
    m = vorschlag.DATUM.search(box.text) if box is not None else None
    return parse_datum(m[1]) if m else None


def _pruefung(art: str, stufe: str, titel: str, was_passiert: str, warum: str, aktionen: list[tuple[str, str]]) -> dict:
    return {"art": art, "stufe": stufe, "titel": titel, "was_passiert": was_passiert, "warum": warum,
            "aktionen": [{"art": a, "text": t} for a, t in aktionen]}


def feld_pruefen(seiten: list[Seite], rolle: str, punkt: dict | None, geburtsdatum: date | None) -> dict:
    """Check one tapped date field against the chosen customer. -> {"text", "datum" ("TT.MM.JJJJ" or None),
    "pruefungen": [...]} (empty list: all fine). `geburtsdatum`: the customer's birth date (None: no comparison)."""
    if rolle not in FELD_ROLLEN:
        raise ValueError("rolle")
    box = _getippte_box(seiten, punkt)
    text = box.text if box is not None else ""
    d = getipptes_datum(seiten, punkt)
    name = FELD_NAMEN[rolle]
    pruefungen: list[dict] = []
    if d is None:
        pruefungen.append(_pruefung(
            "kein_datum", "entscheiden", "Hier steht kein Datum.",
            f"Die App übernimmt diese Stelle nicht als {name}. Tippe direkt auf das Datum.",
            "Die App merkt sich die Beschriftung vor dem Datum und findet es so in jedem Bericht dieses Labors.",
            [("anderes_feld", "Anderes Feld wählen")]))
    elif rolle == "geburtsdatum" and geburtsdatum is not None and d != geburtsdatum:
        pruefungen.append(_pruefung(
            "geburtsdatum_abweichend", "stopp", "Stopp: Das Geburtsdatum passt nicht zum gewählten Kunden.",
            "Die App übernimmt das Datum erst, wenn du geklärt hast, wessen Bericht das ist.",
            "Die App sucht und entfernt nur Name und Geburtsdatum des gewählten Kunden. Gehört der Bericht einem "
            "anderen Menschen, bliebe dessen Name für Claude lesbar, und die Auswertung landet in der falschen Akte.",
            [("bericht_entfernen", "Falscher Kunde – Bericht hier entfernen"),
             ("anderes_feld", "Falsches Datum angetippt – anderes wählen"),
             ("labor_vertippt", "Der Kunde stimmt – das Labor hat sich vertippt …")]))
    elif rolle != "geburtsdatum" and geburtsdatum is not None and d == geburtsdatum:
        pruefungen.append(_pruefung(
            f"{rolle}_wie_geburtsdatum", "stopp", f"Das ist das Geburtsdatum, nicht das {name}.",
            f"Die App übernimmt es nicht als {name}.",
            f"Das {name} geht an Claude, das Geburtsdatum nie.",
            [("anderes_feld", "Anderes Datum antippen")]))
    return {"text": text, "datum": f"{d:%d.%m.%Y}" if d else None, "pruefungen": pruefungen}


def anlernen_bestaetigt(seiten: list[Seite], einteilung: dict, gelesen: str | None, geburtsdatum: date | None) -> bool:
    """True if the user confirmed in step 4 that the lab mistyped the birth date ("felder_geprueft") and that
    confirmation still covers this reading: the template reads exactly the tapped date, and it differs from the
    customer's. Anything else (tapped again, other date read, date matches): no confirmation carries over."""
    geprueft = einteilung.get("felder_geprueft") if isinstance(einteilung, dict) else None
    if not isinstance(geprueft, dict) or geprueft.get("geburtsdatum") != "abweichung" or geburtsdatum is None:
        return False
    getippt = getipptes_datum(seiten, (einteilung.get("felder") or {}).get("geburtsdatum"))
    return getippt is not None and getippt == parse_datum(gelesen or "") and getippt != geburtsdatum


def _erste_ok_reihe(boxen: list[Box], verboten: list[str]) -> Box | None:
    """Leftmost box of the first row whose shortened text may serve as an anchor."""
    for reihe in reihen_bilden(boxen):
        links = min(reihe, key=lambda b: b.x0)
        if vorschlag.anker_ok(_kurz(links.text), verboten):
            return links
    return None


def _seite_text(b: Box) -> str:
    return f"Seite {b.seite + 1}"


def _bereiche(seiten: list[Seite], einteilung: dict, verboten: list[str], kopf: dict[int, float],
              fuss: float, nummern: list[int | None] | None = None) -> tuple[list[Bereich], list[dict], list[dict]]:
    """-> (sections, hints, errors). `nummern` (optional) receives, per section, its wizard table index (None: text)."""
    hinweise: list[dict] = []
    fehler: list[dict] = []
    ab = abschnitte(einteilung)
    inhalt = sorted((b for s in seiten for b in s.boxes if kopf.get(s.nr, 0.0) <= b.yc < fuss),
                    key=lambda b: (b.seite, b.yc, b.x0))
    position = {b: i for i, b in enumerate(inhalt)}
    boxen_je: list[list[Box]] = [[b for b in inhalt if any(_im_streifen(b, s) for s in a["streifen"])] for a in ab]
    abschnitt_von = {b: k for k, bx in enumerate(boxen_je) for b in bx}
    tabellen = einteilung.get("tabellen") or []
    texte = einteilung.get("texte") or []
    vorschlaege: list[dict] | None = None

    bereiche: list[Bereich] = []
    such_ab = 0  # index in `inhalt` from where the next start is searched (template order, like `nach_vorherigem`)
    for k, a in enumerate(ab):
        if a["etikett"] not in TYP or not boxen_je[k]:
            continue
        angabe = tabellen[a["tabelle"]] if a["etikett"] == "tabellen" and a["tabelle"] < len(tabellen) else None
        typ = "bild" if _bild(angabe) else TYP[a["etikett"]]
        boxen = boxen_je[k]
        for b in boxen:
            if _persoenlich(b.text, verboten):
                hinweise.append(_hinweis(2, PERSOENLICH.format(seite=b.seite + 1), **_ort(b)))
                break
        reihen = reihen_bilden(boxen)
        ab_anfang = position[boxen[0]] == 0
        if ab_anfang and typ == "tabelle":
            # A table that opens the report still starts at its header row: it is consumed and never goes to Claude
            # as a stray text line.
            erste = min(reihen[0], key=lambda b: b.x0)
            if vorschlag.anker_ok(_kurz(erste.text), verboten) and not _ergebniszeile(reihen[0]):
                ab_anfang = False
        start: Box | None = None
        if not ab_anfang:
            for nr, reihe in enumerate(reihen):
                links = min(reihe, key=lambda b: b.x0)
                if vorschlag.anker_ok(_kurz(links.text), verboten):
                    start = links
                    break
                if nr == 0:
                    hinweise.append(_hinweis(2, PERSOENLICH.format(seite=links.seite + 1), **_ort(links)))
            if start is None:
                hinweise.append(_hinweis(1, f"Im Teil ab {_seite_text(boxen[0])} findet die App keine feste Zeile, an "
                                            f"der er beginnt. Er geht deshalb nicht an Claude. Setz die Trennlinie "
                                            f"anders."))
                continue
            start_anker = _kurz(start.text)
            frueher = next((b for b in inhalt[such_ab:position[start]] if beginnt_mit(b.text, start_anker)), None)
            if frueher is not None:
                hinweise.append(_hinweis(1, f"Die erste Zeile des Teils ab {_seite_text(start)} steht so auch schon "
                                            f"auf {_seite_text(frueher)}. Die App wuerde dort anfangen. Setz die "
                                            f"Trennlinie so, dass der Teil mit einer anderen Zeile beginnt.",
                                       **_ort(start)))
            if typ == "tabelle" and _ergebniszeile([b for r in reihen if start in r for b in r]):
                hinweise.append(_hinweis(1, f"Die Tabelle ab {_seite_text(start)} beginnt ohne Kopfzeile. Ihre "
                                            f"erste Zeile dient nur als Startpunkt und geht nicht an Claude. Setz die "
                                            f"Trennlinie ueber die Kopfzeile der Tabelle."))
        # End: the leftmost box of the first row after this section (any label) that may serve as an anchor.
        letzte = max(position[b] for b in boxen)
        danach = inhalt[letzte + 1:]
        ende: Box | None = None
        for nr, reihe in enumerate(reihen_bilden(danach)):
            links = min(reihe, key=lambda b: b.x0)
            if vorschlag.anker_ok(_kurz(links.text), verboten):
                ende = links
                uebersprungen = [b for r in reihen_bilden(danach)[:nr] for b in r]
                if any(ab[abschnitt_von[b]]["etikett"] not in TYP for b in uebersprungen if b in abschnitt_von):
                    # Rows marked "weg" (or letterhead, graphic) would run into this part: the positive list forbids it.
                    fehler.append(_hinweis(1, f"Nach dem Teil ab {_seite_text(boxen[0])} beginnt der weggelassene "
                                              f"Teil mit einer Zeile, an der die App nicht aufhoeren darf (Name, Nummer "
                                              f"oder Datum). Sie ginge sonst an Claude. Setz die Trennlinie so, dass "
                                              f"der weggelassene Teil mit einer festen Zeile beginnt."))
                    ende = None
                    break
                if nr > 0:
                    hinweise.append(_hinweis(1, f"Der Teil nach {_seite_text(danach[0])} beginnt mit einer Zeile, "
                                                f"die die App nicht als Grenze nehmen darf (Name, Nummer oder Datum). "
                                                f"Bis {_seite_text(links)} geht deshalb mehr an Claude. Pruefe das in "
                                                f"Schritt 5."))
                if typ == "tabelle" and _ergebniszeile(reihe):
                    hinweise.append(_hinweis(1, f"Die Trennlinie auf {_seite_text(links)} liegt mitten in der "
                                                f"Tabelle. Zieh sie unter die letzte Zeile der Tabelle."))
                break
        if ende is None and danach:
            if any("weggelassene Teil mit einer Zeile" in x["text"] for x in fehler):
                continue
            # Left-out content follows but holds no safe end row (only name, number or date): running to the end of
            # the report would hand exactly that content to Claude. Fail closed.
            fehler.append(_hinweis(1, f"Nach dem Teil ab {_seite_text(boxen[0])} steht noch etwas, das weggelassen "
                                      f"werden soll, aber keine feste Zeile, an der die App aufhoeren kann (nur Name, "
                                      f"Nummer oder Datum). Sonst ginge es an Claude. Setz die Trennlinie anders "
                                      f"oder zieh die untere Linie ueber diese Zeilen."))
            continue
        ende_anker = [_kurz(ende.text)] if ende is not None else []
        bis_ende = ende is None
        if ende is not None:
            von = position[start] + 1 if start is not None else position[boxen[0]]
            if any(beginnt_mit(b.text, ende_anker[0]) for b in inhalt[von:position[ende]]):
                hinweise.append(_hinweis(1, f"Die erste Zeile nach dem Teil ({_seite_text(ende)}) steht so auch "
                                            f"schon mitten im Teil. Die App wuerde dort aufhoeren. Setz die "
                                            f"Trennlinie anders."))
            such_ab = position[ende]
            if a["etikett"] == "text" and ende in abschnitt_von and ab[abschnitt_von[ende]]["etikett"] == "tabellen":
                # Tables are extracted first and consume their start row, so this text would not find its end there
                # and run on to the end of the report. A second end text after the table(s) stops it in time; the
                # first one keeps the start search of the table behind this text (`nach_vorherigem`).
                lauf = abschnitt_von[ende]
                while lauf + 1 < len(ab) and (ab[lauf + 1]["etikett"] == "tabellen" or not boxen_je[lauf + 1]):
                    lauf += 1
                nach_tabellen = [b for b in danach if abschnitt_von.get(b, -1) > lauf]
                weiter = _erste_ok_reihe(nach_tabellen, verboten)
                if weiter is None and nach_tabellen:
                    fehler.append(_hinweis(1, f"Nach der Tabelle ab {_seite_text(ende)} steht noch etwas, aber keine "
                                              f"feste Zeile, an der der Text davor aufhoeren kann (nur Name, Nummer "
                                              f"oder Datum). Sonst ginge es an Claude. Setz die Trennlinie anders."))
                    continue
                if weiter is None:
                    ende_anker, bis_ende = [], True
                elif norm(_kurz(weiter.text)) != norm(ende_anker[0]):
                    ende_anker.append(_kurz(weiter.text))
        elif start is not None:
            such_ab = position[start] + 1

        x0, x1, trenner, nur_seite, abdeckungen = 0.0, 1.0, None, None, []
        if typ == "bild":
            nr = a["tabelle"]
            spalten = []
            x0, x1 = _bild_rahmen(angabe, nr + 1)
            abdeckungen = _bild_abdeckungen(angabe, nr + 1)
            seite_nr = angabe.get("nur_seite")
            nur_seite = seite_nr if isinstance(seite_nr, int) and not isinstance(seite_nr, bool) else None
            anzahl = sum(1 for b in bereiche if b.typ == "bild")
            titel = BILD_TITEL if anzahl == 0 else f"{BILD_TITEL} {anzahl + 1}"
        elif typ == "tabelle":
            nr = a["tabelle"]
            if nr < len(tabellen):
                spalten = _spalten(tabellen[nr], nr + 1)
            else:
                vorschlaege = vorschlag.spalten_vorschlag(seiten, einteilung) if vorschlaege is None else vorschlaege
                spalten = _spalten(vorschlaege[nr] if nr < len(vorschlaege) else None, nr + 1)
            anzahl = sum(1 for b in bereiche if b.typ == "tabelle")
            titel = "Ergebnisse" if anzahl == 0 else f"Ergebnisse {anzahl + 1}"
        else:
            spalten = []
            nr_text = a["text"]
            trenner = _trenner(texte[nr_text] if nr_text < len(texte) and isinstance(texte[nr_text], dict) else None)
            # A fixed title: the first line of the report would travel into every later report of this lab.
            anzahl = sum(1 for b in bereiche if b.typ == "text")
            titel = TEXT_TITEL if anzahl == 0 else f"{TEXT_TITEL} {anzahl + 1}"
        if nummern is not None:
            nummern.append(a["tabelle"] if typ == "tabelle" else None)
        bereiche.append(Bereich(
            typ, titel, "" if start is None else _kurz(start.text), ende_anker,
            0.0 if start is None else round(start.x0, RUNDEN), spalten, x0, x1,
            bis_ende=bis_ende, ab_anfang=ab_anfang, nach_vorherigem=bool(bereiche),
            spalten_trenner=trenner, nur_seite=nur_seite, abdeckungen=abdeckungen))
    return bereiche, hinweise, fehler


# Validation errors of the template -> (wizard step, wizard text). First match wins.
UEBERSETZUNG = [
    ("Rolle 'parameter'", 3, "Eine Tabelle braucht genau eine Spalte mit der Bedeutung 'Parameter'. Tippe auf das "
                             "Etikett der Spalte und waehle 'Parameter'."),
    ("Rolle 'wert'", 3, "Eine Tabelle braucht genau eine Spalte mit der Bedeutung 'Wert'. Tippe auf das Etikett der "
                        "Spalte und waehle 'Wert'."),
    ("liegen aufeinander", 3, "Zwei Linien einer Tabelle liegen aufeinander. Zieh eine weg oder loesche sie mit dem "
                              "×."),
    ("ueberlappen sich", 3, "Zwei Spalten einer Tabelle ueberlappen sich. Zieh eine Linie weg oder loesche sie mit dem "
                            "×."),
    ("gibt es nicht. Waehle unter 'Spalte", 3, "Eine Spalte hat eine unbekannte Bedeutung. Tippe auf ihr Etikett und "
                                               "waehle eine aus der Liste."),
    ("Trennlinie", 3, "Die Trennlinie zwischen den zwei Spalten des Textes passt nicht. Zieh sie neu oder schalte "
                      "'zweispaltig' aus."),
    ("Abdeckung", 3, "Eine Abdeckung in der Grafik passt nicht. Loesche sie mit dem × und zieh sie neu auf."),
    ("nur auf dieser Seite", 3, "Die Seite fuer 'nur auf dieser Seite' passt nicht. Nimm den Haken heraus."),
    ("Probendatum", 4, "Tippe auf das Datum, an dem die Probe genommen wurde."),
    ("Feld ", 4, "Vor einem Datum steht keine feste Beschriftung. Tippe auf ein Datum, vor dem eine Beschriftung wie "
                 "'Entnahme:' steht."),
    ("keinen Namen", 5, "Gib der Vorlage einen Namen."),
    ("Laborname", 5, "Trag ein, von welchem Labor der Bericht kommt."),
    ("Erkennungstext", 5, "Waehle ein Erkennungsmerkmal mit mindestens 4 Zeichen, zum Beispiel den Namen des Labors."),
    ("oberhalb des Seitenfusses", 2, "Die obere Linie muss ueber der unteren Linie liegen."),
    ("Seitenkopf", 2, "Die App findet an der Kopflinie keine feste Beschriftung. Zieh die Linie ein Stueck hoeher "
                      "oder tiefer, an das Ende des Kopfs."),
    ("Es fehlt noch ein Bereich", 1, "Markiere mindestens eine Seite als 'Tabellen' oder 'Erklaertext'."),
]
ALLGEMEIN = "Die Einteilung der Seiten passt so nicht. Pruefe die Etiketten und Trennlinien."


def _uebersetzen(fehler: list[str]) -> list[dict]:
    aus = []
    for f in fehler:
        schritt, text = next(((s, t) for muster, s, t in UEBERSETZUNG if muster in f), (1, ALLGEMEIN))
        aus.append(_hinweis(schritt, text))
    return _eindeutig(aus)


def vorlage_aus_einteilung(seiten: list[Seite], einteilung: dict, verboten: list[str],
                           basis: Vorlage | None = None) -> tuple[Vorlage, list[dict]]:
    """Wizard layout -> (template, hints). Raises `EinteilungUngueltig` if the template would not be valid.
    `basis` (the template being changed): its exclusions and footnote setting are kept."""
    fehler: list[dict] = []
    merkmale = [m.strip() for m in einteilung.get("erkennungsmerkmal") or [] if isinstance(m, str) and m.strip()]
    if any(not vorschlag.anker_ok(m, verboten) for m in merkmale):
        fehler.append(_hinweis(5, "Das Erkennungsmerkmal sieht wie persoenliche Daten aus (Name, Nummer oder Datum). "
                                  "Waehle einen anderen Text, zum Beispiel den Namen des Labors."))
    for feld, schild in (("labor", "Der Laborname"), ("name", "Der Name der Vorlage")):
        if _persoenlich(str(einteilung.get(feld) or ""), verboten):
            fehler.append(_hinweis(5, f"{schild} enthaelt persoenliche Daten der Person. Er wird in jeden spaeteren "
                                      f"Bericht geschrieben - trag etwas anderes ein."))
    zonen, seitenkopf, hinweise = _kopf(seiten, einteilung, verboten)
    fuss = _linie(einteilung.get("fuss")) or 1.0
    vorlage = Vorlage(str(einteilung.get("name") or "").strip(), str(einteilung.get("labor") or "").strip(), merkmale,
                      [], seitenkopf_bis=seitenkopf, seitenfuss_ab=fuss, kopfzonen=zonen,
                      fussnoten_marker=(bool(einteilung["fussnoten"]) if "fussnoten" in einteilung
                                        else bool(basis and basis.fussnoten_marker)),
                      ausschluesse=list(basis.ausschluesse) if basis else [],
                      akzeptiert=_akzeptiert(einteilung, basis), rot_als_markierung=_rot(einteilung, basis))
    if basis:  # not shown in the wizard: kept like the exclusions
        vorlage.einheiten, vorlage.ohne_einheit = dict(basis.einheiten), list(basis.ohne_einheit)
    vorlage.bereiche, h, f = _bereiche(seiten, einteilung, verboten, kopf_je_seite(vorlage, seiten), fuss)
    hinweise += h
    fehler += f
    vorlage.felder, h, f = _felder(seiten, einteilung, verboten)
    hinweise += h
    fehler += f
    validierung = _uebersetzen(vorlage.validieren())
    if any(x["schritt"] == 4 for x in f):  # the specific field error already says what to do
        validierung = [x for x in validierung if x["schritt"] != 4]
    if any(x["schritt"] == 1 for x in fehler):  # a section left out on purpose already says why
        validierung = [x for x in validierung if x["schritt"] != 1]
    if any(x["schritt"] == 5 for x in fehler):
        validierung = [x for x in validierung if x["schritt"] != 5]
    fehler = _eindeutig(fehler + validierung)
    if fehler:
        raise EinteilungUngueltig(fehler)
    return vorlage, _eindeutig(hinweise)


def _grenzen_rollen(bereich: Bereich) -> dict:
    spalten = sorted(bereich.spalten, key=lambda s: s.x0)
    if not spalten:
        return {"grenzen": [0.0, 1.0], "rollen": [None]}
    grenzen = [spalten[0].x0]
    rollen: list[str | None] = []
    for s in spalten:
        if s.x0 > grenzen[-1] + 1e-6:  # a gap between two columns: nothing there goes to Claude
            rollen.append("ignorieren")
            grenzen.append(s.x0)
        rollen.append(s.rolle)
        grenzen.append(s.x1)
    return {"grenzen": grenzen, "rollen": rollen}


def _bild_angabe(bereich: Bereich) -> dict:
    return {"typ": "bild", "grenzen": [bereich.x0, bereich.x1], "nur_seite": bereich.nur_seite,
            "abdeckungen": [list(r) for r in bereich.abdeckungen]}


def _streifen_seite(nr: int, stuecke: list[tuple[float, float, str, int | None]]) -> list[tuple[dict, int | None]]:
    """Pieces (y from, y to, label, section index) on one page -> strips covering the page without gaps."""
    stuecke = sorted(stuecke, key=lambda x: x[0])
    zusammen: list[list] = []
    for lo, hi, etikett, idx in stuecke:
        if zusammen and zusammen[-1][2] == etikett and zusammen[-1][3] == idx:
            zusammen[-1][1] = max(zusammen[-1][1], hi)
        else:
            zusammen.append([lo, hi, etikett, idx])
    aus: list[tuple[dict, int | None]] = []
    von = 0.0
    for k, (lo, hi, etikett, idx) in enumerate(zusammen):
        bis = 1.0 if k + 1 == len(zusammen) else min(1.0, max(von, round((hi + zusammen[k + 1][0]) / 2, RUNDEN)))
        if bis > von or k + 1 == len(zusammen):
            aus.append(({"seite": nr, "y_von": von, "y_bis": bis, "etikett": etikett, "neu": False}, idx))
            von = bis
    return aus


def einteilung_aus_vorlage(vorlage: Vorlage, seiten: list[Seite], verboten: list[str]) -> dict:
    """Template applied to this report -> wizard layout (strips per section, lines, columns, fields, names)."""
    kopf = kopf_je_seite(vorlage, seiten)
    ex = extrahieren(vorlage, seiten)
    alle = sorted((b for s in seiten for b in s.boxes), key=lambda b: (b.seite, b.yc))
    boxen_je: dict[int, list[Box]] = {}
    for z in ex.zeilen:
        if vorlage.bereiche[z.abschnitt].typ == "bild":  # rows read in a graphic area never go to Claude
            continue
        boxen_je.setdefault(z.abschnitt, []).extend(b for c in z.zellen.values() for b in c.boxen)
    ab_je = tabelle._starts_ab(vorlage, seiten, kopf)
    for idx, b in enumerate(vorlage.bereiche):  # the start row is consumed but never content: it belongs here too
        g = tabelle._grenzen(alle, vorlage, b.start_anker, b.start_anker_x, b.x0, b.x1, b.ende_anker, b.ab_anfang,
                             b.bis_ende, nur_seite=b.nur_seite if b.typ == "bild" else None, kopf=kopf, ab=ab_je[idx])
        if g is not None and g.kopfreihe:
            boxen_je.setdefault(idx, []).extend(g.kopfreihe)
    for idx, b in enumerate(vorlage.bereiche):
        # A table header repeated on a later page of the same table is never content, but it belongs to the table.
        seiten_mit = {x.seite for x in boxen_je.get(idx, [])}
        if b.typ != "tabelle" or not b.start_anker or not seiten_mit:
            continue
        for x in alle:
            if x.seite in seiten_mit and beginnt_mit(x.text, b.start_anker):
                boxen_je[idx].extend(tabelle._reihe_von(alle, x))
    # Spans per page from the boxes a section actually took there: a page in the middle of a section without any of its
    # boxes (an empty graphic page, or a page whose content stayed outside) does not belong to the section.
    spannen: dict[tuple[int, int], tuple[float, float]] = {}
    for idx, bx in boxen_je.items():
        for b in bx:
            lo, hi = spannen.get((idx, b.seite), (b.y0, b.y1))
            spannen[(idx, b.seite)] = (min(lo, b.y0), max(hi, b.y1))
    for a in grafik.ausschnitte(vorlage, seiten):  # a graphic area takes no rows, its crop is its span
        lo, hi = spannen.get((a.bereich_index, a.seite), (a.bbox[1], a.bbox[3]))  # incl. its consumed start row
        spannen[(a.bereich_index, a.seite)] = (min(lo, a.bbox[1]), max(hi, a.bbox[3]))
    inhalt = [b for b in alle if kopf.get(b.seite, 0.0) <= b.yc < vorlage.seitenfuss_ab]

    streifen: list[tuple[dict, int | None]] = []
    for s in seiten:
        stuecke: list[tuple[float, float, str, int | None]] = []
        for (idx, nr), (y0, y1) in spannen.items():
            if nr == s.nr:
                etikett = "text" if vorlage.bereiche[idx].typ == "text" else "tabellen"
                stuecke.append((y0, y1, etikett, idx))
        eigene = [b for b in inhalt if b.seite == s.nr]
        rest = [b for b in eigene if not any(lo <= b.yc <= hi for lo, hi, _, _ in stuecke)]
        stuecke += [(b.y0, b.y1, "weg", None) for b in rest]
        if not stuecke:
            stuecke = [(0.0, 1.0, "grafik" if not eigene else "weg", None)]
        streifen += _streifen_seite(s.nr, stuecke)
    vorher: tuple[dict, int | None] | None = None
    for st, idx in streifen:
        if vorher is not None and vorher[0]["etikett"] == st["etikett"] and vorher[1] != idx:
            st["neu"] = True
        vorher = (st, idx)
    reihenfolge: list[int] = []
    text_reihenfolge: list[int] = []
    vorher = None
    for st, idx in streifen:
        for etikett, liste in (("tabellen", reihenfolge), ("text", text_reihenfolge)):
            if st["etikett"] == etikett and (vorher is None or vorher[0]["etikett"] != etikett or st["neu"]):
                liste.append(idx)
        vorher = (st, idx)

    treffer = {s.nr: any(z.treffer(s) is not None for z in vorlage.kopfzonen) for s in seiten}
    folge_seiten = [s.nr for s in seiten if s.nr >= 1 and treffer[s.nr]]
    folge = kopf[folge_seiten[0]] if folge_seiten else (vorlage.seitenkopf_bis if len(seiten) > 1 else 0.0)
    felder: dict[str, dict | None] = {rolle: None for rolle in FELD_ROLLEN}
    for f in vorlage.felder:
        gefunden = (feld_finden(seiten, f.anker) if vorschlag.anker_ok(f.anker, verboten, mindest=FELD_ANKER_MIN)
                    else None)
        if f.rolle in felder and gefunden is not None:
            b = gefunden[1]
            felder[f.rolle] = {"seite": b.seite, "x": round(b.xc, RUNDEN), "y": round(b.yc, RUNDEN)}
    for rolle in FELD_ROLLEN:  # the template has no such field (yet): offer the suggestion, as for a new lab
        if felder[rolle] is None:
            felder[rolle] = vorschlag.feld_vorschlag(seiten, rolle)
    streifen_roh = [st for st, _ in streifen]
    texte = []
    for idx in text_reihenfolge:
        b = vorlage.bereiche[idx]
        eigene = [st for st, i in streifen if i == idx]
        texte.append({"spalten_trenner": b.spalten_trenner,
                      "vorschlag": None if b.spalten_trenner is not None else vorschlag.spalten_trenner_vorschlag(
                          seiten, eigene)})
    return {
        "streifen": streifen_roh,
        "grafik_vorschlaege": vorschlag.grafik_vorschlaege(streifen_roh),
        "texte": texte,
        "rot_als_markierung": vorlage.rot_als_markierung,
        "kopf": {"erste": round(kopf[0], RUNDEN) if seiten and kopf[0] > 0 else None,
                 "folge": round(folge, RUNDEN) if folge > 0 else None,
                 "folge_ohne_kopf": [s.nr for s in seiten if s.nr >= 1 and kopf[s.nr] <= 0]},
        "fuss": vorlage.seitenfuss_ab,
        "tabellen": [_bild_angabe(vorlage.bereiche[idx]) if vorlage.bereiche[idx].typ == "bild"
                     else _grenzen_rollen(vorlage.bereiche[idx]) for idx in reihenfolge],
        "felder": felder,
        "labor": vorlage.labor,
        "name": vorlage.name,
        "erkennungsmerkmal": [m for m in vorlage.signatur if vorschlag.anker_ok(m, verboten)],
        "fussnoten": vorlage.fussnoten_marker,
        "akzeptiert": list(vorlage.akzeptiert),
    }


def hat_feinarbeit(vorlage: Vorlage) -> bool:
    """Does the template hold something the wizard cannot show (narrow or side-by-side sections, several end texts,
    own titles, overlapping sections)? Then changing it in the wizard rebuilds the sections."""
    tabellen = texte = bilder = 0
    letzter = len(vorlage.bereiche) - 1
    for i, b in enumerate(vorlage.bereiche):
        if b.typ != "bild" and (b.x0 > VOLL_LINKS or b.x1 < 1 - VOLL_LINKS):  # a graphic frame is drawn in the wizard
            return True
        if len(b.ende_anker) > 1:  # spec 7.5: several end texts count as fine work, also the wizard's own pattern
            return True
        # Overlap: a section that runs to the end of the report while others follow, or one that starts at the
        # beginning of the report while others come before it, holds the content of its neighbours.
        if (b.bis_ende and i < letzter) or (b.ab_anfang and i > 0):
            return True
        if b.typ == "tabelle":
            tabellen += 1
            if b.titel != ("Ergebnisse" if tabellen == 1 else f"Ergebnisse {tabellen}"):
                return True
        elif b.typ == "bild":
            bilder += 1
            if b.titel != (BILD_TITEL if bilder == 1 else f"{BILD_TITEL} {bilder}"):
                return True
        else:
            texte += 1
            if b.titel != (TEXT_TITEL if texte == 1 else f"{TEXT_TITEL} {texte}"):
                return True
    # Two sections that start at the same text without "after the previous one" claim the same content.
    starts = [norm(b.start_anker) for b in vorlage.bereiche if not b.ab_anfang and not b.nach_vorherigem]
    if len(starts) != len(set(starts)):
        return True
    # Finite ends: the wizard ends each section at the next section's start or at left-out content before it. Two
    # sections ending at the same text, or one ending only at the start of a section after its neighbour, run over
    # the start of the section in between.
    enden = [norm(b.ende_anker[0]) for b in vorlage.bereiche if b.ende_anker and not b.bis_ende]
    if len(enden) != len(set(enden)):
        return True
    for i, b in enumerate(vorlage.bereiche):
        if not b.ende_anker or b.bis_ende or i + 1 >= len(vorlage.bereiche):
            continue
        ende = norm(b.ende_anker[0])
        if norm(vorlage.bereiche[i + 1].start_anker) == ende:
            continue
        if any(norm(spaeter.start_anker) == ende for spaeter in vorlage.bereiche[i + 2:] if not spaeter.ab_anfang):
            return True
    return False


VORSCHAU_ZEILEN = 5


def tabellen_vorschau(seiten: list[Seite], einteilung: dict, verboten: list[str],
                      basis: Vorlage | None = None, anzahl: int = VORSCHAU_ZEILEN,
                      tabelle: Tabelle | None = None) -> list[dict]:
    """Per wizard table: its first result rows exactly as they go to Claude (same extraction and Markdown cells as the
    output), the number of result rows, and a note if the table cannot be read yet. Needs no date fields or name."""
    zonen, seitenkopf, _ = _kopf(seiten, einteilung, verboten)
    fuss = _linie(einteilung.get("fuss")) or 1.0
    vorlage = Vorlage("Vorschau", "Vorschau", [], [], seitenkopf_bis=seitenkopf, seitenfuss_ab=fuss, kopfzonen=zonen,
                      ausschluesse=list(basis.ausschluesse) if basis else [],
                      rot_als_markierung=_rot(einteilung, basis))
    nummern: list[int | None] = []
    vorlage.bereiche, _, _ = _bereiche(seiten, einteilung, verboten, kopf_je_seite(vorlage, seiten), fuss, nummern)
    ergebnis: dict[int, dict] = {}
    gueltig: list[int] = []  # sections the extraction runs over: all text sections and every readable table
    for idx, (b, nr) in enumerate(zip(vorlage.bereiche, nummern)):
        if nr is None:
            gueltig.append(idx)
            continue
        fehler = b.validieren()
        ergebnis[nr] = {"tabelle": nr, "zeilen": [], "anzahl": 0,
                        "hinweis": "Erst lesbar, wenn Parameter und Wert je genau einmal gewaehlt sind." if fehler else None}
        if not fehler:
            gueltig.append(idx)
    if any(nummern[i] is not None for i in gueltig):
        nur = Vorlage("Vorschau", "Vorschau", [], [vorlage.bereiche[i] for i in gueltig], seitenkopf_bis=seitenkopf,
                      seitenfuss_ab=fuss, kopfzonen=zonen, ausschluesse=vorlage.ausschluesse,
                      rot_als_markierung=vorlage.rot_als_markierung)
        for z in extrahieren(nur, seiten).zeilen:
            if z.art != "ergebnis" or z.abschnitt >= len(gueltig) or nummern[gueltig[z.abschnitt]] is None:
                continue
            e = ergebnis[nummern[gueltig[z.abschnitt]]]
            e["anzahl"] += 1
            if len(e["zeilen"]) < anzahl:
                e["zeilen"].append(list(ergebnis_spalten(z, vorlage.rot_als_markierung, tabelle)))
    return [ergebnis[k] for k in sorted(ergebnis)]


# ---------------------------------------------------------------- labels of header/footer kinds (PDF wizard)

def _anderswo(andere: list[Seite], text: str, y: float) -> bool:
    """Does the label also stand at this height on one of `andere` (same tolerance as `_kopf_anker`)?"""
    return any(beginnt_mit(b.text, text) and abs(b.y0 - y) <= KOPF_NAEHE for s in andere for b in s.boxes)


def _feste_zeile(b: Box, verboten: list[str]) -> str:
    """Fixed label of a line: its start (text before ':', first words) if that has no digits, else its leading
    word; '' if neither may serve (never patient data, never a number or date)."""
    for text in (_kurz(b.text), _erstes_wort(b.text)):
        if text and _beschriftung_ok(text) and vorschlag.anker_ok(text, verboten):
            return text
    return ""


def _fuss_anker(seite: Seite, linie: float, verboten: list[str],
                andere: list[Seite] | None = None) -> tuple[str, float] | None:
    """Label for a footer line: the first line inside the footer (top down), else the nearest just above it
    (<= UNTER_LINIE); its leading word like `_erstes_wort`. Never patient data; with `andere` a label that also
    stands there at that height is no use."""
    andere = andere or []
    innen = sorted((b for b in seite.boxes if b.y0 >= linie), key=lambda b: (b.y0, b.x0))
    darueber = sorted((b for b in seite.boxes if linie - UNTER_LINIE < b.y0 < linie), key=lambda b: (linie - b.y0, b.x0))
    for b in [*innen, *darueber]:
        wort = _erstes_wort(b.text)
        if wort and vorschlag.anker_ok(wort, verboten) and not _anderswo(andere, wort, b.y0):
            return wort, round(b.y0, RUNDEN)
    return None


def _oberste_zeile(seite: Seite, verboten: list[str],
                   andere: list[Seite] | None = None) -> tuple[str, float] | None:
    """Mark of a page without header: its topmost fixed line (see `_feste_zeile`) not found on `andere`."""
    for b in sorted(seite.boxes, key=lambda b: (b.y0, b.x0)):
        text = _feste_zeile(b, verboten)
        if text and not _anderswo(andere or [], text, b.y0):
            return text, round(b.y0, RUNDEN)
    return None


def _unterste_zeile(seite: Seite, verboten: list[str],
                    andere: list[Seite] | None = None) -> tuple[str, float] | None:
    """Mark of a page without footer: its lowest fixed line (see `_feste_zeile`) not found on `andere`."""
    for b in sorted(seite.boxes, key=lambda b: (-b.y0, b.x0)):
        text = _feste_zeile(b, verboten)
        if text and not _anderswo(andere or [], text, b.y0):
            return text, round(b.y0, RUNDEN)
    return None
