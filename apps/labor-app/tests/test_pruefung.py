from datetime import date

from labor_app.db import Kunde
from labor_app.pipeline.boxes import Box
from labor_app.pipeline.funde import (ECHTWERT, EINHEIT, FLAG, FORMAT, OCR_UNSICHER, VOLLSTAENDIGKEIT, ZEICHEN,
                                      ZUORDNUNG)
from labor_app.pipeline.pruefung import (alle_pruefungen, echtwerte, echtwerte_im_text, format_erkenner,
                                         plausibilitaet, vollstaendigkeit, zuordnung)
from labor_app.pipeline.tabelle import AUSGABE_ROLLEN, Zeile, Zelle

ERIKA = Kunde("2026-10-EMU", "Erika", "Musterfrau-Lang", date(1981, 8, 12), "w", "2026-10-07")


def b(text, konf=1.0, y=0.3):
    return Box(0, 0.1, y, 0.2, y + 0.01, text, konf, "ocr")


def erg(parameter="Ferritin", wert="48", einheit="µg/l", referenz="30 - 300", flag="", vorwert="", konf=None):
    werte = dict(parameter=parameter, wert=wert, einheit=einheit, referenz=referenz, flag=flag, vorwert=vorwert)
    konf = konf or {}
    zellen = {r: Zelle(werte[r], [b(werte[r], konf.get(r, 1.0))] if werte[r] else []) for r in AUSGABE_ROLLEN}
    return Zeile("ergebnis", zellen)


def txt(text, konf=1.0):
    return Zeile("text", {"text": Zelle(text, [b(text, konf)])})


def arten(funde):
    return [f.art for f in funde]


def test_echtwerte_im_text():
    assert echtwerte_im_text("Befund fuer ERIKA", ERIKA) == ["Vorname"]
    assert echtwerte_im_text("Patientin Musterfrau", ERIKA) == ["Nachname"]
    assert echtwerte_im_text("Patientin Musterfrav", ERIKA) == ["Nachname"]  # OCR-Fehler
    assert echtwerte_im_text("geb. 12.08.1981", ERIKA) == ["Geburtsdatum"]
    assert echtwerte_im_text("geb. 12. 08. 81", ERIKA) == ["Geburtsdatum"]
    assert echtwerte_im_text("Langzeitwert", ERIKA) == []  # nur ganze Woerter
    assert echtwerte_im_text("Ferritin 18 µg/l", ERIKA) == []


def test_echtwerte_hart_und_entfernte_zeilen_ignoriert():
    z = [erg(), txt("Kommentar fuer Frau Musterfrau"), txt("Erika")]
    z[2].entfernt = True
    funde = echtwerte(z, ERIKA)
    assert arten(funde) == [ECHTWERT] and funde[0].hart and funde[0].zeile == 1


def test_nachname_gleich_laborbegriff_blockiert_nur_die_zeile():
    eisen = Kunde("2026-10-MEI", "Max", "Eisen", date(1975, 2, 3), "m", "2026-10-07")
    z = [erg(parameter="Eisen", wert="106", einheit="µg/dl", referenz="33 - 193"), erg()]
    funde = echtwerte(z, eisen)
    assert [(f.zeile, f.hart) for f in funde] == [(0, True)]
    z[0].zellen["parameter"].text = "Fe (Serum)"  # Korrektur loest den Fund
    assert echtwerte(z, eisen) == []


def test_format_erkenner():
    z = [txt("Rueckfragen unter 04321-765432"), txt("Kontrolle am 14.07.1988"), txt("info@labor.de"),
         txt("Fiktivweg 7, 54321 Musterdorf"), txt("Vers.-Nr. Z987654321"), txt("DE89 3704 0044 0532 0130 00"),
         erg(vorwert="9.2/25.04.24"), txt("Kontrolle in 8 Wochen empfohlen")]
    funde = format_erkenner(z)
    assert sorted((f.zeile, f.art) for f in funde) == [(i, FORMAT) for i in range(6)]
    assert all(not f.hart for f in funde)


