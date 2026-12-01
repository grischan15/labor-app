import pytest
from PIL import Image

from conftest import SYNTH_DIR
from labor_app.pipeline import ocr
from labor_app.pipeline.boxes import Box, Seite, beginnt_mit, norm
from labor_app.pipeline.extract import (
    seiten_extrahieren,
    seiten_laden,
    seiten_speichern,
    woerter_zu_zeilen,
)


def w(x0, x1, top, text, h=10):
    return {"x0": x0, "x1": x1, "top": top, "bottom": top + h, "text": text}


def test_norm_faltet_umlaute_und_satzzeichen():
    assert norm("Geb.-Datum:") == "geb datum"
    assert norm("Hämoglobin  ÄÖÜß") == "haemoglobin aeoeuess"


def test_beginnt_mit_unscharf():
    assert beginnt_mit("Entnahme: 27.03.2025", "Entnahme")
    assert beginnt_mit("Entnahrne:", "Entnahme")  # OCR-Fehler rn statt m
    assert not beginnt_mit("Eingang", "Entnahme")
    assert not beginnt_mit("", "Entnahme")


def test_beginnt_mit_kurze_anker_exakt():
    assert not beginnt_mit("Endbefund 01.04.2025", "Ende")
    assert beginnt_mit("Ende der Tabelle", "Ende")
    assert beginnt_mit("LANR: 688", "LANR")
    assert not beginnt_mit("LAN", "LANR")


def test_beginnt_mit_verlangt_wortgrenze():
    # A longer word that merely starts with the anchor is not the anchor (exact and fuzzy branch).
    assert not beginnt_mit("Untersuchungsauftrag vom Hausarzt", "Untersuchung")
    assert beginnt_mit("Untersuchung Ergebnis Referenz", "Untersuchung")
    assert beginnt_mit("Untersuchung", "Untersuchung")
    assert not beginnt_mit("Enderlein", "Ende")
    assert not beginnt_mit("Datumsangabe 12", "Datum")
    assert beginnt_mit("Datum: 01.02.2025", "Datum")
    assert not beginnt_mit("Entnahmeort Praxis", "Entnahme")
    assert beginnt_mit("Entnahrne: 27.03.2025", "Entnahme")  # OCR-Fehler, Fenster kuerzer/laenger als der Anker
    assert beginnt_mit("Entnahme", "Entnahme")


def test_woerter_gleicher_zeile_mit_kleiner_luecke_werden_eine_box():
    boxen = woerter_zu_zeilen([w(10, 40, 100, "Vitamin"), w(43, 60, 101, "B12")], 600, 800, 0)
    assert [b.text for b in boxen] == ["Vitamin B12"]
    b = boxen[0]
    assert b.seite == 0 and b.quelle == "text" and b.konfidenz == 1.0
    assert abs(b.x0 - 10 / 600) < 1e-9 and abs(b.y1 - 111 / 800) < 1e-9


def test_grosse_luecke_trennt_spalten():
    boxen = woerter_zu_zeilen([w(10, 60, 100, "Ferritin"), w(230, 245, 100, "18"), w(310, 335, 100, "µg/l")], 600, 800, 0)
    assert [b.text for b in boxen] == ["Ferritin", "18", "µg/l"]


def test_verschiedene_zeilen_bleiben_getrennt_und_sortiert():
    boxen = woerter_zu_zeilen([w(10, 50, 130, "Zwei"), w(10, 50, 100, "Eins")], 600, 800, 0)
    assert [b.text for b in boxen] == ["Eins", "Zwei"]


def test_box_und_seite_roundtrip():
    b = Box(seite=1, x0=0.1, y0=0.2, x1=0.3, y1=0.25, text="x", konfidenz=0.9, quelle="ocr")
    assert Box.from_dict(b.to_dict()) == b
    assert abs(b.yc - 0.225) < 1e-9 and abs(b.h - 0.05) < 1e-9
    s = Seite(nr=1, boxes=[b], bild="seite_2.png", quelle="ocr")
    assert Seite.from_dict(s.to_dict()) == s


