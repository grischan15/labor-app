import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest


STATIC = Path(__file__).resolve().parents[1] / "src/labor_app/web/static"
SCRIPT = STATIC / "fund_karten.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")


def _run(script):
    result = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(result.stdout.strip().splitlines()[-1])


def node(expression):
    source = SCRIPT.read_text(encoding="utf-8")
    helpers = source.split("// <fund-karten-helfer>")[1].split("// </fund-karten-helfer>")[0]
    return _run(helpers + f"\nconsole.log(JSON.stringify({expression}));")


# Minimal DOM, just enough for fund_karten.js: elements, text, attributes, events, <dialog>.
DOM_SHIM = r"""
class Knoten {
  constructor(tag) { this.tagName = tag ? tag.toUpperCase() : "#text"; this.children = []; this.parent = null;
    this.style = {}; this.attrs = {}; this.listeners = {}; this._text = ""; this.className = ""; this.id = "";
    this.hidden = false; this.disabled = false; this.open = false; this.value = ""; this.calls = []; }
  get textContent() { return this.tagName === "#text" ? this._text : this._text + this.children.map((c) => c.textContent).join(""); }
  set textContent(t) { this._text = String(t); this.children = []; }
  append(...nodes) { nodes.forEach((n) => { if (n.parent) n.remove(); n.parent = this; this.children.push(n); }); }
  replaceWith(n) { const i = this.parent.children.indexOf(this); this.parent.children[i] = n; n.parent = this.parent; this.parent = null; }
  remove() { if (this.parent) { this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null; } }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  dispatch(type) { const ev = { type, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
    (this.listeners[type] || []).forEach((fn) => fn(ev)); return ev; }
  click() { if (!this.disabled) this.dispatch("click"); }
  focus() { this.calls.push("focus"); }
  scrollIntoView() { this.calls.push("scroll"); }
  showModal() { this.open = true; }
  close() { if (this.open) { this.open = false; this.dispatch("close"); } }
  alle(fn, out = []) { this.children.forEach((c) => { if (fn(c)) out.push(c); c.alle(fn, out); }); return out; }
  klasse(k) { return this.alle((c) => (" " + c.className + " ").includes(" " + k + " ")); }
  tag(t) { return this.alle((c) => c.tagName === t.toUpperCase()); }
}
const body = new Knoten("body");
globalThis.document = {
  body,
  createElement: (t) => new Knoten(t),
  createTextNode: (t) => { const n = new Knoten(); n._text = String(t); return n; },
  getElementById: (id) => body.alle((c) => c.id === id)[0] || null,
};
globalThis.window = globalThis;
const warten = () => new Promise((r) => setTimeout(r, 0));
const dialoge = () => body.tag("dialog");
const knoepfe = (n) => n.tag("button");
"""


def dom(body):
    source = SCRIPT.read_text(encoding="utf-8")
    script = DOM_SHIM + source + "\n(async () => {\n" + body + "\n})().then((r) => console.log(JSON.stringify(r)));"
    return _run(script)


def fund(schluessel="0|a", **extra):
    base = dict(schluessel=schluessel, art="schwaerz_treffer", status="offen", seite=0, bbox=[0.1, 0.2, 0.3, 0.4],
                hart=True, stufe="stopp", titel="Seite 1: Ein Nachname ist noch lesbar.",
                was_passiert="Gibst du so frei, kann Claude das auf dem Bild lesen.",
                warum="Claude soll nie wissen, wessen Bericht das ist.",
                aktion=dict(art="kasten_ziehen", text="Kasten darüberlegen", pflichtfenster=False, schritt=None),
                aktionen_weitere=[dict(art="akzeptieren", text="Ist kein Kundendatum", pflichtfenster=True, schritt=None)],
                herkunft=None, gewicht=8)
    base.update(extra)
    return base


def j(value):
    return json.dumps(value, ensure_ascii=False)


# --- pure helpers -------------------------------------------------------------------------------------------

