from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

# v3 = customer folders, file hashes, inserted/ignored reports; v4 = hidden archive folders; v5 = sample persons
# (kunde.muster). v1/v2 -> v3 -> v4 -> v5, v3 -> v4 -> v5 and v4 -> v5 are migrated in verbinden.
SCHEMA_VERSION = 5
KUERZEL = re.compile(r"[A-Z]{3}")
NEUE_ID = re.compile(r"\d{4}-\d{2}-[A-Z]{3}\d*")
ID_REGEX = re.compile(r"[A-Za-z0-9-]{1,32}")
# Kuenftige Migrationen: VOR jeder Migration labor.db sichern, dann user_version hochzaehlen.
SCHEMA = """
CREATE TABLE kunde (
  kunden_id    TEXT PRIMARY KEY,
  vorname      TEXT NOT NULL,
  nachname     TEXT NOT NULL,
  geburtsdatum TEXT NOT NULL,
  geschlecht   TEXT NOT NULL CHECK (geschlecht IN ('m','w','d')),
  angelegt     TEXT NOT NULL,
  kundenordner TEXT NULL
);
CREATE TABLE dokument (
  dokument_id  TEXT PRIMARY KEY,
  kunden_id    TEXT NOT NULL REFERENCES kunde(kunden_id),
  vorlage      TEXT,
  quelle       TEXT NOT NULL,
  probendatum  TEXT,
  status       TEXT NOT NULL,
  ausgabe      TEXT,
  importiert   TEXT NOT NULL,
  datei_hash   TEXT NULL
);
"""
# v3 tables and indexes; IF NOT EXISTS so the v3 migration can run again on an already migrated file
SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS eingesetzt (
  quelle TEXT PRIMARY KEY,
  hash   TEXT NOT NULL,
  ziel   TEXT NOT NULL,
  zeit   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ignoriert (
  hash      TEXT PRIMARY KEY,
  kunden_id TEXT NOT NULL,
  zeit      TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS kunde_kundenordner ON kunde(kundenordner);
CREATE INDEX IF NOT EXISTS dokument_datei_hash ON dokument(kunden_id, datei_hash);
"""
# v4: archive folders the user hid from the "not set up" list (folder names are plain names: never leave the vault)
SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS archiv_ausgeblendet (
  ordnername TEXT PRIMARY KEY,
  seit       TEXT NOT NULL
);
"""
# v5: sample persons for training templates (never real customers; see labor_app.kundenkreis)
SPALTE_MUSTER = "ALTER TABLE kunde ADD COLUMN muster INTEGER NOT NULL DEFAULT 0"
DOKUMENT_FELDER = {"vorlage", "quelle", "probendatum", "status", "ausgabe"}


@dataclass(frozen=True)
class Kunde:
    kunden_id: str
    vorname: str
    nachname: str
    geburtsdatum: date
    geschlecht: str
    angelegt: str
    kundenordner: str | None = None
    muster: bool = False

    @property
    def name(self) -> str:
        return f"{self.vorname} {self.nachname}"


@dataclass(frozen=True)
class Dokument:
    dokument_id: str
    kunden_id: str
    vorlage: str | None
    quelle: str
    probendatum: str | None
    status: str
    ausgabe: str | None
    importiert: str
    datei_hash: str | None = None


def _sichern(conn: sqlite3.Connection, pfad: Path, version: int) -> Path:
    """Consistent copy of the database next to it, before the migration to `version`.
    Never overwrites an existing backup."""
    ziel = Path(pfad).with_name(f"labor_vor_v{version}_{datetime.now():%Y%m%d_%H%M%S}.db")
    if ziel.exists():
        raise RuntimeError(f"Sicherung existiert schon: {ziel.name} - Migration abgebrochen.")
    kopie = sqlite3.connect(ziel)
    try:
        conn.backup(kopie)
    finally:
        kopie.close()
    return ziel


def _spalten(conn, tabelle: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({tabelle})")}


def _auf_v3(conn: sqlite3.Connection, pfad: Path) -> None:
    _sichern(conn, pfad, 3)
    try:
        conn.execute("BEGIN")
        if "kundenordner" not in _spalten(conn, "kunde"):
            conn.execute("ALTER TABLE kunde ADD COLUMN kundenordner TEXT NULL")
        if "datei_hash" not in _spalten(conn, "dokument"):
            conn.execute("ALTER TABLE dokument ADD COLUMN datei_hash TEXT NULL")
        for befehl in SCHEMA_V3.split(";"):
            if befehl.strip():
                conn.execute(befehl)
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _auf_v4(conn: sqlite3.Connection, pfad: Path) -> None:
    _sichern(conn, pfad, 4)
    try:
        conn.execute("BEGIN")
        for befehl in SCHEMA_V4.split(";"):
            if befehl.strip():
                conn.execute(befehl)
        conn.execute("PRAGMA user_version = 4")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _auf_v5(conn: sqlite3.Connection, pfad: Path) -> None:
    """Adds kunde.muster (0 for every existing row: all of them are real customers). Backup first."""
    _sichern(conn, pfad, 5)
    try:
        conn.execute("BEGIN")
        if "muster" not in _spalten(conn, "kunde"):
            conn.execute(SPALTE_MUSTER)
        conn.execute("PRAGMA user_version = 5")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def verbinden(pfad: Path) -> sqlite3.Connection:
    # Eine Verbindung pro Request; FastAPI ruft Abhaengigkeit und Route ggf. in verschiedenen Threads auf.
    conn = sqlite3.connect(pfad, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        conn.executescript(SCHEMA + SCHEMA_V3 + SCHEMA_V4 + SPALTE_MUSTER + ";")
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        return conn
    if version in (1, 2):
        # version 1 databases (old ids) stay readable: alte_ids() finds them by format, not by user_version
        _auf_v3(conn, pfad)
        version = 3
    if version == 3:
        _auf_v4(conn, pfad)
        version = 4
    if version == 4:
        _auf_v5(conn, pfad)
    return conn


def _kunde(row: sqlite3.Row) -> Kunde:
    return Kunde(row["kunden_id"], row["vorname"], row["nachname"], date.fromisoformat(row["geburtsdatum"]),
                 row["geschlecht"], row["angelegt"], row["kundenordner"], bool(row["muster"]))


def _dokument(row: sqlite3.Row) -> Dokument:
    return Dokument(**{k: row[k] for k in row.keys()})


def ascii_buchstaben(text: str) -> str:
    """Umlauts -> ae/oe/ue/ss, NFKD, letters only, uppercase."""
    t = text.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    t = t.replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z]", "", t).upper()


def namensteile(vorname: str, nachname: str) -> set[str]:
    """Normalized name parts (>= 3 letters) that an id must never contain."""
    # same tokenization as pruefung.norm: whitespace, hyphens and apostrophes separate name parts
    teile = {ascii_buchstaben(t) for t in re.split(r"[\s\-'’]+", f"{vorname} {nachname}")}
    return {t for t in teile if len(t) >= 3}


def initialen(vorname: str, nachname: str) -> str:
    vtele = (vorname.split() or [""])
    ntele = (nachname.split() or [""])
    v = ascii_buchstaben(vtele[0])
    n = ascii_buchstaben(ntele[0])
    teile = namensteile(vorname, nachname)
    v1 = v[:1]
    for kandidat in (v1 + n[:2].ljust(2, "X"), v1 + n[:1] + (n[2:3] or "X"), v1 + n[:1] + "X",
                     v1 + "XX"):
        kandidat = kandidat.ljust(3, "X")
        if kandidat not in teile:
            return kandidat
    return v1 + "XX"


def kuerzel_fehler(vorname: str, nachname: str, buchstaben: str) -> str | None:
    """German reason why `buchstaben` cannot be the letter part of a customer id, or None if it is fine."""
    b = buchstaben.strip().upper()
    if not KUERZEL.fullmatch(b):
        return "Das Kürzel braucht genau drei Buchstaben von A bis Z (ohne Umlaute, Ziffern oder Leerzeichen)."
    if b in namensteile(vorname, nachname):
        return "Das Kürzel darf kein Teil des Namens sein, sonst sieht Claude den Namen. Wähle andere Buchstaben."
    return None


def neue_kunden_id(conn, vorname: str, nachname: str, monat: date,
                   reserviert: set[str] | None = None, buchstaben: str | None = None) -> str:
    kuerzel = buchstaben.strip().upper() if buchstaben is not None else initialen(vorname, nachname)
    basis = f"{monat:%Y-%m}-{kuerzel}"
    vorhanden = {r["kunden_id"] for r in conn.execute(
        "SELECT kunden_id FROM kunde WHERE kunden_id LIKE ?", (basis + "%",))} | (reserviert or set())
    if basis not in vorhanden:
        return basis
    zaehler = 2
    while f"{basis}{zaehler}" in vorhanden:
        zaehler += 1
    return f"{basis}{zaehler}"


def kunde_pruefen(vorname: str, nachname: str, geburtsdatum: date, geschlecht: str, heute: date,
                  buchstaben: str | None = None) -> None:
    """Raises ValueError (German) for invalid customer data, before anything is written."""
    vorname, nachname = vorname.strip(), nachname.strip()
    if not vorname or not nachname:
        raise ValueError("Vorname und Nachname sind Pflicht.")
    if geschlecht not in ("m", "w", "d"):
        raise ValueError("Geschlecht muss m, w oder d sein.")
    if geburtsdatum > heute:
        raise ValueError("Geburtsdatum liegt in der Zukunft.")
    if buchstaben is not None:
        fehler = kuerzel_fehler(vorname, nachname, buchstaben)
        if fehler:
            raise ValueError(fehler)


def kunde_anlegen(conn, vorname: str, nachname: str, geburtsdatum: date, geschlecht: str,
                  heute: date | None = None, buchstaben: str | None = None) -> Kunde:
    heute = heute or date.today()
    kunde_pruefen(vorname, nachname, geburtsdatum, geschlecht, heute, buchstaben)
    vorname, nachname = vorname.strip(), nachname.strip()
    kid = neue_kunden_id(conn, vorname, nachname, heute, buchstaben=buchstaben)
    conn.execute(
        "INSERT INTO kunde (kunden_id, vorname, nachname, geburtsdatum, geschlecht, angelegt) VALUES (?,?,?,?,?,?)",
        (kid, vorname, nachname, geburtsdatum.isoformat(), geschlecht, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    return kunde_laden(conn, kid)


def alte_ids(conn) -> list[str]:
    """Ids to migrate: old format, or new format whose letters spell a name part of that customer (a local id variant
    may have produced e.g. '2026-10-UWE' for Uwe Weber - the own id is removed before the name check, so the first
    name would reach Claude). Sample persons are never migrated: their ids never reach Claude."""
    out = []
    for r in conn.execute("SELECT kunden_id, vorname, nachname FROM kunde WHERE muster = 0 ORDER BY kunden_id"):
        m = NEUE_ID.fullmatch(r["kunden_id"])
        if m is None or r["kunden_id"][8:11] in namensteile(r["vorname"], r["nachname"]):
            out.append(r["kunden_id"])
    return out


def kunde_laden(conn, kunden_id: str) -> Kunde | None:
    row = conn.execute("SELECT * FROM kunde WHERE kunden_id = ?", (kunden_id,)).fetchone()
    return _kunde(row) if row else None


def kunden_liste(conn) -> list[Kunde]:
    """All rows, sample persons included. Only `labor_app.kundenkreis` calls this (see its `echte`)."""
    return [_kunde(r) for r in conn.execute("SELECT * FROM kunde ORDER BY kunden_id")]


def muster_einfuegen(conn, kunden_id: str, vorname: str, nachname: str, geburtsdatum: date) -> Kunde:
    """Row of a sample person (muster = 1, geschlecht 'd', no customer folder). Checks: `kundenkreis.muster_anlegen`."""
    conn.execute(
        "INSERT INTO kunde (kunden_id, vorname, nachname, geburtsdatum, geschlecht, angelegt, muster) "
        "VALUES (?,?,?,?,?,?,1)",
        (kunden_id, vorname, nachname, geburtsdatum.isoformat(), "d", _jetzt()),
    )
    conn.commit()
    return kunde_laden(conn, kunden_id)


def dokument_anlegen(conn, dokument_id: str, kunden_id: str, quelle: str) -> Dokument:
    conn.execute(
        "INSERT INTO dokument (dokument_id, kunden_id, quelle, status, importiert) VALUES (?,?,?,?,?)",
        (dokument_id, kunden_id, quelle, "neu", datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    return dokument_laden(conn, dokument_id)


def dokument_laden(conn, dokument_id: str) -> Dokument | None:
    row = conn.execute("SELECT * FROM dokument WHERE dokument_id = ?", (dokument_id,)).fetchone()
    return _dokument(row) if row else None


def dokumente_von(conn, kunden_id: str) -> list[Dokument]:
    rows = conn.execute("SELECT * FROM dokument WHERE kunden_id = ? ORDER BY importiert DESC, rowid DESC",
                        (kunden_id,))
    return [_dokument(r) for r in rows]


def dokumente_mit_vorlage(conn, vorlage: str) -> list[Dokument]:
    rows = conn.execute("SELECT * FROM dokument WHERE vorlage = ? ORDER BY importiert DESC, rowid DESC", (vorlage,))
    return [_dokument(r) for r in rows]


def dokument_aktualisieren(conn, dokument_id: str, **felder) -> None:
    unbekannt = set(felder) - DOKUMENT_FELDER
    if unbekannt:
        raise ValueError(f"Nicht aenderbar: {sorted(unbekannt)}")
    if not felder:
        return
    zuweisung = ", ".join(f"{k} = ?" for k in felder)
    conn.execute(f"UPDATE dokument SET {zuweisung} WHERE dokument_id = ?", (*felder.values(), dokument_id))
    conn.commit()


def _jetzt() -> str:
    return datetime.now().isoformat(timespec="seconds")


def kunde_mit_ordner(conn, ordnername: str) -> str | None:
    row = conn.execute("SELECT kunden_id FROM kunde WHERE kundenordner = ?", (ordnername,)).fetchone()
    return row["kunden_id"] if row else None


def kundenordner_setzen(conn, kunden_id: str, ordnername: str | None) -> None:
    """A customer folder belongs to at most one customer (unique index as second line of defence)."""
    if ordnername is not None:
        besitzer = kunde_mit_ordner(conn, ordnername)
        if besitzer is not None and besitzer != kunden_id:
            raise ValueError(f"Ordner gehoert schon zu {besitzer}")
    conn.execute("UPDATE kunde SET kundenordner = ? WHERE kunden_id = ?", (ordnername, kunden_id))
    conn.commit()


def datei_hash_setzen(conn, dokument_id: str, h: str) -> None:
    conn.execute("UPDATE dokument SET datei_hash = ? WHERE dokument_id = ?", (h, dokument_id))
    conn.commit()


def dokument_mit_hash(conn, kunden_id: str, h: str) -> Dokument | None:
    row = conn.execute("SELECT * FROM dokument WHERE kunden_id = ? AND datei_hash = ? "
                       "ORDER BY importiert DESC, rowid DESC", (kunden_id, h)).fetchone()
    return _dokument(row) if row else None


def eingesetzt_hash(conn, quelle: str) -> str | None:
    row = conn.execute("SELECT hash FROM eingesetzt WHERE quelle = ?", (quelle,)).fetchone()
    return row["hash"] if row else None


def eingesetzt_merken(conn, quelle: str, h: str, ziel: str) -> None:
    conn.execute("INSERT INTO eingesetzt (quelle, hash, ziel, zeit) VALUES (?,?,?,?) "
                 "ON CONFLICT(quelle) DO UPDATE SET hash = excluded.hash, ziel = excluded.ziel, zeit = excluded.zeit",
                 (quelle, h, ziel, _jetzt()))
    conn.commit()


def ignoriert_merken(conn, h: str, kunden_id: str) -> None:
    conn.execute("INSERT OR IGNORE INTO ignoriert (hash, kunden_id, zeit) VALUES (?,?,?)", (h, kunden_id, _jetzt()))
    conn.commit()


def ignoriert_vergessen(conn, h: str) -> None:
    conn.execute("DELETE FROM ignoriert WHERE hash = ?", (h,))
    conn.commit()


def ist_ignoriert(conn, h: str) -> bool:
    return conn.execute("SELECT 1 FROM ignoriert WHERE hash = ?", (h,)).fetchone() is not None


def ausgeblendet_merken(conn, ordnername: str) -> None:
    conn.execute("INSERT OR IGNORE INTO archiv_ausgeblendet (ordnername, seit) VALUES (?,?)", (ordnername, _jetzt()))
    conn.commit()


def ausgeblendet_entfernen(conn, ordnername: str) -> None:
    conn.execute("DELETE FROM archiv_ausgeblendet WHERE ordnername = ?", (ordnername,))
    conn.commit()


def ausgeblendete(conn) -> list[str]:
    return [r["ordnername"] for r in conn.execute("SELECT ordnername FROM archiv_ausgeblendet ORDER BY ordnername")]


def kunde_entfernen(conn, kunden_id: str) -> list[str]:
    """Deletes the customer and all its rows; returns the deleted document ids (their files are the caller's job)."""
    praefix = f"{kunden_id}/"
    ids = [r["dokument_id"] for r in conn.execute("SELECT dokument_id FROM dokument WHERE kunden_id = ?",
                                                   (kunden_id,))]
    try:  # the first DELETE opens one transaction for all four statements
        conn.execute("DELETE FROM dokument WHERE kunden_id = ?", (kunden_id,))
        # exact prefix via substr: LIKE would treat '_' and '%' in old ids as wildcards
        conn.execute("DELETE FROM eingesetzt WHERE substr(quelle, 1, ?) = ?", (len(praefix), praefix))
        conn.execute("DELETE FROM ignoriert WHERE kunden_id = ?", (kunden_id,))
        conn.execute("DELETE FROM kunde WHERE kunden_id = ?", (kunden_id,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return ids


def dokument_entfernen(conn, dokument_id: str) -> bool:
    """Deletes one document row and the ignore mark of its file for that customer, so the inbox offers the PDF
    again. True if the row existed. The files of the document are the caller's job (`labor_app.dokument_entfernen`)."""
    row = conn.execute("SELECT kunden_id, datei_hash FROM dokument WHERE dokument_id = ?", (dokument_id,)).fetchone()
    if row is None:
        return False
    try:  # the first DELETE opens one transaction for both statements
        conn.execute("DELETE FROM dokument WHERE dokument_id = ?", (dokument_id,))
        if row["datei_hash"]:
            conn.execute("DELETE FROM ignoriert WHERE hash = ? AND kunden_id = ?",
                         (row["datei_hash"], row["kunden_id"]))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return True
