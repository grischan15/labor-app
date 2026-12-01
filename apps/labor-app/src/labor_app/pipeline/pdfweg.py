"""PDF path per report: apply a redaction template, paint the preview images, run the final checks, release.

State lives in `<dokument>/pdfweg.json`, the preview images in `<dokument>/geschwaerzt_<n>.png`. The release builds
the PDF from exactly these images (hash check) and only after every page was looked at - human in the loop, fail
closed. The table path (`verarbeiten`, `zustand.json`, the document status in the DB) is never touched here.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from PIL import Image

from labor_app import db, kundenkreis
from labor_app.config import Pfade
from labor_app.kunden import claude_ordner
from labor_app.pipeline import leck
from labor_app.pipeline import pdf_fund_text as ft
from labor_app.pipeline import risiko
from labor_app.pipeline import schwaerzen as sw
from labor_app.pipeline import schwaerzung as sz
from labor_app.pipeline import vorschlag
from labor_app.pipeline.boxes import Seite, norm
from labor_app.pipeline.extract import RENDER_DPI, seiten_laden
from labor_app.pipeline.funde import (BEFUNDDATUM, BESCHRIFTUNG_FEHLT, BESCHRIFTUNG_NIRGENDS, LESBARKEIT, NAME_FEHLT,
                                      PROBENDATUM, RAND_NICHT_ERKANNT, SCHWAERZ_TREFFER, ZUGEORDNET, ZUORDNUNG, Fund,
                                      kurz_hash)
from labor_app.pipeline.pruefung import name_im_text, zuordnung_regel
from labor_app.pipeline.verarbeiten import FreigabeGesperrt, auswertung_vorhanden, dokument_ordner
from labor_app.pipeline.vorlage import FELD_ROLLEN, Feld, feld_finden
from labor_app.pipeline.werte import parse_datum

AUSGABE_DPI = 200  # preview images = PDF pages (readable for Claude, reasonable file size)
ZUSTAND = "pdfweg.json"
PROTOKOLL = "pdfweg_protokoll.txt"
VORLAGE_KASTEN_SEITEN = ("erste", "alle", "folge")  # what a box taken from the check page into the template applies to
NUR_HIER = "Der Kasten gilt deshalb nur für diesen Bericht."
CODE_VERDACHT = "code_verdacht"  # detected "code" that may be a false alarm: soft, but blocks while open
CODE_ANTWORTEN = ("schwaerzen", "kein_code")
CODE_MELDUNG = ft.CODE_MELDUNG
SCHLUSSPRUEFUNG = "schlusspruefung"  # hit of the leak search of the written PDF: hard, acceptable per image hash
BESTAETIGEN = "Bitte bestätige das Akzeptieren."
GESPERRT = ("Hier steht Name oder Geburtsdatum – diese Fläche bleibt schwarz. Bestätige, um sie trotzdem "
            "auszuschalten.")
# Birth date differs from the customer's: only with explicit confirmation in the confirm window (decision 5).
ZUORDNUNG_STOPP = ("abweichung", "kein_beleg")
ZUORDNUNG_BESTAETIGEN = ("Bestätige im Fenster, dass der Bericht zu deiner Kundin/deinem Kunden gehört. Ohne diese "
                         "Bestätigung gibt die App nichts frei.")
ZUORDNUNG_OFFEN = ("Das Geburtsdatum im Bericht passt nicht zu deiner Kundin/deinem Kunden. Kläre zuerst, wessen "
                   "Bericht das ist. Erst dann speichert die App die Vorlage.")
# What the wizard may report as checked while tapping (`felder_geprueft`); each settles one check point.
FELDER_GEPRUEFT = ("name_schreibweise", "geburtsdatum_abweichung")
ORTE = ("anlernen", "pruefseite")  # where a confirmation was given (`herkunft`)
GRUENDE = ("labor_vertippt", "kein_beleg")  # optional reason of an assignment confirmation (logged only)
RISIKO_HOCH = ("Du gibst frei mit Risiko hoch. Sieh dir die Punkte an, die du auf deine eigene Prüfung bestätigt "
               "hast, und bestätige die Freigabe im Fenster.")
OHNE_VORLAGE_GESPERRT = ("Dieser Bericht läuft ohne Vorlage. Von hier aus legt die App keine Vorlage an und ändert "
                         "keine. Willst du eine Vorlage, klick auf der Prüfseite „Doch mit Vorlage schwärzen“.")
LINIE_FALSCH = "Die Linie liegt nicht auf der Seite. Zieh die Linie neu."
_DATUM_EINGABE = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s*$")


class RisikoBestaetigen(FreigabeGesperrt):
    """Release with risk "hoch" without the explicit confirmation of the risk window. Carries the risk value."""

    def __init__(self, text: str, risiko_wert: dict):
        super().__init__(text)
        self.risiko = risiko_wert


def _leer() -> dict:
    return {"vorlage": None, "status": "vorlage_fehlt", "extra": [], "ausnahmen": [], "bestaetigt": [],
            "angesehen": [], "bilder_hash": None, "funde": [], "ausgabe": None, "vorschau_einteilung": None,
            "seiten": 0, "kontrolle": None, "kunde_hash": None, "lesung_hash": None,
            "aus": [],  # keys of areas switched off for this report only
            "code_antwort": {},  # key of a suspected code -> "schwaerzen" | "kein_code"
            "aus_bestaetigt": [],  # keys of locked areas switched off with explicit confirmation
            "schluss": [],  # hits of the final check: {"art", "hash"} (hash = image hash they were found for)
            "bestaetigungen": {},  # key -> {"wo": "anlernen" | "pruefseite", "wann": iso} (never a value)
            "bestaetigt_beim_anlernen": {},  # key -> "name_schreibweise" | "geburtsdatum_abweichung"
            "probendatum_eingabe": None,  # {"datum": iso, "lesung_hash"}: typed at the check point
            "neu_gelesen": False,  # the preview was repainted because the report was read again (hint for the page)
            "risiko": None,  # {"stufe", "summe", "posten"}; frozen at the release (plus "eingefroren": iso)
            "kopf_seiten": {},  # str(page) -> header line of this report only ("nur hier"), overrides the template
            "fuss_seiten": {},  # str(page) -> footer line of this report only
            "ohne_vorlage": False,  # this report is redacted without a template (never writes one)
            "felder_punkte": {},  # without a template: role -> tapped point {"seite","x","y"} | False (not printed)
            "vorlage_gewaehlt": False,  # the template was chosen by hand among several fitting ones
            "rand_geprueft": []}  # pages whose line "nur hier" uncovers name / birth date, confirmed


# ---------------------------------------------------------------- state

def _pfad(pfade: Pfade, dokument_id: str) -> Path:
    return dokument_ordner(pfade, dokument_id) / ZUSTAND


def zustand(pfade: Pfade, dokument_id: str) -> dict:
    pfad = _pfad(pfade, dokument_id)
    if not pfad.exists():
        return _leer()
    return {**_leer(), **json.loads(pfad.read_text(encoding="utf-8"))}


def _speichern(pfade: Pfade, dokument_id: str, z: dict) -> None:
    ziel = _pfad(pfade, dokument_id)
    tmp = ziel.with_name(ziel.name + ".tmp")
    tmp.write_text(json.dumps(z, ensure_ascii=False), encoding="utf-8")
    tmp.replace(ziel)


def _offen_fuer_aenderung(pfade: Pfade, dokument_id: str) -> dict:
    z = zustand(pfade, dokument_id)
    if z["status"] == "freigegeben" or z["ausgabe"]:
        raise ValueError("Dieser Bericht ist als PDF schon freigegeben und kann nicht mehr geaendert werden.")
    return z


def _mit_vorlage(pfade: Pfade, dokument_id: str) -> tuple[dict, sz.SchwaerzVorlage]:
    z = _offen_fuer_aenderung(pfade, dokument_id)
    if z["vorlage"] is None:
        raise ValueError("Fuer diesen Bericht gibt es noch keine Schwaerz-Vorlage. Lerne das Schwaerzen zuerst an.")
    return z, sz.SchwaerzVorlage.from_dict(z["vorlage"])


def _protokoll(pfade: Pfade, dokument_id: str, text: str) -> None:
    with open(dokument_ordner(pfade, dokument_id) / PROTOKOLL, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now().isoformat(timespec='seconds')} {text}\n")


def _ort(wo: str) -> str:
    if wo not in ORTE:
        raise ValueError("Unbekannter Ort der Bestätigung.")
    return wo


def _vermerken(z: dict, schluessel: str, wo: str) -> None:
    """Where and when a check point was confirmed (place and time only, never a value)."""
    z["bestaetigungen"] = {**z["bestaetigungen"],
                           schluessel: {"wo": _ort(wo), "wann": datetime.now().isoformat(timespec="seconds")}}


# ---------------------------------------------------------------- helpers

def _kunde(conn, dokument_id: str) -> db.Kunde:
    dok = db.dokument_laden(conn, dokument_id)
    if dok is None:
        raise ValueError("Unbekanntes Dokument.")
    return db.kunde_laden(conn, dok.kunden_id)


def _kunde_hash(k: db.Kunde) -> str:
    return hashlib.sha256(f"{k.kunden_id}|{k.vorname}|{k.nachname}|{k.geburtsdatum.isoformat()}".encode()).hexdigest()


def _datei_hash(pfad: Path) -> str:
    return hashlib.sha256(pfad.read_bytes()).hexdigest()


def _bild_pfade(pfade: Pfade, dokument_id: str, anzahl: int) -> list[Path]:
    ordner = dokument_ordner(pfade, dokument_id)
    return [ordner / f"geschwaerzt_{n}.png" for n in range(1, anzahl + 1)]


def _bilder_hash(bilder: list[Path]) -> str | None:
    h = hashlib.sha256()
    for p in bilder:
        if not p.is_file():
            return None
        h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def _bild_hashes(bilder: list[Path]) -> list[str | None]:
    """Hash per preview image (None: missing), to tell which pages a repaint changed."""
    return [hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None for p in bilder]


def _kasten_dict(k: sz.Kasten) -> dict:
    return asdict(k)


def verbotene_werte(kunde: db.Kunde) -> list[str]:
    """Patient data of this customer that must never become a label or anchor text. Single source for both
    wizards and the PDF path."""
    teile = [t for t in re.split(r"[\s\-'’]+", f"{kunde.vorname} {kunde.nachname}") if t]
    g = kunde.geburtsdatum
    vor = [t[0] for t in re.split(r"[\s\-'’]+", kunde.vorname) if t]
    nach = [t[0] for t in re.split(r"[\s\-'’]+", kunde.nachname) if t]
    initialen = []
    if vor and nach:
        for a in (vor, vor[:1]):
            for b in (nach, nach[:1], nach[-1:]):
                for reihe in (a + b, b + a):
                    if len(reihe) >= 2:
                        initialen += ["".join(reihe), " ".join(reihe), ".".join(reihe) + ".", ". ".join(reihe) + "."]
    werte = [kunde.vorname, kunde.nachname, *teile, *initialen, kunde.kunden_id[8:11],
             g.strftime("%d.%m.%Y"), g.strftime("%d.%m.%y"), g.isoformat()]
    return list(dict.fromkeys(w for w in werte if w.strip()))


def _beschriftungen_pruefen(v: sz.SchwaerzVorlage, kunde: db.Kunde) -> None:
    """Every label and recognition text of the template must be free of this customer's data - before it is used
    for a preview and before it is saved. The message never repeats the text (it could be the patient's name)."""
    verboten = verbotene_werte(kunde)
    texte = [*v.signatur, *(f.anker for f in v.felder), *(k.anker for k in v.kopfzonen),
             *(k.anker for k in [*v.kaesten, *v.freigaben]), *(r.anker for r in v.raender)]
    if any(t.strip() and not vorschlag.anker_ok(t, verboten, mindest=1) for t in texte):
        raise ValueError("Eine Beschriftung oder ein Erkennungsmerkmal enthaelt Daten der Kundin/des Kunden (Name, "
                         "Kuerzel oder Geburtsdatum). Waehle dafuer einen festen Text des Labors, der in jedem Bericht "
                         "gleich ist.")


def felder_lesen(felder: list[Feld], seiten: list[Seite]) -> dict[str, str]:
    """Same reading as `vorlage.felder_lesen` (label + value right of it), for the fields of a redaction template."""
    ergebnis: dict[str, str] = {}
    for f in felder:
        gefunden = feld_finden(seiten, f.anker)
        if gefunden is not None:
            ergebnis[f.rolle] = gefunden[0]
    return ergebnis


def _rand_hier(z: dict) -> dict[int, dict]:
    """Lines of this report only (`kopf_seiten`, `fuss_seiten`) as `sz.masken` takes them: page -> {kopf, fuss}."""
    aus: dict[int, dict] = {}
    for art in ("kopf", "fuss"):
        for k, w in (z.get(f"{art}_seiten") or {}).items():
            try:
                n = int(k)
            except (TypeError, ValueError):
                continue
            if isinstance(w, (int, float)) and not isinstance(w, bool):
                aus.setdefault(n, {"kopf": None, "fuss": None})[art] = float(w)
    return aus


def _felder_einzel(z: dict, v: sz.SchwaerzVorlage, seiten: list[Seite]) -> dict[str, str]:
    """Without a template: the dates under the tapped points (`felder_punkte`), on top of what the fields taken over
    from a template read. A role marked "not printed" (False) reads nothing."""
    from labor_app.pipeline import assistent  # local: the wizard module is a layer above
    felder = felder_lesen(v.felder, seiten)
    for rolle, punkt in (z.get("felder_punkte") or {}).items():
        if rolle not in FELD_ROLLEN:
            continue
        if punkt is False:
            felder.pop(rolle, None)
        elif isinstance(punkt, dict):
            try:
                d = assistent.getipptes_datum(seiten, punkt)
            except (KeyError, TypeError, ValueError, IndexError):
                d = None
            if d is None:
                felder.pop(rolle, None)
            else:
                felder[rolle] = f"{d:%d.%m.%Y}"
    return felder


def _feld_erwartet(z: dict, v: sz.SchwaerzVorlage, rolle: str) -> bool:
    """Is a date of this role expected? With a template: it has the field. Without: unless marked "not printed";
    the optional sample report date only when tapped (or taken over)."""
    vorlage_hat = any(f.rolle == rolle for f in v.felder)
    if not z.get("ohne_vorlage"):
        return vorlage_hat
    punkt = (z.get("felder_punkte") or {}).get(rolle)
    if punkt is False:
        return False
    if rolle == "befunddatum":
        return isinstance(punkt, dict) or vorlage_hat
    return True  # fail closed: not answered yet counts as expected


def _ohne_name_z(z: dict, v: sz.SchwaerzVorlage) -> bool:
    """The report prints no patient name: the template says so, or (without a template) the name was marked
    "not printed"."""
    if z.get("ohne_vorlage"):
        punkte = z.get("felder_punkte") or {}
        if "name" in punkte:
            return punkte["name"] is False
    return _ohne_name(v)


def _name_gefunden(seiten: list[Seite], kunde: db.Kunde) -> bool:
    text = " ".join(b.text for s in seiten for b in s.boxes)
    teile = [t for t in norm(kunde.nachname).split() if len(t) >= 3] or \
        [t for t in norm(kunde.vorname).split() if len(t) >= 3]
    return any(name_im_text(t, text) for t in teile)


def _skaliert(pfad: Path) -> Image.Image:
    with Image.open(pfad) as b:
        quelle_dpi = float((b.info.get("dpi") or (RENDER_DPI, RENDER_DPI))[0]) or RENDER_DPI
        bild = b.convert("RGB")
    if abs(quelle_dpi - AUSGABE_DPI) > 1:
        faktor = AUSGABE_DPI / quelle_dpi
        bild = bild.resize((max(1, round(bild.width * faktor)), max(1, round(bild.height * faktor))), Image.LANCZOS)
    return bild


# ---------------------------------------------------------------- preview

def _teil_moeglich(pfade: Pfade, conn, dokument_id: str, z: dict, v: sz.SchwaerzVorlage, anzahl: int) -> bool:
    """A partial repaint may only build on a preview that is still exactly what was checked: same template and
    same reading, same customer, untouched images. Otherwise every page is painted again."""
    k = z["kontrolle"]
    if (k is None or not z["bilder_hash"] or z["seiten"] != anzahl
            or not gleiche_vorlage(z["vorlage"], v.to_dict())
            or not all(isinstance(k.get(f), list) and len(k[f]) == anzahl for f in ("lesbar", "codes", "flaechen"))
            or not isinstance(k.get("treffer"), list)):
        return False
    return _vorschau_aktuell(pfade, conn, dokument_id, z) is None


# ---------------------------------------------------------------- switchable areas

def _code_normal(c) -> dict:
    """Stored code hit; old states kept bare rectangles (those were always blacked out = safe QR)."""
    if isinstance(c, dict):
        return {"rechteck": [float(x) for x in c["rechteck"]], "sicher": bool(c.get("sicher", True)),
                "art": str(c.get("art", "qr"))}
    return {"rechteck": [float(x) for x in c], "sicher": True, "art": "qr"}


def _codes_normal(liste) -> list[dict]:
    return [_code_normal(c) for c in (liste or [])]


def _gleiche_codes(a: list[dict], b: list[dict]) -> bool:
    def form(liste):
        return [([round(x, 6) for x in c["rechteck"]], c["sicher"], c["art"]) for c in liste]
    return form(a) == form(b)


def _flaechen_leeren(z: dict) -> None:
    """Area keys are only stable for the same template, report boxes, physician setting and reading."""
    z["aus"], z["code_antwort"], z["aus_bestaetigt"] = [], {}, []


def _code_eintraege_leeren(z: dict, seite: int) -> None:
    _eintraege_leeren(z, f"{seite}|code|")


def _seite_leeren(z: dict, seite: int) -> None:
    """Switches of one page only (a new box there can shift its area keys); the other pages keep theirs."""
    _eintraege_leeren(z, f"{seite}|")


def _eintraege_leeren(z: dict, vorsilbe: str) -> None:
    z["aus"] = [s for s in z["aus"] if not s.startswith(vorsilbe)]
    z["aus_bestaetigt"] = [s for s in z["aus_bestaetigt"] if not s.startswith(vorsilbe)]
    z["code_antwort"] = {s: a for s, a in z["code_antwort"].items() if not s.startswith(vorsilbe)}


def _ueberlappt(a, b) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 0 and min(a[3], b[3]) - max(a[1], b[1]) > 0


def _gesperrt(f: sz.Flaeche, sperr_bboxen: list[list[float]]) -> bool:
    """Name or birth date of the customer (same hit logic as check A) lies under this area."""
    return any(_ueberlappt(f.rechteck, b) for b in sperr_bboxen)


def _an(z: dict, e: dict) -> bool:
    """Is this area black? Locked areas unless switched off with confirmation (`aus_bestaetigt`); a suspected code
    only when answered "schwaerzen"."""
    if e["gesperrt"]:
        if e["schluessel"] not in z["aus_bestaetigt"]:
            return True
        if not e["verdacht"]:
            return False
    if e["verdacht"]:
        return z["code_antwort"].get(e["schluessel"]) == "schwaerzen"
    return e["schluessel"] not in z["aus"]


def _als_flaeche(e: dict) -> sz.Flaeche:
    return sz.Flaeche(e["schluessel"], e["art"], tuple(e["rechteck"]))


def flaechen(pfade: Pfade, dokument_id: str) -> list[list[dict]]:
    """Per page the areas of the current preview: key, kind, rectangle, whether black, locked, suspected code.
    Old states without stored areas show none (nothing switchable until the next preview)."""
    z = zustand(pfade, dokument_id)
    k = z["kontrolle"]
    gespeichert = k.get("flaechen") if isinstance(k, dict) else None
    if not isinstance(gespeichert, list) or len(gespeichert) != z["seiten"]:
        return [[] for _ in range(z["seiten"])]
    return [[{"schluessel": e["schluessel"], "art": e["art"], "rechteck": list(e["rechteck"]), "an": _an(z, e),
              "gesperrt": bool(e["gesperrt"]), "verdacht": bool(e["verdacht"])} for e in seite]
            for seite in gespeichert]


def _flaeche_suchen(z: dict, schluessel: str) -> dict:
    k = z["kontrolle"]
    for seite in (k.get("flaechen") or []) if isinstance(k, dict) else []:
        for e in seite:
            if e["schluessel"] == schluessel:
                return e
    raise ValueError("Diese Fläche gibt es nicht (mehr). Lade die Seite neu.")


def _seite_aus_schluessel(schluessel: str) -> int:
    return int(schluessel.split("|", 1)[0])


def _sperre_setzen(z: dict, schluessel: str, aus: bool) -> None:
    """Locked area: remember (or forget) that it was switched off with explicit confirmation."""
    ohne = [s for s in z["aus_bestaetigt"] if s != schluessel]
    z["aus_bestaetigt"] = [*ohne, schluessel] if aus else ohne


def flaeche_schalten(pfade: Pfade, conn, dokument_id: str, schluessel: str, bestaetigt: bool = False,
                     wo: str = "pruefseite") -> str:
    """Switch one area off or on for this report only (never the template). A suspected code gets its answer:
    switching it on = "schwaerzen", off = "kein_code". A locked area (name or birth date below it, or unreadable
    page) only goes off with `bestaetigt=True`; switching it on again needs no confirmation. Only the area's page is
    painted and checked again - a now visible customer value comes back as a hit of the final check."""
    _ort(wo)
    z, v = _mit_vorlage(pfade, dokument_id)
    e = _flaeche_suchen(z, schluessel)
    an = _an(z, e)
    if e["gesperrt"]:
        if an and not bestaetigt:
            raise ValueError(GESPERRT)
        _sperre_setzen(z, schluessel, an)
        if an:
            _vermerken(z, schluessel, wo)
    if e["verdacht"]:
        z["code_antwort"] = {**z["code_antwort"], schluessel: "kein_code" if an else "schwaerzen"}
        _vermerken(z, f"{CODE_VERDACHT}|{schluessel}", wo)
    elif e["gesperrt"]:
        pass  # state lives in `aus_bestaetigt` only
    elif schluessel in z["aus"]:
        z["aus"] = [s for s in z["aus"] if s != schluessel]
    else:
        z["aus"] = [*z["aus"], schluessel]
    zusatz = " (bestaetigt)" if e["gesperrt"] and an else ""
    _protokoll(pfade, dokument_id, f"flaeche {schluessel} {'an' if _an(z, e) else 'aus'}{zusatz}")
    return _vorschau(pfade, conn, dokument_id, z, v, seiten={_seite_aus_schluessel(schluessel)})


def code_antwort_setzen(pfade: Pfade, conn, dokument_id: str, schluessel: str, antwort: str,
                        bestaetigt: bool = False, wo: str = "pruefseite") -> str:
    """Answer to a suspected code: "schwaerzen" (black) or "kein_code" (stays visible). Only for this report.
    On a locked area "kein_code" needs `bestaetigt=True`."""
    if antwort not in CODE_ANTWORTEN:
        raise ValueError("Unbekannte Antwort. Wähle „Schwärzen“ oder „Kein Code“.")
    _ort(wo)
    z, v = _mit_vorlage(pfade, dokument_id)
    e = _flaeche_suchen(z, schluessel)
    if not e["verdacht"]:
        raise ValueError("Diese Fläche ist kein fraglicher Code.")
    zusatz = ""
    if e["gesperrt"]:
        if antwort == "kein_code" and not bestaetigt:
            raise ValueError(GESPERRT)
        _sperre_setzen(z, schluessel, antwort == "kein_code")
        zusatz = " (bestaetigt)" if antwort == "kein_code" else ""
        if antwort == "kein_code":
            _vermerken(z, schluessel, wo)
    z["code_antwort"] = {**z["code_antwort"], schluessel: antwort}
    _vermerken(z, f"{CODE_VERDACHT}|{schluessel}", wo)
    _protokoll(pfade, dokument_id, f"code {schluessel} {antwort}{zusatz}")
    return _vorschau(pfade, conn, dokument_id, z, v, seiten={_seite_aus_schluessel(schluessel)})


def _malen(s: Seite, m: sz.SeitenMaske, bild: Image.Image, z: dict, eintraege: list[dict], kunde: db.Kunde):
    """Paint one page from its switched-on areas and run checks A and B on it."""
    wirksam = [_als_flaeche(e) for e in eintraege if _an(z, e)]
    maske = sw.maske_bauen(wirksam, m.frei, bild.width, bild.height)
    ergebnis = sw.anwenden(bild, maske)
    a = sw.endkontrolle_a(s, maske, kunde)
    b, ok = sw.endkontrolle_b(ergebnis, s.nr, kunde)
    return maske, ergebnis, a, b, ok


def _vorschau(pfade: Pfade, conn, dokument_id: str, z: dict, v: sz.SchwaerzVorlage,
              seiten: set[int] | None = None) -> str:
    """Paint the preview images for template `v` plus the report's own boxes in `z`, run checks A and B, store
    the raw check results and recompute the check points. `seiten` (0-based page indexes): repaint and re-check
    only these pages, the results of the other pages stay; None = all pages. The repainted pages lose `angesehen`,
    the image hash always covers every page. The report's own lines (`kopf_seiten`/`fuss_seiten`) override the
    template's header/footer of their page; without a template the dates come from the tapped points."""
    einzel = bool(z.get("ohne_vorlage"))
    fehler = v.validieren(einzel=einzel)
    if fehler:
        raise ValueError(" ".join(fehler))
    kunde = _kunde(conn, dokument_id)
    _beschriftungen_pruefen(v, kunde)
    ordner = dokument_ordner(pfade, dokument_id)
    seiten_pfad = ordner / "seiten.json"
    lesung = seiten_laden(seiten_pfad)
    extra = [sz._kasten_aus_dict(k, "Kasten")[0] for k in z["extra"]]
    alt = z["kontrolle"]
    if seiten is not None and not _teil_moeglich(pfade, conn, dokument_id, z, v, len(lesung)):
        seiten = None
    # Switched areas only stay valid for the same template and the same reading (keys would point elsewhere).
    lesung_hash = _datei_hash(seiten_pfad)
    if not gleiche_vorlage(z["vorlage"], v.to_dict()) or (z["lesung_hash"] and z["lesung_hash"] != lesung_hash):
        _flaechen_leeren(z)
    alte_codes = alt.get("codes") if isinstance(alt, dict) else None
    alte_flaechen = alt.get("flaechen") if isinstance(alt, dict) else None
    neu = set(range(len(lesung))) if seiten is None else {n for n in seiten if 0 <= n < len(lesung)}
    angesehen = [] if seiten is None else [n for n in z["angesehen"] if n not in neu]
    # Invalidate first: a crash halfway leaves no preview that a release could accept. Any repaint also voids the
    # wizard's proof (`vorschau_einteilung`); only `vorlage_einlernen` sets it again after its own preview.
    z.update(vorlage=v.to_dict(), angesehen=angesehen, bilder_hash=None, kontrolle=None, seiten=len(lesung), funde=[],
             vorschau_einteilung=None)
    _speichern(pfade, dokument_id, z)
    bilder = _bild_pfade(pfade, dokument_id, len(lesung))
    if seiten is None:
        for datei in ordner.glob("geschwaerzt_*.png"):
            datei.unlink()
    else:
        for n in neu:
            bilder[n].unlink(missing_ok=True)
    masken, hinweise = sz.masken(v, lesung, extra, _rand_hier(z))
    treffer: list[dict] = [] if seiten is None else [t for t in alt["treffer"] if t["seite"] not in neu]
    lesbar: list[bool] = [True] * len(lesung) if seiten is None else list(alt["lesbar"])
    codes: list[list[dict]] = ([[] for _ in lesung] if seiten is None
                               else [_codes_normal(c) for c in alt["codes"]])
    flaechen_je_seite: list[list[dict]] = [[] for _ in lesung] if seiten is None else list(alt["flaechen"])
    for i, (s, m, ziel) in enumerate(zip(lesung, masken, bilder)):
        if i not in neu:
            continue
        bild = _skaliert(ordner / s.bild)
        gefunden = sw.codes_finden(bild)
        neue_codes = [{"rechteck": [float(x) for x in c.rechteck], "sicher": bool(c.sicher), "art": c.art}
                      for c in gefunden]
        vorher = (alte_codes[i] if isinstance(alte_codes, list) and len(alte_codes) == len(lesung)
                  and isinstance(alte_flaechen, list) and len(alte_flaechen) == len(lesung) else None)
        if vorher is None or not _gleiche_codes(_codes_normal(vorher), neue_codes):
            _code_eintraege_leeren(z, s.nr)  # fail closed: safe codes black again, suspected codes open again
        alle = [*m.flaechen, *(sz.Flaeche(f"{s.nr}|code|{j}", "code", c.rechteck) for j, c in enumerate(gefunden))]
        verdacht = [False] * len(m.flaechen) + [not c.sicher for c in gefunden]
        sperre = [t.bbox for t in sw._treffer(s.boxes, s.nr, kunde, "lesung")]
        eintraege = [{"schluessel": f.schluessel, "art": f.art, "rechteck": [float(x) for x in f.rechteck],
                      "gesperrt": _gesperrt(f, sperre), "verdacht": vd} for f, vd in zip(alle, verdacht)]
        maske, ergebnis, a, b, ok = _malen(s, m, bild, z, eintraege, kunde)
        if not ok:  # unreadable page: nothing may stay switched off there (locked = always black)
            war_aus = any(not _an(z, e) for e in eintraege)
            for e in eintraege:
                e["gesperrt"] = True
            if war_aus:
                maske, ergebnis, a, b, ok = _malen(s, m, bild, z, eintraege, kunde)
        ergebnis.save(ziel, "PNG", dpi=(AUSGABE_DPI, AUSGABE_DPI))
        treffer += [{**asdict(t), "schluessel": t.schluessel, "ausnahme_moeglich": t.ausnahme_moeglich} for t in a + b]
        lesbar[i] = ok
        codes[i] = neue_codes
        flaechen_je_seite[i] = eintraege
    treffer.sort(key=lambda t: t["seite"])  # same order as a full repaint (stable within a page)
    z.update(
        bilder_hash=_bilder_hash(bilder),
        kunde_hash=_kunde_hash(kunde),
        lesung_hash=lesung_hash,
        kontrolle={"treffer": treffer, "lesbar": lesbar, "hinweise": hinweise, "codes": codes,
                   "flaechen": flaechen_je_seite,
                   "felder": _felder_einzel(z, v, lesung) if einzel else felder_lesen(v.felder, lesung),
                   "name_gefunden": _name_gefunden(lesung, kunde)},
    )
    _speichern(pfade, dokument_id, z)
    return _neu_pruefen(pfade, conn, dokument_id)


def _fund(art: str, texte: dict, seite: int | None = None, bbox=None, hart: bool = False, rolle: str | None = None,
          schluessel: str | None = None, ausnahme_moeglich: bool = False, flaeche: str | None = None,
          regel: str | None = None, gewicht: int | None = None, kasten: int | None = None,
          meldung: str | None = None) -> dict:
    """One check point of the PDF path: the old keys plus stage, title, "Was passiert", "Warum", actions, origin
    and risk weight (weight it adds when confirmed instead of fixed). The key never contains a value."""
    f = Fund(art, meldung or ft.meldung(texte), rolle=rolle, seite=seite, bbox=bbox, hart=hart, regel=regel)
    return {**f.to_dict(), "schluessel": schluessel or f.schluessel, "ausnahme_moeglich": ausnahme_moeglich,
            "flaeche": flaeche, "kasten": kasten, **texte, "herkunft": None,
            "gewicht": risiko.gewicht(art, regel) if gewicht is None else gewicht}


def _schluss_schluessel(art: str, bilder_hash: str | None) -> str:
    return f"{SCHLUSSPRUEFUNG}|{art}|{bilder_hash}"


_ANKER_IM_TEXT = re.compile(r"Beschriftung ['„‚\"](.+?)['“‘\"] ")


def _beschriftung_fund(h: dict, v: sz.SchwaerzVorlage, lesung: str) -> dict:
    """A label of a template box was not found on a page. The label comes from the template (checked against the
    customer's data), the key from the hint text (no customer data either)."""
    kasten = h.get("kasten")
    kasten = kasten if isinstance(kasten, int) and not isinstance(kasten, bool) and 0 <= kasten < len(v.kaesten) \
        else None
    freigabe = kasten is None and "freigegebene" in h["text"]
    if kasten is not None:
        anker = v.kaesten[kasten].anker
    else:
        m = _ANKER_IM_TEXT.search(h["text"])
        anker = m[1] if m else None
    texte = ft.beschriftung_fehlt(h["seite"], anker, kasten, freigabe, h["text"])
    return _fund(BESCHRIFTUNG_FEHLT, texte, seite=h["seite"], kasten=kasten,
                 schluessel=f"{BESCHRIFTUNG_FEHLT}|{h['seite']}|{kurz_hash(h['text'] + '|' + lesung)}")


def _rand_fund(h: dict, z: dict, lesung: str) -> dict:
    """No learned header/footer kind recognised on a page: the largest margin is black, the page needs a look.
    Bound to page and reading (a new reading asks again); the key carries no value."""
    seite = h["seite"]
    texte = ft.rand_nicht_erkannt(seite, bool(h.get("kopf")), bool(h.get("fuss")),
                                  ausweg=not z.get("ohne_vorlage"))
    return _fund(RAND_NICHT_ERKANNT, texte, seite=seite, schluessel=f"{RAND_NICHT_ERKANNT}|{seite}|{lesung}")


def _nirgends_fund(h: dict, v: sz.SchwaerzVorlage, lesung: str) -> dict:
    """A template box "only where X is" found X on no page, so it is black nowhere. The label comes from the
    template (checked against the customer's data); the key holds only a hash."""
    kasten = h.get("kasten")
    if not (isinstance(kasten, int) and not isinstance(kasten, bool) and 0 <= kasten < len(v.kaesten)):
        kasten = None
    anker = v.kaesten[kasten].anker if kasten is not None else ""
    texte = ft.beschriftung_nirgends(anker, kasten if kasten is not None else -1)
    return _fund(BESCHRIFTUNG_NIRGENDS, texte, kasten=kasten,
                 schluessel=f"{BESCHRIFTUNG_NIRGENDS}|{kasten}|{kurz_hash(anker + '|' + lesung)}")


def _ohne_name(v: sz.SchwaerzVorlage) -> bool:
    """Template says this lab prints no patient name (`ohne_name`, added by the wizard; older templates: False)."""
    return bool(getattr(v, "ohne_name", False))


def _probendatum_eingabe(z: dict) -> date | None:
    """Sample date typed at the check point, valid only for the reading it was typed for."""
    e = z.get("probendatum_eingabe")
    if not isinstance(e, dict) or not z["lesung_hash"] or e.get("lesung_hash") != z["lesung_hash"]:
        return None
    try:
        return date.fromisoformat(e["datum"])
    except (KeyError, TypeError, ValueError):
        return None


def _probendatum(z: dict) -> date | None:
    """Sample date of the output: the one read from the report, else the one typed at the check point."""
    gelesen = parse_datum(((z["kontrolle"] or {}).get("felder") or {}).get("probendatum") or "")
    return gelesen or _probendatum_eingabe(z)


def _zuordnung_funde(z: dict, v: sz.SchwaerzVorlage, kunde: db.Kunde) -> list[dict]:
    """Whose report is it: name and birth date (pflichtfelder spec + design section 5).

    Keys are bound to customer and reading (`bindung`) and to the read birth date as a hash, never in plain text:
    a confirmation expires when the customer data or the reading change (fail closed)."""
    k = z["kontrolle"]
    bindung = kurz_hash(f"{z['kunde_hash']}|{z['lesung_hash']}")
    name_ok = bool(k["name_gefunden"])
    ohne_name = _ohne_name_z(z, v)
    geb_feld = _feld_erwartet(z, v, "geburtsdatum")
    geb_text = (k["felder"] or {}).get("geburtsdatum")
    regel = zuordnung_regel(geb_text, kunde)
    if regel is None:
        geb = "passt" if geb_text else ("fehlt" if geb_feld else "kein_feld")
    else:
        geb = regel
    datum_schluessel = kurz_hash(f"{norm(geb_text or '')}|{bindung}")
    if geb == "passt":
        if name_ok:
            return []
        f = _fund(ZUGEORDNET, ft.zugeordnet(ohne_name), schluessel=f"{ZUGEORDNET}|{bindung}", gewicht=0)
        f["status"] = "erledigt"
        return [f]
    if geb == "abweichung":
        r = "abweichung" if name_ok else "kein_beleg"
        return [_fund(ZUORDNUNG, ft.zuordnung(r, name_ok), regel=r, schluessel=f"{ZUORDNUNG}|{r}|{datum_schluessel}")]
    if geb in ("unlesbar", "fehlt"):
        r = "unlesbar" if geb == "unlesbar" else "kein_geburtsdatum"
        gewicht = risiko.gewicht(ZUORDNUNG, r if name_ok else "ohne_namensbeleg")
        return [_fund(ZUORDNUNG, ft.zuordnung(r, name_ok), regel=r, gewicht=gewicht,
                      schluessel=f"{ZUORDNUNG}|{r}|{datum_schluessel}")]
    # The template reads no birth date: only the name can show whose report it is.
    if name_ok:
        return []
    return [_fund(NAME_FEHLT, ft.name_fehlt(beides_fehlt=ohne_name), regel="ohne_datum",
                  schluessel=f"{NAME_FEHLT}|ohne_datum|{bindung}")]


def _funde(z: dict, v: sz.SchwaerzVorlage, kunde: db.Kunde) -> list[dict]:
    k = z["kontrolle"]
    lesung = (z["lesung_hash"] or "")[:12]
    funde: list[dict] = []
    for t in k["treffer"]:  # old states stored ausnahme_moeglich=False for birth dates: every hit is acceptable now
        funde.append(_fund(SCHWAERZ_TREFFER, ft.schwaerz_treffer(t["seite"], t["art"], t.get("quelle")), t["seite"],
                           t["bbox"], hart=True, rolle=t["art"], schluessel=t["schluessel"], ausnahme_moeglich=True))
    for e in z["schluss"]:  # only for exactly the images the final check ran on
        if z["bilder_hash"] and e.get("hash") == z["bilder_hash"]:
            funde.append(_fund(SCHLUSSPRUEFUNG, ft.schlusspruefung(e["art"]), hart=True, rolle=e["art"],
                               schluessel=_schluss_schluessel(e["art"], e["hash"]), ausnahme_moeglich=True))
    for nr, ok in enumerate(k["lesbar"]):
        if not ok:
            funde.append(_fund(LESBARKEIT, ft.lesbarkeit(nr), seite=nr, schluessel=f"{LESBARKEIT}|{nr}|{lesung}"))
    for h in k["hinweise"]:
        if h.get("art") == RAND_NICHT_ERKANNT:
            funde.append(_rand_fund(h, z, lesung))
        elif h.get("art") == BESCHRIFTUNG_NIRGENDS:
            funde.append(_nirgends_fund(h, v, lesung))
        else:
            funde.append(_beschriftung_fund(h, v, lesung))
    for seite in k.get("flaechen") or []:
        for e in seite:
            if e["verdacht"]:
                nr = _seite_aus_schluessel(e["schluessel"])
                funde.append(_fund(CODE_VERDACHT, ft.code_verdacht(nr, bool(e["gesperrt"])), seite=nr,
                                   bbox=list(e["rechteck"]), schluessel=f"{CODE_VERDACHT}|{e['schluessel']}",
                                   flaeche=e["schluessel"], meldung=CODE_MELDUNG))
    funde += _zuordnung_funde(z, v, kunde)
    felder = k["felder"]
    if parse_datum(felder.get("probendatum") or "") is None and _probendatum_eingabe(z) is None:
        funde.append(_fund(PROBENDATUM, ft.probendatum(), schluessel=f"{PROBENDATUM}|{lesung}"))
    if _feld_erwartet(z, v, "befunddatum") and parse_datum(felder.get("befunddatum") or "") is None:
        funde.append(_fund(BEFUNDDATUM, ft.befunddatum(), schluessel=f"{BEFUNDDATUM}|{lesung}"))
    ausnahmen, bestaetigt = set(z["ausnahmen"]), set(z["bestaetigt"])
    anlernen = z["bestaetigt_beim_anlernen"]
    for f in funde:
        if f["status"] != "offen":  # settled by itself (stage "erledigt")
            continue
        if f["art"] == CODE_VERDACHT:  # settled only by an answer, never by a confirmation
            if f["flaeche"] in z["code_antwort"]:
                f["status"] = "bestaetigt"
        elif f["hart"] and f["ausnahme_moeglich"] and f["schluessel"] in ausnahmen:
            f["status"] = "ausnahme"
        elif not f["hart"] and f["art"] != PROBENDATUM and f["schluessel"] in bestaetigt:
            f["status"] = "bestaetigt"
        if f["status"] != "offen":
            f["herkunft"] = (z["bestaetigungen"].get(f["schluessel"], {}).get("wo")
                             or ("anlernen" if f["schluessel"] in anlernen else "pruefseite"))
            if anlernen.get(f["schluessel"]) == "name_schreibweise":
                f["gewicht"] = risiko.gewicht("name_schreibweise")
    return funde


def _risiko_posten(z: dict, funde: list[dict]) -> list[dict]:
    """What was confirmed instead of fixed: confirmed / accepted check points (a code answered "schwaerzen" is
    fixed) and locked areas that are switched off. Kind, rule, page, weight, key, time, place - no value."""
    posten = []
    for f in funde:
        if f["status"] not in ("bestaetigt", "ausnahme"):
            continue
        if f["art"] == CODE_VERDACHT and z["code_antwort"].get(f["flaeche"]) != "kein_code":
            continue
        vermerk = z["bestaetigungen"].get(f["schluessel"], {})
        posten.append({"art": f["art"], "regel": f.get("regel"), "titel": f["titel"], "gewicht": f["gewicht"],
                       "seite": f["seite"], "schluessel": f["schluessel"], "wo": f["herkunft"],
                       "wann": vermerk.get("wann")})
    k = z["kontrolle"]
    for seite in (k.get("flaechen") or []) if isinstance(k, dict) else []:
        for e in seite:
            if e["gesperrt"] and not _an(z, e):
                vermerk = z["bestaetigungen"].get(e["schluessel"], {})
                nr = _seite_aus_schluessel(e["schluessel"])
                posten.append({"art": "aus_bestaetigt", "regel": None,
                               "titel": f"Seite {nr + 1}: Eine Fläche über Name oder Geburtsdatum ist ausgeschaltet.",
                               "gewicht": risiko.gewicht("aus_bestaetigt"), "seite": nr,
                               "schluessel": e["schluessel"], "wo": vermerk.get("wo") or "pruefseite",
                               "wann": vermerk.get("wann")})
    for nr in z.get("rand_geprueft") or []:  # a line "nur hier" that uncovers name / birth date, confirmed
        schluessel = f"{nr}|rand"
        vermerk = z["bestaetigungen"].get(schluessel, {})
        posten.append({"art": "rand_bestaetigt", "regel": None,
                       "titel": f"Seite {nr + 1}: Die Linie nur hier gibt eine Stelle mit Name oder Geburtsdatum frei.",
                       "gewicht": risiko.gewicht("rand_bestaetigt"), "seite": nr, "schluessel": schluessel,
                       "wo": vermerk.get("wo") or "pruefseite", "wann": vermerk.get("wann")})
    return posten


def _neu_pruefen(pfade: Pfade, conn, dokument_id: str) -> str:
    """Recompute check points, status and risk value from the stored check results (no repainting). After the
    release the risk value stays as it was at the release (frozen)."""
    z = zustand(pfade, dokument_id)
    if z["ausgabe"]:
        z["status"] = "freigegeben"
    elif z["vorlage"] is None or z["kontrolle"] is None:
        z["funde"] = []
        z["risiko"] = risiko.leer()
        if z["vorlage"] is not None:
            z["status"] = "pruefen"
    else:
        v = sz.SchwaerzVorlage.from_dict(z["vorlage"])
        z["funde"] = _funde(z, v, _kunde(conn, dokument_id))
        z["risiko"] = risiko.berechnen(_risiko_posten(z, z["funde"]))
        alle_gesehen = set(z["angesehen"]) >= set(range(z["seiten"]))
        offen = any(f["status"] == "offen" for f in z["funde"])
        z["status"] = "bereit" if alle_gesehen and not offen and z["bilder_hash"] else "pruefen"
    _speichern(pfade, dokument_id, z)
    return z["status"]


# ---------------------------------------------------------------- flow

def vorbereiten(pfade: Pfade, conn, dokument_id: str) -> str:
    """Find the one redaction template for this report and paint the preview. The report's own boxes, physician
    switch, exceptions and confirmations stay. A report "Ohne Vorlage" is left alone (no template search); a template
    chosen by hand among several fitting ones stays chosen while it still fits."""
    z = zustand(pfade, dokument_id)
    if z["status"] == "freigegeben" or z["ausgabe"]:
        return "freigegeben"
    if z.get("ohne_vorlage"):
        return z["status"]
    seiten = seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")
    kandidaten = sz.passende(sz.alle_laden(pfade.schwaerz_vorlagen), seiten)
    if z.get("vorlage_gewaehlt") and z["vorlage"] is not None:
        gewaehlt = [k for k in kandidaten if k.name == z["vorlage"].get("name")]
        if len(gewaehlt) == 1:
            return vorschau_erzeugen(pfade, conn, dokument_id, gewaehlt[0])
        z["vorlage_gewaehlt"] = False
        _speichern(pfade, dokument_id, z)
    if len(kandidaten) != 1:
        z.update(vorlage=None, status="vorlage_mehrdeutig" if kandidaten else "vorlage_fehlt", angesehen=[],
                 bilder_hash=None, kontrolle=None, funde=[], seiten=len(seiten))
        _flaechen_leeren(z)
        _speichern(pfade, dokument_id, z)
        return z["status"]
    return vorschau_erzeugen(pfade, conn, dokument_id, kandidaten[0])


def vorschau_erzeugen(pfade: Pfade, conn, dokument_id: str, vorlage: sz.SchwaerzVorlage) -> str:
    return _vorschau(pfade, conn, dokument_id, _offen_fuer_aenderung(pfade, dokument_id), vorlage)


def kasten_hinzufuegen(pfade: Pfade, conn, dokument_id: str, kasten: dict) -> str:
    """Extra box of this report on page `kasten["seite"]` (page index, 0-based), fixed position. Never for a sample
    report: only the template is trained there."""
    if kundenkreis.ist_muster_dokument(conn, dokument_id):
        raise FreigabeGesperrt(kundenkreis.MUSTER_GESPERRT)
    z, v = _mit_vorlage(pfade, dokument_id)
    k = _bericht_kasten(kasten, z["seiten"])
    z["extra"] = [*z["extra"], k]
    _seite_leeren(z, k["nur_seite"])
    return _vorschau(pfade, conn, dokument_id, z, v, seiten={k["nur_seite"]})


def _bericht_kasten(kasten, anzahl: int) -> dict:
    """Box of this report only (`seite` = page index, fixed position) in its stored form (`nur_seite`)."""
    try:
        seite = kasten["seite"] if "seite" in kasten else kasten["nur_seite"]
        k = sz.Kasten(*(float(kasten[s]) for s in ("x0", "y0", "x1", "y1")), nur_seite=seite)
    except (KeyError, TypeError, ValueError):
        raise ValueError("Der Kasten ist unvollstaendig. Zieh ihn neu auf.") from None
    if not isinstance(seite, int) or isinstance(seite, bool) or not 0 <= seite < max(anzahl, 1):
        raise ValueError("Diese Seite gibt es nicht. Zieh den Kasten auf einer Seite des Berichts auf.")
    fehler = k.validieren("Kasten")
    if fehler:
        raise ValueError(" ".join(fehler))
    return _kasten_dict(k)


def kasten_entfernen(pfade: Pfade, conn, dokument_id: str, index: int) -> str:
    z, v = _mit_vorlage(pfade, dokument_id)
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(z["extra"]):
        raise ValueError("Diesen Kasten gibt es nicht.")
    seite = z["extra"][index].get("nur_seite")
    z["extra"] = [k for i, k in enumerate(z["extra"]) if i != index]
    _flaechen_leeren(z)
    betroffen = {seite} if isinstance(seite, int) and not isinstance(seite, bool) else None
    return _vorschau(pfade, conn, dokument_id, z, v, seiten=betroffen)


def _fund_suchen(z: dict, schluessel: str) -> dict:
    fund = next((f for f in z["funde"] if f["schluessel"] == schluessel), None)
    if fund is None:
        raise ValueError("Diesen Punkt gibt es nicht (mehr). Lade die Seite neu.")
    return fund


def ausnahme_setzen(pfade: Pfade, conn, dokument_id: str, schluessel: str, bestaetigt: bool = False,
                    wo: str = "pruefseite") -> str:
    """"Ist kein Kundendatum" of a hard check point (hit of the final checks A/B or of the final check before
    writing): only with explicit confirmation, applies to exactly this check point in this report (the key of a final
    check hit carries the image hash) and is logged in the vault (kind, key and weight, never the value)."""
    _ort(wo)
    z, _ = _mit_vorlage(pfade, dokument_id)
    fund = _fund_suchen(z, schluessel)
    if fund["art"] not in (SCHWAERZ_TREFFER, SCHLUSSPRUEFUNG):
        raise ValueError("Nur Treffer der Endkontrolle lassen sich so annehmen.")
    if not bestaetigt:
        raise ValueError(BESTAETIGEN)
    if schluessel not in z["ausnahmen"]:
        z["ausnahmen"] = [*z["ausnahmen"], schluessel]
        _vermerken(z, schluessel, wo)
        _speichern(pfade, dokument_id, z)
        _protokoll(pfade, dokument_id, f"ausnahme {schluessel} gewicht={fund['gewicht']}")
    return _neu_pruefen(pfade, conn, dokument_id)


def fund_bestaetigen(pfade: Pfade, conn, dokument_id: str, schluessel: str, bestaetigt: bool = False,
                     wo: str = "pruefseite", grund: str | None = None) -> str:
    """Confirm a soft check point for this report only. A differing birth date (stage "stopp") needs the explicit
    confirmation of the confirm window (`bestaetigt=True`); hard hits, suspected codes and a missing sample date are
    never settled this way. Logged with key and weight, never a value."""
    _ort(wo)
    if grund is not None and grund not in GRUENDE:
        raise ValueError("Unbekannter Grund der Bestätigung.")
    z, _ = _mit_vorlage(pfade, dokument_id)
    fund = _fund_suchen(z, schluessel)
    if fund["hart"]:
        raise ValueError("Kundendaten lassen sich so nicht erledigen. Leg einen Kasten darüber oder klick „Ist kein "
                         "Kundendatum“.")
    if fund["art"] == CODE_VERDACHT:
        raise ValueError("Sag der App, ob dort ein Code ist: klick „Schwärzen“ oder „Kein Code“.")
    if fund["art"] == PROBENDATUM:
        raise ValueError("Ohne Probendatum kann der Bericht nicht an Claude. Trag das Datum ein (TT.MM.JJJJ) und klick "
                         "„Übernehmen“.")
    if fund["status"] == "erledigt":
        return _neu_pruefen(pfade, conn, dokument_id)  # settled by itself, nothing to confirm
    if fund["art"] == ZUORDNUNG and fund.get("regel") in ZUORDNUNG_STOPP and not bestaetigt:
        raise ValueError(ZUORDNUNG_BESTAETIGEN)
    if schluessel not in z["bestaetigt"]:
        z["bestaetigt"] = [*z["bestaetigt"], schluessel]
        _vermerken(z, schluessel, wo)
        _speichern(pfade, dokument_id, z)
        zusatz = f" grund={grund}" if grund else ""
        _protokoll(pfade, dokument_id, f"bestaetigt {schluessel} gewicht={fund['gewicht']}{zusatz}")
    return _neu_pruefen(pfade, conn, dokument_id)


def probendatum_eintragen(pfade: Pfade, conn, dokument_id: str, text: str) -> str:
    """Sample date typed at the check point (TT.MM.JJJJ), only while the app could not read one. Valid for this
    report and this reading only; the release names the PDF after it. Never the customer's birth date."""
    z, _ = _mit_vorlage(pfade, dokument_id)
    if not any(f["art"] == PROBENDATUM for f in z["funde"]):
        raise ValueError("Das Probendatum ist schon gelesen. Du musst hier nichts eintragen.")
    m = _DATUM_EINGABE.match(text if isinstance(text, str) else "")
    try:
        datum = date(int(m[3]), int(m[2]), int(m[1])) if m else None
    except ValueError:
        datum = None
    if datum is None:
        raise ValueError("Das ist kein gültiges Datum. Schreib es so: TT.MM.JJJJ, zum Beispiel 03.11.2026.")
    if datum > date.today() or datum.year < 1900:
        raise ValueError("Dieses Datum kann kein Probendatum sein. Prüf es im Original.")
    if datum == _kunde(conn, dokument_id).geburtsdatum:
        raise ValueError("Das ist das Geburtsdatum, nicht das Probendatum. Das Probendatum geht an Claude, das "
                         "Geburtsdatum nie.")
    z["probendatum_eingabe"] = {"datum": datum.isoformat(), "lesung_hash": z["lesung_hash"]}
    _speichern(pfade, dokument_id, z)
    _protokoll(pfade, dokument_id, "probendatum von hand eingetragen")
    return _neu_pruefen(pfade, conn, dokument_id)


def seite_angesehen(pfade: Pfade, conn, dokument_id: str, seite: int) -> str:
    z, _ = _mit_vorlage(pfade, dokument_id)
    if not z["bilder_hash"]:
        raise ValueError("Es gibt noch keine Vorschau fuer diesen Bericht.")
    if not isinstance(seite, int) or isinstance(seite, bool) or not 0 <= seite < z["seiten"]:
        raise ValueError("Diese Seite gibt es nicht.")
    if seite not in z["angesehen"]:
        z["angesehen"] = sorted([*z["angesehen"], seite])
        _speichern(pfade, dokument_id, z)
    return _neu_pruefen(pfade, conn, dokument_id)


def _vorschau_aktuell(pfade: Pfade, conn, dokument_id: str, z: dict) -> str | None:
    """Why the stored preview cannot be trusted any more, or None."""
    if not z["bilder_hash"] or z["kontrolle"] is None:
        return "Es gibt noch keine Vorschau fuer diesen Bericht."
    if _bilder_hash(_bild_pfade(pfade, dokument_id, z["seiten"])) != z["bilder_hash"]:
        return "Die Vorschau-Bilder haben sich seit der Vorschau geaendert. Oeffne die Pruefseite neu."
    if z["kunde_hash"] != _kunde_hash(_kunde(conn, dokument_id)):
        return "Die Kundendaten haben sich seit der Vorschau geaendert. Oeffne die Pruefseite neu."
    seiten_pfad = dokument_ordner(pfade, dokument_id) / "seiten.json"
    if not seiten_pfad.is_file() or _datei_hash(seiten_pfad) != z["lesung_hash"]:
        return "Der Bericht wurde seit der Vorschau neu gelesen. Oeffne die Pruefseite neu."
    return None


def gleiche_vorlage(a: dict | None, b: dict | None) -> bool:
    """Template copy vs. template, ignoring `name`: a rename never makes a preview invalid."""
    if a is None or b is None:
        return a is b
    return {k: w for k, w in a.items() if k != "name"} == {k: w for k, w in b.items() if k != "name"}


def _sichern(ordner: Path, pfad: Path) -> None:
    """Copy the old file to `_alt_<YYYY_MM_DD>/` (never overwrite an earlier backup). The old file stays active until
    the new one replaces it atomically, so a failed write never leaves the lab without a template."""
    if not pfad.exists():
        return
    alt = ordner / f"_alt_{date.today():%Y_%m_%d}"
    alt.mkdir(parents=True, exist_ok=True)
    ziel, n = alt / pfad.name, 2
    while ziel.exists():
        ziel = alt / f"{pfad.stem}_{n}{pfad.suffix}"
        n += 1
    shutil.copy2(pfad, ziel)


def _in_papierkorb(pfade: Pfade, pfad: Path) -> None:
    """Copy the old template into the trash, like `vorlagen_verwaltung.ersetzen`: it can be restored from the page
    "Vorlagen". The old file stays active until the new one replaces it atomically."""
    from labor_app import vorlagen_verwaltung as verwaltung  # local: the management module is a layer above
    if pfad.exists():
        shutil.copy2(pfad, verwaltung._korb_ziel(pfade, "schwaerz", pfad.name))


def _eindeutig(pfade: Pfade, dokument_id: str, neu: sz.SchwaerzVorlage, ersetzt: str | None) -> None:
    """After saving, exactly `neu` must fit this report (otherwise the next report would be ambiguous)."""
    seiten = seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")
    andere = [v for v in sz.alle_laden(pfade.schwaerz_vorlagen)
              if sz.dateiname(v.name) not in {sz.dateiname(neu.name), ersetzt}]
    passend = sz.passende([*andere, neu], seiten)
    if passend != [neu]:
        raise ValueError("Die App koennte diesen Bericht danach nicht eindeutig einer Vorlage zuordnen. Waehle ein "
                         "Erkennungsmerkmal, das nur bei diesem Labor vorkommt und im Bericht auf Seite 1 steht.")


def _felder_geprueft_lesen(felder_geprueft) -> list[str]:
    if not isinstance(felder_geprueft, list) or not all(isinstance(x, str) for x in felder_geprueft):
        raise TypeError("felder_geprueft")
    unbekannt = [x for x in felder_geprueft if x not in FELDER_GEPRUEFT]
    if unbekannt:
        raise ValueError("Die App kennt diese Prüfung beim Antippen nicht. Tippe das Feld noch einmal an.")
    return list(dict.fromkeys(felder_geprueft))


def _anlernen_bestaetigen(pfade: Pfade, conn, dokument_id: str, felder_geprueft: list[str]) -> None:
    """What the wizard checked while tapping settles the matching check point of THIS report: "name_schreibweise"
    the missing name, "geburtsdatum_abweichung" a differing birth date (confirmed in the wizard's confirm window).
    Only if that check point exists right now and the preview was made for the current customer; earlier
    confirmations from tapping are replaced (a field tapped again loses its entry). Never a hard hit."""
    z = zustand(pfade, dokument_id)
    alt = z["bestaetigt_beim_anlernen"]
    bestaetigt = [s for s in z["bestaetigt"] if s not in alt]
    neu: dict[str, str] = {}
    if felder_geprueft and z["kontrolle"] is not None and z["kunde_hash"] == _kunde_hash(_kunde(conn, dokument_id)):
        for f in z["funde"]:
            if f["hart"] or f["status"] == "erledigt" or f["schluessel"] in bestaetigt:
                continue  # hard, settled by itself, or already confirmed elsewhere (stays as it is)
            if "name_schreibweise" in felder_geprueft and f["art"] == NAME_FEHLT:
                neu[f["schluessel"]] = "name_schreibweise"
            elif ("geburtsdatum_abweichung" in felder_geprueft and f["art"] == ZUORDNUNG
                  and f.get("regel") in ZUORDNUNG_STOPP):
                neu[f["schluessel"]] = "geburtsdatum_abweichung"
    for schluessel, art in neu.items():
        bestaetigt.append(schluessel)
        if alt.get(schluessel) != art:
            _vermerken(z, schluessel, "anlernen")
            gewicht = next(f["gewicht"] for f in z["funde"] if f["schluessel"] == schluessel)
            if art == "name_schreibweise":
                gewicht = risiko.gewicht("name_schreibweise")
            _protokoll(pfade, dokument_id, f"bestaetigt {schluessel} gewicht={gewicht} beim anlernen ({art})")
    z.update(bestaetigt=bestaetigt, bestaetigt_beim_anlernen=neu)
    _speichern(pfade, dokument_id, z)


def _linien_lesen(linien: dict, art: str) -> dict[str, float]:
    """{str(page): line} of one art from the wizard; anything else is refused (never a silently dropped line)."""
    roh = linien.get(art) if isinstance(linien, dict) else None
    if not isinstance(roh, dict):
        raise ValueError("Die Linien je Seite konnten nicht gelesen werden.")
    aus: dict[str, float] = {}
    for k, w in roh.items():
        if not str(k).isdigit() or isinstance(w, bool) or not isinstance(w, (int, float)) or not 0 <= w <= 1:
            raise ValueError("Die Linien je Seite konnten nicht gelesen werden.")
        aus[str(int(k))] = float(w)
    return aus


def vorlage_einlernen(pfade: Pfade, conn, dokument_id: str, vorlage_dict: dict, speichern: bool,
                      einteilung_hash: str, felder_geprueft: list[str] | None = None,
                      extra: list[dict] | None = None, linien: dict | None = None) -> str:
    """Wizard: `speichern=False` paints the preview of this template plus the report's own boxes `extra` (boxes
    "only here", format of `kasten_hinzufuegen`) and remembers the layout hash; `speichern=True` saves only the
    template, and only if exactly this layout was previewed and no differing birth date is open (wrong customer: the
    template could learn another person's data). The report boxes stay in the report and never reach the template
    file; on saving None keeps the previewed ones, a list must be exactly them. `felder_geprueft` (see
    `_anlernen_bestaetigen`): on a preview None means none; on saving None keeps what the preview set. `linien`
    (`schwaerz_assistent.rand_hier_aus_einteilung`): on a preview the lines of step 1 the template would not give this
    report by itself become its own lines, so this report is redacted exactly as taught."""
    z = _offen_fuer_aenderung(pfade, dokument_id)
    if z.get("ohne_vorlage"):  # never a template from a report "Ohne Vorlage"
        raise ValueError(OHNE_VORLAGE_GESPERRT)
    v = sz.SchwaerzVorlage.from_dict(vorlage_dict)
    fehler = v.validieren()
    if fehler:
        raise ValueError(" ".join(fehler))
    geprueft = None if felder_geprueft is None else _felder_geprueft_lesen(felder_geprueft)
    bericht_kaesten = None
    if extra is not None:
        if not isinstance(extra, list):
            raise ValueError("Die Kästen nur für diesen Bericht konnten nicht gelesen werden.")
        if extra and kundenkreis.ist_muster_dokument(conn, dokument_id):
            raise FreigabeGesperrt(kundenkreis.MUSTER_GESPERRT)
        anzahl = len(seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json"))
        bericht_kaesten = [_bericht_kasten(k, anzahl) for k in extra]
    if not speichern:
        z.update(extra=bericht_kaesten or [], vorschau_einteilung=None)
        if linien is not None:
            z.update(kopf_seiten=_linien_lesen(linien, "kopf"), fuss_seiten=_linien_lesen(linien, "fuss"))
        _flaechen_leeren(z)
        _vorschau(pfade, conn, dokument_id, z, v)
        z = zustand(pfade, dokument_id)
        z["vorschau_einteilung"] = einteilung_hash
        _speichern(pfade, dokument_id, z)
        _anlernen_bestaetigen(pfade, conn, dokument_id, geprueft or [])
        return _neu_pruefen(pfade, conn, dokument_id)
    if (not einteilung_hash or einteilung_hash != z["vorschau_einteilung"] or not gleiche_vorlage(z["vorlage"], v.to_dict())
            or (bericht_kaesten is not None and bericht_kaesten != z["extra"])):
        raise FreigabeGesperrt("Sieh dir zuerst die Vorschau genau dieser Einteilung an.")
    grund = _vorschau_aktuell(pfade, conn, dokument_id, z)
    if grund:
        raise FreigabeGesperrt(grund)
    if geprueft is not None:
        _anlernen_bestaetigen(pfade, conn, dokument_id, geprueft)
    _neu_pruefen(pfade, conn, dokument_id)
    z = zustand(pfade, dokument_id)
    if any(f["art"] == ZUORDNUNG and f.get("regel") in ZUORDNUNG_STOPP and f["status"] == "offen"
           for f in z["funde"]):
        raise FreigabeGesperrt(ZUORDNUNG_OFFEN)
    _beschriftungen_pruefen(v, _kunde(conn, dokument_id))
    ordner = pfade.schwaerz_vorlagen
    gleichnamig = [x for x in sz.alle_laden(ordner) if sz.dateiname(x.name) == sz.dateiname(v.name)]
    if gleichnamig and not sz.passende(gleichnamig, seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")):
        raise ValueError("Eine Vorlage mit diesem Namen gibt es schon fuer ein anderes Labor. Waehle einen anderen "
                         "Namen.")
    if not z.get("vorlage_gewaehlt"):
        _eindeutig(pfade, dokument_id, v, None)
    _sichern(ordner, ordner / sz.dateiname(v.name))
    sz.speichern(v, ordner)
    if z["vorlage"]["name"] != v.name:  # the report follows the saved template under its saved name
        z["vorlage"] = {**z["vorlage"], "name": v.name}
        _speichern(pfade, dokument_id, z)
    return _neu_pruefen(pfade, conn, dokument_id)


def vorlage_kasten_uebernehmen(pfade: Pfade, conn, dokument_id: str, kasten: dict) -> dict:
    """Check page: take a box into the template. `kasten`: `seite` (page index it was drawn on), `x0..y1`, `seiten`
    ("erste" | "alle" | "folge"), `optional`, optional `anker_punkt`. Builds on the CURRENT template file (a report
    whose copy differs is switched to the file first, `umgestellt`), reads the label like the wizard, backs up the
    old file, saves and repaints every page; pages whose image stayed the same stay looked at. Returns
    {"status", "neu_ansehen": changed pages, "umgestellt"}. Any failure leaves the template file as it was and keeps
    the box for this report only (more black, never less), then raises `ValueError` with the reason."""
    return _vorlage_kasten(pfade, conn, dokument_id, kasten, None)


def vorlage_kasten_aendern(pfade: Pfade, conn, dokument_id: str, index: int, kasten: dict) -> dict:
    """Like `vorlage_kasten_uebernehmen`, but replaces template box `index` of the current file. On failure the old
    template box stays and the new one applies to this report only."""
    if not isinstance(index, int) or isinstance(index, bool):
        raise ValueError("Diesen Kasten gibt es nicht.")
    return _vorlage_kasten(pfade, conn, dokument_id, kasten, index)


def _vorlage_kasten(pfade: Pfade, conn, dokument_id: str, kasten: dict, index: int | None) -> dict:
    from labor_app.pipeline import schwaerz_assistent as sa  # local: the wizard module is a layer above
    z, v = _mit_vorlage(pfade, dokument_id)
    if z.get("ohne_vorlage"):
        raise ValueError("Dieser Bericht läuft ohne Vorlage. Ein Kasten gilt hier nur für diesen Bericht.")
    bericht_k = _bericht_kasten(kasten, z["seiten"])
    seite = bericht_k["nur_seite"]
    if kasten.get("seiten") not in VORLAGE_KASTEN_SEITEN:
        raise ValueError("Sag zuerst, für welche Seiten der Kasten in der Vorlage gilt.")
    if not isinstance(kasten.get("optional", False), bool):
        raise ValueError("Der Kasten konnte nicht gelesen werden.")
    ordner = pfade.schwaerz_vorlagen
    try:
        datei = [x for x in sz.alle_laden(ordner) if sz.dateiname(x.name) == sz.dateiname(v.name)]
        if len(datei) != 1:
            raise ValueError("Die Vorlage dieses Berichts gibt es nicht mehr im Vorlagen-Ordner.")
        basis = datei[0]
        umgestellt = not gleiche_vorlage(z["vorlage"], basis.to_dict())
        kaesten = list(basis.kaesten)
        if index is not None:
            if umgestellt:
                raise ValueError("Die Vorlage wurde inzwischen geändert. Öffne die Prüfseite neu und ändere den "
                                 "Kasten dann noch einmal.")
            if not 0 <= index < len(kaesten):
                raise ValueError("Diesen Kasten gibt es in der Vorlage nicht.")
        kunde = _kunde(conn, dokument_id)
        lesung = seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")
        # TODO(T5): read via `sa.kasten_lesen` (label tapped at `anker_punkt`); until then the wizard's own reader.
        try:
            neu_k, _ = sa._kasten_lesen({**{n: bericht_k[n] for n in ("x0", "y0", "x1", "y1")}, "seite": seite,
                                         "seiten": kasten["seiten"], "optional": bool(kasten.get("optional"))},
                                        lesung, verbotene_werte(kunde), False)
        except sa.EinteilungUngueltig as e:
            raise ValueError(" ".join(f["text"] for f in e.fehler)) from None
        if index is None:
            kaesten.append(neu_k)
        else:
            kaesten[index] = neu_k
        neu = sz.SchwaerzVorlage.from_dict({**basis.to_dict(), "kaesten": [_kasten_dict(k) for k in kaesten]})
        fehler = neu.validieren()
        if fehler:
            raise ValueError(" ".join(fehler))
        _beschriftungen_pruefen(neu, kunde)
        if not z.get("vorlage_gewaehlt"):
            _eindeutig(pfade, dokument_id, neu, None)
        _sichern(ordner, ordner / sz.dateiname(neu.name))
        sz.speichern(neu, ordner)
    except (ValueError, OSError) as e:
        text = str(e) if isinstance(e, ValueError) else "Die Vorlage konnte nicht gespeichert werden."
        if kundenkreis.ist_muster_dokument(conn, dokument_id):
            raise ValueError(text) from None  # a sample report has no boxes "only here"
        z = zustand(pfade, dokument_id)
        z["extra"] = [*z["extra"], bericht_k]
        _seite_leeren(z, seite)
        _protokoll(pfade, dokument_id, f"kasten seite {seite} nur hier (vorlage nicht gespeichert)")
        _vorschau(pfade, conn, dokument_id, z, v, seiten={seite})
        raise ValueError(f"{text} {NUR_HIER}") from None
    _protokoll(pfade, dokument_id, f"kasten seite {seite} in vorlage {'geaendert' if index is not None else 'neu'}"
                                   f"{' (umgestellt)' if umgestellt else ''}")
    bilder = _bild_pfade(pfade, dokument_id, z["seiten"])
    vorher, angesehen = _bild_hashes(bilder), list(z["angesehen"])
    _vorschau(pfade, conn, dokument_id, z, neu)
    z = zustand(pfade, dokument_id)
    nachher = _bild_hashes(_bild_pfade(pfade, dokument_id, z["seiten"]))
    gleich = {n for n in range(z["seiten"]) if n < len(vorher) and vorher[n] and vorher[n] == nachher[n]}
    z["angesehen"] = sorted(n for n in angesehen if n in gleich)
    _speichern(pfade, dokument_id, z)
    status = _neu_pruefen(pfade, conn, dokument_id)
    return {"status": status, "neu_ansehen": [n for n in range(z["seiten"]) if n not in gleich],
            "umgestellt": umgestellt}


def auffrischen(pfade: Pfade, conn, dokument_id: str) -> bool:
    """The report was read again since the preview (`seiten.json` changed): paint every page again, nothing counts
    as looked at, `neu_gelesen` tells the check page why. Otherwise nothing happens. True if repainted."""
    z = zustand(pfade, dokument_id)
    if z["status"] == "freigegeben" or z["ausgabe"] or z["vorlage"] is None or not z["lesung_hash"]:
        return False
    seiten_pfad = dokument_ordner(pfade, dokument_id) / "seiten.json"
    if not seiten_pfad.is_file() or _datei_hash(seiten_pfad) == z["lesung_hash"]:
        return False
    _protokoll(pfade, dokument_id, "neu gelesen: vorschau neu gemalt")
    _vorschau(pfade, conn, dokument_id, z, sz.SchwaerzVorlage.from_dict(z["vorlage"]))
    z = zustand(pfade, dokument_id)
    z.update(angesehen=[], neu_gelesen=True)
    _speichern(pfade, dokument_id, z)
    _neu_pruefen(pfade, conn, dokument_id)
    return True


# ---------------------------------------------------------------- lines "nur hier", without a template, choice

def _linie(wert) -> float | None:
    if wert is None:
        return None
    if not isinstance(wert, (int, float)) or isinstance(wert, bool) or not 0 <= wert <= 1:
        raise ValueError(LINIE_FALSCH)
    return float(wert)


def _seiten_index(seite, anzahl: int) -> int:
    if not isinstance(seite, int) or isinstance(seite, bool) or not 0 <= seite < anzahl:
        raise ValueError("Diese Seite gibt es nicht.")
    return seite


def _frei_gelegt(alt: sz.RandLage, neu: sz.RandLage) -> list[tuple[float, float, float, float]]:
    """Strips that are black with `alt` and no longer with `neu` (full width)."""
    streifen = []
    if neu.kopf < alt.kopf:
        streifen.append((0.0, neu.kopf, 1.0, alt.kopf))
    if neu.fuss > alt.fuss:
        streifen.append((0.0, alt.fuss, 1.0, neu.fuss))
    return streifen


def _gibt_frei(alt: sz.RandLage, neu: sz.RandLage, sperre: list) -> bool:
    return any(_ueberlappt(s, b) for s in _frei_gelegt(alt, neu) for b in sperre)


def rand_setzen(pfade: Pfade, conn, dokument_id: str, seite: int, kopf: float | None, fuss: float | None,
                bestaetigt: bool = False) -> str:
    """Header and/or footer line of page `seite` for this report only ("nur hier"; None = the template's line).
    A line that uncovers a spot with the customer's name or birth date (same rule as a locked area) needs
    `bestaetigt=True`, otherwise `ValueError(GESPERRT)`; it then counts into the risk value. Only this page is
    painted again. Logged with page and line, never a value."""
    z, v = _mit_vorlage(pfade, dokument_id)
    kopf, fuss = _linie(kopf), _linie(fuss)
    lesung = seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")
    seite = _seiten_index(seite, len(lesung))
    s = lesung[seite]
    kunde = _kunde(conn, dokument_id)
    alt_hier = _rand_hier(z)
    neu_hier = {**alt_hier, seite: {"kopf": kopf, "fuss": fuss}}
    alt, neu = sz._rand_lage(v, s, alt_hier), sz._rand_lage(v, s, neu_hier)
    sperre = [t.bbox for t in sw._treffer(s.boxes, s.nr, kunde, "lesung")]
    if _gibt_frei(alt, neu, sperre) and not bestaetigt:
        raise ValueError(GESPERRT)
    for art, wert in (("kopf", kopf), ("fuss", fuss)):
        werte = {k: w for k, w in (z.get(f"{art}_seiten") or {}).items() if k != str(seite)}
        if wert is not None:
            werte[str(seite)] = wert
        z[f"{art}_seiten"] = werte
    # Risk: compared with the template's own line of this page, does the report line uncover name / birth date?
    frei = _gibt_frei(sz._rand_lage(v, s, None), neu, sperre)
    geprueft = [n for n in (z.get("rand_geprueft") or []) if n != seite]
    if frei:
        geprueft.append(seite)
        if bestaetigt:
            _vermerken(z, f"{seite}|rand", "pruefseite")
    z["rand_geprueft"] = sorted(geprueft)
    zusatz = " (bestaetigt)" if frei and bestaetigt else ""
    _protokoll(pfade, dokument_id, f"linie nur hier seite {seite} kopf={kopf} fuss={fuss}{zusatz}")
    return _vorschau(pfade, conn, dokument_id, z, v, seiten={seite})


def _einzel_vorlage(felder: list[Feld] | None = None, ohne_name: bool = False,
                    freigaben: list[sz.Kasten] | None = None) -> sz.SchwaerzVorlage:
    """The redaction rule of a report without a template: no name, lab or marker; header/footer only from the
    report's own lines, boxes only from `extra`."""
    return sz.SchwaerzVorlage(name="", labor="", signatur=[], felder=list(felder or []), ohne_name=ohne_name,
                              freigaben=list(freigaben or []))


def ohne_vorlage_starten(pfade: Pfade, conn, dokument_id: str, uebernehmen: bool) -> str:
    """Redact this report without a template (never writes or changes one). `uebernehmen`: what the current
    template blacks out becomes this report's own values (line per page, boxes on their page, the date fields) -
    a start point, never less black. Switched areas are reset (black again). Never for a sample report."""
    if kundenkreis.ist_muster_dokument(conn, dokument_id):
        raise FreigabeGesperrt(kundenkreis.MUSTER_GESPERRT)
    z = _offen_fuer_aenderung(pfade, dokument_id)
    if z.get("ohne_vorlage"):
        return _neu_pruefen(pfade, conn, dokument_id)
    lesung = seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")
    einzel = _einzel_vorlage()
    if uebernehmen and z["vorlage"] is not None:
        v = sz.SchwaerzVorlage.from_dict(z["vorlage"])
        hier = _rand_hier(z)
        kopf_seiten, fuss_seiten, kaesten = {}, {}, []
        for s in lesung:
            lage = sz._rand_lage(v, s, hier)
            kopf_seiten[str(s.nr)], fuss_seiten[str(s.nr)] = lage.kopf, lage.fuss
            for _, k, (x0, y0, x1, y1), gefunden in sz._kasten_lagen(v, s, len(lesung), []):
                if k.optional and not gefunden:
                    continue  # black nowhere with the template either
                kaesten.append(_bericht_kasten({"seite": s.nr, "x0": x0, "y0": y0, "x1": x1, "y1": y1}, len(lesung)))
        z.update(kopf_seiten=kopf_seiten, fuss_seiten=fuss_seiten, extra=[*z["extra"], *kaesten])
        einzel = _einzel_vorlage(v.felder, _ohne_name(v))  # released spots of the template are dropped: more black
    z.update(ohne_vorlage=True, vorlage_gewaehlt=False, angesehen=[])
    _flaechen_leeren(z)
    _protokoll(pfade, dokument_id, f"ohne vorlage gestartet{' (flaechen uebernommen)' if uebernehmen else ''}")
    return _vorschau(pfade, conn, dokument_id, z, einzel)


def _punkt(wert, anzahl: int) -> dict | bool | None:
    if wert is None or wert is False:
        return wert
    if not isinstance(wert, dict):
        raise ValueError("Eine angetippte Stelle konnte nicht gelesen werden. Tippe sie noch einmal an.")
    seite = _seiten_index(wert.get("seite"), anzahl)
    x, y = wert.get("x"), wert.get("y")
    if not all(isinstance(w, (int, float)) and not isinstance(w, bool) and 0 <= w <= 1 for w in (x, y)):
        raise ValueError("Eine angetippte Stelle liegt nicht auf der Seite. Tippe sie noch einmal an.")
    return {"seite": seite, "x": float(x), "y": float(y)}


def einzel_einlernen(pfade: Pfade, conn, dokument_id: str, einzel: dict) -> str:
    """Wizard "Ohne Vorlage": store its values (`schwaerz_assistent.einzel_aus_einteilung`: `kopf_seiten`,
    `fuss_seiten` per page, `kaesten` of this report, `felder_punkte`, `freigaben`) in this report and paint the
    preview. Never writes into the template folder."""
    if kundenkreis.ist_muster_dokument(conn, dokument_id):
        raise FreigabeGesperrt(kundenkreis.MUSTER_GESPERRT)
    z = _offen_fuer_aenderung(pfade, dokument_id)
    if not z.get("ohne_vorlage"):
        raise ValueError("Dieser Bericht läuft mit Vorlage. Wähle zuerst „Nur diesen Bericht schwärzen (ohne "
                         "Vorlage)“.")
    if not isinstance(einzel, dict):
        raise ValueError("Die Einteilung konnte nicht gelesen werden.")
    anzahl = len(seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json"))
    linien = {}
    for art in ("kopf", "fuss"):
        werte = einzel.get(f"{art}_seiten")
        if not isinstance(werte, list) or len(werte) != anzahl:
            raise ValueError("Für jede Seite fehlt noch die Kopf- und Fusslinie. Zieh sie in Schritt 1.")
        linien[art] = {str(n): w for n, w in enumerate(_linie(w) for w in werte) if w is not None}
    kaesten = einzel.get("kaesten") or []
    freigaben = einzel.get("freigaben") or []
    punkte = einzel.get("felder_punkte") or {}
    if not isinstance(kaesten, list) or not isinstance(freigaben, list) or not isinstance(punkte, dict):
        raise ValueError("Die Einteilung konnte nicht gelesen werden.")
    extra = [_bericht_kasten(k, anzahl) for k in kaesten]
    frei = [sz.Kasten(**{n: b[n] for n in ("x0", "y0", "x1", "y1")}, nur_seite=b["nur_seite"])
            for b in (_bericht_kasten(k, anzahl) for k in freigaben)]
    erlaubt = (*FELD_ROLLEN, "name")
    if any(r not in erlaubt for r in punkte):
        raise ValueError("Die App kennt eines der angetippten Felder nicht. Tippe die Daten noch einmal an.")
    felder_punkte = {r: _punkt(p, anzahl) for r, p in punkte.items()}
    z.update(kopf_seiten=linien["kopf"], fuss_seiten=linien["fuss"], extra=extra, felder_punkte=felder_punkte,
             rand_geprueft=[])
    _flaechen_leeren(z)
    _protokoll(pfade, dokument_id, f"ohne vorlage eingeteilt: {len(extra)} kaesten")
    return _vorschau(pfade, conn, dokument_id, z, _einzel_vorlage(freigaben=frei))


def mit_vorlage_zurueck(pfade: Pfade, conn, dokument_id: str) -> str:
    """Back from "Ohne Vorlage": the report's own lines, boxes, dates, confirmations and looked-at pages are
    dropped, then the normal template search runs (`vorbereiten`)."""
    z = _offen_fuer_aenderung(pfade, dokument_id)
    if not z.get("ohne_vorlage"):
        raise ValueError("Dieser Bericht läuft schon mit Vorlage.")
    z.update(ohne_vorlage=False, vorlage=None, vorlage_gewaehlt=False, kopf_seiten={}, fuss_seiten={}, extra=[],
             felder_punkte={}, rand_geprueft=[], ausnahmen=[], bestaetigt=[], bestaetigungen={},
             bestaetigt_beim_anlernen={}, angesehen=[], probendatum_eingabe=None, bilder_hash=None, kontrolle=None,
             funde=[], vorschau_einteilung=None)
    _flaechen_leeren(z)
    _speichern(pfade, dokument_id, z)
    _protokoll(pfade, dokument_id, "doch mit vorlage: berichtswerte verworfen")
    return vorbereiten(pfade, conn, dokument_id)


def vorlage_waehlen(pfade: Pfade, conn, dokument_id: str, name: str) -> str:
    """Several templates fit (`vorlage_mehrdeutig`): take one of exactly those by hand. Saving a box into it later
    skips the uniqueness check (`vorlage_gewaehlt`)."""
    z = _offen_fuer_aenderung(pfade, dokument_id)
    if z.get("ohne_vorlage"):
        raise ValueError(OHNE_VORLAGE_GESPERRT)
    if z["status"] != "vorlage_mehrdeutig" and not z.get("vorlage_gewaehlt"):
        raise ValueError("Zu diesem Bericht passt nur eine Vorlage. Du musst keine wählen.")
    seiten = seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")
    wahl = [k for k in passende_vorlagen(pfade, dokument_id, seiten) if isinstance(name, str) and k.name == name]
    if len(wahl) != 1:
        raise ValueError("Diese Vorlage passt nicht zu diesem Bericht. Wähle eine der angezeigten.")
    if not gleiche_vorlage(z["vorlage"], wahl[0].to_dict()):
        # confirmations were given for what the previous template showed: under another template they must be given
        # again (fail closed); area switches and "angesehen" are reset by `_vorschau` itself
        z.update(bestaetigt=[], bestaetigungen={}, rand_geprueft=[])
    z["vorlage_gewaehlt"] = True
    _protokoll(pfade, dokument_id, "vorlage von hand gewaehlt")
    return _vorschau(pfade, conn, dokument_id, z, wahl[0])


def passende_vorlagen(pfade: Pfade, dokument_id: str, seiten: list[Seite] | None = None) -> list[sz.SchwaerzVorlage]:
    """Every template that fits this report (for the choice when several do)."""
    if seiten is None:
        seiten = seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")
    return sz.passende(sz.alle_laden(pfade.schwaerz_vorlagen), seiten)


# ---------------------------------------------------------------- release

def freigeben(pfade: Pfade, conn, dokument_id: str, bestaetigt_risiko: bool = False) -> Path:
    """Write the PDF from exactly the looked-at preview images. With risk "hoch" only after the explicit
    confirmation of the risk window (`bestaetigt_risiko=True`, otherwise `RisikoBestaetigen` and nothing is
    written); lower risks never block. The risk value is frozen with the release. A sample report never."""
    if kundenkreis.ist_muster_dokument(conn, dokument_id):
        raise FreigabeGesperrt(kundenkreis.MUSTER_GESPERRT)
    z = zustand(pfade, dokument_id)
    if z["status"] == "freigegeben" or z["ausgabe"]:
        raise FreigabeGesperrt("Dieser Bericht ist als PDF schon freigegeben.")
    if z["vorlage"] is None:
        raise FreigabeGesperrt("Fuer diesen Bericht gibt es noch keine Schwaerz-Vorlage.")
    grund = _vorschau_aktuell(pfade, conn, dokument_id, z)
    if grund:
        raise FreigabeGesperrt(grund)
    if _neu_pruefen(pfade, conn, dokument_id) != "bereit":
        z = zustand(pfade, dokument_id)
        if any(f["status"] == "offen" for f in z["funde"]):
            raise FreigabeGesperrt("Es sind noch Punkte offen. Erledige sie zuerst, dann geht die Freigabe.")
        raise FreigabeGesperrt("Sieh dir zuerst jede Seite der Vorschau an.")
    z = zustand(pfade, dokument_id)
    if z["risiko"]["stufe"] == "hoch" and not bestaetigt_risiko:
        raise RisikoBestaetigen(RISIKO_HOCH, z["risiko"])
    kunde = _kunde(conn, dokument_id)
    probendatum = _probendatum(z)
    datum = probendatum.isoformat() if probendatum else "ohne-datum"
    ziel_ordner = claude_ordner(pfade, kunde.kunden_id) / "anonym"
    ziel_ordner.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        name = f"{kunde.kunden_id}_{datum}_{n:02d}.pdf"
        ziel = ziel_ordner / name
        try:
            with open(ziel, "x", encoding="utf-8"):
                pass  # reserve the name, the PDF replaces the empty file atomically
            break
        except FileExistsError:
            n += 1
    try:
        sw.pdf_bauen(_bild_pfade(pfade, dokument_id, z["seiten"]), ziel, dpi=AUSGABE_DPI)
        treffer = leck.pdf_pruefen(ziel, kunde)
    except Exception:
        ziel.unlink(missing_ok=True)
        raise
    akzeptiert = set(z["ausnahmen"])
    offen = [a for a in treffer if _schluss_schluessel(a, z["bilder_hash"]) not in akzeptiert]
    if offen:
        # Nothing is written; every kind found becomes a hard check point bound to these images.
        ziel.unlink(missing_ok=True)
        bekannt = [e for e in z["schluss"] if e.get("hash") == z["bilder_hash"]]
        neu = [{"art": a, "hash": z["bilder_hash"]} for a in treffer
               if not any(e["art"] == a for e in bekannt)]
        z.update(schluss=[*bekannt, *neu], status="pruefen")
        _speichern(pfade, dokument_id, z)
        _neu_pruefen(pfade, conn, dokument_id)
        raise FreigabeGesperrt("Bei der letzten Kontrolle hat die App noch etwas gefunden. Nichts wurde geschrieben. "
                               "Sieh dir den neuen Punkt an.")
    jetzt = datetime.now().isoformat(timespec="seconds")
    z.update(ausgabe=name, status="freigegeben", risiko={**z["risiko"], "eingefroren": jetzt})
    _speichern(pfade, dokument_id, z)
    _protokoll(pfade, dokument_id, f"freigegeben {name} risiko={z['risiko']['stufe']} summe={z['risiko']['summe']}")
    return ziel


def freigabe_zurueckziehen(pfade: Pfade, conn, dokument_id: str) -> bool:
    """Take back a release: remove the released PDF from `anonym/`, make the report editable again. The preview
    images stay, so the next release is checked against them again. True if Claude may have seen the report
    already (a report is in `berichte/`)."""
    z = zustand(pfade, dokument_id)
    if z["status"] != "freigegeben" and not z["ausgabe"]:
        raise ValueError("Dieser Bericht ist nicht als PDF freigegeben.")
    kunde = _kunde(conn, dokument_id)
    name = z["ausgabe"]
    if name:
        (claude_ordner(pfade, kunde.kunden_id) / "anonym" / Path(name).name).unlink(missing_ok=True)
    z.update(ausgabe=None, status="pruefen")
    _speichern(pfade, dokument_id, z)
    _protokoll(pfade, dokument_id, f"freigabe zurueckgezogen {name}")
    _neu_pruefen(pfade, conn, dokument_id)
    return auswertung_vorhanden(pfade, kunde.kunden_id)
