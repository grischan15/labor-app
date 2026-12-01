from datetime import date

from labor_app.pipeline.boxes import Box
from labor_app.pipeline.markdown import SPALTEN, ergebnis_spalten, rendern
from labor_app.pipeline.tabelle import AUSGABE_ROLLEN, Zeile, Zelle


def ergebnis(name, kommentar="", wert="18"):
    zellen = {r: Zelle(t) for r, t in zip(AUSGABE_ROLLEN, (name, wert, "ug/l", "30 - 300", "", ""))}
    zellen["kommentar"] = Zelle(kommentar)
    return Zeile("ergebnis", zellen, 0)


def text(t, absatz=False, ueberschrift=False):
    return Zeile("text", {"text": Zelle(t)}, 0, absatz=absatz, ueberschrift=ueberschrift)


def md(zeilen):
    return rendern("2026-10-EMU", "Labor X", date(2025, 3, 14), 43, "w", ["Ergebnisse"], zeilen)


def test_tabelle_hat_hinweis_spalte_und_wird_nicht_unterbrochen():
    out = md([ergebnis("ATP", "Messwert bezieht sich auf PBMC."), ergebnis("Q10")])
    assert "| Parameter | Wert | Einheit | Referenz | Flag | Abweichung | Umgerechnet | Vorwert | Hinweis |" in out
    assert out.count("| Parameter |") == 1
    assert "| ATP | 18 | µg/l | 30 - 300 |  | 0,60 × UG |  |  | Messwert bezieht sich auf PBMC. |" in out
    assert "| Q10 | 18 | µg/l | 30 - 300 |  | 0,60 × UG |  |  |  |" in out


def test_abweichung_spalte_an_position_6():
    assert SPALTEN.index("Abweichung") == 5 and SPALTEN.index("Umgerechnet") == 6
    z = ergebnis("ATP", wert="450")
    assert ergebnis_spalten(z)[5] == "1,50 × OG"
    assert "| ATP | 450 | µg/l | 30 - 300 |  | 1,50 × OG |  |  |  |" in md([z])
    assert ergebnis_spalten(ergebnis("ATP", wert="100"))[5] == "im Bereich"


def test_auffaellig_erscheint_im_flag():
    z = ergebnis("ATP", wert="100")
    z.zellen["wert"].boxen = [Box(0, 0.4, 0.1, 0.45, 0.12, "100", farbe="rot")]
    assert "| ATP | 100 | µg/l | 30 - 300 | auffällig | im Bereich |  |  |  |" in md([z])
    assert ergebnis_spalten(z, rot_als_markierung=False)[4] == ""


def test_textzeile_mit_absatz_bekommt_leerzeile():
    out = md([text("Erster Satz."), text("Zweiter Satz.", absatz=True)])
    assert "Erster Satz.\n\nZweiter Satz." in out
    assert "Erster Satz.\nZweiter Satz." in md([text("Erster Satz."), text("Zweiter Satz.")])


def test_ueberschrift_nach_tabelle_ist_fett_absatz():
    out = md([ergebnis("ATP"), text("Mikronaehrstoffe", ueberschrift=True), ergebnis("Q10")])
    assert "\n\n**Mikronaehrstoffe**\n\n" in out
    assert out.count("| Parameter |") == 2


def test_nur_ueberschrift_zeilen_sind_fett_auch_vor_der_ersten_tabellenzeile():
    out = md([text("Eisenstoffwechsel", ueberschrift=True), ergebnis("ATP"), text("Fliesstext ohne Flag")])
    assert "**Eisenstoffwechsel**" in out
    assert "\nFliesstext ohne Flag" in out and "**Fliesstext" not in out
    assert "**Plain**" not in md([text("Plain")])


def test_befunddatum_im_kopf():
    mit = rendern("2026-10-EMU", "Labor X", date(2025, 3, 14), 43, "w", ["Ergebnisse"], [ergebnis("Q10")],
                  befunddatum=date(2025, 3, 17))
    assert "- Probendatum: 2025-03-14\n- Befunddatum: 2025-03-17\n" in mit
    assert "- Befunddatum: unbekannt" in md([ergebnis("Q10")])
