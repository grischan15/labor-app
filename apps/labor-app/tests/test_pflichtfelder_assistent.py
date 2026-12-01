"""Mandatory fields in the redaction wizard (PDF path): lab prints no name / no birth date, checks when a field is
tapped (`feld-pruefen`) and `felder_geprueft`. Synthetic pages and customers only."""
import json
import logging
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_HOSTS
from labor_app.db import Kunde
from labor_app.pipeline import pdfweg
from labor_app.pipeline import schwaerz_assistent as sa
from labor_app.pipeline import schwaerzung as sz
from labor_app.pipeline.assistent import EinteilungUngueltig
from labor_app.pipeline.boxes import Box, Seite
from labor_app.web.app import create_app
from test_pdfweg import vorlage_f
from test_pdfweg_web import KUNDE, api_von, importieren, lehr  # noqa: F401  (lehr is a fixture)
from test_schwaerz_assistent import VERBOTEN, einteilung, seiten_bauen

GRETA = Kunde("2026-11-GFI", "Greta", "Fiktivhain", date(1979, 3, 14), "w", "2026-11-18")
ANDERS_GEBOREN = Kunde("2026-11-GFI", "Greta", "Fiktivhain", date(1980, 1, 2), "w", "2026-11-18")
OHNE_SCHWARZ = {"kopf": {"erste": None, "folge": None, "folge_ohne_kopf": []}, "kaesten": [], "fuss": 0.92}


def seiten_mit(*extra: Box) -> list[Seite]:
    seiten = seiten_bauen()
    seiten[0].boxes.extend(extra)
    return seiten


def mitte(b: Box) -> dict:
    return {"seite": b.seite, "x": (b.x0 + b.x1) / 2, "y": (b.y0 + b.y1) / 2}


def arten(antwort: dict) -> list[str]:
    return [p["art"] for p in antwort["pruefungen"]]


NAME = {"seite": 0, "x": 0.30, "y": 0.09}
GEBURT = {"seite": 0, "x": 0.28, "y": 0.13}
PROBE = {"seite": 0, "x": 0.28, "y": 0.17}


# ---------------------------------------------------------------- checks of a tapped field

def test_alles_passt():
    seiten = seiten_bauen()
    for rolle, punkt in (("name", NAME), ("geburtsdatum", GEBURT), ("probendatum", PROBE)):
        antwort = sa.feld_pruefen(seiten, einteilung(), rolle, punkt, GRETA, VERBOTEN)
        assert antwort["pruefungen"] == [], rolle
        assert antwort["seite"] == 0 and len(antwort["bbox"]) == 4
    assert sa.feld_pruefen(seiten, einteilung(), "name", NAME, GRETA, VERBOTEN)["text"] == "Greta Fiktivhain"


@pytest.mark.parametrize("text", ["4711-0815", "Pat.ID: 4711", "12/34"])
def test_nummer_statt_name(text):
    nummer = Box(0, 0.60, 0.08, 0.80, 0.10, text)
    antwort = sa.feld_pruefen(seiten_mit(nummer), einteilung(), "name", mitte(nummer), GRETA, VERBOTEN)
    assert arten(antwort) == ["nummer_statt_name"]  # no further checks on a number
    p = antwort["pruefungen"][0]
    assert p["stufe"] == "stopp" and p["titel"] == "Das ist eine Nummer, kein Name."
    assert "Kasten" in p["warum"] and p["was_passiert"]
    assert [a["art"] for a in p["aktionen"]] == ["kasten_darueber", "anderes_feld"]
    assert p["aktionen"][0]["text"] == "Kasten über diese Nummer legen"


@pytest.mark.parametrize("text", ["FIKTIVHAIN, Greta", "Fiktivhein Greta", "Frau Greta Fiktiv hain"])
def test_name_tolerant_wie_namenssuche(text):
    b = Box(0, 0.60, 0.02, 0.90, 0.04, text)  # inside the first-page header: under black
    assert sa.name_passt(text, GRETA)
    assert sa.feld_pruefen(seiten_mit(b), einteilung(), "name", mitte(b), GRETA, VERBOTEN)["pruefungen"] == []


