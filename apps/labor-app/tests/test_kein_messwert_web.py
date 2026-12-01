"""Button "Ist kein Messwert": route, template visibility, list on the units page. Synthetic data only."""
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from conftest import SYNTH_DIR, TEST_HOSTS
from labor_app.pipeline import vorlage as vl
from labor_app.pipeline.funde import FORMAT, Fund
from labor_app.pipeline.tabelle import Zeile, name_schluessel
from labor_app.web.app import create_app


@pytest.fixture
def client(pfade):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def _dokument(client):
    r = client.post("/kunden", data={"vorname": "Erika", "nachname": "Musterfrau", "geburtsdatum": "1981-08-12",
                                     "geschlecht": "w"}, follow_redirects=False)
    kunde = r.headers["location"]
    r = client.post(f"{kunde}/dokumente", files={"datei": ("x.pdf", (SYNTH_DIR / "labor_a_basis.pdf").read_bytes(),
                    "application/pdf")}, follow_redirects=False)
    return r.headers["location"]


def _zustand(pfade, doc) -> dict:
    return json.loads((pfade.dokumente / doc.rsplit("/", 1)[1] / "zustand.json").read_text(encoding="utf-8"))


def _zeile_mit_vorgaenger(roh) -> tuple[int, str]:
    """Index and name of a result row that has a result row before it (so it can become a hint)."""
    zeilen = [Zeile.from_dict(z) for z in roh["zeilen"]]
    for i, z in enumerate(zeilen):
        if i > 0 and z.art == "ergebnis" and zeilen[i - 1].art == "ergebnis" and z.zellen["parameter"].text.strip():
            return i, z.zellen["parameter"].text.strip()
    raise AssertionError("fixture has no suitable row")


def _funde_setzen(pfade, doc, funde):
    pfad = pfade.dokumente / doc.rsplit("/", 1)[1] / "zustand.json"
    roh = json.loads(pfad.read_text(encoding="utf-8"))
    roh["funde"] = [f.to_dict() for f in funde]
    pfad.write_text(json.dumps(roh, ensure_ascii=False), encoding="utf-8")


def test_kein_messwert_knopf_nur_dokument(client, pfade):
    doc = _dokument(client)
    zeile, _ = _zeile_mit_vorgaenger(_zustand(pfade, doc))
    _funde_setzen(pfade, doc, [Fund(FORMAT, "m", zeile=zeile, rolle="parameter")])
    text = client.get(doc).text
    assert f"{doc}/zeilen/{zeile}/kein-messwert" in text and "Ist kein Messwert" in text
    # a hard point (customer data) never gets the button
    _funde_setzen(pfade, doc, [Fund(FORMAT, "m", zeile=zeile, rolle="parameter", hart=True)])
    assert "kein-messwert" not in client.get(doc).text


def test_kein_messwert_route_lernt_und_verarbeitet_neu(client, pfade):
    doc = _dokument(client)
    roh = _zustand(pfade, doc)
    zeile, name = _zeile_mit_vorgaenger(roh)
    r = client.post(f"{doc}/zeilen/{zeile}/kein-messwert", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(doc)
    gespeichert = next(v for v in vl.alle_laden(pfade.vorlagen) if v.name == roh["vorlage"]["name"])
    assert name in gespeichert.kein_messwert
    neu = _zustand(pfade, doc)
    namen = [name_schluessel(Zeile.from_dict(z).zellen["parameter"].text) for z in neu["zeilen"]
             if z["art"] == "ergebnis"]
    assert name_schluessel(name) not in namen
    # a second click does not add the name twice
    client.post(f"{doc}/zeilen/0/kein-messwert", follow_redirects=False)
    gespeichert = next(v for v in vl.alle_laden(pfade.vorlagen) if v.name == roh["vorlage"]["name"])
    assert len({name_schluessel(n) for n in gespeichert.kein_messwert}) == len(gespeichert.kein_messwert)


def test_kein_messwert_route_404(client):
    doc = _dokument(client)
    assert client.post(f"{doc}/zeilen/9999/kein-messwert", follow_redirects=False).status_code == 404
    assert client.post("/dokumente/gibtesnicht/zeilen/0/kein-messwert", follow_redirects=False).status_code == 404


def test_kein_messwert_route_textzeile_400(client, pfade):
    doc = _dokument(client)
    roh = _zustand(pfade, doc)
    text_idx = next((i for i, z in enumerate(roh["zeilen"]) if z["art"] != "ergebnis"), None)
    if text_idx is None:
        pytest.skip("fixture has no text row")
    assert client.post(f"{doc}/zeilen/{text_idx}/kein-messwert", follow_redirects=False).status_code == 400


def test_kein_messwert_liste_entfernen(client, pfade):
    vorlage = vl.alle_laden(pfade.vorlagen)[0]
    vorlage.kein_messwert = ["Kein Diabetes mellitus", "Diabetes mellitus"]
    vl.speichern(vorlage, pfade.vorlagen)
    text = client.get("/einheiten").text
    assert "Keine Messwerte" in text and "Kein Diabetes mellitus" in text
    r = client.post("/einheiten/vorlage", data={"vorlage": vorlage.name, "parameter": "kein  diabetes MELLITUS",
                                               "aktion": "kein_messwert_entfernen"}, follow_redirects=False)
    assert r.status_code == 303 and "meldung" in r.headers["location"]
    neu = next(v for v in vl.alle_laden(pfade.vorlagen) if v.name == vorlage.name)
    assert neu.kein_messwert == ["Diabetes mellitus"]
    r = client.post("/einheiten/vorlage", data={"vorlage": vorlage.name, "parameter": "gibt es nicht",
                                               "aktion": "kein_messwert_entfernen"}, follow_redirects=False)
    assert "fehler" in r.headers["location"]
