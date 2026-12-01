import re

import pytest

from conftest import SYNTH_DIR
from labor_app.pipeline import rahmen, vorschlag
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.extract import seiten_extrahieren
from labor_app.pipeline.vorlage import Spalte


@pytest.fixture(scope="module")
def laden(tmp_path_factory):
    cache: dict[str, list[Seite]] = {}

    def _laden(stamm: str) -> list[Seite]:
        if stamm not in cache:
            cache[stamm] = seiten_extrahieren(SYNTH_DIR / f"{stamm}.pdf", tmp_path_factory.mktemp(stamm))
        return cache[stamm]

    return _laden


def _box(y0, x0, x1, text, h=0.015, seite=0):
    return Box(seite, x0, y0, x1, y0 + h, text)


@pytest.mark.parametrize("text, verboten, erwartet", [
    ("Patient:", ["Paula", "Probe"], True),
    ("Paula Probe", ["Paula", "Probe"], False),
    ("geb. 01.02.1980", [], False),
    ("Labornummer 9876543210", [], False),
    ("MVZ", [], False),
    ("", [], False),
    ("12.34.56", [], False),
    ("Untersuchung", ["P"], True),
])
def test_anker_ok(text, verboten, erwartet):
    assert vorschlag.anker_ok(text, verboten) is erwartet


def test_etiketten_labor_d(laden):
    streifen = vorschlag.etiketten_vorschlag(laden("labor_d"))
    assert [s["seite"] for s in streifen] == list(range(15))
    etiketten = {s["seite"]: s["etikett"] for s in streifen}
    assert [etiketten[i] for i in (2, 3, 4)] == ["tabellen"] * 3
    assert all(etiketten[i] == "text" for i in [0, 1] + list(range(5, 14)))
    assert etiketten[14] == "grafik"


def test_etiketten_gemischt():
    boxen = [_box(0.05 + 0.03 * k, 0.1, 0.9, f"Erster Absatz zur Einordnung {k}") for k in range(6)]
    for text, x0, x1 in (("Untersuchung", 0.1, 0.3), ("Ergebnis", 0.45, 0.55), ("Einheit", 0.6, 0.7),
                         ("Referenz", 0.75, 0.9)):
        boxen.append(_box(0.5, x0, x1, text))
    for k in range(5):
        y = 0.53 + 0.03 * k
        for text, x0, x1 in (("Ferritin", 0.1, 0.3), (str(50 + k), 0.45, 0.5), ("ng/ml", 0.6, 0.7),
                             ("30 - 150", 0.75, 0.9)):
            boxen.append(_box(y, x0, x1, text))
    streifen = vorschlag.etiketten_vorschlag([Seite(0, boxen, "s0.png", "text")])
    assert [s["etikett"] for s in streifen] == ["text", "tabellen"]
    assert streifen[0]["y_von"] == 0.0 and streifen[1]["y_bis"] == 1.0
    assert streifen[0]["y_bis"] == streifen[1]["y_von"]
    assert 0.48 < streifen[1]["y_von"] < 0.5  # just above the table header


def _tabelle(y_kopf, n, boxen):
    for text, x0, x1 in (("Untersuchung", 0.1, 0.3), ("Ergebnis", 0.45, 0.55), ("Einheit", 0.6, 0.7),
                         ("Referenz", 0.75, 0.9)):
        boxen.append(_box(y_kopf, x0, x1, text))
    for k in range(n):
        y = y_kopf + 0.03 * (k + 1)
        for text, x0, x1 in (("Ferritin", 0.1, 0.3), (str(50 + k), 0.45, 0.5), ("ng/ml", 0.6, 0.7),
                             ("30 - 150", 0.75, 0.9)):
            boxen.append(_box(y, x0, x1, text))


def test_etiketten_gemischt_eine_textreihe():
    boxen = [_box(0.05, 0.1, 0.9, "Einzelner Absatz zur Einordnung")]
    _tabelle(0.5, 5, boxen)
    streifen = vorschlag.etiketten_vorschlag([Seite(0, boxen, "s0.png", "text")])
    assert [s["etikett"] for s in streifen] == ["text", "tabellen"]
    assert 0.48 < streifen[1]["y_von"] < 0.5


