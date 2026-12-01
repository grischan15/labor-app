import json

import pytest

from labor_app.pipeline.boxes import Box, Seite, beginnt_mit
from labor_app.pipeline.extract import seiten_extrahieren
from labor_app.pipeline.rahmen import Rahmen, _fragmente_fuegen, ausschluss_vorschlag, ganzer_bericht, vorschlag
from labor_app.pipeline.tabelle import extrahieren, wert_von
from labor_app.pipeline.vorlage import Vorlage

from conftest import SYNTH_DIR

H = 0.012


def bx(text, x0, y, seite=0, w=0.08):
    return Box(seite, x0, y - H / 2, x0 + w, y + H / 2, text, 1.0, "text")


def tabelle_seite():
    zeilen = [("Untersuchung", "Ergebnis", "Einheit", "Referenz", 0.20)] + [
        (p, w, e, r, 0.23 + i * 0.02) for i, (p, w, e, r) in enumerate(
            [("Ferritin", "18", "µg/l", "30 - 300"), ("TSH", "2.10", "mU/l", "0.27 - 4.20"),
             ("Glucose", "92", "mg/dl", "70 - 100")])]
    boxen = []
    for p, w, e, r, y in zeilen:
        boxen += [bx(p, 0.06, y, w=0.15), bx(w, 0.39, y, w=0.05), bx(e, 0.51, y, w=0.06), bx(r, 0.62, y, w=0.1)]
    boxen += [bx("Hinweis: Ferritin unter Referenz, Kontrolle in 8 Wochen", 0.08, 0.24, w=0.6)]
    boxen += [bx("Beurteilung", 0.06, 0.35), bx("Patientin Paula Probe", 0.80, 0.22, w=0.15)]
    return [Seite(0, boxen, "s1.png", "text")]


def test_vorschlag_tabelle_start_ende_spalten_rollen():
    b, hinweise = vorschlag(tabelle_seite(), Rahmen(0, 0.19, 0, 0.32, 0.04, 0.76), "tabelle")
    assert b.typ == "tabelle" and b.start_anker == "Untersuchung" and b.ende_anker == ["Beurteilung"]
    assert (b.x0, b.x1) == (0.04, 0.76) and b.start_anker_x == pytest.approx(0.06)
    assert [s.rolle for s in b.spalten] == ["parameter", "wert", "einheit", "referenz"]
    assert b.spalten[0].x0 == 0.04 and b.spalten[-1].x1 == 0.76
    assert hinweise == []


def test_breite_kommentarzeile_verschmilzt_keine_spalten():
    b, _ = vorschlag(tabelle_seite(), Rahmen(0, 0.19, 0, 0.32, 0.04, 0.76), "tabelle")
    assert len(b.spalten) == 4


def test_rahmen_richtung_egal():
    a, _ = vorschlag(tabelle_seite(), Rahmen(0, 0.19, 0, 0.32, 0.04, 0.76), "tabelle")
    b, _ = vorschlag(tabelle_seite(), Rahmen(0, 0.32, 0, 0.19, 0.76, 0.04), "tabelle")
    assert a == b


def test_hinweis_wenn_ende_eine_ergebniszeile_ist():
    _, hinweise = vorschlag(tabelle_seite(), Rahmen(0, 0.19, 0, 0.255, 0.04, 0.76), "tabelle")
    assert any("Ergebniszeile" in h for h in hinweise)


def test_hinweis_wenn_kein_text_unter_dem_rahmen():
    b, hinweise = vorschlag(tabelle_seite(), Rahmen(0, 0.19, 0, 0.99, 0.04, 0.76), "tabelle")
    assert b.ende_anker == [] and any("Unter dem Rahmen kommt nichts mehr" in h for h in hinweise)


