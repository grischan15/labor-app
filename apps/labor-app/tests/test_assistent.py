"""Wizard page layout (Einteilung) <-> template, on the synthetic reports labor_e, labor_d and labor_a_basis."""
import dataclasses
import json

import pytest

from conftest import SYNTH_DIR
from labor_app.pipeline import vorschlag
from labor_app.pipeline.assistent import (EinteilungUngueltig, abschnitte, einteilung_aus_vorlage, hat_feinarbeit,
                                          vorlage_aus_einteilung)
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.extract import seiten_extrahieren
from labor_app.pipeline.funde import BEREICH
from labor_app.pipeline.tabelle import extrahieren, wert_von
from labor_app.pipeline.vorlage import Ausschluss, Vorlage

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))
VERBOTEN_E = ["Jonas", "Fiktivberg", "21.09.1985", "21.09.85", "1985-09-21"]
VERBOTEN_D = ["Paula", "Wendland", "04.11.1968", "04.11.68", "1968-11-04"]
SPALTEN_E = {"grenzen": [0.05, 0.37, 0.51, 0.62, 0.95], "rollen": ["parameter", "wert", "einheit", "referenz"]}


@pytest.fixture(scope="module")
def laden(tmp_path_factory):
    cache: dict[str, list[Seite]] = {}

    def _laden(stamm: str) -> list[Seite]:
        if stamm not in cache:
            cache[stamm] = seiten_extrahieren(SYNTH_DIR / f"{stamm}.pdf", tmp_path_factory.mktemp(stamm))
        return cache[stamm]

    return _laden


def vorlage_datei(stamm: str) -> Vorlage:
    return Vorlage.from_dict(json.loads((SYNTH_DIR / "vorlagen" / f"{stamm}.json").read_text(encoding="utf-8")))


def st(seite, von, bis, etikett, neu=False):
    return {"seite": seite, "y_von": von, "y_bis": bis, "etikett": etikett, "neu": neu}


def einteilung_e(**aenderungen) -> dict:
    """labor_e as a user would lay it out: tables on pages 1-2, graphic page 3, page 4 table above the interpretation
    text, page 5 product advertising."""
    e = {
        "streifen": [st(0, 0.0, 1.0, "tabellen"), st(1, 0.0, 1.0, "tabellen"), st(2, 0.0, 1.0, "grafik"),
                     st(3, 0.0, 0.2, "tabellen"), st(3, 0.2, 1.0, "text"), st(4, 0.0, 1.0, "weg")],
        "kopf": {"erste": 0.172, "folge": 0.086, "folge_ohne_kopf": [1, 3]},
        "fuss": 0.915,
        "tabellen": [dict(SPALTEN_E), dict(SPALTEN_E)],
        "felder": {"probendatum": {"seite": 0, "x": 0.73, "y": 0.127},
                   "geburtsdatum": {"seite": 0, "x": 0.26, "y": 0.144}},
        "labor": "Fiktivlabor Ostufer", "name": "Fiktivlabor Ostufer Standard",
        "erkennungsmerkmal": ["Fiktivlabor Ostufer"],
        "fussnoten": False,
    }
    e.update(aenderungen)
    return e


def einteilung_d(**aenderungen) -> dict:
    """labor_d: text pages 1-2, tables on pages 3-5, text up to page 14, empty page 15."""
    streifen = [st(i, 0.0, 1.0, "tabellen" if i in (2, 3, 4) else "text") for i in range(14)]
    streifen.append(st(14, 0.0, 1.0, "grafik"))
    e = {
        "streifen": streifen,
        "kopf": {"erste": 0.192, "folge": None, "folge_ohne_kopf": list(range(1, 15))},
        "fuss": 0.95,
        "tabellen": [{"grenzen": [0.05, 0.40, 0.54, 0.70, 0.95], "rollen": ["parameter", "wert", "einheit", "referenz"]}],
        "felder": {"probendatum": {"seite": 0, "x": 0.25, "y": 0.164}, "geburtsdatum": None},
        "labor": "Beispiellabor Darmanalytik", "name": "Beispiellabor Darmanalytik Standard",
        "erkennungsmerkmal": ["Beispiellabor Darmanalytik"],
        "fussnoten": False,
    }
    e.update(aenderungen)
    return e


def ergebnisse(ex):
    return [z for z in ex.zeilen if z.art == "ergebnis" and not z.entfernt]


def test_abschnitte_bilden_folgen_gleicher_etiketten():
    e = einteilung_e()
    ab = abschnitte(e)
    assert [a["etikett"] for a in ab] == ["tabellen", "grafik", "tabellen", "text", "weg"]
    assert [a["tabelle"] for a in ab] == [0, None, 1, None, None]
    assert [len(a["streifen"]) for a in ab] == [2, 1, 1, 1, 1]
    e["streifen"][1]["neu"] = True
    assert [a["tabelle"] for a in abschnitte(e)] == [0, 1, None, 2, None, None]