def test_etiketten_gemischt_absatz_dicht_vor_tabellenkopf():
    boxen = [_box(0.47, 0.1, 0.9, "Erklaerender Absatz direkt vor der Tabelle")]
    _tabelle(0.5, 5, boxen)
    boxen += [_box(0.05 + 0.03 * k, 0.1, 0.9, f"Erster Absatz zur Einordnung {k}") for k in range(5)]
    streifen = vorschlag.etiketten_vorschlag([Seite(0, boxen, "s0.png", "text")])
    assert [s["etikett"] for s in streifen] == ["text", "tabellen"]
    assert 0.485 < streifen[1]["y_von"] < 0.5


@pytest.mark.parametrize("erste_zeile, etikett", [
    ("Gegenanzeigen beachten", "text"),
    ("Produktempfehlung fuer Dich", "weg"),
    ("Anzeige", "weg"),
    ("Keine Empfehlung erforderlich", "text"),
])
def test_weg_nur_ganze_woerter(erste_zeile, etikett):
    boxen = [_box(0.05, 0.1, 0.9, erste_zeile)]
    boxen += [_box(0.1 + 0.05 * k, 0.1, 0.9, f"Absatz Nummer {k} mit Text") for k in range(6)]
    streifen = vorschlag.etiketten_vorschlag([Seite(1, boxen, "s1.png", "text")])
    assert [s["etikett"] for s in streifen] == [etikett]


def test_etiketten_gemischt_zwei_bloecke():
    boxen = [_box(0.05, 0.1, 0.9, "Einzelner Absatz zur Einordnung")]
    _tabelle(0.2, 4, boxen)
    boxen.append(_box(0.5, 0.1, 0.9, "Dazwischen steht ein Absatz mit Text"))
    boxen.append(_box(0.55, 0.1, 0.9, "Noch ein Absatz mit Text dazwischen"))
    _tabelle(0.65, 4, boxen)
    streifen = vorschlag.etiketten_vorschlag([Seite(0, boxen, "s0.png", "text")])
    assert [s["etikett"] for s in streifen] == ["text", "tabellen", "text", "tabellen"]
    assert all(a["y_bis"] == b["y_von"] for a, b in zip(streifen, streifen[1:]))
    assert streifen[0]["y_von"] == 0.0 and streifen[-1]["y_bis"] == 1.0


def test_kopf_einzelne_box_ohne_doppelpunkt():
    def seite(nr):
        return Seite(nr, [_box(0.05, 0.1, 0.6, "Patient Paula Probe"),
                          _box(0.3, 0.1, 0.9, "Fliesstext der Folgeseite ohne weitere Angaben")], f"s{nr}.png", "text")
    kopf, _ = vorschlag.kopf_vorschlag([seite(0), seite(1)])
    assert kopf["folge_ohne_kopf"] == [] and 0.05 < kopf["folge"] < 0.3


def test_kopf_nummernzeilen_sind_keine_tabelle():
    # Label and number in separate boxes look like result rows; the header line must still go below the name.
    boxen = [_box(0.03, 0.1, 0.3, "Patient:"),
             _box(0.07, 0.1, 0.3, "Auftrag:"), _box(0.07, 0.35, 0.5, "123456"),
             _box(0.10, 0.1, 0.3, "Barcode:"), _box(0.10, 0.35, 0.5, "789012"),
             _box(0.14, 0.1, 0.3, "Name:"), _box(0.14, 0.35, 0.6, "Paula Probe")]
    _tabelle(0.25, 5, boxen)
    kopf, _ = vorschlag.kopf_vorschlag([Seite(0, boxen, "s0.png", "text")])
    assert kopf["erste"] is not None and 0.155 < kopf["erste"] < 0.25


