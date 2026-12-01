"""Redaction wizard save: the same questions as for table templates (409), no silent overwrite."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_HOSTS
from labor_app.pipeline import schwaerz_assistent as sa
from labor_app.pipeline import schwaerzung as sz
from labor_app.web.app import create_app
from test_pdfweg import LABOR, vorlage_f
from test_pdfweg_web import KUNDE, api_von, importieren, lehr, vorbereitet  # noqa: F401  (lehr is a fixture)

VERBOTEN = [KUNDE["vorname"], KUNDE["nachname"], "14.03.1979", "14.03.79", "1979-03-14"]


@pytest.fixture
def client(pfade):
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def namen(pfade):
    return sorted(v.name for v in sz.alle_laden(pfade.schwaerz_vorlagen))


def einteilung_mit_name(lehr, name):
    return {**sa.einteilung_aus_vorlage(vorlage_f(lehr), lehr, VERBOTEN), "name": name}


def test_neuer_name_fragt_nach_kopie_und_umbenennen(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/schwaerz-assistent"
    e = einteilung_mit_name(lehr, "Schwaerz Kurz")
    vorher = (pfade.dokumente / doc.rsplit("/", 1)[1] / "pdfweg.json").read_bytes()
    r = client.post(f"{api}/speichern", json={"einteilung": e})
    assert r.status_code == 409
    assert r.json() == {"rueckfrage": "umbenennen_oder_kopie", "name": "Schwaerz Kurz", "basis": LABOR}
    assert namen(pfade) == [LABOR]  # asking writes nothing
    assert (pfade.dokumente / doc.rsplit("/", 1)[1] / "pdfweg.json").read_bytes() == vorher
    assert client.post(f"{api}/speichern", json={"einteilung": e, "entscheidung": "ersetzen"}).status_code == 409
    assert client.post(f"{api}/speichern", json={"einteilung": e, "entscheidung": "blabla"}).status_code == 400
    # the answer only counts together with the preview of exactly this layout
    assert client.post(f"{api}/vorschau", json={"einteilung": e}).status_code == 200
    # a copy with the same recognition text would match this report twice: the existing rule refuses it, nothing is written
    r = client.post(f"{api}/speichern", json={"einteilung": e, "entscheidung": "kopie"})
    assert r.status_code == 400 and "nicht eindeutig" in r.json()["fehler"][0]["text"]
    assert namen(pfade) == [LABOR]


def test_umbenennen_benennt_die_basis_um(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/schwaerz-assistent"
    e = einteilung_mit_name(lehr, "Schwaerz Kurz")
    assert client.post(f"{api}/vorschau", json={"einteilung": e}).status_code == 200
    r = client.post(f"{api}/speichern", json={"einteilung": e, "entscheidung": "umbenennen"})
    assert r.status_code == 200, r.text
    assert namen(pfade) == ["Schwaerz Kurz"]


def test_belegter_dateiname_fragt_ersetzen_oder_anderer_name(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/schwaerz-assistent"
    e = einteilung_mit_name(lehr, LABOR.replace(" ", "-"))  # same file name, other name
    r = client.post(f"{api}/speichern", json={"einteilung": e})
    assert r.status_code == 409 and r.json()["rueckfrage"] == "ersetzen_oder_anderer_name"
    assert r.json()["name"] == LABOR.replace(" ", "-") and r.json()["basis"] == LABOR
    assert client.post(f"{api}/speichern", json={"einteilung": e, "entscheidung": "kopie"}).status_code == 409
    assert namen(pfade) == [LABOR]


def test_gleicher_name_aktualisiert_ohne_rueckfrage(client, pfade, lehr):
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/schwaerz-assistent"
    e = einteilung_mit_name(lehr, LABOR)
    assert client.post(f"{api}/vorschau", json={"einteilung": e}).status_code == 200
    r = client.post(f"{api}/speichern", json={"einteilung": e})
    assert r.status_code == 200, r.text
    assert namen(pfade) == [LABOR]


def test_speichern_behaelt_optional(pfade, lehr):
    e = einteilung_mit_name(lehr, LABOR)
    assert e["kaesten_beschriftung"] == [k.anker or None for k in vorlage_f(lehr).kaesten]
    assert all(isinstance(b, str) and b for b in e["kaesten_beschriftung"])  # every box of vorlage_f has a label
    assert all("optional" not in k and "arzt" not in k for k in e["kaesten"])
    pat = next(b for b in lehr[0].boxes if b.text.startswith("Patient(in)"))
    # a box right of the label, on its height: the label is found again when saving
    e["kaesten"].append({"seite": 0, "x0": round(pat.x1 + 0.02, 4), "x1": 0.95, "y0": pat.y0, "y1": pat.y1,
                         "seiten": "erste", "optional": True})
    v, _ = sa.vorlage_aus_einteilung(lehr, e, VERBOTEN)
    assert v.kaesten[-1].anker and v.kaesten[-1].optional is True
    assert v.validieren() == []
    pfad = sz.speichern(v, pfade.schwaerz_vorlagen)
    gespeichert = json.loads(pfad.read_text(encoding="utf-8"))
    assert "arzt_schwaerzen" not in gespeichert and all("arzt" not in k for k in gespeichert["kaesten"])
    geladen = next(x for x in sz.alle_laden(pfade.schwaerz_vorlagen) if x.name == LABOR)
    assert geladen.kaesten[-1].optional is True
    assert sa.einteilung_aus_vorlage(geladen, lehr, VERBOTEN)["kaesten"][-1]["optional"] is True


# ---------------------------------------------------------------- step 4 "Benennen": server check before the result

def test_route_angaben_pruefen(client, pfade, lehr):
    from labor_app.pipeline.vorlage import Feld
    doc = vorbereitet(client, pfade, lehr)
    api = f"{api_von(doc)}/schwaerz-assistent"
    e = einteilung_mit_name(lehr, LABOR)
    # the template this report matches keeps its own name: nothing to report
    assert client.post(f"{api}/angaben-pruefen", json={"einteilung": e}).json() == {"fehler": []}
    # another lab's template holds the name
    sz.speichern(sz.SchwaerzVorlage("Omega (PDF)", "Omega Diagnostik", ["Omega Diagnostik"],
                                    [Feld("probendatum", "Probennahme")]), pfade.schwaerz_vorlagen)
    r = client.post(f"{api}/angaben-pruefen", json={"einteilung": {**e, "name": "Omega (PDF)"}})
    assert r.status_code == 200 and [f["feld"] for f in r.json()["fehler"]] == ["name"]
    # patient data and empty fields, each at its field; the patient value is never echoed
    r = client.post(f"{api}/angaben-pruefen", json={"einteilung": {**e, "labor": f"Labor {KUNDE['nachname']}",
                                                                     "erkennungsmerkmal": []}})
    fehler = r.json()["fehler"]
    assert [f["feld"] for f in fehler] == ["labor", "erkennungsmerkmal"]
    assert not any(KUNDE["nachname"] in f["text"] for f in fehler)
    # nothing is stored by checking
    assert namen(pfade) == sorted([LABOR, "Omega (PDF)"])
    assert client.post(f"{api}/angaben-pruefen", json={"einteilung": "kaputt"}).status_code == 400


def test_pdf_fehler_beim_vorschauen_zeigen_auf_schritt_5(client, pfade, lehr, monkeypatch):
    from labor_app.pipeline import pdfweg

    def kaputt(*args, **kwargs):
        raise ValueError("Das PDF konnte nicht gelesen werden.")
    doc = vorbereitet(client, pfade, lehr)
    monkeypatch.setattr(pdfweg, "vorlage_einlernen", kaputt)
    r = client.post(f"{api_von(doc)}/schwaerz-assistent/vorschau", json={"einteilung": einteilung_mit_name(lehr, LABOR)})
    assert r.status_code == 400 and r.json()["fehler"] == [{"schritt": 5, "text": "Das PDF konnte nicht gelesen werden."}]
