"""Scan reading errors and rating rows in tables (synthetic boxes only)."""
import pytest

from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.tabelle import _bereich_boxen, extrahieren, name_schluessel
from labor_app.pipeline.vorlage import Bereich, Spalte, Vorlage

H = 0.012
START_X = 0.06

SPALTEN = [Spalte("parameter", 0.04, 0.3967), Spalte("flag", 0.3967, 0.422), Spalte("wert", 0.422, 0.5),
           Spalte("einheit", 0.5, 0.6), Spalte("referenz", 0.6, 0.75), Spalte("vorwert", 0.85, 0.98)]


def bx(text, x0, y, seite=0, w=0.08):
    return Box(seite, x0, y - H / 2, x0 + w, y + H / 2, text, 1.0, "ocr")


def vorlage(**kw):
    return Vorlage("T", "Labor T", ["Labor T"],
                   [Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], START_X, SPALTEN)], **kw)


def kopf(y, seite=0, dx=0.0):
    return [bx("Untersuchung", START_X + dx, y, seite), bx("Ergebnis", 0.43 + dx, y, seite),
            bx("Referenz", 0.61 + dx, y, seite)]


def zeile(name, wert, y, seite=0, dx=0.0, x=0.047, einheit="mg/l", ref="1 - 2", flag_x=None, vorwert=None):
    boxen = [bx(name, x + dx, y, seite, w=0.15), bx(wert, 0.43 + dx, y, seite, w=0.05)]
    if einheit:
        boxen.append(bx(einheit, 0.51 + dx, y, seite, w=0.05))
    if ref:
        boxen.append(bx(ref, 0.61 + dx, y, seite, w=0.1))
    if flag_x is not None:
        boxen.append(bx("+", flag_x, y, seite, w=0.008))
    if vorwert:
        boxen.append(bx(vorwert, 0.86 + dx, y, seite, w=0.05))
    return boxen


def seiten(*listen):
    return [Seite(nr, boxen, f"seite_{nr + 1}.png", "ocr") for nr, boxen in enumerate(listen)]


def ergebnisse(ex):
    return [z for z in ex.zeilen if z.art == "ergebnis" and not z.entfernt]


def nach_name(ex, name):
    return next(z for z in ergebnisse(ex) if z.zellen["parameter"].text == name)


def alle_texte(z):
    return " ".join(c.text for c in z.zellen.values())


# --- C1: column shift per page ---

def _verschobene_folgeseite(dx1):
    s0 = kopf(0.20) + zeile("Ferritin", "18", 0.23) + zeile("TSH", "2.1", 0.26)
    s1 = kopf(0.20, 1, dx=dx1) + zeile("Leukozyten", "12.0", 0.23, 1, dx=dx1, flag_x=0.391) + [bx("Ende", 0.06, 0.30, 1)]
    return seiten(s0, s1)


def test_versatz_je_seite_findet_flag_auf_folgeseite():
    ex = extrahieren(vorlage(), _verschobene_folgeseite(-0.009))
    z = nach_name(ex, "Leukozyten")
    assert z.zellen["flag"].text == "+"
    assert z.zellen["wert"].text == "12.0"
    v = vorlage()
    *_, g = _bereich_boxen(_verschobene_folgeseite(-0.009), v, v.bereiche[0], idx=0)
    assert g.dx_je_seite[0] == pytest.approx(0.0)
    assert g.dx_je_seite[1] == pytest.approx(-0.009)


def test_versatz_zu_gross_wird_ignoriert():
    s0 = kopf(0.20) + zeile("Ferritin", "18", 0.23) + zeile("TSH", "2.1", 0.26)
    # Header shifted 0.05 (OCR noise), the rows themselves are not shifted.
    s1 = kopf(0.20, 1, dx=0.05) + zeile("Leukozyten", "12.0", 0.23, 1, flag_x=0.40) + [bx("Ende", 0.06, 0.30, 1)]
    v = vorlage()
    *_, g = _bereich_boxen(seiten(s0, s1), v, v.bereiche[0], idx=0)
    assert g.dx_je_seite[1] == pytest.approx(g.dx_je_seite[0])
    assert nach_name(extrahieren(v, seiten(s0, s1)), "Leukozyten").zellen["flag"].text == "+"


def test_seite_ohne_kopfzeile_erbt_versatz():
    dx = -0.009
    s0 = kopf(0.20) + zeile("Ferritin", "18", 0.23) + zeile("TSH", "2.1", 0.26)
    s1 = kopf(0.20, 1, dx=dx) + zeile("Leukozyten", "12.0", 0.23, 1, dx=dx)
    s2 = zeile("Erythrozyten", "5.9", 0.10, 2, dx=dx, flag_x=0.391) + [bx("Ende", 0.06, 0.30, 2)]
    v = vorlage()
    *_, g = _bereich_boxen(seiten(s0, s1, s2), v, v.bereiche[0], idx=0)
    assert g.dx_je_seite[2] == pytest.approx(dx)
    assert nach_name(extrahieren(v, seiten(s0, s1, s2)), "Erythrozyten").zellen["flag"].text == "+"


# --- C2: multi-line table header ---