def test_textbereich_ohne_spalten():
    s = [Seite(0, [bx("Beurteilung", 0.06, 0.40), bx("Eisenspeicher erniedrigt.", 0.06, 0.43, w=0.4),
                   bx("Befund freigegeben", 0.06, 0.50)], "s1.png", "text")]
    b, hinweise = vorschlag(s, Rahmen(0, 0.39, 0, 0.46, 0.04, 0.9), "text")
    assert (b.typ, b.titel, b.start_anker, b.ende_anker, b.spalten) == \
        ("text", "Beurteilung", "Beurteilung", ["Befund freigegeben"], [])


def test_leerer_rahmen_und_unsinn_geben_valueerror():
    with pytest.raises(ValueError):
        vorschlag(tabelle_seite(), Rahmen(0, 0.90, 0, 0.95, 0.04, 0.76), "tabelle")
    with pytest.raises(ValueError):
        vorschlag(tabelle_seite(), Rahmen(5, 0.1, 5, 0.2, 0.0, 1.0), "tabelle")
    with pytest.raises(ValueError):
        vorschlag(tabelle_seite(), Rahmen(0, 0.1, 0, 0.2, 0.0, 1.0), "unbekannt")


@pytest.mark.parametrize("stamm", ["labor_a_gross", "labor_b"])
def test_vorschlag_mehrseitig_wie_handvorlage(stamm, tmp_path):
    hand = Vorlage.from_dict(json.loads((SYNTH_DIR / "vorlagen" / f"{stamm}.json").read_text(encoding="utf-8")))
    seiten = seiten_extrahieren(SYNTH_DIR / f"{stamm}.pdf", tmp_path)
    tab = hand.bereiche[0]
    alle = [b for s in seiten for b in s.boxes]
    start = next(b for b in alle if beginnt_mit(b.text, tab.start_anker))
    ende = next(b for b in sorted(alle, key=lambda b: (b.seite, b.yc))
                if (b.seite, b.yc) > (start.seite, start.yc) and any(beginnt_mit(b.text, e) for e in tab.ende_anker))
    r = Rahmen(start.seite, start.y0 - 0.002, ende.seite, ende.y0 - 0.002, 0.02, 0.98)
    neu, _ = vorschlag(seiten, r, "tabelle", hand.seitenkopf_bis, hand.seitenfuss_ab)
    # Derived roles and columns, unchanged: same roles and same results as the hand-made template.
    # Spec 9.5 Nr. 8: a free-text column the hand-made template ignores is proposed as "hinweis" (never dropped silently).
    assert [s.rolle for s in neu.spalten] == ["hinweis" if s.rolle == "ignorieren" and n.rolle == "hinweis" else s.rolle
                                              for s, n in zip(tab.spalten, neu.spalten)]
    soll = extrahieren(hand, seiten)
    ist = extrahieren(Vorlage(**{**hand.__dict__, "bereiche": [neu] + hand.bereiche[1:]}), seiten)
    erg = lambda ex: [(z.zellen["parameter"].text, wert_von(z).zahl_text) for z in ex.zeilen if z.art == "ergebnis"]
    assert erg(ist) == erg(soll)


CW = 0.0065  # synthetic character width


def tab(kopf_x, werte, extra=None, kopf_text="Ergebnis", kopf_w=None):
    """Header row + one row per value; value column anchored by `werte` = [(text, x0)]."""
    boxen = [bx("Untersuchung", 0.06, 0.20, w=0.15), bx(kopf_text, kopf_x, 0.20, w=kopf_w or CW * len(kopf_text)),
             bx("Einheit", 0.56, 0.20, w=0.06), bx("Referenz", 0.68, 0.20, w=0.09)]
    for i, (t, x) in enumerate(werte):
        y = 0.23 + i * 0.02
        boxen += [bx(f"P{i}", 0.06, y, w=0.05), bx(t, x, y, w=CW * len(t)), bx("mg/dl", 0.56, y, w=0.05),
                  bx("1 - 9", 0.68, y, w=0.04)] + ([bx(*extra(i, y))] if extra else [])
    boxen += [bx("Beurteilung", 0.06, 0.23 + len(werte) * 0.02 + 0.03)]
    return [Seite(0, boxen, "s1.png", "text")]


