"""Wizard backend for redaction templates (PDF path): the wizard's layout (Einteilung) <-> `SchwaerzVorlage`.

Same rules as `assistent` (table path): the template stays anchored on texts, no anchor is ever patient data (every
candidate goes through `vorschlag.anker_ok`), hints and errors are in wizard language and name the step that fixes them.
Differences: boxes (Kaesten) instead of sections/columns, and the patient name is only tapped to be warned about, it
never lands in the template.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date

from labor_app import vorlagen_verwaltung
from labor_app.config import Pfade
from labor_app.db import Kunde
from labor_app.pipeline import vorschlag
from labor_app.pipeline.assistent import (FELD_ANKER_MIN, FELD_NAMEN, FELD_ROLLEN, RUNDEN, EinteilungUngueltig,
                                          _eindeutig, _feld_anker, _feld_anker_kandidaten, _felder, _fuss_anker,
                                          _hinweis, _kopf_anker, _linie, _oberste_zeile, _persoenlich, _uebersetzen,
                                          _unterste_zeile)
from labor_app.pipeline.boxes import Box, Seite, norm
from labor_app.pipeline.pruefung import name_im_text
from labor_app.pipeline.rahmen import _kurz
from labor_app.pipeline.schwaerzung import (_BUCHSTABE, Kasten, Rechteck, SchwaerzVorlage, Seitenrand, _lage,
                                            alle_laden, flaechen_je_seite, masken, rand_je_seite)
from labor_app.pipeline.vorlage import DATUM, MIN_SIGNATUR_ZEICHEN, Vorlage, feld_finden, kopf_je_seite
from labor_app.pipeline.werte import parse_datum

ANKER_ABSTAND = 0.05  # a label directly above a box may be this far away
LINKS_SPIEL = 0.005   # a label may overlap the box's left edge by this much
WARN_FELDER = (("name", "Der Name der Person"), ("geburtsdatum", "Das Geburtsdatum"))
KEIN_ANKER = "Dieser Kasten haengt an keiner Beschriftung und bleibt immer an derselben Stelle."
KEIN_ANKER_FREI = "Diese freigegebene Stelle haengt an keiner Beschriftung und bleibt immer an derselben Stelle."
UEBERSETZUNG = [
    # header and footer lines are step 1 here (in the table wizard step 2)
    ("Seitenkopf", 1, "Die App findet an der Kopflinie keine feste Beschriftung. Zieh die Linie ein Stueck hoeher "
                      "oder tiefer, an das Ende des Kopfs."),
    ("Ein Seitenkopf", 1, "Die App findet an der Kopflinie keine feste Beschriftung. Zieh die Linie ein Stueck "
                          "hoeher oder tiefer, an das Ende des Kopfs."),
    ("Der Seitenkopf muss oberhalb", 1, "Die Kopflinie muss ueber der Fusslinie liegen."),
    ("Kasten ", 2, "Ein Kasten passt nicht. Zieh ihn neu auf, so dass er eine Flaeche hat und auf der Seite liegt."),
    ("Freigegebene Stelle", 2, "Eine freigegebene Stelle passt nicht. Zieh sie neu auf."),
    # name, lab and marker are entered in wizard step 4 "Benennen" (before the result, step 5), never in step 1
    ("Die Vorlage hat noch keinen Namen", 4, "Trag im Feld „Name der Vorlage“ einen Namen ein."),
    ("Es fehlt der Laborname", 4, "Trag im Feld „Labor“ ein, von wem der Bericht kommt."),
    ("Es fehlt noch ein Erkennungsmerkmal", 4, "Trag ein Erkennungsmerkmal ein: einen Text, der nur bei diesem Labor "
                                              "vorkommt, zum Beispiel den Laborname aus dem Briefkopf."),
    ("Ein Erkennungsmerkmal", 4, "Ein Erkennungsmerkmal ist zu kurz. Nimm einen längeren Text aus dem Briefkopf."),
    ("Seitenrand ", 1, "Eine Kopf- oder Fußlinie passt nicht. Zieh sie neu."),
]
# wizard field of a step-4 message (the wizard shows it right at that field)
UEBERSETZUNG_FELD = {"Die Vorlage hat noch keinen Namen": "name", "Es fehlt der Laborname": "labor",
                     "Es fehlt noch ein Erkennungsmerkmal": "erkennungsmerkmal",
                     "Ein Erkennungsmerkmal": "erkennungsmerkmal"}
# Steps of the shared table-wizard messages (assistent: 4 = dates, 5 = naming) -> steps of this wizard
# (3 = Daten antippen, 4 = Benennen).
TABELLEN_SCHRITT = {4: 3, 5: 4}


def _seite(seiten: list[Seite], nr) -> Seite | None:
    return next((s for s in seiten if s.nr == nr), None)


def _zahl(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _anker_box(seite: Seite, k: Kasten) -> Box | None:
    """Nearest box left of the box on its height, else a line that starts inside the box (the box covers its own
    label, e.g. "Befund validiert durch ..." blacked out as a whole), else the nearest directly above it
    (<= ANKER_ABSTAND). Only if its text may serve as a label; patient data standing nearest means: no label (a
    farther label is not taken instead)."""
    kandidaten: list[tuple[float, int, Box]] = []
    for b in seite.boxes:
        if b.x1 <= k.x0 + LINKS_SPIEL and b.y0 < k.y1 and b.y1 > k.y0:
            kandidaten.append((max(0.0, k.x0 - b.x1), 0, b))
        elif k.x0 - LINKS_SPIEL <= b.x0 < k.x1 and k.y0 - LINKS_SPIEL <= b.yc <= k.y1 + LINKS_SPIEL:
            kandidaten.append((abs(b.x0 - k.x0) + abs(b.y0 - k.y0), 1, b))
        elif b.y1 <= k.y0 + LINKS_SPIEL and k.y0 - b.y1 <= ANKER_ABSTAND and b.x0 < k.x1 and b.x1 > k.x0:
            kandidaten.append((max(0.0, k.y0 - b.y1), 2, b))
    if not kandidaten:
        return None
    return min(kandidaten, key=lambda t: (t[1], t[0], t[2].x0))[2]  # left beats covered beats a box above


ANKER_PUNKT_FALSCH = ("Diesen Text kann die App nicht als Erkennung nehmen: Er enthält eine Zahl, ein Datum oder "
                      "persönliche Daten. Tippe auf eine feste Beschriftung am Zeilenanfang, zum Beispiel „Befund "
                      "validiert durch“.")
ANKER_PUNKT_LEER = "An dieser Stelle steht kein Text. Tippe direkt auf die Beschriftung im Bild."
NUR_HIER_OHNE = ("Ein Kasten soll nur für diesen Bericht gelten. Das geht hier noch nicht – sag bei dem Kasten, dass er "
                 "in die Vorlage gehört, oder lösche ihn.")


def _lage_lesen(d, seiten: list[Seite], wo: str) -> tuple[Seite, Rechteck]:
    """Page and drawn rectangle of a box dict (clamped to the page, corners sorted, rounded)."""
    werte = [d.get(n) for n in ("x0", "y0", "x1", "y1")] if isinstance(d, dict) else []
    seite = _seite(seiten, d.get("seite")) if isinstance(d, dict) else None
    if len(werte) != 4 or not all(_zahl(w) for w in werte):
        raise EinteilungUngueltig([_hinweis(2, f"{wo} hat keine Lage. Zieh ihn neu auf.")])
    if seite is None:
        raise EinteilungUngueltig([_hinweis(2, f"{wo} liegt auf einer Seite, die es im Bericht nicht gibt.")])
    x0, y0, x1, y1 = (min(1.0, max(0.0, float(w))) for w in werte)
    return seite, (round(min(x0, x1), RUNDEN), round(min(y0, y1), RUNDEN), round(max(x0, x1), RUNDEN),
                   round(max(y0, y1), RUNDEN))


def _angetippte_beschriftung(seiten: list[Seite], punkt, verboten: list[str]) -> Box:
    """The line tapped as a box's label (`anker_punkt`). Only its start is taken (`_kurz`); it must pass
    `vorschlag.anker_ok` and carry no digit, else `EinteilungUngueltig` (step 2)."""
    if not (isinstance(punkt, dict) and _zahl(punkt.get("x")) and _zahl(punkt.get("y"))
            and _seite(seiten, punkt.get("seite")) is not None):
        raise EinteilungUngueltig([_hinweis(2, ANKER_PUNKT_LEER)])
    _, box = _feld_anker_kandidaten(seiten, punkt)
    if box is None:
        raise EinteilungUngueltig([_hinweis(2, ANKER_PUNKT_LEER)])
    text = _kurz(box.text)
    if not text or not _BUCHSTABE.search(text) or any(c.isdigit() for c in text) \
            or not vorschlag.anker_ok(text, verboten):
        raise EinteilungUngueltig([_hinweis(2, ANKER_PUNKT_FALSCH)])
    return box


def _kasten_lesen(d: dict, seiten: list[Seite], verboten: list[str], freigabe: bool) -> tuple[Kasten, list[dict]]:
    wo = "Eine freigegebene Stelle" if freigabe else "Ein Kasten"
    seite, (x0, y0, x1, y1) = _lage_lesen(d, seiten, wo)
    k = Kasten(x0, y0, x1, y1, seiten=str(d.get("seiten") or "alle"))
    hinweise: list[dict] = []
    if not freigabe and d.get("anker_punkt") is not None:
        # the user tapped the label: that line start, and only that, is the label (or the box is refused)
        box = _angetippte_beschriftung(seiten, d.get("anker_punkt"), verboten)
        k.anker, k.anker_x, k.anker_y = _kurz(box.text), round(box.x0, RUNDEN), round(box.y0, RUNDEN)
        k.optional = bool(d.get("optional"))
        return k, hinweise
    box = _anker_box(seite, k) if k.x0 < k.x1 and k.y0 < k.y1 else None
    anker = _kurz(box.text) if box is not None else ""
    if box is not None and vorschlag.anker_ok(anker, verboten) and not any(c.isdigit() for c in anker):
        k.anker, k.anker_x, k.anker_y = anker, round(box.x0, RUNDEN), round(box.y0, RUNDEN)
        k.optional = bool(d.get("optional")) and not freigabe  # only with a label
    else:
        hinweise.append(_hinweis(2, KEIN_ANKER_FREI if freigabe else KEIN_ANKER))
        if d.get("optional") and not freigabe:
            hinweise.append(_hinweis(2, "Der Haken 'Nur auf Seiten schwaerzen, auf denen ... steht' wurde nicht uebernommen: "
                                        "Der Kasten hat keine feste Beschriftung. Zieh ihn neben die Beschriftung."))
    return k, hinweise


def kasten_lesen(seiten: list[Seite], d: dict, verboten: list[str]) -> Kasten:
    """Template box from a box dict of the wizard or the check page: drawn position, `seiten`, `optional`, and its
    label - the tapped line (`anker_punkt`) or else the nearest fixed label. Raises `EinteilungUngueltig`."""
    return _kasten_lesen(d, seiten, verboten, False)[0]


def _bericht_kasten_lesen(d: dict, seiten: list[Seite]) -> tuple[Kasten, dict]:
    """Box "only here" (`nur_hier`): this report only, fixed position, never in a template.
    -> (box with `nur_seite`, stored form `{"seite", "x0", "y0", "x1", "y1"}` as `pdfweg.kasten_hinzufuegen` takes)."""
    seite, (x0, y0, x1, y1) = _lage_lesen(d, seiten, "Ein Kasten")
    return Kasten(x0, y0, x1, y1, nur_seite=seite.nr), {"seite": seite.nr, "x0": x0, "y0": y0, "x1": x1, "y1": y1}


def beschriftung(seiten: list[Seite], d: dict, verboten: list[str]) -> str | None:
    """Label a freshly drawn box would hang on (same rule as saving), or None. Shown right after drawing, so the
    tick 'only where the label is' can be offered before the template is saved."""
    try:
        k, _ = _kasten_lesen(d, seiten, verboten, False)
    except EinteilungUngueltig:
        return None
    return k.anker or None


def _abziehen(teile: list[Rechteck], weg: Rechteck) -> list[Rechteck]:
    """Parts of the rectangles that remain after cutting `weg` out (exact, axis-aligned)."""
    a, b, c, d = weg
    rest: list[Rechteck] = []
    for x0, y0, x1, y1 in teile:
        if c <= x0 or a >= x1 or d <= y0 or b >= y1:
            rest.append((x0, y0, x1, y1))
            continue
        if y0 < b:
            rest.append((x0, y0, x1, b))
        if d < y1:
            rest.append((x0, d, x1, y1))
        oben, unten = max(y0, b), min(y1, d)
        if x0 < a:
            rest.append((x0, oben, a, unten))
        if c < x1:
            rest.append((c, oben, x1, unten))
    return rest


def _unter_schwarz(rect: Rechteck, m) -> bool:
    """Is the whole rectangle black on this page (box, or header/footer and not released)? Computed exactly from the
    mask rectangles: whatever is left after cutting out all black parts is still readable."""
    schwarz = list(m.schwarz)
    for f in m.frei:
        schwarz = [t for s in schwarz for t in _abziehen([s], f)]
    sichtbar = [tuple(rect)]
    for weg in [*m.kaesten, *schwarz]:
        sichtbar = _abziehen(sichtbar, weg)
        if not sichtbar:
            return True
    return not any(x1 - x0 > 1e-9 and y1 - y0 > 1e-9 for x0, y0, x1, y1 in sichtbar)


def _feld_rechteck(seiten: list[Seite], punkt: dict) -> Rechteck:
    """Rectangle of the text box under a tapped point (or a small spot around the point if there is none)."""
    _, box = _feld_anker(seiten, punkt)
    x, y = punkt["x"], punkt["y"]
    return (box.x0, box.y0, box.x1, box.y1) if box is not None else (x - 0.01, y - 0.005, x + 0.01, y + 0.005)


def _warnungen(v: SchwaerzVorlage, seiten: list[Seite], einteilung: dict, extra: list[Kasten] | None = None,
               index: list[int] | None = None) -> list[dict]:
    """Step 3: a tapped name or birth date that is not under black would be readable in the PDF. `extra` are the
    report's own boxes, `index` the layout index of each template box (a hint names the box by its layout index)."""
    maske, hinweise = masken(v, seiten, list(extra or []), eigene_linien(seiten, einteilung))
    aus: list[dict] = []
    for h in hinweise:
        if h.get("art") == "rand_nicht_erkannt":  # header/footer lines are step 1
            aus.append({**_hinweis(1, h["text"], seite=h["seite"]), "art": h["art"]})
            continue
        # a label missing on a page keeps the box index, so the wizard can offer "only where the label is"
        mehr = {}
        if "kasten" in h:
            mehr["kasten"] = index[h["kasten"]] if index is not None and h["kasten"] < len(index) else h["kasten"]
        aus.append({**_hinweis(2, h["text"]), **mehr})
    je_seite = {m.seite: m for m in maske}
    for rolle, name in WARN_FELDER:
        punkt = (einteilung.get("felder") or {}).get(rolle)
        if not isinstance(punkt, dict) or not (_zahl(punkt.get("x")) and _zahl(punkt.get("y"))):
            continue
        m = je_seite.get(punkt.get("seite"))
        if m is None:
            continue
        if not _unter_schwarz(_feld_rechteck(seiten, punkt), m):
            aus.append(_hinweis(3, f"{name} (Seite {punkt['seite'] + 1}) ist im PDF noch sichtbar. Zieh einen Kasten "
                                   f"darueber oder die Linie des Seitenkopfs darunter - sonst geht es an Claude."))
    return aus


