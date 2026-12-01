"""Check point model of the PDF path: stage, texts, actions, mandatory-field rules, confirmations from the wizard,
sample date typed by hand (synthetic `labor_f` only)."""
import json
from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_HOSTS
from labor_app import db
from labor_app.kunden import claude_ordner
from labor_app.pipeline import pdf_fund_text as ft
from labor_app.pipeline import pdfweg
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.funde import (BEFUNDDATUM, LESBARKEIT, NAME_FEHLT, PROBENDATUM, SCHWAERZ_TREFFER,
                                      ZUGEORDNET, ZUORDNUNG)
from labor_app.pipeline.schwaerzung import SchwaerzVorlage, dateiname, speichern
from labor_app.pipeline.vorlage import Feld
from labor_app.web.app import create_app
from test_pdfweg import LABOR, WAHR, alle_ansehen, bericht, conn, lehr_seiten, vorlage_f  # noqa: F401 (fixtures)

KUNDE = WAHR["labor_f"]["kunde"]
FREMD = {**KUNDE, "vorname": "Ottilie", "nachname": "Brennesselweg"}  # name not in the report, same birth date
ANDERES_DATUM = {**KUNDE, "geburtsdatum": "1980-01-01"}  # name in the report, other birth date
GANZ_FREMD = {**FREMD, "geburtsdatum": "1980-01-01"}  # neither name nor birth date match
NEUE_SCHLUESSEL = {"stufe", "titel", "was_passiert", "warum", "aktion", "aktionen_weitere", "herkunft", "gewicht"}
AKTION_SCHLUESSEL = {"art", "text", "pflichtfenster", "schritt", "wert"}


def _offen(z, art=None):
    return [f for f in z["funde"] if f["status"] == "offen" and (art is None or f["art"] == art)]


def _arten(z):
    return {f["art"] for f in z["funde"]}


def _vorbereitet(pfade, conn, lehr_seiten, kunde=None, vorlage=None):  # noqa: F811
    speichern(vorlage or vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kd = bericht(pfade, conn, kunde=kunde)
    pdfweg.vorbereiten(pfade, conn, did)
    return did, kd


def _ohne_geburtsdatum(seiten) -> SchwaerzVorlage:
    return replace(vorlage_f(seiten), felder=[Feld("probendatum", "Probennahme")])


def _texte(f) -> list[str]:
    aktionen = [f["aktion"], *f["aktionen_weitere"]] if f["aktion"] else f["aktionen_weitere"]
    return [f["titel"], f["was_passiert"], f["warum"], f["meldung"], *(a["text"] for a in aktionen)]


def _keine_kundenwerte(z, kd: db.Kunde) -> None:
    g = kd.geburtsdatum
    verboten = [kd.vorname, kd.nachname, kd.kunden_id, g.strftime("%d.%m.%Y"), g.strftime("%d.%m.%y"), g.isoformat(),
                "1980", "01.01."]
    for f in z["funde"]:
        for text in [*_texte(f), f["schluessel"]]:
            assert not any(w in text for w in verboten), (f["art"], text)


def _form_pruefen(f) -> None:
    assert NEUE_SCHLUESSEL <= set(f)
    assert f["stufe"] in ft.STUFEN
    assert f["titel"] and f["was_passiert"] and f["warum"]
    assert isinstance(f["gewicht"], int) and f["gewicht"] >= 0
    for a in ([f["aktion"]] if f["aktion"] else []) + f["aktionen_weitere"]:
        assert set(a) == AKTION_SCHLUESSEL and a["art"] in ft.AKTIONEN and a["text"]
    if f["hart"]:
        assert f["stufe"] == ft.STOPP
    if f["stufe"] == ft.ERLEDIGT:
        assert f["status"] != "offen" and f["aktion"] is None
    else:
        assert f["aktion"] is not None, f"{f['art']} braucht einen Knopf"
    assert "Passt so" not in f["meldung"]  # no PDF-path button has that name
    assert "Pruef" not in f["meldung"] and "gewaehlt" not in f["meldung"]


# ---------------------------------------------------------------- shape

def test_jeder_fund_hat_das_neue_modell(pfade, conn, lehr_seiten):
    vorlage = replace(vorlage_f(lehr_seiten, patient=False), felder=[
        Feld("probendatum", "Gibt es nicht A"), Feld("geburtsdatum", "Gibt es nicht B"),
        Feld("befunddatum", "Gibt es nicht C")])
    did, kd = _vorbereitet(pfade, conn, lehr_seiten, vorlage=vorlage)
    z = pdfweg.zustand(pfade, did)
    assert {SCHWAERZ_TREFFER, PROBENDATUM, BEFUNDDATUM, ZUORDNUNG} <= _arten(z)
    for f in z["funde"]:
        _form_pruefen(f)
        assert f["herkunft"] is None  # nothing confirmed yet
    _keine_kundenwerte(z, kd)
    treffer = _offen(z, SCHWAERZ_TREFFER)[0]
    assert treffer["titel"].startswith("Seite 1: ") and treffer["aktion"]["art"] == "kasten_ziehen"
    assert any(a["art"] == "akzeptieren" and a["pflichtfenster"] for a in treffer["aktionen_weitere"])
    assert treffer["gewicht"] == 8
    probe = _offen(z, PROBENDATUM)[0]
    assert probe["aktion"]["art"] == "probendatum_eintippen" and probe["gewicht"] == 0


def test_schluessel_ohne_meldung_und_ohne_datum(pfade, conn, lehr_seiten):
    did, kd = _vorbereitet(pfade, conn, lehr_seiten, kunde=ANDERES_DATUM)
    z = pdfweg.zustand(pfade, did)
    (f,) = _offen(z, ZUORDNUNG)
    assert f["schluessel"].startswith("zuordnung|abweichung|") and "14.03" not in f["schluessel"]
    assert f["meldung"] not in f["schluessel"]
    # Same report, same customer, same reading: the key stays (confirmations survive a repaint).
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.8, "x1": 0.2, "y1": 0.82})
    assert _offen(pdfweg.zustand(pfade, did), ZUORDNUNG)[0]["schluessel"] == f["schluessel"]