def test_name_abweichend():
    fremd = Box(0, 0.60, 0.02, 0.90, 0.04, "Gisela Erfundtal")
    antwort = sa.feld_pruefen(seiten_mit(fremd), einteilung(), "name", mitte(fremd), GRETA, VERBOTEN)
    assert arten(antwort) == ["name_abweichend"]
    p = antwort["pruefungen"][0]
    assert p["stufe"] == "entscheiden" and GRETA.kunden_id in p["titel"]
    assert p["im_bericht"] == "Gisela Erfundtal" and p["beim_kunden"] == "Greta Fiktivhain"
    assert "Schwarz" in p["was_passiert"] and "falschen Namen" in p["warum"]
    assert [a["art"] for a in p["aktionen"]] == ["dieselbe_person", "anderes_feld", "falscher_kunde"]
    assert p["aktionen"][0]["geprueft"] == "name_schreibweise"


def test_name_und_geburtsdatum_weichen_ab_stoppt():
    fremd = Box(0, 0.60, 0.02, 0.90, 0.04, "Gisela Erfundtal")
    antwort = sa.feld_pruefen(seiten_mit(fremd), einteilung(), "name", mitte(fremd), ANDERS_GEBOREN, VERBOTEN)
    assert arten(antwort) == ["name_abweichend", "geburtsdatum_abweichend"]
    assert antwort["pruefungen"][1]["stufe"] == "stopp"


def test_geburtsdatum_abweichend():
    antwort = sa.feld_pruefen(seiten_bauen(), einteilung(), "geburtsdatum", GEBURT, ANDERS_GEBOREN, VERBOTEN)
    assert arten(antwort) == ["geburtsdatum_abweichend"]
    p = antwort["pruefungen"][0]
    assert p["stufe"] == "stopp" and p["titel"].startswith("Stopp: Das Geburtsdatum passt nicht zu ")
    assert p["im_bericht"] == "14.03.1979" and p["beim_kunden"] == "02.01.1980"
    assert "speichert keine Vorlage" in p["was_passiert"] and "falschen Akte" in p["warum"]
    assert [a["art"] for a in p["aktionen"]] == ["bericht_entfernen", "anderes_datum", "kunde_stimmt"]
    assert p["aktionen"][2]["geprueft"] == "geburtsdatum_abweichung"


def test_probendatum_wie_geburtsdatum():
    antwort = sa.feld_pruefen(seiten_bauen(), einteilung(), "probendatum", GEBURT, GRETA, VERBOTEN)
    assert arten(antwort) == ["probendatum_wie_geburtsdatum"]
    p = antwort["pruefungen"][0]
    assert p["titel"] == "Das ist das Geburtsdatum, nicht das Probendatum."
    assert p["warum"] == "Das Probendatum geht an Claude, das Geburtsdatum nie."
    # the birth date as sample date is never "fine", even when it is under black
    assert sa.feld_pruefen(seiten_bauen(), OHNE_SCHWARZ, "probendatum", GEBURT, GRETA, VERBOTEN)["pruefungen"]


@pytest.mark.parametrize("rolle", ["geburtsdatum", "probendatum", "befunddatum"])
def test_kein_datum(rolle):
    natrium = {"seite": 0, "x": 0.15, "y": 0.31}
    antwort = sa.feld_pruefen(seiten_bauen(), einteilung(), rolle, natrium, GRETA, VERBOTEN)
    assert arten(antwort) == ["kein_datum"]
    assert antwort["pruefungen"][0]["titel"] == "Hier steht kein Datum."