def _pdf_schritt(h: dict) -> dict:
    """A message of the shared table-wizard texts with the step number of this wizard."""
    return {**h, "schritt": TABELLEN_SCHRITT.get(h["schritt"], h["schritt"])}


def _uebersetzen_schwaerz(fehler: list[str]) -> list[dict]:
    aus: list[dict] = []
    for f in fehler:
        muster = next((m for m, _, _ in UEBERSETZUNG if f.startswith(m)), None)
        if muster is None:
            aus += [_pdf_schritt(h) for h in _uebersetzen([f])]
            continue
        _, schritt, text = next(t for t in UEBERSETZUNG if t[0] == muster)
        h = _hinweis(schritt, text)
        if muster in UEBERSETZUNG_FELD:
            h["feld"] = UEBERSETZUNG_FELD[muster]
        aus.append(h)
    return _eindeutig(aus)


MERKMAL_PERSOENLICH = ("Das Erkennungsmerkmal sieht wie persönliche Daten aus (Name, Nummer oder Datum). Wähle einen "
                       "anderen Text, zum Beispiel den Namen des Labors.")
ANGABE_PERSOENLICH = ("{schild} enthält persönliche Daten der Person. Er steht in jeder Vorlage und auf jeder Seite "
                      "dieses Labors – trag etwas anderes ein.")
