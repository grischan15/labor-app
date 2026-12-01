"""Windows helpers: folder/file dialogs, .lnk shortcuts, autostart. Not covered by tests (real shell needed);
callers receive these functions injectably. tkinter/subprocess are imported only on call."""
import os
from pathlib import Path

from labor_app import marke

ALTER_AUTOSTART_NAME = "Labor-App.lnk"


def verknuepfung_name() -> str:
    """Shortcut file name: the app name from marke.json (checked there to be a valid file name)."""
    return f"{marke.laden().app_name}.lnk"


def _tk_wurzel():
    import tkinter

    wurzel = tkinter.Tk()
    wurzel.withdraw()
    wurzel.attributes("-topmost", True)  # the dialog must not open behind the browser
    wurzel.lift()
    wurzel.focus_force()
    return wurzel


def ordner_waehlen(titel: str, start: Path | None) -> Path | None:
    from tkinter import filedialog

    wurzel = _tk_wurzel()
    try:
        gewaehlt = filedialog.askdirectory(parent=wurzel, title=titel, mustexist=True,
                                           initialdir=str(start) if start else None)
    finally:
        wurzel.destroy()
    return Path(gewaehlt) if gewaehlt else None


def datei_waehlen(titel: str, muster: str) -> Path | None:
    """muster e.g. "*.zip"; several patterns separated by ';'."""
    from tkinter import filedialog

    wurzel = _tk_wurzel()
    try:
        gewaehlt = filedialog.askopenfilename(parent=wurzel, title=titel,
                                              filetypes=[(muster, muster.replace(";", " ")), ("Alle Dateien", "*.*")])
    finally:
        wurzel.destroy()
    return Path(gewaehlt) if gewaehlt else None


# Paths are passed via environment variables, never spliced into the script (no quoting/injection issues).
_LNK_SKRIPT = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LABOR_LNK); "
               "$s.TargetPath = $env:LABOR_ZIEL; "
               "$s.IconLocation = $env:LABOR_ICON; "
               "$s.WorkingDirectory = $env:LABOR_START; "
               "$s.Save()")


def verknuepfung_schreiben(lnk: Path, ziel: Path) -> None:
    import subprocess

    lnk.parent.mkdir(parents=True, exist_ok=True)
    umgebung = dict(os.environ, LABOR_LNK=str(lnk), LABOR_ZIEL=str(ziel), LABOR_ICON=f"{ziel},0",
                    LABOR_START=str(ziel.parent))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _LNK_SKRIPT], env=umgebung,
                   check=True, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _autostart_ordner() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def desktop_ordner() -> Path:
    import subprocess

    try:
        ausgabe = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                  "[Environment]::GetFolderPath('Desktop')"], check=True, capture_output=True,
                                 text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        ausgabe = ""
    if ausgabe:
        return Path(ausgabe)
    return Path(os.environ.get("USERPROFILE") or str(Path.home())) / "Desktop"


def aufraeumen_liste(ordner: Path) -> list[Path]:
    """Old shortcuts in `ordner` that are removed (the shortcut name before the rename); never the current one."""
    aktuell = verknuepfung_name().lower()
    return [p for p in (ordner / ALTER_AUTOSTART_NAME,) if p.name.lower() != aktuell and p.exists()]


def _verknuepfung_setzen(ordner: Path, an: bool, exe: Path) -> None:
    lnk = ordner / verknuepfung_name()
    if an:
        verknuepfung_schreiben(lnk, exe)
    elif lnk.exists():
        lnk.unlink()


def autostart_setzen(an: bool, exe: Path) -> None:
    ordner = _autostart_ordner()
    for alt in aufraeumen_liste(ordner):
        alt.unlink()
    _verknuepfung_setzen(ordner, an, exe)


def desktop_setzen(an: bool, exe: Path) -> None:
    _verknuepfung_setzen(desktop_ordner(), an, exe)
