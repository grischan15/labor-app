import json

import pytest

from labor_app import parameter
from labor_app.parameter import Eintrag, Tabelle
from labor_app.pipeline.boxes import norm


def _eintrag(**kw) -> Eintrag:
    d = dict(id="test_x", namen=("Testwert",), einheiten=("mg/dl", "mmol/l"), standard="mmol/l",
             faktoren={"mg/dl": 0.5}, plausibel=(0.1, 100.0), quelle="synthetisch")
    d.update(kw)
    return Eintrag(**d)


def _datei(pfade):
    return pfade.tresor / "parameter.json"


def test_mitgelieferte_tabelle_ist_gueltig():
    eintraege = parameter.mitgeliefert()
    assert len(eintraege) >= 35
    ids = [e.id for e in eintraege]
    assert len(ids) == len(set(ids))
    namen = [norm(n) for e in eintraege for n in set(e.namen)]
    doppelt = {n for n in namen if namen.count(n) > 1}
    assert not doppelt, doppelt
    for e in eintraege:
        andere = [o for o in eintraege if o.id != e.id]
        assert parameter.validieren(e, andere) == [], (e.id, parameter.validieren(e, andere))
        assert e.standard in e.einheiten
        assert all(f > 0 for f in e.faktoren.values())
        assert e.quelle.strip()
        assert e.eigen is False


def test_glukose_umrechnung():
    t = Tabelle(tuple(parameter.mitgeliefert()))
    g = t.finden("Glukose")
    assert g is not None and g.id == "glukose"
    zahl, einheit = t.umrechnen(g, 90, "mg/dl")
    assert round(zahl, 2) == pytest.approx(round(4.995, 2), abs=0.01)
    assert einheit == "mmol/l"
    assert t.umrechnen(g, 5.0, "mmol/l") is None  # same unit: nothing to convert
    assert t.umrechnen(g, 5.0, "ng/ml") is None  # no factor


def test_ng_ml_gleich_ug_l_bei_ferritin():
    t = Tabelle(tuple(parameter.mitgeliefert()))
    f = t.finden("Ferritin")
    assert f.standard == "µg/l"
    assert t.umrechnen(f, 100, "ng/ml") == (100.0, "µg/l")


def test_finden_ueber_norm_und_alias():
    t = Tabelle(tuple(parameter.mitgeliefert()))
    assert t.finden("Ferritin i.S.").id == "ferritin"
    assert t.finden("  FERRITIN ").id == "ferritin"
    assert t.finden("Vitamin D (25-OH)").id == "vitamin_d_25oh"
    assert t.finden("Gibt es nicht") is None
    assert t.finden("") is None


def test_mehrdeutig_ergibt_none():
    a = _eintrag(id="a", namen=("Doppelt", "Nur A"))
    b = _eintrag(id="b", namen=("doppelt",))
    t = Tabelle((a, b))
    assert t.finden("Doppelt") is None
    assert t.finden("Nur A") is a


def test_eigener_eintrag_ueberlagert_und_zuruecksetzen(pfade):
    original = parameter.laden(pfade).finden("Ferritin")
    eigen = _eintrag(id="ferritin", namen=("Ferritin", "Ferritin i.S."), einheiten=("ng/ml", "µg/l"),
                     standard="µg/l", faktoren={"ng/ml": 1.0}, plausibel=(1.0, 5000.0), quelle="eigene")
    parameter.eintrag_speichern(pfade, eigen)
    t = parameter.laden(pfade)
    f = t.finden("Ferritin")
    assert f.eigen is True and f.plausibel == (1.0, 5000.0)
    assert [e.id for e in t.eintraege].count("ferritin") == 1
    parameter.zuruecksetzen(pfade, "ferritin")
    assert parameter.laden(pfade).finden("Ferritin") == original
    # a brand-new own entry appears in the table
    parameter.eintrag_speichern(pfade, _eintrag(id="eigener_wert", namen=("Eigener Wert",)))
    assert parameter.laden(pfade).finden("Eigener Wert").eigen is True


