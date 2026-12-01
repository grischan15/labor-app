"""Wizard backend (T5): header/footer kinds learned per page, tapped box labels, boxes "only here", one report
without a template. Synthetic pages only."""
import pytest

from labor_app.pipeline.assistent import EinteilungUngueltig
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.schwaerz_assistent import (einteilung_aus_vorlage, einzel_aus_einteilung, kasten_lesen,
                                                   raender_lernen, tabellen_einteilung_ergaenzen,
                                                   vorlage_aus_einteilung, vorschau_flaechen)
from labor_app.pipeline.schwaerzung import SchwaerzVorlage, Seitenrand, rand_je_seite
from test_schwaerz_assistent import einteilung, seiten_bauen

VERBOTEN = ["Greta", "Fiktivhain", "14.03.1979", "14.03.79", "1979-03-14"]


def seite(nr: int, *boxen: tuple) -> Seite:
    return Seite(nr, [Box(nr, *b) for b in boxen], f"seite_{nr + 1}.png", "text")


def kopf_seite(nr: int, titel: str) -> Seite:
    return seite(nr, (0.05, 0.02, 0.40, 0.04, titel), (0.05, 0.50, 0.30, 0.52, "Natrium 140 mmol/l"))


def sorten(raender: list[Seitenrand], art: str) -> list[Seitenrand]:
    return [r for r in raender if r.art == art]


def vorlage_mit(raender: list[Seitenrand]) -> SchwaerzVorlage:
    return SchwaerzVorlage("", "", [], [], raender=raender)


def test_unveraenderte_seiten_eine_sorte():
    seiten = [kopf_seite(0, "Befundbericht"), *(kopf_seite(n, "Fortsetzung") for n in (1, 2, 3))]
    raender, hinweise = raender_lernen(seiten, [0.3, 0.08, 0.08, 0.08], [1.0] * 4, VERBOTEN)
    koepfe = sorten(raender, "kopf")
    assert [(r.grenze, r.anker) for r in koepfe] == [(0.3, "Befundbericht"), (0.08, "Fortsetzung")]
    assert sorten(raender, "fuss") == []  # no footer at all: nothing to learn
    v = vorlage_mit(raender)
    lagen = [rand_je_seite(v, s) for s in seiten]
    assert [lage.kopf for lage in lagen] == pytest.approx([0.3, 0.08, 0.08, 0.08])
    assert all(lage.kopf_erkannt for lage in lagen)
    assert hinweise == []


def test_grosser_kopf_wieder_auf_seite3():
    seiten = [kopf_seite(0, "Befundbericht"), kopf_seite(1, "Fortsetzung"), kopf_seite(2, "Befundbericht"),
              kopf_seite(3, "Fortsetzung")]
    raender, _ = raender_lernen(seiten, [0.3, 0.08, 0.3, 0.08], [1.0] * 4, VERBOTEN)
    koepfe = sorten(raender, "kopf")
    assert len(koepfe) == 2 and koepfe[0].grenze == 0.3 and koepfe[0].anker == "Befundbericht"
    v = vorlage_mit(raender)
    assert rand_je_seite(v, seiten[2]).kopf == pytest.approx(0.3)
    assert rand_je_seite(v, seiten[3]).kopf == pytest.approx(0.08)


def test_nicht_unterscheidbar_zusammengelegt():
    seiten = [seite(0, (0.05, 0.02, 0.40, 0.04, "Laborbefund")), seite(1, (0.05, 0.02, 0.40, 0.04, "Laborbefund"))]
    raender, hinweise = raender_lernen(seiten, [0.3, 0.08], [1.0, 1.0], VERBOTEN)
    (kopf,) = sorten(raender, "kopf")
    assert kopf.grenze == 0.3  # the larger margin wins: more black, never less
    assert any(h["schritt"] == 1 and "nicht unterscheiden" in h["text"] for h in hinweise)
    v = vorlage_mit(raender)
    assert [rand_je_seite(v, s).kopf for s in seiten] == pytest.approx([0.3, 0.3])