ANGABEN_SCHILD = {"labor": "Der Laborname", "name": "Der Name der Vorlage"}


def _merkmale(einteilung: dict) -> list[str]:
    roh = einteilung.get("erkennungsmerkmal") or []
    if isinstance(roh, str):
        roh = roh.split("|")
    return [m.strip() for m in roh if isinstance(m, str) and m.strip()] if isinstance(roh, list) else []


def _persoenliche_angaben(einteilung: dict, verboten: list[str]) -> list[dict]:
    """Step 4: lab, template name or marker that carry patient data (each with its wizard field)."""
    fehler: list[dict] = []
    for feld in ("labor", "name"):
        if _persoenlich(str(einteilung.get(feld) or ""), verboten):
            fehler.append({**_hinweis(4, ANGABE_PERSOENLICH.format(schild=ANGABEN_SCHILD[feld])), "feld": feld})
    if any(not vorschlag.anker_ok(m, verboten) for m in _merkmale(einteilung)):
        fehler.append({**_hinweis(4, MERKMAL_PERSOENLICH), "feld": "erkennungsmerkmal"})
    return fehler


# ---------------------------------------------------------------- step 1: header and footer line per page

LINIEN_KAPUTT = "Die Kopf- und Fußlinien konnten nicht gelesen werden. Zieh sie neu."
KOPF_UEBER_FUSS = "Auf Seite {seite} liegt die Kopflinie nicht über der Fußlinie. Zieh die Kopflinie nach oben oder die " \
                  "Fußlinie nach unten."
ART_NAME = {"kopf": ("Kopf", "Kopf"), "fuss": ("Fuß", "Fuß")}


def _seiten_text(nrs) -> str:
    nrs = [n + 1 for n in sorted(nrs)]
    return f"Seite {nrs[0]}" if len(nrs) == 1 else "Seiten " + ", ".join(str(n) for n in nrs[:-1]) + f" und {nrs[-1]}"


def _seiten_liste(wert, anzahl: int) -> list[float]:
    if not isinstance(wert, list) or len(wert) != anzahl or not all(_zahl(w) and 0 <= w <= 1 for w in wert):
        raise EinteilungUngueltig([_hinweis(1, LINIEN_KAPUTT)])
    return [round(float(w), RUNDEN) for w in wert]


def _aus_alt(einteilung: dict, anzahl: int) -> tuple[list[float], list[float]]:
    """Old layout keys (`kopf` erste/folge/folge_ohne_kopf, `fuss`) -> line per page."""
    kopf = einteilung.get("kopf") or {}
    if not isinstance(kopf, dict):
        raise EinteilungUngueltig([_hinweis(1, LINIEN_KAPUTT)])
    ohne = kopf.get("folge_ohne_kopf") or []
    if not isinstance(ohne, list):
        raise EinteilungUngueltig([_hinweis(1, LINIEN_KAPUTT)])
    erste, folge = _linie(kopf.get("erste")) or 0.0, _linie(kopf.get("folge")) or 0.0
    koepfe = [erste if n == 0 else (0.0 if n in ohne else folge) for n in range(anzahl)]
    return koepfe, [_linie(einteilung.get("fuss")) or 1.0] * anzahl


def _alt_aus_seiten(koepfe: list[float], fuesse: list[float]) -> tuple[dict, float]:
    """Line per page -> old layout keys (first page; follow pages: the largest header, pages without one; the
    smallest footer start), for the table wizard and layouts read by the old page."""
    folge = [k for k in koepfe[1:] if k > 0]
    kopf = {"erste": round(koepfe[0], RUNDEN) if koepfe and koepfe[0] > 0 else None,
            "folge": round(max(folge), RUNDEN) if folge else None,
            "folge_ohne_kopf": [n for n in range(1, len(koepfe)) if koepfe[n] <= 0]}
    return kopf, round(min(fuesse), RUNDEN) if fuesse else 1.0


def _alt_gleich(einteilung: dict, koepfe: list[float], fuesse: list[float]) -> bool:
    """Are the old keys of the layout exactly what the new ones give (nothing was edited in the old keys)?"""
    kopf, fuss = _alt_aus_seiten(koepfe, fuesse)
    alt = einteilung.get("kopf") or {}
    if not isinstance(alt, dict):
        return False
    gelesen = {"erste": _linie(alt.get("erste")), "folge": _linie(alt.get("folge")),
               "folge_ohne_kopf": alt.get("folge_ohne_kopf") or []}
    return gelesen == kopf and (_linie(einteilung.get("fuss")) or 1.0) == fuss


def linien_lesen(seiten: list[Seite], einteilung: dict) -> tuple[list[float], list[float]]:
    """Header bottom and footer top per page from the layout: `kopf_seiten`/`fuss_seiten` (0 = no header, 1 = no
    footer), else the old keys `kopf`/`fuss`. Both given and the old ones changed (a page that still edits the old
    keys): per page the more black of the two - never less black than either says."""
    anzahl = len(seiten)
    hat_neu = einteilung.get("kopf_seiten") is not None or einteilung.get("fuss_seiten") is not None
    if not hat_neu:
        koepfe, fuesse = _aus_alt(einteilung, anzahl)
    else:
        roh_k, roh_f = einteilung.get("kopf_seiten"), einteilung.get("fuss_seiten")
        koepfe = _seiten_liste([0.0] * anzahl if roh_k is None else roh_k, anzahl)
        fuesse = _seiten_liste([1.0] * anzahl if roh_f is None else roh_f, anzahl)
        if ("kopf" in einteilung or "fuss" in einteilung) and not _alt_gleich(einteilung, koepfe, fuesse):
            alt_k, alt_f = _aus_alt(einteilung, anzahl)
            koepfe = [max(a, b) for a, b in zip(koepfe, alt_k)]
            fuesse = [min(a, b) for a, b in zip(fuesse, alt_f)]
    fehler = [_hinweis(1, KOPF_UEBER_FUSS.format(seite=n + 1), seite=n) for n, (k, f) in enumerate(zip(koepfe, fuesse))
              if not k < f]
    if fehler:
        raise EinteilungUngueltig(fehler)
    return koepfe, fuesse


def _schwaerzer(art: str, a: float, b: float) -> float:
    return max(a, b) if art == "kopf" else min(a, b)


def _kandidat(seite: Seite, art: str, grenze: float, verboten: list[str], merkmale: list[str],
              andere: list[Seite]) -> tuple[str, float] | None:
    if art == "kopf":
        return (_kopf_anker(seite, grenze, verboten, merkmale, andere) if grenze > 0
                else _oberste_zeile(seite, verboten, andere))
    return _fuss_anker(seite, grenze, verboten, andere) if grenze < 1 else _unterste_zeile(seite, verboten, andere)


