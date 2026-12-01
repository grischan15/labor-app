"""Header and footer kinds per page (Seitenrand), not recognised margins, a margin for one report only and optional
boxes whose label is nowhere. Synthetic pages only."""
import pytest

from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.schwaerzung import (
    Kasten,
    RandLage,
    SchwaerzVorlage,
    Seitenrand,
    flaechen_je_seite,
    masken,
    rand_je_seite,
)
from labor_app.pipeline.vorlage import Feld, Kopfzone


def seite(nr: int, *boxen: tuple) -> Seite:
    return Seite(nr, [Box(nr, *b) for b in boxen], f"seite_{nr + 1}.png", "text")


def vorlage(**mehr) -> SchwaerzVorlage:
    return SchwaerzVorlage("Test", "Testlabor", ["Testlabor Ampelhausen"], [Feld("probendatum", "Probennahme")],
                           **mehr)


ERST = (0.05, 0.02, 0.40, 0.04, "Befundbericht Teil")
FOLGE = (0.05, 0.02, 0.30, 0.04, "Fortsetzung")
WERT = (0.05, 0.50, 0.30, 0.52, "Natrium 140 mmol/l")
KOPF_SORTEN = [Seitenrand("kopf", 0.30, "Befundbericht", 0.02), Seitenrand("kopf", 0.08, "Fortsetzung", 0.02)]


def rand_hinweise(hinweise: list[dict]) -> list[dict]:
    return [h for h in hinweise if h.get("art") == "rand_nicht_erkannt"]


def test_altes_format_unveraendert():
    v = vorlage(kopfzonen=[Kopfzone("Testlabor Ampelhausen", 0.02, 0.10, "erste"),
                           Kopfzone("Laborbefund", 0.02, 0.06, "folge")], seitenfuss_ab=0.9)
    seiten = [seite(0, (0.05, 0.02, 0.5, 0.04, "Testlabor Ampelhausen"), WERT),
              seite(1, (0.05, 0.03, 0.3, 0.05, "Laborbefund"), WERT), seite(2, WERT)]
    maske, hinweise = masken(v, seiten, [])
    assert [m.schwarz for m in maske] == [
        [(0, 0, 1, pytest.approx(0.10)), (0, 0.9, 1, 1)],
        [(0, 0, 1, pytest.approx(0.07)), (0, 0.9, 1, 1)],
        [(0, 0.9, 1, 1)],
    ]
    assert rand_hinweise(hinweise) == []
    assert rand_je_seite(v, seiten[2]) == RandLage(0.0, 0.9, True, True)


def test_zwei_kopf_sorten_je_seite():
    v = vorlage(raender=KOPF_SORTEN)
    a = rand_je_seite(v, seite(0, ERST, WERT))
    b = rand_je_seite(v, seite(1, FOLGE, WERT))
    assert (a.kopf, a.kopf_erkannt) == (pytest.approx(0.30), True)
    assert (b.kopf, b.kopf_erkannt) == (pytest.approx(0.08), True)
    maske, hinweise = masken(v, [seite(0, ERST, WERT), seite(1, FOLGE, WERT)], [])
    assert maske[0].schwarz == [(0, 0, 1, pytest.approx(0.30))]
    assert maske[1].schwarz == [(0, 0, 1, pytest.approx(0.08))]
    assert rand_hinweise(hinweise) == []


def test_nicht_erkannt_groesster_rand_und_hinweis():
    v = vorlage(raender=KOPF_SORTEN)
    seiten = [seite(0, ERST, WERT), seite(1, WERT)]
    lage = rand_je_seite(v, seiten[1])
    assert lage.kopf == pytest.approx(0.30) and lage.kopf_erkannt is False and lage.fuss_erkannt is True
    maske, hinweise = masken(v, seiten, [])
    assert maske[1].schwarz == [(0, 0, 1, pytest.approx(0.30))]
    (h,) = rand_hinweise(hinweise)
    assert h["seite"] == 1 and h["kopf"] is True and h["fuss"] is False and h["text"]


def test_kein_kopf_sorte_mit_merkmal():
    v = vorlage(raender=[Seitenrand("kopf", 0.0, "Fortsetzung", 0.02), Seitenrand("kopf", 0.30, "Befundbericht", 0.02)])
    seiten = [seite(0, FOLGE, WERT)]
    assert rand_je_seite(v, seiten[0]) == RandLage(0.0, 1.0, True, True)
    maske, hinweise = masken(v, seiten, [])
    assert maske[0].schwarz == [] and [f.art for f in maske[0].flaechen] == []
    assert rand_hinweise(hinweise) == []
    assert [f["art"] for f in flaechen_je_seite(v, seiten)[0]] == []