def test_kein_kopf_oberste_zeile():
    seiten = [kopf_seite(0, "Befundbericht"), seite(1, (0.05, 0.10, 0.30, 0.12, "Kalium 4.1 mmol/l"),
                                                     (0.05, 0.50, 0.30, 0.52, "Calcium 2.3 mmol/l"))]
    raender, _ = raender_lernen(seiten, [0.3, 0.0], [1.0, 1.0], VERBOTEN)
    koepfe = sorten(raender, "kopf")
    assert [(r.grenze, r.anker) for r in koepfe] == [(0.3, "Befundbericht"), (0.0, "Kalium")]
    assert koepfe[1].anker_y == pytest.approx(0.10)
    lage = rand_je_seite(vorlage_mit(raender), seiten[1])
    assert lage.kopf == 0 and lage.kopf_erkannt


def test_kein_fuss_unterste_zeile():
    seiten = [seite(0, (0.05, 0.40, 0.30, 0.42, "Natrium 140 mmol/l"),
                    (0.05, 0.92, 0.60, 0.94, "Laborgemeinschaft Musterstadt")),
              seite(1, (0.05, 0.40, 0.30, 0.42, "Kalium 4.1 mmol/l"), (0.05, 0.70, 0.40, 0.72, "Ende des Berichts"))]
    raender, _ = raender_lernen(seiten, [0.0, 0.0], [0.9, 1.0], VERBOTEN)
    fuesse = sorten(raender, "fuss")
    assert [(r.grenze, r.anker) for r in fuesse] == [(0.9, "Laborgemeinschaft"), (1.0, "Ende des Berichts")]
    v = vorlage_mit(raender)
    assert [rand_je_seite(v, s).fuss for s in seiten] == pytest.approx([0.9, 1.0])
    assert all(rand_je_seite(v, s).fuss_erkannt for s in seiten)


def test_beschriftung_nie_patientendaten():
    seiten = [seite(0, (0.05, 0.02, 0.40, 0.04, "Greta Fiktivhain")), seite(1, (0.05, 0.02, 0.40, 0.04, "14.03.1979"))]
    raender, hinweise = raender_lernen(seiten, [0.3, 0.08], [1.0, 1.0], VERBOTEN)
    assert raender and all(r.anker == "" for r in raender)
    assert any(h["schritt"] == 1 for h in hinweise)
    assert not any(w in h["text"] for h in hinweise for w in VERBOTEN)


def _validierung() -> list[Seite]:
    return [seite(0, (0.10, 0.50, 0.65, 0.512, "Befund validiert durch Frau Fiktiva Beispiel am 01.02.26"),
                  (0.10, 0.60, 0.30, 0.62, "Barcode12345678"), (0.10, 0.70, 0.30, 0.72, "Greta Fiktivhain"))]


def test_anker_punkt_wird_beschriftung():
    d = {"seite": 0, "x0": 0.70, "y0": 0.55, "x1": 0.90, "y1": 0.58, "seiten": "folge", "optional": True,
         "anker_punkt": {"seite": 0, "x": 0.12, "y": 0.505}}
    k = kasten_lesen(_validierung(), d, VERBOTEN)
    assert k.anker == "Befund validiert durch" and (k.anker_x, k.anker_y) == (0.10, 0.50)
    assert k.optional is True and k.seiten == "folge" and k.validieren("Kasten") == []


@pytest.mark.parametrize("punkt", [{"seite": 0, "x": 0.12, "y": 0.61}, {"seite": 0, "x": 0.12, "y": 0.71},
                                   {"seite": 0, "x": 0.95, "y": 0.95}, {"seite": 4, "x": 0.1, "y": 0.1}, "quatsch"])
