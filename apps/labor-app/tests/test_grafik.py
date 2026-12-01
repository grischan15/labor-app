"""Graphic areas (section type "bild"): crop, check by OCR, PNG on release, link in the Markdown.

Everything synthetic: pages are drawn with PIL, boxes are written by hand. OCR is a stub injected per test; only the
`langsam` test runs the real OCR."""
import uuid
from datetime import date

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from conftest import HEUTE, TEST_HOSTS
from labor_app import db
from labor_app.kunden import claude_ordner, neuer_kunde
from labor_app.pipeline import grafik
from labor_app.pipeline import pruefpunkt_text as pt
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.funde import GRAFIK
from labor_app.pipeline.vorlage import Vorlage
from labor_app.web.app import create_app

BREITE, HOEHE = 1000, 1400  # page image (stands for 300 dpi)
SCHWARZ = (0, 0, 0)
BALKEN = (60, 140, 200)


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


class FakeOcr:
    """Returns fixed texts and counts its calls."""

    def __init__(self, *texte: str):
        self.texte = list(texte)
        self.aufrufe = 0

    def __call__(self, bild):
        self.aufrufe += 1
        return list(self.texte)


@pytest.fixture
def ocr(monkeypatch):
    fake = FakeOcr("0 10 20 30")
    monkeypatch.setattr(grafik, "ocr_lesen", fake)
    return fake


def _px(y: float) -> int:
    return int(y * HOEHE)


def seite_bild(schwarzes_quadrat: bool = False) -> Image.Image:
    bild = Image.new("RGB", (BREITE, HOEHE), "white")
    d = ImageDraw.Draw(bild)
    d.rectangle((0, _px(0.02), BREITE, _px(0.06)), fill=SCHWARZ)  # header band ink
    d.rectangle((0, _px(0.94), BREITE, _px(0.98)), fill=SCHWARZ)  # footer band ink
    for i in range(5):  # bars of the graphic
        d.rectangle((int(0.15 * BREITE) + i * 140, _px(0.45), int(0.25 * BREITE) + i * 140, _px(0.65)), fill=BALKEN)
    if schwarzes_quadrat:
        d.rectangle((int(0.40 * BREITE), _px(0.45), int(0.50 * BREITE), _px(0.55)), fill=SCHWARZ)
    return bild


def boxen(nr: int, extra: list[Box] | None = None) -> list[Box]:
    def b(x0, y0, x1, y1, t):
        return Box(nr, x0, y0, x1, y1, t)

    return [
        b(0.05, 0.03, 0.5, 0.05, "Laborgemeinschaft Grafiktest"),
        b(0.05, 0.11, 0.4, 0.13, "Entnahme: 01.02.2026"),
        b(0.05, 0.15, 0.3, 0.17, "Ergebnisse"),
        b(0.05, 0.19, 0.3, 0.21, "Ferritin"), b(0.42, 0.19, 0.5, 0.21, "50"),
        b(0.56, 0.19, 0.65, 0.21, "ng/ml"), b(0.72, 0.19, 0.85, 0.21, "30-400"),
        b(0.05, 0.30, 0.4, 0.32, "Grafik Mikrobiom"),
        b(0.10, 0.40, 0.3, 0.42, "Bacteroides"),
        b(0.05, 0.70, 0.3, 0.72, "Ende Grafik"),
        b(0.05, 0.95, 0.2, 0.97, "Seite 1"),
    ] + (extra or [])


def bild_bereich(**anders) -> dict:
    return {"typ": "bild", "titel": "Mikrobiom", "start_anker": "Grafik Mikrobiom", "start_anker_x": 0.05,
            "ende_anker": ["Ende Grafik"], "x0": 0.05, "x1": 0.95, **anders}