def test_stufe_von_server_und_fallback():
    assert node('stufeVon({status:"offen",stufe:"entscheiden",hart:true})') == "entscheiden"
    assert node('stufeVon({status:"offen",hart:true})') == "stopp"
    assert node('stufeVon({status:"offen",hart:false})') == "entscheiden"
    assert node('stufeVon({hart:true})') == "stopp"  # no status counts as open (fail closed)
    assert node('stufeVon({status:"bestaetigt",stufe:"stopp",hart:true})') == "erledigt"
    assert node('stufeVon({status:"geschwaerzt"})') == "erledigt"
    # an open finding is never shown as done, even if the server says so
    assert node('stufeVon({status:"offen",stufe:"erledigt",hart:true})') == "stopp"
    assert node('stufeVon({status:"offen",stufe:"erledigt"})') == "entscheiden"


def test_sortiert_stopp_entscheiden_erledigt_dann_seite():
    funde = [dict(schluessel="e1", status="bestaetigt", seite=0),
             dict(schluessel="d2", status="offen", stufe="entscheiden", seite=2),
             dict(schluessel="s3", status="offen", stufe="stopp", seite=3),
             dict(schluessel="d0", status="offen", stufe="entscheiden", seite=None),
             dict(schluessel="s1", status="offen", stufe="stopp", seite=1),
             dict(schluessel="d1", status="offen", stufe="entscheiden", seite=1)]
    assert [f["schluessel"] for f in node(f"sortiert({j(funde)})")] == ["s1", "s3", "d0", "d1", "d2", "e1"]
    assert node(f"(() => {{const f={j(funde)}; sortiert(f); return f[0].schluessel;}})()") == "e1"  # not mutated
    assert node("sortiert(null)") == []


def test_zaehlen_nur_offene_zaehlen_als_offen():
    funde = [dict(status="offen", stufe="stopp"), dict(status="offen", stufe="entscheiden"), dict(stufe="entscheiden"),
             dict(status="bestaetigt", stufe="stopp"), dict(status="geschwaerzt")]
    assert node(f"zaehlen({j(funde)})") == {"stopp": 1, "entscheiden": 2, "erledigt": 2, "offen": 3}
    assert node("zaehlen([])") == {"stopp": 0, "entscheiden": 0, "erledigt": 0, "offen": 0}


def test_anker_id_sicher_und_eindeutig():
    assert node('ankerId("0|Nachname|ab12")') == "fund-0_7c_Nachname_7c_ab12"
    keys = ["a|b", "a-b", "a_b", "a b", "a_7c_b", "ä", "a/b", "<x>"]
    ids = node(f"{j(keys)}.map(ankerId)")
    assert len(set(ids)) == len(keys)
    assert all(re.fullmatch(r"fund-[A-Za-z0-9_-]*", i) for i in ids)
    assert node("ankerId(null)") == "fund-"


def test_ueberschrift_und_nummern():
    assert node("ueberschrift([])") == "Alles gut – nichts ist offen."
    assert node('ueberschrift([{status:"bestaetigt"}])') == "Alles gut – nichts ist offen."
    assert node('ueberschrift([{status:"offen"}])') == "1 Ding ist noch zu tun."
    assert node('ueberschrift([{status:"offen"},{status:"offen"},{status:"geschwaerzt"}])') == "2 Dinge sind noch zu tun."
    funde = [dict(schluessel="d", status="offen", stufe="entscheiden", seite=0),
             dict(schluessel="s", status="offen", stufe="stopp", seite=2), dict(schluessel="x", status="bestaetigt")]
    assert node(f"nummern({j(funde)})") == {"s": 1, "d": 2}
    assert node("nummerZeichen(1)") == "①" and node("nummerZeichen(20)") == "⑳" and node("nummerZeichen(21)") == "(21)"


