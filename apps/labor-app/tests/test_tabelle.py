import json

from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.extract import seiten_extrahieren
from labor_app.pipeline.funde import BEREICH, VOLLSTAENDIGKEIT
from labor_app.pipeline.tabelle import (AUSGABE_ROLLEN, UNLESERLICH, Zeile, extrahieren, flag_von, fussnote_entfernen, einheit_von,
                                        wert_von)
from labor_app.pipeline.vorlage import Ausschluss, Bereich, Feld, Spalte, Vorlage

from conftest import SYNTH_DIR

H = 0.012


def bx(text, x0, y, seite=0, w=0.08, konf=1.0):
    return Box(seite, x0, y - H / 2, x0 + w, y + H / 2, text, konf, "ocr" if konf < 1 else "text")


SPALTEN = [Spalte("parameter", 0.05, 0.35), Spalte("flag", 0.35, 0.38), Spalte("wert", 0.38, 0.5),
           Spalte("einheit", 0.5, 0.6), Spalte("referenz", 0.6, 0.75), Spalte("ignorieren", 0.75, 0.85),
           Spalte("vorwert", 0.85, 0.98)]


def vorlage(*bereiche, kopf=0.0, fuss=1.0, fussnoten=False):
    if not bereiche:
        bereiche = (Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN),)
    return Vorlage("T", "Labor T", ["Labor T"], list(bereiche), [Feld("probendatum", "Entnahme")],
                   seitenkopf_bis=kopf, seitenfuss_ab=fuss, fussnoten_marker=fussnoten)


def kopfzeile(y, seite=0, dx=0.0):
    return [bx("Untersuchung", 0.06 + dx, y, seite), bx("Ergebnis", 0.39 + dx, y, seite),
            bx("Referenz", 0.61 + dx, y, seite)]


def ergebnis(name, wert, einheit, ref, y, seite=0, dx=0.0, flag=None, vorwert=None):
    boxen = [bx(name, 0.06 + dx, y, seite), bx(wert, 0.39 + dx, y, seite, w=0.05),
             bx(einheit, 0.51 + dx, y, seite, w=0.05), bx(ref, 0.61 + dx, y, seite, w=0.1)]
    if flag:
        boxen.append(bx(flag, 0.355 + dx, y, seite, w=0.01, konf=0.59))
    if vorwert:
        boxen.append(bx(vorwert, 0.86 + dx, y, seite))
    return boxen


def seite(boxen, nr=0):
    return Seite(nr, boxen, f"seite_{nr + 1}.png", "ocr")


def ergebnisse(ex):
    return [z for z in ex.zeilen if z.art == "ergebnis" and not z.entfernt]


def test_einfache_tabelle_und_aussen():
    boxen = [bx("Erika Musterfrau", 0.1, 0.10)] + kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) \
        + [bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    (z,) = ergebnisse(ex)
    assert {r: z.zellen[r].text for r in ("parameter", "wert", "einheit", "referenz")} == \
        {"parameter": "Ferritin", "wert": "18", "einheit": "µg/l", "referenz": "30 - 300"}
    assert "Erika Musterfrau" in [b.text for b in ex.aussen]
    assert not any("Untersuchung" in z.zellen.get("text", z.zellen.get("parameter")).text for z in ex.zeilen)
    assert ex.funde == []


def test_verschiebung_ueber_start_anker():
    dx = 0.03
    boxen = kopfzeile(0.20, dx=dx) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23, dx=dx) + [bx("Ende", 0.06, 0.3)]
    (z,) = ergebnisse(extrahieren(vorlage(), [seite(boxen)]))
    assert (z.zellen["wert"].text, z.zellen["einheit"].text) == ("18", "µg/l")


def test_fortsetzung_geht_an_naechstgelegene_zeile():
    boxen = kopfzeile(0.20) + ergebnis("Natrium", "137", "mmol/l", "136-145", 0.300) + [
        bx("3.4-5.1 (Plasma)", 0.61, 0.318, w=0.12),
        bx("Kalium (Serum)", 0.06, 0.326), bx("4.8", 0.39, 0.326, w=0.04), bx("mmol/l", 0.51, 0.326, w=0.05),
        bx("3.6-5.4 (Serum)", 0.61, 0.334, w=0.12),
        bx("Ende", 0.06, 0.40)]
    natrium, kalium = ergebnisse(extrahieren(vorlage(), [seite(boxen)]))
    assert natrium.zellen["referenz"].text == "136-145"
    assert kalium.zellen["referenz"].text == "3.4-5.1 (Plasma) / 3.6-5.4 (Serum)"


def test_mehrseitig_mit_kopfband_und_wiederholtem_tabellenkopf():
    s1 = kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) + [bx("Seite 1 / 2", 0.8, 0.95)]
    s2 = [bx("Erika Musterfrau", 0.1, 0.05, 1)] + kopfzeile(0.20, 1) \
        + ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23, 1) + [bx("Ende", 0.06, 0.3, 1)]
    ex = extrahieren(vorlage(kopf=0.12, fuss=0.92), [seite(s1, 0), seite(s2, 1)])
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin", "TSH"]
    texte = [z.zellen["text"].text for z in ex.zeilen if z.art == "text"]
    assert texte == []
    assert {"Erika Musterfrau", "Seite 1 / 2"} <= {b.text for b in ex.aussen}


def test_ende_fehlt_gibt_fund_und_respektiert_fussband():
    boxen = kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) + [bx("Geschaeftsfuehrung Dr. X", 0.1, 0.95)]
    ex = extrahieren(vorlage(fuss=0.92), [seite(boxen)])
    assert [f.art for f in ex.funde] == [BEREICH]
    assert len(ergebnisse(ex)) == 1
    assert not any("Geschaeftsfuehrung" in z.zellen.get("text", z.zellen.get("parameter")).text for z in ex.zeilen)


def test_start_fehlt_gibt_fund():
    ex = extrahieren(vorlage(), [seite([bx("Irgendwas", 0.1, 0.2)])])
    assert [f.art for f in ex.funde] == [BEREICH] and ex.zeilen == []


