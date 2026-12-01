"""Check page backend: header/footer not recognised, box label found nowhere, lines "nur hier" (synthetic `labor_f`)."""
import pytest

from labor_app.pipeline import pdfweg
from labor_app.pipeline.funde import BESCHRIFTUNG_NIRGENDS, RAND_NICHT_ERKANNT
from labor_app.pipeline.schwaerzung import Kasten, Seitenrand, speichern
from test_pdfweg import (_bild_stand, _box, _kontrolle_zaehlen, _offen, alle_ansehen, bericht, conn,  # noqa: F401
                         lehr_seiten, vorlage_f)


def _mit_raendern(lehr_seiten, raender, **mehr):
    v = vorlage_f(lehr_seiten, **mehr)
    v.raender = raender
    return v


def _zwei_sorten(lehr_seiten):
    """Kind A ("Probennummer", page 1 only) and kind B ("Fortsetzung", on no page): page 2 is not recognised."""
    p = _box(lehr_seiten[0], "Probennummer")
    return [Seitenrand("kopf", 0.1, "Probennummer", p.y0), Seitenrand("kopf", 0.03, "Fortsetzung", 0.02)]


def test_rand_nicht_erkannt_sperrt_bis_bestaetigt(pfade, conn, lehr_seiten):
    speichern(_mit_raendern(lehr_seiten, _zwei_sorten(lehr_seiten)), pfade.schwaerz_vorlagen)
    did, kd = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"
    z = pdfweg.zustand(pfade, did)
    (f,) = [f for f in _offen(z) if f["art"] == RAND_NICHT_ERKANNT]
    assert f["seite"] == 1 and not f["hart"] and f["stufe"] and f["was_passiert"] and f["warum"]
    assert f["schluessel"].startswith(f"{RAND_NICHT_ERKANNT}|1|")
    assert kd.nachname not in f["schluessel"] and kd.nachname not in f["titel"]
    arten = [f["aktion"]["art"], *(a["art"] for a in f["aktionen_weitere"])]
    assert arten == ["bestaetigen", "linie_ziehen", "ohne_vorlage"]
    # largest learned header on the unrecognised page
    kopf = [e for e in pdfweg.flaechen(pfade, did)[1] if e["art"] == "kopf"]
    assert kopf and kopf[0]["rechteck"][3] == pytest.approx(0.1)
    assert alle_ansehen(pfade, conn, did) == "pruefen"  # blocks while open
    assert pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"]) == "bereit"
    posten = pdfweg.zustand(pfade, did)["risiko"]["posten"]
    assert [p["gewicht"] for p in posten if p["art"] == RAND_NICHT_ERKANNT] == [1]


