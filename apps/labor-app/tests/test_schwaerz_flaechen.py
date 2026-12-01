"""Black areas per page (K3): the wizard preview gets the server's redaction rule, on synthetic pages only."""
import pytest
from fastapi.testclient import TestClient

from conftest import TEST_HOSTS
from labor_app.pipeline.assistent import EinteilungUngueltig
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.schwaerz_assistent import vorschau_flaechen
from labor_app.pipeline.schwaerzung import Kasten, SchwaerzVorlage, flaechen_je_seite, masken
from labor_app.pipeline.vorlage import Feld, Kopfzone
from labor_app.web.app import create_app
from test_pdfweg_web import api_von, importieren

VERBOTEN = ["Greta", "Fiktivhain", "14.03.1979", "14.03.79", "1979-03-14"]


def seite(nr: int, *boxen: tuple) -> Seite:
    return Seite(nr, [Box(nr, *b) for b in boxen], f"seite_{nr + 1}.png", "text")


def drei_seiten(patient_auf_seite_2: bool = True) -> list[Seite]:
    s0 = seite(0, (0.05, 0.02, 0.50, 0.05, "Testlabor Ampelhausen"), (0.05, 0.12, 0.18, 0.14, "Probennahme:"),
               (0.05, 0.30, 0.30, 0.32, "Natrium 140 mmol/l"))
    s1 = seite(1, (0.05, 0.02, 0.18, 0.04, "Laborbefund"), (0.05, 0.40, 0.30, 0.42, "Kalium 4.1 mmol/l"),
               *([(0.05, 0.20, 0.14, 0.22, "Patient:"), (0.20, 0.20, 0.40, 0.22, "Greta Fiktivhain")]
                 if patient_auf_seite_2 else []))
    s2 = seite(2, (0.05, 0.40, 0.30, 0.42, "Calcium 2.3 mmol/l"))
    return [s0, s1, s2]


def kasten(**mehr) -> Kasten:
    return Kasten(0.20, 0.10, 0.50, 0.12, seiten="folge", anker="Patient", anker_x=0.05, anker_y=0.10, **mehr)


def vorlage(*kaesten: Kasten, **mehr) -> SchwaerzVorlage:
    return SchwaerzVorlage("Test", "Testlabor", ["Testlabor Ampelhausen"], [Feld("probendatum", "Probennahme")],
                           kaesten=list(kaesten), **mehr)


def kasten_eintraege(liste: list[dict]) -> list[dict]:
    return [f for f in liste if f["art"] == "kasten"]


def test_flaeche_gleich_maske():
    seiten = drei_seiten()
    v = vorlage(kasten(optional=True), kasten(), Kasten(0.6, 0.5, 0.9, 0.6, seiten="erste"),
                Kasten(0.1, 0.7, 0.3, 0.75, seiten="letzte"),
                kopfzonen=[Kopfzone("Testlabor Ampelhausen", 0.02, 0.07, "erste")], seitenfuss_ab=0.9)
    maske, _ = masken(v, seiten, [])
    flaechen = flaechen_je_seite(v, seiten)
    assert len(flaechen) == len(seiten)
    for m, liste in zip(maske, flaechen):
        schwarz = sorted(tuple(f["bbox"]) for f in liste if f["schwarz"])
        assert schwarz == sorted([*m.schwarz, *m.kaesten])


def test_haken_beschriftung_nur_auf_seite_2():
    seiten = drei_seiten()
    flaechen = flaechen_je_seite(vorlage(kasten(optional=True)), seiten)
    assert kasten_eintraege(flaechen[0]) == []
    (gefunden,) = kasten_eintraege(flaechen[1])
    assert gefunden["schwarz"] is True and gefunden["kasten"] == 0 and gefunden["beschriftung"] == "Patient"
    assert gefunden["bbox"] == pytest.approx([0.20, 0.20, 0.50, 0.22])  # label found 0.1 lower than drawn
    (fehlt,) = kasten_eintraege(flaechen[2])
    assert fehlt["schwarz"] is False and fehlt["kasten"] == 0
    assert fehlt["bbox"] == pytest.approx([0.20, 0.10, 0.50, 0.12])  # drawn position, for the dashed outline


def test_ohne_haken_wie_heute():
    flaechen = flaechen_je_seite(vorlage(kasten()), drei_seiten())
    assert kasten_eintraege(flaechen[0]) == []
    assert [f["schwarz"] for f in kasten_eintraege(flaechen[1])] == [True]
    assert [f["schwarz"] for f in kasten_eintraege(flaechen[2])] == [True]