def test_titel_herkunft_und_erledigt_gruppen():
    assert node('titelVon({titel:"Seite 2: X"})') == "Seite 2: X"
    assert node('titelVon({meldung:"Name fehlt",seite:1})') == "Seite 2: Name fehlt"
    assert node('titelVon({meldung:"Name fehlt",seite:null})') == "Name fehlt"
    assert node('herkunftText("anlernen")') == "beim Anlernen bestätigt"
    assert node('herkunftText("pruefseite")') == "auf der Prüfseite bestätigt"
    assert node("herkunftText(null)") == ""
    funde = [dict(schluessel="a", status="geschwaerzt", gewicht=0), dict(schluessel="b", status="bestaetigt", gewicht=3),
             dict(schluessel="c", status="offen", gewicht=8), dict(schluessel="d", status="bestaetigt")]
    g = node(f"erledigtGruppen({j(funde)})")
    assert [f["schluessel"] for f in g["behoben"]] == ["a", "d"]
    assert [f["schluessel"] for f in g["bestaetigt"]] == ["b"]


def test_risiko_stufe_schwellen():
    assert [node(f"risikoStufe({s}, {m})") for s, m in [(0, 0), (1, 1), (3, 3), (4, 2), (7, 5), (8, 3), (5, 8)]] == [
        "kein", "niedrig", "niedrig", "mittel", "mittel", "hoch", "hoch"]
    assert node("stufeNachBestaetigung(null, 3)") == "niedrig"
    assert node("stufeNachBestaetigung(null, 8)") == "hoch"
    assert node('stufeNachBestaetigung({stufe:"niedrig",summe:2,posten:[{gewicht:2}]}, 3)') == "mittel"
    assert node('stufeNachBestaetigung({stufe:"hoch",summe:8,posten:[{gewicht:8}]}, 1)') == "hoch"


def test_plakette_text():
    assert node('plaketteText({stufe:"kein",summe:0,posten:[]})') is None
    assert node("plaketteText(null)") is None
    assert node('plaketteText({stufe:"niedrig",summe:1,posten:[{gewicht:1}]})') == "Risiko: niedrig · 1 Punkt bestätigt"
    assert node('plaketteText({stufe:"hoch",summe:13,posten:[{gewicht:8},{gewicht:5}]})') == "Risiko: hoch · 2 Punkte bestätigt"


def test_bbox_und_datum():
    assert node("bboxVon({bbox:[0.3,0.4,0.1,0.2]})") == {"x0": 0.1, "y0": 0.2, "x1": 0.3, "y1": 0.4}
    assert node("bboxVon({bbox:{x0:-1,y0:0,x1:2,y1:0.5}})") == {"x0": 0, "y0": 0, "x1": 1, "y1": 0.5}
    for bad in ["{}", "{bbox:null}", "{bbox:[0,0,0,1]}", "{bbox:[0,0,1]}", '{bbox:[0,0,"1",1]}', "{bbox:[NaN,0,1,1]}"]:
        assert node(f"bboxVon({bad})") is None, bad
    assert node('datumGueltig("03.11.2026")') is True and node('datumGueltig(" 29.02.2024 ")') is True
    for bad in ["31.02.2026", "3.11.2026", "2026-11-03", "", "03.13.2026", "01.01.1800"]:
        assert node(f"datumGueltig({j(bad)})") is False, bad


# --- DOM ----------------------------------------------------------------------------------------------------

def test_window_fund_karten_api():
    keys = dom("return Object.keys(window.FundKarten);")
    for k in ["zusammenfassung", "karte", "markierung", "risikoPlakette", "risikoFenster",
              "stufeVon", "sortiert", "zaehlen", "ankerId"]:
        assert k in keys


def test_zusammenfassung_alles_gut():
    r = dom(f"""
      const z = FundKarten.zusammenfassung({j([fund(status="geschwaerzt", gewicht=0)])}, {{stufe:"kein",summe:0,posten:[]}});
      return {{kopf: z.tag("h2")[0].textContent, links: z.tag("a").length, gruppen: z.klasse("fk-gruppe").length}};
    """)
    assert r == {"kopf": "Alles gut – nichts ist offen.", "links": 0, "gruppen": 0}