RECHTS = ["18", "2.10", "112", "1234", "0.5", "98"]
FRAME = Rahmen(0, 0.19, 0, 0.23 + 6 * 0.02 + 0.02, 0.04, 0.80)


def rollen_von(seiten):
    b, h = vorschlag(seiten, FRAME, "tabelle")
    return [s.rolle for s in b.spalten], h


@pytest.mark.parametrize("kopf_x,kopf_text", [(0.40, "Ergebnis"), (0.40, "Wert"), (0.47 - CW * 8, "Ergebnis")])
def test_rechtsbuendige_werte_mit_linkem_oder_rechtem_kopf_bleiben_eine_spalte(kopf_x, kopf_text):
    seiten = tab(kopf_x, [(t, 0.47 - CW * len(t)) for t in RECHTS], kopf_text=kopf_text)
    rollen, _ = rollen_von(seiten)
    assert rollen == ["parameter", "wert", "einheit", "referenz"]


def test_zentrierte_werte_bleiben_eine_spalte():
    seiten = tab(0.42, [(t, 0.45 - CW * len(t) / 2) for t in RECHTS])
    assert rollen_von(seiten)[0] == ["parameter", "wert", "einheit", "referenz"]


def test_ein_linksbuendiger_eintrag_in_rechtsbuendiger_spalte():
    werte = [(t, 0.47 - CW * len(t)) for t in RECHTS]
    werte[2] = ("negativ", 0.40)
    werte[4] = ("-", 0.40)
    assert rollen_von(tab(0.40, werte))[0] == ["parameter", "wert", "einheit", "referenz"]


def test_angeklebte_markierung_bleibt_eigene_spalte_mit_hinweis():
    seiten = tab(0.47, [("8.0", 0.47)] * 4, extra=lambda i, y: (("+ 35.5" if i % 2 else "-"), 0.45, y, 0, CW * (6 if i % 2 else 1)))
    b, hinweise = vorschlag(seiten, FRAME, "tabelle")
    assert len(b.spalten) == 5 and [s.rolle for s in b.spalten].count("wert") == 1
    assert any("dicht beieinander" in h for h in hinweise)


def test_zweite_zahlenspalte_wird_nicht_geraten():
    boxen = []
    for i, (p, a, c) in enumerate([("Untersuchung", "Ergebnis", "Bla"), ("Ferritin", "18", "21"),
                                   ("TSH", "2.1", "3.4"), ("Glucose", "92", "95")]):
        y = 0.20 + i * 0.02
        boxen += [bx(p, 0.06, y, w=0.15), bx(a, 0.39, y, w=0.05), bx(c, 0.60, y, w=0.05)]
    boxen += [bx("Beurteilung", 0.06, 0.32)]
    b, hinweise = vorschlag([Seite(0, boxen, "s1.png", "text")], Rahmen(0, 0.19, 0, 0.30, 0.04, 0.76), "tabelle")
    assert [s.rolle for s in b.spalten] == ["parameter", "wert", "ignorieren"]
    assert any("In Spalte 3 stehen auch Zahlen" in h for h in hinweise)