def _sorte_anker(seiten: list[Seite], art: str, grenze: float, nrs: list[int], verboten: list[str],
                 merkmale: list[str], andere: list[Seite]) -> Seitenrand | None:
    """Label for one kind: tried on each of its pages, the one found on most of them wins. Never found on `andere`."""
    beste: tuple[int, Seitenrand] | None = None
    eigene = [s for s in seiten if s.nr in nrs]
    for s in eigene:
        k = _kandidat(s, art, grenze, verboten, merkmale, andere)
        if k is None:
            continue
        r = Seitenrand(art, grenze, k[0], k[1])
        if r.validieren("Seitenrand") or not vorschlag.anker_ok(r.anker, verboten) \
                or any(r.treffer(o) is not None for o in andere):
            continue
        anzahl = sum(r.treffer(o) is not None for o in eigene)
        if beste is None or anzahl > beste[0]:
            beste = (anzahl, r)
        if anzahl == len(eigene):
            break
    return beste[1] if beste else None


def _sorten_lernen(seiten: list[Seite], art: str, werte: list[float], verboten: list[str],
                   merkmale: list[str]) -> tuple[list[Seitenrand], list[dict]]:
    """Kinds of one art. Pages with the same line form a kind. The most black kind picks its label first; a less black
    kind's label must not stand on any page that no more black label already marks (there it would give less black).
    A kind whose label also stands on another kind's pages is merged with it (the more black line); a kind without
    any label keeps `anker=""` (its pages get the largest learned margin and a check point)."""
    leer = 0.0 if art == "kopf" else 1.0
    name, _ = ART_NAME[art]
    gruppen: list[tuple[float, list[int]]] = []
    for s, w in zip(seiten, werte):
        g = next((g for g in gruppen if g[0] == w), None)
        if g is None:
            gruppen.append((w, [s.nr]))
        else:
            g[1].append(s.nr)
    hinweise: list[dict] = []
    while True:
        if len(gruppen) <= 1:
            return ([Seitenrand(art, gruppen[0][0])] if gruppen and gruppen[0][0] != leer else []), hinweise
        reihenfolge = sorted(range(len(gruppen)), key=lambda i: -gruppen[i][0] if art == "kopf" else gruppen[i][0])
        geschuetzt: set[int] = set()
        gewaehlt: dict[int, Seitenrand] = {}
        runde: list[dict] = []
        zusammen: tuple[int, list[int]] | None = None
        for i in reihenfolge:
            grenze, nrs = gruppen[i]
            andere = [s for s in seiten if s.nr not in nrs and s.nr not in geschuetzt]
            r = _sorte_anker(seiten, art, grenze, nrs, verboten, merkmale, andere)
            if r is None:
                frei = _sorte_anker(seiten, art, grenze, nrs, verboten, merkmale, [])
                if frei is not None:
                    treffer = {s.nr for s in seiten if s.nr not in nrs and frei.treffer(s) is not None}
                    partner = [j for j, (_, andere_nrs) in enumerate(gruppen) if j != i and treffer & set(andere_nrs)]
                    if partner:
                        zusammen = (i, partner)
                        break
                gewaehlt[i] = Seitenrand(art, grenze)
                runde.append(_hinweis(1, f"{_seiten_text(nrs)}: Die App findet am {name} keine feste Beschriftung, "
                                         f"an der sie diese Seiten im nächsten Bericht wiedererkennt. Dort schwärzt "
                                         f"sie dann den größten angelernten {name} und du prüfst die Seite."))
                continue
            gewaehlt[i] = r
            geschuetzt |= {s.nr for s in seiten if r.treffer(s) is not None}
        if zusammen is None:
            return [gewaehlt[i] for i in range(len(gruppen))], hinweise + runde
        i, partner = zusammen
        alle = [i, *partner]
        grenze = gruppen[i][0]
        for j in partner:
            grenze = _schwaerzer(art, grenze, gruppen[j][0])
        nrs = sorted(n for j in alle for n in gruppen[j][1])
        hinweise.append(_hinweis(1, f"{_seiten_text(nrs)}: Die App kann diese Seiten am {name} nicht unterscheiden, "
                                    f"dort steht derselbe Text. Sie schwärzt auf allen den größeren {name}."))
        neu = [g for j, g in enumerate(gruppen) if j not in alle]
        neu.append((grenze, nrs))
        gruppen = sorted(neu, key=lambda g: g[1][0])


def raender_lernen(seiten: list[Seite], kopf_seiten: list[float], fuss_seiten: list[float], verboten: list[str],
                   merkmale: list[str] | tuple = ()) -> tuple[list[Seitenrand], list[dict]]:
    """Header and footer kinds from the line per page (step 1). -> (kinds, hints in step 1). A labels is never
    patient data (`vorschlag.anker_ok`). An art whose pages all have the same line gives one kind without label (no
    kind at all if that line means "none")."""
    raender: list[Seitenrand] = []
    hinweise: list[dict] = []
    for art, werte in (("kopf", kopf_seiten), ("fuss", fuss_seiten)):
        r, h = _sorten_lernen(seiten, art, [round(float(w), RUNDEN) for w in werte], verboten, list(merkmale))
        raender += r
        hinweise += h
    return raender, _eindeutig(hinweise)


def _raender(seiten: list[Seite], einteilung: dict, verboten: list[str],
             merkmale: list[str]) -> tuple[list[Seitenrand], list[dict]]:
    koepfe, fuesse = linien_lesen(seiten, einteilung)
    return raender_lernen(seiten, koepfe, fuesse, verboten, merkmale)


def _kaesten_lesen(seiten: list[Seite], einteilung: dict, verboten: list[str], fehler: list[dict],
                   hinweise: list[dict]) -> tuple[list[Kasten], list[int], list[Kasten], list[dict], list[int]]:
    """Boxes of the layout -> (template boxes, their layout index, report boxes "only here", their stored form, their
    layout index). A box that cannot be read adds to `fehler` (never silently dropped from the result)."""
    liste = einteilung.get("kaesten") or []
    if not isinstance(liste, list):
        raise EinteilungUngueltig([_hinweis(2, "Die Kästen konnten nicht gelesen werden. Zieh sie neu auf.")])
    vorlage_k: list[Kasten] = []
    vorlage_i: list[int] = []
    bericht_k: list[Kasten] = []
    bericht_d: list[dict] = []
    bericht_i: list[int] = []
    for i, d in enumerate(liste):
        try:
            if isinstance(d, dict) and d.get("nur_hier"):
                k, gespeichert = _bericht_kasten_lesen(d, seiten)
                bericht_k.append(k)
                bericht_d.append(gespeichert)
                bericht_i.append(i)
            else:
                k, h = _kasten_lesen(d, seiten, verboten, False)
                vorlage_k.append(k)
                vorlage_i.append(i)
                hinweise += h
        except EinteilungUngueltig as e:
            fehler += e.fehler
    return vorlage_k, vorlage_i, bericht_k, bericht_d, bericht_i


