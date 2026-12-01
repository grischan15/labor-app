"""Learned reference ranges: a release remembers parameter -> reference text in the saved template."""
import shutil
from datetime import date

import pytest

from conftest import HEUTE, SYNTH_DIR
from labor_app import db
from labor_app.db import Kunde
from labor_app.kunden import neuer_kunde
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline import vorlage as vl
from labor_app.pipeline.tabelle import Zeile, Zelle


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


@pytest.fixture
def mit_vorlagen(pfade):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    return pfade


def bericht(pfade, conn):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    return v.importieren(pfade, conn, k.kunden_id, (SYNTH_DIR / "labor_a_basis.pdf").read_bytes())


def gespeichert(pfade, doc) -> vl.Vorlage:
    name = v.zustand_laden(pfade, doc)["vorlage"]["name"]
    return next(x for x in vl.alle_laden(pfade.vorlagen) if x.name == name)


def referenz_von(pfade, doc, parameter):
    z = next(z for z in v.zustand_laden(pfade, doc)["zeilen"]
             if z.art == "ergebnis" and z.zellen["parameter"].text == parameter)
    return z.zellen["referenz"].text.strip()


def test_lernt_bei_freigabe(mit_vorlagen, conn):
    doc = bericht(mit_vorlagen, conn)
    assert gespeichert(mit_vorlagen, doc).referenzen == {}
    v.freigeben(mit_vorlagen, conn, doc)
    gemerkt = gespeichert(mit_vorlagen, doc).referenzen
    assert referenz_von(mit_vorlagen, doc, "Ferritin") and gemerkt["Ferritin"] == referenz_von(mit_vorlagen, doc, "Ferritin")


def test_nicht_bei_einmaliger_vorlage(mit_vorlagen, conn):
    doc = bericht(mit_vorlagen, conn)
    roh = v.zustand_laden(mit_vorlagen, doc)["vorlage"]
    v.vorlage_anwenden(mit_vorlagen, conn, doc, roh, speichern=False)
    v.freigeben(mit_vorlagen, conn, doc)
    assert gespeichert(mit_vorlagen, doc).referenzen == {}


def test_nicht_mit_kundendaten(mit_vorlagen, conn):
    doc = bericht(mit_vorlagen, conn)
    fremd = Kunde("2026-10-FER", "Hanna", "Ferritin", date(1990, 1, 1), "w", "2026-10-07")
    v._referenzen_merken(mit_vorlagen, doc, fremd)  # the parameter "Ferritin" holds the customer's surname
    gemerkt = gespeichert(mit_vorlagen, doc).referenzen
    assert "Ferritin" not in gemerkt and gemerkt
    # A reference text with customer data is never learned either.
    roh = v._roh_laden(mit_vorlagen, doc)
    for i, d in enumerate(roh["zeilen"]):
        z = Zeile.from_dict(d)
        if z.art == "ergebnis" and z.zellen["parameter"].text != "Ferritin":
            z.zellen["referenz"] = Zelle("Zielwert Musterfrau", [])
            geaendert = z.zellen["parameter"].text
            roh["zeilen"][i] = z.to_dict()
            break
    v._roh_speichern(mit_vorlagen, doc, roh)
    vorher = dict(gespeichert(mit_vorlagen, doc).referenzen)
    erika = Kunde("2026-10-EMU", "Erika", "Musterfrau", date(1981, 8, 12), "w", "2026-10-07")
    v._referenzen_merken(mit_vorlagen, doc, erika)
    assert gespeichert(mit_vorlagen, doc).referenzen.get(geaendert) == vorher.get(geaendert)
