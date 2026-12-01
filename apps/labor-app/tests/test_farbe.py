"""Colour of boxes: text layer (fill colour of the characters) and scans (red share of the dark pixels).
All values fictitious."""
import pytest
from PIL import Image, ImageDraw, ImageFont

from labor_app.pipeline import farbe, ocr
from labor_app.pipeline.boxes import Box
from labor_app.pipeline.extract import seiten_extrahieren


@pytest.mark.parametrize("wert, erwartet", [
    ((0.85, 0.1, 0.1), "rot"),
    ((1, 0, 0), "rot"),
    ((0.0, 0.0, 0.0), "schwarz"),
    ((0.1, 0.1, 0.12), "schwarz"),
    ((0.1, 0.2, 0.8), "andere"),     # blue is layout, not a finding
    ((0.5, 0.5, 0.5), "andere"),     # grey
    ((0.0, 0.9, 0.9, 0.0), "rot"),   # CMYK red
    ((0.0, 0.0, 0.0, 1.0), "schwarz"),  # CMYK black
    ((0.0,), "schwarz"),             # grey 1-tuple
    ((1.0,), "andere"),              # white
    (0, "schwarz"),                  # bare number
    (0.6, "andere"),
    (None, "schwarz"),               # PDF default fill colour is black
    ("P0", "andere"),                # pattern name: unknown
    ((0.1, 0.2), "andere"),          # unknown shape
])
def test_klassifizieren(wert, erwartet):
    assert farbe.klassifizieren(wert) == erwartet


def _bild(zeilen):
    """White image; each entry (text, colour) is drawn on its own band. Returns image and the box over all."""
    font = ImageFont.load_default(size=48)
    bild = Image.new("RGB", (600, 80 * len(zeilen) + 20), "white")
    d = ImageDraw.Draw(bild)
    for i, (text, f) in enumerate(zeilen):
        d.text((20, 10 + 80 * i), text, fill=f, font=font)
    return bild, Box(seite=0, x0=0.0, y0=0.0, x1=1.0, y1=1.0, text="x", quelle="ocr")


ROT = (210, 30, 30)
SCHWARZ = (20, 20, 20)


def test_aus_bild_rote_ziffern():
    bild, box = _bild([("123,4", ROT)])
    assert farbe.aus_bild(bild, box) == "rot"


def test_aus_bild_schwarze_ziffern():
    bild, box = _bild([("123,4", SCHWARZ)])
    assert farbe.aus_bild(bild, box) == "schwarz"


def test_aus_bild_halb_halb_ist_unklar():
    bild, box = _bild([("123,4", ROT), ("123,4", SCHWARZ)])
    assert farbe.aus_bild(bild, box) == "unklar"


def test_aus_bild_leer_ist_none():
    bild, box = _bild([])
    assert farbe.aus_bild(bild, box) is None


def test_aus_bild_nur_innerhalb_der_box():
    bild, _ = _bild([("123,4", ROT), ("123,4", SCHWARZ)])
    oben = Box(seite=0, x0=0.0, y0=0.0, x1=1.0, y1=90 / bild.height, text="x", quelle="ocr")
    unten = Box(seite=0, x0=0.0, y0=90 / bild.height, x1=1.0, y1=1.0, text="x", quelle="ocr")
    assert farbe.aus_bild(bild, oben) == "rot"
    assert farbe.aus_bild(bild, unten) == "schwarz"


def test_aus_bild_blau_ist_kein_rot():
    bild, box = _bild([("123,4", (30, 40, 200))])
    assert farbe.aus_bild(bild, box) == "schwarz"


def _pdf_mit_roter_zahl(pfad):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(pfad), pagesize=A4)
    c.setFont("Helvetica", 14)
    c.drawString(60, 760, "Hinweis zur Probe und weiterer Text")
    c.drawString(60, 730, "Ferritin")
    c.setFillColorRGB(0.85, 0.1, 0.1)
    c.drawString(300, 730, "18")
    c.drawString(60, 700, "Zink")
    c.setFillColorRGB(0, 0, 0)
    c.drawString(60 + c.stringWidth("Zink", "Helvetica", 14) + 4, 700, "rest")  # next to red "Zink": one segment
    c.setFillColorCMYK(0, 0.9, 0.9, 0)
    c.drawString(300, 670, "77")
    c.setFillColorRGB(0.1, 0.2, 0.8)
    c.drawString(400, 670, "blau")
    c.save()
    return pfad


def test_textebene_rote_zahl(tmp_path):
    (s,) = seiten_extrahieren(_pdf_mit_roter_zahl(tmp_path / "rot.pdf"), tmp_path / "out")
    assert s.quelle == "text"
    nach_text = {b.text: b.farbe for b in s.boxes}
    assert nach_text["18"] == "rot"
    assert nach_text["Ferritin"] == "schwarz"
    assert nach_text["77"] == "rot"
    assert nach_text["blau"] == "andere"
    assert nach_text["Hinweis zur Probe und weiterer Text"] == "schwarz"


def test_textebene_gemischt_rot_schwarz_ist_unklar(tmp_path):
    (s,) = seiten_extrahieren(_pdf_mit_roter_zahl(tmp_path / "rot.pdf"), tmp_path / "out")
    (gemischt,) = [b for b in s.boxes if "Zink" in b.text]
    assert "rest" in gemischt.text
    assert gemischt.farbe == "unklar"


def test_segment_farbe_mehrheit():
    from labor_app.pipeline.extract import woerter_zu_zeilen

    def w(x0, text, f):
        return {"x0": x0, "x1": x0 + 6 * len(text), "top": 10, "bottom": 20, "text": text, "non_stroking_color": f}

    (b,) = woerter_zu_zeilen([w(0, "abc", (0.1, 0.2, 0.8)), w(20, "z", (0,))], 100, 100, 0)
    assert b.farbe == "andere"
    (b,) = woerter_zu_zeilen([{"x0": 0, "x1": 10, "top": 10, "bottom": 20, "text": "a"}], 100, 100, 0)
    assert b.farbe == "schwarz"  # no colour attribute: PDF default black


def test_ocr_seite_bekommt_farbe_aus_dem_bild(tmp_path, monkeypatch):
    bild, _ = _bild([("123,4", ROT), ("123,4", SCHWARZ)])
    pfad = tmp_path / "scan.pdf"
    bild.save(pfad, resolution=72)

    def erkennen_begradigt(b, seite):
        h = 90 / bild.height
        return b, [Box(seite=seite, x0=0.0, y0=0.0, x1=1.0, y1=h, text="123,4", konfidenz=0.9, quelle="ocr"),
                   Box(seite=seite, x0=0.0, y0=h, x1=1.0, y1=1.0, text="123,4", konfidenz=0.9, quelle="ocr")]

    monkeypatch.setattr(ocr, "erkennen_begradigt", erkennen_begradigt)
    (s,) = seiten_extrahieren(pfad, tmp_path / "out")
    assert s.quelle == "ocr"
    assert [b.farbe for b in s.boxes] == ["rot", "schwarz"]


def test_box_farbe_rundreise_und_alte_daten():
    b = Box(seite=0, x0=0.1, y0=0.2, x1=0.3, y1=0.4, text="x", farbe="rot")
    assert Box.from_dict(b.to_dict()) == b
    alt = {"seite": 0, "x0": 0.1, "y0": 0.2, "x1": 0.3, "y1": 0.4, "text": "x", "konfidenz": 1.0, "quelle": "text"}
    assert Box.from_dict(alt).farbe is None