def test_keine_falschen_knopfnamen_in_meldungen():
    texte = [ft.schwaerz_treffer(0, "Nachname", "lesung"), ft.schlusspruefung("Name"), ft.lesbarkeit(0),
             ft.beschriftung_fehlt(2, "Validiert durch", 1, False, ""), ft.code_verdacht(0, True),
             ft.name_fehlt(False), ft.name_fehlt(True), ft.zugeordnet(True), ft.probendatum(), ft.befunddatum(),
             *(ft.zuordnung(r, ok) for r in ("abweichung", "kein_beleg", "unlesbar", "kein_geburtsdatum")
               for ok in (True, False))]
    for t in texts_and_buttons(texte):
        assert "Passt so" not in t and "Schritt 4" not in t and "Das ist in Ordnung" not in t
    lesb = ft.lesbarkeit(0)
    assert lesb["aktion"]["text"] in lesb["was_passiert"]  # the text names the button as it is labelled
    besch = ft.beschriftung_fehlt(2, "Validiert durch", 1, False, "")
    assert besch["titel"] == ("Seite 3: Die Beschriftung „Validiert durch“ steht hier nicht. Kasten 2 bleibt an der "
                              "angelernten Stelle.")
    assert "Kasten sitzt richtig" in besch["was_passiert"] and besch["aktion"]["text"] == "Kasten sitzt richtig"
    assert pdfweg.CODE_MELDUNG == ft.CODE_MELDUNG and "„Kein Code“" in pdfweg.CODE_MELDUNG


def texts_and_buttons(texte):
    for t in texte:
        yield from (t["titel"], t["was_passiert"], t["warum"], ft.meldung(t))
        yield from (a["text"] for a in ([t["aktion"]] if t["aktion"] else []) + t["aktionen_weitere"])


def test_beschriftung_fehlt_nennt_kasten_und_bleibt_bestaetigbar(pfade, conn, lehr_seiten):
    basis = vorlage_f(lehr_seiten)
    k = basis.kaesten[2]  # physician line: label that never occurs on page 2 -> hint only where it applies
    vorlage = replace(basis, kaesten=[*basis.kaesten[:2], replace(k, anker="Gibt es nicht D")])
    did, _ = _vorbereitet(pfade, conn, lehr_seiten, vorlage=vorlage)
    z = pdfweg.zustand(pfade, did)
    (f,) = [f for f in _offen(z) if f["art"] == "beschriftung_fehlt"]
    assert f["kasten"] == 2 and "„Gibt es nicht D“" in f["titel"] and "Kasten 3" in f["titel"]
    assert f["aktionen_weitere"][0]["art"] == "nur_mit_beschriftung" and f["gewicht"] == 1
    pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])
    g = next(x for x in pdfweg.zustand(pfade, did)["funde"] if x["schluessel"] == f["schluessel"])
    assert g["status"] == "bestaetigt" and g["herkunft"] == "pruefseite"