def test_loeschmarkierung_blendet_aus(pfade):
    parameter.eintrag_loeschen(pfade, "ferritin")
    assert parameter.laden(pfade).finden("Ferritin") is None
    roh = json.loads(_datei(pfade).read_text(encoding="utf-8"))
    assert {"id": "ferritin", "geloescht": True} in roh
    parameter.zuruecksetzen(pfade, "ferritin")
    assert parameter.laden(pfade).finden("Ferritin").id == "ferritin"
    # deleting an own entry that has no shipped twin just removes it
    parameter.eintrag_speichern(pfade, _eintrag(id="nur_eigen", namen=("Nur eigen",)))
    parameter.eintrag_loeschen(pfade, "nur_eigen")
    assert parameter.laden(pfade).finden("Nur eigen") is None
    assert json.loads(_datei(pfade).read_text(encoding="utf-8")) == []
    with pytest.raises(ValueError):
        parameter.eintrag_loeschen(pfade, "gibt_es_nicht")


def test_namenskonflikt_eigener_gewinnt(pfade):
    # Saving a conflicting name is rejected ...
    with pytest.raises(ValueError) as fehler:
        parameter.eintrag_speichern(pfade, _eintrag(id="mein_eisen", namen=("Eisen",)))
    assert "Eisen" in str(fehler.value)
    assert not _datei(pfade).exists()
    # ... but if the shipped table later gains a name an own entry already has, the own entry wins
    eigen = {"id": "mein_eisen", "namen": ["Eisen", "Mein Eisen"], "einheiten": ["µg/dl"], "standard": "µg/dl",
             "faktoren": {}, "plausibel": None, "quelle": ""}
    _datei(pfade).write_text(json.dumps([eigen], ensure_ascii=False), encoding="utf-8")
    t = parameter.laden(pfade)
    assert t.finden("Eisen").id == "mein_eisen"
    shipped = next(e for e in t.eintraege if e.id == "eisen")
    assert norm("Eisen") not in {norm(n) for n in shipped.namen}
    assert t.finden("Fe").id == "eisen"


def test_kaputte_tresordatei_faellt_auf_mitgeliefert_zurueck(pfade):
    mitgeliefert = Tabelle(tuple(parameter.mitgeliefert()))
    for inhalt in ("{kaputt", '{"id": "x"}', "[1, 2]"):
        _datei(pfade).write_text(inhalt, encoding="utf-8")
        assert parameter.laden(pfade) == mitgeliefert, inhalt
    # writing over a broken file keeps the broken file aside instead of losing it
    _datei(pfade).write_text("{kaputt", encoding="utf-8")
    parameter.eintrag_speichern(pfade, _eintrag(id="neu_x", namen=("Neu X",)))
    assert parameter.laden(pfade).finden("Neu X") is not None
    assert [p for p in pfade.tresor.glob("parameter.json.kaputt*")]


def test_speichern_atomar_und_validiert(pfade):
    for kaputt in (_eintrag(id="Gross"), _eintrag(standard="g/l"), _eintrag(faktoren={"mg/dl": 0}),
                   _eintrag(faktoren={"mg/dl": -2.0}), _eintrag(namen=()), _eintrag(einheiten=()),
                   _eintrag(plausibel=(5.0, 1.0)), _eintrag(faktoren={"ng/ml": 2.0}),
                   _eintrag(einheiten=("mg/dL", "mmol/l"), faktoren={"mg/dL": 0.5})):
        with pytest.raises(ValueError):
            parameter.eintrag_speichern(pfade, kaputt)
        assert not _datei(pfade).exists()
    parameter.eintrag_speichern(pfade, _eintrag())
    assert not list(pfade.tresor.glob("parameter.json.tmp"))
    roh = json.loads(_datei(pfade).read_text(encoding="utf-8"))
    assert roh == [{"id": "test_x", "namen": ["Testwert"], "einheiten": ["mg/dl", "mmol/l"], "standard": "mmol/l",
                    "faktoren": {"mg/dl": 0.5}, "plausibel": [0.1, 100.0], "quelle": "synthetisch"}]
    # saving again replaces, never duplicates
    parameter.eintrag_speichern(pfade, _eintrag(quelle="neu"))
    roh = json.loads(_datei(pfade).read_text(encoding="utf-8"))
    assert len(roh) == 1 and roh[0]["quelle"] == "neu"
    t = parameter.laden(pfade)
    assert t.finden("Testwert").eigen is True
    assert "mg/dl" in t.bekannte_einheiten()