def vorlage_aus_einteilung(seiten: list[Seite], einteilung: dict, verboten: list[str],
                           basis: SchwaerzVorlage | None = None, mit_bericht_kaesten: bool = False):
    """Wizard layout -> (template, hints), with `mit_bericht_kaesten` (template, hints, report boxes): boxes marked
    `nur_hier` apply to this report only (stored form of `pdfweg.kasten_hinzufuegen`) and never reach the template.
    Without `mit_bericht_kaesten` such a box is refused (the caller would lose it). Raises `EinteilungUngueltig` if
    the template would not be valid. `basis` is the template being changed (kept for the callers; nothing is taken
    from it)."""
    merkmale = [m.strip() for m in einteilung.get("erkennungsmerkmal") or [] if isinstance(m, str) and m.strip()]
    fehler: list[dict] = _persoenliche_angaben({**einteilung, "erkennungsmerkmal": merkmale}, verboten)
    persoenlich = {f["feld"] for f in fehler}
    raender, hinweise = _raender(seiten, einteilung, verboten, merkmale)
    vorlage = SchwaerzVorlage(str(einteilung.get("name") or "").strip(), str(einteilung.get("labor") or "").strip(),
                              merkmale, [], raender=raender,
                              ohne_name=(einteilung.get("felder") or {}).get("name") is False)
    vorlage.kaesten, vorlage_i, bericht_k, bericht, _ = _kaesten_lesen(seiten, einteilung, verboten, fehler, hinweise)
    if bericht and not mit_bericht_kaesten:
        fehler.append(_hinweis(2, NUR_HIER_OHNE))
    for d in einteilung.get("freigaben") or []:
        try:
            k, h = _kasten_lesen(d, seiten, verboten, True)
        except EinteilungUngueltig as e:
            fehler += e.fehler
            continue
        vorlage.freigaben.append(k)
        hinweise += h
    vorlage.felder, h, f = _felder(seiten, einteilung, verboten)  # only the date roles; the name is never taken
    h, f = [_pdf_schritt(x) for x in h], [_pdf_schritt(x) for x in f]  # date fields are step 3 here
    hinweise += h
    fehler += f
    regeln = vorlage.validieren() + [x for i, k in enumerate(bericht_k, 1) for x in k.validieren(f"Kasten {i}")]
    validierung = _uebersetzen_schwaerz(regeln)
    if any(x["schritt"] == 3 for x in f):  # the specific field error already says what to do
        validierung = [x for x in validierung if x["schritt"] != 3]
    # a field with patient data already has its message
    validierung = [x for x in validierung if x.get("feld") not in persoenlich]
    if any(x["schritt"] == 2 for x in fehler):
        validierung = [x for x in validierung if x["schritt"] != 2]
    fehler = _eindeutig(fehler + validierung)
    if fehler:
        raise EinteilungUngueltig(fehler)
    hinweise += _warnungen(vorlage, seiten, einteilung, bericht_k, vorlage_i)
    if mit_bericht_kaesten:
        return vorlage, _eindeutig(hinweise), bericht
    return vorlage, _eindeutig(hinweise)


def _anderes_labor(pfade: Pfade, name: str, labor: str, basis_name: str | None) -> str | None:
    """Lab of another template that already holds this name (file name, case does not matter), if it is a different
    lab; None otherwise. The template being changed (`basis_name`) does not count; the same lab is the "replace"
    question when saving."""
    besitzer = vorlagen_verwaltung.kollision(pfade, "schwaerz", name, ausser=basis_name)
    if besitzer is None:
        return None
    andere = next((v for v in alle_laden(pfade.schwaerz_vorlagen) if v.name == besitzer), None)
    if andere is None or norm(andere.labor) == norm(labor):
        return None
    return f"das Labor „{andere.labor.strip()}“" if andere.labor.strip() else "ein anderes Labor"


def angaben_pruefen(pfade: Pfade, einteilung: dict, basis_name: str | None,
                    verboten: list[str] | None = None) -> list[dict]:
    """Step 4 "Benennen": lab, template name and marker, checked before the result is computed.
    -> [{"feld": "labor" | "name" | "erkennungsmerkmal", "text"}]; empty means all three are fine. Checks: empty, a
    marker shorter than `MIN_SIGNATUR_ZEICHEN`, patient data (`verboten`), a name another lab's template holds.
    Same rules as saving; nothing is stored."""
    if not isinstance(einteilung, dict):
        raise EinteilungUngueltig([_hinweis(4, "Die Angaben konnten nicht gelesen werden.")])
    verboten = list(verboten or [])
    fehler: list[dict] = []
    labor, name = (str(einteilung.get(f) or "").strip() for f in ("labor", "name"))
    merkmale = _merkmale(einteilung)
    persoenlich = {f["feld"]: f["text"] for f in _persoenliche_angaben(einteilung, verboten)}
    if not labor:
        fehler.append({"feld": "labor", "text": "Trag ein, von welchem Labor der Bericht kommt."})
    elif "labor" in persoenlich:
        fehler.append({"feld": "labor", "text": persoenlich["labor"]})
    if not name:
        fehler.append({"feld": "name", "text": "Gib der Vorlage einen Namen."})
    elif "name" in persoenlich:
        fehler.append({"feld": "name", "text": persoenlich["name"]})
    elif (anderes := _anderes_labor(pfade, name, labor, basis_name)) is not None:
        fehler.append({"feld": "name", "text": f"Den Namen „{name}“ hat schon eine Vorlage für {anderes}. Wähle einen "
                                               f"anderen Namen, zum Beispiel mit dem Laborname davor."})
    if not merkmale:
        fehler.append({"feld": "erkennungsmerkmal", "text": "Trag ein Erkennungsmerkmal ein: einen Text, der nur bei "
                                                            "diesem Labor vorkommt, zum Beispiel den Laborname aus "
                                                            "dem Briefkopf."})
    elif any(len(norm(m)) < MIN_SIGNATUR_ZEICHEN for m in merkmale):  # before the patient-data rule, which also
        # refuses very short texts but would name the wrong reason
        fehler.append({"feld": "erkennungsmerkmal", "text": f"Ein Erkennungsmerkmal ist zu kurz. Es braucht mindestens "
                                                            f"{MIN_SIGNATUR_ZEICHEN} Zeichen – nimm einen längeren "
                                                            f"Text aus dem Briefkopf."})
    elif "erkennungsmerkmal" in persoenlich:
        fehler.append({"feld": "erkennungsmerkmal", "text": persoenlich["erkennungsmerkmal"]})
    return fehler


def _linien_aus_vorlage(v: SchwaerzVorlage | Vorlage, seiten: list[Seite]) -> tuple[list[float], list[float]]:
    """Header bottom and footer top per page as the template applies them to this report."""
    if isinstance(v, SchwaerzVorlage):
        lagen = [rand_je_seite(v, s) for s in seiten]
        return [round(x.kopf, RUNDEN) for x in lagen], [round(x.fuss, RUNDEN) for x in lagen]
    kopf = kopf_je_seite(v, seiten)
    return [round(kopf[s.nr], RUNDEN) for s in seiten], [round(v.seitenfuss_ab, RUNDEN) for _ in seiten]


def _fuss_wert(v: SchwaerzVorlage | Vorlage, seiten: list[Seite]) -> float:
    """Old layout key `fuss`: the footer start of an old template; with kinds the smallest start on this report."""
    if getattr(v, "raender", None):
        return _alt_aus_seiten(*_linien_aus_vorlage(v, seiten))[1]
    return v.seitenfuss_ab


def _kopf_dict(v: SchwaerzVorlage | Vorlage, seiten: list[Seite]) -> dict:
    if getattr(v, "raender", None):  # kinds per page: reduced to first page / follow pages (largest header)
        return _alt_aus_seiten(*_linien_aus_vorlage(v, seiten))[0]
    kopf = kopf_je_seite(v, seiten)  # type: ignore[arg-type]  # uses only kopfzonen and seitenkopf_bis
    treffer = {s.nr: any(z.treffer(s) is not None for z in v.kopfzonen) for s in seiten}
    folge_seiten = [s.nr for s in seiten if s.nr >= 1 and treffer[s.nr]]
    folge = kopf[folge_seiten[0]] if folge_seiten else (v.seitenkopf_bis if len(seiten) > 1 else 0.0)
    return {"erste": round(kopf[0], RUNDEN) if seiten and kopf[0] > 0 else None,
            "folge": round(folge, RUNDEN) if folge > 0 else None,
            "folge_ohne_kopf": [s.nr for s in seiten if s.nr >= 1 and kopf[s.nr] <= 0]}


def _felder_gefunden(v: SchwaerzVorlage | Vorlage, seiten: list[Seite], verboten: list[str]) -> dict[str, dict]:
    """Date fields the template finds in this report -> tapped point on the date box. Missing ones are left out."""
    aus: dict[str, dict] = {}
    for f in v.felder:
        if f.rolle not in FELD_ROLLEN or not vorschlag.anker_ok(f.anker, verboten, mindest=FELD_ANKER_MIN):
            continue
        gefunden = feld_finden(seiten, f.anker)
        if gefunden is not None:
            b = gefunden[1]
            aus[f.rolle] = {"seite": b.seite, "x": round(b.xc, RUNDEN), "y": round(b.yc, RUNDEN)}
    return aus