# ---------------------------------------------------------------- name / birth date rules

def test_name_fehlt_geburtsdatum_passt_ist_erledigt(pfade, conn, lehr_seiten):
    did, kd = _vorbereitet(pfade, conn, lehr_seiten, kunde=FREMD)
    z = pdfweg.zustand(pfade, did)
    assert NAME_FEHLT not in _arten(z)
    (f,) = [f for f in z["funde"] if f["art"] == ZUGEORDNET]
    assert f["status"] == "erledigt" and f["stufe"] == ft.ERLEDIGT and f["gewicht"] == 0
    assert f["titel"] == "Zugeordnet über das Geburtsdatum."
    _keine_kundenwerte(z, kd)
    assert alle_ansehen(pfade, conn, did) == "bereit"  # never blocks
    assert pdfweg.zustand(pfade, did)["risiko"]["stufe"] == "kein"


def test_ohne_name_mit_geburtsdatum_kein_name_fehlt(pfade, conn, lehr_seiten, monkeypatch):
    monkeypatch.setattr(pdfweg, "_ohne_name", lambda v: True)
    did, _ = _vorbereitet(pfade, conn, lehr_seiten, kunde=FREMD)
    z = pdfweg.zustand(pfade, did)
    assert NAME_FEHLT not in _arten(z)
    (f,) = [f for f in z["funde"] if f["art"] == ZUGEORDNET]
    assert f["titel"] == "Dieses Labor druckt keinen Namen. Zugeordnet über das Geburtsdatum."


def test_ohne_name_namenssuche_bleibt(pfade, conn, lehr_seiten, monkeypatch):
    """`ohne_name` never switches off the name search: a visible name is still a hard hit."""
    monkeypatch.setattr(pdfweg, "_ohne_name", lambda v: True)
    did, _ = _vorbereitet(pfade, conn, lehr_seiten, vorlage=vorlage_f(lehr_seiten, patient=False))
    assert any(f["rolle"] == "Nachname" for f in _offen(pdfweg.zustand(pfade, did), SCHWAERZ_TREFFER))


def test_ohne_name_ohne_geburtsdatum_fragt_jedes_mal(pfade, conn, lehr_seiten, monkeypatch):
    monkeypatch.setattr(pdfweg, "_ohne_name", lambda v: True)
    did, _ = _vorbereitet(pfade, conn, lehr_seiten, kunde=FREMD, vorlage=_ohne_geburtsdatum(lehr_seiten))
    (f,) = _offen(pdfweg.zustand(pfade, did), NAME_FEHLT)
    assert f["stufe"] == ft.ENTSCHEIDEN and f["gewicht"] == 4 and f["regel"] == "ohne_datum"
    assert f["titel"] == "Dieses Labor druckt weder Namen noch Geburtsdatum."
    assert "jedem Bericht" in f["was_passiert"]
    pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])
    assert alle_ansehen(pfade, conn, did) == "bereit"
    # The next report of this lab asks again: confirmations never wander.
    did2, _ = bericht(pfade, conn, kunde=FREMD)
    pdfweg.vorbereiten(pfade, conn, did2)
    assert _offen(pdfweg.zustand(pfade, did2), NAME_FEHLT)


def test_ohne_geburtsdatumsfeld_name_fehlt_bleibt(pfade, conn, lehr_seiten):
    did, _ = _vorbereitet(pfade, conn, lehr_seiten, kunde=FREMD, vorlage=_ohne_geburtsdatum(lehr_seiten))
    (f,) = _offen(pdfweg.zustand(pfade, did), NAME_FEHLT)
    assert f["aktion"]["text"] == "Richtiger Kunde – Name steht nicht drin"
    assert f["aktionen_weitere"][0]["art"] == "bericht_entfernen"