@pytest.mark.parametrize("rolle,punkt,schild", [("name", NAME, "Der Name"), ("geburtsdatum", GEBURT, "Das Geburtsdatum")])
def test_nicht_unter_schwarz(rolle, punkt, schild):
    antwort = sa.feld_pruefen(seiten_bauen(), einteilung(**OHNE_SCHWARZ), rolle, punkt, GRETA, VERBOTEN)
    assert arten(antwort) == ["nicht_unter_schwarz"]
    p = antwort["pruefungen"][0]
    assert p["titel"] == f"{schild} liegt nicht unter Schwarz." and p["warum"] == "Claude liest alles, was nicht schwarz ist."
    assert [a["art"] for a in p["aktionen"]] == ["kasten_darueber", "kasten_bis_rand", "selbst_ziehen"]
    # a box over exactly that text is enough
    b = antwort["bbox"]
    mit_kasten = einteilung(**{**OHNE_SCHWARZ, "kaesten": [
        {"seite": 0, "x0": b[0], "y0": b[1], "x1": b[2], "y1": b[3], "seiten": "erste"}]})
    assert sa.feld_pruefen(seiten_bauen(), mit_kasten, rolle, punkt, GRETA, VERBOTEN)["pruefungen"] == []
    # a box covering only half of it is not
    halb = einteilung(**{**OHNE_SCHWARZ, "kaesten": [
        {"seite": 0, "x0": b[0], "y0": b[1], "x1": (b[0] + b[2]) / 2, "y1": b[3], "seiten": "erste"}]})
    assert arten(sa.feld_pruefen(seiten_bauen(), halb, rolle, punkt, GRETA, VERBOTEN)) == ["nicht_unter_schwarz"]


def test_freigegebene_stelle_im_kopf_zaehlt_nicht_als_schwarz():
    frei = einteilung(kaesten=[], freigaben=[{"seite": 0, "x0": 0.19, "y0": 0.07, "x1": 0.45, "y1": 0.11,
                                                "seiten": "erste"}])
    assert arten(sa.feld_pruefen(seiten_bauen(), frei, "name", NAME, GRETA, VERBOTEN)) == ["nicht_unter_schwarz"]


def test_kein_text_und_unbekanntes_feld():
    with pytest.raises(EinteilungUngueltig) as e:
        sa.feld_pruefen(seiten_bauen(), einteilung(), "name", {"seite": 0, "x": 0.9, "y": 0.7}, GRETA, VERBOTEN)
    assert e.value.fehler[0]["schritt"] == 3
    with pytest.raises(EinteilungUngueltig):
        sa.feld_pruefen(seiten_bauen(), einteilung(), "name", {"seite": 7, "x": 0.3, "y": 0.09}, GRETA, VERBOTEN)
    with pytest.raises(EinteilungUngueltig):
        sa.feld_pruefen(seiten_bauen(), einteilung(), "kundennummer", NAME, GRETA, VERBOTEN)


def test_texte_du_form_und_umlaute():
    seiten = seiten_mit(Box(0, 0.60, 0.02, 0.90, 0.04, "Gisela Erfundtal"), Box(0, 0.60, 0.08, 0.80, 0.10, "4711"))
    alle = []
    for rolle, punkt, kunde, e in (("name", {"seite": 0, "x": 0.75, "y": 0.03}, ANDERS_GEBOREN, einteilung()),
                                   ("name", {"seite": 0, "x": 0.70, "y": 0.09}, GRETA, einteilung()),
                                   ("geburtsdatum", GEBURT, GRETA, einteilung(**OHNE_SCHWARZ)),
                                   ("probendatum", GEBURT, GRETA, einteilung()),
                                   ("befunddatum", {"seite": 0, "x": 0.15, "y": 0.31}, GRETA, einteilung())):
        alle += sa.feld_pruefen(seiten, e, rolle, punkt, kunde, VERBOTEN)["pruefungen"]
    assert {p["art"] for p in alle} == {"name_abweichend", "geburtsdatum_abweichend", "nummer_statt_name",
                                        "nicht_unter_schwarz", "probendatum_wie_geburtsdatum", "kein_datum"}
    texte = " ".join(t for p in alle for t in (p["titel"], p["was_passiert"], p["warum"],
                                              *(a["text"] for a in p["aktionen"])))
    for ascii_form in ("ueber", "Schwaerz", "waehl", "geklaert", "Ihr", "Bitte klicken"):
        assert ascii_form not in texte
    assert "ü" in texte and "ä" in texte


