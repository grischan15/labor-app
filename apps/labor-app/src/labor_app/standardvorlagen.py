"""Install the bundled standard templates once: never overwrite, never bring back what the user deleted."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from labor_app.config import Pfade

MERKLISTE = "standardvorlagen.json"
ARTEN = ("vorlagen", "schwaerz_vorlagen")


def quelle_im_paket() -> Path | None:
    """Folder with the bundled templates next to the frozen executable; None when running from source."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).parent / "standardvorlagen"


def _merkliste_lesen(pfad: Path) -> dict[str, list[str]]:
    try:
        daten = json.loads(pfad.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {art: [] for art in ARTEN}
    if not isinstance(daten, dict):
        return {art: [] for art in ARTEN}
    return {art: [n for n in daten.get(art, []) if isinstance(n, str)] for art in ARTEN}


def einspielen(quelle: Path, pfade: Pfade) -> list[str]:
    """Copy new template files from quelle into the vault. A file is copied only if it was never installed
    before (remembered in the vault) and no file of that name exists. Returns the newly copied file names."""
    if quelle is None or not quelle.is_dir():
        return []
    ziele = {"vorlagen": pfade.vorlagen, "schwaerz_vorlagen": pfade.schwaerz_vorlagen}
    merkliste_pfad = pfade.tresor / MERKLISTE
    merkliste = _merkliste_lesen(merkliste_pfad)
    neu: list[str] = []
    for art in ARTEN:
        art_quelle = quelle / art
        if not art_quelle.is_dir():
            continue
        for datei in sorted(art_quelle.glob("*.json")):
            if datei.name in merkliste[art]:
                continue
            ziel = ziele[art] / datei.name
            if ziel.exists():
                continue
            ziele[art].mkdir(parents=True, exist_ok=True)
            shutil.copyfile(datei, ziel)
            merkliste[art].append(datei.name)
            neu.append(datei.name)
    if neu:
        pfade.tresor.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=pfade.tresor, prefix=MERKLISTE + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(merkliste, ensure_ascii=False, indent=2))
            os.replace(tmp_name, merkliste_pfad)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
    return neu
