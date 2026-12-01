import json
import shutil
import subprocess
from pathlib import Path

import pytest


PDF_JS = Path(__file__).resolve().parents[1] / "src/labor_app/web/static/pdf_pruefung.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")


def node(expression):
    source = PDF_JS.read_text(encoding="utf-8")
    helpers = source.split("// <pdf-helfer>")[1].split("// </pdf-helfer>")[0]
    result = subprocess.run(
        ["node", "-e", helpers + f"\nconsole.log(JSON.stringify({expression}));"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(result.stdout)


def zustand(status="bereit", angesehen=(True, True), **extra):
    return {"status": status, "seiten": [dict(nr=i + 1, angesehen=a) for i, a in enumerate(angesehen)],
            "funde": [], "geaendert": False, **extra}


def test_freigabe_moeglich_nur_bereit_und_alle_angesehen():
    assert node(f"freigabeMoeglich({json.dumps(zustand())})") is True
    assert node(f"freigabeMoeglich({json.dumps(zustand(angesehen=(True, False)))})") is False
    assert node(f"freigabeMoeglich({json.dumps(zustand(status='pruefen'))})") is False
    assert node(f"freigabeMoeglich({json.dumps(zustand(status='freigegeben'))})") is False
    assert node(f"freigabeMoeglich({json.dumps(zustand(angesehen=()))})") is False
    assert node("freigabeMoeglich(null)") is False


def test_offene_funde():
    funde = [dict(schluessel="a", status="offen"), dict(schluessel="b", status="geschwaerzt"),
             dict(schluessel="c"), dict(schluessel="d", status="bestaetigt")]
    state = zustand(funde=funde)
    assert [f["schluessel"] for f in node(f"offeneFunde({json.dumps(state)})")] == ["a", "c"]
    assert node("offeneFunde({})") == []


def test_kein_sammelfenster_beim_freigeben():
    # each box decides through its own questions; the save window before the release is gone (spec Z5)
    source = PDF_JS.read_text(encoding="utf-8")
    for alt in ('"/aenderung"', "askSave", "speicherFrage", "Als neue Vorlage speichern", "savedAt",
                "Was soll mit der Vorlage passieren?"):
        assert alt not in source, alt
    release = source.split("async function release(")[1].split("\n  }\n")[0]
    assert "await freigeben(false);" in release


def test_hinweis_anzeigen():
    assert node("hinweisAnzeigen(null)") is True
    assert node('hinweisAnzeigen("an")') is True
    assert node('hinweisAnzeigen("aus")') is False


def test_hinweis_schluessel_und_verstanden_im_code():
    source = PDF_JS.read_text(encoding="utf-8")
    assert "labor-app.schwaerz.hinweise" in source
    assert "Verstanden" in source
    assert "Hinweise dauerhaft ausblenden" in source


def test_nur_inhaltliche_aenderungen_melden_neu_gezeichnet():
    for pfad in ["/kasten", "/kasten/0/entfernen", "/kasten/12/entfernen", "/rand"]:
        assert node(f"aendertInhalt({json.dumps(pfad)})") is True, pfad
    for pfad in ["/angesehen", "/bestaetigen", "/ausnahme", "", "/kasten/x/entfernen", "/arzt", "/kasten/vorlage"]:
        assert node(f"aendertInhalt({json.dumps(pfad)})") is False, pfad  # template box: own message


def test_kasten_seite_aus_nur_seite():
    assert node('kastenSeite({"x0": 0, "y0": 0, "x1": 1, "y1": 1, "nur_seite": 1})') == 2
    assert node('kastenSeite({"x0": 0, "y0": 0, "x1": 1, "y1": 1, "nur_seite": null})') is None
    assert node('kastenSeite({"seite": 1})') is None


def test_seitennummern_wie_server_ab_null():
    # PdfZustand counts pages from 0 (pdfweg_web.pdf_zustand); the page shows nr + 1 and posts nr unchanged
    source = PDF_JS.read_text(encoding="utf-8")
    assert "s.nr - 1" not in source and "f.seite + 1" not in source
    assert "Seite ${s.nr + 1}" in source


def test_neu_gezeichnet_nur_seite_des_kastens():
    kasten = json.dumps({"kasten": {"seite": 2, "x0": 0, "y0": 0, "x1": 1, "y1": 1}})
    assert node(f'neuGezeichnet("/kasten", {kasten}, [])') == 2
    extra = json.dumps([{"nur_seite": 0}, {"nur_seite": 3}])
    assert node(f'neuGezeichnet("/kasten/1/entfernen", {{}}, {extra})') == 3
    assert node(f'neuGezeichnet("/kasten/5/entfernen", {{}}, {extra})') is None
    assert node('neuGezeichnet("/kasten", {"kasten": {}}, [])') is None  # a box without page: all pages


def test_kein_arzt_schalter_und_kreuz_je_eigenem_kasten():
    source = PDF_JS.read_text(encoding="utf-8")
    assert "Arzt" not in source and '"/arzt"' not in source
    # each own box on its page gets an X that removes exactly that box
    assert '"kasten-x"' in source and "post(`/kasten/${i}/entfernen`, {})" in source
    assert "k.nur_seite !== seite" in source
    css = (PDF_JS.parent / "app.css").read_text(encoding="utf-8")
    assert ".kasten-x" in css and "min-width: 48px" in css.split(".kasten-x", 1)[1].split("}", 1)[0]


def test_hinweis_neu_gezeichnet():
    assert node("hinweisNeuGezeichnet(2, 4)").startswith("Nur Seite 3 wurde neu gezeichnet")
    assert node("hinweisNeuGezeichnet(null, 4)").startswith("Alle Seiten wurden neu gezeichnet")
    assert "Nur Seite" not in node("hinweisNeuGezeichnet(0, 1)")


def test_scrollposition_bleibt_nach_aenderung():
    source = PDF_JS.read_text(encoding="utf-8")
    post = source.split("async function post(")[1].split("\n  }\n")[0]
    assert "window.scrollY" in post and "window.scrollTo(" in post
    assert post.index("render();") < post.index("window.scrollTo(")


def test_flaeche_klasse():
    def klasse(**f):
        base = dict(an=True, gesperrt=False, verdacht=False)
        return node(f"flaecheKlasse({json.dumps({**base, **f})})").split()
    assert klasse() == ["pdf-flaeche", "ist-an"]
    assert "ist-aus" in klasse(an=False) and "ist-an" not in klasse(an=False)
    assert "ist-gesperrt" in klasse(gesperrt=True) and "ist-an" in klasse(gesperrt=True)
    assert "ist-aus" in klasse(gesperrt=True, an=False)  # switched off after confirmation shows as off
    assert "ist-verdacht" in klasse(verdacht=True) and "ist-verdacht" not in klasse()


def test_was_fehlt_nennt_seiten_und_funde():
    def stand(status, angesehen, funde=()):  # page numbers 0-based like the server (pdf_zustand)
        return json.dumps({"status": status, "seiten": [dict(nr=i, angesehen=a) for i, a in enumerate(angesehen)],
                           "funde": list(funde)})
    assert node(f"wasFehlt({stand('bereit', (True, True))})") == []
    assert node(f"wasFehlt({stand('pruefen', (True, False, False))})") == ["2 Seiten ansehen (2, 3)"]
    assert node(f"wasFehlt({stand('pruefen', (False, True), [dict(schluessel='a', status='offen')])})") == [
        "Seite 1 ansehen", "1 Punkt klären"]
    zwei = [dict(schluessel='a', status='offen'), dict(schluessel='b')]
    assert node(f"wasFehlt({stand('pruefen', (True,), zwei)})") == ["2 Punkte klären"]
    assert node(f"wasFehlt({stand('freigegeben', (False,))})") == []


# ---------------------------------------------------------------- cards, actions, risk (design 4 and 6)

TEMPLATE = PDF_JS.parents[1] / "templates/pdf_pruefung.html"


def akt(art, text="x", **extra):
    return {"art": art, "text": text, "pflichtfenster": False, "schritt": None, "wert": None, **extra}


def fund(art, aktion=None, weitere=(), **extra):
    return {"art": art, "schluessel": f"{art}|k", "status": "offen", "seite": 0, "bbox": [0.1, 0.2, 0.3, 0.4],
            "hart": False, "flaeche": None, "regel": None, "aktion": aktion, "aktionen_weitere": list(weitere), **extra}


def angebot(f, kontext=None):
    return node(f"aktionenFuerPruefseite({json.dumps(f)}, {json.dumps(kontext or {})})")


def anfrage(f, a, extra=None):
    return node(f"aktionsAnfrage({json.dumps(f)}, {json.dumps(a)}, {json.dumps(extra or {})})")


def test_bestaetigungsfenster_texte():
    fund_t = node('bestaetigungsTexte("fund")')
    assert fund_t["titel"] == "Wirklich so an Claude geben?"
    assert fund_t["warum"].startswith("Mach das nur, wenn es kein Kundendatum ist")
    assert fund_t["gilt"] == ("Das gilt nur für diesen Bericht und nur, solange die Stelle gleich bleibt. "
                              "Die Vorlage ändert sich nicht.")
    flaeche = node('bestaetigungsTexte("flaeche")')
    assert flaeche["titel"] == "Fläche wirklich ausschalten?"
    assert flaeche["text"].endswith("Schaltest du die Fläche aus, bleibt diese Stelle sichtbar.")
    assert flaeche["ja"] == "Ja, ausschalten" and flaeche["nein"] == "Abbrechen" and flaeche["gilt"] == fund_t["gilt"]


def test_treffer_mit_ort_kasten_ausnahme_im_fenster_und_assistent():
    f = fund("schwaerz_treffer", akt("kasten_ziehen", "Kasten darüberlegen"),
             [akt("akzeptieren", "Ist kein Kundendatum", pflichtfenster=True),
              akt("zu_schritt", "In Schritt 2 ziehen", schritt=2)], hart=True)
    a = angebot(f)
    assert [x["art"] for x in a] == ["kasten_ziehen", "akzeptieren", "assistent"]
    assert a[1]["pflichtfenster"] is True and a[1]["text"] == "Ist kein Kundendatum"
    assert a[2]["text"] == "Schwärzen anpassen" and a[2]["pflichtfenster"] is False
    # without a place the box cannot be laid: look at the pages again instead
    ohne = angebot({**f, "seite": None, "bbox": None})
    assert [x["art"] for x in ohne] == ["seiten_durchsehen", "akzeptieren", "assistent"]


def test_ausnahme_immer_hinter_dem_fenster():
    f = fund("schlusspruefung", akt("seiten_durchsehen", "Seiten noch einmal durchsehen"),
             [akt("akzeptieren", "Ist kein Kundendatum")], hart=True, seite=None, bbox=None)
    a = angebot(f)
    assert [x["art"] for x in a] == ["seiten_durchsehen", "akzeptieren"]
    assert a[1]["pflichtfenster"] is True  # forced even if the server forgot it


def test_code_antworten_und_gesperrte_flaeche():
    f = fund("code_verdacht", akt("code_antwort", "Schwärzen", wert="schwaerzen"),
             [akt("code_antwort", "Kein Code", wert="kein_code")], flaeche="0|code|1")
    assert [x["pflichtfenster"] for x in angebot(f)] == [False, False]
    assert [x["pflichtfenster"] for x in angebot(f, {"gesperrt": True})] == [False, True]


def test_zuordnung_stopp_eigene_fenster_statt_doppelter():
    f = fund("zuordnung", akt("bericht_entfernen", "Falscher Kunde – Bericht hier entfernen", pflichtfenster=True),
             [akt("bestaetigen", "Der Kunde stimmt – das Datum ist falsch …", pflichtfenster=True)],
             regel="abweichung", seite=None, bbox=None)
    a = angebot(f)
    assert [x["art"] for x in a] == ["bericht_entfernen", "bestaetigen"]
    assert all(x["pflichtfenster"] is False for x in a)
    # the confirmation first opens the assignment window; only after it the server gets bestaetigt + grund
    assert anfrage(f, a[1]) == {"typ": "zuordnung", "regel": "abweichung"}
    nach = anfrage(f, a[1], {"bestaetigt": True})
    assert nach == {"typ": "post", "pfad": "/bestaetigen", "body": {
        "schluessel": "zuordnung|k", "wo": "pruefseite", "bestaetigt": True, "grund": "labor_vertippt"}}
    kein = {**f, "regel": "kein_beleg"}
    assert anfrage(kein, a[1], {"bestaetigt": True})["body"]["grund"] == "kein_beleg"
    assert anfrage(f, a[0]) == {"typ": "entfernen"}


def test_weiche_punkte_und_schritte():
    unlesbar = fund("zuordnung", akt("bestaetigen", "Richtiger Kunde – ich habe verglichen"),
                    [akt("bericht_entfernen", "Falscher Kunde", pflichtfenster=True),
                     akt("zu_schritt", "Datum antippen (Schritt 3)", schritt=3)], regel="unlesbar", seite=None)
    a = angebot(unlesbar)
    assert [x["art"] for x in a] == ["bestaetigen", "bericht_entfernen", "assistent"]
    assert anfrage(unlesbar, a[0]) == {"typ": "post", "pfad": "/bestaetigen",
                                       "body": {"schluessel": "zuordnung|k", "wo": "pruefseite"}}
    beschriftung = fund("beschriftung_fehlt", akt("bestaetigen", "Kasten sitzt richtig"),
                        [akt("nur_mit_beschriftung", "Nur dort schwärzen, wo die Beschriftung steht", schritt=2)])
    assert [x["art"] for x in angebot(beschriftung)] == ["bestaetigen", "assistent"]
    zwei_schritte = fund("befunddatum", akt("zu_schritt", "a", schritt=3), [akt("zu_schritt", "b", schritt=2)])
    assert len(angebot(zwei_schritte)) == 1  # the same link once


def test_ersatzknoepfe_ohne_serveraktion():
    hart = fund("schwaerz_treffer", hart=True)
    assert [x["art"] for x in angebot(hart)] == ["kasten_ziehen", "akzeptieren"]
    assert angebot({**hart, "bbox": None})[0]["art"] == "akzeptieren"
    assert all(x["art"] != "bestaetigen" for x in angebot(hart))  # a hard point never closes with one click
    assert [x["art"] for x in angebot(fund("lesbarkeit"))] == ["bestaetigen"]
    assert [x["wert"] for x in angebot(fund("code_verdacht", flaeche="0|c"))] == ["schwaerzen", "kein_code"]


def test_aktions_anfragen():
    f = fund("schwaerz_treffer", hart=True, bbox=[0.3, 0.4, 0.1, 0.2])
    assert anfrage(f, akt("akzeptieren", pflichtfenster=True)) == {"typ": "post", "pfad": "/ausnahme", "body": {
        "schluessel": "schwaerz_treffer|k", "bestaetigt": True, "wo": "pruefseite"}}
    assert anfrage(f, akt("akzeptieren"))["body"]["bestaetigt"] is False  # no window, no confirmation
    assert anfrage(f, akt("kasten_ziehen")) == {"typ": "post", "pfad": "/kasten", "body": {"kasten": {
        "seite": 0, "x0": 0.1, "y0": 0.2, "x1": 0.3, "y1": 0.4}}}
    assert anfrage({**f, "bbox": None}, akt("kasten_ziehen")) == {"typ": "seite", "seite": 0}
    assert anfrage({**f, "bbox": None, "seite": None}, akt("kasten_ziehen")) == {"typ": "seiten"}
    p = fund("probendatum", seite=None)
    assert anfrage(p, akt("probendatum_eintippen"), {"wert": " 03.11.2026 "}) == {
        "typ": "post", "pfad": "/probendatum", "body": {"datum": "03.11.2026", "wo": "pruefseite"}}
    assert anfrage(p, akt("probendatum_eintippen")) == {"typ": "unbekannt"}
    c = fund("code_verdacht", flaeche="1|code|2")
    assert anfrage(c, akt("code_antwort", wert="schwaerzen")) == {"typ": "post", "pfad": "/code", "body": {
        "schluessel": "1|code|2", "antwort": "schwaerzen", "wo": "pruefseite"}}
    assert anfrage(c, akt("code_antwort", wert="kein_code", pflichtfenster=True))["body"]["bestaetigt"] is True
    assert anfrage(c, akt("code_antwort", wert="egal")) == {"typ": "unbekannt"}
    assert anfrage({**c, "flaeche": None}, akt("code_antwort", wert="schwaerzen")) == {"typ": "unbekannt"}
    for art, typ in [("bericht_entfernen", "entfernen"), ("assistent", "assistent"), ("zu_schritt", "assistent"),
                     ("nur_mit_beschriftung", "assistent"), ("seiten_durchsehen", "seiten"),
                     ("unbekannt_neu", "unbekannt")]:
        assert anfrage(f, akt(art)) == {"typ": typ}, art


def test_jede_serveraktion_hat_einen_weg():
    from labor_app.pipeline.pdf_fund_text import AKTIONEN
    for art in AKTIONEN:
        f = fund("x", akt(art, "Knopf", wert="schwaerzen"), flaeche="0|c")
        for a in angebot(f):
            r = anfrage(f, a, {"wert": "01.02.2026"})
            assert r["typ"] != "unbekannt", (art, a)


def test_risiko_409_ablauf():
    hoch = {"stufe": "hoch", "summe": 8, "posten": [{"titel": "Seite 1: Ein Nachname ist noch lesbar.", "gewicht": 8}]}
    assert node(f"risikoNachfrage({json.dumps({'status': 409, 'risiko': hoch})})") == hoch
    assert node(f"risikoNachfrage({json.dumps({'status': 409, 'risiko': {**hoch, 'stufe': 'mittel'}})})") is None
    assert node(f"risikoNachfrage({json.dumps({'status': 400, 'risiko': hoch})})") is None
    assert node("risikoNachfrage({status: 409})") is None and node("risikoNachfrage(null)") is None
    assert node("freigabeBody(true)") == {"bestaetigt_risiko": True}
    for wert in ("false", "undefined", '"true"', "1"):
        assert node(f"freigabeBody({wert})") == {}
    source = PDF_JS.read_text(encoding="utf-8")
    ablauf = source.split("async function freigeben(")[1].split("\n  }\n")[0]
    # the risk window decides; only "Trotzdem freigeben" (true) sends the release again with the confirmation
    assert 'request("/freigeben", freigabeBody(bestaetigtRisiko))' in ablauf
    assert "if (await FK().risikoFenster(risiko)) await freigeben(true);" in ablauf
    assert "risiko && !bestaetigtRisiko" in ablauf  # never a second window loop
    assert "err.risiko = result.risiko" in source


def test_freigabe_liste_bei_mittel_und_hoch():
    posten = [{"titel": "A", "gewicht": 3}, {"titel": "B", "gewicht": 1}]
    assert node(f"freigabeListe({json.dumps({'stufe': 'mittel', 'posten': posten})})") == {
        "titel": "Du gibst frei mit 2 bestätigten Punkten:", "punkte": ["A", "B"]}
    assert node(f"freigabeListe({json.dumps({'stufe': 'hoch', 'posten': posten[:1]})})")["titel"] == (
        "Du gibst frei mit 1 bestätigten Punkt:")
    assert node(f"freigabeListe({json.dumps({'stufe': 'niedrig', 'posten': posten})})") is None
    assert node("freigabeListe({stufe: 'mittel', posten: []})") is None and node("freigabeListe(null)") is None


def test_funde_an_ihrer_seite_ohne_seite_im_ganzen_bericht():
    funde = [{"schluessel": "a", "seite": 0}, {"schluessel": "b", "seite": None}, {"schluessel": "c", "seite": 1},
             {"schluessel": "d", "seite": 7}, {"schluessel": "e"}]
    out = node(f"fundeNachSeite({json.dumps(funde)}, 2)")
    assert [[f["schluessel"] for f in s] for s in out["seiten"]] == [["a"], ["c"]]
    assert [f["schluessel"] for f in out["ganz"]] == ["b", "d", "e"]  # nothing is dropped


def test_seiten_zugeklappt_solange_zuordnung_offen():
    def z(regel, status="offen", gesamt="pruefen"):
        return json.dumps({"status": gesamt, "funde": [{"art": "zuordnung", "regel": regel, "status": status}]})
    assert node(f"seitenZuklappen({z('abweichung')})") is True
    assert node(f"seitenZuklappen({z('kein_beleg')})") is True
    assert node(f"seitenZuklappen({z('abweichung', 'bestaetigt')})") is False
    assert node(f"seitenZuklappen({z('unlesbar')})") is False
    assert node(f"seitenZuklappen({z('abweichung', gesamt='freigegeben')})") is False
    # folded pages are never on screen: the observer watches the page picture, not the card
    source = PDF_JS.read_text(encoding="utf-8")
    assert "beobachten(frame, nrSeite)" in source and "beobachter.observe(frame)" in source


def test_anlernen_fertig_nur_ohne_offenes():
    erledigt = {"status": "bereit", "funde": [{"schluessel": "a", "status": "bestaetigt", "herkunft": "anlernen"}]}
    assert node(f"anlernenFertig({json.dumps(erledigt)}, false)") is True
    offen = {**erledigt, "funde": erledigt["funde"] + [{"schluessel": "b", "status": "offen"}]}
    assert node(f"anlernenFertig({json.dumps(offen)}, true)") is False
    leer = {"status": "bereit", "funde": []}
    assert node(f"anlernenFertig({json.dumps(leer)}, false)") is False
    assert node(f"anlernenFertig({json.dumps(leer)}, true)") is True
    assert node(f"anlernenFertig({json.dumps({**erledigt, 'status': 'freigegeben'})}, true)") is False
    source = PDF_JS.read_text(encoding="utf-8")
    assert "Du hast diesen Bericht gerade beim Anlernen geprüft. Es ist nichts mehr offen." in source


def test_standleiste_zaehlt_nach_stufen():
    z = {"seiten": [{"nr": 0, "angesehen": True}, {"nr": 1}, {"nr": 2}],
         "funde": [{"stufe": "stopp", "status": "offen"}, {"stufe": "entscheiden"}, {"hart": True},
                   {"stufe": "stopp", "status": "bestaetigt"}]}
    assert node(f"standText({json.dumps(z)})") == "2 Stopp · 1 Entscheidung · Seiten angesehen 1 von 3"
    assert node('standText({seiten: [{nr: 0, angesehen: true}], funde: []})') == "Seiten angesehen 1 von 1"


def test_zuordnung_fenster_texte():
    kein = node('zuordnungTexte("kein_beleg", "K-0007", "Erika Muster")')
    assert kein["entfernen"] == "Falscher Kunde – Bericht hier entfernen" and kein["kundenseite"] is None
    assert kein["haken"] == "Ich habe am Original geprüft, dass der Bericht zu Erika Muster gehört."
    assert "K-0007" in kein["titel"]
    ab = node('zuordnungTexte("abweichung", "K-0007", "Erika Muster")')
    assert ab["entfernen"] is None and ab["kundenseite"] == "Beim Kunden steht das falsche Geburtsdatum"
    assert ab["haken"] == "Ich habe den Namen im Original mit Erika Muster verglichen."
    assert ab["ja"] == "Richtiger Kunde – so bestätigen"
    ohne = node('zuordnungTexte("abweichung", "", "")')
    assert "deiner Kundin/deinem Kunden" in ohne["haken"]
    for t in (kein, ab):
        text = json.dumps(t, ensure_ascii=False)
        assert "akzeptieren" not in text.lower() and "Fund" not in text


def test_kein_html_aus_daten():
    source = PDF_JS.read_text(encoding="utf-8")
    for verboten in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser"):
        assert verboten not in source, verboten


def test_sendet_ueberall_wo_pruefseite():
    source = PDF_JS.read_text(encoding="utf-8")
    assert 'const ORT = "pruefseite";' in source
    assert 'post("/flaeche", { schluessel: f.schluessel, bestaetigt: true, wo: ORT })' in source
    assert 'post("/flaeche", { schluessel: f.schluessel, wo: ORT })' in source


def test_alte_knoepfe_und_liste_weg():
    source = PDF_JS.read_text(encoding="utf-8")
    assert "Das ist in Ordnung" not in source and "Wirklich akzeptieren" not in source
    assert "knoepfeFuerFund" not in source and "function findings(" not in source
    assert "nicht meine Kundin" not in source and "nicht_kundin" not in source
    assert "pdf-freigabe-fehler" in source and '"pdf-funde"' in source
    # cards, numbered frames, summary and badge come from the shared building block
    for teil in ("FK().karte(", "FK().markierung(", "FK().zusammenfassung(", "FK().risikoPlakette(", "FK().nummern("):
        assert teil in source, teil
    assert '"Zum ganzen Bericht"' in source


def test_markierungen_lassen_klicks_durch():
    source = PDF_JS.read_text(encoding="utf-8")
    block = source.split("function markierungen(")[1].split("\n  }\n")[0]
    assert "liste.filter(fundOffen)" in block and "stopPropagation" in block
    css = (PDF_JS.parent / "app.css").read_text(encoding="utf-8")
    assert "pointer-events: none" in css.split(".fk-marke {", 1)[1].split("}", 1)[0]


def test_audit_texte():
    source = PDF_JS.read_text(encoding="utf-8")
    for teil in (
        "Tippe auf eine schwarze Fläche, um sie für diesen Bericht auszuschalten. ",
        "Was passiert: Die Stelle ist dann im PDF für Claude lesbar. Nochmal tippen macht sie wieder schwarz. ",
        "Warum: Manchmal deckt die Vorlage einen Messwert ab, den Claude braucht.",
        "Was passiert: Die App legt die Seiten genau so, wie du sie oben siehst, als PDF in den Ordner, ",
        "den Claude sieht. Danach ist der Bericht gesperrt. Warum: Was dort nicht schwarz ist, kann Claude lesen.",
        "Nach dem Ziehen fragt die App, wofür der Kasten gilt.",
        "Hilfe → Hinweise.",
    ):
        assert teil in source, teil


def test_template_laedt_karten_vor_pruefseite_und_entfernen_fenster():
    html = TEMPLATE.read_text(encoding="utf-8")
    assert html.index("/static/fund_karten.js") < html.index("/static/pdf_pruefung.js")
    assert '{% include "_bericht_entfernen.html" %}' in html
    assert 'data-kunde="{{ kunde.kunden_id }}"' in html
    assert "innerHTML" not in html


# ---------------------------------------------------------------- done state, sample report, own boxes (goals 3, 6, 8)

def test_freigegeben_zeigt_fertig_zeile_und_weg_zum_kunden():
    z = zustand(status="freigegeben", kunden_id="K-0007", freigegeben_am="20.11.2026")
    t = node(f"fertigTexte({json.dumps(z)})")
    assert t["titel"] == "Freigegeben am 20.11.2026 – hier ist nichts mehr zu tun."
    assert t["zurueck"] == "Zurück zum Kunden" and t["zurueckHref"] == "/kunden/K-0007"
    assert t["zurueckziehen"] == "Falls etwas falsch war: Freigabe zurückziehen."
    assert node(f"fertigTexte({json.dumps(zustand())})") is None
    ohne = node(f"fertigTexte({json.dumps(zustand(status='freigegeben'))})")
    assert ohne["titel"] == "Freigegeben – hier ist nichts mehr zu tun." and ohne["zurueckHref"] is None
    # the withdraw form of the template sits right below the done line
    html = TEMPLATE.read_text(encoding="utf-8")
    assert 'id="pdf-zurueckziehen"' in html and "Falls etwas falsch war: Freigabe zurückziehen." in html
    source = PDF_JS.read_text(encoding="utf-8")
    assert 'document.getElementById("pdf-zurueckziehen")' in source


def test_freigegeben_blendet_freigeben_kaesten_bearbeiten_aus_risiko_bleibt():
    s = node(f"sichtbar({json.dumps(zustand(status='freigegeben', muster=False))})")
    assert s == {"freigeben": False, "eigeneKaesten": False, "bearbeiten": False, "nurBericht": True, "risiko": True}
    offen = node(f"sichtbar({json.dumps(zustand(muster=False))})")
    assert offen == {"freigeben": True, "eigeneKaesten": True, "bearbeiten": True, "nurBericht": True, "risiko": True}
    assert node("sichtbar(null)")["freigeben"] is False  # fail closed
    source = PDF_JS.read_text(encoding="utf-8")
    # the risk badge in the status bar is not tied to any of the switches
    stand = source.split("function stand()")[1].split("\n  }\n")[0]
    assert "FK().risikoPlakette(z.risiko)" in stand and "sichtbar" not in stand.split("risikoPlakette")[0]
    aktionen = source.split("function actions()")[1].split("\n  }\n")[0]
    assert aktionen.index("if (!sichtbar(z).freigeben)") < aktionen.index('button("Freigeben"')
    assert "if (!sichtbar(z).eigeneKaesten) return;" in source.split("function extras()")[1]
    seiten = source.split("function pages(")[1].split("\n  }\n")[0]
    assert "if (darf.eigeneKaesten) drawable(frame, nrSeite);" in seiten and "if (frei) overlay(frame, s);" in seiten


def test_muster_ohne_freigeben_ohne_eigene_kaesten_ohne_nur_bericht():
    z = zustand(muster=True)
    s = node(f"sichtbar({json.dumps(z)})")
    assert s["freigeben"] is False and s["eigeneKaesten"] is False and s["nurBericht"] is False and s["risiko"]
    t = node(f"musterTexte({json.dumps(z)})")
    assert "Was passiert:" in t["text"] and "Warum:" in t["text"] and "nie an Claude" in t["text"]
    assert node(f"musterTexte({json.dumps(zustand(muster=False))})") is None
    assert node(f"vorlageWechsel({json.dumps(z)})") is None  # never "ohne Vorlage" for a sample report
    source = PDF_JS.read_text(encoding="utf-8")
    assert "`/labore/anlernen/${encodeURIComponent(id)}`" in source


def test_nach_freigabe_zum_kunden():
    source = PDF_JS.read_text(encoding="utf-8")
    ablauf = source.split("async function freigeben(")[1].split("\n  }\n")[0]
    assert "window.location.href = result.weiter;" in ablauf
    assert ablauf.index("window.location.href = result.weiter;") < ablauf.index('z = await request("");')


def test_eigene_kaesten_neben_ihrer_seite_kurzliste_unten():
    extra = [{"nur_seite": 1}, {"nur_seite": None}, {"nur_seite": 0}, {"nur_seite": 9}, {"nur_seite": 1}]
    out = node(f"eigeneKaestenNachSeite({json.dumps(extra)}, 2)")
    assert out == {"seiten": [[2], [0, 4]], "ohne": [1, 3]}  # nothing is dropped
    assert node("eigeneKaestenNachSeite(null, 1)") == {"seiten": [[]], "ohne": []}
    assert node('kurzlisteText({"nur_seite": 1}, 0)') == "Kasten 1 · Seite 2"
    assert node('kurzlisteText({"nur_seite": null}, 3)') == "Kasten 4 · alle Seiten"
    source = PDF_JS.read_text(encoding="utf-8")
    seiten = source.split("function pages(")[1].split("\n  }\n")[0]
    # the boxes stand in the column of their page (page-with-column layout), the list below only jumps there
    assert '"pdf-seite-raster seiten-zeile"' in seiten and '"pdf-seite-karten seiten-zeile__spalte"' in seiten
    assert "eigeneBeiSeite(spalte, eigene.seiten[nrSeite] || [])" in seiten
    unten = source.split("function extras()")[1].split("\n  }\n")[0]
    assert "kurzlisteText(k, i)" in unten and "zurSeite(k.nur_seite)" in unten


# ---------------------------------------------------------------- box questions, lines per page, without template (T9)

KASTEN_JS = PDF_JS.parent / "kasten_fragen.js"


def node_mit_fragen(expression):
    """Helpers of kasten_fragen.js and of the check page together, as the browser loads them (both global)."""
    fragen = KASTEN_JS.read_text(encoding="utf-8").split("// <kasten-helfer>")[1].split("// </kasten-helfer>")[0]
    source = PDF_JS.read_text(encoding="utf-8")
    helpers = source.split("// <pdf-helfer>")[1].split("// </pdf-helfer>")[0]
    result = subprocess.run(["node", "-e", fragen + helpers + f"\nconsole.log(JSON.stringify({expression}));"],
                            capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(result.stdout)


def test_gezogener_kasten_stellt_frage_1_ohne_vorlage_keine():
    z = zustand(muster=False)
    assert node(f"kastenKontext({json.dumps(z)}, 1)") == {
        "seite": 1, "muster": False, "ohneVorlage": False, "labor": None}
    assert node_mit_fragen(f"ersteFrage(kastenKontext({json.dumps(z)}, 1)).id") == "wofuer"
    ohne = zustand(ohne_vorlage=True)
    assert node(f"kastenKontext({json.dumps(ohne)}, 0)")["ohneVorlage"] is True
    assert node_mit_fragen(f"ersteFrage(kastenKontext({json.dumps(ohne)}, 0))") is None
    source = PDF_JS.read_text(encoding="utf-8")
    zeichnen = source.split("function drawable(")[1].split("\n  }\n")[0]
    # releasing the drawn box opens the questions; nothing goes to the server before an answer
    assert "neuerKasten(" in zeichnen and 'post("/kasten"' not in zeichnen
    assert "window.KastenFragen" in source and "KastenFragen.karte(" in source


def test_kasten_anfrage_nur_hier_oder_vorlage():
    lage = {"seite": 1, "x0": 0.1, "y0": 0.2, "x1": 0.3, "y1": 0.4}
    assert node(f"kastenAnfrage({json.dumps({**lage, 'nur_hier': True})})") == {
        "pfad": "/kasten", "body": {"kasten": lage}}
    folge = {**lage, "seiten": "folge", "optional": True, "anker_punkt": {"seite": 1, "x": 0.1, "y": 0.5},
             "warteAufAntippen": True}
    assert node(f"kastenAnfrage({json.dumps(folge)})") == {"pfad": "/kasten/vorlage", "body": {"kasten": {
        **lage, "seiten": "folge", "optional": True, "anker_punkt": {"seite": 1, "x": 0.1, "y": 0.5}}}}
    erste = {**lage, "seite": 0, "seiten": "erste"}
    assert node(f"kastenAnfrage({json.dumps(erste)})") == {"pfad": "/kasten/vorlage", "body": {"kasten": erste}}
    assert node(f"kastenAnfrage({json.dumps(erste)}, 2)")["pfad"] == "/kasten/2/vorlage"
    # without an answer nothing is sent (fail closed)
    assert node(f"kastenAnfrage({json.dumps(lage)})") is None
    assert node(f"kastenAnfrage({json.dumps({**lage, 'seiten': 'letzte'})})") is None
    # answers of the shared question module lead to the same requests
    k = json.dumps({**lage})
    kontext = json.dumps({"seite": 1, "muster": False, "ohneVorlage": False, "labor": None})
    assert node_mit_fragen(f"kastenAnfrage(kastenAus({k}, {kontext}, {{wofuer: 'nur_hier'}}))")["pfad"] == "/kasten"
    assert node_mit_fragen(
        f"kastenAnfrage(kastenAus({k}, {kontext}, {{wofuer: 'vorlage', jede_folgeseite: 'ja'}}))")["body"] == {
        "kasten": {**lage, "seiten": "folge"}}


def test_fuer_jeden_bericht_meldet_seiten_neu_ansehen():
    assert node('uebernahmeText({"neu_ansehen": [1, 2, 4], "umgestellt": false})') == (
        "Die Vorlage hat den Kasten übernommen. Seite 2, 3 und 5 neu ansehen.")
    assert node('uebernahmeText({"neu_ansehen": [0], "umgestellt": false})') == (
        "Die Vorlage hat den Kasten übernommen. Seite 1 neu ansehen.")
    assert node('uebernahmeText({"neu_ansehen": [], "umgestellt": false})') == (
        "Die Vorlage hat den Kasten übernommen. Keine Seite hat sich verändert.")
    assert node('uebernahmeText({"neu_ansehen": [0], "umgestellt": true})').startswith(
        "Die Vorlage wurde inzwischen geändert.")
    assert node("uebernahmeText(null)") == "Die Vorlage hat den Kasten übernommen. Sieh dir die Seiten noch einmal an."
    source = PDF_JS.read_text(encoding="utf-8")
    assert "uebernahmeText(z.uebernahme)" in source


def test_vorlagen_kasten_erkannt_und_karte():
    seite = {"nr": 1, "flaechen": [
        {"schluessel": "1|kopf", "art": "kopf"}, {"schluessel": "1|kasten|0", "art": "kasten"},
        {"schluessel": "1|kasten|1", "art": "kasten"}, {"schluessel": "1|kasten|2", "art": "kasten"}]}
    z = zustand(extra=[{"nur_seite": 1}, {"nur_seite": 0}])

    def ist(schluessel, zz=z):
        f = next(x for x in seite["flaechen"] if x["schluessel"] == schluessel)
        return node(f"vorlagenKasten({json.dumps(f)}, {json.dumps(seite)}, {json.dumps(zz)})")
    assert ist("1|kasten|0") is True and ist("1|kasten|1") is True
    assert ist("1|kasten|2") is False  # the report box on this page comes last
    assert ist("1|kopf") is False
    assert ist("1|kasten|0", zustand(ohne_vorlage=True, extra=[])) is False  # without template: all "nur hier"
    t = node("vorlagenKastenTexte()")
    assert [k[1] for k in t["knoepfe"]] == ["Nur hier frei lassen", "Ändern"]
    assert t["was"].startswith("Was passiert:") and t["warum"].startswith("Warum:")
    source = PDF_JS.read_text(encoding="utf-8")
    assert "vorlagenKarte(" in source


def test_linie_je_seite_ziehbar():
    s = {"flaechen": [{"art": "kopf", "rechteck": [0, 0, 1, 0.2]}, {"art": "fuss", "rechteck": [0, 0.9, 1, 1]}]}
    assert node(f"linienVonSeite({json.dumps(s)})") == {"kopf": 0.2, "fuss": 0.9}
    assert node('linienVonSeite({"flaechen": []})') == {"kopf": 0, "fuss": 1}
    z = zustand(rand_hier={"1": {"kopf": 0.3, "fuss": 0.85}})
    # the other line of the page keeps its own value "nur hier"
    assert node(f'randBody({json.dumps(z)}, 1, "kopf", 0.15)') == {"seite": 1, "kopf": 0.15, "fuss": 0.85}
    assert node(f'randBody({json.dumps(z)}, 0, "fuss", 1.4)') == {"seite": 0, "kopf": None, "fuss": 1}
    gesperrt = {"items": [{"text": "Hier steht Name oder Geburtsdatum – diese Fläche bleibt schwarz. Bestätige, um "
                                   "sie trotzdem auszuschalten."}]}
    assert node(f"randGesperrt({json.dumps(gesperrt)})") is True
    assert node('randGesperrt({"items": [{"text": "Anderer Fehler"}]})') is False
    assert node("randGesperrt(null)") is False
    rand = node('bestaetigungsTexte("rand")')
    assert rand["titel"] == "Linie wirklich hierhin legen?" and rand["ja"] == "Ja, Linie hierhin"
    assert node('neuGezeichnet("/rand", {"seite": 2}, [])') == 2
    source = PDF_JS.read_text(encoding="utf-8")
    assert 'post("/rand", body)' in source and 'post("/rand", { ...body, bestaetigt: true })' in source
    assert 'bestaetigen("rand")' in source


def test_karte_rand_nicht_erkannt_drei_aktionen():
    from labor_app.pipeline import pdf_fund_text as ft
    texte = ft.rand_nicht_erkannt(0, True, False, True)
    f = {"art": "rand_nicht_erkannt", "schluessel": "rand_nicht_erkannt|0|x", "status": "offen", "seite": 0,
         "bbox": None, "hart": False, **texte}
    a = angebot(f)
    assert [x["art"] for x in a] == ["bestaetigen", "linie_ziehen", "ohne_vorlage"]
    assert [x["text"] for x in a] == ["Kopf hier geprüft", "Linie nur hier ziehen",
                                      "Diesen Bericht ohne Vorlage schwärzen"]
    assert a[2]["pflichtfenster"] is False  # the page's own window (Was passiert / Warum) asks
    assert anfrage(f, a[1]) == {"typ": "linie", "seite": 0}
    assert anfrage({**f, "seite": None}, a[1]) == {"typ": "seiten"}
    assert anfrage(f, a[2]) == {"typ": "ohne_vorlage"}
    # already without a template: no way "out" a second time
    assert [x["art"] for x in angebot(f, {"ohneVorlage": True})] == ["bestaetigen", "linie_ziehen"]
    n = {"art": "beschriftung_nirgends", "schluessel": "beschriftung_nirgends|0|x", "status": "offen",
         "seite": None, "bbox": None, "hart": False, **ft.beschriftung_nirgends("Befund", 0)}
    b = angebot(n)
    assert [x["art"] for x in b] == ["bestaetigen", "kasten_nur_hier"] and b[1]["text"] == "Kasten nur hier ziehen"
    assert anfrage(n, b[1]) == {"typ": "kasten_hier"}


def test_doch_ohne_oder_mit_vorlage_pflichtfenster():
    assert node(f"vorlageWechsel({json.dumps(zustand(muster=False))})") == "ohne"
    assert node(f"vorlageWechsel({json.dumps(zustand(ohne_vorlage=True))})") == "mit"
    assert node(f"vorlageWechsel({json.dumps(zustand(status='freigegeben'))})") is None
    assert node("vorlageWechsel(null)") is None
    ohne = node('vorlageWechselTexte("ohne")')
    assert ohne["knopf"] == "Diesen Bericht doch ohne Vorlage schwärzen"
    mit = node('vorlageWechselTexte("mit")')
    assert mit["knopf"] == "Doch mit Vorlage schwärzen"
    for t in (ohne, mit):
        assert t["absaetze"][0].startswith("Was passiert:") and t["absaetze"][1].startswith("Warum:")
        assert t["ja"] and t["nein"] == "Abbrechen"  # only named choices close the window
    assert "Die Vorlage ändert sich nicht." in ohne["absaetze"][0]
    assert "verworfen" in mit["absaetze"][0]
    source = PDF_JS.read_text(encoding="utf-8")
    assert 'post("/ohne-vorlage", { uebernehmen: true })' in source and 'post("/mit-vorlage", {})' in source
    wechsel = source.split("async function vorlageWechseln(")[1].split("\n  }\n")[0]
    assert "pflichtDialog(" in wechsel


def test_hinweis_nach_neuer_lesung():
    assert node(f"neuGelesenText({json.dumps(zustand(neu_gelesen=True))})") == (
        "Der Bericht wurde neu gelesen. Prüfe deine eigenen Kästen und Linien. Alle Seiten musst du neu ansehen.")
    assert node(f"neuGelesenText({json.dumps(zustand())})") is None
    assert node(f"neuGelesenText({json.dumps(zustand(neu_gelesen=True, status='freigegeben'))})") is None
    source = PDF_JS.read_text(encoding="utf-8")
    assert "neuGelesenText(z)" in source


def test_zustand_behaelt_modus_bei_kurzen_antworten():
    alt = zustand(ohne_vorlage=True, rand_hier={"0": {"kopf": 0.2, "fuss": None}}, passende_vorlagen=["A"])
    kurz = zustand()  # answer of a route that sends only the plain state
    out = node(f'zustandZusammen({json.dumps(alt)}, {json.dumps(kurz)}, "/kasten")')
    assert out["ohne_vorlage"] is True and out["rand_hier"] == {"0": {"kopf": 0.2, "fuss": None}}
    for pfad in ("/rand", "/ohne-vorlage", "/mit-vorlage", ""):
        out = node(f'zustandZusammen({json.dumps(alt)}, {json.dumps(kurz)}, {json.dumps(pfad)})')
        assert "ohne_vorlage" not in out and "rand_hier" not in out, pfad


def test_template_laedt_fragen_und_leiste():
    html = TEMPLATE.read_text(encoding="utf-8")
    assert html.index("/static/kasten_fragen.js") < html.index("/static/pdf_pruefung.js")
    assert '{% include "_ablauf.html" %}' in html


def test_leiste_folgt_der_pruefseite_ohne_neu_laden():
    assert node(f"leistenSchritte({json.dumps(zustand(angesehen=(True, False)))})") == {
        "pruefen": "aktiv", "freigeben": "offen"}
    assert node(f"leistenSchritte({json.dumps(zustand())})") == {"pruefen": "erledigt", "freigeben": "aktiv"}
    assert node(f"leistenSchritte({json.dumps(zustand(status='freigegeben'))})") is None
    assert node("leistenSchritte(null)") is None
    source = PDF_JS.read_text(encoding="utf-8")
    render = source.split("function render()")[1].split("\n  }\n")[0]
    assert "leisteNachziehen();" in render


def test_pruefseite_hinweis_und_box_mit_bildelementen():
    source = PDF_JS.read_text(encoding="utf-8")
    legende = source.split("function pruefLegende()")[1].split("\n  }\n")[0]
    assert 'LG.bahn("bericht", "Nur dieser Bericht"' in legende and 'LG.bahn("vorlage"' in legende
    assert '["linie", "Kopf- und Fußlinie je Seite verschieben", "nur hier"]' in legende
    hinweis = source.split("function hint(what, why, force)")[1].split("\n  }\n")[0]
    assert "pruefLegende()" in hinweis
    assert "pruefLegende()" in source.split("function extras()")[1].split("\n  }\n")[0]
    html = TEMPLATE.read_text(encoding="utf-8")
    assert html.index("/static/legende.js") < html.index("/static/pdf_pruefung.js")