def test_labor_e_einteilung_ergibt_zwei_tabellen_und_einen_text(laden):
    v, hinweise = vorlage_aus_einteilung(laden("labor_e"), einteilung_e(), VERBOTEN_E)
    assert [b.typ for b in v.bereiche] == ["tabelle", "tabelle", "text"]
    assert [b.nach_vorherigem for b in v.bereiche] == [False, True, True]
    # Fixed titles: a line of the report would travel into every later report of this lab.
    assert [b.titel for b in v.bereiche] == ["Ergebnisse", "Ergebnisse 2", "Erklaertext"]
    erste, zweite, text = v.bereiche
    assert not erste.ab_anfang and erste.start_anker == "Untersuchung" and erste.ende_anker == ["Abbildung 1"]
    assert zweite.start_anker == "Untersuchung" and zweite.ende_anker == ["Befundinterpretation"]
    assert text.start_anker == "Befundinterpretation" and text.ende_anker == ["Produktempfehlungen"]
    assert not text.bis_ende
    assert all(b.x0 == 0.0 and b.x1 == 1.0 for b in v.bereiche)
    assert [(z.seiten, z.bis) for z in v.kopfzonen] == [("erste", 0.172), ("folge", 0.086)]
    assert all(vorschlag.anker_ok(z.anker, VERBOTEN_E) for z in v.kopfzonen)
    assert v.seitenkopf_bis == 0.0 and v.seitenfuss_ab == 0.915
    assert (v.name, v.labor, v.signatur) == ("Fiktivlabor Ostufer Standard", "Fiktivlabor Ostufer",
                                             ["Fiktivlabor Ostufer"])
    # Short date labels like "geb." are fine as field anchors (the date itself never is).
    assert [(f.rolle, f.anker) for f in v.felder] == [("probendatum", "Entnahme"), ("geburtsdatum", "geb.")]
    assert not any(h["schritt"] == 4 for h in hinweise)
    assert v.validieren() == []


def test_labor_e_extraktion_aus_wizard_vorlage(laden):
    seiten = laden("labor_e")
    v, _ = vorlage_aus_einteilung(seiten, einteilung_e(), VERBOTEN_E)
    ex = extrahieren(v, seiten)
    zeilen = ergebnisse(ex)
    assert [(z.zellen["parameter"].text, wert_von(z).zahl_text) for z in zeilen] == \
        [(r["parameter"], r["wert"]) for r in WAHR["labor_e"]["zeilen"]]
    alt = ergebnisse(extrahieren(vorlage_datei("labor_e"), seiten))
    assert [z.zellen["parameter"].text for z in zeilen] == [z.zellen["parameter"].text for z in alt]
    texte = " ".join(c.text for z in ex.zeilen for c in z.zellen.values()).lower()
    for pii in WAHR["labor_e"]["pii"]:
        assert pii.lower() not in texte, pii
    assert "produktempfehlungen" not in texte
    assert [f.meldung for f in ex.funde] == []


def test_erste_reihe_mit_name_wird_kein_anker(laden):
    seiten = laden("labor_e")
    # The line sits above the patient block: name and birth date lie below it.
    e = einteilung_e(kopf={"erste": 0.115, "folge": 0.086, "folge_ohne_kopf": [1, 3]})
    v, hinweise = vorlage_aus_einteilung(seiten, e, VERBOTEN_E)
    dump = json.dumps(v.to_dict(), ensure_ascii=False).lower()
    for pii in ("jonas", "fiktivberg", "21.09.1985", "e-2026-31415"):
        assert pii not in dump, pii
    assert any(h["schritt"] == 2 for h in hinweise)


def test_start_ueberspringt_persoenliche_reihe():
    def box(y, x0, x1, text, seite=0):
        return Box(seite, x0, y, x1, y + 0.012, text)

    boxen = [box(0.05, 0.1, 0.4, "Einleitung zum Bericht"), box(0.08, 0.1, 0.6, "Allgemeiner Text ohne Daten"),
             box(0.20, 0.1, 0.3, "Paula Probe"), box(0.20, 0.4, 0.5, "01.02.1980"),
             box(0.23, 0.1, 0.5, "Auswertung der Werte"), box(0.26, 0.1, 0.6, "Erklaerung in ganzen Saetzen"),
             box(0.29, 0.1, 0.6, "Probenahme: 03.04.2026")]
    seiten = [Seite(0, boxen, "", "text")]
    e = {"streifen": [st(0, 0.0, 0.15, "weg"), st(0, 0.15, 1.0, "text")],
         "kopf": {"erste": None, "folge": None, "folge_ohne_kopf": []}, "fuss": 1.0, "tabellen": [],
         "felder": {"probendatum": {"seite": 0, "x": 0.3, "y": 0.296}, "geburtsdatum": None},
         "labor": "Testlabor", "name": "Testlabor Standard", "erkennungsmerkmal": ["Einleitung zum Bericht"]}
    v, hinweise = vorlage_aus_einteilung(seiten, e, ["Paula", "Probe", "01.02.1980"])
    (text,) = v.bereiche
    assert text.start_anker == "Auswertung der Werte" and not text.ab_anfang and text.bis_ende
    assert any(h["schritt"] == 2 for h in hinweise)
    assert "paula" not in json.dumps(v.to_dict()).lower()