def test_breiter_start_ueber_dem_rahmen_findet_seinen_start_und_text_daneben_bleibt_draussen():
    boxen = [bx("Untersuchung und Methode", 0.02, 0.20, w=0.2), bx("Ergebnis", 0.39, 0.20, w=0.05),
             bx("Einheit", 0.51, 0.20, w=0.06)]
    for i, (p, w, e) in enumerate([("Ferritin", "18", "ug/l"), ("TSH", "2.10", "mU/l")]):
        y = 0.23 + i * 0.02
        boxen += [bx(p, 0.12, y, w=0.08), bx(w, 0.39, y, w=0.05), bx(e, 0.51, y, w=0.06)]
    # Text in the strip left of the drawn frame (between the overhanging start box and the frame edge).
    streifen = bx("Einsender Praxis Muster", 0.03, 0.24, w=0.05)
    boxen += [streifen, bx("Beurteilung", 0.06, 0.30)]
    seiten = [Seite(0, boxen, "s1.png", "text")]
    b, hinweise = vorschlag(seiten, Rahmen(0, 0.19, 0, 0.28, 0.10, 0.70), "tabelle")
    assert b.validieren() == [] and b.x0 == 0.10 and b.start_anker_x == pytest.approx(0.02)
    assert not any("erweitert" in h for h in hinweise)
    ex = extrahieren(Vorlage("t", "t", ["t"], [b]), seiten)
    assert not [f for f in ex.funde if "nicht gefunden" in f.meldung or "kommt in diesem Bericht nicht vor" in f.meldung]
    assert [z.zellen["parameter"].text for z in ex.zeilen if z.art == "ergebnis"] == ["Ferritin", "TSH"]
    assert streifen in ex.aussen
    assert "Einsender" not in " ".join(c.text for z in ex.zeilen for c in z.zellen.values())


def test_breiter_verschmolzener_kopf_vergibt_keine_rolle_doppelt():
    # OCR merged the whole header line into one box: its words must not all land on the column of its centre.
    boxen = [bx("Untersuchung Ergebnis Einheit Referenz", 0.06, 0.20, w=0.6)]
    for i, (p, w, e, r) in enumerate([("Ferritin", "18", "µg/l", "30 - 300"), ("TSH", "2.10", "mU/l", "0.27 - 4.20"),
                                      ("Glucose", "92", "mg/dl", "70 - 100")]):
        y = 0.23 + i * 0.02
        boxen += [bx(p, 0.06, y, w=0.15), bx(w, 0.39, y, w=0.05), bx(e, 0.51, y, w=0.06), bx(r, 0.62, y, w=0.1)]
    boxen += [bx("Beurteilung", 0.06, 0.35)]
    b, hinweise = vorschlag([Seite(0, boxen, "s1.png", "text")], Rahmen(0, 0.19, 0, 0.32, 0.04, 0.76), "tabelle")
    assert [s.rolle for s in b.spalten] == ["parameter", "wert", "einheit", "referenz"]
    assert not any("Keine Spalte" in h for h in hinweise)


def test_ende_ist_linker_kasten_der_ersten_reihe_unter_dem_rahmen():
    # y-jitter: the value box of the first row below the frame sits a little higher than its parameter name.
    boxen = tabelle_seite()[0].boxes
    boxen = [x for x in boxen if x.text not in ("Glucose", "92")]
    boxen += [bx("Glucose", 0.06, 0.27, w=0.15), bx("92", 0.39, 0.268, w=0.05)]
    b, hinweise = vorschlag([Seite(0, boxen, "s1.png", "text")], Rahmen(0, 0.19, 0, 0.26, 0.04, 0.76), "tabelle")
    assert b.ende_anker == ["Glucose"]
    assert any("Ergebniszeile" in h for h in hinweise)


