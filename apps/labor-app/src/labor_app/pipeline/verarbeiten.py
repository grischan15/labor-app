from __future__ import annotations

import hashlib
import io
import json
import re
import uuid
from datetime import datetime
from pathlib import Path

from PIL import Image

from labor_app import db, einheiten, kundenkreis, parameter
from labor_app.config import Pfade
from labor_app.kunden import claude_ordner
from labor_app.pipeline import grafik
from labor_app.pipeline import pruefpunkte as pp
from labor_app.pipeline import vorlage as vl
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.extract import seiten_extrahieren, seiten_laden, seiten_speichern
from labor_app.pipeline.funde import BEFUNDDATUM, ECHTWERT, GRAFIK, PROBENDATUM, SCHLUSSPRUEFUNG, ZUORDNUNG, Fund
from labor_app.pipeline.markdown import rendern
from labor_app.pipeline.pruefung import alle_pruefungen, echtwerte_im_text
from labor_app.pipeline.tabelle import Zeile, Zelle, einheit_von, extrahieren, farbe_beantwortet, von_hand_behalten
from labor_app.pipeline.werte import alter, einheit_normalisieren, parse_datum


class FreigabeGesperrt(Exception):
    pass


PROTOKOLL = "tabelle_protokoll.txt"  # append-only vault log of conscious acceptances (kind and key, never values)
SCHLUSS_GESPERRT = "Bei der letzten Kontrolle wurde noch etwas gefunden – sieh dir den Prüfpunkt an."


def _hash(daten: bytes) -> str:
    return hashlib.sha256(daten).hexdigest()[:16]


def _png(bild: Image.Image) -> bytes:
    puffer = io.BytesIO()
    bild.save(puffer, "PNG")
    return puffer.getvalue()


def _protokoll(pfade: Pfade, dokument_id: str, text: str) -> None:
    with open(dokument_ordner(pfade, dokument_id) / PROTOKOLL, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now().isoformat(timespec='seconds')} {text}\n")