def test_format_erkenner_prueft_alle_ausgabezellen():
    z = [erg(wert="27.03.2025", referenz="Dr. med. Hans Fiktiv, Tel. 06131 123456"),
         erg(vorwert="paula.probe@example.org"),
         erg(vorwert="9.2/25.04.24"),
         erg(einheit="55116 Mainz"),
         erg(flag="Z987654321")]
    funde = format_erkenner(z)
    assert sorted((f.zeile, f.rolle) for f in funde) == [(0, "referenz"), (0, "wert"), (1, "vorwert"),
                                                         (3, "einheit"), (4, "flag")]
    assert all(f.art == FORMAT and not f.hart for f in funde)


def test_datum_im_wert_ist_keine_lesbare_zahl():
    funde = plausibilitaet([erg(wert="27.03.2025"), erg(wert="1O.5"), erg(wert="48"), erg(wert="negativ")])
    assert sorted((f.zeile, f.art, f.rolle) for f in funde) == [(0, ZEICHEN, "wert"), (1, ZEICHEN, "wert")]
    assert all(not f.hart for f in funde)


def test_zuordnung():
    assert zuordnung("12.08.1981", ERIKA) == []
    assert zuordnung(None, ERIKA) == []
    assert arten(zuordnung("14.07.1988 ♂ 38 Jahre", ERIKA)) == [ZUORDNUNG]
    assert arten(zuordnung("unleserlich", ERIKA)) == [ZUORDNUNG]


def test_vollstaendigkeit():
    aussen = [b("Seite 1 / 2"), b("46 Jahre"), b("Ferritin 18 µg/l"), b("Am Neuen Feld 12, 54321"), b("4.8 mmol/l")]
    funde = vollstaendigkeit(aussen)
    assert arten(funde) == [VOLLSTAENDIGKEIT, VOLLSTAENDIGKEIT]


def test_plausibilitaet():
    z = [
        erg(),                                                         # sauber
        erg(wert="0.87", einheit="mg/dl", referenz="0.5 - 1.1", konf={"wert": 0.6}),  # OCR unsicher
        erg(wert="1O.5", einheit="mg/dl", referenz="5 - 20"),          # Zeichenverwechslung
        erg(einheit="1/n"),                                            # Einheit unbekannt
        erg(parameter="Cholesterin", wert="242", einheit="mg/dl", referenz="< 200", flag=""),  # Flag fehlt
        erg(parameter="Glucose", wert="112", einheit="mg/dl", referenz="74 - 100", flag="+"),  # passt
        erg(parameter="X", wert="5", einheit="mg/dl", referenz="1 - 9", flag="#"),             # Flag unklar
    ]
    funde = plausibilitaet(z)
    assert sorted((f.zeile, f.art) for f in funde) == [(1, OCR_UNSICHER), (2, ZEICHEN), (3, EINHEIT), (4, FLAG), (6, FLAG)]
    zeichen = next(f for f in funde if f.art == ZEICHEN)
    assert zeichen.vorschlag == "10.5" and zeichen.rolle == "wert"


def test_einheit_fehlt_bei_numerischem_wert():
    z = [erg(), erg(parameter="Zink", wert="12", einheit="")]
    funde = plausibilitaet(z)
    assert [(f.zeile, f.art, f.rolle, f.hart) for f in funde] == [(1, EINHEIT, "einheit", False)]
    assert "Zink" in funde[0].meldung and "Einheit fehlt" in funde[0].meldung
    assert funde[0].seite is not None and funde[0].bbox is not None


def test_einheit_fehlt_nicht_bei_einheit_im_wertfeld():
    z = [erg(), erg(parameter="Zink", wert="12 mg/dl", einheit="")]
    assert plausibilitaet(z) == []


