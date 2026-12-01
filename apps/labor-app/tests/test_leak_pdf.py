"""Leak tests of the PDF path: end to end like the user, then search the output (files, text layer, raw bytes, OCR,
QR codes). The table path keeps its own leak test (test_leak.py) unchanged."""
import json

import numpy as np
import pypdfium2 as pdfium
import pytest

from conftest import SYNTH_DIR
from helfer import leck_suche
from labor_app.pipeline import ocr, pdfweg
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.boxes import beginnt_mit, norm
from labor_app.pipeline.funde import BESCHRIFTUNG_FEHLT
from labor_app.pipeline.pruefung import echtwerte_im_text, name_im_text
from labor_app.pipeline.schwaerzen import codes_finden
from labor_app.pipeline.schwaerzung import dateiname, speichern
from test_pdfweg import bericht, conn, lehr_seiten, vorlage_f  # noqa: F401 (fixtures)

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))
AUSGABE_DPI = 200


def wie_anwenderin(pfade, conn, dokument_id):
    """Confirm soft check points, look at every page, release. A hard finding (customer data) fails the test."""
    for _ in range(50):
        offen = [f for f in pdfweg.zustand(pfade, dokument_id)["funde"] if f["status"] == "offen"]
        if not offen:
            break
        f = offen[0]
        assert not f["hart"], f"Harter Fund (Kundendaten) im Test: {f['meldung']}"
        pdfweg.fund_bestaetigen(pfade, conn, dokument_id, f["schluessel"])
    else:
        raise AssertionError("Pruefpunkte nehmen kein Ende")
    for nr in range(pdfweg.zustand(pfade, dokument_id)["seiten"]):
        pdfweg.seite_angesehen(pfade, conn, dokument_id, nr)
    return pdfweg.freigeben(pfade, conn, dokument_id)


def ausgabe_bilder(ziel):
    pdf = pdfium.PdfDocument(str(ziel))
    try:
        return [seite.render(scale=AUSGABE_DPI / 72).to_pil().convert("RGB") for seite in pdf]
    finally:
        pdf.close()


def ocr_texte(bilder) -> list[str]:
    return [" ".join(b.text for b in ocr.erkennen(bild, i)) for i, bild in enumerate(bilder)]


def kein_leck(pfade, ziel, stamm, kunde):
    w = WAHR[stamm]
    assert ziel.is_file()
    assert leck_suche(pfade, w["pii"]) == []
    bilder = ausgabe_bilder(ziel)
    for nr, text in enumerate(ocr_texte(bilder)):
        assert echtwerte_im_text(text, kunde) == [], f"Seite {nr + 1}: Kundendaten per OCR lesbar"
    import cv2

    for bild in bilder:
        grau = np.asarray(bild.convert("L"))
        try:
            ok, inhalte, _, _ = cv2.QRCodeDetector().detectAndDecodeMulti(grau)
        except cv2.error:
            ok, inhalte = False, []
        assert not ok or not any(inhalte), "QR-Code im Ergebnis lesbar"
        for x0, y0, x1, y1 in codes_finden(bild):  # a code still found must be black in its middle
            h, b = grau.shape
            mitte = grau[int((y0 + (y1 - y0) / 4) * h):int((y1 - (y1 - y0) / 4) * h),
                         int((x0 + (x1 - x0) / 4) * b):int((x1 - (x1 - x0) / 4) * b)]
            assert mitte.size == 0 or float((mitte < 40).mean()) > 0.9, "Code im Ergebnis nicht schwarz"


def _durchlauf(pfade, conn, lehr_seiten, stamm):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn, stamm)
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"
    return did, kunde


def test_leck_text(pfade, conn, lehr_seiten):
    did, kunde = _durchlauf(pfade, conn, lehr_seiten, "labor_f")
    kein_leck(pfade, wie_anwenderin(pfade, conn, did), "labor_f", kunde)


def test_leck_verschoben(pfade, conn, lehr_seiten):
    did, kunde = _durchlauf(pfade, conn, lehr_seiten, "labor_f_verschoben")
    kein_leck(pfade, wie_anwenderin(pfade, conn, did), "labor_f_verschoben", kunde)


def test_leck_scan(pfade, conn, lehr_seiten):
    did, kunde = _durchlauf(pfade, conn, lehr_seiten, "labor_f_scan")
    kein_leck(pfade, wie_anwenderin(pfade, conn, did), "labor_f", kunde)


def test_leck_folgeseite_ohne_beschriftung(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    pfad = v.dokument_ordner(pfade, did) / "seiten.json"
    roh = json.loads(pfad.read_text(encoding="utf-8"))
    for b in roh[1]["boxes"]:  # the header label of page 2 is no longer found
        if beginnt_mit(b["text"], "Patient(in)"):
            b["text"] = "Pt." + b["text"].split(":", 1)[1] if ":" in b["text"] else "Pt."
    pfad.write_text(json.dumps(roh), encoding="utf-8")
    pdfweg.vorbereiten(pfade, conn, did)
    funde = pdfweg.zustand(pfade, did)["funde"]
    assert any(f["art"] == BESCHRIFTUNG_FEHLT and f["seite"] == 1 for f in funde)
    kein_leck(pfade, wie_anwenderin(pfade, conn, did), "labor_f", kunde)


def test_alte_arzt_vorlage_schwaerzt_immer(pfade, conn, lehr_seiten):
    """A template saved while the physician switch existed (box marked `arzt`, switch off) still loads; the box now
    always applies, so the physician's name is never readable (more black never leaks)."""
    d = vorlage_f(lehr_seiten).to_dict()
    d["kaesten"][-1]["arzt"] = True  # the box on the physician line
    d["arzt_schwaerzen"] = False
    pfade.schwaerz_vorlagen.mkdir(parents=True, exist_ok=True)
    (pfade.schwaerz_vorlagen / dateiname(d["name"])).write_text(json.dumps(d), encoding="utf-8")
    arzt = norm(WAHR["labor_f"]["arzt"]).split()[-1]
    did, kunde = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"
    ziel = wie_anwenderin(pfade, conn, did)
    assert not name_im_text(arzt, ocr_texte(ausgabe_bilder(ziel))[0])
    kein_leck(pfade, ziel, "labor_f", kunde)


@pytest.mark.parametrize("stamm", ["labor_f"])
def test_ausgabe_nur_bilder(pfade, conn, lehr_seiten, stamm):
    did, _ = _durchlauf(pfade, conn, lehr_seiten, stamm)
    ziel = wie_anwenderin(pfade, conn, did)
    roh = ziel.read_bytes()
    for verboten in (b"/Annots", b"/AcroForm", b"/EmbeddedFiles", b"/Outlines", b"/Info", b"/Font"):
        assert verboten not in roh
    pdf = pdfium.PdfDocument(str(ziel))
    try:
        assert len(pdf) == 2
        assert all(seite.get_textpage().get_text_range() == "" for seite in pdf)
    finally:
        pdf.close()
