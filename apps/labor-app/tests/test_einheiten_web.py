"""Page "Einheiten & Grenzwerte": parameter table, reference memory, format checks. Synthetic data only."""
import html
import shutil

import pytest
from fastapi.testclient import TestClient

from conftest import SYNTH_DIR, TEST_HOSTS
from labor_app import parameter
from labor_app.pipeline import vorlage as vl
from labor_app.web.app import create_app


@pytest.fixture
def client(pfade):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def seite(r) -> str:
    return html.unescape(r.text)


def eintrag_daten(**kw) -> dict:
    daten = {"id": "ferritin", "namen": "Ferritin", "einheiten": "ng/ml µg/l", "standard": "µg/l",
             "faktoren": "ng/ml = 1", "von": "1", "bis": "5000", "quelle": "Test"}
    daten.update(kw)
    return daten


def test_tabelle_zeile_aendern_und_zuruecksetzen(client, pfade):
    ids = {e.id for e in parameter.mitgeliefert()}
    assert "haemoglobin" in ids
    assert "Hämoglobin" in seite(client.get("/einheiten"))
    daten = eintrag_daten(id="haemoglobin", namen="Hämoglobin\nHb\nHämo", einheiten="g/dl g/l mmol/l", standard="g/l",
                          faktoren="g/dl = 10", von="10", bis="300")
    r = client.post("/einheiten/parameter", data=daten, follow_redirects=False)
    assert r.status_code == 303 and "meldung" in r.headers["location"]
    geaendert = next(e for e in parameter.laden(pfade).eintraege if e.id == "haemoglobin")
    assert geaendert.eigen and "Hämo" in geaendert.namen
    assert "Auf Auslieferung zurücksetzen" in seite(client.get("/einheiten"))
    client.post("/einheiten/parameter/aktion", data={"id": "haemoglobin", "aktion": "zuruecksetzen"})
    zurueck = next(e for e in parameter.laden(pfade).eintraege if e.id == "haemoglobin")
    assert not zurueck.eigen and "Hämo" not in zurueck.namen
    # delete hides a shipped entry; reset brings it back
    client.post("/einheiten/parameter/aktion", data={"id": "haemoglobin", "aktion": "loeschen"})
    assert all(e.id != "haemoglobin" for e in parameter.laden(pfade).eintraege)
    assert "Ausgeblendete Parameter" in seite(client.get("/einheiten"))
    client.post("/einheiten/parameter/aktion", data={"id": "haemoglobin", "aktion": "zuruecksetzen"})
    assert any(e.id == "haemoglobin" for e in parameter.laden(pfade).eintraege)


def test_ausgeblendete_ohne_verdeckte(client, pfade):
    # An own entry takes every name of a shipped one: that one is covered, not deleted, so it is not listed.
    shipped = next(e for e in parameter.mitgeliefert() if e.id == "haemoglobin")
    own = parameter.Eintrag(id="mein_hb", namen=shipped.namen, einheiten=("g/dl",), standard="g/dl", eigen=True)
    parameter._schreiben(pfade, [own.to_dict()])  # written directly: the form would refuse the name clash
    assert all(e.id != "haemoglobin" for e in parameter.laden(pfade).eintraege)
    assert "Ausgeblendete Parameter" not in seite(client.get("/einheiten"))
    client.post("/einheiten/parameter/aktion", data={"id": "ferritin", "aktion": "loeschen"})
    s = seite(client.get("/einheiten"))
    assert "Ausgeblendete Parameter" in s and 'value="ferritin"' in s and 'value="haemoglobin"' not in s


def test_zuruecksetzen_ohne_wirkung_meldet_keinen_erfolg(client):
    r = client.post("/einheiten/parameter/aktion", data={"id": "haemoglobin", "aktion": "zuruecksetzen"},
                    follow_redirects=False)
    assert r.status_code == 303 and "fehler=" in r.headers["location"] and "meldung=" not in r.headers["location"]


def test_suche_filtert_nach_name(client):
    s = seite(client.get("/einheiten", params={"q": "haemato"}))
    assert "Hämatokrit" in s and 'id="namen-haemoglobin"' not in s


def test_neuer_eintrag_mit_namenskonflikt_zeigt_fehler(client, pfade):
    daten = eintrag_daten(id="", namen="Hb", einheiten="x/y", standard="x/y", faktoren="", von="", bis="", neu="1")
    r = client.post("/einheiten/parameter", data=daten, follow_redirects=True)
    s = seite(r)
    assert "Der Name 'Hb' steht schon beim Parameter" in s
    assert all(not e.eigen for e in parameter.laden(pfade).eintraege)
    ok = eintrag_daten(id="", namen="Testwert Neu", einheiten="x/y", standard="x/y", faktoren="", von="", bis="",
                       neu="1")
    client.post("/einheiten/parameter", data=ok)
    assert any(e.id == "testwert_neu" and e.eigen for e in parameter.laden(pfade).eintraege)


def test_referenz_vergessen(client, pfade):
    name = vl.alle_laden(pfade.vorlagen)[0].name
    r = client.post("/einheiten/vorlage", data={"vorlage": name, "parameter": "Ferritin", "aktion": "referenz",
                                                "text": "30 - 400"})
    assert r.status_code in (200, 303)
    assert next(v for v in vl.alle_laden(pfade.vorlagen) if v.name == name).referenzen == {"Ferritin": "30 - 400"}
    assert "30 - 400" in seite(client.get("/einheiten"))
    client.post("/einheiten/vorlage", data={"vorlage": name, "parameter": "Ferritin", "aktion": "referenz_vergessen"})
    assert next(v for v in vl.alle_laden(pfade.vorlagen) if v.name == name).referenzen == {}


def test_datumsform_wird_abgelehnt(client, pfade):
    name = vl.alle_laden(pfade.vorlagen)[0].name
    for text in ("bis 01.02.2024", "2024-02-01", "x" * 81):
        s = seite(client.post("/einheiten/vorlage", data={"vorlage": name, "parameter": "Ferritin",
                                                           "aktion": "referenz", "text": text}, follow_redirects=True))
        assert "Referenzbereich:" in s and ("kein Datum" in s or "zu lang" in s)
    assert next(v for v in vl.alle_laden(pfade.vorlagen) if v.name == name).referenzen == {}
    s = seite(client.post("/einheiten/parameter", data=eintrag_daten(id="x1", namen="Test 01.02.2024", neu="1"),
                          follow_redirects=True))
    assert "kein Datum" in s and all(not e.eigen for e in parameter.laden(pfade).eintraege)
    s = seite(client.post("/einheiten/eigene", data={"aktion": "hinzufuegen", "einheit": "2024-02-01"},
                          follow_redirects=True))
    assert "kein Datum" in s


def test_menue_heisst_einheiten_und_grenzwerte(client):
    s = seite(client.get("/einheiten"))
    assert 'href="/einheiten"' in s and "Einheiten & Grenzwerte" in s
