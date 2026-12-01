"""Template management: rename, trash, restore, replace and the save check (no silent overwrite).

`art` is "tabelle" (table templates, `pfade.vorlagen`) or "schwaerz" (redaction templates,
`pfade.schwaerz_vorlagen`). Deleted templates go to `<ordner>/_papierkorb/<YYYYMMDD_HHMMSS>_<datei>.json`; nothing
is ever deleted for good. Renaming rewrites the template file, `dokument.vorlage` (table path) and the copy of the
template in every report state in the vault - all or nothing.
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from labor_app.config import Pfade
from labor_app.pipeline import schwaerzung as sz
from labor_app.pipeline import vorlage as vl

ARTEN = ("tabelle", "schwaerz")
PAPIERKORB = "_papierkorb"
_KORB_DATEI = re.compile(r"(\d{8}_\d{6})_.+\.json")
_ZUSTAND = {"tabelle": "zustand.json", "schwaerz": "pdfweg.json"}


class VerwaltungsFehler(ValueError):
    """Message in German, shown to the user as is."""


# ---------------------------------------------------------------- helpers

def _ordner(pfade: Pfade, art: str) -> Path:
    if art == "tabelle":
        return pfade.vorlagen
    if art == "schwaerz":
        return pfade.schwaerz_vorlagen
    raise VerwaltungsFehler("Unbekannte Art von Vorlage.")


def _korb(pfade: Pfade, art: str) -> Path:
    return _ordner(pfade, art) / PAPIERKORB


def dateiname(name: str) -> str:
    return vl.dateiname(name)  # same rule for both kinds (sz.dateiname delegates to it)


def _name_in(pfad: Path) -> str | None:
    try:
        name = json.loads(pfad.read_text(encoding="utf-8")).get("name")
    except (ValueError, OSError, AttributeError):
        return None
    return name if isinstance(name, str) else None


def _belegt(ordner: Path, name: str) -> Path | None:
    """File in `ordner` (not in the trash) whose name equals `dateiname(name)`, case does not matter."""
    ziel = dateiname(name).casefold()
    if not ordner.is_dir():
        return None
    return next((p for p in sorted(ordner.glob("*.json")) if p.is_file() and p.name.casefold() == ziel), None)


def _datei_von(pfade: Pfade, art: str, name: str) -> Path | None:
    p = _belegt(_ordner(pfade, art), name)
    return p if p is not None and _name_in(p) == name else None


def _pruefen(art: str, roh: dict) -> None:
    """The template must load and be valid, otherwise nothing is written."""
    try:
        vorlage = (vl.Vorlage if art == "tabelle" else sz.SchwaerzVorlage).from_dict(roh)
    except (ValueError, TypeError) as e:
        raise VerwaltungsFehler(f"Die Vorlage ist nicht lesbar: {e}") from None
    fehler = vorlage.validieren()
    if fehler:
        raise VerwaltungsFehler(" ".join(fehler))


def _schreiben(pfad: Path, roh: dict) -> None:
    tmp = pfad.with_name(pfad.name + ".tmp")
    tmp.write_text(json.dumps(roh, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(pfad)


def _zustand_schreiben(pfad: Path, daten: dict) -> None:
    """One report state, atomically (tmp + replace), in the same format as the pipeline writes it."""
    tmp = pfad.with_name(pfad.name + ".tmp")
    tmp.write_text(json.dumps(daten, ensure_ascii=False), encoding="utf-8")
    tmp.replace(pfad)


def _zustaende(pfade: Pfade, art: str) -> list[Path]:
    if not pfade.dokumente.is_dir():
        return []
    return [p / _ZUSTAND[art] for p in sorted(pfade.dokumente.iterdir())
            if p.is_dir() and re.fullmatch(r"[0-9a-f]{32}", p.name) and (p / _ZUSTAND[art]).is_file()]


def _korb_ziel(pfade: Pfade, art: str, datei: str) -> Path:
    korb = _korb(pfade, art)
    korb.mkdir(parents=True, exist_ok=True)
    stempel = datetime.now().strftime("%Y%m%d_%H%M%S")
    ziel, n = korb / f"{stempel}_{datei}", 2
    while ziel.exists():
        ziel = korb / f"{stempel}_{Path(datei).stem}_{n}.json"
        n += 1
    return ziel


# ---------------------------------------------------------------- queries

def existiert(pfade: Pfade, art: str, name: str) -> bool:
    return _datei_von(pfade, art, name) is not None


def kollision(pfade: Pfade, art: str, name: str, ausser: str | None = None) -> str | None:
    """Name of the template whose file name `dateiname(name)` is taken (case does not matter), else None. The
    template `ausser` (the one being renamed) does not count."""
    p = _belegt(_ordner(pfade, art), name)
    if p is None:
        return None
    besitzer = _name_in(p) or p.name
    return None if ausser is not None and besitzer == ausser else besitzer


def speichern_pruefen(pfade: Pfade, art: str, name: str, basis_name: str | None) -> str:
    """What saving under `name` means, for a wizard that started from `basis_name` (None = new template).
    A file name taken by another name ("Labor A" / "Labor-A") always asks first, even if it is the start template."""
    name = name.strip()
    if basis_name is not None and name == basis_name:
        return "aktualisieren"
    if kollision(pfade, art, name) is not None:
        return "ersetzen_oder_anderer_name"
    return "umbenennen_oder_kopie" if basis_name is not None else "neu"


def nutzungen(conn, name: str) -> int:
    """Reports of real customers that use this table template (sample reports do not count)."""
    return conn.execute("SELECT COUNT(*) FROM dokument d JOIN kunde k ON k.kunden_id = d.kunden_id "
                        "WHERE d.vorlage = ? AND k.muster = 0", (name,)).fetchone()[0]


def papierkorb(pfade: Pfade, art: str) -> list[dict]:
    korb = _korb(pfade, art)
    if not korb.is_dir():
        return []
    eintraege = []
    for p in korb.glob("*.json"):
        m = _KORB_DATEI.fullmatch(p.name)
        if not p.is_file() or m is None:
            continue
        geloescht = datetime.strptime(m.group(1), "%Y%m%d_%H%M%S")
        eintraege.append({"datei": p.name, "name": _name_in(p) or "", "geloescht_am": geloescht.strftime("%d.%m.%Y %H:%M")})
    return sorted(eintraege, key=lambda e: e["datei"], reverse=True)


# ---------------------------------------------------------------- changes

def umbenennen(pfade: Pfade, conn, art: str, alt: str, neu: str) -> None:
    """New file -> `dokument.vorlage` (one transaction, table path) -> the template copy in every report state ->
    remove the old file. Any error: everything back as before, `VerwaltungsFehler`."""
    ordner = _ordner(pfade, art)
    neu = neu.strip()
    alt_pfad = _datei_von(pfade, art, alt)
    if alt_pfad is None:
        raise VerwaltungsFehler(f"Die Vorlage '{alt}' gibt es nicht mehr. Lade die Seite neu.")
    if not neu:
        raise VerwaltungsFehler("Der neue Name ist leer. Gib der Vorlage einen Namen.")
    if neu == alt:
        return
    besitzer = kollision(pfade, art, neu, ausser=alt)
    if besitzer is not None:
        raise VerwaltungsFehler(f"Den Namen gibt es schon (Vorlage '{besitzer}'). Wähle einen anderen Namen.")
    alt_bytes = alt_pfad.read_bytes()
    roh = {**json.loads(alt_bytes.decode("utf-8")), "name": neu}
    _pruefen(art, roh)
    neu_pfad = ordner / dateiname(neu)
    gleiche_datei = neu_pfad.name.casefold() == alt_pfad.name.casefold()
    geschrieben: list[tuple[Path, bytes]] = []
    datei_neu = False
    try:
        _schreiben(neu_pfad, roh)
        datei_neu = True
        if art == "tabelle":
            conn.execute("UPDATE dokument SET vorlage = ? WHERE vorlage = ?", (neu, alt))
        for pfad in _zustaende(pfade, art):
            vorher = pfad.read_bytes()
            z = json.loads(vorher.decode("utf-8"))
            if isinstance(z.get("vorlage"), dict) and z["vorlage"].get("name") == alt:
                z["vorlage"] = {**z["vorlage"], "name": neu}
                geschrieben.append((pfad, vorher))
                _zustand_schreiben(pfad, z)
        conn.commit()
    except Exception as e:
        conn.rollback()
        for pfad, vorher in reversed(geschrieben):
            pfad.write_bytes(vorher)
        if datei_neu:
            if gleiche_datei:
                alt_pfad.write_bytes(alt_bytes)
            else:
                neu_pfad.unlink(missing_ok=True)
        raise VerwaltungsFehler(f"Umbenennen hat nicht geklappt, es ist nichts verändert. ({e})") from None
    if not gleiche_datei:
        alt_pfad.unlink()


def loeschen(pfade: Pfade, conn, art: str, name: str) -> Path:
    """Move the template into the trash. Reports keep their copy of it and `dokument.vorlage`."""
    pfad = _datei_von(pfade, art, name)
    if pfad is None:
        raise VerwaltungsFehler(f"Die Vorlage '{name}' gibt es nicht mehr. Lade die Seite neu.")
    ziel = _korb_ziel(pfade, art, pfad.name)
    pfad.replace(ziel)
    return ziel


def wiederherstellen(pfade: Pfade, art: str, datei: str, neuer_name: str | None = None) -> str:
    """Bring a template back from the trash; returns its name. A taken name needs `neuer_name`."""
    korb = _korb(pfade, art)
    erlaubt = {p.name for p in korb.glob("*.json")} if korb.is_dir() else set()
    if not datei or datei != Path(datei).name or "/" in datei or "\\" in datei or datei not in erlaubt:
        raise VerwaltungsFehler("Diese Datei liegt nicht im Papierkorb.")
    quelle = korb / datei
    try:
        roh = json.loads(quelle.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        raise VerwaltungsFehler("Die Vorlage im Papierkorb ist nicht lesbar.") from None
    if not isinstance(roh, dict):
        raise VerwaltungsFehler("Die Vorlage im Papierkorb ist nicht lesbar.")
    if neuer_name is not None and neuer_name.strip():
        roh["name"] = neuer_name.strip()
    name = roh.get("name")
    if not isinstance(name, str) or not name.strip():
        raise VerwaltungsFehler("Die Vorlage hat keinen Namen. Gib ihr beim Wiederherstellen einen Namen.")
    besitzer = kollision(pfade, art, name)
    if besitzer is not None:
        raise VerwaltungsFehler(f"Den Namen gibt es schon (Vorlage '{besitzer}'). Gib der Vorlage beim "
                                f"Wiederherstellen einen anderen Namen.")
    try:
        (vl.Vorlage if art == "tabelle" else sz.SchwaerzVorlage).from_dict(roh)
    except (ValueError, TypeError) as e:
        raise VerwaltungsFehler(f"Die Vorlage im Papierkorb ist nicht lesbar: {e}") from None
    _schreiben(_ordner(pfade, art) / dateiname(name), roh)
    quelle.unlink()
    return name


def ersetzen(pfade: Pfade, art: str, vorlage_dict: dict) -> None:
    """Save `vorlage_dict`; the template that holds its file name goes into the trash first."""
    _pruefen(art, vorlage_dict)
    ordner = _ordner(pfade, art)
    ordner.mkdir(parents=True, exist_ok=True)
    alt = _belegt(ordner, vorlage_dict["name"])
    ziel = ordner / dateiname(vorlage_dict["name"])
    if alt is not None:
        shutil.copy2(alt, _korb_ziel(pfade, art, alt.name))
    _schreiben(ziel, vorlage_dict)
    if alt is not None and alt.name != ziel.name and alt.exists() and not alt.samefile(ziel):
        alt.unlink()
