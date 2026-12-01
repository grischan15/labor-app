import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from labor_app.einstellungen import Einstellungen

APP_DIR = Path(__file__).resolve().parents[2]  # apps/labor-app
HOST = "127.0.0.1"
PORT = 5188


@dataclass(frozen=True)
class Pfade:
    tresor: Path
    claude_arbeit: Path
    fertig: Path

    @property
    def db(self) -> Path:
        return self.tresor / "labor.db"

    @property
    def vorlagen(self) -> Path:
        return self.tresor / "vorlagen"

    @property
    def schwaerz_vorlagen(self) -> Path:
        return self.tresor / "schwaerz_vorlagen"

    @property
    def dokumente(self) -> Path:
        return self.tresor / "dokumente"

    def anlegen(self) -> None:
        for p in (self.tresor, self.vorlagen, self.schwaerz_vorlagen, self.dokumente, self.claude_arbeit, self.fertig):
            p.mkdir(parents=True, exist_ok=True)


CLOUD_ORDNER = ("onedrive", "google drive", "googledrive", "dropbox")


def cloud_warnung(tresor: Path) -> str | None:
    """Warntext, wenn der Tresor (Echtdaten) in einem Cloud-Sync-Ordner liegt, sonst None."""
    pfad = str(tresor).lower()
    treffer = next((c for c in CLOUD_ORDNER if c in pfad), None)
    if treffer is None:
        return None
    return (f"Achtung: Der Tresor mit den Echtdaten liegt in einem Cloud-Sync-Ordner ({tresor}). "
            f"Namen und Geburtsdaten werden so in die Cloud synchronisiert. "
            f"Bitte LABOR_BASIS oder LABOR_TRESOR auf einen lokalen Ordner setzen.")


def pfade_aus_umgebung() -> Pfade:
    """LABOR_BASIS bestimmt den Basisordner (Claude_Arbeit, Fertig, _tresor); LABOR_TRESOR kann den Tresor getrennt
    legen. Default ist die Sandbox im App-Ordner (apps/labor-app/.sandbox)."""
    basis = Path(os.environ.get("LABOR_BASIS", APP_DIR / ".sandbox"))
    tresor = Path(os.environ.get("LABOR_TRESOR", basis / "_tresor"))
    return Pfade(tresor=tresor, claude_arbeit=basis / "Claude_Arbeit", fertig=basis / "Fertig")


def pfade_fuer(labordaten: Path) -> Pfade:
    """Layout of the installed app: everything below the labor data folder chosen during setup."""
    tresor = labordaten / "_tresor"
    return Pfade(tresor=tresor, claude_arbeit=labordaten / "Claude_Arbeit", fertig=tresor / "fertig")


def pfade_bestimmen(e: "Einstellungen | None") -> Pfade | None:
    """Environment variables win (development, tests); then the settings file; a frozen build without settings
    needs the setup page (None); running from source falls back to the sandbox."""
    if os.environ.get("LABOR_BASIS") or os.environ.get("LABOR_TRESOR"):
        return pfade_aus_umgebung()
    if e is not None:
        return pfade_fuer(e.labordaten)
    if getattr(sys, "frozen", False):
        return None
    return pfade_aus_umgebung()