def test_kopf_und_fuss():
    seiten = drei_seiten()
    e = {"kopf": {"erste": 0.07, "folge": 0.05, "folge_ohne_kopf": [2]}, "fuss": 0.9, "kaesten": []}
    flaechen = vorschau_flaechen(seiten, e, VERBOTEN)
    arten = [[f["art"] for f in liste] for liste in flaechen]
    assert arten == [["kopf", "fuss"], ["kopf", "fuss"], ["fuss"]]
    assert all(f["schwarz"] and f["kasten"] is None and f["beschriftung"] is None for liste in flaechen for f in liste)
    assert flaechen[0][0]["bbox"] == pytest.approx([0, 0, 1, 0.07])
    assert flaechen[2][0]["bbox"] == pytest.approx([0, 0.9, 1, 1])
    # without pages lacking a header, every follow page gets one
    e["kopf"]["folge_ohne_kopf"] = []
    assert [[f["art"] for f in liste] for liste in vorschau_flaechen(seiten, e, VERBOTEN)][2] == ["kopf", "fuss"]


def test_vorschau_kasten_mit_haken():
    """The wizard layout takes the label next to the drawn box, like saving does."""
    seiten = drei_seiten()
    gezogen = {"seite": 1, "x0": 0.20, "y0": 0.20, "x1": 0.45, "y1": 0.22, "seiten": "folge", "optional": True}
    flaechen = vorschau_flaechen(seiten, {"kaesten": [gezogen]}, VERBOTEN)
    assert kasten_eintraege(flaechen[0]) == []
    assert [f["schwarz"] for f in kasten_eintraege(flaechen[1])] == [True]
    assert [f["schwarz"] for f in kasten_eintraege(flaechen[2])] == [False]
    assert kasten_eintraege(flaechen[1])[0]["beschriftung"].startswith("Patient")


@pytest.mark.parametrize("e", [{"kaesten": [{"seite": 0}]}, {"kaesten": [{"seite": 9, "x0": 0.1, "y0": 0.1,
                                                                         "x1": 0.2, "y1": 0.2}]},
                               {"kaesten": [{"seite": 0, "x0": 0.1, "y0": 0.1, "x1": 0.1, "y1": 0.2}]},
                               {"kaesten": [{"seite": 0, "x0": 0.1, "y0": 0.1, "x1": 0.2, "y1": 0.2,
                                             "seiten": "quatsch"}]},
                               {"kaesten": "kein Kasten"}, ["keine Einteilung"]])
def test_kaputte_einteilung(e):
    with pytest.raises(EinteilungUngueltig) as fehler:
        vorschau_flaechen(drei_seiten(), e, VERBOTEN)
    assert fehler.value.fehler and all(f["text"] for f in fehler.value.fehler)


@pytest.fixture
def client(pfade):
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def test_route_flaechen(client):
    doc = importieren(client)
    api = f"{api_von(doc)}/schwaerz-assistent"
    daten = client.get(api).json()
    anzahl = len(daten["seiten"])
    e = {**daten["einteilung"],
         "kaesten": [{"seite": 0, "x0": 0.5, "y0": 0.5, "x1": 0.6, "y1": 0.55, "seiten": "alle"}]}
    r = client.post(f"{api}/flaechen", json={"einteilung": e})
    assert r.status_code == 200 and set(r.json()) == {"seiten"}, r.json()
    seiten = r.json()["seiten"]
    assert len(seiten) == anzahl
    assert all(set(f) == {"art", "kasten", "bbox", "schwarz", "beschriftung"} for liste in seiten for f in liste)
    assert all(any(f["art"] == "kasten" for f in liste) for liste in seiten)
    for body in ({"einteilung": {"kaesten": [{"seite": 0}]}}, {"einteilung": [1]}, {}, [1]):
        r = client.post(f"{api}/flaechen", json=body)
        assert r.status_code == 400 and r.json()["fehler"][0]["text"], body
    assert client.post(f"/api/dokumente/{'0' * 32}/schwaerz-assistent/flaechen",
                       json={"einteilung": e}).status_code == 404
    r = client.post(f"{api}/flaechen", json={"einteilung": e}, headers={"Origin": "https://boese.example"})
    assert r.status_code == 403
