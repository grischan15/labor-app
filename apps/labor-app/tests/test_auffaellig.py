from dataclasses import replace

from labor_app.pipeline.boxes import Box
from labor_app.pipeline.funde import FARBE, FLAG
from labor_app.pipeline import pruefpunkte as pp
from labor_app.pipeline.pruefpunkt_text import knoepfe, satz
from labor_app.pipeline.pruefung import plausibilitaet
from labor_app.pipeline.tabelle import AUSGABE_ROLLEN, Zeile, Zelle, flag_von


def zeile(wert="25", farben=("rot",), flag="", referenz="10 - 20"):
    texte = dict(zip(AUSGABE_ROLLEN, ("Ferritin", wert, "ng/ml", referenz, flag, "")))
    zellen = {r: Zelle(t) for r, t in texte.items()}
    zellen["kommentar"] = Zelle("")
    zellen["wert"].boxen = [Box(0, 0.4, 0.1, 0.45, 0.12, wert, farbe=f) for f in farben]
    return Zeile("ergebnis", zellen, 0)


def test_rote_wertbox_ohne_markierung_ist_auffaellig():
    assert flag_von(zeile(), True) == "auffällig"


def test_lab_markierung_geht_vor():
    assert flag_von(zeile(wert="H 25"), True) == "H"
    assert flag_von(zeile(flag="L"), True) == "L"


def test_ohne_rot_als_markierung_bleibt_flag_leer():
    assert flag_von(zeile(), rot_als_markierung=False) == ""


def test_schwarz_oder_unbekannt_ist_kein_flag():
    assert flag_von(zeile(farben=("schwarz",)), True) == ""
    assert flag_von(zeile(farben=(None,)), True) == ""
    assert flag_von(zeile(farben=()), True) == ""


def test_nur_alle_roten_boxen_zaehlen():
    assert flag_von(zeile(farben=("rot", "schwarz")), True) == ""


def test_unklar_gibt_kein_flag_und_einen_fund():
    funde = []
    assert flag_von(zeile(farben=("rot", "unklar")), True, funde=funde, idx=3) == ""
    assert len(funde) == 1
    f = funde[0]
    assert f.art == FARBE and not f.hart and f.zeile == 3 and f.rolle == "wert"
    assert pp.gruppe(f) == pp.GRUPPE_BERICHT
    assert satz(f) == "Die Farbe dieses Werts ist nicht eindeutig. Ist er rot markiert?"
    assert [k["text"] for k in knoepfe(f)] == ["Passt so", "Korrigieren"]


def test_unklar_aber_lab_markierung_kein_fund():
    funde = []
    assert flag_von(zeile(wert="H 25", farben=("unklar",)), True, funde=funde, idx=0) == "H"
    assert funde == []


def test_eindeutig_rot_kein_fund():
    funde = []
    assert flag_von(zeile(), True, funde=funde, idx=0) == "auffällig"
    assert funde == []


def test_wert_ohne_zahl_ist_nicht_auffaellig():
    assert flag_von(zeile(wert="negativ"), True) == ""


def test_standard_ist_nur_lab_markierung():
    assert flag_von(zeile()) == ""


def _extraktion(farbe, rot_als_markierung=True):
    from labor_app.pipeline.tabelle import extrahieren
    from labor_app.pipeline.vorlage import Bereich
    from test_tabelle import SPALTEN, bx, ergebnis, kopfzeile, seite, vorlage
    boxen = kopfzeile(0.20) + ergebnis("Ferritin", "18", "ug/l", "30 - 300", 0.23) + [bx("Ende", 0.06, 0.30)]
    boxen = [replace(b, farbe=farbe) if b.text == "18" else b for b in boxen]
    v = vorlage(Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN))
    v.rot_als_markierung = rot_als_markierung
    return extrahieren(v, [seite(boxen)])


def test_extraktion_erzeugt_farbfund_bei_unklarer_farbe():
    ex = _extraktion("unklar")
    (f,) = [f for f in ex.funde if f.art == FARBE]
    assert f.zeile is not None and ex.zeilen[f.zeile].zellen["wert"].text == "18"
    assert pp.gruppe(f) == pp.GRUPPE_BERICHT and not f.hart


def test_extraktion_ohne_farbfund_bei_klarer_farbe_oder_ohne_rot_als_markierung():
    assert not [f for f in _extraktion("rot").funde if f.art == FARBE]
    assert not [f for f in _extraktion("unklar", rot_als_markierung=False).funde if f.art == FARBE]


def test_plausibilitaet_ignoriert_rote_farbe():
    # Report marked with H/L elsewhere; a red value inside its range must not raise a FLAG finding.
    h = zeile(wert="H 25")
    rot_im_bereich = zeile(wert="15")
    assert not [f for f in plausibilitaet([h, rot_im_bereich]) if f.art == FLAG]
    # A red value with a diverging lab marker is judged by the lab marker only.
    l_rot = zeile(wert="L 15", flag="")
    assert not [f for f in plausibilitaet([h, l_rot]) if f.art == FLAG and "auffällig" in f.meldung]
