import dataclasses
import json
from datetime import date

import pytest

from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.extract import seiten_extrahieren
from labor_app.pipeline.tabelle import extrahieren, wert_von
from labor_app.pipeline.vorlage import (Ausschluss, Bereich, Feld, Kopfzone, Spalte, Vorlage, alle_laden, feld_finden,
                                        felder_lesen, kopf_je_seite, passende, speichern)
from labor_app.pipeline.werte import parse_datum

from conftest import SYNTH_DIR


def synth_vorlage(stamm: str) -> Vorlage:
    return Vorlage.from_dict(json.loads((SYNTH_DIR / "vorlagen" / f"{stamm}.json").read_text(encoding="utf-8")))


def tabelle(**kw) -> Bereich:
    b = dict(typ="tabelle", titel="Ergebnisse", start_anker="Untersuchung", ende_anker=["Ende"], start_anker_x=0.08,
             spalten=[Spalte("parameter", 0.05, 0.4), Spalte("wert", 0.4, 0.5)])
    b.update(kw)
    return Bereich(**b)


def minimal(**kw) -> Vorlage:
    v = dict(name="T", labor="L", signatur=["Signaturtext"], bereiche=[tabelle()], felder=[Feld("probendatum", "Entnahme")])
    v.update(kw)
    return Vorlage(**v)


def test_json_roundtrip_synthetisch():
    for stamm in ("labor_a_basis", "labor_a_gross", "labor_b"):
        v = synth_vorlage(stamm)
        assert Vorlage.from_dict(v.to_dict()) == v
        assert v.validieren() == [], stamm
    assert [b.typ for b in synth_vorlage("labor_a_gross").bereiche] == ["tabelle", "text"]


@pytest.mark.parametrize("aenderung,teiltext", [
    ({"bereiche": []}, "Bereich"),
    ({"bereiche": [tabelle(start_anker="")]}, "Start"),
    ({"bereiche": [tabelle(ende_anker=[])]}, "Ende"),
    ({"bereiche": [tabelle(spalten=[Spalte("parameter", 0.05, 0.4)])]}, "wert"),
    ({"bereiche": [tabelle(spalten=[Spalte("parameter", 0.4, 0.3), Spalte("wert", 0.4, 0.5)])]}, "Spaltenlinien"),
    ({"bereiche": [tabelle(spalten=[Spalte("parameter", 0.05, 0.45), Spalte("wert", 0.4, 0.5)])]}, "ueberlapp"),
    ({"bereiche": [tabelle(spalten=[Spalte("quatsch", 0.05, 0.4), Spalte("wert", 0.4, 0.5)])]}, "Rolle"),
    ({"bereiche": [tabelle(typ="grafik")]}, "Typ"),
    ({"felder": []}, "Probendatum"),
    ({"signatur": []}, "Signatur"),
    ({"signatur": ["ab"]}, "Signatur"),
    ({"felder": [Feld("probendatum", "Entnahme"), Feld("geburtsdatum", "  ")]}, "Beschriftung"),
    ({"felder": [Feld("probendatum", "Entnahme"), Feld("blutgruppe", "Gruppe")]}, "Rolle"),
    ({"seitenkopf_bis": 0.9, "seitenfuss_ab": 0.2}, "Kopf"),
    ({"felder": [Feld("probendatum", "14.03.2025 08")]}, "Wert"),
    ({"felder": [Feld("probendatum", "12345")]}, "Wert"),
])
def test_validieren_findet_fehler(aenderung, teiltext):
    fehler = minimal(**aenderung).validieren()
    assert any(teiltext.lower() in f.lower() for f in fehler), fehler


def test_textbereich_braucht_keine_spalten():
    text = Bereich(typ="text", titel="Beurteilung", start_anker="Beurteilung", ende_anker=["Ende"])
    assert minimal(bereiche=[text]).validieren() == []


def test_einmalig_braucht_keine_signatur():
    assert minimal(signatur=[], einmalig=True).validieren() == []


def test_speichern_und_laden(tmp_path):
    v = minimal(name="Labor Ä/1")
    pfad = speichern(v, tmp_path)
    assert pfad.parent == tmp_path and pfad.suffix == ".json" and "/" not in pfad.stem
    assert alle_laden(tmp_path) == [v]
    with pytest.raises(ValueError):
        speichern(minimal(bereiche=[]), tmp_path)


