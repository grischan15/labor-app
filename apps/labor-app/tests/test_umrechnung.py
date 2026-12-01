"""Column "Umgerechnet": value in the standard unit of the parameter table. Synthetic data only."""
from labor_app.parameter import Eintrag, Tabelle, mitgeliefert
from labor_app.pipeline.markdown import SPALTEN, ergebnis_spalten, rendern
from test_pruefung import erg

TABELLE = Tabelle(tuple(mitgeliefert()))
UMG = SPALTEN.index("Umgerechnet")


def test_spalte_bei_anderer_einheit():
    assert SPALTEN[UMG - 1] == "Abweichung" and SPALTEN[UMG + 1] == "Vorwert"
    z = erg(parameter="Glukose", wert="88", einheit="mg/dl", referenz="70 - 99")
    assert ergebnis_spalten(z, tabelle=TABELLE)[UMG] == "4,88 mmol/l"
    gross = erg(parameter="Glukose", wert="880", einheit="mg/dl", referenz="70 - 99")
    assert ergebnis_spalten(gross, tabelle=TABELLE)[UMG] == "48,8 mmol/l"
    md = rendern("K1", "L", None, None, "w", ["E"], [z], tabelle=TABELLE)
    assert "| Glukose | 88 | mg/dl | 70 - 99 |  | im Bereich | 4,88 mmol/l |  |  |" in md
    assert "| Umgerechnet |" in md


def test_leer_bei_gleicher_einheit_vergleichswert_unbekannt():
    gleich = erg(parameter="Glukose", wert="4.9", einheit="mmol/l")
    assert ergebnis_spalten(gleich, tabelle=TABELLE)[UMG] == ""
    vergleich = erg(parameter="Glukose", wert="<5", einheit="mg/dl")
    assert ergebnis_spalten(vergleich, tabelle=TABELLE)[UMG] == ""
    unbekannt = erg(parameter="Gibtsnicht", wert="88", einheit="mg/dl")
    assert ergebnis_spalten(unbekannt, tabelle=TABELLE)[UMG] == ""
    ohne_faktor = Tabelle((Eintrag("x", ("Xstoff",), ("mg/dl", "mmol/l"), "mmol/l"),))
    z = erg(parameter="Xstoff", wert="88", einheit="mg/dl")
    assert ergebnis_spalten(z, tabelle=ohne_faktor)[UMG] == ""
    assert ergebnis_spalten(erg(parameter="Glukose", wert="88", einheit="mg/dl"))[UMG] == ""  # no table


def test_referenz_und_abweichung_unveraendert():
    z = erg(parameter="Glukose", wert="110", einheit="mg/dl", referenz="70 - 99")
    ohne, mit = ergebnis_spalten(z), ergebnis_spalten(z, tabelle=TABELLE)
    assert mit[3] == ohne[3] == "70 - 99"
    assert mit[SPALTEN.index("Abweichung")] == ohne[SPALTEN.index("Abweichung")] != ""
    assert [c for i, c in enumerate(mit) if i != UMG] == [c for i, c in enumerate(ohne) if i != UMG]
