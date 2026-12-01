"""Mode "Ohne Vorlage" and the choice among several templates (synthetic `labor_f` only)."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import SYNTH_DIR, TEST_HOSTS
from labor_app import kundenkreis
from labor_app.pipeline import pdfweg
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.funde import PROBENDATUM, SCHWAERZ_TREFFER
from labor_app.pipeline.schwaerzung import speichern
from labor_app.web.app import create_app
from test_pdfweg import (BERICHT_K, LABOR, WAHR, _box, _offen, alle_ansehen, bericht, conn,  # noqa: F401
                         lehr_seiten, vorlage_f)
from test_pdfweg_web import api_von, importieren


def _ordner_stand(pfade) -> dict:
    ordner = pfade.schwaerz_vorlagen
    if not ordner.exists():
        return {}
    return {str(p.relative_to(ordner)): p.read_bytes() for p in sorted(ordner.rglob("*")) if p.is_file()}


def _punkt(seite, box) -> dict:
    return {"seite": seite, "x": (box.x0 + box.x1) / 2, "y": (box.y0 + box.y1) / 2}


def _einzel(lehr_seiten, kaesten=None, probendatum=False) -> dict:
    """What the wizard "Ohne Vorlage" sends (format of `schwaerz_assistent.einzel_aus_einteilung`)."""
    p0 = lehr_seiten[0]
    felder = {"name": _punkt(0, _box(p0, "Greta")), "geburtsdatum": _punkt(0, _box(p0, "14.03"))}
    felder["probendatum"] = _punkt(0, _box(p0, "09.10")) if probendatum else False
    return {"kopf_seiten": [0.0, 0.0], "fuss_seiten": [1.0, 1.0], "kaesten": kaesten or [], "felder_punkte": felder,
            "freigaben": []}


PATIENT_KAESTEN = [{"seite": 0, "x0": 0.05, "y0": 0.11, "x1": 0.7, "y1": 0.155},
                   {"seite": 1, "x0": 0.0, "y0": 0.06, "x1": 1.0, "y1": 0.09}]


def test_ohne_vorlage_schreibt_keine_vorlage(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    vorher = _ordner_stand(pfade)
    assert vorher
    pdfweg.ohne_vorlage_starten(pfade, conn, did, uebernehmen=True)
    pdfweg.einzel_einlernen(pfade, conn, did, _einzel(lehr_seiten, PATIENT_KAESTEN, probendatum=True))
    pdfweg.kasten_hinzufuegen(pfade, conn, did, BERICHT_K)
    pdfweg.rand_setzen(pfade, conn, did, 1, 0.2, None)
    with pytest.raises(ValueError):
        pdfweg.vorlage_kasten_uebernehmen(pfade, conn, did, {**BERICHT_K, "seiten": "folge"})
    for speichern_ja in (False, True):
        with pytest.raises(ValueError):
            pdfweg.vorlage_einlernen(pfade, conn, did, vorlage_f(lehr_seiten).to_dict(), speichern_ja, "h1")
    with pytest.raises(ValueError):
        pdfweg.vorlage_waehlen(pfade, conn, did, LABOR)
    alle_ansehen(pfade, conn, did)
    pdfweg.freigeben(pfade, conn, did, bestaetigt_risiko=True)
    assert _ordner_stand(pfade) == vorher
    assert pdfweg.zustand(pfade, did)["status"] == "freigegeben"


def test_ohne_vorlage_vorbereiten_laesst_in_ruhe(pfade, conn, lehr_seiten):
    did, _ = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "vorlage_fehlt"
    pdfweg.ohne_vorlage_starten(pfade, conn, did, uebernehmen=False)
    status = pdfweg.einzel_einlernen(pfade, conn, did, _einzel(lehr_seiten, PATIENT_KAESTEN))
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)  # a fitting template appears later
    pfad = v.dokument_ordner(pfade, did) / pdfweg.ZUSTAND
    vorher = pfad.read_bytes()
    bilder = [p.read_bytes() for p in pdfweg._bild_pfade(pfade, did, 2)]
    assert pdfweg.vorbereiten(pfade, conn, did) == status
    assert pfad.read_bytes() == vorher
    assert [p.read_bytes() for p in pdfweg._bild_pfade(pfade, did, 2)] == bilder


def test_ohne_vorlage_freigabe_braucht_alles(pfade, conn, lehr_seiten):
    did, kd = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    pdfweg.ohne_vorlage_starten(pfade, conn, did, uebernehmen=False)
    z = pdfweg.zustand(pfade, did)
    assert z["ohne_vorlage"] and z["vorlage"]["name"] == "" and z["vorlage"]["signatur"] == []
    # nothing black yet: the name search finds the customer -> hard, blocks
    pdfweg.einzel_einlernen(pfade, conn, did, _einzel(lehr_seiten))
    z = pdfweg.zustand(pfade, did)
    assert any(f["art"] == SCHWAERZ_TREFFER for f in _offen(z, hart=True))
    alle_ansehen(pfade, conn, did)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    # boxes over name and birth date: no hard hit any more, but the sample date is missing
    assert pdfweg.einzel_einlernen(pfade, conn, did, _einzel(lehr_seiten, PATIENT_KAESTEN)) == "pruefen"
    z = pdfweg.zustand(pfade, did)
    assert not _offen(z, hart=True) and [f["art"] for f in _offen(z)] == [PROBENDATUM]
    assert z["angesehen"] == []  # repainted: look again
    alle_ansehen(pfade, conn, did)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    assert pdfweg.probendatum_eintragen(pfade, conn, did, "09.10.2026") == "bereit"
    # pages not looked at block as well
    pdfweg.rand_setzen(pfade, conn, did, 1, 0.03, None)
    assert pdfweg.zustand(pfade, did)["status"] == "pruefen"
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    alle_ansehen(pfade, conn, did)
    ziel = pdfweg.freigeben(pfade, conn, did)
    assert ziel.is_file() and ziel.name == f"{kd.kunden_id}_2026-10-09_01.pdf"


def test_ohne_vorlage_tippt_probendatum(pfade, conn, lehr_seiten):
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    pdfweg.ohne_vorlage_starten(pfade, conn, did, uebernehmen=False)
    pdfweg.einzel_einlernen(pfade, conn, did, _einzel(lehr_seiten, PATIENT_KAESTEN, probendatum=True))
    z = pdfweg.zustand(pfade, did)
    assert z["kontrolle"]["felder"]["probendatum"] == "09.10.2026" and _offen(z) == []
    with pytest.raises(ValueError):
        pdfweg.einzel_einlernen(pfade, conn, did, {**_einzel(lehr_seiten), "kopf_seiten": [0.1]})  # one page short
    with pytest.raises(ValueError):
        pdfweg.einzel_einlernen(pfade, conn, did, {**_einzel(lehr_seiten), "felder_punkte": {"labor": False}})


def test_ohne_vorlage_uebernimmt_flaechen(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    alle_ansehen(pfade, conn, did)
    bilder = pdfweg._bild_hashes(pdfweg._bild_pfade(pfade, did, 2))
    vorher = pdfweg.flaechen(pfade, did)
    assert pdfweg.ohne_vorlage_starten(pfade, conn, did, uebernehmen=True) == "pruefen"
    z = pdfweg.zustand(pfade, did)
    assert z["ohne_vorlage"] and z["vorlage"]["name"] == "" and z["angesehen"] == []
    assert z["kopf_seiten"] == {"0": 0.0, "1": 0.0} and z["fuss_seiten"] == {"0": 1.0, "1": 1.0}
    assert [k["nur_seite"] for k in z["extra"]] == [0, 0, 1]  # patient + physician on page 1, header box page 2
    assert pdfweg._bild_hashes(pdfweg._bild_pfade(pfade, did, 2)) == bilder  # exactly as black as before
    assert [[e["rechteck"] for e in s] for s in pdfweg.flaechen(pfade, did)] == \
        [[e["rechteck"] for e in s] for s in vorher]
    assert _offen(z) == []  # the date fields were taken over as well


def test_mit_vorlage_zurueck_verwirft(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    pdfweg.ohne_vorlage_starten(pfade, conn, did, uebernehmen=True)
    pdfweg.rand_setzen(pfade, conn, did, 1, 0.2, None)
    alle_ansehen(pfade, conn, did)
    extra = pdfweg.zustand(pfade, did)["extra"]
    pdfweg.ohne_vorlage_starten(pfade, conn, did, uebernehmen=True)  # already without: nothing taken over twice
    assert pdfweg.zustand(pfade, did)["extra"] == extra
    assert pdfweg.mit_vorlage_zurueck(pfade, conn, did) == "pruefen"
    with pytest.raises(ValueError):
        pdfweg.mit_vorlage_zurueck(pfade, conn, did)
    z = pdfweg.zustand(pfade, did)
    assert not z["ohne_vorlage"] and z["extra"] == [] and z["kopf_seiten"] == {} and z["fuss_seiten"] == {}
    assert z["angesehen"] == [] and z["bestaetigt"] == [] and z["felder_punkte"] == {}
    assert z["vorlage"]["name"] == LABOR and z["status"] == "pruefen"


def test_ohne_vorlage_nie_beim_muster(pfade, conn, lehr_seiten):
    k = WAHR["labor_f"]["kunde"]
    m = kundenkreis.muster_anlegen(conn, k["vorname"], k["nachname"], date.fromisoformat(k["geburtsdatum"]))
    did = v.importieren(pfade, conn, m.kunden_id, (SYNTH_DIR / "labor_f.pdf").read_bytes())
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    pdfweg.vorbereiten(pfade, conn, did)
    for uebernehmen in (True, False):
        with pytest.raises(v.FreigabeGesperrt) as e:
            pdfweg.ohne_vorlage_starten(pfade, conn, did, uebernehmen)
        assert str(e.value) == kundenkreis.MUSTER_GESPERRT
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.einzel_einlernen(pfade, conn, did, _einzel(lehr_seiten))
    assert not pdfweg.zustand(pfade, did)["ohne_vorlage"]


def test_vorlage_waehlen_bei_mehrdeutig(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten, name="Ampel A"), pfade.schwaerz_vorlagen)
    speichern(vorlage_f(lehr_seiten, name="Ampel B"), pfade.schwaerz_vorlagen)
    speichern(vorlage_f(lehr_seiten, name="Fremd", signatur=["Ganz anderes Fiktivlabor"]), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "vorlage_mehrdeutig"
    assert sorted(x.name for x in pdfweg.passende_vorlagen(pfade, did)) == ["Ampel A", "Ampel B"]
    for falsch in ("Fremd", "Gibt es nicht", 3):
        with pytest.raises(ValueError):
            pdfweg.vorlage_waehlen(pfade, conn, did, falsch)
    assert pdfweg.vorlage_waehlen(pfade, conn, did, "Ampel B") == "pruefen"
    z = pdfweg.zustand(pfade, did)
    assert z["vorlage"]["name"] == "Ampel B" and z["vorlage_gewaehlt"]
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"  # the choice stays
    assert pdfweg.zustand(pfade, did)["vorlage"]["name"] == "Ampel B"
    # saving a box into the chosen template is not blocked by `_eindeutig` (two templates still fit)
    erg = pdfweg.vorlage_kasten_uebernehmen(pfade, conn, did, {**BERICHT_K, "seiten": "folge"})
    assert erg["neu_ansehen"] == [1]


def test_vorlage_waehlen_nur_bei_mehrdeutig(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    with pytest.raises(ValueError):
        pdfweg.vorlage_waehlen(pfade, conn, did, LABOR)


# ---------------------------------------------------------------- web

@pytest.fixture
def client(pfade):
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def test_pdf_start_redirects(client, pfade, lehr_seiten):
    doc = importieren(client)
    r = client.post(f"{doc}/pdf/start", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"{doc}?pdf=keine_vorlage"
    speichern(vorlage_f(lehr_seiten, name="Ampel A"), pfade.schwaerz_vorlagen)
    speichern(vorlage_f(lehr_seiten, name="Ampel B"), pfade.schwaerz_vorlagen)
    r = client.post(f"{doc}/pdf/start", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"{doc}?pdf=mehrere"
    api = f"{api_von(doc)}/pdf"
    z = client.get(api).json()
    # the extra keys only appear when they carry something
    assert z["passende_vorlagen"] == ["Ampel A", "Ampel B"] and "ohne_vorlage" not in z and "rand_hier" not in z
    assert client.post(f"{api}/vorlage-waehlen", json={"name": "Fremd"}).status_code == 400
    z = client.post(f"{api}/vorlage-waehlen", json={"name": "Ampel A"}).json()
    assert z["status"] == "pruefen" and z["vorlage"] == "Ampel A"
    r = client.post(f"{doc}/pdf/start", follow_redirects=False)
    assert r.headers["location"] == f"{doc}/pdf"  # the choice stays
    assert client.post(f"{api}/rand", json={"seite": 1, "kopf": "hoch"}).status_code == 400
    z = client.post(f"{api}/rand", json={"seite": 1, "kopf": 0.15, "fuss": None}).json()
    assert z["rand_hier"] == {"1": {"kopf": 0.15, "fuss": None}}
    r = client.post(f"{api}/rand", json={"seite": 1, "kopf": 0.0, "fuss": None})  # uncovers the name again
    assert r.status_code == 400 and r.json()["fehler"][0]["text"] == pdfweg.GESPERRT
    assert client.post(f"{api}/ohne-vorlage", json={"uebernehmen": "ja"}).status_code == 400
    z = client.post(f"{api}/ohne-vorlage", json={"uebernehmen": True}).json()
    assert z["ohne_vorlage"] is True and z["vorlage"] == ""
    assert client.post(f"{doc}/pdf/start", follow_redirects=False).headers["location"] == f"{doc}/pdf"
    z = client.post(f"{api}/mit-vorlage").json()
    assert not z.get("ohne_vorlage") and z["status"] == "vorlage_mehrdeutig" and z["extra"] == []
    assert z["passende_vorlagen"] == ["Ampel A", "Ampel B"]


def test_vorlage_wechsel_verwirft_bestaetigungen(pfade, conn, lehr_seiten):
    """Confirmations belong to what the previous template showed: another template asks for them again."""
    speichern(vorlage_f(lehr_seiten, name="Ampel A"), pfade.schwaerz_vorlagen)
    speichern(vorlage_f(lehr_seiten, patient=False, name="Ampel B"), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "vorlage_mehrdeutig"
    pdfweg.vorlage_waehlen(pfade, conn, did, "Ampel A")
    z = pdfweg.zustand(pfade, did)
    z.update(bestaetigt=["x|1"], bestaetigungen={"x|1": {"wo": "pruefseite", "wann": "2026-11-21T10:00:00"}},
             rand_geprueft=[1])
    pdfweg._speichern(pfade, did, z)
    pdfweg.vorlage_waehlen(pfade, conn, did, "Ampel A")  # same template again: nothing is lost
    assert pdfweg.zustand(pfade, did)["bestaetigt"] == ["x|1"]
    pdfweg.vorlage_waehlen(pfade, conn, did, "Ampel B")
    z = pdfweg.zustand(pfade, did)
    assert z["bestaetigt"] == [] and z["bestaetigungen"] == {} and z["rand_geprueft"] == []


def test_ohne_vorlage_behaelt_alten_berichtskasten_ohne_seite(client, pfade):
    doc = importieren(client)
    did = doc.rsplit("/", 1)[1]
    z = pdfweg.zustand(pfade, did)
    z.update(ohne_vorlage=True, extra=[{"x0": 0.1, "y0": 0.4, "x1": 0.5, "y1": 0.45, "seiten": "folge"},
                                       {"x0": 0.2, "y0": 0.2, "x1": 0.3, "y1": 0.25, "nur_seite": 0, "seiten": "erste"}])
    pdfweg._speichern(pfade, did, z)
    kaesten = client.get(f"{api_von(doc)}/schwaerz-assistent").json()["einteilung"]["kaesten"]
    seiten = sorted(k["seite"] for k in kaesten)
    assert seiten == [0, 1]  # the old box ("folge") lands on page 2 of 2, the page box stays on page 1
    assert all(k["nur_hier"] for k in kaesten)


def test_anlernen_vorschau_speichert_eigene_linien(pfade, conn, lehr_seiten):
    """The wizard preview stores the lines the template would not give this report as the report's own lines, so
    the check page and the release use exactly what was set in step 1."""
    v = vorlage_f(lehr_seiten)
    did, _ = bericht(pfade, conn)
    pdfweg.vorlage_einlernen(pfade, conn, did, v.to_dict(), False, "h1", linien={"kopf": {"1": 0.05}, "fuss": {}})
    z = pdfweg.zustand(pfade, did)
    assert z["kopf_seiten"] == {"1": 0.05} and z["fuss_seiten"] == {}
    for kaputt in ({"kopf": {"x": 0.1}, "fuss": {}}, {"kopf": {"1": 2.0}, "fuss": {}}, {"kopf": []}):
        with pytest.raises(ValueError):
            pdfweg.vorlage_einlernen(pfade, conn, did, v.to_dict(), False, "h2", linien=kaputt)