def test_geburtsdatum_abweichend_ist_stopp_nur_mit_bestaetigung(pfade, conn, lehr_seiten):
    did, kd = _vorbereitet(pfade, conn, lehr_seiten, kunde=ANDERES_DATUM)
    z = pdfweg.zustand(pfade, did)
    (f,) = _offen(z, ZUORDNUNG)
    assert f["regel"] == "abweichung" and f["stufe"] == ft.STOPP and not f["hart"] and f["gewicht"] == 5
    assert f["aktion"]["art"] == "bericht_entfernen"
    assert any(a["art"] == "bestaetigen" and a["pflichtfenster"] for a in f["aktionen_weitere"])
    _keine_kundenwerte(z, kd)
    with pytest.raises(ValueError, match="Bestätige im Fenster"):
        pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])
    with pytest.raises(ValueError):
        pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"], bestaetigt=True, grund="weiss nicht")
    alle_ansehen(pfade, conn, did)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"], bestaetigt=True, grund="labor_vertippt")
    z = pdfweg.zustand(pfade, did)
    g = next(x for x in z["funde"] if x["schluessel"] == f["schluessel"])
    assert g["status"] == "bestaetigt" and g["herkunft"] == "pruefseite"
    assert z["status"] == "bereit"
    log = (v.dokument_ordner(pfade, did) / pdfweg.PROTOKOLL).read_text(encoding="utf-8")
    assert f"bestaetigt {f['schluessel']} gewicht=5 grund=labor_vertippt" in log
    assert "1980" not in log and kd.nachname not in log


def test_kein_beleg_wenn_name_und_datum_fehlen(pfade, conn, lehr_seiten):
    did, _ = _vorbereitet(pfade, conn, lehr_seiten, kunde=GANZ_FREMD)
    z = pdfweg.zustand(pfade, did)
    (f,) = _offen(z, ZUORDNUNG)
    assert f["regel"] == "kein_beleg" and f["stufe"] == ft.STOPP and f["gewicht"] == 8
    assert NAME_FEHLT not in _arten(z)  # one question, not two
    assert "keinen einzigen Beleg" in f["was_passiert"]
    with pytest.raises(ValueError):
        pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])
    pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"], bestaetigt=True, grund="kein_beleg")
    assert pdfweg.zustand(pfade, did)["risiko"]["stufe"] == "hoch"


def test_unlesbares_geburtsdatum_ohne_name_wiegt_mehr(pfade, conn, lehr_seiten):
    vorlage = replace(vorlage_f(lehr_seiten), felder=[Feld("probendatum", "Probennahme"),
                                                      Feld("geburtsdatum", "Gibt es nicht B")])
    did, _ = _vorbereitet(pfade, conn, lehr_seiten, kunde=FREMD, vorlage=vorlage)
    z = pdfweg.zustand(pfade, did)
    (f,) = _offen(z, ZUORDNUNG)
    assert f["regel"] == "kein_geburtsdatum" and f["stufe"] == ft.ENTSCHEIDEN and f["gewicht"] == 4
    assert NAME_FEHLT not in _arten(z) and "Der Name steht auch nicht drin." in f["was_passiert"]
    pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])  # one click is enough here


def test_bestaetigung_verfaellt_bei_anderen_kundendaten(pfade, conn, lehr_seiten):
    did, kd = _vorbereitet(pfade, conn, lehr_seiten, kunde=ANDERES_DATUM)
    (f,) = _offen(pdfweg.zustand(pfade, did), ZUORDNUNG)
    pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"], bestaetigt=True)
    conn.execute("UPDATE kunde SET geburtsdatum = ? WHERE kunden_id = ?", ("1980-01-02", kd.kunden_id))
    conn.commit()
    pdfweg.vorbereiten(pfade, conn, did)  # the page is opened again: new preview for the changed customer
    (g,) = _offen(pdfweg.zustand(pfade, did), ZUORDNUNG)
    assert g["schluessel"] != f["schluessel"]


# ---------------------------------------------------------------- confirmations from the wizard