def test_anker_punkt_mit_ziffer_abgelehnt(punkt):
    d = {"seite": 0, "x0": 0.70, "y0": 0.55, "x1": 0.90, "y1": 0.58, "seiten": "folge", "anker_punkt": punkt}
    with pytest.raises(EinteilungUngueltig) as e:
        kasten_lesen(_validierung(), d, VERBOTEN)
    assert all(f["schritt"] == 2 for f in e.value.fehler)
    if punkt == {"seite": 0, "x": 0.12, "y": 0.61}:
        assert e.value.fehler[0]["text"].startswith("Diesen Text kann die App nicht als Erkennung nehmen")
    assert not any(w in f["text"] for f in e.value.fehler for w in VERBOTEN)


NUR_HIER = {"seite": 1, "x0": 0.50, "y0": 0.50, "x1": 0.70, "y1": 0.60, "seiten": "folge", "nur_hier": True}


def test_nur_hier_kasten_nicht_in_vorlage():
    seiten = seiten_bauen()
    e = einteilung(kaesten=[*einteilung()["kaesten"], NUR_HIER])
    v, hinweise, bericht = vorlage_aus_einteilung(seiten, e, VERBOTEN, mit_bericht_kaesten=True)
    assert len(v.kaesten) == 1 and v.kaesten[0].seiten == "erste"
    assert bericht == [{"seite": 1, "x0": 0.5, "y0": 0.5, "x1": 0.7, "y1": 0.6}]
    assert "nur_hier" not in str(v.to_dict())
    # without the report boxes being asked for, a box "only here" is refused, never put into the template
    with pytest.raises(EinteilungUngueltig):
        vorlage_aus_einteilung(seiten, e, VERBOTEN)
    flaechen = vorschau_flaechen(seiten, e, VERBOTEN)
    (hier,) = [f for f in flaechen[1] if f.get("nur_hier")]
    assert hier["schwarz"] is True and hier["kasten"] == 1 and hier["bbox"] == pytest.approx([0.5, 0.5, 0.7, 0.6])
    assert [f["kasten"] for f in flaechen[0] if f["art"] == "kasten"] == [0]


def _drei() -> list[Seite]:
    return [seite(0, (0.05, 0.02, 0.50, 0.05, "Testlabor Ampelhausen"), (0.05, 0.12, 0.20, 0.14, "Probennahme:"),
                  (0.22, 0.12, 0.34, 0.14, "03.05.2026"), (0.05, 0.50, 0.30, 0.52, "Natrium 140 mmol/l")),
            seite(1, (0.05, 0.02, 0.30, 0.04, "Fortsetzung"), (0.05, 0.50, 0.30, 0.52, "Kalium 4.1 mmol/l")),
            seite(2, (0.05, 0.50, 0.30, 0.52, "Calcium 2.3 mmol/l"))]


def _alt() -> dict:
    return {"kopf": {"erste": 0.3, "folge": 0.08, "folge_ohne_kopf": [2]}, "fuss": 0.9, "kaesten": [],
            "freigaben": [], "felder": {"probendatum": {"seite": 0, "x": 0.28, "y": 0.13}, "name": None},
            "labor": "Testlabor Ampelhausen", "name": "Testlabor Ampelhausen (PDF)",
            "erkennungsmerkmal": ["Testlabor Ampelhausen"]}