def test_passende_nimmt_spezifischste_variante(tmp_path):
    seiten = seiten_extrahieren(SYNTH_DIR / "labor_a_gross.pdf", tmp_path)
    alle = [synth_vorlage("labor_a_basis"), synth_vorlage("labor_a_gross"), synth_vorlage("labor_b")]
    assert [v.name for v in passende(alle, seiten)] == ["Labor A Gross"]
    breit = minimal(name="Nur Labor", signatur=["Laborgemeinschaft Nordstadt"])
    assert [v.name for v in passende([breit, synth_vorlage("labor_a_gross")], seiten)] == ["Labor A Gross"]
    assert passende([synth_vorlage("labor_b")], seiten) == []


def test_passende_ignoriert_einmalige(tmp_path):
    seiten = seiten_extrahieren(SYNTH_DIR / "labor_b.pdf", tmp_path)
    v = synth_vorlage("labor_b")
    v.einmalig = True
    assert passende([v], seiten) == []


def test_felder_lesen_synthetisch(tmp_path):
    seiten = seiten_extrahieren(SYNTH_DIR / "labor_a_basis.pdf", tmp_path)
    felder = felder_lesen(synth_vorlage("labor_a_basis"), seiten)
    assert parse_datum(felder["probendatum"][0]) == date(2025, 3, 14)
    assert parse_datum(felder["geburtsdatum"][0]) == date(1981, 8, 12)


def test_feld_im_selben_kasten_nach_doppelpunkt():
    b = Box(0, 0.5, 0.1, 0.8, 0.12, "Entnahme: 27.03.2025 08:00")
    assert feld_finden([Seite(0, [b], "x.png", "ocr")], "Entnahme")[0] == "27.03.2025 08:00"


def test_feld_rechter_nachbar_gleiche_zeile():
    label = Box(0, 0.50, 0.100, 0.60, 0.115, "Entnahrne")  # OCR-Fehler
    weit_unten = Box(0, 0.65, 0.300, 0.80, 0.315, "falsch")
    wert = Box(0, 0.65, 0.102, 0.80, 0.117, "27.03.2025")
    assert feld_finden([Seite(0, [label, weit_unten, wert], "x.png", "ocr")], "Entnahme")[0] == "27.03.2025"
    assert feld_finden([Seite(0, [weit_unten], "x.png", "ocr")], "Entnahme") is None


def test_feld_anker_braucht_wortgrenze():
    falsch = Box(0, 0.50, 0.100, 0.60, 0.115, "Datumsangabe: 01.01.2020")
    richtig = Box(0, 0.50, 0.200, 0.60, 0.215, "Datum: 27.03.2025")
    lanr = Box(0, 0.50, 0.300, 0.60, 0.315, "LANR: 688")
    s = [Seite(0, [falsch, richtig, lanr], "x.png", "ocr")]
    assert feld_finden(s, "Datum")[0] == "27.03.2025"
    assert feld_finden(s, "LANR")[0] == "688"


def test_from_dict_lehnt_falsche_form_ab():
    d = minimal().to_dict()
    for kaputt in ({**d, "signatur": "Signaturtext"}, {**d, "unbekannt": 1}, {k: v for k, v in d.items() if k != "bereiche"},
                   {**d, "seitenkopf_bis": "0.1"}, {**d, "einmalig": 1}):
        with pytest.raises(ValueError):
            Vorlage.from_dict(kaputt)
    d2 = minimal().to_dict()
    d2["bereiche"][0]["ende_anker"] = "Ende"
    with pytest.raises(ValueError):
        Vorlage.from_dict(d2)
    d3 = minimal().to_dict()
    d3["bereiche"][0]["spalten"] = ["x"]
    with pytest.raises(ValueError):
        Vorlage.from_dict(d3)


def test_alle_laden_ueberspringt_defekte(tmp_path, caplog):
    speichern(minimal(name="Gut"), tmp_path)
    (tmp_path / "kaputt.json").write_text("{nicht json", encoding="utf-8")
    ungueltig = minimal(name="Schlecht", bereiche=[tabelle(ende_anker=[])]).to_dict()
    (tmp_path / "schlecht.json").write_text(json.dumps(ungueltig), encoding="utf-8")
    with caplog.at_level("WARNING"):
        geladen = alle_laden(tmp_path)
    assert [v.name for v in geladen] == ["Gut"]
    assert "kaputt.json" in caplog.text and "schlecht.json" in caplog.text


def test_bereich_x_grenzen_optional_und_validiert():
    d = minimal().to_dict()
    assert Vorlage.from_dict(d).bereiche[0].x0 == 0.0 and Vorlage.from_dict(d).bereiche[0].x1 == 1.0
    alt = json.loads(json.dumps(d))
    del alt["bereiche"][0]["x0"], alt["bereiche"][0]["x1"]
    b = Vorlage.from_dict(alt).bereiche[0]
    assert (b.x0, b.x1) == (0.0, 1.0)
    d["bereiche"][0]["x0"], d["bereiche"][0]["x1"] = 0.6, 0.4
    assert any("seitlich" in f for f in Vorlage.from_dict(d).validieren())