def test_feld_vorschlag_beschriftung_und_datum_in_einer_box():
    box = _box(0.1, 0.5, 0.9, "Probenahme: 14.03.2025")
    punkt = vorschlag.feld_vorschlag([Seite(0, [box], "s0.png", "text")], "probendatum")
    assert punkt == {"seite": 0, "x": round(box.xc, 4), "y": round(box.yc, 4)}


def test_kopf_langer_datumstext():
    text = "Probenahme am 14.03.2025 durch die Praxis, eingegangen im Labor und bearbeitet nach Vorschrift am selben Tag"
    kopf, _ = vorschlag.kopf_vorschlag([Seite(0, [_box(0.05, 0.1, 0.9, text), _box(0.5, 0.1, 0.9, "Text")],
                                              "s0.png", "text")])
    assert kopf["erste"] is not None and kopf["erste"] < 0.5


def test_kopf_vorschlag_labor_a(laden):
    seiten = laden("labor_a_basis")
    kopf, fuss = vorschlag.kopf_vorschlag(seiten)
    boxen = seiten[0].boxes
    block = [b for b in boxen if b.text.startswith(("Patient", "Geb", "Anschrift"))]
    tabellenkopf = next(b for b in boxen if b.text.startswith("Untersuchung"))
    assert len(block) == 3
    assert max(b.y1 for b in block) < kopf["erste"] <= tabellenkopf.y0
    assert kopf["folge"] is None and kopf["folge_ohne_kopf"] == []
    assert fuss == 1.0


def test_fuss_vorschlag_wiederholter_block():
    def seite(nr, nummer):
        return Seite(nr, [_box(0.2, 0.1, 0.9, f"Inhalt der Seite {nummer} mit Text"),
                          _box(0.95, 0.1, 0.5, "Beispiellabor GmbH Geschaeftsfuehrung"),
                          _box(0.95, 0.8, 0.9, f"Seite {nummer} / 3")], f"s{nr}.png", "text")
    kopf, fuss = vorschlag.kopf_vorschlag([seite(0, 1), seite(1, 2), seite(2, 3)])
    assert 0.93 < fuss < 0.95
    assert kopf["folge_ohne_kopf"] == [1, 2]


def test_spalten_vorschlag_offen_statt_ignorieren(laden, monkeypatch):
    seiten = laden("labor_a_basis")
    einteilung = {"streifen": [{"seite": 0, "y_von": 0.0, "y_bis": 1.0, "etikett": "tabellen", "neu": False}],
                  "kopf": {"erste": 0.17, "folge": None, "folge_ohne_kopf": []}, "fuss": 1.0}
    monkeypatch.setattr(rahmen, "_spalten", lambda innen, kopf, r: (
        [Spalte("parameter", 0.0, 0.4), Spalte("ignorieren", 0.4, 0.7), Spalte("wert", 0.7, 1.0)], ["Hinweis"]))
    (tabelle,) = vorschlag.spalten_vorschlag(seiten, einteilung)
    assert tabelle["grenzen"] == [0.0, 0.4, 0.7, 1.0]
    assert tabelle["rollen"] == ["parameter", None, "wert"]


def test_spalten_vorschlag_labor_a_echte_erkennung(laden):
    seiten = laden("labor_a_basis")
    einteilung = vorschlag.einteilung_vorschlag(seiten, [])
    assert len(einteilung["tabellen"]) == 1
    tabelle = einteilung["tabellen"][0]
    assert len(tabelle["rollen"]) == len(tabelle["grenzen"]) - 1
    assert "ignorieren" not in tabelle["rollen"]
    assert "parameter" in tabelle["rollen"] and "wert" in tabelle["rollen"]


def test_feld_vorschlag_probendatum_labor_a(laden):
    seiten = laden("labor_a_basis")
    punkt = vorschlag.feld_vorschlag(seiten, "probendatum")
    datum = next(b for b in seiten[0].boxes if "14.03.2025" in b.text)
    assert punkt["seite"] == 0
    assert datum.x0 <= punkt["x"] <= datum.x1 and abs(punkt["y"] - datum.yc) < 0.01
    geburt = vorschlag.feld_vorschlag(seiten, "geburtsdatum")
    assert geburt is not None and abs(geburt["y"] - punkt["y"]) > 0.005  # a different row
    assert vorschlag.feld_vorschlag(seiten, "unbekannt") is None