def test_anlernen_bestaetigt_abweichung_nur_dieses_berichts(pfade, conn, lehr_seiten):
    did, _ = bericht(pfade, conn, kunde=ANDERES_DATUM)
    d = vorlage_f(lehr_seiten).to_dict()
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1")
    with pytest.raises(v.FreigabeGesperrt, match="Geburtsdatum"):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1")  # wrong customer? no template
    assert not (pfade.schwaerz_vorlagen / dateiname(LABOR)).exists()
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1", felder_geprueft=["geburtsdatum_abweichung"])
    z = pdfweg.zustand(pfade, did)
    (f,) = [f for f in z["funde"] if f["art"] == ZUORDNUNG]
    assert f["status"] == "bestaetigt" and f["herkunft"] == "anlernen"
    assert z["bestaetigt_beim_anlernen"] == {f["schluessel"]: "geburtsdatum_abweichung"}
    assert all(len(s) < 80 for s in z["bestaetigt_beim_anlernen"])  # keys only, no values
    assert z["risiko"]["posten"][0]["wo"] == "anlernen"
    pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1")
    assert (pfade.schwaerz_vorlagen / dateiname(LABOR)).is_file()
    # A new preview without the entry (field tapped again): the confirmation is gone.
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h2")
    z = pdfweg.zustand(pfade, did)
    assert _offen(z, ZUORDNUNG) and z["bestaetigt_beim_anlernen"] == {}
    # Next report of the same customer data: nothing confirmed.
    did2, _ = bericht(pfade, conn, kunde=ANDERES_DATUM)
    pdfweg.vorbereiten(pfade, conn, did2)
    assert _offen(pdfweg.zustand(pfade, did2), ZUORDNUNG)


def test_anlernen_nur_wenn_fund_existiert(pfade, conn, lehr_seiten):
    did, _ = bericht(pfade, conn)  # right customer: nothing to confirm
    d = vorlage_f(lehr_seiten).to_dict()
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1",
                             felder_geprueft=["geburtsdatum_abweichung", "name_schreibweise"])
    z = pdfweg.zustand(pfade, did)
    assert z["bestaetigt"] == [] and z["bestaetigt_beim_anlernen"] == {}
    with pytest.raises(ValueError):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1", felder_geprueft=["alles"])
    with pytest.raises(TypeError):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1", felder_geprueft="name_schreibweise")


def test_anlernen_name_schreibweise(pfade, conn, lehr_seiten):
    did, _ = bericht(pfade, conn, kunde=FREMD)
    d = _ohne_geburtsdatum(lehr_seiten).to_dict()
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1", felder_geprueft=["name_schreibweise"])
    z = pdfweg.zustand(pfade, did)
    (f,) = [f for f in z["funde"] if f["art"] == NAME_FEHLT]
    assert f["status"] == "bestaetigt" and f["herkunft"] == "anlernen" and f["gewicht"] == 3
    assert z["risiko"]["summe"] == 3 and z["risiko"]["stufe"] == "niedrig"


def test_anlernen_bestaetigt_keinen_harten_treffer(pfade, conn, lehr_seiten):
    did, _ = bericht(pfade, conn)
    d = vorlage_f(lehr_seiten, patient=False).to_dict()
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1",
                             felder_geprueft=["geburtsdatum_abweichung", "name_schreibweise"])
    z = pdfweg.zustand(pfade, did)
    assert _offen(z, SCHWAERZ_TREFFER) and z["bestaetigt"] == [] and z["ausnahmen"] == []


# ---------------------------------------------------------------- sample date typed by hand

def _ohne_probendatum(pfade, conn, lehr_seiten):  # noqa: F811
    vorlage = replace(vorlage_f(lehr_seiten), felder=[Feld("probendatum", "Gibt es nicht A"),
                                                      Feld("geburtsdatum", "Geburtsdatum")])
    return _vorbereitet(pfade, conn, lehr_seiten, vorlage=vorlage)


def test_probendatum_eintippen(pfade, conn, lehr_seiten):
    did, kd = _ohne_probendatum(pfade, conn, lehr_seiten)
    (f,) = _offen(pdfweg.zustand(pfade, did), PROBENDATUM)
    with pytest.raises(ValueError, match="Übernehmen"):
        pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])  # never without a date
    for falsch in ("31.02.2026", "2026-01-03", "3.1.26", "", "01.01.2999", kd.geburtsdatum.strftime("%d.%m.%Y")):
        with pytest.raises(ValueError):
            pdfweg.probendatum_eintragen(pfade, conn, did, falsch)
    assert pdfweg.zustand(pfade, did)["probendatum_eingabe"] is None
    pdfweg.probendatum_eintragen(pfade, conn, did, " 03.01.2026 ")
    z = pdfweg.zustand(pfade, did)
    assert not [f for f in z["funde"] if f["art"] == PROBENDATUM]
    assert z["probendatum_eingabe"]["datum"] == "2026-01-03"
    with pytest.raises(ValueError, match="schon gelesen"):
        pdfweg.probendatum_eintragen(pfade, conn, did, "04.01.2026")
    alle_ansehen(pfade, conn, did)
    ziel = pdfweg.freigeben(pfade, conn, did)
    assert ziel.name == f"{kd.kunden_id}_2026-01-03_01.pdf"
    assert ziel.parent == claude_ordner(pfade, kd.kunden_id) / "anonym"
    assert pdfweg.zustand(pfade, did)["risiko"]["stufe"] == "kein"  # typed = fixed, counts 0