def test_textzeile_unleserlich_und_rauschen():
    boxen = kopfzeile(0.20) + ergebnis("Glucose", "112", "mg/dl", "74 - 100", 0.23, flag="+") + [
        bx("Hinweis: Nuechternwert", 0.08, 0.25, w=0.3), bx("dsr r n (n", 0.40, 0.25, w=0.2, konf=0.58),
        bx("V", 0.20, 0.27, w=0.01, konf=0.5),
        bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    (z,) = ergebnisse(ex)
    assert flag_von(z) == "H"
    assert [t for t in ex.zeilen if t.art == "text"] == []
    assert z.zellen["kommentar"].text == f"Hinweis: Nuechternwert {UNLESERLICH}"


def test_ignorieren_spalte_und_box_ausserhalb_der_spalten():
    boxen = kopfzeile(0.20) + ergebnis("Glucose", "112", "mg/dl", "74 - 100", 0.23) + [
        bx("PHOT", 0.76, 0.23, w=0.05), bx("Rest", 0.99, 0.23, w=0.005), bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    (z,) = ergebnisse(ex)
    assert "PHOT" not in " ".join(c.text for c in z.zellen.values())
    assert [f.art for f in ex.funde] == [VOLLSTAENDIGKEIT]


def test_textbereich():
    text = Bereich("text", "Beurteilung", "Beurteilung", ["Ende"])
    boxen = [bx("Beurteilung:", 0.06, 0.40), bx("Eisenspeicher erniedrigt.", 0.06, 0.42, w=0.4),
             bx("Vitamin D niedrig.", 0.06, 0.44, w=0.3), bx("Ende", 0.06, 0.5)]
    ex = extrahieren(vorlage(text), [seite(boxen)])
    assert [(z.art, z.abschnitt, z.zellen["text"].text) for z in ex.zeilen] == [
        ("text", 0, "Eisenspeicher erniedrigt."), ("text", 0, "Vitamin D niedrig.")]


def test_fussnote_entfernen():
    assert [fussnote_entfernen(t) for t in ("Glucose¹", "Lipase1", "HDL-Cholesterin1", "Vitamin B12",
                                            "Vitamin B1", "Creatinin (Jaffé)1")] == \
        ["Glucose", "Lipase", "HDL-Cholesterin", "Vitamin B12", "Vitamin B1", "Creatinin (Jaffé)"]


def test_fussnoten_marker_wirkt_nur_wenn_aktiv():
    boxen = kopfzeile(0.20) + ergebnis("Lipase1", "18", "U/l", "13-60", 0.23) + [bx("Ende", 0.06, 0.3)]
    assert ergebnisse(extrahieren(vorlage(), [seite(boxen)]))[0].zellen["parameter"].text == "Lipase1"
    assert ergebnisse(extrahieren(vorlage(fussnoten=True), [seite(boxen)]))[0].zellen["parameter"].text == "Lipase"


def test_verschmolzene_wert_einheit():
    boxen = kopfzeile(0.20) + [bx("Leukozyten", 0.06, 0.23), bx("8.0 Tsnd/ul", 0.39, 0.23, w=0.09),
                               bx("Ende", 0.06, 0.3)]
    (z,) = ergebnisse(extrahieren(vorlage(), [seite(boxen)]))
    assert wert_von(z).zahl == 8.0 and einheit_von(z) == "Tsnd/ul"


def test_zeile_roundtrip():
    boxen = kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) + [bx("Ende", 0.06, 0.3)]
    z = extrahieren(vorlage(), [seite(boxen)]).zeilen[0]
    assert Zeile.from_dict(z.to_dict()) == z
    assert z.seite == 0 and z.bbox[0] <= 0.06


def _synth(stamm, tmp_path):
    v = Vorlage.from_dict(json.loads((SYNTH_DIR / "vorlagen" / f"{stamm}.json").read_text(encoding="utf-8")))
    return extrahieren(v, seiten_extrahieren(SYNTH_DIR / f"{stamm}.pdf", tmp_path))


def test_synthetisch_labor_a_gross(tmp_path):
    wahr = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))["labor_a_gross"]
    ex = _synth("labor_a_gross", tmp_path)
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == [r["parameter"] for r in wahr["zeilen"]]
    assert [wert_von(z).zahl_text for z in ergebnisse(ex)] == [r["wert"] for r in wahr["zeilen"]]
    # Indented comment lines now hang on their result row as its hint.
    texte = [z.zellen["text"].text for z in ex.zeilen if z.art == "text"]
    kommentare = [z.zellen["kommentar"].text for z in ergebnisse(ex)]
    for erwartet in wahr["beurteilung"] + wahr["kommentare"]:
        assert erwartet in texte or erwartet in kommentare
    alles = " ".join(c.text for z in ex.zeilen for c in z.zellen.values())
    for pii in wahr["pii"]:
        assert pii not in alles


def test_synthetisch_labor_b(tmp_path):
    ex = _synth("labor_b", tmp_path)
    zeilen = {z.zellen["parameter"].text: z for z in ergebnisse(ex)}
    assert einheit_von(zeilen["Leukozyten"]) == "Tsnd/µl"
    assert flag_von(zeilen["MCHC"]) == "H" and flag_von(zeilen["Lymphozyten"]) == "L"
    assert zeilen["Glucose"].zellen["vorwert"].text == "114/25.04.24"
    assert "PHOT" not in " ".join(c.text for z in ex.zeilen for c in z.zellen.values())


def test_flag_mit_wert_verschmolzen_in_flag_spalte():
    boxen = kopfzeile(0.20) + [bx("MCHC", 0.06, 0.23), bx("+ 35.5 g/dl", 0.355, 0.23, w=0.12),
                               bx("Ende", 0.06, 0.3)]
    (z,) = ergebnisse(extrahieren(vorlage(), [seite(boxen)]))
    assert flag_von(z) == "H" and wert_von(z).zahl == 35.5 and einheit_von(z) == "g/dl"


def test_ergebniszeile_die_mit_start_anker_beginnt_bleibt():
    tab = Bereich("tabelle", "Ergebnisse", "Test", ["Ende"], 0.06, SPALTEN)
    boxen = [bx("Test", 0.06, 0.20), bx("Ergebnis", 0.39, 0.20)] \
        + ergebnis("Testosteron", "5.1", "ng/ml", "2.5 - 8.4", 0.23) + ergebnis("TSH", "2", "mU/l", "0.27 - 4.2", 0.25) \
        + [bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(tab), [seite(boxen)])
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Testosteron", "TSH"]
    assert ex.funde == []


def test_start_anker_trifft_kein_frueheres_laengeres_wort():
    # Reviewer probe: a header line starting with a longer word must not start the section above the patient block.
    boxen = [bx("Untersuchungsauftrag vom Hausarzt", 0.06, 0.10, w=0.4),
             bx("Einsender: Dr. med. Hans Fiktiv", 0.06, 0.12, w=0.4),
             bx("Patientin Paula Probe", 0.06, 0.14, w=0.3)]         + kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) + [bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    texte = " ".join(c.text for z in ex.zeilen for c in z.zellen.values())
    for verboten in ("Untersuchungsauftrag", "Fiktiv", "Paula", "Probe", "Einsender"):
        assert verboten not in texte
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin"]
    assert {"Einsender: Dr. med. Hans Fiktiv", "Patientin Paula Probe"} <= {b.text for b in ex.aussen}
    assert ex.funde == []


def test_start_anker_im_kopfband_zaehlt_nicht():
    boxen = [bx("Untersuchung angefordert von Dr. Fiktiv", 0.06, 0.05, w=0.4),
             bx("Patientin Paula Probe", 0.06, 0.12, w=0.3)]         + kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) + [bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(kopf=0.08), [seite(boxen)])
    texte = " ".join(c.text for z in ex.zeilen for c in z.zellen.values())
    assert "Paula" not in texte and "Fiktiv" not in texte
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin"]