def test_nur_persoenliches_danach_ist_fehler():
    """Left-out content after the last text that holds only patient data gives no safe end: no template at all,
    instead of the text running on to the end of the report and taking the left-out data with it."""
    def box(y, x0, x1, text):
        return Box(0, x0, y, x1, y + 0.012, text)

    boxen = [box(0.05, 0.1, 0.4, "Einleitung zum Bericht"), box(0.08, 0.1, 0.6, "Allgemeiner Text ohne Daten"),
             box(0.11, 0.1, 0.6, "Probenahme: 03.04.2026"),
             box(0.60, 0.1, 0.3, "Paula Probe"), box(0.63, 0.1, 0.3, "01.02.1980")]
    seiten = [Seite(0, boxen, "", "text")]
    e = {"streifen": [st(0, 0.0, 0.5, "text"), st(0, 0.5, 1.0, "weg")],
         "kopf": {"erste": None, "folge": None, "folge_ohne_kopf": []}, "fuss": 1.0, "tabellen": [],
         "felder": {"probendatum": {"seite": 0, "x": 0.3, "y": 0.116}, "geburtsdatum": None},
         "labor": "Testlabor", "name": "Testlabor Standard", "erkennungsmerkmal": ["Einleitung zum Bericht"]}
    with pytest.raises(EinteilungUngueltig) as fehler:
        vorlage_aus_einteilung(seiten, e, ["Paula", "Probe", "01.02.1980"])
    assert [f["schritt"] for f in fehler.value.fehler] == [1]
    for f in fehler.value.fehler:
        assert "paula" not in f["text"].lower()
        for wort in ("Anker", "Bereich", "Signatur", "Box", "Rolle"):
            assert wort not in f["text"]
    # Without the left-out personal part the same text simply runs to the end.
    e["streifen"] = [st(0, 0.0, 1.0, "text")]
    seiten_ohne = [Seite(0, boxen[:3], "", "text")]
    v, _ = vorlage_aus_einteilung(seiten_ohne, e, ["Paula", "Probe", "01.02.1980"])
    assert v.bereiche[0].bis_ende


def test_offene_spalte_wird_ignorieren(laden):
    offen = {"grenzen": SPALTEN_E["grenzen"], "rollen": ["parameter", "wert", None, "referenz"]}
    v, _ = vorlage_aus_einteilung(laden("labor_e"), einteilung_e(tabellen=[offen, dict(SPALTEN_E)]), VERBOTEN_E)
    assert [s.rolle for s in v.bereiche[0].spalten] == ["parameter", "wert", "ignorieren", "referenz"]
    assert [s.rolle for s in v.bereiche[1].spalten] == ["parameter", "wert", "einheit", "referenz"]
    assert [(s.x0, s.x1) for s in v.bereiche[0].spalten] == [(0.05, 0.37), (0.37, 0.51), (0.51, 0.62), (0.62, 0.95)]


def test_ab_dieser_seite_andere_spalten(laden):
    e = einteilung_d()
    e["streifen"][3]["neu"] = True  # page 4: from here on other columns
    zweite = {"grenzen": [0.05, 0.40, 0.54, 0.95], "rollen": ["parameter", "wert", None]}
    e["tabellen"] = [e["tabellen"][0], zweite]
    v, _ = vorlage_aus_einteilung(laden("labor_d"), e, VERBOTEN_D)
    assert [b.typ for b in v.bereiche] == ["text", "tabelle", "tabelle", "text"]
    _, tab1, tab2, text = v.bereiche
    assert [s.rolle for s in tab1.spalten] == ["parameter", "wert", "einheit", "referenz"]
    assert [s.rolle for s in tab2.spalten] == ["parameter", "wert", "ignorieren"]
    assert tab1.ende_anker == [tab2.start_anker] and tab2.nach_vorherigem
    assert v.bereiche[0].ab_anfang and text.bis_ende
    # The intro text ends at the table start or - since the tables consume it first - at the text after them.
    assert v.bereiche[0].ende_anker == [tab1.start_anker, text.start_anker]
    assert hat_feinarbeit(v)  # more than one end text always counts as fine work (spec 7.5)
    ex = extrahieren(v, laden("labor_d"))
    # Only the dropped reference column of the second table is a check point (numbers left out), no section problem.
    assert [f.meldung for f in ex.funde if f.art == BEREICH] == []
    assert ex.funde and all(f.seite in (3, 4) and "ignorierter Spalte" in f.meldung for f in ex.funde)
    assert {z.seite for z in ergebnisse(ex) if z.abschnitt == 1} == {2}
    assert {z.seite for z in ergebnisse(ex) if z.abschnitt == 2} == {3, 4}
    assert len(ergebnisse(ex)) == len(WAHR["labor_d"]["zeilen"])
    assert {z.seite for z in ex.zeilen if z.abschnitt == 0} == {0, 1}
    assert {z.seite for z in ex.zeilen if z.abschnitt == 3} == set(range(5, 14))
    texte = " ".join(c.text for z in ex.zeilen for c in z.zellen.values()).lower()
    assert "wendland" not in texte


