from datetime import date

import pytest

from labor_app.pipeline.funde import ECHTWERT, Fund
from labor_app.pipeline.werte import (alter, einheit_normalisieren, flag_aus_text, flag_berechnen, ist_datum,
                                      parse_datum, parse_referenz, parse_wert)


@pytest.mark.parametrize("text,erwartet", [("2026-6-11", date(2026, 6, 11)), ("2026-6-1", date(2026, 6, 1)),
                                           ("2026-06-1", date(2026, 6, 1)), ("2026-06-11", date(2026, 6, 11))])
def test_iso_ohne_fuehrende_null(text, erwartet):
    assert parse_datum(text) == erwartet


def test_iso_zifferngrenzen():
    for text in ("12026-6-11", "2026-6-111", "2026-13-1"):
        assert not ist_datum(text), text
    for text in ("am 2026-6-11 entnommen", "11.06.2026"):
        assert ist_datum(text), text


@pytest.mark.parametrize("roh,erwartet", [
    ("mg/dl", "mg/dl"), ("mg/dI", "mg/dl"), ("Tsnd/ul", "Tsnd/µl"), ("Tsnd/μl", "Tsnd/µl"),
    ("mmoi/mol", "mmol/mol"), ("U/I", "U/l"), ("µg/l", "µg/l"), ("ug/l", "µg/l"), ("G/l", "G/l"),
    ("g/dl", "g/dl"), ("ml/min/1.73qm", "ml/min/1.73qm"), ("", ""), (" % ", "%"),
])
def test_einheit_normalisieren(roh, erwartet):
    assert einheit_normalisieren(roh) == erwartet


@pytest.mark.parametrize("roh", ["1/n", "ip/6wi", "xyz"])
def test_einheit_unbekannt(roh):
    assert einheit_normalisieren(roh) is None


def test_gross_klein_nur_wenn_eindeutig():
    assert einheit_normalisieren("MG/DL") == "mg/dl"
    assert einheit_normalisieren("g/L") is None  # g/l oder G/l? -> nachfragen


def test_parse_wert_einfach_und_verschmolzen():
    w = parse_wert("0.81 Tsnd/ul")
    assert (w.vergleich, w.zahl, w.zahl_text, w.flag, w.rest, w.verdacht) == ("", 0.81, "0.81", "", "Tsnd/ul", None)
    assert parse_wert("98").zahl == 98.0
    assert parse_wert("4,8").zahl_text == "4.8"


@pytest.mark.parametrize("roh,flag,zahl", [
    ("H 11.2", "H", 11.2), ("T 242", "H", 242.0), ("↑ 242", "H", 242.0), ("↓ 45", "L", 45.0),
    ("+ 35.5", "H", 35.5), ("- 17.2", "L", 17.2), ("# 5", "?", 5.0),
])
def test_parse_wert_flag_vorne(roh, flag, zahl):
    w = parse_wert(roh)
    assert (w.flag, w.zahl) == (flag, zahl)


@pytest.mark.parametrize("roh,flag,zahl,rest", [
    ("H11.2", "H", 11.2, ""), ("L18", "L", 18.0, ""), ("H232 mg/dl", "H", 232.0, "mg/dl"), ("92", "", 92.0, ""),
    ("↑242", "H", 242.0, ""), ("↓45", "L", 45.0, ""), ("↑175 mg/dl", "H", 175.0, "mg/dl"),
])
def test_parse_wert_flag_ohne_leerzeichen(roh, flag, zahl, rest):
    w = parse_wert(roh)
    assert (w.flag, w.zahl, w.rest) == (flag, zahl, rest)


def test_parse_wert_vergleich_ist_kein_flag():
    w = parse_wert("< 0.5")
    assert (w.vergleich, w.zahl, w.flag) == ("<", 0.5, "")
    assert parse_wert("<0.5").vergleich == "<"
    assert parse_wert("≥ 60").vergleich == ">="


def test_parse_wert_zeichenverwechslung():
    w = parse_wert("1O.5")
    assert w.zahl is None and w.verdacht == "10.5"
    assert parse_wert("l2").verdacht == "12"


def test_parse_wert_ohne_zahl():
    w = parse_wert("negativ")
    assert w.zahl is None and w.verdacht is None and w.rest == "negativ"
    assert parse_wert("Serum").zahl is None