def test_mehrdeutiger_start_anker_gibt_fund():
    tab = Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN)
    boxen = [bx("Untersuchung durch Labor T", 0.06, 0.10, w=0.4), bx("Patientin Paula Probe", 0.06, 0.14, w=0.3)]         + kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) + [bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(tab), [seite(boxen)])
    mehrdeutig = [f for f in ex.funde if "mehrmals" in f.meldung]
    assert len(mehrdeutig) == 1 and mehrdeutig[0].art == BEREICH and not mehrdeutig[0].hart
    assert mehrdeutig[0].meldung == (
        "Bereich 'Ergebnisse': Der Start-Text 'Untersuchung' kommt mehrmals vor (Seite 1). Die App hat den ersten "
        "genommen. Stimmt das nicht, waehle in 'Labor anlernen' einen eindeutigeren Start.")


def test_wiederholter_tabellenkopf_wird_entfernt_und_bleibt_aussen():
    s1 = kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23)
    s2 = kopfzeile(0.20, 1) + ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23, 1) + [bx("Ende", 0.06, 0.3, 1)]
    ex = extrahieren(vorlage(), [seite(s1, 0), seite(s2, 1)])
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin", "TSH"]
    assert [z for z in ex.zeilen if z.art == "text"] == []
    assert {(b.seite, b.text) for b in ex.aussen} >= {(1, "Untersuchung"), (1, "Ergebnis"), (1, "Referenz")}


def test_ende_anker_im_seitenfuss_beendet_den_bereich_nicht():
    b = Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Befund erstellt durch"], 0.06, SPALTEN)
    fuss = "Befund erstellt durch Labor T"
    seiten = [
        seite(kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) + [bx(fuss, 0.06, 0.96, w=0.4)]),
        seite(ergebnis("Zink", "90", "µg/dl", "70 - 120", 0.10, seite=1)
              + [bx("Befund erstellt durch Labor T, Partnerlabor", 0.06, 0.20, seite=1, w=0.5),
                 bx(fuss, 0.06, 0.96, seite=1, w=0.4)], nr=1),
    ]
    ex = extrahieren(vorlage(b, fuss=0.95), seiten)
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin", "Zink"]
    assert ex.funde == []


def test_text_mit_ziffern_in_der_wertspalte_ist_keine_ergebniszeile():
    boxen = kopfzeile(0.20) + ergebnis("Estradiol", "4,2", "pg/ml", "3,1 - 11,9", 0.23) + [
        bx("Dosis oral (0,5-1mg)", 0.39, 0.26, w=0.1),
        bx("Ratio Pg:E2 im Speichel", 0.39, 0.28, w=0.1),
        bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Estradiol"]
    # Indented, so not a result row: the lines become the comment of the result above (nothing is lost).
    assert [z for z in ex.zeilen if z.art == "text"] == []
    assert ergebnisse(ex)[0].zellen["kommentar"].text == "Dosis oral (0,5-1mg) Ratio Pg:E2 im Speichel"


def test_textzeile_behaelt_nur_breiten_text_aus_ignorierter_spalte():
    boxen = kopfzeile(0.20) + ergebnis("Vitamin X", "39", "ng/ml", "", 0.23) + [
        bx("Optimal", 0.06, 0.25), bx("30 - 50 ng/ml", 0.76, 0.25, w=0.15),  # ragt in die Vorwert-Spalte
        bx("Hinweis", 0.06, 0.27), bx("Methode Q", 0.76, 0.27, w=0.06),     # liegt ganz in der ignorierten Spalte
        bx("7", 0.78, 0.235, w=0.01),  # Grafik-Markierung in der ignorierten Spalte einer Ergebniszeile
        bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    (z,) = ergebnisse(ex)
    assert "7" not in " ".join(c.text for c in z.zellen.values())
    assert [t.zellen["text"].text for t in ex.zeilen if t.art == "text"] == ["Optimal 30 - 50 ng/ml", "Hinweis"]


def test_zweite_kopfzeile_haengt_nicht_an_der_ersten_ergebniszeile():
    boxen = kopfzeile(0.20) + [bx("Grenzwert", 0.61, 0.215), bx("Blutbild", 0.06, 0.235)] \
        + ergebnis("Leukozyten", "8.0", "G/l", "3.8 - 10.8", 0.25) + [bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    (z,) = ergebnisse(ex)
    assert z.zellen["referenz"].text == "3.8 - 10.8"
    # The second header line belongs to the header (spec 2026-10-30 C2): not content, not sent to Claude.
    assert [t.zellen["text"].text for t in ex.zeilen if t.art == "text"] == ["Blutbild"]


def test_fussnote_als_klammer_gelesen():
    # OCR liest die hochgestellte 1 hinter einem Kleinbuchstaben auch als geschweifte Klammer.
    assert [fussnote_entfernen(t) for t in ("Zinksäure{", "Selen}", "Vitamin B1")] == ["Zinksäure", "Selen", "Vitamin B1"]


def test_zeile_mit_einheit_und_referenz_aber_ohne_wert_wird_gemeldet():
    boxen = kopfzeile(0.20) + ergebnis("Zink", "90", "µg/dl", "70 - 120", 0.23) + [
        bx("Selen", 0.06, 0.25), bx("µg/l", 0.51, 0.25, w=0.05), bx("50 - 120", 0.61, 0.25),  # Wert nicht erkannt
        bx("Hinweis: Kontrolle in 4 Wochen", 0.06, 0.27, w=0.3),
        bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    (f,) = ex.funde
    assert f.art == VOLLSTAENDIGKEIT and "Selen" in f.meldung and f.seite == 0 and f.bbox


def test_zahl_aus_ignorierter_spalte_wird_gemeldet():
    # SPALTEN: ignorieren 0.75-0.85. "20" liegt ganz darin, "- 50 ng/ml" ragt in die Vorwert-Spalte.
    boxen = kopfzeile(0.20) + ergebnis("Vitamin X", "39", "ng/ml", "", 0.23) + [
        bx("Referenzbereich :", 0.06, 0.25), bx("20", 0.76, 0.25, w=0.02), bx("- 50 ng/ml", 0.80, 0.25, w=0.1),
        bx("Hinweis", 0.06, 0.27), bx("PHOT", 0.76, 0.27, w=0.04),
        bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    (f,) = ex.funde
    assert f.art == VOLLSTAENDIGKEIT and not f.hart
    assert f.meldung == "Zahl aus ignorierter Spalte weggelassen: '20' – bitte prüfen"
    assert f.seite == 0 and f.bbox == [0.76, 0.25 - H / 2, 0.78, 0.25 + H / 2]


def test_x_grenze_haelt_text_daneben_draussen():
    tab = Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN, x0=0.05, x1=0.75)
    boxen = kopfzeile(0.20) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) \
        + [bx("Dr. med. Hans Fiktiv", 0.80, 0.23, w=0.15), bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(tab), [seite(boxen)])
    texte = " ".join(c.text for z in ex.zeilen for c in z.zellen.values())
    assert "Fiktiv" not in texte
    assert "Dr. med. Hans Fiktiv" in {b.text for b in ex.aussen}
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin"]


def test_x_grenze_wandert_mit_dem_start_anker():
    tab = Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN, x0=0.05, x1=0.75)
    dx = 0.04
    # "(Frauen)" sits right of the drawn x1 (centre 0.77 > 0.75) but inside the shifted frame (0.75 + dx);
    # the signature lies beyond x1 + dx and stays outside.
    zusatz = bx("(Frauen)", 0.745, 0.245, w=0.05)
    rechts = bx("Dr. Fiktiv", 0.80, 0.245, w=0.06)
    boxen = kopfzeile(0.20, dx=dx) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23, dx=dx) \
        + [zusatz, rechts, bx("Ende", 0.06 + dx, 0.30)]
    ex = extrahieren(vorlage(tab), [seite(boxen)])
    assert [z.zellen["referenz"].text for z in ergebnisse(ex)] == ["30 - 300 / (Frauen)"]
    assert zusatz not in ex.aussen and rechts in ex.aussen


def test_start_ausserhalb_der_x_grenze_zaehlt_nicht():
    tab = Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN, x0=0.05, x1=0.75)
    boxen = [bx("Untersuchung durch Dr. Fiktiv", 0.80, 0.10, w=0.15)] + kopfzeile(0.20) \
        + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) + [bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(tab), [seite(boxen)])
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin"]
    assert "Fiktiv" not in " ".join(c.text for z in ex.zeilen for c in z.zellen.values())