def test_alte_einteilung_kopf_erste_folge_gelesen():
    seiten = _drei()
    v, _ = vorlage_aus_einteilung(seiten, _alt(), VERBOTEN)
    assert v.kopfzonen == [] and v.raender and v.validieren() == []
    assert [rand_je_seite(v, s).kopf for s in seiten] == pytest.approx([0.3, 0.08, 0.0])
    assert [rand_je_seite(v, s).fuss for s in seiten] == pytest.approx([0.9, 0.9, 0.9])
    zurueck = einteilung_aus_vorlage(v, seiten, VERBOTEN)
    assert zurueck["kopf_seiten"] == [0.3, 0.08, 0.0] and zurueck["fuss_seiten"] == [0.9, 0.9, 0.9]
    assert zurueck["kopf"] == {"erste": 0.3, "folge": 0.08, "folge_ohne_kopf": [2]} and zurueck["fuss"] == 0.9
    # the new format reads the same; an edited old key next to unchanged new keys never gives less black
    neu = {k: w for k, w in _alt().items() if k not in ("kopf", "fuss")}
    v2, _ = vorlage_aus_einteilung(seiten, {**neu, "kopf_seiten": [0.3, 0.08, 0.0], "fuss_seiten": [0.9] * 3},
                                   VERBOTEN)
    assert [rand_je_seite(v2, s).kopf for s in seiten] == pytest.approx([0.3, 0.08, 0.0])
    beide = {**zurueck, "felder": _alt()["felder"], "kopf": {"erste": 0.1, "folge": 0.02, "folge_ohne_kopf": [2]}}
    v3, _ = vorlage_aus_einteilung(seiten, beide, VERBOTEN)
    assert [rand_je_seite(v3, s).kopf for s in seiten] == pytest.approx([0.3, 0.08, 0.0])
    with pytest.raises(EinteilungUngueltig):
        vorschau_flaechen(seiten, {"kopf_seiten": [0.3, 0.1], "fuss_seiten": [1.0] * 3}, VERBOTEN)
    with pytest.raises(EinteilungUngueltig) as e:  # header line below the footer line on page 2
        vorschau_flaechen(seiten, {"kopf_seiten": [0.3, 0.95, 0.0], "fuss_seiten": [0.9] * 3}, VERBOTEN)
    assert e.value.fehler[0]["schritt"] == 1 and e.value.fehler[0]["seite"] == 1


def test_tabellen_kopf_reduziert():
    seiten = [kopf_seite(0, "Befundbericht"), kopf_seite(1, "Fortsetzung"), kopf_seite(2, "Befundbericht"),
              seite(3, (0.05, 0.02, 0.40, 0.04, "Fortsetzung"), (0.05, 0.82, 0.40, 0.84, "Anhang"))]
    v = SchwaerzVorlage("Test", "Testlabor", ["Testlabor"], [], raender=[
        Seitenrand("kopf", 0.3, "Befundbericht", 0.02), Seitenrand("kopf", 0.08, "Fortsetzung", 0.02),
        Seitenrand("fuss", 0.8, "Anhang", 0.82), Seitenrand("fuss", 0.95)])
    tabelle = {"streifen": [], "kopf": {"erste": None, "folge": None, "folge_ohne_kopf": []}, "fuss": 1.0,
               "tabellen": [], "felder": {}, "labor": "", "name": "", "erkennungsmerkmal": []}
    neu = tabellen_einteilung_ergaenzen(tabelle, v, seiten, VERBOTEN)
    assert neu["kopf"] == {"erste": 0.3, "folge": 0.3, "folge_ohne_kopf": []}  # follow pages: the largest header
    assert neu["fuss"] == 0.8  # the smallest footer start
    assert "kopf_seiten" not in neu and neu["streifen"] == []


def test_einzel_aus_einteilung():
    seiten = seiten_bauen()
    e = {"kopf_seiten": [0.19, 0.06], "fuss_seiten": [0.92, 0.92],
         "kaesten": [{"seite": 1, "x0": 0.2, "y0": 0.3, "x1": 0.5, "y1": 0.33, "seiten": "folge", "optional": True}],
         "freigaben": [{"seite": 0, "x0": 0.05, "y0": 0.02, "x1": 0.5, "y1": 0.05}],
         "felder": {"name": {"seite": 0, "x": 0.3, "y": 0.09}, "geburtsdatum": False,
                    "probendatum": {"seite": 0, "x": 0.28, "y": 0.17}}}
    aus = einzel_aus_einteilung(seiten, e, VERBOTEN)
    assert aus["kopf_seiten"] == [0.19, 0.06] and aus["fuss_seiten"] == [0.92, 0.92]
    assert aus["kaesten"] == [{"seite": 1, "x0": 0.2, "y0": 0.3, "x1": 0.5, "y1": 0.33}]
    assert aus["freigaben"] == [{"seite": 0, "x0": 0.05, "y0": 0.02, "x1": 0.5, "y1": 0.05}]
    assert aus["felder_punkte"] == {"name": {"seite": 0, "x": 0.3, "y": 0.09}, "geburtsdatum": False,
                                    "probendatum": {"seite": 0, "x": 0.28, "y": 0.17}, "befunddatum": None}
    assert set(aus) == {"kopf_seiten", "fuss_seiten", "kaesten", "felder_punkte", "freigaben"}
    # the old layout format is read as well
    alt = einzel_aus_einteilung(seiten, {"kopf": {"erste": 0.19, "folge": 0.06, "folge_ohne_kopf": []},
                                         "fuss": 0.92}, VERBOTEN)
    assert alt["kopf_seiten"] == [0.19, 0.06] and alt["kaesten"] == [] and alt["felder_punkte"]["name"] is None
    for kaputt in ({"kaesten": [{"seite": 7, "x0": 0.1, "y0": 0.1, "x1": 0.2, "y1": 0.2}]},
                   {"felder": {"name": {"seite": 9, "x": 0.1, "y": 0.1}}}, {"kopf_seiten": [0.1]}):
        with pytest.raises(EinteilungUngueltig):
            einzel_aus_einteilung(seiten, kaputt, VERBOTEN)