@pytest.mark.parametrize("roh,erwartet", [
    ("12.0 - 16.0", (12.0, 16.0)), ("3.4-7.0", (3.4, 7.0)), ("0- 0.8", (0.0, 0.8)),
    ("< 200", (None, 200.0)), ("> 3.9", (3.9, None)), (">= 60", (60.0, None)), (">60", (60.0, None)),
    ("4,0 – 9,0", (4.0, 9.0)), ("3.4-5.1 (Plasma)", None), ("", None),
])
def test_parse_referenz(roh, erwartet):
    assert parse_referenz(roh) == erwartet


def test_flag_berechnen():
    assert flag_berechnen(parse_wert("242"), (None, 200.0)) == "H"
    assert flag_berechnen(parse_wert("17.2"), (19.0, 46.0)) == "L"
    assert flag_berechnen(parse_wert("35"), (32.0, 35.0)) == ""
    assert flag_berechnen(parse_wert("<0.5"), (None, 0.5)) is None
    assert flag_berechnen(parse_wert("5"), None) is None


def test_flag_aus_text():
    assert [flag_aus_text(t) for t in ("", "+", "-", "↑", "x")] == ["", "H", "L", "H", "?"]
    assert [flag_aus_text(t) for t in ("hh", "HH", "++", "ll", "LL", "--")] == ["H", "H", "H", "L", "L", "L"]
    assert (parse_wert("HH 11.2").flag, parse_wert("-- 17.2").flag) == ("H", "L")


def test_parse_datum_und_alter():
    assert parse_datum("27.03.2025 08:00") == date(2025, 3, 27)
    assert parse_datum("1.2.1975") == date(1975, 2, 1)
    assert parse_datum("25.04.24") == date(2024, 4, 25)
    assert parse_datum("2025-10-20") == date(2025, 10, 20)
    assert parse_datum("31.02.2025") is None
    assert parse_datum("keins") is None
    assert alter(date(1981, 8, 12), date(2025, 3, 14)) == 43
    assert alter(date(1981, 3, 14), date(2025, 3, 14)) == 44


def test_fund_roundtrip_und_schluessel():
    f = Fund(art=ECHTWERT, meldung="Name gefunden", zeile=3, rolle="parameter", seite=0,
             bbox=[0.1, 0.2, 0.3, 0.25], hart=True)
    assert Fund.from_dict(f.to_dict()) == f
    assert f.schluessel == "echtwert|3|parameter|Name gefunden"


@pytest.mark.parametrize("roh,erwartet", [("Tag(e)", "Tag(e)"), ("Quotient", "Quotient"), ("tag(e)", "Tag(e)")])
def test_einheit_tage_und_quotient(roh, erwartet):
    assert einheit_normalisieren(roh) == erwartet


def test_angeklebtes_vorzeichen_bleibt_zahl():
    # A glued sign is never decided silently: neither "+" (high?) nor "-" (low? negative?) becomes a flag on its own.
    w = parse_wert("+35.5")
    assert w.zahl == 35.5 and w.vorzeichen_unklar == "+"
    w = parse_wert("-2.1")
    assert w.zahl == 2.1 and w.flag == "L" and w.vorzeichen_unklar == "-"


def test_minus_mit_leerzeichen_ist_unklar():
    w = parse_wert("- 2.1")
    assert w.zahl == 2.1 and w.flag == "L" and w.vorzeichen_unklar == "-"
    assert not parse_wert("L 2.1").vorzeichen_unklar and not parse_wert("2.1").vorzeichen_unklar


def test_plus_mit_leerzeichen_bleibt_markierung_hoch():
    w = parse_wert("+ 35.5")
    assert w.zahl == 35.5 and w.flag == "H" and not w.vorzeichen_unklar


@pytest.mark.parametrize("roh, erwartet", [("g/100g", "g/100g"), ("µg/g", "µg/g"), ("ug/g", "µg/g"),
                                           ("µmol/g", "µmol/g"), ("µU/g", "µU/g"), ("µg/ml", "µg/ml"),
                                           ("ng/g", "ng/g"), ("U/g", "U/g")])
def test_stuhl_einheiten_bekannt(roh, erwartet):
    assert einheit_normalisieren(roh) == erwartet


def test_t07_zahl_re_quelltext_formatiert():
    from pathlib import Path
    import labor_app.pipeline.werte as w

    assert "_ZAHL_RE = re.compile" in Path(w.__file__).read_text(encoding="utf-8")
    assert w._ZAHL_RE.match("4,5 mmol/l").group("zahl") == "4,5"
