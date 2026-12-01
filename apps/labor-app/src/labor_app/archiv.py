"""Reading the customer archive: folders that are not set up yet, name suggestions, comparison with the template
folder, and creating missing (empty) folders after an explicit click.

Folder names are plain names of real people: they never go into URLs (only `token`), logs or Claude_Arbeit.
Writes to the archive here: only new, empty folders (mkdir without overwrite). File contents are never read."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from labor_app import db, kundenkreis
from labor_app.einstellungen import Einstellungen


@dataclass(frozen=True)
class ArchivOrdner:
    name: str
    token: str
    vorname: str  # suggestion from the folder name
    nachname: str  # suggestion from the folder name


def _norm(name: str) -> str:
    return os.path.normcase(name)


def token(name: str) -> str:
    """Stable, name-free reference to an archive folder for URLs and forms."""
    return hashlib.sha256(_norm(name).encode("utf-8")).hexdigest()[:16]


def name_vorschlag(ordnername: str) -> tuple[str, str]:
    """'Nachname_Vorname[_Weitere]' -> (vorname, nachname). Without '_': ('', ordnername)."""
    teile = [t for t in ordnername.split("_") if t.strip()]
    if "_" not in ordnername or not teile:
        return "", ordnername
    return " ".join(t.strip() for t in teile[1:]), teile[0].strip()


def _ordner(name: str) -> ArchivOrdner:
    vorname, nachname = name_vorschlag(name)
    return ArchivOrdner(name=name, token=token(name), vorname=vorname, nachname=nachname)


def _unterordner(e: Einstellungen) -> list[str]:
    try:
        if not e.kundenarchiv.is_dir():
            return []
        namen = [p.name for p in e.kundenarchiv.iterdir() if p.is_dir()]
    except OSError:
        return []
    return sorted(namen, key=str.casefold)


def _kandidat(e: Einstellungen, name: str) -> bool:
    """A direct subfolder that could be a customer: not the template, not '_...' or '00_...'."""
    return not (_norm(name) == _norm(e.muster) or name.startswith("_") or name.startswith("00_"))


def _zugeordnet(conn) -> set[str]:
    return {_norm(k.kundenordner) for k in kundenkreis.echte(conn) if k.kundenordner}


def uneingerichtete(e: Einstellungen, conn) -> list[ArchivOrdner]:
    """Customer folders in the archive that belong to no customer and are not hidden."""
    vergeben = _zugeordnet(conn)
    versteckt = {_norm(n) for n in db.ausgeblendete(conn)}
    return [_ordner(n) for n in _unterordner(e)
            if _kandidat(e, n) and _norm(n) not in vergeben and _norm(n) not in versteckt]


def ausgeblendet_liste(e: Einstellungen, conn) -> list[ArchivOrdner]:
    """Hidden folders that still exist (and are still not assigned)."""
    vergeben = _zugeordnet(conn)
    versteckt = {_norm(n) for n in db.ausgeblendete(conn)}
    return [_ordner(n) for n in _unterordner(e)
            if _kandidat(e, n) and _norm(n) in versteckt and _norm(n) not in vergeben]


def finden(e: Einstellungen, conn, token: str, auch_ausgeblendet: bool = False) -> ArchivOrdner | None:
    kandidaten = uneingerichtete(e, conn) + (ausgeblendet_liste(e, conn) if auch_ausgeblendet else [])
    return next((o for o in kandidaten if o.token == token), None)


def _kundenpfad(e: Einstellungen, ordnername: str) -> Path | None:
    """The customer folder as a direct child of the archive, or None for names that would leave it."""
    if not ordnername or ordnername in (".", "..") or Path(ordnername).name != ordnername \
            or "/" in ordnername or "\\" in ordnername:
        return None
    return e.kundenarchiv / ordnername


def fehlende_ordner(e: Einstellungen, ordnername: str) -> list[str]:
    """Relative POSIX paths of all folders (every level) of the template folder that the customer folder lacks.
    Parents come before their children. No template or no customer folder -> []."""
    muster = e.kundenarchiv / e.muster
    kunde = _kundenpfad(e, ordnername)
    if kunde is None or not muster.is_dir() or not kunde.is_dir():
        return []
    fehlen: list[str] = []
    for wurzel, ordner, _dateien in os.walk(muster):
        ordner.sort(key=str.casefold)
        for o in ordner:
            rel = (Path(wurzel) / o).relative_to(muster).as_posix()
            if not (kunde / rel).is_dir():
                fehlen.append(rel)
    return fehlen


def ordner_anlegen(e: Einstellungen, ordnername: str, relativ: list[str]) -> list[str]:
    """Create empty folders, only those that `fehlende_ordner` reports (anything else is ignored).
    Never overwrites, never copies files. Returns the requested paths that could not be created."""
    gewuenscht = {PurePosixPath(r).as_posix() for r in relativ}
    kunde = _kundenpfad(e, ordnername)
    nicht: list[str] = []
    for rel in fehlende_ordner(e, ordnername):
        if rel not in gewuenscht:
            continue
        try:
            (kunde / rel).mkdir(exist_ok=False)
        except OSError:
            nicht.append(rel)
    return nicht


def benoetigte_fehlen(e: Einstellungen, kunde: db.Kunde) -> list[str]:
    """Of the lab inbox and the protocols folder, those missing in the assigned customer folder."""
    if not kunde.kundenordner:
        return []
    ordner = e.kundenarchiv / kunde.kundenordner
    return [n for n in (e.labor_eingang, e.protokolle) if not (ordner / n).is_dir()]