def _name_vorschlag(seiten: list[Seite], verboten: list[str]) -> dict | None:
    """Tapped point on the first box that shows the person's name (only used to warn, never stored)."""
    namen = [v for v in verboten if not DATUM.search(v) and len(norm(v)) >= 3]
    for s in seiten:
        for b in sorted(s.boxes, key=lambda x: (x.yc, x.x0)):
            wortfolge = f" {norm(b.text)} "
            if any(f" {norm(n)} " in wortfolge for n in namen):
                return {"seite": s.nr, "x": round(b.xc, RUNDEN), "y": round(b.yc, RUNDEN)}
    return None


def _felder_dict(v: SchwaerzVorlage | Vorlage, seiten: list[Seite], verboten: list[str]) -> dict:
    gefunden = _felder_gefunden(v, seiten, verboten)
    felder = {r: gefunden.get(r) or vorschlag.feld_vorschlag(seiten, r) for r in FELD_ROLLEN}
    felder["name"] = _name_vorschlag(seiten, verboten)
    return felder


def _kasten_dict(k: Kasten, seiten: list[Seite]) -> dict:
    """Box as it sits on this report: on the page where its label (if any) is found, at the shifted position."""
    best: tuple[tuple, int, Rechteck] | None = None
    for s in seiten:
        if not k.gilt_fuer(s.nr, len(seiten)):
            continue
        lage, gefunden = _lage(k, s)
        rang = (not gefunden, abs(lage[1] - k.y0), s.nr)
        if best is None or rang < best[0]:
            best = (rang, s.nr, lage)
    nr, lage = (best[1], best[2]) if best else (0, (k.x0, k.y0, k.x1, k.y1))
    d = {"seite": nr, "x0": round(lage[0], RUNDEN), "y0": round(lage[1], RUNDEN), "x1": round(lage[2], RUNDEN),
         "y1": round(lage[3], RUNDEN), "seiten": k.seiten}
    if k.optional:
        d["optional"] = True  # only when set, so plain boxes keep their shape
    return d


def einteilung_aus_vorlage(v: SchwaerzVorlage, seiten: list[Seite], verboten: list[str]) -> dict:
    """Template applied to this report -> wizard layout. `felder.name`/`felder.geburtsdatum` are `False` when the
    template says the lab prints no name / no birth date, so re-editing keeps that choice."""
    felder = _felder_dict(v, seiten, verboten)
    if v.ohne_name:
        felder["name"] = False
    if not any(f.rolle == "geburtsdatum" for f in v.felder):
        felder["geburtsdatum"] = False
    koepfe, fuesse = _linien_aus_vorlage(v, seiten)
    return {
        "kopf_seiten": koepfe,
        "fuss_seiten": fuesse,
        # old keys for pages that still edit them (`linien_lesen` takes the more black one if they were changed)
        "kopf": _kopf_dict(v, seiten),
        "fuss": _fuss_wert(v, seiten),
        "kaesten": [_kasten_dict(k, seiten) for k in v.kaesten],
        "kaesten_beschriftung": [k.anker.strip() or None for k in v.kaesten],  # parallel to kaesten (UI: label, tick)
        "freigaben": [{x: y for x, y in _kasten_dict(k, seiten).items() if x != "optional"}
                      for k in v.freigaben],
        "felder": felder,
        "labor": v.labor,
        "name": v.name,
        "erkennungsmerkmal": [m for m in v.signatur if vorschlag.anker_ok(m, verboten)],
    }


def einteilung_vorschlag(seiten: list[Seite], verboten: list[str], tabellen_vorlage: Vorlage | None) -> dict:
    """Start layout: header, footer, date fields and recognition text from the table template of this lab if there
    is one, else guessed from the report. Never boxes -- those are drawn by the user."""
    if tabellen_vorlage is not None:
        kopf, fuss = _kopf_dict(tabellen_vorlage, seiten), tabellen_vorlage.seitenfuss_ab
        koepfe, fuesse = _linien_aus_vorlage(tabellen_vorlage, seiten)
        felder = _felder_dict(tabellen_vorlage, seiten, verboten)
        merkmal = [m for m in tabellen_vorlage.signatur if vorschlag.anker_ok(m, verboten)]
        labor, name = tabellen_vorlage.labor, tabellen_vorlage.name
    else:
        alt = vorschlag.einteilung_vorschlag(seiten, verboten)
        kopf, fuss, merkmal, labor, name = alt["kopf"], alt["fuss"], alt["erkennungsmerkmal"], alt["labor"], alt["name"]
        koepfe, fuesse = _aus_alt(alt, len(seiten))
        felder = {**alt["felder"], "name": _name_vorschlag(seiten, verboten)}
    return {"kopf_seiten": koepfe, "fuss_seiten": fuesse, "kopf": kopf, "fuss": fuss, "kaesten": [], "freigaben": [],
            "felder": felder, "labor": labor, "name": name, "erkennungsmerkmal": merkmal}