def test_basis_ausschluesse_bleiben(laden):
    basis = dataclasses.replace(vorlage_datei("labor_e"), fussnoten_marker=True,
                                ausschluesse=[Ausschluss("Abbildung", "Abbildung 1", [], 0.13, 0.0, 1.0, 2)])
    e = einteilung_e()
    del e["fussnoten"]  # no choice in the layout: the template's setting stays
    v, _ = vorlage_aus_einteilung(laden("labor_e"), e, VERBOTEN_E, basis=basis)
    assert v.ausschluesse == basis.ausschluesse
    assert v.fussnoten_marker
    aus, _ = vorlage_aus_einteilung(laden("labor_e"), einteilung_e(fussnoten=False), VERBOTEN_E, basis=basis)
    assert not aus.fussnoten_marker  # an explicit choice wins


def test_fehlendes_probendatum_ist_fehler_schritt_4(laden):
    e = einteilung_e(felder={"probendatum": None, "geburtsdatum": None})
    with pytest.raises(EinteilungUngueltig) as fehler:
        vorlage_aus_einteilung(laden("labor_e"), e, VERBOTEN_E)
    assert any(f["schritt"] == 4 for f in fehler.value.fehler)
    for f in fehler.value.fehler:
        for wort in ("Anker", "Bereich", "Signatur", "Box", "Rolle"):
            assert wort not in f["text"]


def test_fehlende_spalte_wert_ist_fehler_schritt_3(laden):
    ohne_wert = {"grenzen": SPALTEN_E["grenzen"], "rollen": ["parameter", None, "einheit", "referenz"]}
    with pytest.raises(EinteilungUngueltig) as fehler:
        vorlage_aus_einteilung(laden("labor_e"), einteilung_e(tabellen=[ohne_wert, dict(SPALTEN_E)]), VERBOTEN_E)
    assert [f["schritt"] for f in fehler.value.fehler] == [3]


def test_erkennungsmerkmal_mit_name_ist_fehler_schritt_5(laden):
    with pytest.raises(EinteilungUngueltig) as fehler:
        vorlage_aus_einteilung(laden("labor_e"), einteilung_e(erkennungsmerkmal=["FIKTIVBERG, Jonas"]), VERBOTEN_E)
    assert [f["schritt"] for f in fehler.value.fehler] == [5]


def test_akzeptiert_wird_gefiltert_uebernommen_und_zurueckgegeben(laden):
    seiten = laden("labor_e")
    e = einteilung_e(akzeptiert=["bereich|werte_nach_ende|t0", "einheit|sammel|t1", "datum|probendatum", "Fiktivberg",
                                 "bereich|x|y|z", 5, "datum|probendatum"])
    v, _ = vorlage_aus_einteilung(seiten, e, VERBOTEN_E)
    assert v.akzeptiert == ["bereich|werte_nach_ende|t0", "einheit|sammel|t1", "datum|probendatum"]
    assert einteilung_aus_vorlage(v, seiten, VERBOTEN_E)["akzeptiert"] == v.akzeptiert
    # without the entry the template being changed keeps its own, an empty list clears them
    assert vorlage_aus_einteilung(seiten, einteilung_e(), VERBOTEN_E, basis=v)[0].akzeptiert == v.akzeptiert
    assert vorlage_aus_einteilung(seiten, einteilung_e(akzeptiert=[]), VERBOTEN_E, basis=v)[0].akzeptiert == []


def test_hinweise_tragen_seite_und_ausschnitt_wo_bekannt(laden):
    seiten = laden("labor_e")
    _, hinweise = vorlage_aus_einteilung(seiten, einteilung_e(), VERBOTEN_E)
    for h in hinweise:
        assert {"schritt", "text"} <= set(h) and set(h) <= {"schritt", "text", "seite", "bbox", "regel"}
        if "bbox" in h:
            assert "seite" in h and len(h["bbox"]) == 4


def _vergleich(v: Vorlage):
    return ([b.typ for b in v.bereiche], [[(s.rolle, s.x0, s.x1) for s in b.spalten] for b in v.bereiche],
            [(f.rolle, f.anker) for f in v.felder])


