"""Link between the app and the customer archive: folder suggestions, copy from the template folder, shortcut,
Cowork instructions. The archive is written only by: template copy (new customer), the .lnk shortcut and (archiv.py) new empty folders."""
from __future__ import annotations

import os
import re
import shutil
import unicodedata
from importlib import resources
from pathlib import Path

from labor_app import db
from labor_app.einstellungen import Einstellungen

_UNERLAUBT = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def normiert(text: str) -> str:
    """Lowercase, ae/oe/ue/ss, no spaces, hyphens or underscores."""
    t = text.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[\s_\-]+", "", t)


def _gleich(a: str, b: str) -> bool:
    return os.path.normcase(a) == os.path.normcase(b)


def kandidaten(archiv: Path, kunde: db.Kunde, vergeben: set[str]) -> list[str]:
    """Folder names in the archive that look like '<Nachname>_<Vorname>' (tolerant), without taken ones."""
    if not archiv.is_dir():
        return []
    nach, vor = normiert(kunde.nachname), normiert(kunde.vorname)
    ziele = {nach + vor, vor + nach}
    treffer = []
    for p in sorted(archiv.iterdir(), key=lambda q: q.name.lower()):
        if not p.is_dir() or normiert(p.name) not in ziele:
            continue
        if any(_gleich(p.name, v) for v in vergeben):
            continue
        treffer.append(p.name)
    return treffer


def _ordner_ziel_name(kunde: db.Kunde) -> str:
    name = _UNERLAUBT.sub("", f"{kunde.nachname}_{kunde.vorname}").strip(" .")
    return name or kunde.kunden_id


def aus_muster_anlegen(archiv: Path, muster: str, kunde: db.Kunde) -> str:
    """Copy the template folder to '<Nachname>_<Vorname>'. Existing target: copy nothing, return its name.
    A copy that fails halfway is removed again - only the folder this call created, never an existing one."""
    if not archiv.is_dir():
        raise ValueError(f"Der Kundenarchiv-Ordner {archiv} gibt es nicht. Prüfe den Ordner in den Einstellungen.")
    name = _ordner_ziel_name(kunde)
    ziel = archiv / name
    if ziel.exists():
        return name
    quelle = archiv / muster
    try:
        ziel.mkdir()  # exist_ok=False: if someone else created it meanwhile, it is not ours to fill or remove
    except FileExistsError:
        return name
    if quelle.is_dir():
        try:
            shutil.copytree(quelle, ziel, dirs_exist_ok=True)
        except BaseException:
            shutil.rmtree(ziel, ignore_errors=True)
            raise
    return name


def kundenordner(e: Einstellungen, kunde: db.Kunde) -> Path | None:
    if not kunde.kundenordner:
        return None
    return e.kundenarchiv / kunde.kundenordner


def verknuepfung_sicherstellen(e: Einstellungen, kunde: db.Kunde, claude_ordner: Path, schreiber) -> str | None:
    """Shortcut '<verknuepfung>.lnk' in the customer folder -> Claude folder. Only if a folder is assigned; never overwrite.
    Returns None on success (or nothing to do), else the reason in German."""
    ordner = kundenordner(e, kunde)
    if ordner is None:
        return None
    if not ordner.is_dir():
        return f"Der Kundenordner {ordner.name} gibt es nicht (mehr). Prüfe die Zuordnung auf der Kundenseite."
    lnk = ordner / f"{e.verknuepfung}.lnk"
    if lnk.exists():
        return None
    try:
        schreiber(lnk, claude_ordner)
    except Exception as fehler:  # shell, permissions, missing PowerShell: the caller offers a retry
        return f"Die Verknüpfung konnte nicht angelegt werden ({type(fehler).__name__}). Versuche es erneut."
    return None


def cowork_wurzel_schreiben(claude_arbeit: Path) -> None:
    """Rules for the whole Claude_Arbeit folder (Cowork may bind it as a whole). Written only if missing: a file the
    user adapted stays as it is."""
    ziel = claude_arbeit / "CLAUDE.md"
    if ziel.exists():
        return
    text = (resources.files("labor_app") / "vorlagen_text" / "cowork_CLAUDE_wurzel.md").read_text(encoding="utf-8")
    claude_arbeit.mkdir(parents=True, exist_ok=True)
    ziel.write_text(text, encoding="utf-8")


def cowork_anleitung_schreiben(claude_ordner: Path, kunden_id: str) -> None:
    ziel = claude_ordner / "CLAUDE.md"
    if ziel.exists():
        return
    text = (resources.files("labor_app") / "vorlagen_text" / "cowork_CLAUDE.md").read_text(encoding="utf-8")
    claude_ordner.mkdir(parents=True, exist_ok=True)
    ziel.write_text(text.replace("{ID}", kunden_id), encoding="utf-8")