def test_textpdf_nutzt_textebene(tmp_path):
    seiten = seiten_extrahieren(SYNTH_DIR / "labor_a_basis.pdf", tmp_path)
    assert len(seiten) == 1
    s = seiten[0]
    assert s.quelle == "text"
    assert (tmp_path / s.bild).is_file()
    texte = [b.text for b in s.boxes]
    assert "Ferritin" in texte
    assert all(0 <= b.x0 < b.x1 <= 1 and 0 <= b.y0 < b.y1 <= 1 for b in s.boxes)


def test_seiten_json_roundtrip(tmp_path):
    seiten = seiten_extrahieren(SYNTH_DIR / "labor_b.pdf", tmp_path)
    seiten_speichern(seiten, tmp_path / "seiten.json")
    assert seiten_laden(tmp_path / "seiten.json") == seiten


def test_ocr_leeres_bild_liefert_nichts():
    assert ocr.erkennen(Image.new("RGB", (400, 400), "white"), seite=0) == []


@pytest.mark.langsam
def test_scan_nutzt_ocr(tmp_path):
    seiten = seiten_extrahieren(SYNTH_DIR / "labor_a_basis_scan.pdf", tmp_path)
    s = seiten[0]
    assert s.quelle == "ocr"
    treffer = [b for b in s.boxes if "Ferritin" in b.text]
    assert treffer and treffer[0].konfidenz > 0.5 and treffer[0].quelle == "ocr"


@pytest.mark.langsam
def test_schiefer_scan_wird_begradigt(tmp_path):
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(SYNTH_DIR / "labor_a_basis_scan.pdf"))
    bild = pdf[0].render(scale=200 / 72).to_pil().convert("RGB")
    pdf.close()
    schief = tmp_path / "schief.pdf"
    bild.rotate(-1.5, fillcolor="white").save(schief, resolution=200)
    (s,) = seiten_extrahieren(schief, tmp_path / "out")
    name = next(b for b in s.boxes if b.text == "Ferritin")
    referenz = next(b for b in s.boxes if b.text.replace(" ", "") == "30-300")
    assert abs(referenz.yc - name.yc) < 0.005
    assert (tmp_path / "out" / s.bild).is_file()


# --- Versteckter Text: Seiten mit unsichtbarem Text werden per OCR aus dem gerenderten Bild gelesen ---
# Alle Werte fiktiv. Sichtbarer Text in 14 pt, damit die OCR-Tests robust bleiben.


def _pdf(pfad, zeichnen, crop=None, drehung=0):
    """Testseite; bei drehung wird der Inhalt so gezeichnet, dass er nach /Rotate aufrecht erscheint."""
    import pypdfium2 as pdfium
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas

    roh = pfad.with_suffix(".roh.pdf") if drehung else pfad
    c = canvas.Canvas(str(roh), pagesize=landscape(A4) if drehung in (90, 270) else A4)
    if crop:
        c.setCropBox(crop)
    c.translate(*{0: (0, 0), 90: (842, 0), 180: (595, 842), 270: (0, 595)}[drehung])
    c.rotate(drehung)
    c.setFont("Helvetica", 14)
    c.drawString(60, 760, "Hinweis zur Probe und weiterer Text")
    c.drawString(60, 730, "Ferritin 18")
    zeichnen(c)
    c.save()
    if drehung:
        doc = pdfium.PdfDocument(str(roh))
        doc[0].set_rotation(drehung)
        doc.save(str(pfad))
        doc.close()
    return pfad


def _weggeclippt(c, zeichnen):
    c.saveState()
    p = c.beginPath()
    p.rect(40, 500, 0, 300)  # Clip-Pfad ohne Flaeche
    c.clipPath(p, stroke=0, fill=0)
    zeichnen()
    c.restoreState()


def _senkrechte_ziffern(c):
    # wie in echten Berichten: eine Nummer als senkrechte Ziffernspalte am Zeilenanfang, weggeclippt
    def ziffern():
        c.setFont("Helvetica", 14)
        for i, ziffer in enumerate("29646"):
            c.drawString(60, 760 - 15 * i, ziffer)
    _weggeclippt(c, ziffern)


def _gestaucht(c):
    def text():
        t = c.beginText(60, 650)
        t.setFont("Helvetica", 14)
        t.setHorizScale(0.01)  # Tz fast null
        t.textOut("AUFTRAG 987654")
        c.drawText(t)
    _weggeclippt(c, text)