def test_zusammenfassung_gruppen_sprung_und_erledigt():
    funde = [fund("1|b", stufe="entscheiden", hart=False, titel="Seite 2: Beschriftung fehlt.", seite=1),
             fund("0|a"),
             fund("x|ok", status="geschwaerzt", gewicht=0, titel="Name liegt unter Schwarz"),
             fund("x|ant", status="bestaetigt", gewicht=3, herkunft="anlernen", titel="Name anders geschrieben"),
             fund("x|pr", status="bestaetigt", gewicht=1, herkunft="pruefseite", titel="Kasten sitzt richtig")]
    r = dom(f"""
      const z = FundKarten.zusammenfassung({j(funde)}, {{stufe:"niedrig",summe:4,posten:[]}});
      const gruppen = z.klasse("fk-gruppe").map((g) => g.className + " :: " + g.textContent);
      const erledigt = z.klasse("fk-erledigt")[0];
      return {{kopf: z.tag("h2")[0].textContent, gruppen,
               links: z.tag("a").map((a) => a.href), erledigtOffen: erledigt.open, erledigtTag: erledigt.tagName,
               erledigt: erledigt.tag("li").map((li) => li.textContent), erledigtText: erledigt.textContent}};
    """)
    assert r["kopf"] == "2 Dinge sind noch zu tun."
    assert "fk-gruppe-stopp" in r["gruppen"][0] and "Stopp (1)" in r["gruppen"][0]
    assert "①" in r["gruppen"][0] and "Seite 1: Ein Nachname ist noch lesbar." in r["gruppen"][0]
    assert "fk-gruppe-entscheiden" in r["gruppen"][1] and "Bitte entscheiden (1)" in r["gruppen"][1] and "②" in r["gruppen"][1]
    assert r["links"] == ["#fund-0_7c_a", "#fund-1_7c_b"]
    assert r["erledigtTag"] == "DETAILS" and r["erledigtOffen"] is False
    assert r["erledigt"] == ["✓ Name liegt unter Schwarz", "✓ Name anders geschrieben – beim Anlernen bestätigt",
                             "✓ Kasten sitzt richtig – auf der Prüfseite bestätigt"]
    assert "Behoben" in r["erledigtText"] and "Auf deine Prüfung bestätigt (2)" in r["erledigtText"]
    assert "Risiko: niedrig" in r["erledigtText"]
    # nothing open ever lands in the done group
    assert "Ein Nachname" not in r["erledigtText"] and "Beschriftung" not in r["erledigtText"]


def test_sprunglink_scrollt_und_fokussiert_karte():
    r = dom(f"""
      const f = {j(fund())};
      const k = FundKarten.karte(f, {{}});
      const z = FundKarten.zusammenfassung([f], null);
      document.body.append(z, k);
      z.tag("a")[0].click();
      return {{id: k.id, calls: k.calls, tab: k.tabIndex}};
    """)
    assert r == {"id": "fund-0_7c_a", "calls": ["scroll", "focus"], "tab": -1}


def test_karte_stopp_aufbau_und_aktion():
    r = dom(f"""
      const aufrufe = [];
      const k = FundKarten.karte({j(fund())}, {{ nummer: 1, onAktion: (f, a) => aufrufe.push([f.schluessel, a.art]) }});
      document.body.append(k);
      const b = knoepfe(k);
      b[0].click();
      await warten();
      return {{cls: k.className, tag: k.tagName, etikett: k.klasse("fk-etikett")[0].textContent,
               titel: k.tag("h3")[0].textContent, text: k.textContent,
               knoepfe: b.map((x) => [x.textContent, x.className, x.type]), aufrufe, dialoge: dialoge().length}};
    """)
    assert r["tag"] == "ARTICLE" and "fk-stopp" in r["cls"]
    assert r["etikett"] == "Stopp" and r["titel"] == "Seite 1: Ein Nachname ist noch lesbar."
    assert "Was passiert: Gibst du so frei" in r["text"] and "Warum: Claude soll nie wissen" in r["text"]
    assert "①" in r["text"]
    assert r["knoepfe"] == [["Kasten darüberlegen", "fk-haupt", "button"], ["Ist kein Kundendatum", "zweitrangig", "button"]]
    assert r["aufrufe"] == [["0|a", "kasten_ziehen"]] and r["dialoge"] == 0
    assert "Bestätigst du, zählt das für den Risikowert: hoch." in r["text"]


