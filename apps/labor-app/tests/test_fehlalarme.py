from datetime import date

from labor_app.db import Kunde
from labor_app.pipeline.boxes import Box
from labor_app.pipeline.funde import BEREICH, EINHEIT
from labor_app.pipeline.pruefung import alle_pruefungen, vollstaendigkeit
from labor_app.pipeline.tabelle import Zeile, Zelle, AUSGABE_ROLLEN, extrahieren, flag_von, wert_von

from test_tabelle import bx, ergebnis, kopfzeile, seite, vorlage

KUNDE = Kunde("2026-10-EMU", "Erika", "Musterfrau-Lang", date(1981, 8, 12), "w", "2026-10-07")


def _nach_ende(*zusatz):
    boxen = [*kopfzeile(0.20), *ergebnis("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.23), bx("Ende", 0.06, 0.30), *zusatz]
    ex = extrahieren(vorlage(), [seite(boxen)])
    return [f for f in ex.funde if f.art == BEREICH and "noch Werte" in f.meldung]


def test_seitenzahl_nach_ende_kein_fund():
    assert not _nach_ende(bx("Seite 2 von 4", 0.39, 0.95, w=0.1))
    assert not _nach_ende(bx("2/4", 0.39, 0.95, w=0.05))
    assert not _nach_ende(bx("2", 0.39, 0.95, w=0.02))
    assert not _nach_ende(bx("Seite", 0.06, 0.95), bx("2", 0.39, 0.95, w=0.02), bx("von", 0.45, 0.95), bx("4", 0.55, 0.95))


def test_messwert_nach_ende_meldet_weiter():
    funde = _nach_ende(bx("Ferritin", 0.06, 0.40), bx("45", 0.39, 0.40, w=0.05), bx("ng/ml", 0.51, 0.40, w=0.05))
    assert len(funde) == 1


def test_vollstaendigkeit_ueberspringt_ausschluss():
    kasten = Box(0, 0.1, 0.5, 0.3, 0.52, "Anteil 45 %", 1.0, "text")
    assert len(vollstaendigkeit([kasten])) == 1
    assert vollstaendigkeit([kasten], [kasten]) == []
    assert alle_pruefungen([], KUNDE, [kasten], None, [kasten]) == []


def test_funde_berechnen_reicht_ausschluss_durch():
    from labor_app.pipeline.funde import VOLLSTAENDIGKEIT
    from labor_app.pipeline.verarbeiten import _funde_berechnen

    kasten = Box(0, 0.1, 0.5, 0.3, 0.52, "Anteil 45 %", 1.0, "text")
    roh = {"vorlage": vorlage().to_dict(), "zeilen": [], "aussen": [kasten.to_dict()], "bereichs_funde": [],
           "felder": {}, "bestaetigt": [], "ausgeschlossen": []}

    def voll(r):
        funde, _ = _funde_berechnen(r, KUNDE)
        return [f for f in funde if f.art == VOLLSTAENDIGKEIT]

    assert len(voll(roh)) == 1
    assert voll({**roh, "ausgeschlossen": [kasten.to_dict()]}) == []


def _zeile(wert, einheit=""):
    werte = dict(parameter="Ferritin", wert=wert, einheit=einheit, referenz="", flag="", vorwert="")
    zellen = {r: Zelle(werte[r], [Box(0, 0.1, 0.3, 0.2, 0.31, werte[r], 1.0, "text")] if werte[r] else [])
              for r in AUSGABE_ROLLEN}
    return Zeile("ergebnis", zellen)


def test_markierung_hinter_zahl_keine_einheit():
    from labor_app.pipeline.pruefung import plausibilitaet
    for text, flag in (("12 H", "H"), ("12 L", "L"), ("12 +", "H")):
        z = _zeile(text, "mg/dl")
        assert flag_von(z) == flag
        assert not [f for f in plausibilitaet([z]) if f.art == EINHEIT]
        z = _zeile(text)
        funde = plausibilitaet([z])
        assert flag_von(z) == flag and wert_von(z).zahl == 12.0
        assert any(f.art == EINHEIT and "Einheit fehlt" in f.meldung for f in funde)
        assert not any(f.art == EINHEIT and "kennt die App nicht" in f.meldung for f in funde)
    assert any(f.art == EINHEIT and "kennt die App nicht" in f.meldung for f in plausibilitaet([_zeile("12 HE")]))