def vorlage(mit_bild: bool = True, **bild) -> Vorlage:
    tabelle = {"typ": "tabelle", "titel": "Ergebnisse", "start_anker": "Ergebnisse", "start_anker_x": 0.05,
               "ende_anker": ["Grafik Mikrobiom"], "x0": 0.04, "x1": 0.95,
               "spalten": [{"rolle": "parameter", "x0": 0.04, "x1": 0.4}, {"rolle": "wert", "x0": 0.4, "x1": 0.55},
                           {"rolle": "einheit", "x0": 0.55, "x1": 0.7}, {"rolle": "referenz", "x0": 0.7, "x1": 0.95}]}
    v_ = Vorlage.from_dict({
        "name": "Grafiklabor", "labor": "Laborgemeinschaft Grafiktest", "signatur": ["Laborgemeinschaft Grafiktest"],
        "seitenkopf_bis": 0.1, "seitenfuss_ab": 0.92, "felder": [{"rolle": "probendatum", "anker": "Entnahme"}],
        "bereiche": [tabelle] + ([bild_bereich(**bild)] if mit_bild else [])})
    assert v_.validieren() == []
    return v_


def kunde_anlegen(pfade, conn):
    return neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)


def dokument(pfade, conn, kunde, seiten_boxen: list[list[Box]], bilder: list[Image.Image] | None = None) -> str:
    did = uuid.uuid4().hex
    ordner = v.dokument_ordner(pfade, did)
    ordner.mkdir(parents=True)
    db.dokument_anlegen(conn, did, kunde.kunden_id, "text")
    v._roh_speichern(pfade, did, v._leerer_zustand())
    seiten = []
    for i, bx in enumerate(seiten_boxen):
        name = f"seite_{i + 1}.png"
        (bilder[i] if bilder else seite_bild()).save(ordner / name)
        seiten.append(Seite(i, bx, name, "text"))
    v._lesung_speichern(conn, did, ordner, seiten)
    return did


def rest_bestaetigen(pfade, conn, did) -> None:
    """Confirm every open soft check point that is not about a graphic."""
    for _ in range(50):
        offen = [f for f in v.zustand_laden(pfade, did)["funde"] if f.status == "offen" and f.art != GRAFIK]
        if not offen:
            return
        v.fund_bestaetigen(pfade, conn, did, offen[0].schluessel)
    raise AssertionError("Pruefpunkte nehmen kein Ende")


def grafik_funde(pfade, did):
    return [f for f in v.zustand_laden(pfade, did)["funde"] if f.art == GRAFIK]


# --- crop ---------------------------------------------------------------------------------------------------------

def test_ausschnitt_auf_richtiger_seite():
    seiten = [Seite(0, [b for b in boxen(0) if b.text in ("Laborgemeinschaft Grafiktest", "Ergebnisse")], "s1", "text"),
              Seite(1, boxen(1), "s2", "text")]
    (a,) = grafik.ausschnitte(vorlage(), seiten)
    assert a.seite == 1 and a.bereich_index == 1 and a.titel == "Mikrobiom"
    x0, y0, x1, y1 = a.bbox
    assert x0 == pytest.approx(0.05) and x1 == pytest.approx(0.95)
    assert y0 == pytest.approx(0.32)  # below the start row
    assert y1 == pytest.approx(0.70)  # above the end row


def test_nur_seite():
    seiten = [Seite(0, boxen(0), "s1", "text"), Seite(1, boxen(1), "s2", "text")]
    assert [a.seite for a in grafik.ausschnitte(vorlage(), seiten)] == [0]
    assert [a.seite for a in grafik.ausschnitte(vorlage(nur_seite=1), seiten)] == [1]
    assert grafik.ausschnitte(vorlage(nur_seite=5), seiten) == []


def test_ohne_anker_keine_grafik():
    seiten = [Seite(0, [b for b in boxen(0) if b.text != "Grafik Mikrobiom"], "s1", "text")]
    assert grafik.ausschnitte(vorlage(), seiten) == []