def test_karte_pflichtfenster_erst_bestaetigen_dann_aktion():
    r = dom(f"""
      const aufrufe = [];
      const k = FundKarten.karte({j(fund())}, {{ onAktion: (f, a) => aufrufe.push(a.art) }});
      document.body.append(k);
      knoepfe(k)[1].click();
      await warten();
      const d = dialoge()[0];
      const vorher = aufrufe.length;
      const esc = d.dispatch("cancel");
      const text = d.textContent, offen = d.open;
      const wahl = knoepfe(d).map((x) => x.textContent);
      knoepfe(d)[1].click();  // Abbrechen
      await warten();
      const nachAbbruch = aufrufe.length, weg = dialoge().length;
      knoepfe(k)[1].click();
      await warten();
      knoepfe(dialoge()[0])[0].click();  // confirm
      await warten(); await warten();
      return {{vorher, escVerhindert: esc.defaultPrevented, offen, text, wahl, nachAbbruch, weg, aufrufe,
               modal: d.attrs.closedby}};
    """)
    assert r["vorher"] == 0 and r["escVerhindert"] is True and r["offen"] is True and r["modal"] == "none"
    assert r["text"].startswith("Wirklich so an Claude geben?")
    assert "Zählt für den Risikowert: hoch." in r["text"] and "Warum: Claude soll nie wissen" in r["text"]
    assert r["wahl"] == ["Ist kein Kundendatum", "Abbrechen"]
    assert r["nachAbbruch"] == 0 and r["weg"] == 0
    assert r["aufrufe"] == ["akzeptieren"]


def test_karte_ohne_gewicht_kein_risiko_hinweis_und_entscheiden_ocker():
    f = fund(stufe="entscheiden", hart=False, gewicht=0,
             aktion=dict(art="bestaetigen", text="Kasten sitzt richtig", pflichtfenster=True), aktionen_weitere=[])
    r = dom(f"""
      const k = FundKarten.karte({j(f)}, {{}});
      document.body.append(k);
      knoepfe(k)[0].click();
      await warten();
      return {{cls: k.className, etikett: k.klasse("fk-etikett")[0].textContent, text: k.textContent,
               fenster: dialoge()[0].textContent}};
    """)
    assert "fk-entscheiden" in r["cls"] and r["etikett"] == "Bitte entscheiden"
    assert "Risikowert" not in r["text"] and "Risikowert" not in r["fenster"]
    assert r["fenster"].startswith("Wirklich: „Kasten sitzt richtig“?")


def test_karte_sperrt_knoepfe_waehrend_aktion():
    r = dom(f"""
      let fertig;
      const k = FundKarten.karte({j(fund())}, {{ onAktion: () => new Promise((res) => {{ fertig = res; }}) }});
      knoepfe(k)[0].click();
      await warten();
      const waehrend = knoepfe(k).map((b) => b.disabled);
      fertig(); await warten(); await warten();
      return {{waehrend, danach: knoepfe(k).map((b) => b.disabled)}};
    """)
    assert r == {"waehrend": [True, True], "danach": [False, False]}


def test_karte_erledigt_gruen_zugeklappt_ohne_knopf():
    r = dom(f"""
      const k = FundKarten.karte({j(fund(status="bestaetigt", herkunft="pruefseite", titel="Seite 3: Kasten sitzt richtig"))}, {{}});
      return {{tag: k.tagName, cls: k.className, open: k.open, summary: k.tag("summary")[0].textContent,
               knoepfe: knoepfe(k).length, id: k.id}};
    """)
    assert r["tag"] == "DETAILS" and "fk-erledigt-karte" in r["cls"] and r["open"] is False
    assert r["summary"] == "✓ Seite 3: Kasten sitzt richtig – auf der Prüfseite bestätigt"
    assert r["knoepfe"] == 0 and r["id"] == "fund-0_7c_a"