def test_einheit_fehlt_nicht_bei_nichtnumerischem_wert():
    z = [erg(), erg(parameter="Nitrit", wert="negativ", einheit="", referenz="")]
    assert not any("Einheit fehlt" in f.meldung for f in plausibilitaet(z))


def test_einheit_fehlt_auch_wenn_keine_zeile_eine_einheit_hat():
    # A whole report without units (lost unit column, wrong template) must be flagged row by row, not waved through.
    z = [erg(einheit=""), erg(parameter="Zink", wert="12", einheit="")]
    assert [(f.zeile, f.art) for f in plausibilitaet(z)] == [(0, EINHEIT), (1, EINHEIT)]


def test_einheit_fehlt_nicht_bei_entfernter_zeile():
    z = [erg(), erg(parameter="Zink", wert="12", einheit="")]
    z[1].entfernt = True
    assert plausibilitaet(z) == []


def test_flag_abgleich_entfaellt_wenn_labor_nie_markiert():
    z = [erg(parameter="Cholesterin", wert="242", einheit="mg/dl", referenz="< 200"), erg()]
    assert plausibilitaet(z) == []


def test_alle_pruefungen_kombiniert():
    funde = alle_pruefungen([erg(), txt("Frau Musterfrau")], ERIKA, [b("4.8 mmol/l")], "12.08.1981")
    assert sorted(arten(funde)) == sorted([ECHTWERT, VOLLSTAENDIGKEIT])


def test_echtwerte_name_mit_apostroph():
    obrien = Kunde("2026-10-SOB", "Sean", "O'Brien", date(1970, 1, 2), "m", "2026-10-07")
    assert echtwerte_im_text("Patient O'Brien", obrien) == ["Nachname"]


def test_echtwerte_weitere_datumsschreibweisen():
    for text in ("12.8.81", "geb. 120881", "12/08/1981", "12-08-1981", "12 . 08 . 1981"):
        assert echtwerte_im_text(text, ERIKA) == ["Geburtsdatum"], text


def test_geburtsdatum_iso_ohne_null():
    kunde = Kunde("2026-10-EMU", "Erika", "Musterfrau-Lang", date(1980, 3, 5), "w", "2026-10-07")
    assert echtwerte_im_text("geb. 1980-3-5", kunde) == ["Geburtsdatum"]


def test_echtwerte_datum_nur_mit_ziffergrenzen():
    assert echtwerte_im_text("Auftrag 4512081981", ERIKA) == []


def test_echtwerte_zusammengeschriebener_nachname():
    assert echtwerte_im_text("Patientin MusterfrauLang", ERIKA) == ["Nachname"]


def test_unsichere_unbekannte_einheit_ergibt_nur_einen_pruefpunkt():
    funde = plausibilitaet([erg(einheit="1/n", konf={"einheit": 0.56})])
    assert [(f.art, f.rolle) for f in funde] == [(OCR_UNSICHER, "einheit")]


def test_ergebniszeile_ohne_parameter_wird_gemeldet():
    funde = plausibilitaet([erg(parameter="", wert="90.8", einheit="fl", referenz="82 - 96")])
    assert [(f.art, f.zeile, f.rolle) for f in funde] == [(VOLLSTAENDIGKEIT, 0, "parameter")]


def test_minus_vor_wert_gibt_pruefpunkt():
    z = [erg(parameter="Base Excess", wert="-2.1", einheit="mmol/l", referenz="-2 - 3")]
    funde = plausibilitaet(z)
    assert any(f.art == ZEICHEN and f.rolle == "wert" and "Minus" in f.meldung for f in funde)