def test_ueber_mehrere_seiten_je_seite_ein_ausschnitt():
    s0 = [b for b in boxen(0) if b.text != "Ende Grafik"]
    s1 = [b for b in boxen(1) if b.text not in ("Grafik Mikrobiom", "Ergebnisse")]
    ausschnitte = grafik.ausschnitte(vorlage(), [Seite(0, s0, "s1", "text"), Seite(1, s1, "s2", "text")])
    assert [a.seite for a in ausschnitte] == [0, 1]
    assert ausschnitte[0].bbox[3] == pytest.approx(0.92)  # down to the footer band
    assert ausschnitte[1].bbox[1] == pytest.approx(0.1)  # from the header band on
    assert ausschnitte[1].bbox[3] == pytest.approx(0.70)


def _dunkel(bild: Image.Image) -> int:
    return int((np.asarray(bild.convert("RGB"), dtype=np.int32).sum(axis=2) < 60).sum())


def test_kopf_und_fussband_weiss():
    v_ = vorlage(ab_anfang=True, bis_ende=True, start_anker="", ende_anker=[], x0=0.0, x1=1.0)
    (a,) = grafik.ausschnitte(v_, [Seite(0, boxen(0), "s1", "text")])
    assert a.bbox[1] >= 0.1 and a.bbox[3] <= 0.92
    bild = grafik.rendern(seite_bild(), a, [])
    assert _dunkel(bild) == 0  # the black header and footer ink is not in the graphic
    assert (np.asarray(bild) == BALKEN).all(axis=2).any()  # but the bars are


def test_abdeckung_weiss_und_150_dpi():
    (a,) = grafik.ausschnitte(vorlage(), [Seite(0, boxen(0), "s1", "text")])
    seite = seite_bild(schwarzes_quadrat=True)
    ohne = grafik.rendern(seite, a, [])
    assert _dunkel(ohne) > 0
    mit = grafik.rendern(seite, a, [[0.3, 0.2, 0.6, 0.8]])
    assert _dunkel(mit) == 0
    # 300 dpi page image -> 150 dpi graphic: half the pixels
    assert mit.size == (round(0.9 * BREITE / 2), round(0.38 * HOEHE / 2))


# --- check --------------------------------------------------------------------------------------------------------

def _ausschnitt():
    return grafik.GrafikAusschnitt(bereich_index=3, titel="Mikrobiom", seite=0, bbox=[0.1, 0.3, 0.9, 0.7])


def test_pruefen_name_hart():
    kunde = db.Kunde("2026-10-EMU", "Erika", "Musterfrau", date(1981, 8, 12), "w", "2026-10-17")
    funde = grafik.pruefen(Image.new("RGB", (10, 10), "white"), kunde, FakeOcr("Patientin Musterfrau"),
                           a=_ausschnitt())
    hart = [f for f in funde if f.hart]
    assert hart and all(f.art == GRAFIK and f.regel is None for f in hart)
    assert pt.knoepfe(hart[0]) and all(k["aktion"] != "bestaetigen" for k in pt.knoepfe(hart[0]))
    assert pt.satz(hart[0]) != pt.GENERISCH


def test_pruefen_datum_weich_mit_regel():
    kunde = db.Kunde("2026-10-EMU", "Erika", "Musterfrau", date(1981, 8, 12), "w", "2026-10-17")
    (f,) = grafik.pruefen(Image.new("RGB", (10, 10), "white"), kunde, FakeOcr("Stand 03.04.2025"), a=_ausschnitt())
    assert not f.hart and f.art == GRAFIK and f.regel == "grafik|format|b3"
    assert [k["aktion"] for k in pt.knoepfe(f)].count("bestaetigen") == 1
    assert pt.satz(f) != pt.GENERISCH


def test_pruefen_sauber():
    kunde = db.Kunde("2026-10-EMU", "Erika", "Musterfrau", date(1981, 8, 12), "w", "2026-10-17")
    assert grafik.pruefen(Image.new("RGB", (10, 10), "white"), kunde, FakeOcr("0 10 20", "Bacteroides 12 %"),
                          a=_ausschnitt()) == []


def test_mehr_als_20_grafiken_weicher_vorlagen_fund():
    viele = [_ausschnitt() for _ in range(21)]
    (f,) = grafik.anzahl_pruefen(viele)
    assert not f.hart and f.regel and f.regel.startswith("grafik|")
    assert grafik.anzahl_pruefen(viele[:20]) == []