# ---------------------------------------------------------------- lab prints no name / no birth date

def test_ohne_name_wird_gemerkt_und_kommt_zurueck():
    seiten = seiten_bauen()
    e = einteilung()
    e["felder"] = {**e["felder"], "name": False}
    v, _ = sa.vorlage_aus_einteilung(seiten, e, VERBOTEN)
    assert v.ohne_name is True and v.to_dict()["ohne_name"] is True
    v2 = sz.SchwaerzVorlage.from_dict(json.loads(json.dumps(v.to_dict())))
    assert v2.ohne_name is True
    assert sa.einteilung_aus_vorlage(v2, seiten, VERBOTEN)["felder"]["name"] is False


def test_mit_name_kein_schluessel():
    v, _ = sa.vorlage_aus_einteilung(seiten_bauen(), einteilung(), VERBOTEN)
    assert v.ohne_name is False and "ohne_name" not in v.to_dict()
    felder = sa.einteilung_aus_vorlage(v, seiten_bauen(), VERBOTEN)["felder"]
    assert isinstance(felder["name"], dict)  # the suggested name spot
    assert isinstance(felder["geburtsdatum"], dict)


def test_alte_vorlage_ohne_schluessel_laedt(pfade):
    v, _ = sa.vorlage_aus_einteilung(seiten_bauen(), einteilung(), VERBOTEN)
    d = v.to_dict()
    assert "ohne_name" not in d
    assert sz.SchwaerzVorlage.from_dict(d).ohne_name is False
    with pytest.raises(ValueError):
        sz.SchwaerzVorlage.from_dict({**d, "ohne_name": "ja"})
    neu = sz.SchwaerzVorlage.from_dict({**d, "name": "Mit Merker", "ohne_name": True})
    sz.speichern(neu, pfade.schwaerz_vorlagen)
    sz.speichern(sz.SchwaerzVorlage.from_dict(d), pfade.schwaerz_vorlagen)
    geladen = {x.name: x.ohne_name for x in sz.alle_laden(pfade.schwaerz_vorlagen)}
    assert geladen == {"Mit Merker": True, d["name"]: False}
    datei = json.loads((pfade.schwaerz_vorlagen / sz.dateiname(d["name"])).read_text(encoding="utf-8"))
    assert "ohne_name" not in datei


def test_ohne_geburtsdatum_kein_feld():
    seiten = seiten_bauen()
    e = einteilung()
    e["felder"] = {**e["felder"], "geburtsdatum": False}
    v, _ = sa.vorlage_aus_einteilung(seiten, e, VERBOTEN)
    assert [f.rolle for f in v.felder] == ["probendatum"] and v.ohne_name is False
    assert sa.einteilung_aus_vorlage(v, seiten, VERBOTEN)["felder"]["geburtsdatum"] is False


def test_name_und_geburtsdatum_fehlen_erlaubt():
    seiten = seiten_bauen()
    e = einteilung()
    e["felder"] = {**e["felder"], "geburtsdatum": False, "name": False}
    v, _ = sa.vorlage_aus_einteilung(seiten, e, VERBOTEN)
    assert v.ohne_name is True and [f.rolle for f in v.felder] == ["probendatum"]
    felder = sa.einteilung_aus_vorlage(v, seiten, VERBOTEN)["felder"]
    assert felder["name"] is False and felder["geburtsdatum"] is False


# ---------------------------------------------------------------- felder_geprueft

def test_felder_geprueft_lesen():
    e = einteilung()
    assert sa.felder_geprueft_lesen(e) == []
    e["felder_geprueft"] = ["name_schreibweise", "geburtsdatum_abweichung", "name_schreibweise"]
    assert sa.felder_geprueft_lesen(e) == ["name_schreibweise", "geburtsdatum_abweichung"]
    # a confirmation without its tapped field is dropped
    e["felder"] = {**e["felder"], "name": False, "geburtsdatum": None}
    assert sa.felder_geprueft_lesen(e) == []
    for falsch in (["name"], "name_schreibweise", [1], {"name": "schreibweise"}, ["alles"]):
        with pytest.raises(EinteilungUngueltig) as fehler:
            sa.felder_geprueft_lesen({**einteilung(), "felder_geprueft": falsch})
        assert fehler.value.fehler[0]["schritt"] == 3