def test_start_anker_ausserhalb_der_x_grenzen_ist_ungueltig():
    assert tabelle(x0=0.05, x1=0.75).validieren() == []
    # A start box overhanging the frame on the left is allowed (found via start_anker_x, the frame is not widened).
    assert tabelle(x0=0.3, x1=0.75).validieren() == []
    assert any("Start-Text liegt ausserhalb des Rahmens" in f for f in tabelle(x0=0.0, x1=0.08).validieren())
    assert any("Start-Text liegt ausserhalb des Rahmens" in f for f in tabelle(start_anker_x=-0.01).validieren())


def test_bereich_bis_ende_braucht_kein_ende():
    b = Bereich("text", "Bericht", "Befund", [], 0.05, bis_ende=True)
    assert b.validieren() == []


def test_bereich_ohne_ende_meldet_was_zu_tun_ist():
    b = Bereich("text", "Bericht", "Befund", [], 0.05)
    assert any("Ende waehlen" in f and "bis zum Ende des Berichts" in f for f in b.validieren())


def test_vorlage_roundtrip_mit_ausschluss():
    v = Vorlage("T", "L", ["Labor T"], [Bereich("text", "Bericht", "Befund", [], 0.05, bis_ende=True)],
                [Feld("probendatum", "Entnahme")], ausschluesse=[Ausschluss("Patient", "Name", ["Befund"], 0.05, 0.0, 0.6, 0)])
    d = json.loads(json.dumps(v.to_dict()))
    assert Vorlage.from_dict(d) == v and d["ausschluesse"][0]["nur_seite"] == 0


def test_alte_vorlage_ohne_neue_schluessel_laedt():
    d = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    v = Vorlage.from_dict(d)
    assert v.ausschluesse == [] and v.bereiche[0].bis_ende is False


def test_ausschluss_ohne_start_ist_fehler():
    assert any("Start" in f for f in Ausschluss("x", "", [], 0.0).validieren())


def test_ausschluss_grenzen_und_seite():
    assert Ausschluss("x", "Name", [], 0.0, 0.0, 1.0, None).validieren() == []
    assert Ausschluss("x", "Name", [], 0.0, 0.6, 0.4).validieren()
    assert Ausschluss("x", "Name", [], 0.0, 0.0, 1.0, -1).validieren()


def test_bereich_ab_anfang_braucht_keinen_start():
    assert Bereich("text", "Bericht", "", [], 0.0, ab_anfang=True, bis_ende=True).validieren() == []


def test_rolle_hinweis_ist_gueltig():
    b = Bereich("tabelle", "E", "Untersuchung", ["Ende"], 0.06, [Spalte("parameter", 0, 0.4), Spalte("wert", 0.4, 0.6), Spalte("hinweis", 0.6, 1.0)])
    assert b.validieren() == []


def test_kopfzonen_round_trip():
    v = minimal(kopfzonen=[Kopfzone("Patient", 0.12, 0.18, "erste"), Kopfzone("Patient", 0.07, 0.1, "folge")],
                bereiche=[tabelle(), tabelle(titel="Teil 2", nach_vorherigem=True)])
    assert v.validieren() == []
    d = json.loads(json.dumps(v.to_dict()))
    assert Vorlage.from_dict(d) == v
    assert d["kopfzonen"][0] == {"anker": "Patient", "anker_y": 0.12, "bis": 0.18, "seiten": "erste"}
    assert d["bereiche"][1]["nach_vorherigem"] is True and d["bereiche"][0]["nach_vorherigem"] is False
    del d["kopfzonen"][0]["seiten"]
    assert Vorlage.from_dict(d).kopfzonen[0].seiten == "alle"
    for kaputt in ({"quatsch": 1}, {"bis": "0.2"}, {"seiten": 1}):
        d2 = json.loads(json.dumps(v.to_dict()))
        d2["kopfzonen"][0].update(kaputt)
        with pytest.raises(ValueError):
            Vorlage.from_dict(d2)
    d3 = json.loads(json.dumps(v.to_dict()))
    d3["bereiche"][1]["nach_vorherigem"] = 1
    with pytest.raises(ValueError):
        Vorlage.from_dict(d3)
    e = synth_vorlage("labor_e")
    assert Vorlage.from_dict(json.loads(json.dumps(e.to_dict()))) == e and e.validieren() == []
    assert [z.seiten for z in e.kopfzonen] == ["erste", "folge"]


