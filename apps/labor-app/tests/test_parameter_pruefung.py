from labor_app import parameter as par
from labor_app.pipeline import pruefpunkte as pp
from labor_app.pipeline import pruefpunkt_text as pt
from labor_app.pipeline.funde import EINHEIT, PLAUSIBEL, REFERENZ
from labor_app.pipeline.pruefung import plausibilitaet, referenz_funde
from labor_app.pipeline.vorlage import Vorlage

from test_pruefung import erg

TABELLE = par.Tabelle(tuple(par.mitgeliefert()))


def _vorlage(**kw) -> Vorlage:
    return Vorlage(name="T", labor="L", signatur=["Laborbericht"], bereiche=[], **kw)


def _arten(funde):
    return [f.art for f in funde]


def test_tabellen_einheit_gilt_als_bekannt():
    z = [erg(parameter="Ferritin", wert="48", einheit="ng/ml")]
    z_cmp = [erg(parameter="Ferritin", wert="48", einheit="zzz")]
    assert plausibilitaet(z, tabelle=TABELLE) == []
    assert _arten(plausibilitaet(z_cmp, tabelle=TABELLE))  # unknown unit still found
    eigene = par.Tabelle((par.Eintrag(id="x", namen=("Xyz",), einheiten=("qq/dl",), standard="qq/dl"),))
    z2 = [erg(parameter="Xyz", wert="5", einheit="qq/dl")]
    assert _arten(plausibilitaet(z2)) == [EINHEIT]  # without the table the unit is unknown
    assert plausibilitaet(z2, tabelle=eigene) == []


def test_vorschlag_gedaechtnis_vor_tabelle():
    z = [erg(parameter="Ferritin", wert="48", einheit="")]
    v = _vorlage(einheiten={"Ferritin": "ng/ml"})
    funde = plausibilitaet(z, v, tabelle=TABELLE)
    assert [f.vorschlag for f in funde] == ["ng/ml"]


def test_vorschlag_nur_bei_eindeutiger_tabelleneinheit():
    eins = [erg(parameter="MCV", wert="88", einheit="")]
    assert [f.vorschlag for f in plausibilitaet(eins, tabelle=TABELLE)] == ["fl"]
    mehrere = [erg(parameter="Ferritin", wert="48", einheit="")]
    assert [f.vorschlag for f in plausibilitaet(mehrere, tabelle=TABELLE)] == [None]


def test_einheit_ungewoehnlich_weich_und_akzeptierbar():
    z = [erg(parameter="MCV", wert="88", einheit="g/dl")]
    funde = [f for f in plausibilitaet(z, tabelle=TABELLE) if f.regel]
    assert len(funde) == 1
    f = funde[0]
    assert f.art == EINHEIT and not f.hart and f.status == "offen"
    assert f.regel == "einheit|ungewoehnlich|mcv|g/dl"
    assert pp.REGEL_MUSTER.fullmatch(f.regel)
    assert pp.akzeptierbar(f)
    assert [k["aktion"] for k in pt.knoepfe(f)][:2] == ["akzeptieren", "bestaetigen"]
    assert "ungewöhnlich" in pt.satz(f)
    pp.akzeptierte_anwenden([f], z, [f.regel])
    assert f.status == "bestaetigt"


def test_regel_mit_zifferndem_parameter_id():
    z = [erg(parameter="Vitamin D (25-OH)", wert="30", einheit="mg/dl")]
    f = [f for f in plausibilitaet(z, tabelle=TABELLE) if f.regel][0]
    assert f.regel == "einheit|ungewoehnlich|vitamin_d_25oh|mg/dl"
    assert pt.satz(f) != pt.GENERISCH


def test_einheit_akzeptiert_gilt_nur_fuer_diese_einheit():
    erste = [erg(parameter="MCV", wert="88", einheit="g/dl")]
    f1 = [f for f in plausibilitaet(erste, tabelle=TABELLE) if f.regel][0]
    zweite = [erg(parameter="MCV", wert="88", einheit="g / l")]
    f2 = [f for f in plausibilitaet(zweite, tabelle=TABELLE) if f.regel][0]
    assert f1.regel != f2.regel and f2.regel == "einheit|ungewoehnlich|mcv|g/l"
    pp.akzeptierte_anwenden([f1, f2], erste, [f1.regel])
    assert f1.status == "bestaetigt" and f2.status == "offen"
    alt = [erg(parameter="MCV", wert="88", einheit="g/dl")]
    f3 = [f for f in plausibilitaet(alt, tabelle=TABELLE) if f.regel][0]
    pp.akzeptierte_anwenden([f3], alt, ["einheit|ungewoehnlich|mcv"])  # old rule without a unit
    assert f3.status == "offen"


def test_wert_unplausibel_weich():
    z = [erg(parameter="Ferritin", wert="48000000", einheit="µg/l", referenz="30 - 300")]
    funde = [f for f in plausibilitaet(z, tabelle=TABELLE) if f.art == PLAUSIBEL]
    assert len(funde) == 1 and not funde[0].hart and funde[0].regel is None
    assert funde[0].rolle == "wert"
    # a value in another unit is converted to the standard unit before comparing
    z2 = [erg(parameter="Hämoglobin", wert="14", einheit="g/dl", referenz="12 - 16")]
    assert [f for f in plausibilitaet(z2, tabelle=TABELLE) if f.art == PLAUSIBEL] == []
    z3 = [erg(parameter="Hämoglobin", wert="1400", einheit="g/dl", referenz="12 - 16")]
    assert len([f for f in plausibilitaet(z3, tabelle=TABELLE) if f.art == PLAUSIBEL]) == 1


def test_ohne_tabelle_keine_neuen_funde():
    z = [erg(parameter="Ferritin", wert="48000000", einheit="g/dl"),
         erg(parameter="MCV", wert="88", einheit="")]
    funde = plausibilitaet(z)
    assert PLAUSIBEL not in _arten(funde) and all(f.regel is None for f in funde)
    assert [f.vorschlag for f in funde] == [None]
    v = _vorlage(referenzen={"Ferritin": "30 - 300"})
    assert referenz_funde([erg(referenz="1 - 2")], _vorlage()) == []  # nothing remembered
    assert referenz_funde([erg(referenz="30 - 300")], v) == []


def test_referenz_anders_weich_mit_bisher():
    v = _vorlage(referenzen={"Ferritin": "30 - 300"})
    funde = referenz_funde([erg(parameter="Ferritin", referenz="30 - 400")], v)
    assert len(funde) == 1
    f = funde[0]
    assert f.art == REFERENZ and not f.hart and f.rolle == "referenz" and f.zeile == 0
    assert "Referenzbereich anders als bisher bei diesem Labor (bisher: 30 - 300)" in f.meldung


def test_referenz_gleich_nach_normalisierung_kein_fund():
    v = _vorlage(referenzen={"Ferritin": "30 - 300,5"})
    assert referenz_funde([erg(parameter="Ferritin", referenz="30-300.5")], v) == []


def test_referenz_mehrfacher_parameter_kein_fund():
    v = _vorlage(referenzen={"Ferritin": "30 - 300"})
    z = [erg(parameter="Ferritin", referenz="1 - 2"), erg(parameter="Ferritin", referenz="3 - 4")]
    assert referenz_funde(z, v) == []