def test_probendatum_gilt_nur_fuer_diese_lesung(pfade, conn, lehr_seiten):
    did, _ = _ohne_probendatum(pfade, conn, lehr_seiten)
    pdfweg.probendatum_eintragen(pfade, conn, did, "03.01.2026")
    pfad = v.dokument_ordner(pfade, did) / pdfweg.ZUSTAND
    z = json.loads(pfad.read_text(encoding="utf-8"))
    z["probendatum_eingabe"]["lesung_hash"] = "andere"
    pfad.write_text(json.dumps(z), encoding="utf-8")
    pdfweg.seite_angesehen(pfade, conn, did, 0)
    assert _offen(pdfweg.zustand(pfade, did), PROBENDATUM)


def test_probendatum_route(pfade, conn, lehr_seiten):
    did, _ = _ohne_probendatum(pfade, conn, lehr_seiten)
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    api = f"/api/dokumente/{did}/pdf/probendatum"
    r = client.post(api, json={"datum": "30.02.2026"})
    assert r.status_code == 400 and "TT.MM.JJJJ" in r.json()["fehler"][0]["text"]
    assert client.post(api, json={"datum": 5}).status_code == 400
    assert client.post(api, json={}).status_code == 400
    r = client.post(api, json={"datum": "03.01.2026"})
    assert r.status_code == 200
    assert not [f for f in r.json()["funde"] if f["art"] == PROBENDATUM]


# ---------------------------------------------------------------- web shape

def test_pdf_zustand_liefert_neue_felder(pfade, conn, lehr_seiten):
    did, _ = _vorbereitet(pfade, conn, lehr_seiten, kunde=ANDERES_DATUM)
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    api = f"/api/dokumente/{did}/pdf"
    z = client.get(api).json()
    (f,) = [f for f in z["funde"] if f["art"] == ZUORDNUNG]
    assert NEUE_SCHLUESSEL <= set(f) and f["regel"] == "abweichung"
    assert z["risiko"] == {"stufe": "kein", "summe": 0, "posten": [], "eingefroren": None}
    r = client.post(f"{api}/bestaetigen", json={"schluessel": f["schluessel"]})
    assert r.status_code == 400 and "Fenster" in r.json()["fehler"][0]["text"]
    r = client.post(f"{api}/bestaetigen", json={"schluessel": f["schluessel"], "bestaetigt": True, "wo": "irgendwo"})
    assert r.status_code == 400
    r = client.post(f"{api}/bestaetigen", json={"schluessel": f["schluessel"], "bestaetigt": True,
                                                "grund": "labor_vertippt", "wo": "anlernen"})
    assert r.status_code == 200
    g = next(x for x in r.json()["funde"] if x["schluessel"] == f["schluessel"])
    assert g["status"] == "bestaetigt" and g["herkunft"] == "anlernen"
    assert r.json()["risiko"]["stufe"] == "mittel" and r.json()["risiko"]["summe"] == 5


def test_lesbarkeit_fund(pfade, conn, lehr_seiten, monkeypatch):
    monkeypatch.setattr(pdfweg.sw, "endkontrolle_b", lambda bild, nr, kunde: ([], nr != 1))
    did, _ = _vorbereitet(pfade, conn, lehr_seiten)
    (f,) = _offen(pdfweg.zustand(pfade, did), LESBARKEIT)
    assert f["seite"] == 1 and f["titel"] == "Seite 2 ist kaum lesbar." and f["gewicht"] == 3
    pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])
    assert pdfweg.zustand(pfade, did)["risiko"]["stufe"] == "niedrig"