def test_round_trip_einteilung_aus_vorlage(laden):
    seiten = laden("labor_e")
    v, _ = vorlage_aus_einteilung(seiten, einteilung_e(), VERBOTEN_E)
    e2 = einteilung_aus_vorlage(v, seiten, VERBOTEN_E)
    assert e2["kopf"] == {"erste": 0.172, "folge": 0.086, "folge_ohne_kopf": [1, 3]}
    assert [s["seite"] for s in e2["streifen"]] == [0, 1, 2, 3, 3, 4]
    v2, _ = vorlage_aus_einteilung(seiten, e2, VERBOTEN_E)
    assert _vergleich(v2) == _vergleich(v)
    assert [(b.start_anker, b.ende_anker, b.ab_anfang, b.bis_ende) for b in v2.bereiche] == \
        [(b.start_anker, b.ende_anker, b.ab_anfang, b.bis_ende) for b in v.bereiche]
    assert [(z.anker, z.seiten) for z in v2.kopfzonen] == [(z.anker, z.seiten) for z in v.kopfzonen]
    # A hand-made template: same section types and columns after the round trip.
    hand = vorlage_datei("labor_e")
    v3, _ = vorlage_aus_einteilung(seiten, einteilung_aus_vorlage(hand, seiten, VERBOTEN_E), VERBOTEN_E)
    assert _vergleich(v3)[:2] == _vergleich(hand)[:2]
    assert ergebnisse(extrahieren(v3, seiten)) == ergebnisse(extrahieren(v, seiten))


def test_round_trip_text_vor_tabelle(laden):
    seiten = laden("labor_d")
    v, _ = vorlage_aus_einteilung(seiten, einteilung_d(), VERBOTEN_D)
    e2 = einteilung_aus_vorlage(v, seiten, VERBOTEN_D)
    assert [(a["etikett"], [s["seite"] for s in a["streifen"]]) for a in abschnitte(e2)] == \
        [("text", [0, 1]), ("tabellen", [2, 3, 4]), ("text", list(range(5, 14))), ("grafik", [14])]
    v2, _ = vorlage_aus_einteilung(seiten, e2, VERBOTEN_D)
    # A field the template lacks comes back as the app's suggestion; everything the template had stays.
    assert _vergleich(v2)[:2] == _vergleich(v)[:2] and set(_vergleich(v)[2]) <= set(_vergleich(v2)[2])
    assert [(b.start_anker, b.ende_anker, b.bis_ende) for b in v2.bereiche] == \
        [(b.start_anker, b.ende_anker, b.bis_ende) for b in v.bereiche]


def test_hat_feinarbeit(laden):
    a = vorlage_datei("labor_a_basis")
    assert not hat_feinarbeit(a)
    schmal = dataclasses.replace(a, bereiche=[dataclasses.replace(a.bereiche[0], x1=0.6)])
    assert hat_feinarbeit(schmal)
    zwei_enden = dataclasses.replace(a, bereiche=[dataclasses.replace(a.bereiche[0], ende_anker=["A", "B"])])
    assert hat_feinarbeit(zwei_enden)
    assert hat_feinarbeit(vorlage_datei("labor_e"))  # own title "Ergebnisse Teil 2"
    v, _ = vorlage_aus_einteilung(laden("labor_e"), einteilung_e(), VERBOTEN_E)
    assert not hat_feinarbeit(v)
    # Several end texts count even in the wizard's own text-before-table pattern (first end = next start).
    tab = v.bereiche[0]
    text_davor = dataclasses.replace(v.bereiche[2], titel="Bericht", start_anker="", ab_anfang=True,
                                     nach_vorherigem=False, bis_ende=False,
                                     ende_anker=[tab.start_anker, "Produktempfehlungen"])
    assert hat_feinarbeit(dataclasses.replace(v, bereiche=[text_davor, *v.bereiche]))
    # Overlap with different starts: a text over the whole report and a table with its own start inside it.
    ganz = dataclasses.replace(text_davor, ende_anker=[], bis_ende=True)
    innen = dataclasses.replace(tab, nach_vorherigem=False)
    assert hat_feinarbeit(dataclasses.replace(v, bereiche=[ganz, innen]))
    assert hat_feinarbeit(dataclasses.replace(v, bereiche=[innen, ganz]))
    # Overlap with different starts and finite ends: two wide texts with standard titles end at the same text, so the
    # first one runs over the start of the second one.
    t1 = dataclasses.replace(v.bereiche[2], titel="Erklaertext", start_anker="Einleitung", nach_vorherigem=False,
                             ende_anker=["Produktempfehlungen"], bis_ende=False, ab_anfang=False)
    t2 = dataclasses.replace(t1, titel="Erklaertext 2", start_anker="Befundinterpretation",
                             nach_vorherigem=True)
    assert hat_feinarbeit(dataclasses.replace(v, bereiche=[t1, t2]))
    # The same: the first text ends only at the start of the section after its neighbour.
    t3 = dataclasses.replace(t1, titel="Erklaertext 3", start_anker="Ausblick", ende_anker=[], bis_ende=True)
    t1_weit = dataclasses.replace(t1, ende_anker=["Ausblick"])
    t2_kurz = dataclasses.replace(t2, ende_anker=["Ausblick"])
    assert not hat_feinarbeit(dataclasses.replace(v, bereiche=[dataclasses.replace(t1, ende_anker=[
        "Befundinterpretation"]), t2_kurz, t3]))
    assert hat_feinarbeit(dataclasses.replace(v, bereiche=[t1_weit, t2_kurz, t3]))


