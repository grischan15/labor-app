"""Remove one report from the app, e.g. after it was read in at the wrong customer.

Deletes the report folder in the vault (original copy, page images, table and PDF path state, protocol), the mirrored
copy under "Originale" and the database row. In the customer's inbox only the copy the app wrote itself when the
report was dragged into the browser is removed (noted in the report folder, content unchanged); any other PDF there
stays, and without the row the inbox watcher offers it again. Only while the report is not released on either path
(fail closed).
"""
from __future__ import annotations

import hashlib
import shutil
from datetime import datetime
from pathlib import Path

from labor_app import berichtsstand, db, waechter
from labor_app.config import Pfade
from labor_app.kunden import originale_ordner
from labor_app.pipeline.verarbeiten import dokument_ordner

PAPIERKORB_PRAEFIX = "_entfernt_"  # never a 32-hex name: nothing in the app reads such a folder as a report

GESPERRT = ("Dieser Bericht ist schon an Claude übergeben. Zieh zuerst die Freigabe zurück, dann kannst du ihn "
            "entfernen.")
UNKLAR = ("Die App kann nicht lesen, ob dieser Bericht als PDF freigegeben ist. Darum entfernt sie ihn nicht. "
          "Öffne den Bericht und prüf den PDF-Weg.")


class EntfernenGesperrt(ValueError):
    """Message in German: the report is released (or its release state is unreadable)."""


def gesperrt_grund(pfade: Pfade, dok: db.Dokument) -> str | None:
    """German reason why `dok` must not be removed, or None if it may be (`Stand.freigegeben`, fail closed)."""
    s = berichtsstand.stand(pfade, dok)
    if not s.freigegeben:
        return None
    return GESPERRT if s.wege else UNKLAR


def _sha256(pfad: Path) -> str:
    h = hashlib.sha256()
    with open(pfad, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _originale_kopien(pfade: Pfade, kunde: db.Kunde | None, dok: db.Dokument) -> list[Path]:
    """Copies of this report in the readable originals folder (see `kunden.originale_spiegeln`): same import day and
    id prefix in the name and, if the file hash is known, the same content (so a copy of another report stays)."""
    if kunde is None:
        return []
    ordner = originale_ordner(pfade, kunde)
    if not ordner.is_dir():
        return []
    anfang, ende = f"{dok.importiert[:10]}_", f"_{dok.dokument_id[:6]}.pdf"
    treffer = []
    for p in ordner.iterdir():
        if not (p.is_file() and p.name.startswith(anfang) and p.name.endswith(ende)):
            continue
        try:
            if dok.datei_hash is None or _sha256(p) == dok.datei_hash:
                treffer.append(p)
        except OSError:
            treffer.append(p)  # unreadable: try to delete it anyway, the name matches this report
    return treffer


def entfernen(pfade: Pfade, conn, dokument_id: str, e=None) -> list[str]:
    """Remove the report. Raises ValueError if unknown, EntfernenGesperrt if released.
    Returns the names of files or folders that could not be deleted (empty = all gone); the report is gone from the
    app in any case. Raises OSError (and changes nothing) if the report folder cannot be moved aside."""
    dok = db.dokument_laden(conn, dokument_id)
    if dok is None:
        raise ValueError("Bericht nicht gefunden.")
    grund = gesperrt_grund(pfade, dok)
    if grund:
        raise EntfernenGesperrt(grund)
    kunde = db.kunde_laden(conn, dok.kunden_id)
    kopien = _originale_kopien(pfade, kunde, dok)
    ordner = dokument_ordner(pfade, dokument_id)
    eingang_kopie = waechter.eigene_kopie(e, kunde, ordner / waechter.KOPIE_VERMERK)
    # First move the folder aside in one step: if a file is still open, Windows refuses and nothing has changed.
    beiseite = None
    if ordner.exists():
        beiseite = ordner.with_name(f"{PAPIERKORB_PRAEFIX}{dokument_id}_{datetime.now():%Y%m%d_%H%M%S_%f}")
        ordner.rename(beiseite)
    try:
        db.dokument_entfernen(conn, dokument_id)
    except BaseException:
        if beiseite is not None:
            beiseite.rename(ordner)
        raise
    offen: list[str] = []
    if beiseite is not None:
        try:
            shutil.rmtree(beiseite)
        except OSError:
            offen.append(beiseite.name)
    for p in kopien:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            offen.append(p.name)
    if eingang_kopie is not None:
        try:
            eingang_kopie.unlink(missing_ok=True)
        except OSError:
            offen.append("die Kopie im Eingangsordner des Kundenordners")  # never the file name: it may hold a name
    return offen
