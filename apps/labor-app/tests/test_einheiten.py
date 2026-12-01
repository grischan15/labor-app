"""Unit memory per lab, own units, units page (task 3). Synthetic data only."""
import html
import json
import shutil
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import HEUTE, SYNTH_DIR, TEST_HOSTS
from labor_app import db, einheiten
from labor_app.db import Kunde
from labor_app.kunden import neuer_kunde
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline import vorlage as vl
from labor_app.pipeline.funde import EINHEIT
from labor_app.pipeline.markdown import ergebnis_spalten
from labor_app.pipeline.pruefung import plausibilitaet
from labor_app.pipeline.tabelle import einheit_von
from labor_app.pipeline.werte import einheit_normalisieren
from labor_app.web.app import create_app
from test_pruefung import erg

LEER = vl.Vorlage("Test", "Testlabor", ["Testlabor"], [])


def einheit_funde(zeilen, vorlage=None, bekannt=None):
    return [f for f in plausibilitaet(zeilen, vorlage, bekannt) if f.art == EINHEIT]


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


@pytest.fixture
def client(mit_vorlagen):
    return TestClient(create_app(mit_vorlagen, erlaubte_hosts=TEST_HOSTS))


def bericht(pfade, conn):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    doc = v.importieren(pfade, conn, k.kunden_id, (SYNTH_DIR / "labor_a_basis.pdf").read_bytes())
    return doc, k


def gespeicherte_vorlage(pfade, name) -> vl.Vorlage:
    return next(x for x in vl.alle_laden(pfade.vorlagen) if x.name == name)


# --- own units -------------------------------------------------------------------------------------------------------

def test_eigene_einheiten_speichern_und_laden(pfade):
    assert einheiten.eigene_laden(pfade) == []
    einheiten.eigene_speichern(pfade, ["Kopien/ml", " Kopien/ml ", "", "AU/ml"])
    assert einheiten.eigene_laden(pfade) == ["Kopien/ml", "AU/ml"]
    assert (pfade.tresor / "einheiten.json").is_file()
    assert einheiten.bekannt(pfade)[-2:] == ["Kopien/ml", "AU/ml"] and "mg/dl" in einheiten.bekannt(pfade)


def test_kaputte_einheiten_datei_ist_leer(pfade):
    (pfade.tresor / "einheiten.json").write_text("{nicht json", encoding="utf-8")
    assert einheiten.eigene_laden(pfade) == []


def test_normalisieren_beruecksichtigt_bekannt():
    assert einheit_normalisieren("Kopien/ml") is None
    assert einheit_normalisieren("Kopien/ml", ["Kopien/ml"]) == "Kopien/ml"
    assert einheit_normalisieren("kopien/ml", ["Kopien/ml"]) == "Kopien/ml"
    assert einheit_normalisieren("mg/dl", ["Kopien/ml"]) == "mg/dl"


def test_eigene_einheit_macht_unbekannt_stumm():
    z = [erg(einheit="Kopien/ml")]
    assert len(einheit_funde(z)) == 1 and "kennt die App nicht" in einheit_funde(z)[0].meldung
    assert einheit_funde(z, bekannt=["Kopien/ml"]) == []


# --- unit memory in the check ----------------------------------------------------------------------------------------

def test_ohne_einheit_unterdrueckt_einheit_fehlt():
    z = [erg(parameter="pH", wert="7.4", einheit="")]
    assert len(einheit_funde(z)) == 1
    assert einheit_funde(z, LEER) != []
    mit = vl.Vorlage("Test", "Testlabor", ["Testlabor"], [], ohne_einheit=["pH"])
    assert einheit_funde(z, mit) == []
    assert len(einheit_funde([erg(parameter="INR", wert="1.1", einheit="")], mit)) == 1


def test_gemerkte_einheit_wird_vorschlag_zelle_bleibt_leer():
    z = [erg(parameter="Ferritin", wert="48", einheit="")]
    mit = vl.Vorlage("Test", "Testlabor", ["Testlabor"], [], einheiten={"Ferritin": "µg/l"})
    funde = einheit_funde(z, mit)
    assert len(funde) == 1 and funde[0].vorschlag == "µg/l" and funde[0].rolle == "einheit"
    assert z[0].zellen["einheit"].text == ""
    assert einheit_funde(z)[0].vorschlag is None


# --- value column ----------------------------------------------------------------------------------------------------

def test_einheit_aus_wert_spalte_landet_in_ausgabe():
    z = erg(parameter="Glukose", wert="12,3 mg/dl", einheit="")
    assert einheit_von(z) == "mg/dl"
    spalten = ergebnis_spalten(z)
    assert spalten[1] == "12.3" and spalten[2] == "mg/dl"
    assert einheit_funde([z]) == []


# --- release remembers units -----------------------------------------------------------------------------------------