def test_rueckweg_leere_zwischenseite_ist_grafik():
    # One text section over pages 1-3 with an empty page 2: page 2 is a graphic page, not part of the section.
    from labor_app.pipeline.vorlage import Bereich

    def box(seite, y, text):
        return Box(seite, 0.1, y, 0.8, y + 0.012, text)

    seiten = [Seite(0, [box(0, 0.1, "Einleitung zum Bericht"), box(0, 0.2, "Erster Absatz mit Text")], "", "text"),
              Seite(1, [], "", "text"),
              Seite(2, [box(2, 0.1, "Weiterer Absatz mit Text"), box(2, 0.2, "Letzter Absatz mit Text")], "", "text")]
    v = Vorlage("Test", "Testlabor", ["Einleitung zum Bericht"],
                [Bereich("text", "Bericht", "", [], 0.0, [], 0.0, 1.0, bis_ende=True, ab_anfang=True)])
    e = einteilung_aus_vorlage(v, seiten, [])
    assert [(s["seite"], s["etikett"]) for s in e["streifen"]] == [(0, "text"), (1, "grafik"), (2, "text")]


def test_tabelle_am_berichtsanfang_beginnt_an_der_kopfzeile_und_geb_ist_feld(laden):
    # Integration finding: a table that opens the report must consume its header row (no stray text line for Claude),
    # and the short label 'geb.:' must still teach the birth date.
    seiten = laden("labor_e")
    v, hinweise = vorlage_aus_einteilung(seiten, einteilung_e(), VERBOTEN_E)
    erste = v.bereiche[0]
    assert erste.typ == "tabelle" and not erste.ab_anfang and erste.start_anker.startswith("Untersuchung")
    assert ("geburtsdatum", "geb.") in [(f.rolle, f.anker) for f in v.felder]
    assert not any(h["schritt"] == 4 for h in hinweise)
    texte = [z for z in extrahieren(v, seiten).zeilen if "wert" not in z.zellen]
    assert not any("Ergebnis" in " ".join(c.text for c in z.zellen.values()) and "Einheit" in
                   " ".join(c.text for c in z.zellen.values()) for z in texte)


def test_feld_beschriftung_und_datum_ohne_doppelpunkt():
    from labor_app.pipeline.assistent import _feld_anker
    box = Box(0, 0.6, 0.1, 0.9, 0.112, "Probenabnahme am 01.02.2026")
    anker, gefunden = _feld_anker([Seite(0, [box], "", "text")], {"seite": 0, "x": 0.75, "y": 0.106})
    assert anker == "Probenabnahme am" and gefunden is box


def test_laborname_mit_namen_der_person_ist_fehler(laden):
    with pytest.raises(EinteilungUngueltig) as err:
        vorlage_aus_einteilung(laden("labor_e"), einteilung_e(labor="Praxis Fiktivberg"), VERBOTEN_E)
    assert any(f["schritt"] == 5 and "Laborname" in f["text"] for f in err.value.fehler)


def test_anker_mit_ocr_fehler_im_namen_wird_abgelehnt():
    # One OCR slip or a torn name must not make patient data an anchor (same tolerance as the release check).
    assert not vorschlag.anker_ok("Fiktivbreg Jonas", VERBOTEN_E)
    assert not vorschlag.anker_ok("Fiktiv berg", VERBOTEN_E)
    assert vorschlag.anker_ok("Befundinterpretation", VERBOTEN_E)


def test_weg_zeile_ohne_feste_grenze_ist_fehler():
    # The left-out part starts with a bare order number: the text section would run over it -> error, not a hint.
    def box(y, text):
        return Box(0, 0.1, y, 0.8, y + 0.012, text)

    boxen = [box(0.10, "Einleitung des Berichts"), box(0.13, "Erklaerung in ganzen Saetzen"),
             box(0.30, "12345678"), box(0.33, "Werbung fuer Praeparate")]
    seiten = [Seite(0, boxen, "", "text")]
    e = {"streifen": [st(0, 0.0, 0.25, "text"), st(0, 0.25, 1.0, "weg")],
         "kopf": {"erste": None, "folge": None, "folge_ohne_kopf": []}, "fuss": 1.0, "tabellen": [],
         "felder": {"probendatum": None, "geburtsdatum": None},
         "labor": "Testlabor", "name": "Testlabor Standard", "erkennungsmerkmal": ["Einleitung des Berichts"]}
    with pytest.raises(EinteilungUngueltig) as err:
        vorlage_aus_einteilung(seiten, e, [])
    assert any(f["schritt"] == 1 and "weggelassene Teil" in f["text"] for f in err.value.fehler)