def test_falscher_start_auf_seite_1_und_echter_kopf_auf_seite_2_ist_mehrdeutig():
    # Final-review residual: early wrong match on page 1, real header only on page 2.
    s1 = [bx("Untersuchung vom Hausarzt", 0.06, 0.10, w=0.3), bx("Einsender Dr. med. Hans Fiktiv", 0.06, 0.13, w=0.3)]
    s2 = kopfzeile(0.20, 1) + ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23, 1) + [bx("Ende", 0.06, 0.3, 1)]
    ex = extrahieren(vorlage(), [seite(s1, 0), seite(s2, 1)])
    assert any("kommt mehrmals vor (Seiten 1, 2)" in f.meldung for f in ex.funde)


def test_start_mehrdeutig_wenn_gekuerzter_start_links_vom_rahmen_ein_zweites_mal_trifft():
    # N-1: OCR split the real header "Unter" | "suchung"; "Unter" lies left of the frame (inside the start search
    # window, outside the frame width). An earlier "Unter" above the patient block wins the first-match search:
    # without a check point the patient block would go to Claude.
    boxen = [bx("Unter", 0.02, 0.10, w=0.03), bx("Name: Paula Probe", 0.06, 0.12, w=0.2),
             bx("Unter", 0.02, 0.20, w=0.03), bx("suchung", 0.05, 0.20, w=0.04),
             bx("Ergebnis", 0.39, 0.20), bx("Referenz", 0.61, 0.20),
             *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23), bx("Ende", 0.06, 0.30)]
    b = Bereich("tabelle", "Ergebnisse", "Unter", ["Ende"], 0.02, SPALTEN, x0=0.05, x1=0.98)
    ex = extrahieren(vorlage(b), [seite(boxen)])
    assert any(f.art == BEREICH and "mehrmals" in f.meldung and "(Seite 1)" in f.meldung for f in ex.funde)


def test_start_mehrdeutig_wenn_breiter_kopf_mit_mitte_im_rahmen_weit_links_beginnt():
    # A wide OCR-merged header line: centre inside the frame, left edge more than the 0.05 slack left of the frame.
    # The in-frame centre check must still see it as a further start match.
    sp = [Spalte("parameter", 0.40, 0.60), Spalte("wert", 0.60, 0.75), Spalte("referenz", 0.75, 0.98)]
    tab = Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.40, sp, x0=0.40, x1=0.98)
    boxen = [bx("Untersuchung vom Hausarzt", 0.40, 0.10, w=0.3), bx("Patientin Paula Probe", 0.40, 0.13, w=0.3),
             bx("Untersuchung Ergebnis Referenz", 0.30, 0.20, w=0.4),
             bx("TSH", 0.41, 0.23), bx("2.10", 0.61, 0.23, w=0.05), bx("0.27 - 4.20", 0.76, 0.23, w=0.1),
             bx("Ende", 0.41, 0.30)]
    ex = extrahieren(vorlage(tab), [seite(boxen)])
    assert any(f.art == BEREICH and "mehrmals" in f.meldung and "(Seite 1)" in f.meldung for f in ex.funde)


def test_wiederholter_geteilter_kopf_links_vom_rahmen_auf_folgeseite_gibt_keinen_fund():
    # The same split header repeats on page 2 after results: a repeated table header, not an ambiguous start.
    def kopf(seite_nr):
        return [bx("Unter", 0.02, 0.20, seite_nr, w=0.03), bx("suchung", 0.05, 0.20, seite_nr, w=0.04),
                bx("Ergebnis", 0.39, 0.20, seite_nr), bx("Referenz", 0.61, 0.20, seite_nr)]
    s1 = kopf(0) + ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23)
    s2 = kopf(1) + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23, 1) + [bx("Ende", 0.06, 0.30, 1)]
    b = Bereich("tabelle", "Ergebnisse", "Unter", ["Ende"], 0.02, SPALTEN, x0=0.05, x1=0.98)
    ex = extrahieren(vorlage(b), [seite(s1, 0), seite(s2, 1)])
    assert not [f for f in ex.funde if f.art == BEREICH]
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["TSH", "Ferritin"]


def test_breite_verschmolzene_startbox_ueber_den_rahmen_hinaus_stuerzt_nicht_ab():
    # OCR merged the whole header line into one wide box whose centre lies right of the (narrow) frame.
    tab = Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN, x0=0.05, x1=0.3)
    kopf = bx("Untersuchung Ergebnis Referenz", 0.06, 0.20, w=0.6)
    boxen = [kopf] + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.23) + [bx("Ende", 0.06, 0.30)]
    ex = extrahieren(vorlage(tab), [seite(boxen)])
    assert kopf not in ex.aussen
    assert "18" in {b.text for b in ex.aussen}


def test_ende_anker_in_einer_ergebniszeile_gibt_bereich_fund():
    # The template's end anchor is a parameter name: in a later report the section would end mid-table.
    tab = Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Glucose"], 0.06, SPALTEN)
    boxen = kopfzeile(0.20) + ergebnis("Ferritin", "18", "mg/l", "30 - 300", 0.23) \
        + ergebnis("Glucose", "92", "mg/dl", "70 - 100", 0.25) + ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.27) \
        + [bx("Ende", 0.06, 0.32)]
    ex = extrahieren(vorlage(tab), [seite(boxen)])
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["Ferritin"]
    (f,) = [f for f in ex.funde if f.art == BEREICH]
    assert f.meldung == ("Bereich 'Ergebnisse': Der Ende-Text 'Glucose' steht in einer Zeile mit einem Messwert. "
                         "Der Bericht geht dort vielleicht weiter. Ziehe in 'Labor anlernen' den Rahmen bis unter die "
                         "letzte Zeile oder waehle ein spaeteres Ende.")