def test_minus_bleibt_im_markdown_und_wird_kein_flag():
    from labor_app.pipeline.markdown import rendern
    from labor_app.pipeline.tabelle import flag_von
    for roh in ("-2.1", "- 2.1", "−2.1"):
        z = erg(parameter="Base Excess", wert=roh, einheit="mmol/l", referenz="-2 - 3")
        assert flag_von(z) == ""
        zeile = next(l for l in rendern("K1", "L", None, None, "w", [], [z]).splitlines() if "Base Excess" in l)
        spalten = [c.strip() for c in zeile.strip("|").split("|")]
        assert spalten[1] == "-2.1" and spalten[4] == ""


def test_korrigiert_zu_l_gibt_flag_ohne_minusfund():
    z = erg(parameter="Base Excess", wert="L 2.1", einheit="mmol/l", referenz="2 - 3")
    from labor_app.pipeline.tabelle import flag_von
    assert flag_von(z) == "L"
    assert not any("Minus" in f.meldung for f in plausibilitaet([z]))


def test_angeklebtes_plus_gibt_zeichenfund_und_kein_flag_h():
    from labor_app.pipeline.markdown import rendern
    from labor_app.pipeline.tabelle import flag_von
    # "-2 - +3" is no readable reference, so the flag check cannot catch a wrong "H" here.
    z = erg(parameter="Base Excess", wert="+1.5", einheit="mmol/l", referenz="-2 - +3")
    assert flag_von(z) == ""
    funde = [f for f in plausibilitaet([z]) if f.art == ZEICHEN]
    assert [(f.rolle, f.meldung) for f in funde] == [
        ("wert", "Base Excess: Plus vor dem Wert '+1.5' - geht so an Claude. Ist das Plus die Markierung 'hoch', "
                 "bitte zu 'H 1.5' korrigieren.")]
    zeile = next(l for l in rendern("K1", "L", None, None, "w", [], [z]).splitlines() if "Base Excess" in l)
    spalten = [c.strip() for c in zeile.strip("|").split("|")]
    assert spalten[1] == "+1.5" and spalten[4] == ""


def test_plus_mit_leerzeichen_bleibt_flag_h_ohne_zeichenfund():
    from labor_app.pipeline.tabelle import flag_von
    z = erg(wert="+ 35.5", referenz="1 - 10")
    assert flag_von(z) == "H"
    assert not any(f.art == ZEICHEN for f in plausibilitaet([z]))


def _mit_kommentar(text):
    z = erg()
    z.zellen["kommentar"] = Zelle(text, [b(text)])
    return z


def test_name_im_kommentar_ist_harter_fund():
    funde = echtwerte([_mit_kommentar("Besprochen mit Erika")], ERIKA)
    assert any(f.hart and f.rolle == "kommentar" and f.art == ECHTWERT for f in funde)


def test_telefonnummer_im_kommentar_wird_gemeldet():
    funde = format_erkenner([_mit_kommentar("Rueckruf unter 0171 2345678")])
    assert [(f.art, f.rolle) for f in funde] == [(FORMAT, "kommentar")]


def test_meldungen_nennen_was_zu_tun_ist_und_nie_anker():
    z = erg(parameter="Zink", einheit="", wert="5")
    meldung = next(f.meldung for f in plausibilitaet([z]) if f.art == EINHEIT)
    assert meldung.startswith("Zink: ") and "Passt so" in meldung and "Anker" not in meldung


def test_eigene_id_ist_kein_namensfund():
    from labor_app.db import initialen
    jon = Kunde("2026-10-" + initialen("Ajo", "Jon"), "Ajo", "Jon", date(1990, 1, 1), "m", "2026-10-07")
    assert jon.kunden_id == "2026-10-AJN"
    assert echtwerte_im_text("Bericht [2026-10-AJN]", jon) == []


def test_id_token_wird_vor_namenspruefung_entfernt():
    kunde = Kunde("2026-10-MUL", "Mul", "Mueller", date(1990, 1, 1), "w", "2026-10-07")
    assert echtwerte_im_text("Bericht [2026-10-MUL]", kunde) == []
    assert "Vorname" in echtwerte_im_text("Bericht [2026-10-MUL] Mul", kunde)