# --- pipeline -----------------------------------------------------------------------------------------------------

def test_eingebetteter_name_harter_fund_freigabe_verweigert(pfade, conn, monkeypatch):
    monkeypatch.setattr(grafik, "ocr_lesen", FakeOcr("Erika Musterfrau", "0 10 20"))
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage())
    rest_bestaetigen(pfade, conn, did)
    hart = [f for f in grafik_funde(pfade, did) if f.hart]
    assert hart
    with pytest.raises(ValueError):
        v.fund_bestaetigen(pfade, conn, did, hart[0].schluessel)
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, did)
    assert not list((claude_ordner(pfade, k.kunden_id) / "anonym").glob("*"))


def test_name_in_textebene_der_grafik_harter_fund(pfade, conn, ocr):
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0, [Box(0, 0.5, 0.5, 0.8, 0.52, "Erika Musterfrau")])])
    v.auswerten(pfade, conn, did, vorlage())
    assert any(f.hart for f in grafik_funde(pfade, did))
    # under a cover the name is white in the graphic: no finding
    v.auswerten(pfade, conn, did, vorlage(abdeckungen=[[0.4, 0.4, 0.9, 0.7]]))
    assert not any(f.hart for f in grafik_funde(pfade, did))


def test_datum_weicher_fund_nach_bestaetigung_freigabe(pfade, conn, monkeypatch):
    monkeypatch.setattr(grafik, "ocr_lesen", FakeOcr("Stand 03.04.2025"))
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage())
    rest_bestaetigen(pfade, conn, did)
    (f,) = grafik_funde(pfade, did)
    assert not f.hart and f.regel == "grafik|format|b1" and f.status == "offen"
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, did)
    v.fund_bestaetigen(pfade, conn, did, f.schluessel)
    assert v.freigeben(pfade, conn, did).is_file()


def test_datum_in_vorlage_akzeptiert(pfade, conn, monkeypatch):
    monkeypatch.setattr(grafik, "ocr_lesen", FakeOcr("Stand 03.04.2025"))
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v_ = vorlage()
    v_.akzeptiert = ["grafik|format|b1"]
    v.auswerten(pfade, conn, did, v_)
    rest_bestaetigen(pfade, conn, did)
    assert [f.status for f in grafik_funde(pfade, did)] == ["bestaetigt"]
    assert v.freigeben(pfade, conn, did).is_file()


def test_freigabe_schreibt_png_und_markdown_verweis(pfade, conn, ocr):
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage())
    rest_bestaetigen(pfade, conn, did)
    zustand = v._roh_laden(pfade, did)
    assert [g["seite"] for g in zustand["grafiken"]] == [0]
    md_pfad = v.freigeben(pfade, conn, did)
    stamm = md_pfad.stem
    png = md_pfad.parent / f"{stamm}_grafik_1.png"
    assert png.is_file()
    with Image.open(png) as b:
        assert b.size == (round(0.9 * BREITE / 2), round(0.38 * HOEHE / 2))
        assert set(b.info) <= {"dpi"}  # no text chunks or other metadata
    md = md_pfad.read_text(encoding="utf-8")
    verweis = f"![Grafik 1: Mikrobiom]({stamm}_grafik_1.png)"
    assert verweis in md
    assert md.index("## Ergebnisse") < md.index("## Mikrobiom") < md.index(verweis)
    assert "Bacteroides" not in md  # the text of a graphic area goes as image only
    assert ocr.aufrufe >= 1
    # only the abbreviation-based document name, never personal data
    assert "Musterfrau" not in png.name and "Erika" not in png.name


def test_freigabe_prueft_grafik_erneut(pfade, conn, monkeypatch):
    """Fail closed: the release reads every graphic again; a name found now blocks it."""
    fake = FakeOcr("0 10 20")
    monkeypatch.setattr(grafik, "ocr_lesen", fake)
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage())
    rest_bestaetigen(pfade, conn, did)
    fake.texte = ["Musterfrau"]
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, did)
    assert not list((claude_ordner(pfade, k.kunden_id) / "anonym").glob("*"))