def test_ende_anker_als_textzeile_gibt_keinen_ergebniszeilen_fund():
    boxen = kopfzeile(0.20) + ergebnis("Ferritin", "18", "mg/l", "30 - 300", 0.23) \
        + [bx("Ende des Befunds", 0.06, 0.30, w=0.2), bx("Seite 1 von 1", 0.40, 0.30)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    assert not [f for f in ex.funde if f.art == BEREICH]


def test_start_nicht_gefunden_meldung_sagt_was_tun():
    ex = extrahieren(vorlage(), [seite(ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23))])
    assert [f.meldung for f in ex.funde if f.art == BEREICH] == [
        "Bereich 'Ergebnisse': Der Start-Text 'Untersuchung' kommt in diesem Bericht nicht vor. "
        "Oeffne 'Labor anlernen' und waehle den Start neu."]
    assert ex.zeilen == []


def test_ende_nicht_gefunden_meldung_sagt_was_tun():
    ex = extrahieren(vorlage(), [seite(kopfzeile(0.20) + ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23))])
    assert [f.meldung for f in ex.funde if f.art == BEREICH] == [
        "Bereich 'Ergebnisse': Der Ende-Text kommt in diesem Bericht nicht vor. Die App hat deshalb alles bis zum "
        "Schluss genommen. Pruefe unten in der Liste 'Das geht an Claude', ob zu viel dabei ist."]


def test_eingerueckte_textzeile_wird_kommentar_des_wertes_darueber():
    boxen = [*kopfzeile(0.20), *ergebnis("ATP", "2.56", "µM", "> 2.5", 0.23),
             bx("Der Messwert bezieht sich auf PBMC.", 0.08, 0.25, w=0.3), bx("Kontrolle in 2-3 Monaten.", 0.08, 0.27, w=0.2),
             *ergebnis("Q10", "2.12", "mg/l", "> 0.60", 0.30), bx("Ende", 0.06, 0.35)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    e = ergebnisse(ex)
    assert e[0].zellen["kommentar"].text == "Der Messwert bezieht sich auf PBMC. Kontrolle in 2-3 Monaten."
    assert len(e[0].zellen["kommentar"].boxen) == 2
    assert e[1].zellen["kommentar"].text == ""
    assert not any(z.art == "text" for z in ex.zeilen)


def test_nicht_eingerueckte_zeile_bleibt_textzeile():
    boxen = [*kopfzeile(0.20), *ergebnis("ATP", "2.56", "µM", "> 2.5", 0.23), bx("Mikronaehrstoffe", 0.06, 0.26, w=0.12),
             *ergebnis("Q10", "2.12", "mg/l", "> 0.60", 0.30), bx("Ende", 0.06, 0.35)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    assert [z.art for z in ex.zeilen] == ["ergebnis", "text", "ergebnis"]


def test_eingerueckte_zeile_nach_ueberschrift_bleibt_textzeile():
    boxen = [*kopfzeile(0.20), *ergebnis("ATP", "2.56", "µM", "> 2.5", 0.23), bx("Gruppe", 0.06, 0.26, w=0.1),
             bx("eingerueckt", 0.08, 0.28, w=0.1), bx("Ende", 0.06, 0.35)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    assert [z.art for z in ex.zeilen] == ["ergebnis", "text", "text"]
    assert ergebnisse(ex)[0].zellen["kommentar"].text == ""


def test_fussnote_gradzeichen_und_stern():
    assert fussnote_entfernen("ATP intrazellulaer°°") == "ATP intrazellulaer"
    assert fussnote_entfernen("Carnitin, gesamt i.S.°") == "Carnitin, gesamt i.S."
    assert fussnote_entfernen("Ferritin*") == "Ferritin" and fussnote_entfernen("Vitamin D⁵") == "Vitamin D"


def test_spalte_mit_rolle_hinweis_landet_im_kommentar():
    spalten = [Spalte(s.rolle if s.rolle != "ignorieren" else "hinweis", s.x0, s.x1) for s in SPALTEN]
    v = vorlage(Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, spalten))
    boxen = [*kopfzeile(0.20), *ergebnis("ATP", "2.56", "µM", "> 2.5", 0.23), bx("unauffaellig", 0.76, 0.23, w=0.07),
             bx("Ende", 0.06, 0.35)]
    ex = extrahieren(v, [seite(boxen)])
    (e,) = ergebnisse(ex)
    assert e.zellen["kommentar"].text == "unauffaellig"


def test_zeile_from_dict_ohne_kommentar_bekommt_leere_zelle():
    z = Zeile.from_dict({"art": "ergebnis", "zellen": {r: {"text": "", "boxen": []} for r in AUSGABE_ROLLEN},
                         "abschnitt": 0, "entfernt": False})
    assert z.zellen["kommentar"].text == "" and z.absatz is False
    assert Zeile.from_dict(z.to_dict()).absatz is False


def test_ausschluss_entfernt_patientenblock_aus_textbereich():
    boxen = [bx("Name: Paula Probe", 0.06, 0.08, w=0.2), bx("Geb. 12.08.1981", 0.06, 0.10, w=0.15),
             bx("Einleitung zum Befund", 0.06, 0.14, w=0.3), bx("Zweiter Satz.", 0.06, 0.16, w=0.2)]
    v = vorlage(Bereich("text", "Bericht", "Name", [], 0.06, bis_ende=True))
    v.ausschluesse = [Ausschluss("Patient", "Name", ["Einleitung"], 0.06, 0.0, 1.0, 0)]
    ex = extrahieren(v, [seite(boxen)])
    texte = [z.zellen["text"].text for z in ex.zeilen]
    assert texte == ["Einleitung zum Befund", "Zweiter Satz."] and len(ex.ausgeschlossen) == 2 \
        and all(b in ex.aussen for b in ex.ausgeschlossen)


def test_tabelle_im_ganzen_bericht_wird_nicht_doppelt_uebernommen():
    boxen = [bx("Einleitung", 0.06, 0.10, w=0.2), *kopfzeile(0.20), *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23),
             bx("Ende", 0.06, 0.30), bx("Nachwort", 0.06, 0.40, w=0.2)]
    v = vorlage(Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN),
                Bereich("text", "Bericht", "Einleitung", [], 0.06, bis_ende=True))
    ex = extrahieren(v, [seite(boxen)])
    assert [z.art for z in ex.zeilen].count("ergebnis") == 1
    assert "2.10" not in " ".join(z.zellen["text"].text for z in ex.zeilen if z.art == "text")
    assert not any("Ende nicht gefunden" in f.meldung or "kommt in diesem Bericht nicht vor" in f.meldung for f in ex.funde)