def test_beschriftung_nirgends_sperrt(pfade, conn, lehr_seiten):
    v = vorlage_f(lehr_seiten)
    v.kaesten.append(Kasten(0.1, 0.5, 0.3, 0.55, seiten="folge", anker="Fortsetzung", anker_x=0.08, anker_y=0.5,
                            optional=True))
    speichern(v, pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    (f,) = [f for f in _offen(pdfweg.zustand(pfade, did)) if f["art"] == BESCHRIFTUNG_NIRGENDS]
    assert f["kasten"] == len(v.kaesten) - 1 and f["seite"] is None and not f["hart"]
    assert "Fortsetzung" in f["titel"] and [a["art"] for a in f["aktionen_weitere"]] == ["kasten_ziehen"]
    assert alle_ansehen(pfade, conn, did) == "pruefen"
    assert pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"]) == "bereit"
    posten = pdfweg.zustand(pfade, did)["risiko"]["posten"]
    assert [p["gewicht"] for p in posten if p["art"] == BESCHRIFTUNG_NIRGENDS] == [1]


def _fester_kopf(pfade, conn, lehr_seiten):
    """Header 0.1 on every page (no label: nothing to look for); on page 2 it covers the patient line."""
    speichern(_mit_raendern(lehr_seiten, [Seitenrand("kopf", 0.1)]), pfade.schwaerz_vorlagen)
    did, kd = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"
    assert not [f for f in _offen(pdfweg.zustand(pfade, did)) if f["art"] == RAND_NICHT_ERKANNT]
    return did, kd


def test_rand_setzen_hoeher_ueber_name_braucht_bestaetigung(pfade, conn, lehr_seiten):
    did, kd = _fester_kopf(pfade, conn, lehr_seiten)
    vorher = pdfweg.zustand(pfade, did)
    with pytest.raises(ValueError) as e:
        pdfweg.rand_setzen(pfade, conn, did, 1, 0.02, None)
    assert str(e.value) == pdfweg.GESPERRT
    assert pdfweg.zustand(pfade, did)["kopf_seiten"] == {} and pdfweg.zustand(pfade, did)["bilder_hash"] == \
        vorher["bilder_hash"]
    for falsch in (1.5, -0.1, "0.2", True):
        with pytest.raises(ValueError):
            pdfweg.rand_setzen(pfade, conn, did, 1, falsch, None)
    with pytest.raises(ValueError):
        pdfweg.rand_setzen(pfade, conn, did, 5, 0.2, None)
    # lower (more black) needs no question
    pdfweg.rand_setzen(pfade, conn, did, 1, 0.12, None)
    assert pdfweg.zustand(pfade, did)["kopf_seiten"] == {"1": 0.12}
    assert pdfweg.zustand(pfade, did)["risiko"]["summe"] == 0
    pdfweg.rand_setzen(pfade, conn, did, 1, 0.02, None, bestaetigt=True)
    z = pdfweg.zustand(pfade, did)
    assert z["kopf_seiten"] == {"1": 0.02} and z["rand_geprueft"] == [1]
    kopf = [e for e in pdfweg.flaechen(pfade, did)[1] if e["art"] == "kopf"]
    assert kopf[0]["rechteck"][3] == pytest.approx(0.02)
    assert any(p["art"] == "rand_bestaetigt" and p["gewicht"] == 8 for p in z["risiko"]["posten"])
    log = (pdfweg.dokument_ordner(pfade, did) / pdfweg.PROTOKOLL).read_text(encoding="utf-8")
    assert "linie nur hier seite 1" in log and kd.nachname not in log
    # back to the template's line: black again, no risk
    pdfweg.rand_setzen(pfade, conn, did, 1, None, None)
    z = pdfweg.zustand(pfade, did)
    assert z["kopf_seiten"] == {} and z["rand_geprueft"] == [] and z["risiko"]["summe"] == 0


def test_rand_setzen_malt_nur_diese_seite(pfade, conn, lehr_seiten, monkeypatch):
    did, _ = _fester_kopf(pfade, conn, lehr_seiten)
    alle_ansehen(pfade, conn, did)
    seite1 = _bild_stand(pfade, did, 0)
    seite2 = _bild_stand(pfade, did, 1)
    gelaufen = _kontrolle_zaehlen(monkeypatch)
    assert pdfweg.rand_setzen(pfade, conn, did, 1, 0.2, 0.9) == "pruefen"
    assert gelaufen == [1]
    assert _bild_stand(pfade, did, 0) == seite1 and _bild_stand(pfade, did, 1)[1] != seite2[1]
    z = pdfweg.zustand(pfade, did)
    assert z["angesehen"] == [0] and z["kopf_seiten"] == {"1": 0.2} and z["fuss_seiten"] == {"1": 0.9}
    fuss = [e for e in pdfweg.flaechen(pfade, did)[1] if e["art"] == "fuss"]
    assert fuss and fuss[0]["rechteck"][1] == pytest.approx(0.9)
    assert not [e for e in pdfweg.flaechen(pfade, did)[0] if e["art"] == "fuss"]


def test_rand_setzen_hebt_nicht_erkannt_auf(pfade, conn, lehr_seiten):
    speichern(_mit_raendern(lehr_seiten, _zwei_sorten(lehr_seiten)), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    pdfweg.rand_setzen(pfade, conn, did, 1, 0.12, None)  # drawn "nur hier": the page counts as recognised
    assert not [f for f in pdfweg.zustand(pfade, did)["funde"] if f["art"] == RAND_NICHT_ERKANNT]