def _teilweise_ueberlagert(c, versteckt, sichtbar, unsichtbar_zeichnen):
    c.drawString(60, 650, sichtbar)
    x = 60 + c.stringWidth(sichtbar[:-1], "Helvetica", 14) - c.stringWidth(versteckt[:-1], "Helvetica", 14)
    unsichtbar_zeichnen(x)


def _a4_ueber_wert4(c):
    _teilweise_ueberlagert(c, "A4", "Wert 4", lambda x: _weggeclippt(c, lambda: c.drawString(x, 650, "A4")))


def _modus(c, x, text, modus):
    t = c.beginText(x, 650)
    t.setFont("Helvetica", 14)
    t.setTextRenderMode(modus)
    t.textOut(text)
    t.setTextRenderMode(0)
    c.drawText(t)


def _z9_ueber_wert9(c):
    _teilweise_ueberlagert(c, "Z9", "Wert 9", lambda x: _modus(c, x, "Z9", 3))


def _tr7(c):
    _modus(c, 60, "AUFTRAG 777333", 7)


def _teilweise_geclippt(c):
    c.saveState()
    p = c.beginPath()
    p.rect(50, 600, 60, 100)  # schneidet die Nummer nach den ersten Zeichen ab
    c.clipPath(p, stroke=0, fill=0)
    c.drawString(60, 650, "Nr 55511122")
    c.restoreState()


def _ausserhalb_crop(c):
    c.drawString(60, 820, "AUFTRAG 444555")  # oberhalb der CropBox
    c.drawString(-45, 400, "SEITE 777")       # links der CropBox


def _form_im_clip(c, name, formular, clip=(40, 450, 0.5, 200)):
    """Form-XObject `name` (von `formular` definiert) unter einem schmalen Clip zeichnen: q ... re W n /name Do Q."""
    formular()
    c.saveState()
    p = c.beginPath()
    p.rect(*clip)
    c.clipPath(p, stroke=0, fill=0)
    c.doForm(name)
    c.restoreState()


def _form_mit_text(c, name, text, x=60, y=500):  # y < 595: auch bei Drehung in der BBox
    c.beginForm(name)
    c.setFont("Helvetica", 14)
    c.drawString(x, y, text)
    c.endForm()


def _clip_um_form(c):
    _form_im_clip(c, "F1", lambda: _form_mit_text(c, "F1", "AUFTRAG 987654"))


def _clip_um_verschachtelte_formen(c):
    def formulare():
        _form_mit_text(c, "G1", "AUFTRAG 246810")
        c.beginForm("G2")
        c.doForm("G1")
        c.endForm()
    _form_im_clip(c, "G2", formulare)


def _transparent(c):
    c.saveState()
    c.setFillAlpha(0)
    c.drawString(60, 650, "AUFTRAG 135791")
    c.restoreState()


def _winzig(c):
    c.setFont("Helvetica", 0.05)
    c.drawString(60, 650, "AUFTRAG 864202")
    c.setFont("Helvetica", 14)


def _gestaucht_ohne_clip(c):
    t = c.beginText(60, 650)
    t.setFont("Helvetica", 14)
    t.setHorizScale(0.01)  # Tz fast null, kein Clip
    t.textOut("AUFTRAG 975310")
    c.drawText(t)


# (Name, Zeichnen, CropBox, versteckter Text, zusaetzlich erwarteter sichtbarer Text)
VERSTECKT = [
    ("ziffernspalte", _senkrechte_ziffern, None, "29646", None),
    ("gestaucht", _gestaucht, None, "987654", None),
    ("a4_ueber_wert4", _a4_ueber_wert4, None, "A4", "Wert"),
    ("tr3_z9_ueber_wert9", _z9_ueber_wert9, None, "Z9", "Wert"),
    ("tr7", _tr7, None, "777333", None),
    ("teilweise_geclippt", _teilweise_geclippt, None, "11122", None),
    ("ausserhalb_crop", _ausserhalb_crop, (20, 20, 575, 800), "444555", None),
    ("clip_um_form", _clip_um_form, None, "987654", None),
    ("clip_um_verschachtelte_formen", _clip_um_verschachtelte_formen, None, "246810", None),
    ("transparent", _transparent, None, "135791", None),
    ("winzig", _winzig, None, "864202", None),
    ("gestaucht_ohne_clip", _gestaucht_ohne_clip, None, "975310", None),
]
IDS = [v[0] for v in VERSTECKT]