def test_text_vor_tabelle_in_der_vorlage_bekommt_die_tabellenzeilen_trotzdem_nicht():
    # The text section is listed first, the table still wins its rows; the output keeps the template order.
    boxen = [bx("Einleitung", 0.06, 0.10, w=0.2), *kopfzeile(0.20), *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23),
             bx("Ende", 0.06, 0.30), bx("Nachwort", 0.06, 0.40, w=0.2)]
    v = vorlage(Bereich("text", "Bericht", "Einleitung", [], 0.06, bis_ende=True),
                Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN))
    ex = extrahieren(v, [seite(boxen)])
    assert [(z.art, z.abschnitt) for z in ex.zeilen] == [("text", 0), ("text", 0), ("ergebnis", 1)]
    assert [z.zellen["text"].text for z in ex.zeilen if z.art == "text"] == ["Ende", "Nachwort"]
    alle = [b for z in ex.zeilen for zelle in z.zellen.values() for b in zelle.boxen]
    assert len(alle) == len(set(alle))


def test_ausschluss_nur_seite_greift_nicht_auf_anderer_seite():
    s0 = [bx("Name: Paula Probe", 0.06, 0.08, w=0.2), bx("Geb. 12.08.1981", 0.06, 0.10, w=0.15),
          bx("Einleitung zum Befund", 0.06, 0.14, w=0.3)]
    s1 = [bx("Name des Verfahrens", 0.06, 0.08, seite=1, w=0.25), bx("Weiter im Text.", 0.06, 0.10, seite=1, w=0.2)]
    v = vorlage(Bereich("text", "Bericht", "Name", [], 0.06, bis_ende=True))
    v.ausschluesse = [Ausschluss("Patient", "Name", ["Einleitung"], 0.06, 0.0, 1.0, 0)]
    ex = extrahieren(v, [seite(s0), seite(s1, 1)])
    texte = [z.zellen["text"].text for z in ex.zeilen]
    assert texte == ["Einleitung zum Befund", "Name des Verfahrens", "Weiter im Text."]
    assert {b.text for b in ex.ausgeschlossen} == {"Name: Paula Probe", "Geb. 12.08.1981"}


def test_ausschluss_ohne_ende_reicht_bis_zum_schluss_nur_auf_seiner_seite():
    s0 = [bx("Einleitung", 0.06, 0.06, w=0.2), bx("Satz eins.", 0.06, 0.08, w=0.2),
          bx("Anhang", 0.06, 0.20, w=0.2), bx("Geheim 1", 0.06, 0.22, w=0.2)]
    s1 = [bx("Satz zwei.", 0.06, 0.08, seite=1, w=0.2)]
    v = vorlage(Bereich("text", "Bericht", "Einleitung", [], 0.06, bis_ende=True))
    v.ausschluesse = [Ausschluss("Anhang", "Anhang", [], 0.06, 0.0, 1.0, 0)]
    ex = extrahieren(v, [seite(s0), seite(s1, 1)])
    assert [z.zellen["text"].text for z in ex.zeilen] == ["Satz eins.", "Satz zwei."]
    assert {b.text for b in ex.ausgeschlossen} == {"Anhang", "Geheim 1"}


def test_absatz_bei_grossem_abstand_und_seitenwechsel():
    boxen0 = [bx("Bericht", 0.06, 0.06, w=0.2), bx("Zeile eins", 0.06, 0.10, w=0.2), bx("Zeile zwei", 0.06, 0.115, w=0.2),
              bx("Neuer Absatz", 0.06, 0.16, w=0.2)]
    boxen1 = [bx("Naechste Seite", 0.06, 0.10, seite=1, w=0.2)]
    v = vorlage(Bereich("text", "Bericht", "Bericht", [], 0.06, bis_ende=True))
    ex = extrahieren(v, [seite(boxen0), seite(boxen1, 1)])
    assert [(z.zellen["text"].text, z.absatz) for z in ex.zeilen] == [
        ("Zeile eins", False), ("Zeile zwei", False), ("Neuer Absatz", True), ("Naechste Seite", True)]


def test_ab_anfang_startet_an_der_ersten_box_unter_dem_kopfband():
    boxen = [bx("Paula Probe", 0.06, 0.08, w=0.2), bx("Einleitung", 0.06, 0.15, w=0.2),
             bx("Zweiter Satz.", 0.06, 0.17, w=0.2)]
    v = vorlage(Bereich("text", "Bericht", "", [], 0.0, bis_ende=True, ab_anfang=True), kopf=0.12)
    ex = extrahieren(v, [seite(boxen)])
    assert [z.zellen["text"].text for z in ex.zeilen] == ["Einleitung", "Zweiter Satz."]
    assert not [f for f in ex.funde if f.art == BEREICH]
    assert "Paula Probe" in [b.text for b in ex.aussen]


def test_n2_pruefpunkt_wenn_nach_dem_ende_noch_werte_folgen():
    boxen = [*kopfzeile(0.20), *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23),
             bx("negativ", 0.06, 0.25), bx("n.n.", 0.39, 0.25, w=0.05),
             *ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.27), bx("Ende", 0.06, 0.32)]
    b = Bereich("tabelle", "Ergebnisse", "Untersuchung", ["negativ"], 0.06, SPALTEN)
    ex = extrahieren(vorlage(b), [seite(boxen)])
    assert any(f.art == BEREICH and "noch Werte" in f.meldung for f in ex.funde)
    assert [f.meldung for f in ex.funde if "noch Werte" in f.meldung] == [
        "Bereich 'Ergebnisse': Nach dem Ende-Text 'negativ' stehen noch Werte (z. B. '18' auf Seite 1). Ziehe in "
        "'Labor anlernen' den Rahmen bis unter die letzte Zeile oder waehle ein spaeteres Ende."]


def test_n2_kein_pruefpunkt_wenn_spaeterer_bereich_die_werte_nimmt():
    boxen = [*kopfzeile(0.20), *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23),
             bx("negativ", 0.06, 0.25), bx("n.n.", 0.39, 0.25, w=0.05),
             *ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.27), bx("Ende", 0.06, 0.32)]
    v = vorlage(Bereich("tabelle", "Ergebnisse", "Untersuchung", ["negativ"], 0.06, SPALTEN),
                Bereich("tabelle", "Weitere", "Ferritin", ["Ende"], 0.06, SPALTEN))
    ex = extrahieren(v, [seite(boxen)])
    assert not any("noch Werte" in f.meldung for f in ex.funde)


def test_n2_seitenzaehler_im_fussband_ist_kein_wert():
    boxen = [*kopfzeile(0.20), *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23), bx("Ende", 0.06, 0.30),
             bx("Seite", 0.06, 0.95), bx("1", 0.39, 0.95, w=0.02)]
    ex = extrahieren(vorlage(fuss=0.9), [seite(boxen)])
    assert not any("noch Werte" in f.meldung for f in ex.funde)