def test_karte_ohne_aktion_sagt_es():
    r = dom(f"""
      const k = FundKarten.karte({j(fund(aktion=None, aktionen_weitere=[]))}, {{}});
      return {{knoepfe: knoepfe(k).length, text: k.textContent}};
    """)
    assert r["knoepfe"] == 0 and "Für diesen Punkt fehlt ein Knopf" in r["text"]


def test_karte_probendatum_eintippen():
    f = fund(art="probendatum", stufe="entscheiden", hart=False, seite=None, bbox=None, gewicht=0,
             aktion=dict(art="probendatum_eintippen", text="Übernehmen", pflichtfenster=False), aktionen_weitere=[])
    r = dom(f"""
      const aufrufe = [];
      const k = FundKarten.karte({j(f)}, {{ onAktion: (f, a, extra) => aufrufe.push([a.art, extra]) }});
      const input = k.tag("input")[0], b = knoepfe(k)[0], fehler = k.klasse("fk-fehler")[0];
      input.value = "31.02.2026"; b.click(); await warten();
      const falsch = [aufrufe.length, fehler.hidden, fehler.textContent];
      input.value = " 03.11.2026 "; b.click(); await warten();
      return {{falsch, aufrufe, platzhalter: input.placeholder, versteckt: fehler.hidden}};
    """)
    assert r["falsch"][0] == 0 and r["falsch"][1] is False and "TT.MM.JJJJ" in r["falsch"][2]
    assert r["aufrufe"] == [["probendatum_eintippen", {"wert": "03.11.2026"}]]
    assert r["platzhalter"] == "TT.MM.JJJJ" and r["versteckt"] is True


def test_daten_nur_als_text():
    boese = '<img src=x onerror="alert(1)">'
    r = dom(f"""
      const k = FundKarten.karte({j(fund(titel=boese, was_passiert=boese))}, {{}});
      return k.tag("h3")[0].textContent;
    """)
    assert r == boese
    source = SCRIPT.read_text(encoding="utf-8")
    assert "innerHTML" not in source and "insertAdjacentHTML" not in source and "outerHTML" not in source


def test_markierung_rahmen_und_klick_zur_karte():
    r = dom(f"""
      const f = {j(fund(bbox=[0.1, 0.2, 0.35, 0.3]))};
      const k = FundKarten.karte(f, {{}});
      document.body.append(k);
      const m = FundKarten.markierung(f, 2);
      knoepfe(m)[0].click();
      return {{cls: m.className, style: m.style, nr: knoepfe(m)[0].textContent, calls: k.calls,
               ohne: FundKarten.markierung({j(fund(bbox=None))}, 1), erledigt: FundKarten.markierung({j(fund(status="geschwaerzt"))}).className}};
    """)
    assert r["cls"] == "fk-marke fk-marke-stopp" and r["nr"] == "②"
    assert r["style"] == {"left": "10%", "top": "20%", "width": f"{(0.35 - 0.1) * 100}%", "height": f"{(0.3 - 0.2) * 100}%"}
    assert r["calls"] == ["scroll", "focus"]
    assert r["ohne"] is None and r["erledigt"] == "fk-marke fk-marke-erledigt"


def test_risiko_plakette():
    posten = [dict(art="schwaerz_treffer", titel="Seite 1: Ein Nachname war lesbar", gewicht=8, seite=0, schluessel="a",
                   wo="pruefseite"),
              dict(art="name_schreibweise", titel="Name anders geschrieben", gewicht=3, seite=None, schluessel="b",
                   wo="anlernen")]
    r = dom(f"""
      const p = FundKarten.risikoPlakette({{stufe:"hoch",summe:11,posten:{j(posten)}}});
      const b = knoepfe(p)[0], liste = p.tag("ul")[0];
      const vorher = [liste.hidden, b.attrs["aria-expanded"]];
      b.click();
      return {{cls: p.className, text: b.textContent, vorher, nachher: [liste.hidden, b.attrs["aria-expanded"]],
               posten: liste.tag("li").map((li) => li.textContent),
               kein: FundKarten.risikoPlakette({{stufe:"kein",summe:0,posten:[]}}), leer: FundKarten.risikoPlakette(null)}};
    """)
    assert r["cls"] == "fk-plakette fk-risiko-hoch" and r["text"] == "Risiko: hoch · 2 Punkte bestätigt"
    assert r["vorher"] == [True, "false"] and r["nachher"] == [False, "true"]
    assert r["posten"] == ["Seite 1: Ein Nachname war lesbar – auf der Prüfseite bestätigt",
                           "Name anders geschrieben – beim Anlernen bestätigt"]
    assert r["kein"] is None and r["leer"] is None


