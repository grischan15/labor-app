import json
from datetime import date

import numpy as np
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw, ImageFont

from conftest import SYNTH_DIR
from labor_app.db import Kunde
from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.schwaerzen import (Code, Treffer, anwenden, codes_finden, endkontrolle_a, endkontrolle_b,
                                           maske_bauen, pdf_bauen)
from labor_app.pipeline.schwaerzung import Flaeche

GRETA = Kunde(kunden_id="K-2026-001", vorname="Greta", nachname="Fiktivhain", geburtsdatum=date(1979, 3, 14),
              geschlecht="w", angelegt="2026-10-21")


def _wahrheit():
    return json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))


def _kopf(r):
    return Flaeche("0|kopf", "kopf", r)


def _kasten(r, i=0):
    return Flaeche(f"0|kasten|{i}", "kasten", r)


def test_maske_reihenfolge():
    m = maske_bauen([_kopf((0, 0, 1, 0.2)), _kasten((0.15, 0.06, 0.2, 0.08))], [(0.1, 0.05, 0.3, 0.1)], 1000, 1000)
    assert m.shape == (1000, 1000) and m.dtype == bool
    assert not m[70, 120] and not m[90, 250]          # in frei, outside the box
    assert m[70, 170]                                 # in the box: boxes always win
    assert m[10, 500] and m[150, 50] and m[199, 999]  # rest of the header
    assert not m[250, 500]                            # below the header


def test_maske_codes_gewinnen_gegen_frei():
    m = maske_bauen([_kopf((0, 0, 1, 0.2)), Flaeche("0|code|0", "code", (0.5, 0.05, 0.6, 0.1))], [(0, 0, 1, 0.2)],
                    100, 100)
    assert m[7, 55] and not m[2, 20]


def test_maske_frei_wirkt_nur_in_kopf_und_fuss():
    frei = [(0.0, 0.0, 1.0, 1.0)]
    m = maske_bauen([_kopf((0, 0, 1, 0.2)), Flaeche("0|fuss", "fuss", (0, 0.9, 1, 1)), _kasten((0.4, 0.4, 0.6, 0.6))],
                    frei, 100, 100)
    assert not m[10, 50] and not m[95, 50]  # header and footer released
    assert m[50, 50]                         # the box is never released


def test_maske_ohne_flaechen_leer():
    assert not maske_bauen([], [], 50, 50).any()


def test_codes_finden_liefert_code_objekte():
    q = _wahrheit()["labor_f"]["qr"]
    pdf = pdfium.PdfDocument(str(SYNTH_DIR / "labor_f.pdf"))
    bild = pdf[0].render(scale=200 / 72).to_pil().convert("RGB")
    pdf.close()
    codes = codes_finden(bild)
    treffer = [c for c in codes if c.rechteck[0] <= q[0] and c.rechteck[1] <= q[1] and c.rechteck[2] >= q[2]
               and c.rechteck[3] >= q[3]]
    assert treffer and all(isinstance(c, Code) and c.sicher and c.art == "qr" for c in treffer)
    x0, y0, x1, y1 = treffer[0]  # unpacks like a rectangle
    assert (x0, y0, x1, y1) == tuple(treffer[0].rechteck)


def test_anwenden_schwarz():
    rng = np.random.default_rng(1)
    arr = rng.integers(1, 255, (60, 80, 3), dtype=np.uint8)
    maske = np.zeros((60, 80), bool)
    maske[10:20, 30:50] = True
    out = np.asarray(anwenden(Image.fromarray(arr), maske))
    assert (out[maske] == 0).all()
    assert (out[~maske] == arr[~maske]).all()


def test_anwenden_falsche_groesse():
    with pytest.raises(ValueError):
        anwenden(Image.new("RGB", (10, 10)), np.zeros((5, 5), bool))


def test_codes_finden_qr_labor_f():
    q = _wahrheit()["labor_f"]["qr"]
    pdf = pdfium.PdfDocument(str(SYNTH_DIR / "labor_f.pdf"))
    bild = pdf[0].render(scale=200 / 72).to_pil().convert("RGB")
    pdf.close()
    rechtecke = codes_finden(bild)
    assert any(r[0] <= q[0] and r[1] <= q[1] and r[2] >= q[2] and r[3] >= q[3] for r in rechtecke), rechtecke


def test_codes_finden_leeres_bild():
    assert codes_finden(Image.new("RGB", (400, 400), "white")) == []


def test_pdf_ohne_text_und_metadaten(tmp_path):
    bilder = []
    for i, farbe in enumerate(("white", "gray")):
        b = Image.new("RGB", (600, 850), farbe)
        ImageDraw.Draw(b).text((50, 50), "Greta Fiktivhain", fill="black")
        bilder.append(tmp_path / f"geschwaerzt_{i + 1}.png")
        b.save(bilder[-1])
    ziel = tmp_path / "out" / "K-2026-001_2026-10-09_01.pdf"
    ziel.parent.mkdir()
    pdf_bauen(bilder, ziel)
    assert ziel.exists() and not list(ziel.parent.glob("*.tmp"))
    pdf = pdfium.PdfDocument(str(ziel))
    assert len(pdf) == 2
    for seite in pdf:
        assert seite.get_textpage().get_text_range() == ""
    assert not any(pdf.get_metadata_dict().values())
    pdf.close()
    roh = ziel.read_bytes()
    for verboten in (b"/Annots", b"/AcroForm", b"/EmbeddedFiles", b"/Outlines", b"/Info", b"Fiktivhain"):
        assert verboten not in roh