def test_n2_ausgeschlossene_werte_nach_dem_ende_zaehlen_nicht():
    boxen = [*kopfzeile(0.20), *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23), bx("Ende", 0.06, 0.30),
             bx("Anhang", 0.06, 0.40), bx("42", 0.39, 0.42, w=0.03)]
    v = vorlage()
    v.ausschluesse = [Ausschluss("Anhang", "Anhang", [], 0.06)]
    ex = extrahieren(v, [seite(boxen)])
    assert not any("noch Werte" in f.meldung for f in ex.funde)
    assert "42" in [b.text for b in ex.ausgeschlossen] and "42" in [b.text for b in ex.aussen]


def test_ausgeschlossener_start_zaehlt_als_weiterer_treffer_wenn_frueherer_gewinnt():
    # The user taught the start inside the excluded block; an earlier non-excluded box starts with the same text.
    boxen = [bx("Name des Labors", 0.06, 0.04, w=0.2), bx("Patient", 0.06, 0.06, w=0.2),
             bx("Name: Paula Probe", 0.06, 0.08, w=0.2), bx("Geb. 12.08.1981", 0.06, 0.10, w=0.15),
             bx("Einleitung zum Befund", 0.06, 0.14, w=0.3)]
    v = vorlage(Bereich("text", "Bericht", "Name", [], 0.06, bis_ende=True))
    v.ausschluesse = [Ausschluss("Patient", "Patient", ["Einleitung"], 0.06, 0.0, 1.0, 0)]
    ex = extrahieren(v, [seite(boxen)])
    assert "Name: Paula Probe" in [b.text for b in ex.ausgeschlossen]
    assert any(f.art == BEREICH and "kommt mehrmals vor" in f.meldung for f in ex.funde)
    assert not any("Paula" in z.zellen["text"].text for z in ex.zeilen)


def test_wiederholter_tabellenkopf_landet_nicht_im_textbereich():
    s0 = [bx("Einleitung", 0.06, 0.10, w=0.2), *kopfzeile(0.20), *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23)]
    s1 = [*kopfzeile(0.10, seite=1), *ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.13, seite=1),
          bx("Ende", 0.06, 0.20, seite=1), bx("Nachwort", 0.06, 0.30, seite=1, w=0.2)]
    v = vorlage(Bereich("tabelle", "Ergebnisse", "Untersuchung", ["Ende"], 0.06, SPALTEN),
                Bereich("text", "Bericht", "Einleitung", [], 0.06, bis_ende=True))
    ex = extrahieren(v, [seite(s0), seite(s1, 1)])
    assert [z.zellen["parameter"].text for z in ergebnisse(ex)] == ["TSH", "Ferritin"]
    in_zeilen = [b for z in ex.zeilen for zelle in z.zellen.values() for b in zelle.boxen]
    for kopf in kopfzeile(0.10, seite=1):
        assert kopf not in in_zeilen and kopf in ex.aussen
    assert [z.zellen["text"].text for z in ex.zeilen if z.art == "text"] == ["Ende", "Nachwort"]
    assert not [f for f in ex.funde if f.art == BEREICH]


def test_ende_in_ergebniszeile_auch_wenn_frueherer_bereich_die_werte_nahm():
    # Table A (value side only) runs first and consumes the value boxes of B's end row "Glucose".
    a = Bereich("tabelle", "A", "Ergebnis", ["Schluss"], 0.39, SPALTEN, x0=0.36, x1=1.0)
    b = Bereich("tabelle", "B", "Untersuchung", ["Glucose"], 0.06, SPALTEN)
    boxen = kopfzeile(0.20) + ergebnis("Ferritin", "18", "mg/l", "30 - 300", 0.23) \
        + ergebnis("Glucose", "92", "mg/dl", "70 - 100", 0.25) + [bx("Schluss", 0.39, 0.32)]
    ex = extrahieren(vorlage(a, b), [seite(boxen)])
    assert any(z.zellen["wert"].text == "92" and z.abschnitt == 0 for z in ergebnisse(ex))
    assert [f.meldung for f in ex.funde if f.art == BEREICH and f.meldung.startswith("Bereich 'B'")] == [
        "Bereich 'B': Der Ende-Text 'Glucose' steht in einer Zeile mit einem Messwert. Der Bericht geht dort "
        "vielleicht weiter. Ziehe in 'Labor anlernen' den Rahmen bis unter die letzte Zeile oder waehle ein "
        "spaeteres Ende."]


def test_fussnote_vor_der_methode_wird_entfernt():
    assert fussnote_entfernen("Ferritin° (CLIA)") == "Ferritin (CLIA)"
    assert fussnote_entfernen("ATP intrazellulaer°° (CLIA)") == "ATP intrazellulaer (CLIA)"
    assert fussnote_entfernen("Carnitin, gesamt i.S.° (LC-MS/MS)") == "Carnitin, gesamt i.S. (LC-MS/MS)"
    assert fussnote_entfernen("fT4°。 (CLIA)") == "fT4 (CLIA)"  # OCR reads the second degree sign as an ideographic stop
    assert fussnote_entfernen("Carnitin, gesamt i.S.") == "Carnitin, gesamt i.S."


def _zwei_kasten_tabelle(zusatz):
    boxen = kopfzeile(0.20)
    for name, wert, y in (("Ferritin", "18", 0.23), ("TSH", "2.1", 0.27)):
        boxen += [bx(name, 0.06, y, w=0.08), bx("(CLIA)", 0.20, y, w=0.08), bx(wert, 0.39, y, w=0.05),
                  bx("ug/l", 0.51, y, w=0.05), bx("1 - 2", 0.61, y, w=0.1)]
    return extrahieren(vorlage(), [seite(boxen + zusatz + [bx("Ende", 0.06, 0.40)])])


def test_kommentar_haengt_auch_bei_zwei_parameter_kaesten_am_wert():
    ex = _zwei_kasten_tabelle([bx("Speichereisen erniedrigt.", 0.08, 0.245, w=0.2)])
    z = ergebnisse(ex)[0]
    assert z.zellen["kommentar"].text == "Speichereisen erniedrigt."
    assert [t for t in ex.zeilen if t.art == "text"] == []