def test_sorte_ohne_beschriftung_kein_hinweis():
    v = vorlage(raender=[Seitenrand("kopf", 0.30), Seitenrand("kopf", 0.08)])
    seiten = [seite(0, ERST, WERT)]
    lage = rand_je_seite(v, seiten[0])
    assert lage.kopf == pytest.approx(0.30) and lage.kopf_erkannt is True
    _, hinweise = masken(v, seiten, [])
    assert rand_hinweise(hinweise) == []


def test_fuss_sorten():
    v = vorlage(raender=[Seitenrand("fuss", 0.80, "Seite", 0.82), Seitenrand("fuss", 0.95, "Ende", 0.96)])
    beide = seite(0, WERT, (0.05, 0.82, 0.2, 0.84, "Seite von"), (0.05, 0.96, 0.2, 0.98, "Ende"))
    nur_ende = seite(1, WERT, (0.05, 0.96, 0.2, 0.98, "Ende"))
    keine = seite(2, WERT)
    assert rand_je_seite(v, beide).fuss == pytest.approx(0.80)
    lage = rand_je_seite(v, nur_ende)
    assert lage.fuss == pytest.approx(0.95) and lage.fuss_erkannt is True
    lage = rand_je_seite(v, keine)
    assert lage.fuss == pytest.approx(0.80) and lage.fuss_erkannt is False and lage.kopf_erkannt is True
    maske, hinweise = masken(v, [beide, nur_ende, keine], [])
    assert maske[1].schwarz == [(0, pytest.approx(0.95), 1, 1)]
    (h,) = rand_hinweise(hinweise)
    assert h["seite"] == 2 and h["fuss"] is True and h["kopf"] is False


def test_rand_hier_ueberschreibt_seite():
    v = vorlage(raender=KOPF_SORTEN)
    seiten = [seite(0, WERT), seite(1, WERT)]
    maske, hinweise = masken(v, seiten, [], rand_hier={1: {"kopf": 0.12, "fuss": None}})
    assert maske[0].schwarz == [(0, 0, 1, pytest.approx(0.30))]
    assert maske[1].schwarz == [(0, 0, 1, pytest.approx(0.12))]
    assert [h["seite"] for h in rand_hinweise(hinweise)] == [0]
    flaechen = flaechen_je_seite(v, seiten, rand_hier={1: {"kopf": 0.12, "fuss": None}})
    assert flaechen[1][0]["bbox"] == pytest.approx([0, 0, 1, 0.12])
    assert flaechen[0][0]["bbox"] == pytest.approx([0, 0, 1, 0.30])


def test_optional_nirgends_gefunden():
    k = Kasten(0.20, 0.20, 0.50, 0.22, seiten="alle", anker="Patient", anker_x=0.05, anker_y=0.20, optional=True)
    v = vorlage(kaesten=[k])
    ohne = [seite(0, WERT), seite(1, WERT)]
    _, hinweise = masken(v, ohne, [])
    (h,) = [h for h in hinweise if h.get("art") == "beschriftung_nirgends"]
    assert h["seite"] is None and h["kasten"] == 0 and h["text"]
    mit = [seite(0, WERT), seite(1, WERT, (0.05, 0.30, 0.14, 0.32, "Patient:"))]
    _, hinweise = masken(v, mit, [])
    assert [h for h in hinweise if h.get("art") == "beschriftung_nirgends"] == []


def test_validieren_einzel():
    leer = SchwaerzVorlage("", "", [], [])
    assert leer.validieren(einzel=True) == []
    assert leer.validieren() != []
    kaputt = SchwaerzVorlage("", "", [], [], raender=[Seitenrand("seite", 2.0)])
    assert kaputt.validieren(einzel=True) != []
    wert = SchwaerzVorlage("", "", [], [], raender=[Seitenrand("kopf", 0.1, "12.03.2020", 0.02)])
    assert wert.validieren(einzel=True) != []


def test_raender_roundtrip():
    v = vorlage(raender=KOPF_SORTEN + [Seitenrand("fuss", 0.9, "Seite", 0.92)])
    d = v.to_dict()
    assert len(d["raender"]) == 3
    assert SchwaerzVorlage.from_dict(d) == v
    alt = vorlage(kopfzonen=[Kopfzone("Laborbefund", 0.02, 0.06, "alle")])
    d = alt.to_dict()
    assert "raender" not in d
    assert SchwaerzVorlage.from_dict(d) == alt
    with pytest.raises(ValueError):
        SchwaerzVorlage.from_dict({**v.to_dict(), "raender": [{"art": "kopf"}]})
