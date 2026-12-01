"""Backup and restore of the lab data (_tresor + Claude_Arbeit) as one ZIP file.

The ZIP is built and read only in _zip_schreiben/_zip_lesen, so encryption can be added there later.
Fail closed: a damaged or suspicious ZIP never touches the current data."""
import os
import shutil
import sqlite3
import tempfile
import zipfile
import zlib
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath

from labor_app.config import Pfade
from labor_app.einstellungen import Einstellungen, ist_cloud

TRESOR = "_tresor"
ARBEIT = "Claude_Arbeit"
DB_EINTRAG = f"{TRESOR}/labor.db"
ERINNERUNG_TAGE = 7
_DB_NEBEN = ("labor.db", "labor.db-wal", "labor.db-shm", "labor.db-journal")


class SicherungDefekt(Exception):
    """The backup file is damaged or not trustworthy."""


# --- ZIP layer (encryption would go here) ----------------------------------------------------------------------

def _zip_schreiben(ziel: Path, eintraege: list[tuple[str, Path]]) -> None:
    tmp = ziel.with_name(ziel.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, quelle in eintraege:
                zf.write(quelle, name)
        os.replace(tmp, ziel)
    finally:
        tmp.unlink(missing_ok=True)


def _zip_lesen(zip_pfad: Path) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(zip_pfad, "r")
    except (zipfile.BadZipFile, OSError, NotImplementedError, ValueError) as fehler:
        raise SicherungDefekt(f"{zip_pfad.name} ist keine lesbare Sicherungsdatei.") from fehler


# --- helpers ---------------------------------------------------------------------------------------------------

def _frei(ordner: Path, name: str) -> Path:
    ziel = ordner / name
    nr = 2
    while ziel.exists():
        ziel = ordner / f"{Path(name).stem}_{nr}{Path(name).suffix}"
        nr += 1
    return ziel


def _eintraege(pfade: Pfade, work: Path) -> list[tuple[str, Path]]:
    """All files of both folders. The database is copied consistently through SQLite's backup API."""
    ergebnis: list[tuple[str, Path]] = []
    for prefix, wurzel in ((TRESOR, pfade.tresor), (ARBEIT, pfade.claude_arbeit)):
        if not wurzel.is_dir():
            continue
        for datei in sorted(wurzel.rglob("*")):
            if not datei.is_file():
                continue
            rel = datei.relative_to(wurzel)
            if prefix == TRESOR and len(rel.parts) == 1 and rel.name in _DB_NEBEN:
                continue
            ergebnis.append((f"{prefix}/{rel.as_posix()}", datei))
    if pfade.db.is_file():
        kopie = work / "labor.db"
        quelle = sqlite3.connect(pfade.db)
        try:
            ziel = sqlite3.connect(kopie)
            try:
                quelle.backup(ziel)
            finally:
                ziel.close()
        finally:
            quelle.close()
        ergebnis.append((DB_EINTRAG, kopie))
    return ergebnis


def _sichern(pfade: Pfade, ziel: Path, mit_pruefung: bool) -> Path:
    ziel.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ziel.parent) as work:
        _zip_schreiben(ziel, _eintraege(pfade, Path(work)))
    if mit_pruefung:
        try:
            pruefen(ziel)
        except SicherungDefekt:
            ziel.unlink(missing_ok=True)
            raise
    return ziel


def _zeitstempel(jetzt: datetime) -> str:
    return jetzt.strftime("%Y-%m-%d_%H%M")


# --- public API ------------------------------------------------------------------------------------------------

def sichern(pfade: Pfade, ziel_ordner: Path, jetzt: datetime) -> Path:
    if ist_cloud(ziel_ordner):
        raise ValueError(f"{ziel_ordner} liegt in einem Cloud-Ordner. Die Sicherung enthält Namen und "
                         f"Geburtsdaten und muss deshalb auf einem lokalen Laufwerk liegen.")
    ziel = _frei(ziel_ordner, f"Labor-Sicherung_{_zeitstempel(jetzt)}.zip")
    return _sichern(pfade, ziel, mit_pruefung=True)


def _name_pruefen(name: str) -> None:
    pfad = PurePosixPath(name)
    if "\\" in name or ":" in name or pfad.is_absolute() or ".." in pfad.parts or not pfad.parts \
            or pfad.parts[0] not in (TRESOR, ARBEIT) or len(pfad.parts) < 2:
        raise SicherungDefekt(f"Die Sicherung enthält einen unzulässigen Pfad ({name}).")