def test_risiko_fenster_nur_bei_hoch():
    r = dom("""
      const a = await FundKarten.risikoFenster({stufe:"mittel",summe:5,posten:[]});
      const b = await FundKarten.risikoFenster(null);
      return [a, b, dialoge().length];
    """)
    assert r == [True, True, 0]


def test_risiko_fenster_hoch_pflicht_und_wahl():
    posten = [dict(art="schwaerz_treffer", titel="Seite 1: Ein Nachname war lesbar", gewicht=8, seite=0,
                   schluessel="0|a", wo="pruefseite"),
              dict(art="name_fehlt", titel="Name steht nicht drin", gewicht=1, seite=None, schluessel="n", wo="anlernen")]
    r = dom(f"""
      const risiko = {{stufe:"hoch",summe:9,posten:{j(posten)}}};
      const k = FundKarten.karte({j(fund(status="bestaetigt"))}, {{}});
      document.body.append(k);
      const p1 = FundKarten.risikoFenster(risiko);
      await warten();
      const d = dialoge()[0];
      const esc = d.dispatch("cancel");
      const info = {{text: d.textContent, wahl: knoepfe(d).map((b) => [b.textContent, b.className]), offen: d.open,
                     esc: esc.defaultPrevented, posten: d.tag("li").map((li) => li.textContent)}};
      knoepfe(d)[0].click();
      const nein = await p1;
      const p2 = FundKarten.risikoFenster(risiko);
      await warten();
      knoepfe(dialoge()[0])[1].click();
      const ja = await p2;
      return {{...info, nein, ja, karte: k.calls, open: k.open, rest: dialoge().length}};
    """)
    assert r["text"].startswith("Du gibst frei mit Risiko hoch.")
    assert "Das hast du auf deine eigene Prüfung bestätigt:" in r["text"]
    assert "Was passiert: Die App legt das PDF so in den Ordner, den Claude sieht." in r["text"]
    assert "Warum die Rückfrage:" in r["text"]
    assert r["posten"] == ["Seite 1: Ein Nachname war lesbar", "Name steht nicht drin"]
    assert r["wahl"] == [["Noch einmal ansehen", ""], ["Trotzdem freigeben", "zweitrangig"]]
    assert r["offen"] is True and r["esc"] is True
    assert r["nein"] is False and r["ja"] is True and r["rest"] == 0
    # "Noch einmal ansehen" jumps to the heaviest item and opens its collapsed card
    assert r["karte"] == ["scroll", "focus"] and r["open"] is True


def test_risiko_fenster_sagt_nichts_ueber_vermerk_an_claude():
    # decision 6 of the plan: the "assignment confirmed by hand" note stays local, it never goes to Claude
    source = SCRIPT.read_text(encoding="utf-8")
    assert "Zuordnung von Hand bestätigt" not in source
    assert "Hinweise dauerhaft ausblenden" not in source  # mandatory windows have no hide tick


# --- CSS ----------------------------------------------------------------------------------------------------

def _block():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert "/* fund-karten" in css
    # the flow rail block appended later (T3, own reduced-motion rule) is not part of the finding cards
    return css.split("/* fund-karten", 1)[1].split("\n/* ablauf-leiste", 1)[0]


