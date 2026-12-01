"""Einstellungsdatei der installierten App (%APPDATA%\\Labor-App\\einstellungen.json) und Pruefregeln fuer die Pfade."""
import json
import os
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from labor_app.config import CLOUD_ORDNER


@dataclass
class Einstellungen:
    kundenarchiv: Path
    labordaten: Path
    muster: str = "00_Muster_Kunde"
    labor_eingang: str = "20_Anamnese_Labor"
    protokolle: str = "30_Protokolle"
    verknuepfung: str = "40_Claude"
    autostart: bool = True
    desktop: bool = True
    sicherung_ziel: Path | None = None
    sicherung_zuletzt: str | None = None


_PFAD_FELDER = ("kundenarchiv", "labordaten", "sicherung_ziel")


def einstellungs_datei() -> Path:
    if os.environ.get("LABOR_EINSTELLUNGEN"):
        return Path(os.environ["LABOR_EINSTELLUNGEN"])
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Labor-App" / "einstellungen.json"


def laden(datei: Path | None = None) -> Einstellungen | None:
    """Missing, unreadable or invalid file -> None (the app then shows the setup page)."""
    datei = datei or einstellungs_datei()
    try:
        roh = json.loads(datei.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(roh, dict):
        return None
    bekannt = {f.name for f in fields(Einstellungen)}
    werte = {k: v for k, v in roh.items() if k in bekannt}
    if not isinstance(werte.get("kundenarchiv"), str) or not isinstance(werte.get("labordaten"), str):
        return None
    for k in ("muster", "labor_eingang", "protokolle", "verknuepfung"):
        if k in werte and not isinstance(werte[k], str):
            return None
    for k in ("autostart", "desktop"):
        if k in werte and not isinstance(werte[k], bool):
            return None
    for k in ("sicherung_ziel", "sicherung_zuletzt"):
        if werte.get(k) is not None and not isinstance(werte[k], str):
            return None
    for k in _PFAD_FELDER:
        if werte.get(k) is not None:
            werte[k] = Path(werte[k])
    return Einstellungen(**werte)


def speichern(e: Einstellungen, datei: Path | None = None) -> None:
    """Atomic write: temp file in the same folder, then replace."""
    datei = datei or einstellungs_datei()
    datei.parent.mkdir(parents=True, exist_ok=True)
    daten = asdict(e)
    for k in _PFAD_FELDER:
        if daten[k] is not None:
            daten[k] = str(daten[k])
    tmp = datei.with_name(datei.name + ".tmp")
    tmp.write_text(json.dumps(daten, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, datei)


def _voll(p: Path) -> Path:
    return Path(os.path.abspath(p))


def _innerhalb(p: Path, basis: Path) -> bool:
    """True if p equals basis or lies below it (case-insensitive like Windows)."""
    a, b = os.path.normcase(str(_voll(p))), os.path.normcase(str(_voll(basis)))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def _google_drive_laufwerk(p: Path) -> bool:
    """Google Drive for desktop mounts a virtual drive labelled 'Google Drive' (detectable on Windows only)."""
    laufwerk = _voll(p).drive
    if os.name != "nt" or not laufwerk:
        return False
    try:
        import ctypes
        name = ctypes.create_unicode_buffer(261)
        dateisystem = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(laufwerk + "\\", name, 261, None, None, None,
                                                          dateisystem, 261)
    except (AttributeError, OSError):
        return False
    if not ok:
        return False
    return "google" in name.value.lower() or "googledrivefs" in dateisystem.value.lower()


def ist_cloud(p: Path) -> bool:
    pfad = str(_voll(p)).lower()
    if any(c in pfad for c in CLOUD_ORDNER):
        return True
    profil = os.environ.get("USERPROFILE")
    if profil:
        try:
            rest = _voll(p).relative_to(_voll(Path(profil)))
        except ValueError:
            rest = None
        if rest is not None and rest.parts and rest.parts[0].lower().startswith("onedrive"):
            return True
    return _google_drive_laufwerk(p)


def kundenarchiv_pruefen(p: Path) -> list[str]:
    fehler = []
    if not p.exists():
        fehler.append(f"Den Ordner {p} gibt es nicht. Wähle bitte den Ordner, in dem deine Kundenordner liegen.")
    elif not p.is_dir():
        fehler.append(f"{p} ist kein Ordner.")
    if ist_cloud(p):
        fehler.append(f"{p} liegt in einem Cloud-Ordner. Die App arbeitet nur mit lokalen Ordnern, "
                      f"damit Namen und Geburtsdaten nicht unbemerkt in die Cloud wandern.")
    return fehler


_LABOR_ORDNER = re.compile(r"^(\d{2})_LABOR$", re.IGNORECASE)


def _frei(ordner: Path) -> bool:
    if not ordner.exists():
        return True
    if not ordner.is_dir():
        return False
    inhalt = list(ordner.iterdir())
    return not inhalt or (ordner / "_tresor").is_dir()  # empty, or already our own labor data


def _nummer(name: str) -> str | None:
    """Two-digit prefix of names like '05_BUCHHALTUNG', else None."""
    return name[:2] if len(name) > 3 and name[:2].isdigit() and name[2] == "_" else None


def labordaten_vorschlag(kundenarchiv: Path) -> Path:
    """<parent of the customer archive>\\NN_LABOR with the first number not used by any sibling.

    An existing NN_LABOR that is empty or already holds our labor data is reused.
    """
    eltern = _voll(kundenarchiv).parent
    geschwister = sorted(eltern.iterdir()) if eltern.is_dir() else []
    for g in geschwister:
        if _nummer(g.name) and g.name[3:].upper() == "LABOR" and _frei(g):
            return g
    belegt = {_nummer(g.name) for g in geschwister}
    for nr in range(5, 98):
        if f"{nr:02d}" not in belegt:
            return eltern / f"{nr:02d}_LABOR"
    return eltern / "LABOR"


def labordaten_pruefen(p: Path, kundenarchiv: Path, programm: Path) -> list[str]:
    fehler = []
    if _innerhalb(p, kundenarchiv):
        fehler.append("Die Labordaten dürfen nicht im Kundenarchiv liegen. Ihr Pfad wird mit Cowork geteilt "
                      "und darf deshalb keinen Kundennamen enthalten.")
    elif _innerhalb(kundenarchiv, p):
        fehler.append("Das Kundenarchiv darf nicht innerhalb der Labordaten liegen. Wähle einen Ordner daneben.")
    if _innerhalb(p, programm):
        fehler.append("Die Labordaten dürfen nicht im Programmordner liegen, weil der bei jedem Update "
                      "komplett ersetzt wird.")
    if ist_cloud(p):
        fehler.append(f"{p} liegt in einem Cloud-Ordner. Die Labordaten enthalten Namen und Geburtsdaten "
                      f"und müssen deshalb lokal bleiben.")
    if p.exists() and not p.is_dir():
        fehler.append(f"{p} ist eine Datei, kein Ordner.")
    if kundenarchiv.is_dir():
        kunden = {os.path.normcase(k.name) for k in kundenarchiv.iterdir() if k.is_dir()}
        if any(os.path.normcase(teil) in kunden for teil in _voll(p).parts[1:]):
            fehler.append("Der Pfad der Labordaten enthält den Namen eines Kundenordners. Wähle einen Pfad "
                          "ohne Kundennamen, denn Cowork sieht ihn.")
    return fehler