@pytest.fixture
def ocr_attrappe(monkeypatch):
    """Ersetzt die OCR (schnelle Tests): merkt sich die Aufrufe und liefert eine Platzhalter-Box."""
    aufrufe = []

    def erkennen_begradigt(bild, seite):
        aufrufe.append(seite)
        return bild, [Box(seite=seite, x0=0.1, y0=0.1, x1=0.2, y1=0.2, text="OCR", konfidenz=0.9, quelle="ocr")]

    monkeypatch.setattr(ocr, "erkennen_begradigt", erkennen_begradigt)
    return aufrufe


@pytest.mark.parametrize("name, zeichnen, crop, versteckt, sichtbar", VERSTECKT, ids=IDS)
@pytest.mark.parametrize("drehung", [0, 90, 180, 270])
def test_seite_mit_verstecktem_text_geht_an_die_ocr(tmp_path, ocr_attrappe, name, zeichnen, crop, versteckt,
                                                   sichtbar, drehung):
    (s,) = seiten_extrahieren(_pdf(tmp_path / f"{name}.pdf", zeichnen, crop, drehung), tmp_path / "out")
    assert s.quelle == "ocr" and ocr_attrappe == [0]
    assert [b.text for b in s.boxes] == ["OCR"]


@pytest.mark.parametrize("drehung", [0, 90, 180, 270])
def test_seite_ohne_versteckten_text_nutzt_textebene(tmp_path, ocr_attrappe, drehung):
    def sichtbarer_clip(c):
        # ein Clip-Pfad, der den Text ganz umschliesst, versteckt nichts
        c.saveState()
        p = c.beginPath()
        p.rect(50, 600, 300, 100)
        c.clipPath(p, stroke=0, fill=0)
        c.drawString(60, 650, "Vitamin B12 450 pg/ml")
        c.restoreState()

    (s,) = seiten_extrahieren(_pdf(tmp_path / "normal.pdf", sichtbarer_clip, drehung=drehung), tmp_path / "out")
    assert s.quelle == "text" and ocr_attrappe == []
    alles = " ".join(b.text for b in s.boxes)
    assert "Hinweis zur Probe" in alles and "Vitamin B12 450 pg/ml" in alles


@pytest.mark.parametrize("drehung", [0, 90, 180, 270])
def test_form_ganz_im_clip_nutzt_textebene(tmp_path, ocr_attrappe, drehung):
    """Verschobenes und skaliertes Formular, dessen Text ganz im Clip um das Do liegt: nichts versteckt."""
    def form(c):
        def formulare():
            c.beginForm("H1")
            c.setFont("Helvetica", 7)
            c.drawString(5, 5, "Vitamin B12 450 pg/ml")  # Unterlaengen bleiben in der BBox des Formulars
            c.endForm()
            c.beginForm("H2")
            c.saveState()
            c.translate(60, 400)  # innerhalb der BBox (reportlab: Seitengroesse, bei Drehung quer)
            c.scale(2, 2)
            c.doForm("H1")
            c.restoreState()
            c.endForm()
        _form_im_clip(c, "H2", formulare, clip=(50, 380, 300, 100))

    (s,) = seiten_extrahieren(_pdf(tmp_path / "form.pdf", form, drehung=drehung), tmp_path / "out")
    assert s.quelle == "text" and ocr_attrappe == []
    assert "Vitamin B12 450 pg/ml" in " ".join(b.text for b in s.boxes)


@pytest.mark.parametrize("zeichnen", [_winzig, _gestaucht_ohne_clip], ids=["winzig", "gestaucht"])
def test_winzige_zeichen_allein_fuehren_zur_ocr(tmp_path, ocr_attrappe, monkeypatch, zeichnen):
    """Auch ohne die pdfium-Schriftgroessenregel greift die Regel fuer winzige pdfplumber-Zeichen."""
    from labor_app.pipeline import extract

    monkeypatch.setattr(extract, "MIN_SCHRIFT_PT", 0.0)
    (s,) = seiten_extrahieren(_pdf(tmp_path / "w.pdf", zeichnen), tmp_path / "out")
    assert s.quelle == "ocr" and ocr_attrappe == [0]