def test_alte_vorlage_ohne_kopfzonen_gleiches_ergebnis(tmp_path):
    for stamm, pdf in (("labor_a_basis", "labor_a_basis"), ("labor_a_gross", "labor_a_gross")):
        d = json.loads((SYNTH_DIR / "vorlagen" / f"{stamm}.json").read_text(encoding="utf-8"))
        assert "kopfzonen" not in d and all("nach_vorherigem" not in b for b in d["bereiche"])
        v = Vorlage.from_dict(d)
        assert v.kopfzonen == [] and not any(b.nach_vorherigem for b in v.bereiche)
        seiten = seiten_extrahieren(SYNTH_DIR / f"{pdf}.pdf", tmp_path / stamm)
        # Without zones the header is the global line on every page, exactly as before.
        assert kopf_je_seite(v, seiten) == {s.nr: v.seitenkopf_bis for s in seiten}
        ex = extrahieren(v, seiten)
        wahr = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))[stamm]
        assert [(z.zellen["parameter"].text, wert_von(z).zahl_text) for z in ex.zeilen if z.art == "ergebnis"] == \
            [(r["parameter"], r["wert"]) for r in wahr["zeilen"]]
        # A zone whose label never appears changes nothing either.
        mit = dataclasses.replace(v, kopfzonen=[Kopfzone("Versichertennummer", 0.1, 0.3, "folge")])
        ex2 = extrahieren(mit, seiten)
        assert ex2.zeilen == ex.zeilen and ex2.aussen == ex.aussen and ex2.funde == ex.funde


def test_kopfzone_unbekannte_seiten_wert_ungueltig():
    fehler = minimal(kopfzonen=[Kopfzone("Patient", 0.12, 0.18, "mitte")]).validieren()
    assert any("mitte" in f for f in fehler), fehler
    for kaputt in (Kopfzone("", 0.12, 0.18), Kopfzone("Patient", 0.12, 1.5), Kopfzone("Patient", 0.3, 0.2),
                   Kopfzone("12.03.1980", 0.12, 0.18)):
        assert minimal(kopfzonen=[kaputt]).validieren(), kaputt


def test_ausschluss_unbekannte_schluessel_und_typ_abgelehnt():
    v = Vorlage("T", "L", ["Labor T"], [Bereich("text", "B", "A", [], 0.0, bis_ende=True)], [Feld("probendatum", "E")])
    d = v.to_dict()
    for kaputt in ({"quatsch": 1}, {"nur_seite": "1"}, {"nur_seite": True}):
        d["ausschluesse"] = [{"titel": "x", "start_anker": "a", "ende_anker": [], **kaputt}]
        with pytest.raises(ValueError):
            Vorlage.from_dict(d)


# --- Phase 3: red font, unit memory, two-column text, graphic sections ---


def _bild(**kw) -> Bereich:
    b = dict(typ="bild", titel="Grafik", start_anker="Verlauf", ende_anker=["Ende"], start_anker_x=0.1)
    b.update(kw)
    return Bereich(**b)


def _text(**kw) -> Bereich:
    b = dict(typ="text", titel="Beurteilung", start_anker="Beurteilung", ende_anker=["Ende"], start_anker_x=0.05)
    b.update(kw)
    return Bereich(**b)


def test_phase3_felder_rundreise():
    v = minimal(rot_als_markierung=False, einheiten={"Ferritin": "ng/ml", "Zink": "µg/dl"}, ohne_einheit=["Quotient"],
                bereiche=[tabelle(), _text(spalten_trenner=0.5), _bild(nur_seite=1, abdeckungen=[[0.1, 0.2, 0.3, 0.4]])])
    assert v.validieren() == []
    d = json.loads(json.dumps(v.to_dict(), ensure_ascii=False))
    assert Vorlage.from_dict(d) == v
    assert d["rot_als_markierung"] is False and d["einheiten"]["Zink"] == "µg/dl"
    assert d["bereiche"][1]["spalten_trenner"] == 0.5 and d["bereiche"][2]["abdeckungen"] == [[0.1, 0.2, 0.3, 0.4]]


def test_phase3_alte_vorlage_laedt_mit_standardwerten():
    d = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    assert "rot_als_markierung" not in d and "einheiten" not in d
    v = Vorlage.from_dict(d)
    assert v.rot_als_markierung is True and v.einheiten == {} and v.ohne_einheit == []
    assert all(b.spalten_trenner is None and b.nur_seite is None and b.abdeckungen == [] for b in v.bereiche)
    assert v.validieren() == []