def imd_seite():
    # typewriter layout: group heading, parameter + "(CLIA)", value, unit, "> " + "2.5" split, indented comments, date line
    y = 0.20
    boxen = [bx("Untersuchung", 0.06, y, w=0.1), bx("Ergebnis", 0.40, y, w=0.06), bx("Einheit", 0.50, y, w=0.05), bx("Referenzbereich*", 0.65, y, w=0.12),
             bx("Klinische Immunologie", 0.06, 0.23, w=0.15),
             bx("ATP intrazellulaer", 0.06, 0.25, w=0.14), bx("(CLIA)", 0.26, 0.25, w=0.05), bx("2.56", 0.40, 0.25, w=0.04), bx("µM", 0.50, 0.25, w=0.03), bx(">", 0.65, 0.25, w=0.01), bx("2.5", 0.67, 0.25, w=0.03),
             bx("Der Messwert bezieht sich standardisiert auf PBMC.", 0.08, 0.27, w=0.36),
             bx("Coenzym Q10", 0.06, 0.30, w=0.12), bx("2.12", 0.40, 0.30, w=0.04), bx("mg/l", 0.50, 0.30, w=0.04), bx(">", 0.65, 0.30, w=0.01), bx("0.60", 0.67, 0.30, w=0.03),
             bx("Carnitin", 0.06, 0.33, w=0.08), bx("(LC-MS/MS)", 0.26, 0.33, w=0.07), bx("-folgt-", 0.40, 0.33, w=0.05), bx("µmol/l", 0.50, 0.33, w=0.05), bx("22.9 -", 0.65, 0.33, w=0.04), bx("53.3", 0.70, 0.33, w=0.03),
             bx("Dieser Befund wurde freigegeben von Fr. Erika Erfunden", 0.06, 0.37, w=0.4),
             bx("Berlin,den 13.10.26", 0.06, 0.39, w=0.12), bx("10:17", 0.20, 0.39, w=0.04)]
    return [Seite(0, boxen, "s1.png", "text")]


def test_imd_layout_ergibt_vier_spalten_ohne_zahlenspalten_hinweis():
    b, hinweise = vorschlag(imd_seite(), Rahmen(0, 0.19, 0, 0.40, 0.04, 0.80), "tabelle")
    assert [s.rolle for s in b.spalten] == ["parameter", "wert", "einheit", "referenz"]
    assert not any("Zahlen" in h for h in hinweise)


def test_fragmente_vergleich_bindestrich_klammer():
    r = [bx("Carnitin", 0.06, 0.3), bx("(LC-MS/MS)", 0.26, 0.3), bx("22.9 -", 0.65, 0.3, w=0.04), bx("53.3", 0.70, 0.3, w=0.03), bx(">", 0.80, 0.3, w=0.01), bx("5", 0.82, 0.3, w=0.02)]
    assert [b.text for b in _fragmente_fuegen(r)] == ["Carnitin (LC-MS/MS)", "22.9 - 53.3", "> 5"]


def test_einzelner_strich_als_markierung_wird_nicht_mit_dem_wert_verschmolzen():
    r = [bx("P0", 0.06, 0.3), bx("-", 0.45, 0.3, w=0.01), bx("8.0", 0.47, 0.3)]
    assert [b.text for b in _fragmente_fuegen(r)] == ["P0", "-", "8.0"]


def test_kleine_tabelle_nutzt_altes_verfahren():
    # two result rows only: all rows with >= 2 boxes still define columns (old behaviour)
    b, _ = vorschlag(tabelle_seite(), Rahmen(0, 0.19, 0, 0.26, 0.04, 0.76), "tabelle")
    assert len(b.spalten) == 4


def test_textspalte_ohne_kopfwort_wird_hinweis_mit_erklaerung():
    # no header words; 4th column holds free text -> rolle "hinweis" + hint text
    boxen = []
    for i, (p, w, e, t) in enumerate([("Alpha", "1.2", "mg/dl", "unauffaellig"), ("Beta", "3.4", "mg/dl", "erhoeht"),
                                      ("Gamma", "5.6", "mg/dl", "normal"), ("Delta", "7.8", "mg/dl", "unauffaellig"),
                                      ("Epsilon", "9.1", "mg/dl", "normal")]):
        y = 0.20 + i * 0.02
        boxen += [bx(p, 0.06, y, w=0.1), bx(w, 0.30, y, w=0.04), bx(e, 0.45, y, w=0.05), bx(t, 0.60, y, w=0.1)]
    boxen += [bx("Ende des Berichts", 0.06, 0.32)]
    b, hinweise = vorschlag([Seite(0, boxen, "s1.png", "text")], Rahmen(0, 0.19, 0, 0.30, 0.04, 0.80), "tabelle")
    assert [s.rolle for s in b.spalten] == ["parameter", "wert", "einheit", "hinweis"]
    assert any("als Hinweis an Claude" in h and "Spalte 4" in h for h in hinweise)