def test_pdf_bauen_leer_wirft(tmp_path):
    with pytest.raises(ValueError):
        pdf_bauen([], tmp_path / "x.pdf")
    assert not (tmp_path / "x.pdf").exists()


def _seite(*boxen: tuple[float, float, float, float, str]) -> Seite:
    return Seite(nr=0, boxes=[Box(0, x0, y0, x1, y1, t) for x0, y0, x1, y1, t in boxen], bild="seite_1.png",
                 quelle="text")


def test_endkontrolle_a_findet_sichtbaren_namen():
    seite = _seite((0.1, 0.1, 0.5, 0.12, "Patient(in): Greta Fiktivhain"), (0.1, 0.3, 0.5, 0.32, "Ferritin 18"))
    leer = np.zeros((1000, 1000), bool)
    arten = {t.art for t in endkontrolle_a(seite, leer, GRETA)}
    assert arten == {"Vorname", "Nachname"}
    assert all(t.quelle == "lesung" and t.seite == 0 for t in endkontrolle_a(seite, leer, GRETA))
    voll = maske_bauen([_kasten((0.1, 0.1, 0.5, 0.12))], [], 1000, 1000)
    assert endkontrolle_a(seite, voll, GRETA) == []
    halb = maske_bauen([_kasten((0.1, 0.1, 0.3, 0.12))], [], 1000, 1000)
    assert {t.art for t in endkontrolle_a(seite, halb, GRETA)} == {"Vorname", "Nachname"}


def test_endkontrolle_a_name_ueber_zwei_boxen():
    seite = _seite((0.1, 0.1, 0.2, 0.12, "Patient(in): Fiktiv"), (0.21, 0.1, 0.3, 0.12, "hain"))
    treffer = endkontrolle_a(seite, np.zeros((100, 100), bool), GRETA)
    assert [t.art for t in treffer] == ["Nachname"]


def test_endkontrolle_a_geburtsdatum():
    seite = _seite((0.1, 0.1, 0.5, 0.12, "Geburtsdatum: 14.03.1979"))
    (t,) = endkontrolle_a(seite, np.zeros((100, 100), bool), GRETA)
    assert t.art == "Geburtsdatum" and t.ausnahme_moeglich is True
    assert t.schluessel == "lesung|0|Geburtsdatum|0.1,0.1,0.5,0.12"


def _bild_mit_text(zeilen: list[str]) -> Image.Image:
    bild = Image.new("RGB", (1400, 600), "white")
    zeichnen = ImageDraw.Draw(bild)
    schrift = ImageFont.load_default(size=40)
    for i, zeile in enumerate(zeilen):
        zeichnen.text((60, 60 + i * 90), zeile, fill="black", font=schrift)
    return bild


@pytest.mark.langsam
def test_endkontrolle_b_ocr():
    bild = _bild_mit_text(["Patient(in): Greta Fiktivhain", "Ferritin 18 ug/l Referenz 30 - 300",
                           "Vitamin D 34 ng/ml Referenz 30 - 100"])
    treffer, lesbar = endkontrolle_b(bild, 0, GRETA)
    assert lesbar is True
    assert {"Vorname", "Nachname"} <= {t.art for t in treffer}
    assert all(t.quelle == "ergebnis" and t.seite == 0 for t in treffer)
    treffer, lesbar = endkontrolle_b(Image.new("RGB", (1400, 600), "white"), 1, GRETA)
    assert treffer == [] and lesbar is False


def test_endkontrolle_b_schwarze_seite_ist_lesbar():
    treffer, lesbar = endkontrolle_b(Image.new("RGB", (400, 600), "black"), 0, GRETA)
    assert treffer == [] and lesbar is True


def test_endkontrolle_jeder_treffer_akzeptierbar():
    assert Treffer(seite=0, bbox=[0, 0, 1, 1], art="Geburtsdatum", quelle="lesung").ausnahme_moeglich is True
    assert Treffer(seite=0, bbox=[0, 0, 1, 1], art="Vorname", quelle="lesung").ausnahme_moeglich is True
    assert Treffer(seite=0, bbox=[0, 0, 1, 1], art="Nachname", quelle="ergebnis").ausnahme_moeglich is True


def test_fixture_labor_f_wahrheit():
    w = _wahrheit()
    for stamm in ("labor_f", "labor_f_verschoben"):
        assert (SYNTH_DIR / f"{stamm}.pdf").exists()
        assert w[stamm]["arzt"] == "Erfunden Arztmann"
    assert (SYNTH_DIR / "labor_f_scan.pdf").exists()
    pii = w["labor_f"]["pii"]
    assert {"Greta Fiktivhain", "FIKTIVHAIN", "14.03.1979"} <= set(pii)
    assert any("FIKTIVHAIN" in p and ";" in p for p in pii)  # QR content