def einteilung_e_bild(**aenderungen) -> dict:
    """labor_e with the graphic page 3 laid out as a graphic area (the user agreed to the suggestion)."""
    e = einteilung_e()
    e["streifen"][2] = st(2, 0.0, 1.0, "tabellen", neu=True)
    e["streifen"][3] = st(3, 0.0, 0.2, "tabellen", neu=True)
    e["tabellen"] = [dict(SPALTEN_E), {"typ": "bild", "grenzen": [0.05, 0.95], "nur_seite": 2,
                                       "abdeckungen": [[0.1, 0.1, 0.4, 0.3]]}, dict(SPALTEN_E)]
    e.update(aenderungen)
    return e


def test_grafik_etikett_bleibt_verworfen_und_bringt_nur_einen_vorschlag(laden):
    seiten = laden("labor_d")
    v, _ = vorlage_aus_einteilung(seiten, einteilung_d(), VERBOTEN_D)
    assert "bild" not in [b.typ for b in v.bereiche]  # no area without the user's consent
    erwartet = [{"seite": 14, "y_von": 0.0, "y_bis": 1.0, "als_bild_moeglich": True, "grenzen": [0.0, 1.0]}]
    e2 = einteilung_aus_vorlage(v, seiten, VERBOTEN_D)
    assert e2["grafik_vorschlaege"] == erwartet
    assert [s["etikett"] for s in e2["streifen"] if s["seite"] == 14] == ["grafik"]
    v2, _ = vorlage_aus_einteilung(seiten, e2, VERBOTEN_D)
    assert "bild" not in [b.typ for b in v2.bereiche]
    assert vorschlag.einteilung_vorschlag(seiten, VERBOTEN_D)["grafik_vorschlaege"] == erwartet


def test_bild_bereich_aus_einteilung_und_rundreise(laden):
    seiten = laden("labor_e")
    v, _ = vorlage_aus_einteilung(seiten, einteilung_e_bild(), VERBOTEN_E)
    bilder = [b for b in v.bereiche if b.typ == "bild"]
    assert len(bilder) == 1 and v.validieren() == []
    b = bilder[0]
    assert (b.titel, b.x0, b.x1, b.nur_seite, b.abdeckungen, b.spalten) == \
        ("Grafik", 0.05, 0.95, 2, [[0.1, 0.1, 0.4, 0.3]], [])
    e2 = einteilung_aus_vorlage(v, seiten, VERBOTEN_E)
    bild2 = [t for t in e2["tabellen"] if t.get("typ") == "bild"]
    assert bild2 == [{"typ": "bild", "grenzen": [0.05, 0.95], "nur_seite": 2, "abdeckungen": [[0.1, 0.1, 0.4, 0.3]]}]
    v2, _ = vorlage_aus_einteilung(seiten, e2, VERBOTEN_E)
    assert [(x.typ, x.x0, x.x1, x.nur_seite, x.abdeckungen) for x in v2.bereiche] == \
        [(x.typ, x.x0, x.x1, x.nur_seite, x.abdeckungen) for x in v.bereiche]
    assert not hat_feinarbeit(v)


def test_bild_ohne_rahmen_ist_fehler_schritt_3(laden):
    e = einteilung_e_bild()
    e["tabellen"][1] = {"typ": "bild", "grenzen": [0.5]}
    with pytest.raises(EinteilungUngueltig) as f:
        vorlage_aus_einteilung(laden("labor_e"), e, VERBOTEN_E)
    assert f.value.fehler[0]["schritt"] == 3


def test_zweispaltig_und_rot_rundreise(laden):
    seiten = laden("labor_e")
    e = einteilung_e(texte=[{"spalten_trenner": 0.5}], rot_als_markierung=False)
    v, _ = vorlage_aus_einteilung(seiten, e, VERBOTEN_E)
    text = [b for b in v.bereiche if b.typ == "text"][0]
    assert text.spalten_trenner == 0.5 and v.rot_als_markierung is False
    e2 = einteilung_aus_vorlage(v, seiten, VERBOTEN_E)
    assert e2["texte"][0]["spalten_trenner"] == 0.5 and e2["rot_als_markierung"] is False
    v2, _ = vorlage_aus_einteilung(seiten, e2, VERBOTEN_E)
    assert [b.spalten_trenner for b in v2.bereiche] == [b.spalten_trenner for b in v.bereiche]
    assert v2.rot_als_markierung is False
    # Without the entries: no divider, red marking on (old layouts keep working).
    v3, _ = vorlage_aus_einteilung(seiten, einteilung_e(), VERBOTEN_E)
    assert all(b.spalten_trenner is None for b in v3.bereiche) and v3.rot_als_markierung is True