def test_hinweistexte_sagen_start_text_statt_anker():
    boxen = [bx("Untersuchung", 0.06, 0.10), bx("Untersuchung", 0.06, 0.20), bx("Ergebnis", 0.40, 0.20)]
    _, hinweise = vorschlag([Seite(0, boxen, "s1.png", "text")], Rahmen(0, 0.19, 0, 0.21, 0.04, 0.80), "tabelle")
    assert any("Der Start-Text 'Untersuchung' steht auch schon auf Seite 1" in h for h in hinweise)
    assert not any("Anker" in h for h in hinweise)


def test_ausschluss_vorschlag_nimmt_start_ende_und_seite():
    a, _ = ausschluss_vorschlag(tabelle_seite(), Rahmen(0, 0.21, 0, 0.23, 0.78, 0.98))
    assert a.start_anker == "Patientin Paula Probe" and a.nur_seite == 0 and a.x0 == 0.78


def test_ganzer_bericht_ist_ankerfrei():
    b = ganzer_bericht(tabelle_seite(), seitenkopf_bis=0.21)
    assert b.typ == "text" and b.ab_anfang and b.bis_ende and (b.x0, b.x1) == (0.0, 1.0) and b.titel == "Bericht"
    assert b.start_anker == "" and b.validieren() == []
    with pytest.raises(ValueError):
        ganzer_bericht([])


def test_ausschluss_bis_seitenende_hat_eigenen_hinweis():
    a, hinweise = ausschluss_vorschlag(tabelle_seite(), Rahmen(0, 0.30, 0, 0.99, 0.0, 1.0))
    assert a.ende_anker == [] and a.start_anker == "Beurteilung"
    assert hinweise == ["Unter dem Rahmen kommt nichts mehr. Der Ausschluss gilt deshalb bis zum Ende des Berichts. "
                        "Soll er frueher enden, klicke auf 'Ende waehlen' und dann auf die erste Zeile, die wieder "
                        "an Claude gehen soll.", KEIN_LABEL]  # "Beurteilung" has no label colon
    assert not any("Haken" in h for h in hinweise)


def test_ausschluss_ueber_mehrere_seiten_hat_keine_nur_seite():
    s0 = tabelle_seite()[0]
    s1 = Seite(1, [bx("Zweite Seite Text", 0.06, 0.10, seite=1, w=0.3)], "s2.png", "text")
    a, _ = ausschluss_vorschlag([s0, s1], Rahmen(0, 0.30, 1, 0.20, 0.0, 1.0))
    assert a.nur_seite is None and a.start_anker == "Beurteilung"


KEIN_LABEL = ("Der Start der ausgeschlossenen Stelle sieht nicht wie eine Beschriftung aus. Waehle als Start besser die "
              "Beschriftung (z. B. 'Name:'), nicht den Namen selbst - sonst passt der Ausschluss beim naechsten Bericht "
              "nicht.")


def test_ausschluss_start_ohne_beschriftung_gibt_hinweis():
    _, hinweise = ausschluss_vorschlag(tabelle_seite(), Rahmen(0, 0.21, 0, 0.23, 0.78, 0.98))
    assert KEIN_LABEL in hinweise
    s = Seite(0, [bx("Name: Paula Probe", 0.06, 0.08, w=0.2), bx("Geb. 12.08.1981", 0.06, 0.10, w=0.15),
                  bx("Einleitung", 0.06, 0.14, w=0.2)], "s1.png", "text")
    a, hinweise = ausschluss_vorschlag([s], Rahmen(0, 0.07, 0, 0.11, 0.0, 1.0))
    assert a.start_anker == "Name" and KEIN_LABEL not in hinweise
