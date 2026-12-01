from labor_app.pipeline import pruefpunkte as pp
from labor_app.pipeline import pruefpunkt_text as pt
from labor_app.pipeline.funde import EINHEIT, Fund
from labor_app.pipeline.pruefung import name_unvollstaendig

from test_pruefung import erg


def test_abgeschnittener_name_wird_gemeldet():
    z = [erg(parameter="utrophile Gr., unreif")]
    funde = name_unvollstaendig(z, ["Neutrophile Gr., unreif"])
    assert len(funde) == 1
    f = funde[0]
    assert f.rolle == "parameter" and f.zeile == 0 and not f.hart
    assert f.vorschlag == "Neutrophile Gr., unreif"
    assert "Neutrophile Gr., unreif" in pt.satz(f)


def test_praefix_aus_eigenem_bericht():
    z = [erg(parameter="utrophile Gr., unreif"), erg(parameter="neutrophile Gr., unreif absolut")]
    funde = name_unvollstaendig(z, [])
    assert [f.vorschlag for f in funde] == ["neutrophile Gr., unreif"]
    assert funde[0].zeile == 0


def test_kurzer_name_kein_alarm():
    assert name_unvollstaendig([erg(parameter="isen")], ["Eisen"]) == []
    assert name_unvollstaendig([erg(parameter="ysin")], ["Lysin"]) == []


def test_bekannter_name_kein_alarm():
    z = [erg(parameter="Neutrophile Gr., unreif")]
    assert name_unvollstaendig(z, ["Neutrophile Gr., unreif", "Gr., unreif"]) == []


def test_mehr_als_drei_zeichen_fehlen_kein_alarm():
    z = [erg(parameter="phile Gr., unreif")]
    assert name_unvollstaendig(z, ["Neutrophile Gr., unreif"]) == []


def test_regel_akzeptierbar():
    f = name_unvollstaendig([erg(parameter="utrophile Gr., unreif")], ["Neutrophile Gr., unreif"])[0]
    assert pp.REGEL_MUSTER.fullmatch(f.regel)
    assert f.regel.startswith(pp.NAME_UNVOLLSTAENDIG + "|")
    assert pp.akzeptierbar(f)
    assert pt.satz(f) != pt.GENERISCH
    assert [k["aktion"] for k in pt.knoepfe(f)][0] == "akzeptieren"


def test_knopf_kein_messwert():
    weich = Fund(EINHEIT, "m", zeile=0, rolle="einheit")
    assert {"aktion": "kein_messwert", "text": "Ist kein Messwert"} in pt.knoepfe(weich)
    hart = Fund(EINHEIT, "m", zeile=0, rolle="einheit", hart=True)
    assert "kein_messwert" not in [k["aktion"] for k in pt.knoepfe(hart)]
    ohne_zeile = Fund(EINHEIT, "m", rolle="einheit")
    assert "kein_messwert" not in [k["aktion"] for k in pt.knoepfe(ohne_zeile)]
    andere_rolle = Fund(EINHEIT, "m", zeile=0, rolle="vorwert")
    assert "kein_messwert" not in [k["aktion"] for k in pt.knoepfe(andere_rolle)]