@pytest.mark.parametrize("stamm", ["labor_a_basis", "labor_b", "labor_c", "labor_d"])
def test_erkennungsmerkmal_ohne_patientendaten(laden, stamm):
    seiten = laden(stamm)
    verboten = ["Paula", "Probe", "Nordstadt"]
    for eintrag in vorschlag.erkennungsmerkmal_vorschlag(seiten, verboten):
        assert vorschlag.anker_ok(eintrag, verboten)
        assert not re.search(r"\d{4,}", eintrag)
        assert not any(w.lower() in eintrag.lower() for w in verboten)


def test_erkennungsmerkmal_labor_name(laden):
    assert vorschlag.erkennungsmerkmal_vorschlag(laden("labor_a_basis"), []) == ["Laborgemeinschaft Nordstadt"]
    assert vorschlag.erkennungsmerkmal_vorschlag(laden("labor_b"), [])  # not empty


@pytest.mark.parametrize("stamm", ["labor_a_basis", "labor_b", "labor_c", "labor_d"])
def test_einteilung_vorschlag_vollstaendig(laden, stamm):
    seiten = laden(stamm)
    einteilung = vorschlag.einteilung_vorschlag(seiten, [])
    for i in range(len(seiten)):
        mine = [s for s in einteilung["streifen"] if s["seite"] == i]
        assert mine and mine[0]["y_von"] == 0.0 and mine[-1]["y_bis"] == 1.0
        assert all(a["y_bis"] == b["y_von"] for a, b in zip(mine, mine[1:]))
        assert all(s["y_von"] < s["y_bis"] for s in mine)
    assert [(s["seite"], s["y_von"]) for s in einteilung["streifen"]] == sorted(
        (s["seite"], s["y_von"]) for s in einteilung["streifen"])
    abschnitte = 0
    vorher = None
    for s in einteilung["streifen"]:
        if s["etikett"] == "tabellen" and (vorher != "tabellen" or s["neu"]):
            abschnitte += 1
        vorher = s["etikett"]
    assert len(einteilung["tabellen"]) == abschnitte
    for t in einteilung["tabellen"]:
        assert len(t["rollen"]) == len(t["grenzen"]) - 1
    assert set(einteilung["felder"]) == {"probendatum", "geburtsdatum", "befunddatum"}


def test_einteilung_labor_d_eine_tabelle(laden):
    einteilung = vorschlag.einteilung_vorschlag(laden("labor_d"), [])
    assert len(einteilung["tabellen"]) == 1
    assert einteilung["kopf"]["erste"] is not None
    assert einteilung["kopf"]["folge_ohne_kopf"] == list(range(1, 15))
    assert 0.9 < einteilung["fuss"] < 1.0


def test_ergebniszeile_wert_und_einheit_in_einem_kasten():
    # Value and unit merged in one box next to a reference range (seen in real reports).
    reihe = [_box(0.3, 0.05, 0.25, "Leukozyten"), _box(0.3, 0.43, 0.55, "8.0 Tsd/ul"), _box(0.3, 0.57, 0.7, "3.8 - 10.8")]
    assert vorschlag._ergebnis(reihe)
    assert not vorschlag._ergebnis([_box(0.3, 0.05, 0.25, "Fliesstext"), _box(0.3, 0.43, 0.9, "mit Worten")])


def test_kopflinie_endet_vor_der_ersten_ergebniszeile():
    # A comment with a year under the first value must not drag the header line into the table.
    boxen = [_box(0.05, 0.1, 0.3, "Patient:"), _box(0.05, 0.35, 0.6, "Paula Probe"),
             _box(0.08, 0.1, 0.3, "geb.:"), _box(0.08, 0.35, 0.5, "01.02.1980")]
    _tabelle(0.15, 1, boxen)  # header + one result row at 0.18
    boxen += [_box(0.21 + 0.012 * k, 0.1, 0.9, f"Kommentar Zeile {k} Leitlinie 2023") for k in range(5)]
    _tabelle(0.30, 4, boxen)
    kopf, _ = vorschlag.kopf_vorschlag([Seite(0, boxen, "s0.png", "text")])
    assert 0.09 < kopf["erste"] < 0.15