def pruefen(zip_pfad: Path) -> None:
    with _zip_lesen(zip_pfad) as zf:
        try:
            namen = [i.filename for i in zf.infolist() if not i.is_dir()]
            for name in zf.namelist():
                _name_pruefen(name)
            if zf.testzip() is not None:
                raise SicherungDefekt("Die Sicherung ist beschädigt (Prüfsumme stimmt nicht).")
            if DB_EINTRAG not in namen:
                raise SicherungDefekt("In der Sicherung fehlt die Datenbank.")
            with tempfile.TemporaryDirectory() as work:
                db_datei = Path(work) / "labor.db"
                db_datei.write_bytes(zf.read(DB_EINTRAG))
                try:
                    conn = sqlite3.connect(db_datei)
                    try:
                        ok = conn.execute("PRAGMA integrity_check").fetchone()
                        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
                    finally:
                        conn.close()
                except sqlite3.Error as fehler:
                    raise SicherungDefekt("Die Datenbank in der Sicherung lässt sich nicht öffnen.") from fehler
                if not ok or ok[0] != "ok":
                    raise SicherungDefekt("Die Datenbank in der Sicherung ist beschädigt.")
        except (zipfile.BadZipFile, OSError, RuntimeError, EOFError, zlib.error) as fehler:
            raise SicherungDefekt("Die Sicherung ist beschädigt und lässt sich nicht lesen.") from fehler


def _entpacken(zf: zipfile.ZipFile, prefix: str, ziel: Path) -> None:
    if ziel.exists():
        shutil.rmtree(ziel)
    ziel.mkdir(parents=True)
    wurzel = os.path.abspath(ziel)
    for info in zf.infolist():
        if info.is_dir() or PurePosixPath(info.filename).parts[0] != prefix:
            continue
        rel = PurePosixPath(info.filename).relative_to(prefix)
        datei = Path(os.path.abspath(ziel / Path(*rel.parts)))
        if os.path.commonpath([wurzel, datei]) != wurzel:
            raise SicherungDefekt(f"Die Sicherung enthält einen unzulässigen Pfad ({info.filename}).")
        datei.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as quelle, open(datei, "wb") as aus:
            shutil.copyfileobj(quelle, aus)


def wiederherstellen(pfade: Pfade, zip_pfad: Path, jetzt: datetime) -> Path:
    """Check the ZIP, save the current state automatically, then swap the folders. Returns the automatic backup."""
    pruefen(zip_pfad)
    auto_ordner = pfade.tresor.parent / "_sicherung"
    auto = _sichern(pfade, _frei(auto_ordner, f"Labor-Sicherung_vor-Wiederherstellung_{_zeitstempel(jetzt)}.zip"),
                    mit_pruefung=pfade.db.is_file())
    ziele = ((TRESOR, pfade.tresor), (ARBEIT, pfade.claude_arbeit))
    neu = {p: z.with_name(z.name + ".neu") for p, z in ziele}
    alt = {p: z.with_name(z.name + ".alt") for p, z in ziele}
    getauscht: list[str] = []
    try:
        with _zip_lesen(zip_pfad) as zf:
            for prefix, _ in ziele:
                _entpacken(zf, prefix, neu[prefix])
        for prefix, ziel in ziele:
            if alt[prefix].exists():
                shutil.rmtree(alt[prefix])
            if ziel.exists():
                os.replace(ziel, alt[prefix])
            getauscht.append(prefix)
            os.replace(neu[prefix], ziel)
    except BaseException:
        for prefix, ziel in ziele:  # roll back: put the old folders back
            if prefix in getauscht and alt[prefix].exists():
                if ziel.exists():
                    shutil.rmtree(ziel, ignore_errors=True)
                os.replace(alt[prefix], ziel)
            shutil.rmtree(neu[prefix], ignore_errors=True)
        raise
    for prefix, _ in ziele:
        shutil.rmtree(alt[prefix], ignore_errors=True)
    return auto


def erinnerung(e: Einstellungen | None, jetzt: datetime) -> str | None:
    if e is None:
        return None
    try:
        zuletzt = datetime.fromisoformat(e.sicherung_zuletzt) if e.sicherung_zuletzt else None
    except ValueError:
        zuletzt = None
    if zuletzt is None:
        return "Du hast noch keine Sicherung gemacht. Ohne Sicherung sind deine Labordaten weg, wenn der Rechner ausfällt."
    if jetzt - zuletzt > timedelta(days=ERINNERUNG_TAGE):
        return (f"Deine letzte Sicherung ist vom {zuletzt.strftime('%d.%m.%Y')} und damit älter als "
                f"{ERINNERUNG_TAGE} Tage. Sichere bitte wieder.")
    return None
