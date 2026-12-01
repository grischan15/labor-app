"""Risk value of the PDF path: weights, thresholds, computed from confirmations, frozen at the release, release
gate at "hoch" (synthetic `labor_f` only)."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_HOSTS
from labor_app.kunden import claude_ordner
from labor_app.pipeline import pdfweg, risiko
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.funde import (BEFUNDDATUM, BESCHRIFTUNG_FEHLT, LESBARKEIT, NAME_FEHLT, PROBENDATUM,
                                      SCHWAERZ_TREFFER, ZUORDNUNG)
from labor_app.pipeline.schwaerzung import speichern
from labor_app.web.app import create_app
from test_pdf_flaechen import ARZT, PATIENT, _mit_verdacht, _verdacht_schluessel
from test_pdfweg import WAHR, alle_ansehen, bericht, conn, lehr_seiten, vorlage_f  # noqa: F401 (fixtures)

ANDERES_DATUM = {**WAHR["labor_f"]["kunde"], "geburtsdatum": "1980-01-01"}


def _p(gewicht: int, art: str = "x") -> dict:
    return {"art": art, "gewicht": gewicht}


# ---------------------------------------------------------------- table and thresholds

def test_tabelle_vollstaendig():
    for art in (SCHWAERZ_TREFFER, pdfweg.SCHLUSSPRUEFUNG, "aus_bestaetigt", LESBARKEIT, BESCHRIFTUNG_FEHLT,
                pdfweg.CODE_VERDACHT, NAME_FEHLT, BEFUNDDATUM, PROBENDATUM, "name_schreibweise"):
        assert art in risiko.RISIKO_GEWICHT
    for regel in ("abweichung", "kein_beleg", "unlesbar", "kein_geburtsdatum", "ohne_namensbeleg"):
        assert f"{ZUORDNUNG}|{regel}" in risiko.RISIKO_GEWICHT
    assert risiko.gewicht(SCHWAERZ_TREFFER) == 8 and risiko.gewicht(ZUORDNUNG, "abweichung") == 5
    assert risiko.gewicht(NAME_FEHLT, "ohne_datum") == 4 and risiko.gewicht(NAME_FEHLT) == 1
    assert risiko.gewicht("unbekannt") == 8  # fail closed


@pytest.mark.parametrize("gewichte, stufe", [
    ([], "kein"), ([0, 0], "kein"), ([1], "niedrig"), ([3], "niedrig"), ([1, 2], "niedrig"), ([2, 2], "mittel"),
    ([4], "mittel"), ([5, 2], "mittel"), ([5, 3], "hoch"), ([8], "hoch"), ([1] * 8, "hoch"), ([3, 3, 1], "mittel"),
])
def test_schwellen(gewichte, stufe):
    wert = risiko.berechnen([_p(g) for g in gewichte])
    assert wert["stufe"] == stufe and wert["summe"] == sum(gewichte)
    assert all(p["gewicht"] > 0 for p in wert["posten"])


def test_einzelner_schwerer_posten_immer_hoch():
    assert risiko.stufe(1, [{"gewicht": risiko.HOCH_EINZELN}]) == "hoch"  # even if the sum were lower


# ---------------------------------------------------------------- computed from confirmations

def _bereit(pfade, conn, lehr_seiten, kunde=None, patient=True):  # noqa: F811
    speichern(vorlage_f(lehr_seiten, patient=patient), pfade.schwaerz_vorlagen)
    did, kd = bericht(pfade, conn, kunde=kunde)
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"
    return did, kd


def _kundenfrei(pfade, did, kd) -> None:
    z = pdfweg.zustand(pfade, did)
    log = (v.dokument_ordner(pfade, did) / pdfweg.PROTOKOLL).read_text(encoding="utf-8")
    g = kd.geburtsdatum
    for text in (json.dumps(z["risiko"], ensure_ascii=False), log):
        for wert in (kd.vorname, kd.nachname, g.strftime("%d.%m.%Y"), g.isoformat(), "1979", "1980"):
            assert wert not in text


def test_harter_treffer_macht_hoch_und_freigabe_braucht_bestaetigung(pfade, conn, lehr_seiten):
    did, kd = _bereit(pfade, conn, lehr_seiten, patient=False)
    assert pdfweg.zustand(pfade, did)["risiko"] == {"stufe": "kein", "summe": 0, "posten": []}
    harte = [f for f in pdfweg.zustand(pfade, did)["funde"] if f["hart"] and f["status"] == "offen"]
    assert harte
    for f in harte:
        pdfweg.ausnahme_setzen(pfade, conn, did, f["schluessel"], bestaetigt=True)
    z = pdfweg.zustand(pfade, did)
    assert z["risiko"]["stufe"] == "hoch" and z["risiko"]["summe"] == 8 * len(harte)
    p = z["risiko"]["posten"][0]
    assert set(p) == {"art", "regel", "titel", "gewicht", "seite", "schluessel", "wo", "wann"}
    assert p["art"] == SCHWAERZ_TREFFER and p["gewicht"] == 8 and p["wo"] == "pruefseite" and p["wann"]
    alle_ansehen(pfade, conn, did)
    assert pdfweg.zustand(pfade, did)["status"] == "bereit"  # risk never blocks the state
    with pytest.raises(pdfweg.RisikoBestaetigen) as e:
        pdfweg.freigeben(pfade, conn, did)
    assert e.value.risiko["stufe"] == "hoch"
    anonym = claude_ordner(pfade, kd.kunden_id) / "anonym"
    assert not anonym.exists() or not list(anonym.iterdir())  # nothing written
    ziel = pdfweg.freigeben(pfade, conn, did, bestaetigt_risiko=True)
    assert ziel.is_file()
    z = pdfweg.zustand(pfade, did)
    assert z["risiko"]["stufe"] == "hoch" and z["risiko"]["eingefroren"]
    log = (v.dokument_ordner(pfade, did) / pdfweg.PROTOKOLL).read_text(encoding="utf-8")
    assert f"freigegeben {ziel.name} risiko=hoch summe={8 * len(harte)}" in log
    assert f"ausnahme {harte[0]['schluessel']} gewicht=8" in log
    _kundenfrei(pfade, did, kd)


def test_eingefroren_bis_zum_zurueckziehen(pfade, conn, lehr_seiten):
    did, kd = _bereit(pfade, conn, lehr_seiten, kunde=ANDERES_DATUM)
    (f,) = [f for f in pdfweg.zustand(pfade, did)["funde"] if f["art"] == ZUORDNUNG]
    pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"], bestaetigt=True)
    alle_ansehen(pfade, conn, did)
    pdfweg.freigeben(pfade, conn, did)  # "mittel" never needs the risk window
    eingefroren = pdfweg.zustand(pfade, did)["risiko"]
    assert eingefroren["stufe"] == "mittel" and eingefroren["eingefroren"]
    # The stored confirmations change, the frozen value does not (no recompute after the release).
    pfad = v.dokument_ordner(pfade, did) / pdfweg.ZUSTAND
    z = json.loads(pfad.read_text(encoding="utf-8"))
    z["bestaetigt"] = []
    pfad.write_text(json.dumps(z), encoding="utf-8")
    pdfweg._neu_pruefen(pfade, conn, did)
    assert pdfweg.zustand(pfade, did)["risiko"] == eingefroren
    pdfweg.freigabe_zurueckziehen(pfade, conn, did)
    wert = pdfweg.zustand(pfade, did)["risiko"]
    assert "eingefroren" not in wert and wert["stufe"] == "kein"  # recomputed: the confirmation is gone
    _kundenfrei(pfade, did, kd)


def test_behoben_zaehlt_nicht(pfade, conn, lehr_seiten):
    did, _ = _bereit(pfade, conn, lehr_seiten, patient=False)
    z = pdfweg.zustand(pfade, did)
    (geburt, *_) = [f for f in z["funde"] if f["rolle"] == "Geburtsdatum" and f["schluessel"].startswith("lesung|")]
    pdfweg.ausnahme_setzen(pfade, conn, did, geburt["schluessel"], bestaetigt=True)
    assert pdfweg.zustand(pfade, did)["risiko"]["stufe"] == "hoch"
    # A box over the spot fixes it: the hit and with it the risk item are gone.
    x0, y0, x1, y1 = geburt["bbox"]
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 0, "x0": x0 - 0.01, "y0": y0 - 0.005, "x1": x1 + 0.01,
                                                 "y1": y1 + 0.005})
    posten = pdfweg.zustand(pfade, did)["risiko"]["posten"]
    assert not any(p["schluessel"] == geburt["schluessel"] for p in posten)


def test_code_schwaerzen_zaehlt_nicht_kein_code_schon(pfade, conn, lehr_seiten, monkeypatch):
    _mit_verdacht(monkeypatch)
    did, _ = _bereit(pfade, conn, lehr_seiten)
    pdfweg.code_antwort_setzen(pfade, conn, did, _verdacht_schluessel(pfade, did, 0), "schwaerzen")
    assert pdfweg.zustand(pfade, did)["risiko"]["summe"] == 0
    pdfweg.code_antwort_setzen(pfade, conn, did, _verdacht_schluessel(pfade, did, 1), "kein_code", wo="anlernen")
    wert = pdfweg.zustand(pfade, did)["risiko"]
    assert wert["summe"] == 2 and wert["stufe"] == "niedrig"
    assert wert["posten"][0]["art"] == pdfweg.CODE_VERDACHT and wert["posten"][0]["wo"] == "anlernen"


def test_gesperrte_flaeche_aus_zaehlt_8_und_an_wieder_0(pfade, conn, lehr_seiten):
    did, kd = _bereit(pfade, conn, lehr_seiten)
    pdfweg.flaeche_schalten(pfade, conn, did, ARZT)  # not locked: no risk (nothing confirmed)
    assert pdfweg.zustand(pfade, did)["risiko"]["summe"] == 0
    pdfweg.flaeche_schalten(pfade, conn, did, PATIENT, bestaetigt=True)
    wert = pdfweg.zustand(pfade, did)["risiko"]
    assert wert["stufe"] == "hoch"
    assert any(p["art"] == "aus_bestaetigt" and p["schluessel"] == PATIENT and p["gewicht"] == 8
               for p in wert["posten"])
    pdfweg.flaeche_schalten(pfade, conn, did, PATIENT)  # black again
    assert not any(p["art"] == "aus_bestaetigt" for p in pdfweg.zustand(pfade, did)["risiko"]["posten"])
    _kundenfrei(pfade, did, kd)


# ---------------------------------------------------------------- web

def test_freigabe_route_409_bei_hoch(pfade, conn, lehr_seiten):
    did, _ = _bereit(pfade, conn, lehr_seiten, patient=False)
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    api = f"/api/dokumente/{did}/pdf"
    for f in [f for f in client.get(api).json()["funde"] if f["hart"]]:
        assert client.post(f"{api}/ausnahme", json={"schluessel": f["schluessel"], "bestaetigt": True}).status_code == 200
    for s in client.get(api).json()["seiten"]:
        client.post(f"{api}/angesehen", json={"seite": s["nr"]})
    z = client.get(api).json()
    assert z["status"] == "bereit" and z["risiko"]["stufe"] == "hoch"
    assert set(z["risiko"]["posten"][0]) == {"art", "titel", "gewicht", "seite", "schluessel", "wo"}
    r = client.post(f"{api}/freigeben")
    assert r.status_code == 409 and r.json()["risiko"]["stufe"] == "hoch" and r.json()["risiko"]["posten"]
    assert "Risiko hoch" in r.json()["fehler"] and r.json()["zustand"]["status"] == "bereit"
    assert client.post(f"{api}/freigeben", json={"bestaetigt_risiko": "ja"}).status_code == 400
    assert client.post(f"{api}/freigeben", json={"bestaetigt_risiko": False}).status_code == 409
    r = client.post(f"{api}/freigeben", json={"bestaetigt_risiko": True})
    assert r.status_code == 200 and r.json()["datei"].endswith(".pdf")
    z = client.get(api).json()
    assert z["status"] == "freigegeben" and z["risiko"]["eingefroren"]


def test_kein_neuer_ausgabekanal(pfade, conn, lehr_seiten):
    """Decision 6: the note "Zuordnung von Hand bestätigt" stays local; only the PDF goes to Claude."""
    did, kd = _bereit(pfade, conn, lehr_seiten, kunde=ANDERES_DATUM)
    (f,) = [f for f in pdfweg.zustand(pfade, did)["funde"] if f["art"] == ZUORDNUNG]
    pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"], bestaetigt=True, grund="labor_vertippt")
    alle_ansehen(pfade, conn, did)
    ziel = pdfweg.freigeben(pfade, conn, did)
    assert [p.name for p in ziel.parent.iterdir()] == [ziel.name]