def test_kommentarzeilen_trennen_die_tabelle_nicht():
    boxen = [_box(0.05, 0.1, 0.9, "Einleitender Satz zur Seite")]
    _tabelle(0.15, 3, boxen)
    boxen += [_box(0.27 + 0.012 * k, 0.1, 0.9, f"Kommentar zur Messung Zeile {k}") for k in range(6)]
    for k in range(4):  # the table goes on without repeating its header
        y = 0.36 + 0.03 * k
        boxen += [_box(y, 0.1, 0.3, "Zink"), _box(y, 0.45, 0.5, str(80 + k)), _box(y, 0.6, 0.7, "ug/dl"),
                  _box(y, 0.75, 0.9, "70 - 120")]
    streifen = vorschlag.etiketten_vorschlag([Seite(0, boxen, "s0.png", "text")])
    assert [s["etikett"] for s in streifen] == ["text", "tabellen"]


def test_feld_vorschlag_eingangsdatum():
    boxen = [_box(0.1, 0.5, 0.65, "Eingangsdatum:"), _box(0.1, 0.7, 0.85, "20.10.2025")]
    punkt = vorschlag.feld_vorschlag([Seite(0, boxen, "s0.png", "text")], "probendatum")
    assert punkt is not None and abs(punkt["x"] - boxen[1].xc) < 1e-3


def test_datum_ohne_null_wird_vorgeschlagen():
    boxen = [_box(0.1, 0.5, 0.65, "Eingangsdatum:"), _box(0.1, 0.7, 0.85, "2026-6-11")]
    assert vorschlag.DATUM.search(boxen[1].text)
    punkt = vorschlag.feld_vorschlag([Seite(0, boxen, "s0.png", "text")], "probendatum")
    assert punkt is not None and abs(punkt["x"] - boxen[1].xc) < 1e-3


def test_spalten_ab_kopfzeile_nicht_ab_ueberschrift():
    boxen = [_box(0.05, 0.05, 0.4, "PERSOENLICHE DATEN")]
    _tabelle(0.08, 5, boxen)
    e = {"streifen": [{"seite": 0, "y_von": 0.0, "y_bis": 1.0, "etikett": "tabellen", "neu": False}],
         "kopf": {"erste": None, "folge": None, "folge_ohne_kopf": []}, "fuss": 1.0}
    (t,) = vorschlag.spalten_vorschlag([Seite(0, boxen, "s0.png", "text")], e)
    assert t["rollen"][:4] == ["parameter", "wert", "einheit", "referenz"]


def test_erkennungsmerkmal_laborname_vor_der_adresse():
    boxen = [_box(0.05, 0.1, 0.9, "Beispiellabor GmbH - Hauptstrasse 9 - 12345 Ort")]
    assert vorschlag.erkennungsmerkmal_vorschlag([Seite(0, boxen, "s0.png", "text")], []) == ["Beispiellabor GmbH"]


def test_tabelle_ohne_kopfzeile_bekommt_parameter_links():
    boxen = [_box(0.05, 0.05, 0.4, "Bioindikatoren")]
    for k in range(5):
        y = 0.1 + 0.03 * k
        boxen += [_box(y, 0.1, 0.3, f"Stuhl-Wert {k}"), _box(y, 0.45, 0.5, f"{5 + k},1"), _box(y, 0.85, 0.95, "5,5-6,5")]
    e = {"streifen": [{"seite": 0, "y_von": 0.0, "y_bis": 1.0, "etikett": "tabellen", "neu": False}],
         "kopf": {"erste": None, "folge": None, "folge_ohne_kopf": []}, "fuss": 1.0}
    (t,) = vorschlag.spalten_vorschlag([Seite(0, boxen, "s0.png", "text")], e)
    assert t["rollen"][0] == "parameter" and t["rollen"].count("wert") == 1