def einteilung_hash(einteilung: dict) -> str:
    return hashlib.sha256(json.dumps(einteilung, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def tabellen_einteilung_ergaenzen(einteilung: dict, v: SchwaerzVorlage, seiten: list[Seite],
                                  verboten: list[str]) -> dict:
    """Other direction: a table wizard layout takes header, footer, date fields, recognition text and lab name from
    the redaction template. Strips and tables stay as they are; a field the template does not find stays as it was."""
    neu = dict(einteilung)
    neu["kopf"] = _kopf_dict(v, seiten)  # header/footer kinds reduced to first page / follow pages
    neu["fuss"] = _fuss_wert(v, seiten)
    felder = dict(einteilung.get("felder") or {})
    felder.update(_felder_gefunden(v, seiten, verboten))
    neu["felder"] = felder
    merkmal = [m for m in v.signatur if vorschlag.anker_ok(m, verboten)]
    if merkmal:
        neu["erkennungsmerkmal"] = merkmal
    if v.labor.strip():
        neu["labor"] = v.labor
    return neu


# ---------------------------------------------------------------- step 3: checks when a field is tapped

FELDER_GEPRUEFT = {"name_schreibweise": "name", "geburtsdatum_abweichung": "geburtsdatum"}  # value -> tapped field
PRUEF_ROLLEN = ("name", *FELD_ROLLEN)
UNTER_SCHWARZ_ROLLEN = {"name": ("der Name", "Der Name"), "geburtsdatum": ("das Geburtsdatum", "Das Geburtsdatum")}


def felder_geprueft_lesen(einteilung: dict) -> list[str]:
    """`felder_geprueft` of the layout: what was confirmed while tapping (only the known values). An entry whose field
    is not tapped (any more) is dropped - a confirmation never outlives the tap it belongs to."""
    werte = einteilung.get("felder_geprueft")
    if werte is None:
        return []
    if not isinstance(werte, list) or not all(isinstance(w, str) and w in FELDER_GEPRUEFT for w in werte):
        raise EinteilungUngueltig([_hinweis(3, "Eine Bestätigung aus Schritt 3 ist unbekannt. Tippe das Feld noch "
                                               "einmal an.")])
    felder = einteilung.get("felder") or {}
    return [w for w in dict.fromkeys(werte) if isinstance(felder.get(FELDER_GEPRUEFT[w]), dict)]


def _masken_vorlage(seiten: list[Seite], einteilung: dict, verboten: list[str]) -> tuple[SchwaerzVorlage, list[Kasten]]:
    """Only the black parts of the layout (header, footer, boxes, released spots, boxes "only here") - name, lab and
    recognition text are entered later, so the full `vorlage_aus_einteilung` would refuse here. A line or box that
    cannot be read is left out: less black can only make the check stricter."""
    merkmale = [m for m in einteilung.get("erkennungsmerkmal") or [] if isinstance(m, str) and m.strip()]
    try:
        raender, _ = _raender(seiten, einteilung, verboten, merkmale)
    except EinteilungUngueltig:
        raender = []
    v = SchwaerzVorlage("", "", [], [], raender=raender)
    extra: list[Kasten] = []
    for d in einteilung.get("kaesten") or []:
        try:
            if isinstance(d, dict) and d.get("nur_hier"):
                extra.append(_bericht_kasten_lesen(d, seiten)[0])
            else:
                v.kaesten.append(_kasten_lesen(d, seiten, verboten, False)[0])
        except EinteilungUngueltig:
            continue
    for d in einteilung.get("freigaben") or []:
        try:
            v.freigaben.append(_kasten_lesen(d, seiten, verboten, True)[0])
        except EinteilungUngueltig:
            continue
    return v, extra


def eigene_linien(seiten: list[Seite], einteilung: dict) -> dict[int, dict[str, float]]:
    """The report being taught, redacted exactly with its lines of step 1 (page -> {kopf, fuss}, the form of
    `masken`/`flaechen_je_seite`). Every wizard check of THIS report uses it: a page whose kind the template would not
    recognise must never get the largest learned header (or a recognised other kind) instead of the user's line."""
    koepfe, fuesse = linien_lesen(seiten, einteilung)
    return {s.nr: {"kopf": koepfe[s.nr], "fuss": fuesse[s.nr]} for s in seiten}


def rand_hier_aus_einteilung(seiten: list[Seite], einteilung: dict, v: SchwaerzVorlage) -> dict[str, dict[str, float]]:
    """Lines of the report being taught that the template `v` would not give it by itself (page not recognised, or
    another kind recognised): {"kopf": {str(page): line}, "fuss": {...}}. Stored as the report's own lines ("nur
    hier"), so its preview, check page and release use exactly what the user set in step 1."""
    koepfe, fuesse = linien_lesen(seiten, einteilung)
    aus: dict[str, dict[str, float]] = {"kopf": {}, "fuss": {}}
    for s in seiten:
        lage = rand_je_seite(v, s)
        k, f = round(float(koepfe[s.nr]), RUNDEN), round(float(fuesse[s.nr]), RUNDEN)
        if not lage.kopf_erkannt or abs(lage.kopf - k) > 1e-6:
            aus["kopf"][str(s.nr)] = k
        if not lage.fuss_erkannt or abs(lage.fuss - f) > 1e-6:
            aus["fuss"][str(s.nr)] = f
    return aus


def vorschau_flaechen(seiten: list[Seite], einteilung: dict, verboten: list[str]) -> list[list[dict]]:
    """Black areas per page for the wizard preview (`schwaerzung.flaechen_je_seite`) from the header and footer
    kinds learned from the lines (same rule as saving) and the boxes of the layout. Entries as in
    `flaechen_je_seite`; "kasten" is the box's index in the layout, and a box "only here" carries `"nur_hier": true`.
    No name/lab/marker check (step 2 has no name yet), but an unreadable or invalid layout raises
    `EinteilungUngueltig` - a box that cannot be read is never silently dropped from the preview."""
    if not isinstance(einteilung, dict):
        raise EinteilungUngueltig([_hinweis(1, "Die Einteilung konnte nicht gelesen werden.")])
    merkmale = [m for m in einteilung.get("erkennungsmerkmal") or [] if isinstance(m, str) and m.strip()]
    raender, _ = _raender(seiten, einteilung, verboten, merkmale)
    v = SchwaerzVorlage("", "", [], [], raender=raender)
    fehler: list[dict] = []
    v.kaesten, vorlage_i, bericht_k, _, bericht_i = _kaesten_lesen(seiten, einteilung, verboten, fehler, [])
    regeln: list[str] = [f for i, r in enumerate(v.raender, 1) for f in r.validieren(f"Seitenrand {i}")]
    for i, k in zip(vorlage_i, v.kaesten):
        regeln += k.validieren(f"Kasten {i + 1}")
    for i, k in zip(bericht_i, bericht_k):
        regeln += k.validieren(f"Kasten {i + 1}")
    fehler = _eindeutig(fehler + _uebersetzen_schwaerz(regeln))
    if fehler:
        raise EinteilungUngueltig(fehler)
    # this report is the one being taught: its own lines apply exactly, never a recognised (or largest) kind
    flaechen = flaechen_je_seite(v, seiten, eigene_linien(seiten, einteilung))
    for liste in flaechen:
        for f in liste:
            if f["kasten"] is not None:
                f["kasten"] = vorlage_i[f["kasten"]]
    for i, k in zip(bericht_i, bericht_k):
        flaechen[next(n for n, s in enumerate(seiten) if s.nr == k.nur_seite)].append(
            {"art": "kasten", "kasten": i, "bbox": [k.x0, k.y0, k.x1, k.y1], "schwarz": True, "beschriftung": None,
             "nur_hier": True})
    return flaechen


def einzel_aus_einteilung(seiten: list[Seite], einteilung: dict, verboten: list[str]) -> dict:
    """Mode "Ohne Vorlage": the layout as values of this one report, never a template. -> {"kopf_seiten",
    "fuss_seiten", "kaesten": [stored form of `pdfweg.kasten_hinzufuegen`], "felder_punkte": {rolle: {"seite", "x",
    "y"} | False | None}, "freigaben": [same form]}. Same checks as the preview (lines, position, page); no name, lab
    or marker check. Every box is a box of this report (fixed position)."""
    if not isinstance(einteilung, dict):
        raise EinteilungUngueltig([_hinweis(1, "Die Einteilung konnte nicht gelesen werden.")])
    koepfe, fuesse = linien_lesen(seiten, einteilung)
    fehler: list[dict] = []
    aus: dict = {"kopf_seiten": koepfe, "fuss_seiten": fuesse, "kaesten": [], "felder_punkte": {}, "freigaben": []}
    regeln: list[str] = []
    for schluessel, wo in (("kaesten", "Kasten"), ("freigaben", "Freigegebene Stelle")):
        liste = einteilung.get(schluessel) or []
        if not isinstance(liste, list):
            raise EinteilungUngueltig([_hinweis(2, "Die Kästen konnten nicht gelesen werden. Zieh sie neu auf.")])
        for i, d in enumerate(liste, 1):
            try:
                k, gespeichert = _bericht_kasten_lesen(d, seiten)
            except EinteilungUngueltig as e:
                fehler += e.fehler
                continue
            regeln += k.validieren(f"{wo} {i}")
            aus[schluessel].append(gespeichert)
    felder = einteilung.get("felder") or {}
    if not isinstance(felder, dict):
        raise EinteilungUngueltig([_hinweis(3, "Die angetippten Felder konnten nicht gelesen werden.")])
    for rolle in PRUEF_ROLLEN:
        punkt = felder.get(rolle)
        if punkt is False:
            aus["felder_punkte"][rolle] = False
        elif punkt is None:
            aus["felder_punkte"][rolle] = None
        elif (isinstance(punkt, dict) and _zahl(punkt.get("x")) and _zahl(punkt.get("y"))
              and 0 <= punkt["x"] <= 1 and 0 <= punkt["y"] <= 1 and _seite(seiten, punkt.get("seite")) is not None):
            aus["felder_punkte"][rolle] = {"seite": punkt["seite"], "x": round(float(punkt["x"]), RUNDEN),
                                           "y": round(float(punkt["y"]), RUNDEN)}
        else:
            fehler.append(_hinweis(3, f"Das angetippte Feld „{FELD_NAMEN.get(rolle, 'Name')}“ liegt nicht auf dem "
                                      f"Bericht. Tippe es neu an."))
    fehler = _eindeutig(fehler + _uebersetzen_schwaerz(regeln))
    if fehler:
        raise EinteilungUngueltig(fehler)
    return aus


def _feld_unter_schwarz(seiten: list[Seite], einteilung: dict, verboten: list[str], punkt: dict) -> bool:
    v, extra = _masken_vorlage(seiten, einteilung, verboten)
    maske, _ = masken(v, seiten, extra, eigene_linien(seiten, einteilung))
    m = next((x for x in maske if x.seite == punkt["seite"]), None)
    return m is not None and _unter_schwarz(_feld_rechteck(seiten, punkt), m)


def name_passt(text: str, kunde: Kunde) -> bool:
    """Same tolerant test as the release name search (`pdfweg._name_gefunden`): a last-name part of 3+ letters (else
    a first-name part) found by `name_im_text`."""
    teile = [t for t in norm(kunde.nachname).split() if len(t) >= 3] or \
        [t for t in norm(kunde.vorname).split() if len(t) >= 3]
    return any(name_im_text(t, text) for t in teile)


def _wert_teil(text: str) -> str:
    """The value part of a box like "Pat.ID: 4711" (text after the first colon), else the whole text."""
    _, doppelpunkt, nach = text.partition(":")
    return nach.strip() if doppelpunkt and nach.strip() else text


def _datum(text: str) -> date | None:
    m = vorschlag.DATUM.search(text)
    return parse_datum(m.group(0)) if m else None


def _aktion(art: str, text: str, **mehr) -> dict:
    return {"art": art, "text": text, **mehr}


def _pruefung(art: str, stufe: str, titel: str, was_passiert: str, warum: str, aktionen: list[dict],
              **mehr) -> dict:
    return {"art": art, "stufe": stufe, "titel": titel, "was_passiert": was_passiert, "warum": warum,
            "aktionen": aktionen, **mehr}


def _nummer_statt_name() -> dict:
    return _pruefung("nummer_statt_name", "stopp", "Das ist eine Nummer, kein Name.",
                     "Die App übernimmt sie nicht als Namen.",
                     "Eine Patienten-Nummer verrät die Person beim Labor. Sie gehört unter einen Kasten.",
                     [_aktion("kasten_darueber", "Kasten über diese Nummer legen"),
                      _aktion("anderes_feld", "Anderes Feld antippen")])


def _name_abweichend(kunde: Kunde, gelesen: str) -> dict:
    return _pruefung(
        "name_abweichend", "entscheiden", f"Der angetippte Name passt nicht zu {kunde.kunden_id}.",
        "Ist es dieselbe Person, nur anders geschrieben, merkt sich die App das für diesen Bericht und fragt am Ende "
        "nicht noch einmal. Der Name muss unter Schwarz liegen, denn die Namenssuche erkennt diese Schreibweise nicht.",
        "Ist es ein anderer Mensch, sucht die App beim Schwärzen nach dem falschen Namen.",
        [_aktion("dieselbe_person", "Dieselbe Person, anders geschrieben", geprueft="name_schreibweise"),
         _aktion("anderes_feld", "Anderes Feld antippen"),
         _aktion("falscher_kunde", "Falscher Kunde")],
        im_bericht=gelesen, beim_kunden=kunde.name)


def _geburtsdatum_abweichend(kunde: Kunde, gelesen: date) -> dict:
    return _pruefung(
        "geburtsdatum_abweichend", "stopp", f"Stopp: Das Geburtsdatum passt nicht zu {kunde.kunden_id}.",
        "Die App macht hier nicht weiter. Sie speichert keine Vorlage und gibt nichts frei, bis das geklärt ist.",
        "Die App sucht und schwärzt nur Name und Geburtsdatum des gewählten Kunden. Gehört der Bericht einem anderen "
        "Menschen, bliebe dessen Name für Claude lesbar, und die Auswertung landet in der falschen Akte.",
        [_aktion("bericht_entfernen", "Falscher Kunde – Bericht hier entfernen"),
         _aktion("anderes_datum", "Falsches Datum angetippt – anderes wählen"),
         _aktion("kunde_stimmt", "Der Kunde stimmt – das Datum ist falsch …", geprueft="geburtsdatum_abweichung")],
        im_bericht=f"{gelesen:%d.%m.%Y}", beim_kunden=f"{kunde.geburtsdatum:%d.%m.%Y}")


def _kein_datum(rolle: str) -> dict:
    name = FELD_NAMEN[rolle]
    return _pruefung("kein_datum", "stopp", "Hier steht kein Datum.",
                     f"Die App übernimmt diese Stelle nicht als {name}. Tippe direkt auf das Datum.",
                     f"Über diese Stelle findet die App das {name} in jedem künftigen Bericht dieses Labors. Steht "
                     f"dort kein Datum, findet sie nichts.",
                     [_aktion("anderes_datum", "Anderes Datum antippen")])


def _probendatum_wie_geburtsdatum() -> dict:
    return _pruefung("probendatum_wie_geburtsdatum", "stopp", "Das ist das Geburtsdatum, nicht das Probendatum.",
                     "Die App übernimmt es nicht als Probendatum.",
                     "Das Probendatum geht an Claude, das Geburtsdatum nie.",
                     [_aktion("anderes_datum", "Anderes Datum antippen")])


def _nicht_unter_schwarz(rolle: str) -> dict:
    klein, gross = UNTER_SCHWARZ_ROLLEN[rolle]
    return _pruefung(
        "nicht_unter_schwarz", "stopp", f"{gross} liegt nicht unter Schwarz.",
        f"So bliebe {klein} in jedem Bericht dieses Labors lesbar. „Kasten darüberlegen“ legt jetzt einen Kasten auf "
        f"diese Stelle. Er gilt für jeden künftigen Bericht.",
        "Claude liest alles, was nicht schwarz ist.",
        [_aktion("kasten_darueber", "Kasten darüberlegen"),
         _aktion("kasten_bis_rand", "Kasten bis zum rechten Rand"),
         _aktion("selbst_ziehen", "Selbst ziehen (Schritt 2)", schritt=2)])


def _geburtsdatum_im_feld(seiten: list[Seite], punkt) -> date | None:
    if not isinstance(punkt, dict):
        return None
    _, box = _feld_anker(seiten, punkt)
    return _datum(box.text) if box is not None else None


def feld_pruefen(seiten: list[Seite], einteilung: dict, rolle: str, punkt: dict, kunde: Kunde,
                 verboten: list[str]) -> dict:
    """Step 3: all checks of one tapped field at once (one window per tap). -> {"text", "seite", "bbox",
    "pruefungen"}; an empty list means everything fits. The read text and the customer's data in a check are only
    for the window on this machine - never logged, never stored. Raises `EinteilungUngueltig` if no text is there."""
    if rolle not in PRUEF_ROLLEN:
        raise EinteilungUngueltig([_hinweis(3, "Dieses Feld gibt es nicht. Wähle Name, Geburtsdatum, Probendatum "
                                               "oder Befunddatum.")])
    _, box = _feld_anker(seiten, punkt)
    if box is None:
        raise EinteilungUngueltig([_hinweis(3, "An dieser Stelle steht kein Text. Tippe direkt auf den Text im "
                                               "Bild.")])
    text = box.text
    pruefungen: list[dict] = []
    if rolle == "name":
        if not _BUCHSTABE.search(_wert_teil(text)):
            pruefungen.append(_nummer_statt_name())  # not a name at all: no further checks on it
        else:
            if not name_passt(text, kunde):
                pruefungen.append(_name_abweichend(kunde, text))
                # name and birth date both differ: the same hard stop as a differing birth date
                geb = _geburtsdatum_im_feld(seiten, (einteilung.get("felder") or {}).get("geburtsdatum"))
                if geb is not None and geb != kunde.geburtsdatum:
                    pruefungen.append(_geburtsdatum_abweichend(kunde, geb))
            if not _feld_unter_schwarz(seiten, einteilung, verboten, punkt):
                pruefungen.append(_nicht_unter_schwarz("name"))
    else:
        d = _datum(text)
        if d is None:
            pruefungen.append(_kein_datum(rolle))
        elif rolle == "geburtsdatum":
            if d != kunde.geburtsdatum:
                pruefungen.append(_geburtsdatum_abweichend(kunde, d))
            if not _feld_unter_schwarz(seiten, einteilung, verboten, punkt):
                pruefungen.append(_nicht_unter_schwarz("geburtsdatum"))
        elif rolle == "probendatum" and d == kunde.geburtsdatum:
            pruefungen.append(_probendatum_wie_geburtsdatum())
    return {"text": text, "seite": box.seite,
            "bbox": [round(box.x0, RUNDEN), round(box.y0, RUNDEN), round(box.x1, RUNDEN), round(box.y1, RUNDEN)],
            "pruefungen": pruefungen}