def test_angelernter_bericht_nimmt_genau_seine_linien():
    """The report being taught: a page whose kind is not recognised (no label, e.g. a scan) keeps the user's line,
    never the largest learned header (browser test 2026-11-21)."""
    from labor_app.pipeline.schwaerz_assistent import rand_hier_aus_einteilung
    seiten = [kopf_seite(0, "Befundbericht"), kopf_seite(1, "Fortsetzung"),
              seite(2, (0.05, 0.50, 0.30, 0.52, "Calcium 2.3 mmol/l"))]
    e = {"kopf_seiten": [0.3, 0.08, 0.05], "fuss_seiten": [1.0, 1.0, 0.9], "kaesten": [], "freigaben": []}
    flaechen = vorschau_flaechen(seiten, e, VERBOTEN)
    kopf = [next(f["bbox"][3] for f in liste if f["art"] == "kopf") for liste in flaechen]
    assert kopf == pytest.approx([0.3, 0.08, 0.05])
    v = vorlage_mit(raender_lernen(seiten, e["kopf_seiten"], e["fuss_seiten"], VERBOTEN)[0])
    assert rand_je_seite(v, seiten[2]).kopf == pytest.approx(0.3)  # the template alone: largest kind (fail closed)
    linien = rand_hier_aus_einteilung(seiten, e, v)
    assert linien["kopf"] == {"2": 0.05}  # only what the template would get wrong for this report
    assert "0" not in linien["kopf"] and "1" not in linien["kopf"]


def test_schritt3_prueft_name_mit_den_eigenen_linien():
    """Step 3 checks the tapped name against the lines the user set, not against the largest learned header: on a
    page the template would not recognise, a name below the user's line is readable and must be reported."""
    from labor_app.pipeline.schwaerz_assistent import _warnungen
    seiten = [kopf_seite(0, "Befundbericht"), kopf_seite(1, "Fortsetzung"),
              seite(2, (0.05, 0.10, 0.30, 0.12, "Greta Fiktivhain"), (0.05, 0.50, 0.30, 0.52, "Calcium 2.3 mmol/l"))]
    e = {"kopf_seiten": [0.3, 0.08, 0.05], "fuss_seiten": [1.0, 1.0, 1.0], "kaesten": [], "freigaben": [],
         "felder": {"name": {"seite": 2, "x": 0.1, "y": 0.11}}}
    v = vorlage_mit(raender_lernen(seiten, e["kopf_seiten"], e["fuss_seiten"], VERBOTEN)[0])
    hinweise = _warnungen(v, seiten, e)
    texte = " ".join(h["text"] for h in hinweise)
    assert any(h.get("art") != "rand_nicht_erkannt" and "Name" in h["text"] for h in hinweise), texte
    assert not any(h.get("art") == "rand_nicht_erkannt" for h in hinweise)  # the user set this page's line