def test_zurueckziehen_loescht_png(pfade, conn, ocr):
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage())
    rest_bestaetigen(pfade, conn, did)
    md_pfad = v.freigeben(pfade, conn, did)
    png = md_pfad.parent / f"{md_pfad.stem}_grafik_1.png"
    assert png.is_file()
    v.freigabe_zurueckziehen(pfade, conn, did)
    assert not png.exists() and not md_pfad.exists()


def test_vorlage_ohne_bild_bereich_keine_grafik(pfade, conn, ocr):
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage(mit_bild=False))
    rest_bestaetigen(pfade, conn, did)
    assert v._roh_laden(pfade, did).get("grafiken", []) == []
    md_pfad = v.freigeben(pfade, conn, did)
    assert ocr.aufrufe == 0
    assert "![" not in md_pfad.read_text(encoding="utf-8")
    assert [p.name for p in md_pfad.parent.iterdir()] == [md_pfad.name]


def test_alter_zustand_ohne_grafiken_laedt(pfade, conn, ocr):
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage(mit_bild=False))
    roh = v._roh_laden(pfade, did)
    roh.pop("grafiken", None)
    roh.pop("grafik_funde", None)
    v._roh_speichern(pfade, did, roh)
    rest_bestaetigen(pfade, conn, did)
    assert v.freigeben(pfade, conn, did).is_file()


def test_route_grafik_vorschau(pfade, conn, ocr):
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage())
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    r = client.get(f"/dokumente/{did}/grafik/1.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert client.get(f"/dokumente/{did}/grafik/2.png").status_code == 404
    assert client.get(f"/dokumente/{did}/grafik/0.png").status_code == 404
    seite = client.get(f"/dokumente/{did}").text
    assert f"/dokumente/{did}/grafik/1.png" in seite


# --- real OCR -----------------------------------------------------------------------------------------------------

@pytest.mark.langsam
def test_echte_ocr_findet_gezeichneten_namen():
    kunde = db.Kunde("2026-10-EMU", "Erika", "Musterfrau", date(1981, 8, 12), "w", "2026-10-17")
    bild = Image.new("RGB", (900, 300), "white")
    d = ImageDraw.Draw(bild)
    d.rectangle((50, 200, 850, 260), fill=BALKEN)
    d.text((60, 60), "Erika Musterfrau", fill=SCHWARZ, font=ImageFont.load_default(size=48))
    funde = grafik.pruefen(bild, kunde, None, a=_ausschnitt())
    assert any(f.hart for f in funde)


def test_weiche_grafik_regel_ist_in_der_vorlage_akzeptierbar():
    from labor_app.pipeline import pruefpunkte as pp
    from labor_app.pipeline.funde import GRAFIK, Fund
    from labor_app.pipeline.pruefpunkt_text import knoepfe
    weich = Fund(GRAFIK, "Sieht aus wie ein Datum.", regel="grafik|format|b0")
    hart = Fund(GRAFIK, "Name in der Grafik.", regel="grafik|format|b0", hart=True)
    assert pp.REGEL_MUSTER.fullmatch("grafik|format|b0")
    assert pp.akzeptierbar(weich) and not pp.akzeptierbar(hart)
    assert "akzeptieren" in [k["aktion"] for k in knoepfe(weich)]
    assert not {"akzeptieren", "bestaetigen"} & {k["aktion"] for k in knoepfe(hart)}


def test_t07_bild_bereich_ohne_startbox_liefert_hinweis():
    seiten = [Seite(0, [b for b in boxen(0) if b.text != "Grafik Mikrobiom"], "s1", "text")]
    funde: list = []
    assert grafik.ausschnitte(vorlage(), seiten, funde) == []
    (f,) = funde
    assert f.art == GRAFIK and f.regel == "grafik|start_fehlt|b1" and "Mikrobiom" in f.meldung
    assert "Grafik Mikrobiom" in f.meldung  # names the template start text, never report text