def test_bild_bereich_ist_gueltig_ohne_spalten():
    assert minimal(bereiche=[_bild()]).validieren() == []


@pytest.mark.parametrize("bereich", [
    _text(spalten_trenner=0.0),
    _text(spalten_trenner=1.0),
    _text(spalten_trenner=1.5),
    tabelle(spalten_trenner=0.5),
    _bild(spalten_trenner=0.5),
    tabelle(nur_seite=0),
    _text(nur_seite=0),
    _bild(nur_seite=-1),
    tabelle(abdeckungen=[[0.1, 0.1, 0.2, 0.2]]),
    _text(abdeckungen=[[0.1, 0.1, 0.2, 0.2]]),
    _bild(abdeckungen=[[0.1, 0.1, 0.2]]),
    _bild(abdeckungen=[[0.3, 0.1, 0.2, 0.2]]),
    _bild(abdeckungen=[[0.1, 0.1, 0.2, 1.2]]),
    _bild(abdeckungen=[[-0.1, 0.1, 0.2, 0.2]]),
])
def test_phase3_ungueltige_bereichsfelder(bereich):
    fehler = minimal(bereiche=[bereich]).validieren()
    assert fehler and all(f.startswith("Bereich '") for f in fehler), fehler


def test_phase3_from_dict_prueft_typen():
    v = minimal(bereiche=[_bild(abdeckungen=[[0.1, 0.1, 0.2, 0.2]])])
    for wo, kaputt in (("v", {"rot_als_markierung": 1}), ("v", {"einheiten": ["x"]}), ("v", {"einheiten": {"A": 1}}),
                       ("v", {"ohne_einheit": "A"}), ("b", {"spalten_trenner": "0.5"}), ("b", {"nur_seite": True}),
                       ("b", {"nur_seite": 1.5}), ("b", {"abdeckungen": [[0.1, "a", 0.2, 0.3]]}),
                       ("b", {"abdeckungen": [0.1, 0.2]}), ("b", {"abdeckungen": [[True, 0.1, 0.2, 0.3]]})):
        d = json.loads(json.dumps(v.to_dict()))
        (d if wo == "v" else d["bereiche"][0]).update(kaputt)
        with pytest.raises(ValueError):
            Vorlage.from_dict(d)


def test_phase3_einheiten_ohne_text_ungueltig():
    assert minimal(einheiten={"": "ng/ml"}).validieren()
    assert minimal(einheiten={"Ferritin": " "}).validieren()
    assert minimal(ohne_einheit=[" "]).validieren()


def test_referenzen_optional_und_rundlauf():
    d = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    assert "referenzen" not in d
    assert Vorlage.from_dict(d).referenzen == {}
    v = minimal(referenzen={"Ferritin": "30 - 400", "Zink": "70-120"})
    assert v.validieren() == []
    d2 = json.loads(json.dumps(v.to_dict(), ensure_ascii=False))
    assert d2["referenzen"] == {"Ferritin": "30 - 400", "Zink": "70-120"}
    assert Vorlage.from_dict(d2) == v
    for kaputt in (["x"], {"A": 1}):
        d3 = dict(d2, referenzen=kaputt)
        with pytest.raises(ValueError):
            Vorlage.from_dict(d3)
    assert minimal(referenzen={"": "1-2"}).validieren()
    assert minimal(referenzen={"Ferritin": " "}).validieren()


def test_kein_messwert_optional_und_rundreise():
    d = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    assert "kein_messwert" not in d
    assert Vorlage.from_dict(d).kein_messwert == []
    v = minimal(kein_messwert=["Diabetes mellitus", "kein diabetes"])
    assert v.validieren() == []
    d2 = json.loads(json.dumps(v.to_dict(), ensure_ascii=False))
    assert d2["kein_messwert"] == ["Diabetes mellitus", "kein diabetes"]
    assert Vorlage.from_dict(d2) == v
    with pytest.raises(ValueError):
        Vorlage.from_dict(dict(d2, kein_messwert="Diabetes"))


def test_kopfzone_beschriftung_knapp_unter_der_linie_gueltig():
    # Scans often have nothing usable above the header line; the wizard then takes a word right below it.
    zone = Kopfzone("Befundbericht", 0.31, 0.28, "erste")
    assert not minimal(kopfzonen=[zone]).validieren()
    verschoben = Seite(0, [Box(0, 0.1, 0.34, 0.5, 0.36, "Befundbericht")], "s.png", "ocr")
    assert zone.treffer(verschoben) == pytest.approx(0.31)  # header ends 0.03 lower, as the label moved