# ---------------------------------------------------------------- routes

@pytest.fixture
def client(pfade):
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def lehr_einteilung(lehr):
    verboten = [KUNDE["vorname"], KUNDE["nachname"], "14.03.1979", "14.03.79", "1979-03-14"]
    return sa.einteilung_aus_vorlage(vorlage_f(lehr), lehr, verboten)


def box_mit(lehr, text) -> Box:
    return next(b for b in lehr[0].boxes if b.text.startswith(text))


def test_route_feld_pruefen(client, lehr, caplog):
    caplog.set_level(logging.DEBUG, logger="labor_app")
    doc = importieren(client)
    api = f"{api_von(doc)}/schwaerz-assistent/feld-pruefen"
    e = lehr_einteilung(lehr)
    name, geb = box_mit(lehr, KUNDE["vorname"]), box_mit(lehr, "14.03.1979")
    r = client.post(api, json={"rolle": "name", "punkt": mitte(name), "einteilung": e})
    assert r.status_code == 200, r.text
    assert r.json()["pruefungen"] == [] and r.json()["text"] == name.text
    r = client.post(api, json={"rolle": "name", "punkt": mitte(name), "einteilung": {**e, "kaesten": []}})
    assert arten(r.json()) == ["nicht_unter_schwarz"]
    assert arten(client.post(api, json={"rolle": "name", "punkt": mitte(box_mit(lehr, "18")),
                                        "einteilung": e}).json()) == ["nummer_statt_name"]
    assert arten(client.post(api, json={"rolle": "name", "punkt": mitte(box_mit(lehr, "Ferritin")),
                                        "einteilung": e}).json()) == ["name_abweichend", "nicht_unter_schwarz"]
    assert arten(client.post(api, json={"rolle": "probendatum", "punkt": mitte(geb),
                                        "einteilung": e}).json()) == ["probendatum_wie_geburtsdatum"]
    assert client.post(api, json={"rolle": "geburtsdatum", "punkt": mitte(geb), "einteilung": e}).json()[
        "pruefungen"] == []
    # without einteilung nothing is black
    assert arten(client.post(api, json={"rolle": "geburtsdatum", "punkt": mitte(geb)}).json()) == \
        ["nicht_unter_schwarz"]
    eigene = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("labor_app"))
    for wert in (KUNDE["nachname"], "14.03.1979"):  # values only go to the window, never into the app's log
        assert wert not in eigene


def test_route_feld_pruefen_fehler(client, lehr):
    doc = importieren(client)
    api = f"{api_von(doc)}/schwaerz-assistent/feld-pruefen"
    gut = {"rolle": "name", "punkt": mitte(box_mit(lehr, KUNDE["vorname"])), "einteilung": lehr_einteilung(lehr)}
    for body in ({}, [1], {**gut, "rolle": 5}, {**gut, "punkt": None}, {**gut, "punkt": {"seite": "0", "x": 1, "y": 1}},
                 {**gut, "punkt": {"seite": 0, "x": True, "y": 0.1}}, {**gut, "einteilung": 5},
                 {**gut, "rolle": "kundennummer"}, {**gut, "punkt": {"seite": 0, "x": 0.95, "y": 0.6}}):
        r = client.post(api, json=body)
        assert r.status_code == 400 and r.json()["fehler"][0]["text"], body
    assert client.post(f"/api/dokumente/{'0' * 32}/schwaerz-assistent/feld-pruefen", json=gut).status_code == 404
    assert client.post(api, json=gut, headers={"Origin": "https://boese.example"}).status_code == 403