def test_freigabe_merkt_einheiten(mit_vorlagen, conn):
    doc, _ = bericht(mit_vorlagen, conn)
    name = v.zustand_laden(mit_vorlagen, doc)["vorlage"]["name"]
    assert gespeicherte_vorlage(mit_vorlagen, name).einheiten == {}
    v.freigeben(mit_vorlagen, conn, doc)
    gemerkt = gespeicherte_vorlage(mit_vorlagen, name).einheiten
    assert gemerkt.get("Ferritin")  # a result row of the synthetic report with its unit


def test_freigabe_merkt_nicht_bei_einmaliger_vorlage(mit_vorlagen, conn):
    doc, _ = bericht(mit_vorlagen, conn)
    roh = v.zustand_laden(mit_vorlagen, doc)["vorlage"]
    v.vorlage_anwenden(mit_vorlagen, conn, doc, roh, speichern=False)
    assert v.zustand_laden(mit_vorlagen, doc)["vorlage"]["einmalig"] is True
    v.freigeben(mit_vorlagen, conn, doc)
    assert gespeicherte_vorlage(mit_vorlagen, roh["name"]).einheiten == {}


def test_freigabe_merkt_nicht_wenn_parameter_echtwert_enthaelt(mit_vorlagen, conn):
    doc, k = bericht(mit_vorlagen, conn)
    name = v.zustand_laden(mit_vorlagen, doc)["vorlage"]["name"]
    fremd = Kunde("2026-10-FER", "Hanna", "Ferritin", date(1990, 1, 1), "w", "2026-10-07")
    v._einheiten_merken(mit_vorlagen, doc, fremd)
    gemerkt = gespeicherte_vorlage(mit_vorlagen, name).einheiten
    assert "Ferritin" not in gemerkt and gemerkt  # other parameters are remembered


def test_konflikt_neuester_gewinnt(mit_vorlagen, conn):
    doc, k = bericht(mit_vorlagen, conn)
    name = v.zustand_laden(mit_vorlagen, doc)["vorlage"]["name"]
    alt = gespeicherte_vorlage(mit_vorlagen, name)
    alt.einheiten["Ferritin"] = "ng/ml"
    vl.speichern(alt, mit_vorlagen.vorlagen)
    v.freigeben(mit_vorlagen, conn, doc)
    zeile = next(z for z in v.zustand_laden(mit_vorlagen, doc)["zeilen"]
                 if z.art == "ergebnis" and z.zellen["parameter"].text == "Ferritin")
    assert gespeicherte_vorlage(mit_vorlagen, name).einheiten["Ferritin"] == einheit_von(zeile) != "ng/ml"


# --- page ------------------------------------------------------------------------------------------------------------

def test_seite_listet_und_speichert(client, mit_vorlagen):
    r = client.get("/einheiten")
    seite = html.unescape(r.text)
    assert r.status_code == 200 and "Warum:" in seite and "mg/dl" in seite and 'href="/einheiten"' in seite
    r = client.post("/einheiten/eigene", data={"aktion": "hinzufuegen", "einheit": "Kopien/ml"}, follow_redirects=False)
    assert r.status_code == 303
    assert einheiten.eigene_laden(mit_vorlagen) == ["Kopien/ml"]
    assert "Kopien/ml" in html.unescape(client.get("/einheiten").text)
    client.post("/einheiten/eigene", data={"aktion": "entfernen", "einheit": "Kopien/ml"})
    assert einheiten.eigene_laden(mit_vorlagen) == []


def test_seite_eingebaute_einheit_nicht_doppelt(client, mit_vorlagen):
    client.post("/einheiten/eigene", data={"aktion": "hinzufuegen", "einheit": "mg/dl"})
    assert einheiten.eigene_laden(mit_vorlagen) == []


def test_seite_vorlage_entfernen_und_haken(client, mit_vorlagen):
    name = vl.alle_laden(mit_vorlagen.vorlagen)[0].name
    alt = gespeicherte_vorlage(mit_vorlagen, name)
    alt.einheiten["Ferritin"] = "µg/l"
    vl.speichern(alt, mit_vorlagen.vorlagen)
    seite = html.unescape(client.get("/einheiten").text)
    assert "Ferritin" in seite and "hat keine Einheit" in seite
    client.post("/einheiten/vorlage", data={"vorlage": name, "parameter": "pH", "aktion": "haken", "ohne": "1"})
    assert gespeicherte_vorlage(mit_vorlagen, name).ohne_einheit == ["pH"]
    client.post("/einheiten/vorlage", data={"vorlage": name, "parameter": "pH", "aktion": "haken"})
    assert gespeicherte_vorlage(mit_vorlagen, name).ohne_einheit == []
    client.post("/einheiten/vorlage", data={"vorlage": name, "parameter": "Ferritin", "aktion": "entfernen"})
    assert "Ferritin" not in gespeicherte_vorlage(mit_vorlagen, name).einheiten


def test_seite_post_mit_fremdem_origin_wird_abgelehnt(client):
    r = client.post("/einheiten/eigene", data={"aktion": "hinzufuegen", "einheit": "X"},
                    headers={"origin": "http://boese.example"})
    assert r.status_code == 403