def test_zweite_kopfzeile_wird_nicht_inhalt():
    s0 = kopf(0.20) + [bx("Entscheidungswert", 0.61, 0.215, w=0.12)] \
        + zeile("Ferritin", "18", 0.232, ref="0.16 - 1.00")
    entscheid_1 = bx("Entscheidungswert", 0.61, 0.115, 1, w=0.12)
    s1 = kopf(0.10, 1) + [entscheid_1] + zeile("TSH", "2.1", 0.132, 1, ref="0.27 - 4.20") \
        + [bx("Ende", 0.06, 0.30, 1)]
    ex = extrahieren(vorlage(), seiten(s0, s1))
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin", "TSH"]
    assert not any("Entscheidungswert" in alle_texte(z) for z in ergebnisse(ex))
    assert nach_name(ex, "Ferritin").zellen["referenz"].text == "0.16 - 1.00"
    assert nach_name(ex, "TSH").zellen["referenz"].text == "0.27 - 4.20"
    # The repeated header's second line is removed like the header itself (stays outside, traceable).
    assert not any(entscheid_1 in b for z in ex.zeilen for b in (c.boxen for c in z.zellen.values()))
    assert entscheid_1 in ex.aussen


def test_erste_ergebniszeile_bleibt_nach_kopf():
    s0 = kopf(0.20) + zeile("Ferritin", "18", 0.214) + [bx("Blutbild", 0.047, 0.23, w=0.1)] \
        + zeile("TSH", "2.1", 0.245)
    s1 = kopf(0.10, 1) + zeile("Zink", "90", 0.114, 1) + [bx("Ende", 0.06, 0.30, 1)]
    ex = extrahieren(vorlage(), seiten(s0, s1))
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin", "TSH", "Zink"]
    assert "Blutbild" in [z.zellen["text"].text for z in ex.zeilen if z.art == "text"]


# --- B1/B2: rating rows become hints ---

def _normale():
    return kopf(0.20) + zeile("CRP", "0.4", 0.23) + zeile("Ferritin", "18", 0.26)


def test_beurteilungszeilen_werden_hinweis():
    boxen = _normale() + zeile("HbA1c", "5.4", 0.29, einheit="%", ref="") \
        + zeile("Kein Diabetes mellitus", "< 5.7", 0.32, x=0.085, einheit="", ref="") \
        + zeile("Diabetes mellitus", "> 6.4", 0.35, x=0.085, einheit="", ref="") + [bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), seiten(boxen))
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["CRP", "Ferritin", "HbA1c"]
    k = nach_name(ex, "HbA1c").zellen["kommentar"]
    assert k.text == "Kein Diabetes mellitus < 5.7 · Diabetes mellitus > 6.4"
    assert len(k.boxen) == 4
    assert not any(z.art == "text" for z in ex.zeilen)


def test_beurteilung_ueber_seitenwechsel_und_kommentar_davor():
    s0 = _normale() + zeile("HbA1c", "5.4", 0.29, einheit="%", ref="") \
        + [bx("Nuechternwert.", 0.085, 0.31, w=0.1)]
    s1 = zeile("Kein Diabetes mellitus", "< 5.7", 0.10, 1, x=0.085, einheit="", ref="") + [bx("Ende", 0.06, 0.30, 1)]
    ex = extrahieren(vorlage(), seiten(s0, s1))
    assert nach_name(ex, "HbA1c").zellen["kommentar"].text == "Nuechternwert. · Kein Diabetes mellitus < 5.7"


def test_nachweisgrenze_bleibt_messwert():
    boxen = _normale() + zeile("CRP hs", "< 0.5", 0.29) \
        + zeile("Kein Diabetes mellitus", "< 5.7", 0.32, x=0.085, vorwert="5.1") + [bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), seiten(boxen))
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["CRP", "Ferritin", "CRP hs", "Kein Diabetes mellitus"]
    assert all(z.zellen["kommentar"].text == "" for z in ergebnisse(ex))


def test_beurteilungszeile_ohne_vorgaenger_wird_text():
    boxen = _normale() + [bx("Diabetes", 0.047, 0.29, w=0.1)] \
        + zeile("Kein Diabetes mellitus", "< 5.7", 0.32, x=0.085, einheit="", ref="") + [bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), seiten(boxen))
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["CRP", "Ferritin"]
    texte = [z for z in ex.zeilen if z.art == "text"]
    assert [z.zellen["text"].text for z in texte] == ["Diabetes", "Kein Diabetes mellitus < 5.7"]
    assert texte[0].ueberschrift is True and texte[1].ueberschrift is False
    assert nach_name(ex, "Ferritin").zellen["kommentar"].text == ""


def test_kein_messwert_aus_vorlage():
    boxen = _normale() + zeile("HbA1c", "5.4", 0.29, einheit="%", ref="") \
        + zeile("Diabetes  Mellitus", "> 6.4", 0.32, einheit="", ref="") + [bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(kein_messwert=["diabetes mellitus"]), seiten(boxen))
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["CRP", "Ferritin", "HbA1c"]
    assert nach_name(ex, "HbA1c").zellen["kommentar"].text == "Diabetes  Mellitus > 6.4"
    # Without the template entry the same row stays a value.
    assert len(ergebnisse(extrahieren(vorlage(), seiten(boxen)))) == 4


def test_name_schluessel():
    assert name_schluessel("  Diabetes   Mellitus ") == "diabetes mellitus"