def test_css_block_am_ende_ruhig_und_kantig():
    block = _block()
    for cls in [".fk-karte", ".fk-stopp", ".fk-entscheiden", ".fk-erledigt-karte", ".fk-marke", ".fk-marke-nr",
                ".fk-plakette", ".fk-risiko-hoch", ".fk-risiko-mittel", ".fk-zusammenfassung", ".fk-fenster"]:
        assert cls in block, cls
    for verboten in ["gradient", "animation", "transition", "@keyframes", "box-shadow"]:
        assert verboten not in block, verboten
    radien = re.findall(r"border-radius:\s*([^;]+);", block)
    assert radien and all(r.strip() == "var(--radius)" for r in radien)
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", block)  # colours only from tokens (light + dark)
    regel = lambda sel: re.search(re.escape(sel) + r"\s*\{([^}]*)\}", block).group(1)
    assert "min-height: 48px" in regel(".fk-marke-nr") and "min-width: 48px" in regel(".fk-marke-nr")
    assert "background: transparent" in regel(".fk-marke") and "pointer-events: none" in regel(".fk-marke")
    assert "min-height: 48px" in regel(".fk-plakette-knopf") and "min-height: 48px" in regel(".fk-sprung")
    assert "border: 2px solid var(--fehler)" in regel(".fk-karte.fk-stopp")
    assert "@media (max-width: 600px)" in block


def test_karten_spruenge_zeigen_auf_die_schritte_des_schwaerz_assistenten():
    # Wizard steps (spec 2026-11-20): 1 Seiten einteilen, 2 Was muss weg, 3 Daten antippen, 4 Benennen, 5 Ergebnis.
    # A card jumps back to step 2 (draw a box) or 3 (tap a date); "Benennen" and "Ergebnis" are never a jump target.
    text = (STATIC.parents[1] / "pipeline/pdf_fund_text.py").read_text(encoding="utf-8")
    ziele = {int(n) for n in re.findall(r"schritt=(\d)", text)}
    erwaehnt = {int(n) for n in re.findall(r"Schritt (\d)", text)}
    assert ziele == {2, 3} and erwaehnt <= {2, 3}
    wizard = (STATIC / "schwaerz.js").read_text(encoding="utf-8")
    # back from step 2 to the result: step 5, never the old number 4
    assert "zurueck: 5" in wizard and "ziel.zurueck === 5" in wizard and "zurueck: 4" not in wizard
    assert "wizard step 5" in SCRIPT.read_text(encoding="utf-8").splitlines()[0]


def test_fenster_der_neuen_aktionen():
    # "Diesen Bericht ohne Vorlage schwaerzen" explains the switch itself (Was passiert / Warum), not the check point
    fund = {"titel": "Seite 1: Kopf nicht erkannt.", "was_passiert": "W", "warum": "X", "hart": False}
    aktion = {"art": "ohne_vorlage", "text": "Diesen Bericht ohne Vorlage schwärzen", "pflichtfenster": True}
    t = node(f"fensterTexte({json.dumps(fund)}, {json.dumps(aktion)})")
    assert t["titel"] == "Diesen Bericht ohne Vorlage schwärzen?"
    assert [a[0] for a in t["absaetze"]] == ["Was passiert:", "Warum:"]
    assert "Die Vorlage ändert sich nicht." in t["absaetze"][0][1]
    # every other action keeps the window of its check point
    andere = node(f"fensterTexte({json.dumps({**fund, 'hart': True})}, "
                  f"{json.dumps({'art': 'akzeptieren', 'text': 'Ist kein Kundendatum'})})")
    assert andere["titel"] == "Wirklich so an Claude geben?"
    assert andere["absaetze"] == [[None, "Seite 1: Kopf nicht erkannt."], ["Was passiert:", "W"], ["Warum:", "X"]]
    weich = node(f"fensterTexte({json.dumps(fund)}, {json.dumps({'art': 'bestaetigen', 'text': 'Kopf hier geprüft'})})")
    assert weich["titel"] == "Wirklich: „Kopf hier geprüft“?"
    source = SCRIPT.read_text(encoding="utf-8")
    assert "fensterTexte(fund, aktion)" in source