def test_trenner_ausserhalb_der_seite_ist_fehler_schritt_3(laden):
    with pytest.raises(EinteilungUngueltig) as f:
        vorlage_aus_einteilung(laden("labor_e"), einteilung_e(texte=[{"spalten_trenner": 1.5}]), VERBOTEN_E)
    assert any(h["schritt"] == 3 for h in f.value.fehler)


def _kopftabelle():
    # synthetic header table as some labs print it: labels in one row, the values right below them
    return Seite(0, [
        Box(0, 0.08, 0.200, 0.18, 0.212, "Kostentraeger:"), Box(0, 0.22, 0.200, 0.36, 0.212, "Abnahmedatum/-zeit"),
        Box(0, 0.43, 0.200, 0.53, 0.212, "Eingangsdatum"), Box(0, 0.60, 0.200, 0.70, 0.212, "Berichtsdatum"),
        Box(0, 0.08, 0.214, 0.11, 0.226, "PR"), Box(0, 0.22, 0.214, 0.33, 0.226, "19.08.26 07:08"),
        Box(0, 0.43, 0.214, 0.54, 0.226, "19.08.26 08:09"), Box(0, 0.60, 0.214, 0.71, 0.226, "19.08.26 10:42"),
    ], "", "text")


def test_feld_beschriftung_ueber_dem_datum():
    from labor_app.pipeline.assistent import _felder
    from labor_app.pipeline.vorlage import feld_finden
    seiten = [_kopftabelle()]
    felder, hinweise, fehler = _felder(seiten, {"felder": {"probendatum": {"seite": 0, "x": 0.27, "y": 0.22},
                                                          "befunddatum": {"seite": 0, "x": 0.65, "y": 0.22}}}, [])
    assert not fehler and not hinweise
    anker = {f.rolle: f.anker for f in felder}
    # the left neighbour "PR" is a value, not a label: the label above wins because it leads back to the date
    assert anker["probendatum"] != "PR" and "Abnahme" in anker["probendatum"]
    assert "Bericht" in anker["befunddatum"]
    # next report: the value is found below the label, not the neighbouring label on its right
    assert feld_finden(seiten, anker["probendatum"])[0] == "19.08.26 07:08"
    assert feld_finden(seiten, anker["befunddatum"])[0] == "19.08.26 10:42"


def test_feld_beschriftung_unter_dem_datum():
    from labor_app.pipeline.assistent import _felder
    from labor_app.pipeline.vorlage import feld_finden
    seiten = [Seite(0, [Box(0, 0.20, 0.500, 0.32, 0.512, "01.02.2026"),
                        Box(0, 0.20, 0.514, 0.34, 0.526, "Datum der Entnahme")], "", "text")]
    felder, _, fehler = _felder(seiten, {"felder": {"probendatum": {"seite": 0, "x": 0.25, "y": 0.506}}}, [])
    assert not fehler and [(f.rolle, f.anker) for f in felder] == [("probendatum", "Datum der Entnahme")]
    assert feld_finden(seiten, "Datum der Entnahme")[0] == "01.02.2026"


def test_feld_links_beschriftung_schlaegt_wert_darueber():
    # key/value list: a plain left label still wins over the previous row's value standing right above the date
    from labor_app.pipeline.assistent import _felder
    seiten = [Seite(0, [Box(0, 0.10, 0.300, 0.20, 0.312, "Material"), Box(0, 0.40, 0.300, 0.48, 0.312, "Serum"),
                        Box(0, 0.10, 0.316, 0.25, 0.328, "Probenentnahme"),
                        Box(0, 0.40, 0.316, 0.52, 0.328, "01.02.2026")], "", "text")]
    felder, _, fehler = _felder(seiten, {"felder": {"probendatum": {"seite": 0, "x": 0.45, "y": 0.322}}}, [])
    assert not fehler and [f.anker for f in felder] == ["Probenentnahme"]


def test_feld_unter_beschriftung_nur_mit_datum():
    # below/above only counts with a date in it; otherwise the right neighbour stays as before
    from labor_app.pipeline.vorlage import feld_finden
    s = [Seite(0, [Box(0, 0.10, 0.10, 0.20, 0.112, "Eingang"), Box(0, 0.10, 0.114, 0.20, 0.126, "Labor Nord"),
                   Box(0, 0.30, 0.10, 0.40, 0.112, "unbekannt")], "", "text")]
    assert feld_finden(s, "Eingang")[0] == "unbekannt"