def test_gruppenueberschrift_vor_erster_ergebniszeile_ist_ueberschrift():
    boxen = kopfzeile(0.20) + [bx("Eisenstoffwechsel", 0.06, 0.22, w=0.2)] \
        + ergebnis("Ferritin", "18", "ug/l", "1 - 2", 0.25) \
        + [bx("Beschreibung der Gruppe", 0.08, 0.28, w=0.2), bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    texte = {t.zellen["text"].text: t for t in ex.zeilen if t.art == "text"}
    assert texte["Eisenstoffwechsel"].ueberschrift is True
    assert Zeile.from_dict(texte["Eisenstoffwechsel"].to_dict()).ueberschrift is True
    assert ergebnisse(ex)[0].zellen["kommentar"].text == "Beschreibung der Gruppe"
    assert ergebnisse(ex)[0].ueberschrift is False


def test_eingerueckte_zeile_ohne_ergebniszeile_davor_ist_keine_ueberschrift():
    boxen = kopfzeile(0.20) + [bx("Eisenstoffwechsel", 0.06, 0.22, w=0.2),
                               bx("Beschreibung", 0.08, 0.24, w=0.2)] \
        + ergebnis("Ferritin", "18", "ug/l", "1 - 2", 0.28) + [bx("Ende", 0.06, 0.40)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    texte = {t.zellen["text"].text: t for t in ex.zeilen if t.art == "text"}
    assert texte["Eisenstoffwechsel"].ueberschrift is True
    assert texte["Beschreibung"].ueberschrift is False


def test_zeile_ohne_ueberschrift_feld_im_alten_zustand():
    d = Zeile("text", {}, 0).to_dict()
    d.pop("ueberschrift")
    assert Zeile.from_dict(d).ueberschrift is False


def _patientenblock():
    return [bx("Name: Paula Probe", 0.06, 0.08, w=0.2), bx("Geb. 12.08.1981", 0.06, 0.10, w=0.15),
            bx("Einleitung zum Befund", 0.06, 0.14, w=0.3)]


def test_ausschluss_start_nicht_gefunden_gibt_pruefpunkt():
    # Fail open guard: a missing exclusion start must never pass silently (the patient block would reach a section).
    v = vorlage(Bereich("text", "Bericht", "", [], 0.0, bis_ende=True, ab_anfang=True))
    v.ausschluesse = [Ausschluss("Patient", "Patientin", ["Einleitung"], 0.06, 0.0, 1.0, 0)]
    ex = extrahieren(v, [seite(_patientenblock())])
    assert ex.ausgeschlossen == []
    assert [f.meldung for f in ex.funde if f.art == BEREICH] == [
        "Die ausgeschlossene Stelle 'Patient' (Start-Text 'Patientin') wurde in diesem Bericht nicht gefunden. Pruefe "
        "in der Liste 'Das geht NICHT an Claude', ob der Patientenblock trotzdem draussen ist, oder waehle in 'Labor "
        "anlernen' einen anderen Start-Text fuer den Ausschluss."]
    assert all(f.status == "offen" for f in ex.funde)


def test_ausschluss_start_nur_im_kopfband_gibt_keinen_pruefpunkt():
    boxen = [bx("Patientin Paula Probe", 0.06, 0.03, w=0.2), *_patientenblock()[2:]]
    v = vorlage(Bereich("text", "Bericht", "", [], 0.0, bis_ende=True, ab_anfang=True), kopf=0.05)
    v.ausschluesse = [Ausschluss("Patient", "Patientin", ["Einleitung"], 0.06, 0.0, 1.0, 0)]
    ex = extrahieren(v, [seite(boxen)])
    assert not [f for f in ex.funde if f.art == BEREICH]
    assert [z.zellen["text"].text for z in ex.zeilen] == ["Einleitung zum Befund"]


def test_ausschluss_start_mehrdeutig_gibt_pruefpunkt():
    boxen = [*_patientenblock(), bx("Name des Verfahrens", 0.06, 0.20, w=0.25)]
    v = vorlage(Bereich("text", "Bericht", "", [], 0.0, bis_ende=True, ab_anfang=True))
    v.ausschluesse = [Ausschluss("Patient", "Name", ["Einleitung"], 0.06, 0.0, 1.0, 0)]
    ex = extrahieren(v, [seite(boxen)])
    assert {b.text for b in ex.ausgeschlossen} == {"Name: Paula Probe", "Geb. 12.08.1981"}
    assert [f.meldung for f in ex.funde if f.art == BEREICH] == [
        "Die ausgeschlossene Stelle 'Patient': Der Start-Text 'Name' kommt mehrmals vor. Die App hat den ersten "
        "genommen - bitte pruefen."]


def test_ausschluss_start_mehrdeutig_ueber_seiten_ohne_nur_seite():
    s1 = [bx("Name des Verfahrens", 0.06, 0.08, seite=1, w=0.25)]
    v = vorlage(Bereich("text", "Bericht", "", [], 0.0, bis_ende=True, ab_anfang=True))
    v.ausschluesse = [Ausschluss("Patient", "Name", ["Einleitung"], 0.06, 0.0, 1.0, None)]
    ex = extrahieren(v, [seite(_patientenblock()), seite(s1, 1)])
    assert any(f.art == BEREICH and "kommt mehrmals vor" in f.meldung for f in ex.funde)
    # With `nur_seite` the other page does not count (existing behaviour, no check point).
    v.ausschluesse = [Ausschluss("Patient", "Name", ["Einleitung"], 0.06, 0.0, 1.0, 0)]
    ex = extrahieren(v, [seite(_patientenblock()), seite(s1, 1)])
    assert not [f for f in ex.funde if f.art == BEREICH]


def test_satz_in_der_einheiten_spalte_wird_hinweis_nicht_einheit():
    # A note printed under a row starts in the unit column ("Bitte beachten ..."): it is that row's hint.
    boxen = kopfzeile(0.20) + ergebnis("Wassergehalt", "81", "g/100g", "70,3 - 82,7", 0.23) \
        + [bx("Bitte beachten Sie den geaenderten Normbereich.", 0.51, 0.245, w=0.3)] \
        + ergebnis("Ferritin", "18", "µg/l", "30 - 300", 0.27) + [bx("Ende", 0.06, 0.32)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    wasser, ferritin = ergebnisse(ex)
    assert wasser.zellen["einheit"].text == "g/100g" and ferritin.zellen["einheit"].text == "µg/l"
    assert wasser.zellen["kommentar"].text == "Bitte beachten Sie den geaenderten Normbereich."


def test_zweite_zeile_einer_einheit_bleibt_einheit():
    boxen = kopfzeile(0.20) + ergebnis("Kreatinin", "1,1", "ml/min/", "60 - 120", 0.23) \
        + [bx("1.73qm", 0.51, 0.24, w=0.05)] + [bx("Ende", 0.06, 0.30)]
    (z,) = ergebnisse(extrahieren(vorlage(), [seite(boxen)]))
    assert "1.73qm" in z.zellen["einheit"].text and not z.zellen["kommentar"].text


def test_t07_einzelne_zahl_im_textbereich_nach_ende_ist_keine_seitenzahl():
    boxen = [*kopfzeile(0.20), *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23), bx("Ende", 0.06, 0.30),
             bx("45", 0.39, 0.45, w=0.03)]
    ex = extrahieren(vorlage(), [seite(boxen)])
    assert any(f.art == BEREICH and "noch Werte" in f.meldung for f in ex.funde)


def test_t07_bereich_boxen_braucht_idx():
    import inspect
    from labor_app.pipeline.tabelle import _bereich_boxen

    assert inspect.signature(_bereich_boxen).parameters["idx"].default is inspect.Parameter.empty
