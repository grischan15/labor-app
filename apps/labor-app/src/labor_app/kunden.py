from __future__ import annotations

import re
import unicodedata
from datetime import date
import shutil
from pathlib import Path

from labor_app import archiv, db, kundenarchiv, kundenkreis
from labor_app.config import Pfade
from labor_app.einstellungen import Einstellungen


def _ascii(text: str) -> str:
    t = text.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    t = t.replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", t).strip("_")


def ordnername(kunde: db.Kunde) -> str:
    return f"{_ascii(kunde.nachname)}_{_ascii(kunde.vorname)}_{kunde.kunden_id}"


def claude_ordner(pfade: Pfade, kunden_id: str) -> Path:
    return pfade.claude_arbeit / kunden_id


def fertig_ordner(pfade: Pfade, kunde: db.Kunde) -> Path:
    return pfade.fertig / ordnername(kunde)


def originale_ordner(pfade: Pfade, kunde: db.Kunde) -> Path:
    return pfade.tresor / "originale" / ordnername(kunde)


def originale_spiegeln(pfade: Pfade, conn, kunde: db.Kunde) -> Path:
    """Copy each uploaded PDF of this person into the readable originals folder (inside the vault) if missing."""
    ziel = originale_ordner(pfade, kunde)
    ziel.mkdir(parents=True, exist_ok=True)
    for d in db.dokumente_von(conn, kunde.kunden_id):
        quelle = pfade.dokumente / d.dokument_id / "original.pdf"
        datei = ziel / f"{d.importiert[:10]}_{d.probendatum or 'ohne-datum'}_{d.dokument_id[:6]}.pdf"
        if quelle.is_file() and not datei.exists():
            shutil.copy2(quelle, datei)
    return ziel


def kunde_loeschen(pfade: Pfade, conn, kunden_id: str, e: Einstellungen | None) -> list[str]:
    """Remove a customer from the app: database rows, vault files, Claude folder, and the shortcut in the
    customer folder. Nothing else in the customer archive is touched.
    Returns the paths that could not be deleted (empty = all gone)."""
    kunde = db.kunde_laden(conn, kunden_id)
    if kunde is None:
        raise ValueError("Kunde nicht gefunden")
    ordner = [originale_ordner(pfade, kunde), fertig_ordner(pfade, kunde), claude_ordner(pfade, kunden_id)]
    k_ordner = kundenarchiv.kundenordner(e, kunde) if e is not None else None
    lnk = k_ordner / f"{e.verknuepfung}.lnk" if k_ordner is not None else None
    ids = db.kunde_entfernen(conn, kunden_id)
    offen: list[str] = []
    for o in [pfade.dokumente / d for d in ids] + ordner:
        try:
            if o.exists():
                shutil.rmtree(o)
        except OSError:
            offen.append(str(o))
    if lnk is not None:
        try:
            if lnk.is_file():
                lnk.unlink()
        except OSError:
            offen.append(str(lnk))
    return offen


def _arbeitsordner(pfade: Pfade, kunde: db.Kunde) -> Path:
    claude = claude_ordner(pfade, kunde.kunden_id)
    (claude / "anonym").mkdir(parents=True, exist_ok=True)
    (claude / "berichte").mkdir(parents=True, exist_ok=True)
    fertig_ordner(pfade, kunde).mkdir(parents=True, exist_ok=True)
    return claude


def kunde_einrichten(pfade: Pfade, conn, e: Einstellungen, token: str, vorname: str, nachname: str,
                     geburtsdatum: date, geschlecht: str, buchstaben: str, fehlende_anlegen: bool, schreiber,
                     heute: date | None = None) -> tuple[db.Kunde, list[str]]:
    """Set up a customer for an existing archive folder. Everything is checked first, written only at the end.
    Returns the customer and German warnings (folders not created, shortcut failed, inbox/protocols missing)."""
    heute = heute or date.today()
    ordner = archiv.finden(e, conn, token, auch_ausgeblendet=True)
    if ordner is None or not (e.kundenarchiv / ordner.name).is_dir():
        raise ValueError("Diesen Ordner gibt es nicht mehr oder er gehoert schon einem Kunden.")
    db.kunde_pruefen(vorname, nachname, geburtsdatum, geschlecht, heute, buchstaben)
    warnungen: list[str] = []
    if fehlende_anlegen:
        for rel in archiv.ordner_anlegen(e, ordner.name, archiv.fehlende_ordner(e, ordner.name)):
            warnungen.append(f"Den Ordner {rel} konnte die App nicht anlegen. Lege ihn bitte selbst an.")
    kunde = db.kunde_anlegen(conn, vorname, nachname, geburtsdatum, geschlecht, heute, buchstaben=buchstaben)
    try:
        claude = _arbeitsordner(pfade, kunde)
        kundenarchiv.cowork_anleitung_schreiben(claude, kunde.kunden_id)
        db.kundenordner_setzen(conn, kunde.kunden_id, ordner.name)
    except BaseException:
        # e=None: the archive is not touched (no shortcut exists yet, a foreign one must stay)
        kunde_loeschen(pfade, conn, kunde.kunden_id, None)
        raise
    db.ausgeblendet_entfernen(conn, ordner.name)
    kunde = db.kunde_laden(conn, kunde.kunden_id)
    fehler = kundenarchiv.verknuepfung_sicherstellen(e, kunde, claude, schreiber)
    if fehler:
        warnungen.append(fehler)
    for rel in archiv.benoetigte_fehlen(e, kunde):
        warnungen.append(f"Im Kundenordner fehlt der Ordner {rel}. Ohne ihn kann die App dort nichts finden "
                         f"oder ablegen.")
    return kunde, warnungen


def neuer_kunde(pfade: Pfade, conn, vorname: str, nachname: str, geburtsdatum: date, geschlecht: str,
                heute: date | None = None, e: Einstellungen | None = None, schreiber=None,
                buchstaben: str | None = None, meldungen: list[str] | None = None) -> db.Kunde:
    kunde = db.kunde_anlegen(conn, vorname, nachname, geburtsdatum, geschlecht, heute, buchstaben=buchstaben)
    claude = _arbeitsordner(pfade, kunde)
    if e is not None:
        kundenarchiv.cowork_anleitung_schreiben(claude, kunde.kunden_id)
        vergeben = {k.kundenordner for k in kundenkreis.echte(conn) if k.kundenordner}
        if not kundenarchiv.kandidaten(e.kundenarchiv, kunde, vergeben):
            try:
                name = kundenarchiv.aus_muster_anlegen(e.kundenarchiv, e.muster, kunde)
            except (ValueError, OSError):  # archive missing or not writable: the customer stays unassigned
                return kunde
            if db.kunde_mit_ordner(conn, name) is None:  # an existing, taken folder is never reused
                db.kundenordner_setzen(conn, kunde.kunden_id, name)
                kunde = db.kunde_laden(conn, kunde.kunden_id)
                if schreiber is not None:
                    fehler = kundenarchiv.verknuepfung_sicherstellen(e, kunde, claude, schreiber)
                    if fehler and meldungen is not None:
                        meldungen.append(fehler)
    return kunde
