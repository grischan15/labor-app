"""'Falscher Kunde?': where the customer's name and birth date stand (synthetic data only)."""
from datetime import date

from labor_app import db
from labor_app.pipeline import kundenabgleich as ka
from labor_app.pipeline.boxes import Box, Seite

KUNDE = db.Kunde(kunden_id="2026-11-EMU", vorname="Erika", nachname="Musterfrau", geburtsdatum=date(1981, 8, 12),
                 geschlecht="w", angelegt="2026-11-21T10:00:00")


def _box(y, text, seite=0):
    return Box(seite, 0.1, y, 0.5, y + 0.015, text)


def test_treffer_name_und_geburtsdatum():
    seiten = [Seite(0, [_box(0.10, "Laborgemeinschaft Nordstadt"), _box(0.15, "Patient: MUSTERFRAU, Erika"),
                        _box(0.17, "Geb.-Datum: 12.08.1981"), _box(0.30, "Haemoglobin 13.1 g/dl")], "s0.png", "text")]
    z = ka.zusammenfassung(seiten, KUNDE)
    assert z["name"] and z["geburtsdatum"]
    assert [t.art for t in z["seite1"]] == [ka.NAME, ka.GEBURTSDATUM]
    assert z["unten"] == ka.AUSSCHNITT_MIN


def test_fremder_bericht_ohne_treffer():
    seiten = [Seite(0, [_box(0.15, "Patient: PROBE, Paula"), _box(0.17, "Geb.-Datum: 01.02.1980")], "s0.png", "text")]
    z = ka.zusammenfassung(seiten, KUNDE)
    assert not z["name"] and not z["geburtsdatum"] and z["seite1"] == []


def test_ausschnitt_reicht_bis_zum_tiefen_treffer_aber_nicht_weiter_als_max():
    assert ka.ausschnitt_unten([ka.Treffer(ka.NAME, 0, (0.1, 0.45, 0.5, 0.47))]) == 0.5
    assert ka.ausschnitt_unten([ka.Treffer(ka.NAME, 0, (0.1, 0.9, 0.5, 0.92))]) == ka.AUSSCHNITT_MAX


def test_treffer_auf_seite_zwei_zaehlt_aber_nicht_im_bild():
    seiten = [Seite(0, [_box(0.1, "Befund")], "s0.png", "text"),
              Seite(1, [_box(0.1, "Patient: Musterfrau, Erika", seite=1)], "s1.png", "text")]
    z = ka.zusammenfassung(seiten, KUNDE)
    assert z["name"] and z["seite1"] == []