def test_cropbox_ohne_text_ausserhalb_bleibt_textseite(tmp_path, ocr_attrappe):
    (s,) = seiten_extrahieren(_pdf(tmp_path / "crop.pdf", lambda c: None, crop=(20, 20, 575, 800)), tmp_path / "out")
    assert s.quelle == "text" and ocr_attrappe == []
    b = next(b for b in s.boxes if b.text == "Hinweis zur Probe und weiterer Text")
    # Lage bezieht sich auf den sichtbaren Bereich (= gerendertes Bild): x0 = (60 - 20) / 555
    assert abs(b.x0 - 40 / 555) < 0.002


def test_fehler_in_der_erkennung_fuehrt_zur_ocr(tmp_path, ocr_attrappe, monkeypatch):
    from labor_app.pipeline import extract

    def kaputt(*args):
        raise RuntimeError("pdfium")

    monkeypatch.setattr(extract, "_text_versteckt", kaputt)
    (s,) = seiten_extrahieren(_pdf(tmp_path / "normal.pdf", lambda c: None), tmp_path / "out")
    assert s.quelle == "ocr" and ocr_attrappe == [0]


def test_nur_betroffene_seite_geht_an_die_ocr(tmp_path, ocr_attrappe):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    pdf = tmp_path / "zwei.pdf"
    c = canvas.Canvas(str(pdf), pagesize=A4)
    for seite in range(2):
        c.setFont("Helvetica", 14)
        c.drawString(60, 760, "Hinweis zur Probe und weiterer Text")
        c.drawString(60, 730, "Ferritin 18")
        if seite == 1:
            _tr7(c)
        c.showPage()
    c.save()
    seiten = seiten_extrahieren(pdf, tmp_path / "out")
    assert [s.quelle for s in seiten] == ["text", "ocr"] and ocr_attrappe == [1]


@pytest.mark.langsam
@pytest.mark.parametrize("name, zeichnen, crop, versteckt, sichtbar", VERSTECKT, ids=IDS)
def test_versteckter_text_fehlt_in_der_ocr(tmp_path, name, zeichnen, crop, versteckt, sichtbar):
    (s,) = seiten_extrahieren(_pdf(tmp_path / f"{name}.pdf", zeichnen, crop), tmp_path / "out")
    assert s.quelle == "ocr" and all(b.quelle == "ocr" for b in s.boxes)
    alles = " ".join(b.text for b in s.boxes)
    assert versteckt not in alles.replace(" ", "")
    for teil in ["Probe", "Ferritin"] + ([sichtbar] if sichtbar else []):
        assert teil in alles
    assert (tmp_path / "out" / s.bild).is_file()


@pytest.mark.langsam
@pytest.mark.parametrize("drehung", [90, 180, 270])
def test_versteckter_text_fehlt_in_der_ocr_auf_gedrehter_seite(tmp_path, drehung):
    (s,) = seiten_extrahieren(_pdf(tmp_path / "gedreht.pdf", _senkrechte_ziffern, drehung=drehung), tmp_path / "out")
    assert s.quelle == "ocr"
    alles = " ".join(b.text for b in s.boxes)
    assert "29646" not in alles.replace(" ", "")
    # keine versteckte Ziffer klebt am Zeilenanfang
    assert all(b.text[:1] not in "29646" for b in s.boxes if "Probe" in b.text or "Ferritin" in b.text)
    assert "Probe" in alles and "Ferritin" in alles


class _Seite:
    """Stand-in for a pdfplumber page: glued words at the default tolerance, split ones at a narrow tolerance."""

    def __init__(self, geklebt: list[str], getrennt: list[str]):
        self.geklebt, self.getrennt = geklebt, getrennt

    def extract_words(self, x_tolerance=3, extra_attrs=None):
        return [{"text": t} for t in (self.geklebt if x_tolerance >= 3 else self.getrennt)]


def test_woerter_enge_toleranz_nur_bei_geklebter_textebene():
    from labor_app.pipeline.extract import _woerter
    geklebt = ["SeltenePilzeMikrobiota", "Abnahmeam01.02.2000"] * 3 + ["Text"] * 20
    seite = _Seite(geklebt, ["getrennt"])
    assert [w["text"] for w in _woerter(seite)] == ["getrennt"]
    normal = ["Testosteron", "Vitamin", "B12", "E2/Oestradiol"] * 10
    seite = _Seite(normal, ["T", "estosteron"])
    assert [w["text"] for w in _woerter(seite)] == normal  # kerned words stay whole on ordinary pages