def test_route_geburtsdatum_abweichend(client, lehr):
    r = client.post("/kunden", data={**KUNDE, "geburtsdatum": "1980-01-02"}, follow_redirects=False)
    assert r.status_code == 303
    from conftest import SYNTH_DIR
    r = client.post(f"{r.headers['location']}/dokumente", files={"datei": (
        "labor_f.pdf", (SYNTH_DIR / "labor_f.pdf").read_bytes(), "application/pdf")}, follow_redirects=False)
    api = f"{api_von(r.headers['location'])}/schwaerz-assistent/feld-pruefen"
    geb = box_mit(lehr, "14.03.1979")
    antwort = client.post(api, json={"rolle": "geburtsdatum", "punkt": mitte(geb), "einteilung": {}}).json()
    assert arten(antwort)[0] == "geburtsdatum_abweichend"
    assert antwort["pruefungen"][0]["beim_kunden"] == "02.01.1980"


def test_vorschau_und_speichern_reichen_felder_geprueft_durch(client, pfade, lehr, monkeypatch):
    echt = pdfweg.vorlage_einlernen
    gesehen = []

    def mit_geprueft(pfade_, conn, dokument_id, vorlage_dict, speichern, einteilung_hash, felder_geprueft=None,
                     extra=None, linien=None):
        gesehen.append((speichern, felder_geprueft))
        return echt(pfade_, conn, dokument_id, vorlage_dict, speichern, einteilung_hash, extra=extra, linien=linien)

    monkeypatch.setattr(pdfweg, "vorlage_einlernen", mit_geprueft)
    doc = importieren(client)
    api = f"{api_von(doc)}/schwaerz-assistent"
    e = {**lehr_einteilung(lehr), "felder_geprueft": ["name_schreibweise", "geburtsdatum_abweichung"]}
    assert client.post(f"{api}/vorschau", json={"einteilung": e}).status_code == 200
    assert client.post(f"{api}/speichern", json={"einteilung": e}).status_code == 200
    assert gesehen == [(False, ["name_schreibweise", "geburtsdatum_abweichung"]),
                       (True, ["name_schreibweise", "geburtsdatum_abweichung"])]
    r = client.post(f"{api}/vorschau", json={"einteilung": {**e, "felder_geprueft": ["alles"]}})
    assert r.status_code == 400 and r.json()["fehler"][0]["schritt"] == 3
    assert len(gesehen) == 2  # an unknown confirmation never reaches the PDF path


def test_vorschau_ohne_felder_geprueft_parameter(client, lehr, monkeypatch):
    """Before `vorlage_einlernen` takes `felder_geprueft`, the wizard still works (and passes nothing)."""
    echt = pdfweg.vorlage_einlernen

    def alt(pfade_, conn, dokument_id, vorlage_dict, speichern, einteilung_hash, extra=None, linien=None):
        return echt(pfade_, conn, dokument_id, vorlage_dict, speichern, einteilung_hash, extra=extra, linien=linien)

    monkeypatch.setattr(pdfweg, "vorlage_einlernen", alt)
    doc = importieren(client)
    e = {**lehr_einteilung(lehr), "felder_geprueft": ["name_schreibweise"]}
    assert client.post(f"{api_von(doc)}/schwaerz-assistent/vorschau", json={"einteilung": e}).status_code == 200


def test_ohne_name_ueber_den_assistenten(client, pfade, lehr):
    doc = importieren(client)
    api = f"{api_von(doc)}/schwaerz-assistent"
    e = lehr_einteilung(lehr)
    e["felder"] = {**e["felder"], "name": False}
    assert client.post(f"{api}/vorschau", json={"einteilung": e}).status_code == 200
    assert client.post(f"{api}/speichern", json={"einteilung": e}).status_code == 200
    datei = json.loads(next(pfade.schwaerz_vorlagen.glob("*.json")).read_text(encoding="utf-8"))
    assert datei["ohne_name"] is True
    daten = client.get(api).json()
    assert daten["quelle"] == "schwaerz" and daten["einteilung"]["felder"]["name"] is False
    assert isinstance(daten["einteilung"]["felder"]["geburtsdatum"], dict)
