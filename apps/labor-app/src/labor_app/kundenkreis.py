"""Customer circle: which persons are real customers and which are sample persons for training templates.

Every list or lookup of customers outside `db.py` goes through this module. A sample person (and every report of
it) never reaches Claude_Arbeit, a customer or intake folder, or a list of customers
(guarded by tests/test_kundenkreis.py::test_keine_kundenliste_ausserhalb)."""
from __future__ import annotations

import secrets
from datetime import date

from labor_app import db

MUSTER_PRAEFIX = "MUSTER-"
MUSTER_GESPERRT = ("Das ist ein Musterbericht zum Anlernen. Er geht nie an Claude. Was du tust: Speichere die "
                   "Vorlage und lösche den Musterbericht auf der Seite „Labor anlernen“. Warum: Musterberichte sind "
                   "nur zum Üben da.")


def echte(conn) -> list[db.Kunde]:
    """All real customers (no sample persons), ordered by id."""
    return [k for k in db.kunden_liste(conn) if not k.muster]


def echter_kunde(conn, kunden_id: str) -> db.Kunde | None:
    """The real customer with this id; None for a sample person or an unknown id."""
    kunde = db.kunde_laden(conn, kunden_id)
    return None if kunde is None or kunde.muster else kunde


def ist_muster(conn, kunden_id: str) -> bool:
    kunde = db.kunde_laden(conn, kunden_id)
    return kunde is not None and kunde.muster


def ist_muster_dokument(conn, dokument_id: str) -> bool:
    dok = db.dokument_laden(conn, dokument_id)
    return dok is not None and ist_muster(conn, dok.kunden_id)


def muster_liste(conn) -> list[tuple[db.Kunde, list[db.Dokument]]]:
    """Every sample person with its reports (newest first)."""
    return [(k, db.dokumente_von(conn, k.kunden_id)) for k in db.kunden_liste(conn) if k.muster]


def _neue_muster_id(conn) -> str:
    while True:
        kid = f"{MUSTER_PRAEFIX}{secrets.token_hex(4).upper()}"
        if db.kunde_laden(conn, kid) is None:
            return kid


def muster_anlegen(conn, vorname: str, nachname: str, geburtsdatum: date) -> db.Kunde:
    """A sample person (geschlecht 'd'). No customer folder, no folders at all: nothing is created on disk.
    ValueError (German) for invalid data, before anything is written."""
    db.kunde_pruefen(vorname, nachname, geburtsdatum, "d", date.today())
    return db.muster_einfuegen(conn, _neue_muster_id(conn), vorname.strip(), nachname.strip(), geburtsdatum)


def muster_loeschen(pfade, conn, kunden_id: str) -> None:
    """Delete a sample person with all its reports. ValueError if it is not a sample person (a real customer is
    never deleted here)."""
    if not ist_muster(conn, kunden_id):
        raise ValueError("Das ist keine Musterperson. Hier lassen sich nur Musterpersonen löschen.")
    from labor_app import kunden  # late: kunden -> archiv -> kundenkreis

    kunden.kunde_loeschen(pfade, conn, kunden_id, None)
