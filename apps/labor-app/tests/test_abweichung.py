import pytest

from labor_app.pipeline.abweichung import abweichung
from labor_app.pipeline.werte import parse_referenz, parse_wert


def ab(wert: str, referenz: str) -> str:
    return abweichung(parse_wert(wert), parse_referenz(referenz))


@pytest.mark.parametrize("wert,referenz,soll", [
    ("22", "10-20", "1,10 × OG"),
    ("0,05", "0,1-5", "0,50 × UG"),
    ("12", "<5", "2,40 × OG"),
    ("15", ">30", "0,50 × UG"),
    ("25000", "1-1000", "25 × OG"),
    ("0", "1-5", "0 × UG"),
    ("15", "10-20", "im Bereich"),
    ("20", "10-20", "im Bereich"),
    ("10", "10-20", "im Bereich"),
])
def test_verhaeltnis_zur_grenze(wert, referenz, soll):
    assert ab(wert, referenz) == soll


@pytest.mark.parametrize("wert,referenz", [
    ("<5", "1-10"),  # comparison sign in the value
    (">30", "1-10"),
    ("abc", "1-10"),  # no number
    ("5", "unlesbar"),  # reference not readable
    ("5", ""),
    ("5", "0-0"),  # limit 0
])
def test_nicht_rechenbar(wert, referenz):
    assert ab(wert, referenz) == ""


def test_referenz_none_und_negative_grenze():
    assert abweichung(parse_wert("5"), None) == ""
    assert abweichung(parse_wert("5"), (-2.0, -1.0)) == ""
    assert abweichung(parse_wert("5"), (None, 0.0)) == ""


def test_zwei_nachkommastellen_bis_9_99_darueber_ganze_zahl():
    assert ab("99,9", "1-10") == "9,99 × OG"
    assert ab("100", "1-10") == "10 × OG"
    assert ab("106", "1-10") == "11 × OG"