def dokument_ordner(pfade: Pfade, dokument_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", dokument_id):
        raise ValueError("Ungültige Dokument-ID.")
    return pfade.dokumente / dokument_id


def _zustand_pfad(pfade: Pfade, dokument_id: str) -> Path:
    return dokument_ordner(pfade, dokument_id) / "zustand.json"


def _roh_laden(pfade: Pfade, dokument_id: str) -> dict:
    return json.loads(_zustand_pfad(pfade, dokument_id).read_text(encoding="utf-8"))


def _roh_speichern(pfade: Pfade, dokument_id: str, zustand: dict) -> None:
    ziel = _zustand_pfad(pfade, dokument_id)
    tmp = ziel.with_name(ziel.name + ".tmp")
    tmp.write_text(json.dumps(zustand, ensure_ascii=False), encoding="utf-8")
    tmp.replace(ziel)


def zustand_laden(pfade: Pfade, dokument_id: str) -> dict:
    roh = _roh_laden(pfade, dokument_id)
    return {
        "vorlage": roh["vorlage"],
        "zeilen": [Zeile.from_dict(z) for z in roh["zeilen"]],
        "funde": [Fund.from_dict(f) for f in roh["funde"]],
        "felder": roh["felder"],
        # State files from before exclusions lack these keys: load them as empty.
        "aussen": [Box.from_dict(b) for b in roh.get("aussen", [])],
        "ausgeschlossen": [Box.from_dict(b) for b in roh.get("ausgeschlossen", [])],
        "vorlage_mehrdeutig": roh.get("vorlage_mehrdeutig", False),
    }


def _leerer_zustand() -> dict:
    return {"vorlage": None, "zeilen": [], "aussen": [], "ausgeschlossen": [], "bereichs_funde": [], "felder": {}, "bestaetigt": [],
            "funde": []}


def importieren(pfade: Pfade, conn, kunden_id: str, pdf_bytes: bytes) -> str:
    if not pdf_bytes.startswith(b"%PDF"):
        raise ValueError("Das ist keine PDF-Datei.")
    if db.kunde_laden(conn, kunden_id) is None:
        raise ValueError("Unbekannter Kunde.")
    dokument_id = uuid.uuid4().hex
    ordner = dokument_ordner(pfade, dokument_id)
    ordner.mkdir(parents=True)
    (ordner / "original.pdf").write_bytes(pdf_bytes)
    db.dokument_anlegen(conn, dokument_id, kunden_id, "unbekannt")
    db.datei_hash_setzen(conn, dokument_id, hashlib.sha256(pdf_bytes).hexdigest())  # same value as waechter.hash_von
    _roh_speichern(pfade, dokument_id, _leerer_zustand())
    try:
        seiten = seiten_extrahieren(ordner / "original.pdf", ordner)
    except Exception:
        db.dokument_aktualisieren(conn, dokument_id, status="fehler")
        raise
    _lesung_speichern(conn, dokument_id, ordner, seiten)
    auswerten(pfade, conn, dokument_id)
    return dokument_id


# Bump when the text reading changes in a way that alters what is read (e.g. 2 = narrow spaces on glued pages):
# documents read by an older version are read again on their next opening, unless already handed to Claude.
LESE_VERSION = 2
LESE_MARKE = "lese_version.txt"


def _lesung_speichern(conn, dokument_id: str, ordner: Path, seiten) -> None:
    seiten_speichern(seiten, ordner / "seiten.json")
    (ordner / LESE_MARKE).write_text(str(LESE_VERSION), encoding="utf-8")
    quellen = {s.quelle for s in seiten}
    db.dokument_aktualisieren(conn, dokument_id, quelle=quellen.pop() if len(quellen) == 1 else "gemischt")


def lesung_auffrischen(pfade: Pfade, conn, dokument_id: str) -> bool:
    """Read the PDF again if it was read by an older app version. True if it was read again (the review starts
    over: corrections and confirmed check points of the old reading no longer apply)."""
    ordner = dokument_ordner(pfade, dokument_id)
    marke = ordner / LESE_MARKE
    try:
        version = int(marke.read_text(encoding="utf-8").strip()) if marke.exists() else 1
    except ValueError:
        version = 1
    dok = db.dokument_laden(conn, dokument_id)
    if (version >= LESE_VERSION or dok is None or dok.status in ("freigegeben", "fehler")
            or not (ordner / "seiten.json").exists() or not (ordner / "original.pdf").exists()):
        return False
    try:
        seiten = seiten_extrahieren(ordner / "original.pdf", ordner)
    except Exception:  # unreadable now: keep the old reading rather than break the page
        return False
    alt = _roh_laden(pfade, dokument_id)["vorlage"]  # keep the template in use (also a one-off one)
    _lesung_speichern(conn, dokument_id, ordner, seiten)
    # A new reading starts the review over: confirmations of the old reading do not carry over.
    auswerten(pfade, conn, dokument_id, vl.Vorlage.from_dict(alt) if alt else None, bestaetigung_behalten=False)
    return True


def auswerten(pfade: Pfade, conn, dokument_id: str, vorlage: vl.Vorlage | None = None,
              bestaetigung_behalten: bool = True) -> str:
    if db.dokument_laden(conn, dokument_id).status == "freigegeben":
        return "freigegeben"
    seiten = seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")
    if vorlage is None:
        kandidaten = vl.passende(vl.alle_laden(pfade.vorlagen), seiten)
        if len(kandidaten) != 1:
            # Several templates fit: the user must clean up the templates, not "teach an unknown lab".
            _roh_speichern(pfade, dokument_id, {**_leerer_zustand(), "vorlage_mehrdeutig": len(kandidaten) > 1})
            db.dokument_aktualisieren(conn, dokument_id, status="vorlage_fehlt", vorlage=None)
            return "vorlage_fehlt"
        vorlage = kandidaten[0]
    alt = _roh_laden(pfade, dokument_id)
    zustand = _zustand_berechnen(vorlage, seiten, alt.get("bestaetigt", []) if bestaetigung_behalten else [])
    if bestaetigung_behalten:
        # Acceptances are bound to a content hash: they stay, and lapse by themselves when the content changes.
        zustand["ausnahmen"] = list(alt.get("ausnahmen", []))
        zustand["schluss"] = list(alt.get("schluss", []))
        von_hand_behalten(alt, zustand)  # typed sample date, note on confirmations while teaching
    kunde = _kunde_zum_dokument(conn, dokument_id)
    # Graphics are read by OCR once per evaluation (not on every correction); the release reads them again.
    _grafik_funde_setzen(dokument_ordner(pfade, dokument_id), seiten, zustand, kunde)
    funde, probendatum = _funde_berechnen(zustand, kunde, pfade,
                                          _schluss_aktualisieren(pfade, dokument_id, zustand, kunde))
    # Confirmations survive a new application as long as their key still occurs; vanished keys lapse.
    noch_da = {f.schluessel for f in funde}
    zustand["bestaetigt"] = [s for s in zustand["bestaetigt"] if s in noch_da]
    # The check points are computed once: dropping keys that match no check point changes none of them.
    return _pruefung_speichern(pfade, conn, dokument_id, zustand, funde, probendatum)


def _ohne_bild_zeilen(vorlage: vl.Vorlage, zeilen: list[Zeile], funde: list[Fund]) -> tuple[list[Zeile], list[Fund]]:
    """A graphic section goes to Claude as image only: its text rows are dropped (their boxes stay consumed, so no
    later section repeats them; the graphic check reads them). Row numbers of check points follow the new order."""
    bild = {i for i, b in enumerate(vorlage.bereiche) if b.typ == "bild"}
    if not bild:
        return zeilen, funde
    behalten = [i for i, z in enumerate(zeilen) if z.abschnitt not in bild]
    neu = {alt: n for n, alt in enumerate(behalten)}
    ergebnis: list[Fund] = []
    for f in funde:
        if f.zeile is not None:
            if f.zeile not in neu:
                continue
            f.zeile = neu[f.zeile]
        ergebnis.append(f)
    return [zeilen[i] for i in behalten], ergebnis


def _zustand_berechnen(vorlage: vl.Vorlage, seiten, bestaetigt: list[str]) -> dict:
    ex = extrahieren(vorlage, seiten)
    zeilen, bereichs_funde = _ohne_bild_zeilen(vorlage, ex.zeilen, ex.funde)
    felder = {rolle: wert for rolle, (wert, _box) in vl.felder_lesen(vorlage, seiten).items()}
    grafik_hinweise: list[Fund] = []
    ausschnitte = grafik.ausschnitte(vorlage, seiten, grafik_hinweise)
    bereichs_funde = [*bereichs_funde, *grafik_hinweise]
    return {
        "vorlage": vorlage.to_dict(),
        "zeilen": [z.to_dict() for z in zeilen],
        "aussen": [b.to_dict() for b in ex.aussen],
        "ausgeschlossen": [b.to_dict() for b in ex.ausgeschlossen],
        "bereichs_funde": [f.to_dict() for f in bereichs_funde],
        "felder": felder,
        "bestaetigt": list(bestaetigt),
        "funde": [],
        "vorlage_mehrdeutig": False,
        "grafiken": [a.to_dict() for a in ausschnitte],
        "grafik_funde": [],
        "grafik_hashes": {},
        "ausnahmen": [],
        "schluss": [],
    }


def _grafik_bilder(ordner: Path, seiten: list[Seite], roh: dict):
    """-> [(crop, number 1.., PNG image, covers relative to the crop)] of the state's graphics: page image cropped,
    header/footer band left out, covers and excluded boxes white."""
    if not roh.get("grafiken"):
        return []
    vorlage = vl.Vorlage.from_dict(roh["vorlage"])
    je_nr = {s.nr: s for s in seiten}
    gesperrt = [Box.from_dict(b) for b in roh.get("ausgeschlossen", [])]
    ergebnis = []
    for n, d in enumerate(roh["grafiken"], 1):
        a = grafik.GrafikAusschnitt.from_dict(d)
        seite = je_nr.get(a.seite)
        if seite is None or not 0 <= a.bereich_index < len(vorlage.bereiche):
            raise ValueError("Eine Grafik passt nicht mehr zum Bericht. Werte den Bericht neu aus.")
        abdeckungen = grafik.abdeckungen_fuer(a, vorlage.bereiche[a.bereich_index].abdeckungen, gesperrt)
        with Image.open(ordner / Path(seite.bild).name) as seitenbild:
            ergebnis.append((a, n, grafik.rendern(seitenbild, a, abdeckungen), abdeckungen))
    return ergebnis


def _grafik_funde(ordner: Path, seiten: list[Seite], roh: dict,
                  kunde: db.Kunde) -> tuple[list[Fund], dict[str, str]]:
    """Check points of all graphics: OCR of each PNG plus the page text lying in it (not under a cover).
    -> (check points, {key of a hard check point: hash of its PNG}) - an acceptance holds only for that image."""
    if not roh.get("grafiken"):
        return [], {}
    boxen = [b for s in seiten for b in s.boxes]
    funde: list[Fund] = []
    hashes: dict[str, str] = {}
    for a, n, bild, abdeckungen in _grafik_bilder(ordner, seiten, roh):
        neu = grafik.pruefen(bild, kunde, grafik.ocr_lesen, a=a, nummer=n,
                             texte=grafik.texte_im_ausschnitt(a, boxen, abdeckungen))
        if any(f.hart for f in neu):
            bild_hash = _hash(_png(bild))
            hashes.update({f.schluessel: bild_hash for f in neu if f.hart})
        funde += neu
    funde += grafik.anzahl_pruefen([grafik.GrafikAusschnitt.from_dict(d) for d in roh["grafiken"]])
    return funde, hashes


def _grafik_funde_setzen(ordner: Path, seiten: list[Seite], roh: dict, kunde: db.Kunde) -> None:
    funde, hashes = _grafik_funde(ordner, seiten, roh, kunde)
    roh["grafik_funde"] = [f.to_dict() for f in funde]
    roh["grafik_hashes"] = hashes


def funde_trocken(pfade: Pfade, conn, dokument_id: str, vorlage: vl.Vorlage) -> list[Fund]:
    """The check points `vorlage` would give this document (as `auswerten` + `_neu_pruefen`), without writing anything:
    no state file, no status, no confirmations."""
    seiten = seiten_laden(dokument_ordner(pfade, dokument_id) / "seiten.json")
    alt = _roh_laden(pfade, dokument_id)
    zustand = _zustand_berechnen(vorlage, seiten, alt.get("bestaetigt", []))
    zustand["ausnahmen"] = list(alt.get("ausnahmen", []))
    kunde = _kunde_zum_dokument(conn, dokument_id)
    _grafik_funde_setzen(dokument_ordner(pfade, dokument_id), seiten, zustand, kunde)
    funde, _ = _funde_berechnen(zustand, kunde, pfade)
    return funde


def _kunde_zum_dokument(conn, dokument_id: str) -> db.Kunde:
    return db.kunde_laden(conn, db.dokument_laden(conn, dokument_id).kunden_id)


def _funde_berechnen(roh: dict, kunde: db.Kunde, pfade: Pfade | None = None, inhalt_hash: str | None = None):
    """-> (check points, sample date) of a state with a template. Pure: reads `roh`, writes nothing. `pfade`: where
    the own units live (None: built-in units only). `inhalt_hash`: content hash of the output (see `_inhalt_hash`);
    final-check entries of `roh["schluss"]` become check points only if they were made for exactly this content."""
    vorlage = vl.Vorlage.from_dict(roh["vorlage"])
    zeilen = [Zeile.from_dict(z) for z in roh["zeilen"]]
    aussen = [Box.from_dict(b) for b in roh["aussen"]]
    funde = farbe_beantwortet([Fund.from_dict(f) for f in roh["bereichs_funde"]], zeilen)  # "Ist rot" answered
    # Older state files lack "ausgeschlossen": treat as none.
    ausgeschlossen = [Box.from_dict(b) for b in roh.get("ausgeschlossen", [])]
    funde += alle_pruefungen(zeilen, kunde, aussen, roh["felder"].get("geburtsdatum"), ausgeschlossen, vorlage,
                             einheiten.bekannt(pfade) if pfade is not None else None,
                             parameter.laden(pfade) if pfade is not None else None)
    hat_geburtsdatum_feld = any(f.rolle == "geburtsdatum" for f in vorlage.felder)
    if hat_geburtsdatum_feld and not roh["felder"].get("geburtsdatum"):
        funde.append(Fund(ZUORDNUNG, "Im Bericht steht kein Geburtsdatum, das die App erkennt. Prüfe, ob der richtige Kunde gewählt ist, und klicke dann „Passt so“. Warum: Ohne Geburtsdatum kann die App nicht kontrollieren, ob der Bericht zur richtigen Person gehört.",
                          regel=pp.KEIN_GEBURTSDATUM))
    probendatum = parse_datum(roh["felder"].get("probendatum") or "")
    if probendatum is None:
        funde.append(Fund(PROBENDATUM, "Das Probendatum fehlt oder ist nicht lesbar. Öffne „Labor anlernen“ und klicke im Bericht auf das Datum der Probenentnahme. Warum: Claude braucht es, um das Alter bei der Probe zu berechnen.",
                          regel=pp.DATUM_PROBENDATUM))
    hat_befunddatum_feld = any(f.rolle == "befunddatum" for f in vorlage.felder)
    if hat_befunddatum_feld and parse_datum(roh["felder"].get("befunddatum") or "") is None:
        funde.append(Fund(BEFUNDDATUM, "Das Befunddatum fehlt oder ist nicht lesbar. Prüfe den Bericht und klicke "
                                       "„Passt so“ (dann geht „unbekannt“ als Befunddatum an Claude), oder lerne es in „Labor anlernen“ "
                                       "Schritt 4 neu an.", regel=pp.DATUM_BEFUNDDATUM))
    # Graphic check points (older state files lack them: no graphics then).
    funde += [Fund.from_dict(f) for f in roh.get("grafik_funde", [])]
    funde = pp.sammel_einheit(funde, zeilen)
    funde = pp.akzeptierte_anwenden(funde, zeilen, vorlage.akzeptiert)
    funde += [f for _art, f in _schluss_funde(roh, inhalt_hash)]
    bestaetigt = set(roh["bestaetigt"])
    ausnahmen = set(roh.get("ausnahmen", []))
    for f in funde:
        if not f.hart and f.schluessel in bestaetigt:
            f.status = "bestaetigt"
        elif f.hart and _ausnahme_schluessel(roh, f, inhalt_hash) in ausnahmen:
            f.status = "ausnahme"
    return funde, probendatum


def _schluss_meldung(art: str) -> str:
    return (f"Bei der letzten Kontrolle vor dem Schreiben wurde noch ein Kundendatum gefunden ({art}). Nichts wurde "
            f"geschrieben. Ist es wirklich ein Kundendatum, korrigiere die Stelle oder lass die Zeile weg. Sonst "
            f"akzeptiere es.")


def _schluss_funde(roh: dict, inhalt_hash: str | None) -> list[tuple[str, Fund]]:
    """Hard check points of the final check, only those made for exactly this content. -> [(kind, check point)]"""
    if inhalt_hash is None:
        return []
    arten = dict.fromkeys(e["art"] for e in roh.get("schluss", []) if e.get("hash") == inhalt_hash)
    return [(art, Fund(SCHLUSSPRUEFUNG, _schluss_meldung(art), hart=True)) for art in arten]


def _schluss_ausnahme(art: str, inhalt_hash: str) -> str:
    return f"{SCHLUSSPRUEFUNG}|{art}|{inhalt_hash}"


def _ausnahme_schluessel(roh: dict, f: Fund, inhalt_hash: str | None) -> str | None:
    """Entry in `roh["ausnahmen"]` that accepts the hard check point `f`: its key plus the hash of what it is about
    (cell text, graphic PNG, whole output). None: no content to bind to, so it cannot be accepted."""
    if f.art == ECHTWERT:
        zeilen = roh.get("zeilen", [])
        if f.zeile is None or not 0 <= f.zeile < len(zeilen):
            return None
        zelle = Zeile.from_dict(zeilen[f.zeile]).zellen.get(f.rolle)
        return None if zelle is None else f"{f.schluessel}|{_hash(zelle.text.encode('utf-8'))}"
    if f.art == GRAFIK:
        bild_hash = roh.get("grafik_hashes", {}).get(f.schluessel)
        return None if bild_hash is None else f"{f.schluessel}|{bild_hash}"
    if f.art == SCHLUSSPRUEFUNG:
        art = next((a for a, s in _schluss_funde(roh, inhalt_hash) if s.schluessel == f.schluessel), None)
        return None if art is None else _schluss_ausnahme(art, inhalt_hash)
    # Any other hard kind: bound to its own key (which carries the message about the content).
    return f"{f.schluessel}|{_hash(f.schluessel.encode('utf-8'))}"


def _inhalt_hash_von(md: str, bilder: list[Image.Image]) -> str:
    """Hash of the output: Markdown of the preview (without the file name stem) plus the PNG bytes of the graphics."""
    h = hashlib.sha256(md.encode("utf-8"))
    for bild in bilder:
        h.update(_png(bild))
    return h.hexdigest()[:16]


def _inhalt_hash(pfade: Pfade, dokument_id: str, roh: dict, kunde: db.Kunde) -> str:
    ordner = dokument_ordner(pfade, dokument_id)
    bilder = []
    if roh.get("grafiken"):
        bilder = [b for _a, _n, b, _abd in _grafik_bilder(ordner, seiten_laden(ordner / "seiten.json"), roh)]
    return _inhalt_hash_von(_markdown(pfade, roh, kunde), bilder)


def _schluss_aktualisieren(pfade: Pfade, dokument_id: str, roh: dict, kunde: db.Kunde) -> str | None:
    """Drop final-check entries made for other content; -> current content hash (None if there are no entries)."""
    if not roh.get("schluss"):
        return None
    h = _inhalt_hash(pfade, dokument_id, roh, kunde)
    roh["schluss"] = [e for e in roh["schluss"] if e.get("hash") == h]
    return h


def _neu_pruefen(pfade: Pfade, conn, dokument_id: str) -> str:
    roh = _roh_laden(pfade, dokument_id)
    if roh["vorlage"] is None:
        return db.dokument_laden(conn, dokument_id).status
    kunde = _kunde_zum_dokument(conn, dokument_id)
    funde, probendatum = _funde_berechnen(roh, kunde, pfade, _schluss_aktualisieren(pfade, dokument_id, roh, kunde))
    return _pruefung_speichern(pfade, conn, dokument_id, roh, funde, probendatum)


def _pruefung_speichern(pfade: Pfade, conn, dokument_id: str, roh: dict, funde: list[Fund], probendatum) -> str:
    """Write state with its check points, set the document status. -> status"""
    roh["funde"] = [f.to_dict() for f in funde]
    _roh_speichern(pfade, dokument_id, roh)
    status = "pruefen" if any(f.status == "offen" for f in funde) else "bereit"
    if db.dokument_laden(conn, dokument_id).status == "freigegeben":
        status = "freigegeben"
    db.dokument_aktualisieren(conn, dokument_id, status=status, vorlage=roh["vorlage"]["name"],
                              probendatum=probendatum.isoformat() if probendatum else None)
    return status


def _nicht_freigegeben(conn, dokument_id: str) -> None:
    if db.dokument_laden(conn, dokument_id).status == "freigegeben":
        raise ValueError("Dokument ist bereits freigegeben und kann nicht mehr geändert werden.")


def vorlage_anwenden(pfade: Pfade, conn, dokument_id: str, vorlage_dict: dict, speichern: bool) -> str:
    _nicht_freigegeben(conn, dokument_id)
    vorlage = vl.Vorlage.from_dict(vorlage_dict)
    vorlage.einmalig = not speichern
    fehler = vorlage.validieren()
    if fehler:
        raise ValueError(" ".join(fehler))
    if speichern:
        vl.speichern(vorlage, pfade.vorlagen)
    return auswerten(pfade, conn, dokument_id, vorlage)


def fund_bestaetigen(pfade: Pfade, conn, dokument_id: str, schluessel: str) -> str:
    _nicht_freigegeben(conn, dokument_id)
    roh = _roh_laden(pfade, dokument_id)
    fund = next((Fund.from_dict(f) for f in roh["funde"] if Fund.from_dict(f).schluessel == schluessel), None)
    if fund is None:
        raise ValueError("Prüfpunkt nicht gefunden.")
    if fund.hart:
        raise ValueError("Kundendaten kannst du nicht bestätigen. Korrigiere die Zeile oder lass sie weg. Warum: Sonst ginge der Name oder das Geburtsdatum an Claude.")
    roh["bestaetigt"].append(schluessel)
    _roh_speichern(pfade, dokument_id, roh)
    return _neu_pruefen(pfade, conn, dokument_id)


def fund_akzeptieren(pfade: Pfade, conn, dokument_id: str, schluessel: str, bestaetigt: bool = False) -> str:
    """Consciously accept a hard check point for this report only (never in the template). Only with `bestaetigt`;
    bound to the hash of the content it is about, so it lapses when that changes. Logged without values. -> status"""
    _nicht_freigegeben(conn, dokument_id)
    if not bestaetigt:
        raise ValueError("Bitte bestätige das Akzeptieren.")
    roh = _roh_laden(pfade, dokument_id)
    if roh["vorlage"] is None:
        raise ValueError("Prüfpunkt nicht gefunden.")
    kunde = _kunde_zum_dokument(conn, dokument_id)
    h = _schluss_aktualisieren(pfade, dokument_id, roh, kunde)
    funde, _ = _funde_berechnen(roh, kunde, pfade, h)
    fund = next((f for f in funde if f.schluessel == schluessel), None)
    if fund is None:
        raise ValueError("Prüfpunkt nicht gefunden.")
    if not fund.hart:
        raise ValueError("Diesen Prüfpunkt erledigst du mit „Passt so“.")
    eintrag = _ausnahme_schluessel(roh, fund, h)
    if eintrag is None:
        raise ValueError("Dieser Prüfpunkt passt nicht mehr zum Bericht. Werte den Bericht neu aus.")
    ausnahmen = roh.setdefault("ausnahmen", [])
    if eintrag not in ausnahmen:
        ausnahmen.append(eintrag)
    _roh_speichern(pfade, dokument_id, roh)
    _protokoll(pfade, dokument_id, f"ausnahme {_protokoll_text(fund, eintrag)} (bestaetigt)")
    return _neu_pruefen(pfade, conn, dokument_id)


def _protokoll_text(f: Fund, eintrag: str) -> str:
    """Kind and position of an accepted check point, never its message (it may quote the value)."""
    if f.art == SCHLUSSPRUEFUNG:
        return eintrag  # schlusspruefung|<kind>|<content hash>
    if f.art == GRAFIK:
        return f"{f.art} seite={f.seite} bild={eintrag.rsplit('|', 1)[1]}"
    return f"{f.art} zeile={f.zeile} rolle={f.rolle}"


def _zeile_aendern(pfade: Pfade, conn, dokument_id: str, zeile: int, aenderung) -> str:
    _nicht_freigegeben(conn, dokument_id)
    roh = _roh_laden(pfade, dokument_id)
    if not 0 <= zeile < len(roh["zeilen"]):
        raise ValueError("Zeile gibt es nicht.")
    z = Zeile.from_dict(roh["zeilen"][zeile])
    aenderung(z)
    roh["zeilen"][zeile] = z.to_dict()
    _roh_speichern(pfade, dokument_id, roh)
    return _neu_pruefen(pfade, conn, dokument_id)


def zelle_korrigieren(pfade: Pfade, conn, dokument_id: str, zeile: int, rolle: str, text: str) -> str:
    def aendern(z: Zeile) -> None:
        if rolle not in z.zellen:
            raise ValueError("Diese Zelle gibt es nicht.")
        z.zellen[rolle] = Zelle(text.strip(), [])

    return _zeile_aendern(pfade, conn, dokument_id, zeile, aendern)


def zeile_entfernen(pfade: Pfade, conn, dokument_id: str, zeile: int) -> str:
    def aendern(z: Zeile) -> None:
        z.entfernt = True

    return _zeile_aendern(pfade, conn, dokument_id, zeile, aendern)


def kommentar_entfernen(pfade: Pfade, conn, dokument_id: str, zeile: int) -> str:
    def aendern(z: Zeile) -> None:
        if z.art != "ergebnis":
            raise ValueError("Diese Zeile hat keinen Hinweis.")
        z.zellen["kommentar"] = Zelle("", [])

    return _zeile_aendern(pfade, conn, dokument_id, zeile, aendern)


VORSCHAU_NAME = "bericht"  # document name in the preview, before the release fixes the real one


def grafik_datei(dokumentname: str, n: int) -> str:
    """File name of graphic n next to the Markdown file: only the abbreviation-based document name."""
    return f"{dokumentname}_grafik_{n}.png"


def vorschau(pfade: Pfade, conn, dokument_id: str, dokumentname: str = VORSCHAU_NAME) -> str:
    roh = _roh_laden(pfade, dokument_id)
    if roh["vorlage"] is None:
        return ""
    return _markdown(pfade, roh, _kunde_zum_dokument(conn, dokument_id), dokumentname)


def _markdown(pfade: Pfade, roh: dict, kunde: db.Kunde, dokumentname: str = VORSCHAU_NAME) -> str:
    vorlage = vl.Vorlage.from_dict(roh["vorlage"])
    probendatum = parse_datum(roh["felder"].get("probendatum") or "")
    jahre = alter(kunde.geburtsdatum, probendatum) if probendatum else None
    grafiken = [(int(d["bereich_index"]), n, grafik_datei(dokumentname, n))
                for n, d in enumerate(roh.get("grafiken", []), 1)]
    return rendern(kunde.kunden_id, vorlage.labor, probendatum, jahre, kunde.geschlecht,
                   [b.titel for b in vorlage.bereiche], [Zeile.from_dict(z) for z in roh["zeilen"]],
                   befunddatum=parse_datum(roh["felder"].get("befunddatum") or ""),
                   rot_als_markierung=vorlage.rot_als_markierung, grafiken=grafiken,
                   tabelle=parameter.laden(pfade))


def grafik_bild(pfade: Pfade, dokument_id: str, n: int) -> Image.Image | None:
    """Graphic n (1..) exactly as it would go to Claude (preview before the release); None if there is none."""
    roh = _roh_laden(pfade, dokument_id)
    if roh.get("vorlage") is None or not 1 <= n <= len(roh.get("grafiken", [])):
        return None
    ordner = dokument_ordner(pfade, dokument_id)
    teil = {**roh, "grafiken": [roh["grafiken"][n - 1]]}
    (_a, _n, bild, _abd), = _grafik_bilder(ordner, seiten_laden(ordner / "seiten.json"), teil)
    return bild


def _grafiken_freigabe_pruefen(pfade: Pfade, dokument_id: str, roh: dict, kunde: db.Kunde
                               ) -> tuple[list[tuple[int, Image.Image]], list[str], list[Fund]]:
    """Fail closed: render and read every graphic again right before writing. -> ([(number, image)], kinds of
    customer data in hard findings not accepted for exactly this image, soft findings neither confirmed for this
    report nor accepted in the template). The caller blocks the release on either list."""
    ordner = dokument_ordner(pfade, dokument_id)
    seiten = seiten_laden(ordner / "seiten.json")
    bilder = _grafik_bilder(ordner, seiten, roh)
    if not bilder:
        return [], [], []
    vorlage = vl.Vorlage.from_dict(roh["vorlage"])
    boxen = [b for s in seiten for b in s.boxes]
    bestaetigt, akzeptiert = set(roh.get("bestaetigt", [])), set(vorlage.akzeptiert)
    ausnahmen = set(roh.get("ausnahmen", []))
    arten: list[str] = []
    weiche: list[Fund] = []
    for a, n, bild, abdeckungen in bilder:
        bild_hash = None
        for f in grafik.pruefen(bild, kunde, grafik.ocr_lesen, a=a, nummer=n,
                                texte=grafik.texte_im_ausschnitt(a, boxen, abdeckungen)):
            if f.hart:
                bild_hash = bild_hash or _hash(_png(bild))
                if f"{f.schluessel}|{bild_hash}" not in ausnahmen:
                    arten += grafik.echtwert_arten(f)
            elif not (f.schluessel in bestaetigt or (pp.akzeptierbar(f) and f.regel in akzeptiert)):
                weiche.append(f)
    return [(n, bild) for _a, n, bild, _abd in bilder], arten, weiche


def _ohne_akzeptierte_zellen(roh: dict, funde: list[Fund]) -> dict:
    """Copy of the state whose table cells are emptied where every customer-data check point of the cell is accepted:
    the final check of the Markdown then still sees every other occurrence (template texts, other cells)."""
    je_zelle: dict[tuple[int, str], list[Fund]] = {}
    for f in funde:
        if f.art == ECHTWERT and f.zeile is not None and f.rolle:
            je_zelle.setdefault((f.zeile, f.rolle), []).append(f)
    zeilen = list(roh["zeilen"])
    for (i, rolle), liste in je_zelle.items():
        if 0 <= i < len(zeilen) and all(f.status == "ausnahme" for f in liste):
            z = Zeile.from_dict(zeilen[i])
            if rolle in z.zellen:
                z.zellen[rolle] = Zelle("", [])
                zeilen[i] = z.to_dict()
    return {**roh, "zeilen": zeilen}


def _schluss_pruefen(pfade: Pfade, conn, dokument_id: str, arten: list[str], inhalt_hash: str) -> None:
    """Kinds found by the final check that are not accepted for exactly this content block the release: they are
    stored as final-check entries (they become hard check points), the status goes back to "pruefen", nothing is
    written."""
    roh = _roh_laden(pfade, dokument_id)
    ausnahmen = set(roh.get("ausnahmen", []))
    offen = [a for a in dict.fromkeys(arten) if _schluss_ausnahme(a, inhalt_hash) not in ausnahmen]
    if not offen:
        return
    eintraege = [e for e in roh.get("schluss", []) if e.get("hash") == inhalt_hash]
    bekannt = {e["art"] for e in eintraege}
    eintraege += [{"art": a, "hash": inhalt_hash} for a in offen if a not in bekannt]
    roh["schluss"] = eintraege
    _roh_speichern(pfade, dokument_id, roh)
    _neu_pruefen(pfade, conn, dokument_id)
    raise FreigabeGesperrt(SCHLUSS_GESPERRT)


def freigeben(pfade: Pfade, conn, dokument_id: str) -> Path:
    if kundenkreis.ist_muster_dokument(conn, dokument_id):  # a sample report never reaches Claude_Arbeit
        raise FreigabeGesperrt(kundenkreis.MUSTER_GESPERRT)
    if db.dokument_laden(conn, dokument_id).status == "freigegeben":
        raise FreigabeGesperrt("Dieses Dokument ist bereits freigegeben.")
    if _neu_pruefen(pfade, conn, dokument_id) != "bereit":
        raise FreigabeGesperrt("Es gibt noch offene Pruefpunkte.")
    kunde = _kunde_zum_dokument(conn, dokument_id)
    roh = _roh_laden(pfade, dokument_id)
    bilder, grafik_arten, weiche = _grafiken_freigabe_pruefen(pfade, dokument_id, roh, kunde)
    if weiche:
        # Found only now (the reading differs): shown as ordinary soft check points, nothing is written.
        vorhanden = {Fund.from_dict(d).schluessel for d in roh.get("grafik_funde", [])}
        roh["grafik_funde"] = [*roh.get("grafik_funde", []),
                               *[f.to_dict() for f in weiche if f.schluessel not in vorhanden]]
        _roh_speichern(pfade, dokument_id, roh)
        _neu_pruefen(pfade, conn, dokument_id)
        raise FreigabeGesperrt(SCHLUSS_GESPERRT)
    inhalt_hash = _inhalt_hash_von(_markdown(pfade, roh, kunde), [b for _n, b in bilder])
    # Cells whose customer data was accepted (for their unchanged text) are left out of the final check of the
    # Markdown; every other occurrence counts. Accepted final-check kinds pass only for this content hash.
    ohne = _ohne_akzeptierte_zellen(roh, [Fund.from_dict(f) for f in roh["funde"]])
    _schluss_pruefen(pfade, conn, dokument_id,
                     [*echtwerte_im_text(_markdown(pfade, ohne, kunde), kunde), *grafik_arten], inhalt_hash)
    ziel_ordner = claude_ordner(pfade, kunde.kunden_id) / "anonym"
    ziel_ordner.mkdir(parents=True, exist_ok=True)
    datum = db.dokument_laden(conn, dokument_id).probendatum or "ohne-datum"
    n = 1
    while True:
        stamm = f"{kunde.kunden_id}_{datum}_{n:02d}"
        name = f"{stamm}.md"
        ziel = ziel_ordner / name
        pngs = [(ziel_ordner / grafik_datei(stamm, nr), bild) for nr, bild in bilder]
        if ziel.exists() or any(p.exists() for p, _ in pngs):
            n += 1
            continue
        md = _markdown(pfade, roh, kunde, stamm)
        # same check as above, now with the real file names
        _schluss_pruefen(pfade, conn, dokument_id,
                         [*echtwerte_im_text(_markdown(pfade, ohne, kunde, stamm), kunde), *grafik_arten], inhalt_hash)
        geschrieben: list[Path] = []
        try:
            for p, bild in pngs:
                with open(p, "xb") as f:
                    geschrieben.append(p)
                    bild.save(f, "PNG")
            with open(ziel, "x", encoding="utf-8") as f:
                geschrieben.append(ziel)
                f.write(md)
            break
        except FileExistsError:
            for p in geschrieben:
                p.unlink(missing_ok=True)
            n += 1
        except BaseException:
            for p in geschrieben:
                p.unlink(missing_ok=True)
            raise
    db.dokument_aktualisieren(conn, dokument_id, status="freigegeben", ausgabe=name)
    _einheiten_merken(pfade, dokument_id, kunde)
    _referenzen_merken(pfade, dokument_id, kunde)
    return ziel


def _lernvorlage(pfade: Pfade, dokument_id: str) -> tuple[dict, vl.Vorlage] | None:
    """-> (state, the saved template) a release may learn into; None for a one-off or unsaved template."""
    roh = _roh_laden(pfade, dokument_id)
    if roh["vorlage"] is None:
        return None
    arbeit = vl.Vorlage.from_dict(roh["vorlage"])
    if arbeit.einmalig:
        return None
    datei = pfade.vorlagen / vl.dateiname(arbeit.name)
    if not datei.is_file():
        return None
    gespeichert = vl.Vorlage.from_dict(json.loads(datei.read_text(encoding="utf-8")))
    if gespeichert.einmalig:
        return None
    return roh, gespeichert


def _einheiten_merken(pfade: Pfade, dokument_id: str, kunde: db.Kunde) -> None:
    """After a release: remember parameter -> unit in the saved template (newest wins). Never for a one-off template,
    never for a parameter that holds customer data, never for a unit the app does not know (own units and the
    parameter table count). The release is done: a failure here must not undo it."""
    try:
        gefunden = _lernvorlage(pfade, dokument_id)
        if gefunden is None:
            return
        roh, gespeichert = gefunden
        bekannt = [*einheiten.bekannt(pfade), *parameter.laden(pfade).bekannte_einheiten()]
        geaendert = False
        for z in (Zeile.from_dict(x) for x in roh["zeilen"]):
            if z.entfernt or z.art != "ergebnis":
                continue
            name = z.zellen["parameter"].text.strip()
            einheit = einheit_von(z)
            if (not name or not einheit or echtwerte_im_text(name, kunde)
                    or einheit_normalisieren(einheit, bekannt) is None):
                continue
            if gespeichert.einheiten.get(name) != einheit:
                gespeichert.einheiten[name] = einheit
                geaendert = True
            if name in gespeichert.ohne_einheit:
                gespeichert.ohne_einheit.remove(name)
                geaendert = True
        if geaendert:
            vl.speichern(gespeichert, pfade.vorlagen)
    except (OSError, ValueError, KeyError, TypeError):
        return


def _referenzen_merken(pfade: Pfade, dokument_id: str, kunde: db.Kunde) -> None:
    """After a release: remember parameter -> reference text in the saved template (newest wins). Same protections as
    for units: never for a one-off template, never if parameter or reference text holds customer data, never for a
    parameter that occurs more than once (no clear reference). A failure here must not undo the release."""
    try:
        gefunden = _lernvorlage(pfade, dokument_id)
        if gefunden is None:
            return
        roh, gespeichert = gefunden
        ergebnisse = [z for z in (Zeile.from_dict(x) for x in roh["zeilen"]) if not z.entfernt and z.art == "ergebnis"]
        anzahl: dict[str, int] = {}
        for z in ergebnisse:
            n = z.zellen["parameter"].text.strip()
            anzahl[n] = anzahl.get(n, 0) + 1
        geaendert = False
        for z in ergebnisse:
            name = z.zellen["parameter"].text.strip()
            referenz = z.zellen["referenz"].text.strip()
            if (not name or not referenz or anzahl[name] != 1 or echtwerte_im_text(name, kunde)
                    or echtwerte_im_text(referenz, kunde)):
                continue
            if gespeichert.referenzen.get(name) != referenz:
                gespeichert.referenzen[name] = referenz
                geaendert = True
        if geaendert:
            vl.speichern(gespeichert, pfade.vorlagen)
    except (OSError, ValueError, KeyError, TypeError):
        return


def auswertung_vorhanden(pfade: Pfade, kunden_id: str) -> bool:
    """True if Claude already left a report (.md) for this customer in `Claude_Arbeit/<ID>/berichte/`."""
    return any((claude_ordner(pfade, kunden_id) / "berichte").glob("*.md"))


def freigabe_zurueckziehen(pfade: Pfade, conn, dokument_id: str) -> bool:
    """Take back a release: remove the released file from `anonym/`, make the document editable again.
    True if Claude may have seen the report already (a report is in `berichte/`)."""
    dok = db.dokument_laden(conn, dokument_id)
    if dok is None or dok.status != "freigegeben":
        raise ValueError("Dieses Dokument ist nicht freigegeben.")
    kunde = _kunde_zum_dokument(conn, dokument_id)
    if dok.ausgabe:
        anonym = claude_ordner(pfade, kunde.kunden_id) / "anonym"
        md = Path(dok.ausgabe).name
        (anonym / md).unlink(missing_ok=True)
        # The graphics of this release go with it (the stem is unique per release).
        muster = re.compile(re.escape(Path(md).stem) + r"_grafik_\d+\.png")
        for p in list(anonym.iterdir()) if anonym.is_dir() else []:
            if muster.fullmatch(p.name):
                p.unlink(missing_ok=True)
    db.dokument_aktualisieren(conn, dokument_id, status="pruefen", ausgabe=None)
    _neu_pruefen(pfade, conn, dokument_id)
    return auswertung_vorhanden(pfade, kunde.kunden_id)
