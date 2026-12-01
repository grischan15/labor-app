"""Folder watcher: offers new lab reports found in the customer folders. Read-only on the archive."""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from labor_app import db, kundenarchiv
from labor_app.config import Pfade
from labor_app.einstellungen import Einstellungen


@dataclass
class NeuerBericht:
    kunden_id: str
    datei: Path
    hash: str
    relativ: str = ""  # path relative to the intake folder, for display


def hash_von(datei: Path) -> str:
    h = hashlib.sha256()
    with open(datei, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


_HASH_CACHE: dict[tuple[str, int, int], str] = {}


def _hash_gemerkt(datei: Path) -> str:
    """hash_von, remembered by (path, mtime, size) so unchanged files are not re-read on every page load."""
    st = datei.stat()
    schluessel = (str(datei), st.st_mtime_ns, st.st_size)
    h = _HASH_CACHE.get(schluessel)
    if h is None:
        h = hash_von(datei)
        for alt in [k for k in _HASH_CACHE if k[0] == schluessel[0]]:
            del _HASH_CACHE[alt]
        _HASH_CACHE[schluessel] = h
    return h


def hashes_nachtragen(pfade: Pfade, conn) -> int:
    """Fill datei_hash of documents imported before the watcher existed, from their original.pdf."""
    anzahl = 0
    ids = [r["dokument_id"] for r in conn.execute("SELECT dokument_id FROM dokument WHERE datei_hash IS NULL")]
    for dokument_id in ids:
        original = pfade.dokumente / dokument_id / "original.pdf"
        try:
            h = hash_von(original)
        except OSError:
            continue
        db.datei_hash_setzen(conn, dokument_id, h)
        anzahl += 1
    return anzahl


def _pdfs_im_eingang(eingang: Path) -> list[Path]:
    """All PDFs below the intake folder, any depth; folders starting with '_' are skipped. Sorted by relative path."""
    treffer: list[Path] = []
    for wurzel, unterordner, dateien in os.walk(eingang):
        unterordner[:] = [d for d in unterordner if not d.startswith("_")]
        for name in dateien:
            pfad = Path(wurzel) / name
            if pfad.suffix.lower() == ".pdf" and pfad.is_file():
                treffer.append(pfad)
    return sorted(treffer, key=lambda p: p.relative_to(eingang).as_posix().lower())


def _eingang_von(e: Einstellungen, kunde: db.Kunde) -> Path | None:
    ordner = kundenarchiv.kundenordner(e, kunde)
    return None if ordner is None else ordner / e.labor_eingang


def eingang_fehlt(e: Einstellungen, kunden: list[db.Kunde]) -> list[str]:
    """kunden_ids with an assigned folder but without the intake folder. Sample persons never count."""
    fehlend = []
    for kunde in kunden:
        if kunde.muster:
            continue
        eingang = _eingang_von(e, kunde)
        if eingang is not None and not eingang.is_dir():
            fehlend.append(kunde.kunden_id)
    return fehlend


@dataclass
class BekannterBericht:
    """A PDF in the intake folder the app does not offer: already read in, or ignored by the user."""
    datei: Path
    hash: str
    relativ: str
    art: str  # "eingelesen" | "ignoriert"
    dokument: db.Dokument | None = None


def bekannte_im_eingang(conn, e: Einstellungen, kunde: db.Kunde) -> list[BekannterBericht]:
    """The PDFs below this customer's intake folder that `neue_berichte` leaves out, with the reason."""
    eingang = _eingang_von(e, kunde)
    if eingang is None:
        return []
    try:
        dateien = _pdfs_im_eingang(eingang)
    except OSError:
        return []
    bekannt: list[BekannterBericht] = []
    for datei in dateien:
        try:
            h = _hash_gemerkt(datei)
        except OSError:
            continue
        relativ = datei.relative_to(eingang).as_posix()
        dok = db.dokument_mit_hash(conn, kunde.kunden_id, h)
        if dok is not None:
            bekannt.append(BekannterBericht(datei, h, relativ, "eingelesen", dok))
        elif db.ist_ignoriert(conn, h):
            bekannt.append(BekannterBericht(datei, h, relativ, "ignoriert"))
    return bekannt


_UNERLAUBT = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sicherer_name(dateiname: str) -> str:
    """A plain file name for the intake folder: no path parts, no characters Windows refuses, always '.pdf'."""
    name = _UNERLAUBT.sub("", dateiname.replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")  # no Path: "a:" = drive
    stamm = name[:-4] if name.lower().endswith(".pdf") else name
    return f"{stamm[:150].strip(' .') or 'Laborbericht'}.pdf"  # short enough for deep OneDrive paths


KOPIE_VERMERK = "eingang_kopie.json"  # in the report's vault folder: which inbox file the app itself wrote


def kopie_in_eingang(e: Einstellungen, kunde: db.Kunde, dateiname: str, inhalt: bytes,
                     vermerk: Path | None = None) -> str:
    """Copy of a report read in through the browser into '<customer folder>/<labor_eingang>', so every original
    lies where the user keeps them. Never overwrites: an existing name gets ' (2)', ' (3)' ...
    `vermerk`: JSON file noting the written copy, so removing the report can take back exactly this file.
    -> "abgelegt" | "schon_da" (same content already there) | "kein_ordner" | "kein_eingang". OSError on write."""
    eingang = _eingang_von(e, kunde)
    if eingang is None:
        return "kein_ordner"
    if not eingang.is_dir():
        return "kein_eingang"  # the folder is created only after the user's click on the customer page
    h = hashlib.sha256(inhalt).hexdigest()
    for vorhanden in _pdfs_im_eingang(eingang):
        try:
            if _hash_gemerkt(vorhanden) == h:
                return "schon_da"
        except OSError:
            continue
    name = _sicherer_name(dateiname)
    stamm = name[:-4]
    for nr in range(1, 1000):
        ziel = eingang / (name if nr == 1 else f"{stamm} ({nr}).pdf")
        try:
            f = open(ziel, "xb")  # "x": fails instead of overwriting a file that appeared meanwhile
        except FileExistsError:
            continue
        try:
            with f:
                f.write(inhalt)
        except OSError:
            ziel.unlink(missing_ok=True)  # only the half-written file this call created
            raise
        if vermerk is not None:
            try:
                vermerk.write_text(json.dumps({"kundenordner": kunde.kundenordner,
                                               "relativ": ziel.relative_to(eingang).as_posix(), "hash": h}),
                                   encoding="utf-8")
            except OSError:
                pass  # the copy stays; only the automatic take-back on removal is lost
        return "abgelegt"
    raise OSError("Kein freier Dateiname im Eingangsordner.")


def eigene_kopie(e: Einstellungen | None, kunde: db.Kunde | None, vermerk: Path) -> Path | None:
    """The inbox copy noted in `vermerk`, if it is still there with unchanged content - else None.
    Only such a file is ever deleted by the app: it wrote it, and nobody has replaced it since."""
    if e is None or kunde is None or not vermerk.is_file():
        return None
    try:
        v = json.loads(vermerk.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not kunde.kundenordner or v.get("kundenordner") != kunde.kundenordner:
        return None
    eingang = e.kundenarchiv / kunde.kundenordner / e.labor_eingang
    relativ = str(v.get("relativ") or "")
    datei = (eingang / relativ).resolve()
    if not relativ or eingang.resolve() not in datei.parents or not datei.is_file():
        return None
    try:
        return datei if hash_von(datei) == v.get("hash") else None
    except OSError:
        return None


def neue_berichte(conn, e: Einstellungen, kunden: list[db.Kunde]) -> list[NeuerBericht]:
    """PDFs anywhere below '<customer folder>/<labor_eingang>' that are neither imported nor ignored.
    Sample persons are skipped (they have no intake folder)."""
    gefunden: list[NeuerBericht] = []
    for kunde in kunden:
        if kunde.muster:
            continue
        eingang = _eingang_von(e, kunde)
        if eingang is None:
            continue
        try:
            dateien = _pdfs_im_eingang(eingang)
        except OSError:
            continue
        for datei in dateien:
            try:
                h = _hash_gemerkt(datei)
            except OSError:
                continue
            if db.dokument_mit_hash(conn, kunde.kunden_id, h) is None and not db.ist_ignoriert(conn, h):
                gefunden.append(NeuerBericht(kunde.kunden_id, datei, h, datei.relative_to(eingang).as_posix()))
    return gefunden
