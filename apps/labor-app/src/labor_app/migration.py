"""One-off migration of old customer ids to the new format (year-month-initials).

Order in ausfuehren: backup -> pre-check -> compute new file contents (in memory) -> journal -> DB transaction
(uncommitted) -> rename folders -> write files -> rename anonymised files -> commit -> delete journal.
Any failure before the commit undoes everything best-effort. Outputs contain ids and counts only, never names or
paths of customer folders (exception texts of the OS contain paths, so they are never passed on).
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import zipfile
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path

from docx import Document

from labor_app import db
from labor_app.config import Pfade
from labor_app.kunden import claude_ordner, fertig_ordner, originale_ordner

SICHERUNG_ORDNER = "_sicherung"
JOURNAL_ENDUNG = "_id_migration.journal.json"


class MigrationFehler(ValueError):
    """Error whose message is safe to print (ids and counts only)."""


@dataclass
class MigrationsPlan:
    eintraege: list[tuple[str, str]]  # (old_id, new_id)
    ordner: int
    dateien: int
    sicherung: Path | None = None


@contextlib.contextmanager
def _sicher(kunden_id: str):
    """Turn OS/library errors (whose text may contain paths with names) into name-free ones."""
    try:
        yield
    except MigrationFehler:
        raise
    except Exception as exc:
        raise MigrationFehler(f"{type(exc).__name__} bei Kunde {kunden_id}") from None


def _journale(pfade: Pfade) -> list[Path]:
    ordner = pfade.claude_arbeit.parent / SICHERUNG_ORDNER
    return sorted(ordner.glob(f"*{JOURNAL_ENDUNG}")) if ordner.is_dir() else []


def journal_pruefen(pfade: Pfade) -> None:
    j = _journale(pfade)
    if j:
        raise MigrationFehler(
            "Eine fruehere Migration wurde unterbrochen. Bitte nichts weiter tun und die Sicherung "
            f"zurueckspielen (Ordner {SICHERUNG_ORDNER}, Journal {j[0].name}). Erst danach neu starten.")


def _monat(kunde: db.Kunde) -> date:
    try:
        return date.fromisoformat(kunde.angelegt[:10])
    except ValueError:
        raise MigrationFehler(f"Kunde {kunde.kunden_id}: Anlegedatum ist unlesbar.") from None


def _neue_ids(conn) -> list[tuple[str, str]]:
    reserviert: set[str] = set()
    eintraege: list[tuple[str, str]] = []
    for alt in db.alte_ids(conn):
        kunde = db.kunde_laden(conn, alt)
        neu = db.neue_kunden_id(conn, kunde.vorname, kunde.nachname, _monat(kunde), reserviert)
        reserviert.add(neu)
        eintraege.append((alt, neu))
    return eintraege


def _ordner_paare(pfade: Pfade, kunde: db.Kunde, neu: str) -> list[tuple[Path, Path]]:
    """(old, new) for claude folder, finished folder, originals folder - in this order."""
    k_neu = replace(kunde, kunden_id=neu)
    return [(claude_ordner(pfade, kunde.kunden_id), claude_ordner(pfade, neu)),
            (fertig_ordner(pfade, kunde), fertig_ordner(pfade, k_neu)),
            (originale_ordner(pfade, kunde), originale_ordner(pfade, k_neu))]


def _text_umschreiben(text: str, alt: str, neu: str) -> str:
    # bare id with the same boundaries as rueckweg._FREIE_ID (covers {{ID.FELD}} and [ID] as well)
    return re.sub(r"(?<![\w-])" + re.escape(alt) + r"(?![\w-])", lambda m: neu, text)


def _absaetze(doc):
    yield from doc.paragraphs
    stack = list(doc.tables)
    while stack:
        t = stack.pop()
        for row in t.rows:
            for cell in row.cells:
                yield from cell.paragraphs
                stack.extend(cell.tables)


def _docx_umschreiben(daten: bytes, alt: str, neu: str) -> bytes | None:
    doc = Document(io.BytesIO(daten))
    geaendert = False
    for absatz in _absaetze(doc):
        if not absatz.runs:
            continue
        alt_text = "".join(r.text for r in absatz.runs)
        neu_text = _text_umschreiben(alt_text, alt, neu)
        if neu_text != alt_text:
            # a placeholder may be split across runs: write the joined text into the first run
            absatz.runs[0].text = neu_text
            for r in absatz.runs[1:]:
                r.text = ""
            geaendert = True
    if not geaendert:
        return None
    puffer = io.BytesIO()
    doc.save(puffer)
    return puffer.getvalue()


def _neu_inhalt(datei: Path, alt: str, neu: str) -> bytes | None:
    """New file content, or None if nothing changes."""
    roh = datei.read_bytes()
    if datei.suffix.lower() == ".md":
        text = roh.decode("utf-8")
        ersetzt = _text_umschreiben(text, alt, neu)
        return None if ersetzt == text else ersetzt.encode("utf-8")
    return _docx_umschreiben(roh, alt, neu)


def _ist_link(p: Path) -> bool:
    return p.is_symlink() or p.is_junction()


def _alle_dateien(wurzel: Path):
    """Regular files below wurzel; never follows symlinks or junctions (they may point outside or loop)."""
    if not wurzel.is_dir() or _ist_link(wurzel):
        return
    for ordner, unterordner, dateien in os.walk(wurzel, followlinks=False):
        wurzel_ordner = Path(ordner)
        unterordner[:] = sorted(d for d in unterordner if not _ist_link(wurzel_ordner / d))
        for name in sorted(dateien):
            p = wurzel_ordner / name
            if not _ist_link(p):
                yield p


def _dateien(ordner: Path):
    for p in _alle_dateien(ordner):
        if p.suffix.lower() in (".md", ".docx") and not p.name.startswith("~$"):
            yield p


def _aenderungen(pfade: Pfade, kunde: db.Kunde, neu: str) -> list[tuple[Path, bytes]]:
    """(path under the OLD folder name, new content) for every file that changes."""
    out = []
    with _sicher(kunde.kunden_id):
        for alt_ordner, _ in _ordner_paare(pfade, kunde, neu)[:2]:
            for datei in _dateien(alt_ordner):
                inhalt = _neu_inhalt(datei, kunde.kunden_id, neu)
                if inhalt is not None:
                    out.append((datei, inhalt))
    return out


def _anonym_dateien(pfade: Pfade, alt: str, neu: str) -> list[tuple[Path, Path]]:
    """(old path, new path) of anonymised files named <old id>_*.md; the new path is under the NEW folder."""
    alt_anonym = claude_ordner(pfade, alt) / "anonym"
    neu_anonym = claude_ordner(pfade, neu) / "anonym"
    out = []
    if alt_anonym.is_dir() and not _ist_link(alt_anonym):
        for p in sorted(alt_anonym.iterdir()):
            if p.is_file() and not _ist_link(p) and p.name.startswith(alt + "_"):
                out.append((neu_anonym / p.name, neu_anonym / (neu + p.name[len(alt):])))
    return out


def plan_erstellen(pfade: Pfade, conn) -> MigrationsPlan:
    journal_pruefen(pfade)
    eintraege = _neue_ids(conn)
    ordner = dateien = 0
    for alt, neu in eintraege:
        kunde = db.kunde_laden(conn, alt)
        with _sicher(alt):
            ordner += sum(1 for quelle, _ in _ordner_paare(pfade, kunde, neu) if quelle.is_dir())
            umbenannt = {claude_ordner(pfade, alt) / "anonym" / von.name
                         for von, _ in _anonym_dateien(pfade, alt, neu)}
        geaendert = {p for p, _ in _aenderungen(pfade, kunde, neu)}
        dateien += len(geaendert | umbenannt)  # distinct files: rewritten and/or renamed
    return MigrationsPlan(eintraege, ordner, dateien)


def _sicherung_erstellen(pfade: Pfade) -> tuple[Path, str]:
    basis = pfade.claude_arbeit.parent
    ziel_ordner = basis / SICHERUNG_ORDNER
    ziel_ordner.mkdir(parents=True, exist_ok=True)
    zeit = f"{datetime.now():%Y-%m-%d_%H%M}"
    stamm, n = f"{zeit}_vor_id_migration", 1
    ziel = ziel_ordner / f"{stamm}.zip"
    while ziel.exists():
        n += 1
        ziel = ziel_ordner / f"{stamm}_{n}.zip"
    teil = ziel.with_name(ziel.name + ".part")
    ausschluss = ziel_ordner.resolve()
    quellen = [(pfade.tresor, "_tresor"), (pfade.claude_arbeit, "Claude_Arbeit"), (pfade.fertig, "Fertig")]
    try:
        with zipfile.ZipFile(teil, "w", zipfile.ZIP_DEFLATED) as z:
            for wurzel, name in quellen:
                for p in _alle_dateien(wurzel):
                    if ausschluss not in p.resolve().parents:
                        z.write(p, f"{name}/{p.relative_to(wurzel).as_posix()}")
        with zipfile.ZipFile(teil) as z:
            if z.testzip() is not None:
                raise OSError("Sicherung ist beschaedigt")
        os.replace(teil, ziel)
    except BaseException as exc:
        with contextlib.suppress(OSError):
            teil.unlink(missing_ok=True)
        raise MigrationFehler(f"Sicherung fehlgeschlagen ({type(exc).__name__}) - nichts wurde veraendert.") from None
    return ziel, zeit


def _atomar_schreiben(pfad: Path, inhalt: bytes) -> None:
    """Replace the content but keep the file's times: a rewritten report must not look newer than its Word file
    (rueckweg compares mtimes and would regenerate the docx, losing manual edits)."""
    st = pfad.stat()
    tmp = pfad.with_name(pfad.name + ".tmp")
    try:
        tmp.write_bytes(inhalt)
        os.replace(tmp, pfad)
        os.utime(pfad, ns=(st.st_atime_ns, st.st_mtime_ns))
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


def ausfuehren(pfade: Pfade, conn, plan: MigrationsPlan) -> str:
    if not plan.eintraege:
        return "Nichts zu migrieren."
    journal_pruefen(pfade)
    conn.commit()
    plan.sicherung, zeit = _sicherung_erstellen(pfade)  # without a backup nothing else happens

    kunden = {}
    for alt, _ in plan.eintraege:
        kunde = db.kunde_laden(conn, alt)
        if kunde is None:
            raise MigrationFehler(f"Kunde {alt} existiert nicht mehr - Plan neu erstellen.")
        kunden[alt] = kunde
    neue = [n for _, n in plan.eintraege]
    if len(set(neue)) != len(neue) or any(db.kunde_laden(conn, n) for n in neue):
        raise MigrationFehler("Eine neue ID ist schon vergeben - Plan neu erstellen.")

    # pre-check + compute all new file contents before touching anything
    umbenennen: list[tuple[Path, Path]] = []
    dateinamen: list[tuple[Path, Path]] = []  # anonymised files, paths under the NEW folder
    for alt, neu in plan.eintraege:
        with _sicher(alt):
            for quelle, ziel in _ordner_paare(pfade, kunden[alt], neu):
                if ziel.exists():
                    raise MigrationFehler(f"Zielordner fuer {neu} existiert schon - Abbruch, nichts wurde "
                                          f"umbenannt.")
                if quelle.is_dir():
                    umbenennen.append((quelle, ziel))
            for von, nach in _anonym_dateien(pfade, alt, neu):
                if nach.exists() and nach != von:
                    raise MigrationFehler(f"Dateiname fuer {neu} existiert schon - Abbruch.")
                dateinamen.append((von, nach))
    schreiben: list[tuple[Path, bytes]] = []  # path under the NEW folder name
    original: list[tuple[Path, bytes]] = []
    for alt, neu in plan.eintraege:
        paare = _ordner_paare(pfade, kunden[alt], neu)[:2]
        with _sicher(alt):
            for datei, inhalt in _aenderungen(pfade, kunden[alt], neu):
                for q, z in paare:
                    if q in datei.parents:
                        schreiben.append((z / datei.relative_to(q), inhalt))
                        original.append((z / datei.relative_to(q), datei.read_bytes()))
    dokumente = conn.execute("SELECT COUNT(*) FROM dokument WHERE kunden_id IN (%s)" % ",".join(
        "?" * len(plan.eintraege)), [a for a, _ in plan.eintraege]).fetchone()[0]

    journal = plan.sicherung.parent / f"{zeit}{JOURNAL_ENDUNG}"
    try:
        journal.write_text(json.dumps({"ids": plan.eintraege, "sicherung": plan.sicherung.name}),
                           encoding="utf-8")
    except OSError as exc:
        raise MigrationFehler(f"Journal konnte nicht geschrieben werden ({type(exc).__name__}) - "
                              f"nichts wurde veraendert.") from None

    umbenannt: list[tuple[Path, Path]] = []
    geschrieben: list[Path] = []
    datei_umbenannt: list[tuple[Path, Path]] = []
    aktuell = "?"
    try:
        conn.execute("BEGIN")
        conn.execute("PRAGMA defer_foreign_keys = ON")
        for alt, neu in plan.eintraege:
            aktuell = alt
            conn.execute("UPDATE kunde SET kunden_id = ? WHERE kunden_id = ?", (neu, alt))
            conn.execute("UPDATE dokument SET kunden_id = ? WHERE kunden_id = ?", (neu, alt))
            # the anonymised file is renamed below: its name in dokument.ausgabe follows (exact, case-sensitive prefix)
            praefix = alt + "_"
            conn.execute("UPDATE dokument SET ausgabe = ? || substr(ausgabe, ?) WHERE kunden_id = ? "
                         "AND substr(ausgabe, 1, ?) = ?", (neu, len(alt) + 1, neu, len(praefix), praefix))
        conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION}")
        for quelle, ziel in umbenennen:
            aktuell = _id_zu_ordner(quelle, plan, kunden, pfade)
            quelle.rename(ziel)
            umbenannt.append((quelle, ziel))
        for pfad, inhalt in schreiben:
            aktuell = _id_zu_pfad(pfad, plan)
            _atomar_schreiben(pfad, inhalt)
            geschrieben.append(pfad)
        for von, nach in dateinamen:
            aktuell = _id_zu_pfad(von, plan)
            if von != nach:
                von.rename(nach)
                datei_umbenannt.append((von, nach))
        conn.commit()
    except BaseException as exc:
        fehlschlaege = 0
        with contextlib.suppress(Exception):
            conn.rollback()
        for von, nach in reversed(datei_umbenannt):
            fehlschlaege += _versuch(lambda: nach.rename(von))
        orig = dict(original)
        for pfad in geschrieben:
            fehlschlaege += _versuch(lambda p=pfad: _atomar_schreiben(p, orig[p]))
        for quelle, ziel in reversed(umbenannt):
            fehlschlaege += _versuch(lambda: ziel.rename(quelle))
        if fehlschlaege:
            raise MigrationFehler(
                f"Teilweise zurueckgerollt - bitte die Sicherung {plan.sicherung} zurueckspielen. "
                f"{fehlschlaege} Schritte konnten nicht zurueckgenommen werden. Ausloeser: "
                f"{type(exc).__name__} bei Kunde {aktuell}.") from None
        with contextlib.suppress(OSError):
            journal.unlink()
        if isinstance(exc, MigrationFehler):
            raise
        raise MigrationFehler(f"Abbruch ({type(exc).__name__} bei Kunde {aktuell}). "
                              f"Alles wurde zurueckgenommen.") from None
    with contextlib.suppress(OSError):
        journal.unlink()

    return (f"Migration fertig: {len(plan.eintraege)} Kunden mit neuer ID, {dokumente} Dokumente, "
            f"{len(umbenennen)} Ordner umbenannt, {len({p for p, _ in schreiben} | {v for v, _ in dateinamen})} Dateien angepasst.\n"
            f"Sicherung: {plan.sicherung}")


def _versuch(aktion) -> int:
    """Run an undo step; returns 1 if it failed (errors are counted, never printed)."""
    try:
        aktion()
        return 0
    except Exception:
        return 1


def _id_zu_pfad(pfad: Path, plan: MigrationsPlan) -> str:
    for alt, neu in plan.eintraege:
        if any(part == neu or part.endswith("_" + neu) for part in pfad.parts):
            return alt
    return "?"


def _id_zu_ordner(quelle: Path, plan: MigrationsPlan, kunden: dict, pfade: Pfade) -> str:
    for alt, _ in plan.eintraege:
        if quelle.name == alt or quelle.name.endswith("_" + alt):
            return alt
    return "?"