@pytest.mark.parametrize("text", ["Befunddatum: 17.03.2025", "Ausgang am 17.03.2025", "Befund vom 17.03.2025",
                                  "Endbefund 17.03.2025"])
def test_feld_vorschlag_befunddatum(text):
    box = _box(0.1, 0.5, 0.9, text)
    andere = _box(0.1, 0.3, 0.9, "Probenahme: 14.03.2025")
    punkt = vorschlag.feld_vorschlag([Seite(0, [andere, box], "s0.png", "text")], "befunddatum")
    assert punkt == {"seite": 0, "x": round(box.xc, 4), "y": round(box.yc, 4)}


@pytest.mark.parametrize("text", ["Endbefund, Seite 5 von 15", "Endbefund,Seite5von15", "Seite 2/3", "Page 1 of 4",
                                  "Befundbericht - Blatt 2 von 6", "S. 3 von 9"])
def test_seitenzahl_zeilen_sind_nie_anker(text):
    # they repeat on every page with a different number: as a start or end they are ambiguous or wrong
    assert not vorschlag.anker_ok(text, [])


@pytest.mark.parametrize("text", ["Seitenverhaeltnis Firmicutes", "Bitte beachten Sie den Normbereich", "Seite"])
def test_texte_mit_seite_ohne_nummer_bleiben_anker(text):
    assert vorschlag.anker_ok(text, [])


def _spaltentext(links_x0=0.08, rechts_x0=0.54, breite=0.38, n=6):
    boxen = []
    for k in range(n):
        boxen.append(_box(0.2 + 0.04 * k, links_x0, links_x0 + breite, f"Linke Spalte Zeile {k}"))
        boxen.append(_box(0.2 + 0.04 * k, rechts_x0, rechts_x0 + breite, f"Rechte Spalte Zeile {k}"))
    return boxen


STREIFEN_GANZ = [{"seite": 0, "y_von": 0.0, "y_bis": 1.0}]


def test_spalten_trenner_vorschlag_zweispaltig():
    boxen = _spaltentext() + [_box(0.1, 0.08, 0.92, "Ueberschrift ueber beide Spalten")]
    x = vorschlag.spalten_trenner_vorschlag([Seite(0, boxen, "s0.png", "text")], STREIFEN_GANZ)
    assert x is not None and 0.46 < x < 0.54  # between the right edge of the left and the start of the right column


def test_spalten_trenner_vorschlag_einspaltig_ist_none():
    boxen = [_box(0.2 + 0.04 * k, 0.08, 0.92, f"Ein langer Absatz in einer Spalte {k}") for k in range(10)]
    assert vorschlag.spalten_trenner_vorschlag([Seite(0, boxen, "s0.png", "text")], STREIFEN_GANZ) is None
    kurz = [_box(0.2 + 0.04 * k, 0.08, 0.4, f"Zeile {k}") for k in range(10)]
    assert vorschlag.spalten_trenner_vorschlag([Seite(0, kurz, "s0.png", "text")], STREIFEN_GANZ) is None


def test_spalten_trenner_vorschlag_nur_im_bereich():
    seiten = [Seite(0, _spaltentext(), "s0.png", "text")]
    assert vorschlag.spalten_trenner_vorschlag(seiten, [{"seite": 0, "y_von": 0.9, "y_bis": 1.0}]) is None
    assert vorschlag.spalten_trenner_vorschlag(seiten, [{"seite": 1, "y_von": 0.0, "y_bis": 1.0}]) is None


def test_grafik_vorschlaege_nur_fuer_grafik_streifen():
    streifen = [{"seite": 0, "y_von": 0.0, "y_bis": 1.0, "etikett": "text", "neu": False},
                {"seite": 1, "y_von": 0.0, "y_bis": 1.0, "etikett": "grafik", "neu": False}]
    assert vorschlag.grafik_vorschlaege(streifen) == [
        {"seite": 1, "y_von": 0.0, "y_bis": 1.0, "als_bild_moeglich": True, "grenzen": [0.0, 1.0]}]
