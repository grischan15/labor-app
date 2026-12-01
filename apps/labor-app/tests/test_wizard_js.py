import json
import shutil
import subprocess
from pathlib import Path

import pytest


WIZARD_JS = Path(__file__).resolve().parents[1] / "src/labor_app/web/static/wizard.js"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")


def node(expression):
    source = WIZARD_JS.read_text(encoding="utf-8")
    helpers = source.split("// <wizard-helfer>")[1].split("// </wizard-helfer>")[0]
    result = subprocess.run(
        ["node", "-e", helpers + f"\nconsole.log(JSON.stringify({expression}));"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(result.stdout)


def strip(page=0, label="tabellen", **extra):
    return dict(seite=page, y_von=0, y_bis=1, etikett=label, **extra)


def test_streifen_teilen_und_loeschen():
    original = [strip(neu=True), strip(1)]
    divided = node(f"streifenTeilen({json.dumps(original)}, 0, 0.4)")
    assert divided == [dict(strip(neu=True), y_bis=0.4),
                       dict(strip(label="text"), y_von=0.4), strip(1)]
    assert node(f"streifenLinieLoeschen({json.dumps(divided)}, 0, 0.4)") == original
    for y in [0, 1, -0.1, 1.1]:
        assert node(f"streifenTeilen({json.dumps(original)}, 0, {y})") == original


def test_abschnitte_wie_server():
    assert node("abschnitte([])") == []
    strips = [strip(), strip(1), strip(2, "grafik"), strip(3), strip(4, neu=True), strip(5, "text")]
    assert node(f"abschnitte({json.dumps(strips)})") == [
        {"etikett": "tabellen", "streifen": strips[:2], "tabelle": 0},
        {"etikett": "grafik", "streifen": strips[2:3], "tabelle": None},
        {"etikett": "tabellen", "streifen": strips[3:4], "tabelle": 1},
        {"etikett": "tabellen", "streifen": strips[4:5], "tabelle": 2},
        {"etikett": "text", "streifen": strips[5:], "tabelle": None},
    ]
    mixed = [dict(strip(), y_bis=0.4), dict(strip(label="text"), y_von=0.4), strip(1, "text")]
    assert [len(s["streifen"]) for s in node(f"abschnitte({json.dumps(mixed)})")] == [1, 2]


def test_spalten_etikett():
    assert node('spaltenEtikett(2, "einheit")') == "3 · Einheit ▾"
    assert node("spaltenEtikett(2, null)") == "Spalte 3 ▾"
    assert node('spaltenEtikett(0, "ignorieren")') == "1 · weglassen ▾"


def test_offene_spalten():
    assert node('offeneSpalten([{rollen:["parameter",null,"wert"]},{rollen:[null,"ignorieren",null]}])') == [
        [0, 1], [1, 0], [1, 2]]
    assert node("offeneSpalten([])") == []


def test_grenze_loeschen_behaelt_rollen():
    assert node('grenzeLoeschen([0,.3,.5,1],["parameter","ignorieren","wert"],1)') == {
        "grenzen": [0, 0.5, 1], "rollen": ["parameter", "wert"]}
    assert node('grenzeLoeschen([0,.3,.5,1],["ignorieren","einheit","wert"],1)') == {
        "grenzen": [0, 0.5, 1], "rollen": ["einheit", "wert"]}
    assert node('grenzeLoeschen([0,.5,1],["parameter","wert"],0)') == {
        "grenzen": [0, 0.5, 1], "rollen": ["parameter", "wert"]}


def test_grenze_einfuegen_behaelt_rollen():
    assert node('grenzeEinfuegen([0,.3,.5,.7,1],["parameter","wert","einheit","referenz"],.4)') == {
        "grenzen": [0, .3, .4, .5, .7, 1],
        "rollen": ["parameter", "wert", "ignorieren", "einheit", "referenz"]}
    assert node('grenzeEinfuegen([0,.3,1],["parameter","wert"],.302)') == {
        "grenzen": [0, .3, 1], "rollen": ["parameter", "wert"]}


# A small DOM double exercises browser event flow and the HTTP contract without
# adding a browser dependency. All document text and responses are synthetic.
BROWSER = r"""
const assert = require('node:assert/strict');
class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.events = {};
    this.style = {}; this.dataset = {}; this.attrs = {}; this.textContent = ''; }
  append(...nodes) { for (const n of nodes) if (n instanceof Element) { n.parent = this; this.children.push(n); } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  addEventListener(name, callback) { (this.events[name] ||= []).push(callback); }
  dispatch(name, extra = {}) { this.fire(name, { target: this, preventDefault() {}, ...extra }); }
  fire(name, event) { for (const fn of this.events[name] || []) fn(event);
    if (name === 'click' && this.parent) this.parent.fire(name, event); }
  closest(selector) { const attr = selector.slice(1, -1).replace('data-', '');
    for (let n = this; n; n = n.parent) if (n.dataset && n.dataset[attr] !== undefined) return n;
    return null; }
  setAttribute(k, v) { this.attrs[k] = v; }
  querySelector(selector) { return descendants(this).find((n) => selector.startsWith('.')
    ? (n.className || '').split(' ').includes(selector.slice(1)) : n.tagName.toLowerCase() === selector); }
  after(node) { this.parent.append(node); }
  remove() { this.parent.children = this.parent.children.filter((n) => n !== this); }
  focus() { document.activeElement = this; }
  showModal() { this.open = true; }
  close() { this.open = false; }
  get firstElementChild() { return this.children[0]; }
}
function descendants(n) { return n.children.flatMap((c) => [c, ...descendants(c)]); }
const host = new Element('div'); host.id = 'wizard'; host.dataset = { dokument: '7', schritt: '1' };
for (const id of ['wz-schritte','wz-fehler','wz-inhalt','wz-zurueck','wz-weiter','wz-tipps-aus','wz-hinweis']) {
  const n = new Element('div'); n.id = id; host.append(n);
}
global.document = { createElement: (tag) => new Element(tag),
  getElementById: (id) => [host, ...descendants(host)].find((n) => n.id === id) };
global.window = { location: {} };
const store = new Map();
global.sessionStorage = { getItem: (k) => store.has(k) ? store.get(k) : null,
  setItem: (k, v) => { store.set(k, String(v)); }, removeItem: (k) => { store.delete(k); } };
global.funde = [];
const saveAnswers = [];
const calls = [];
const proposal = { grenzen: [0,.4,.65,1], rollen: ['parameter',null,'wert'] };
const initial = {
  seiten: [0,1].map((i) => ({nr:i+1,bild:'/synthetic.png',boxen:[
    {x0:.1,y0:.2,x1:.5,y1:.23,text:'Probenahme: 12.03.2025'},
    {x0:.1,y0:.3,x1:.5,y1:.33,text:'geb.: 01.02.1990'}]})),
  einteilung: {streifen:[0,1].map((i) => ({seite:i,y_von:0,y_bis:1,etikett:'tabellen'})),
    kopf:{erste:.1,folge:.05,folge_ohne_kopf:[]},fuss:.95,tabellen:[proposal],
    felder:{probendatum:null,geburtsdatum:null},labor:'Testlabor',name:'Testlabor Standard',
    erkennungsmerkmal:['Testlabor'],fussnoten:false},
  aus_vorlage:false,feinarbeit:false,freigegeben:false };
global.fetch = async (url, options) => {
  const body = options?.body ? JSON.parse(options.body) : null;
  calls.push({url,body});
  let result = initial;
  if (url.endsWith('/spalten')) {
    const count = abschnitte(body.einteilung.streifen).filter((a) => a.etikett === 'tabellen').length;
    result = {tabellen: Array.from({length:count}, () => structuredClone(proposal))};
  }
  if (url.endsWith('/pruefen')) result = {hinweise:[], funde: global.funde};
  if (url.endsWith('/feld-pruefen')) result = tapCheck(body);
  if (url.endsWith('/speichern')) {
    if (saveAnswers.length) return {ok:false,status:409,json:async () => structuredClone(saveAnswers.shift())};
    result = {weiter:'/dokumente/7'};
  }
  return {ok:true,json:async () => structuredClone(result),text:async () => '<p>Synthetische Vorschau</p>'};
};
global.kundeGeburtsdatum = '01.02.1990';
function tapCheck(body) {
  const box = initial.seiten[body.punkt.seite].boxen.find((b) => b.x0 <= body.punkt.x && body.punkt.x <= b.x1
    && b.y0 <= body.punkt.y && body.punkt.y <= b.y1);
  const datum = ((box && box.text) || '').match(/\d{2}\.\d{2}\.\d{4}/)?.[0] || null;
  const p = (art, aktionen) => ({art, stufe: 'stopp', titel: 'Titel ' + art, was_passiert: 'Folge', warum: 'Grund',
    aktionen: aktionen.map(([a, t]) => ({art: a, text: t}))});
  const pruefungen = [];
  if (!datum) pruefungen.push(p('kein_datum', [['anderes_feld', 'Anderes Feld wählen']]));
  else if (body.rolle === 'geburtsdatum' && datum !== global.kundeGeburtsdatum) pruefungen.push(p('geburtsdatum_abweichend', [
    ['bericht_entfernen', 'Falscher Kunde – Bericht hier entfernen'], ['anderes_feld', 'Falsches Datum angetippt – anderes wählen'],
    ['labor_vertippt', 'Der Kunde stimmt – das Labor hat sich vertippt …']]));
  else if (body.rolle !== 'geburtsdatum' && datum === global.kundeGeburtsdatum)
    pruefungen.push(p(body.rolle + '_wie_geburtsdatum', [['anderes_feld', 'Anderes Datum antippen']]));
  const antwort = {text: box ? box.text : '', datum, pruefungen, kunden_id: 'KD-TEST'};
  if (pruefungen[0]?.art === 'geburtsdatum_abweichend')
    antwort.kunde = {geburtsdatum: global.kundeGeburtsdatum, name: 'Erika Beispiel'};
  return antwort;
}
const submitted = [];
Element.prototype.submit = function () { submitted.push(this); };
async function skipBirth() { await click('Dieses Labor druckt kein Geburtsdatum'); await click('Stimmt, kein Geburtsdatum'); }
const settle = async () => { for (let i=0;i<12;i++) await new Promise(setImmediate); };
function named(text) { const n = descendants(host).find((n) => n.tagName === 'BUTTON' && n.textContent === text);
  assert.ok(n, 'Missing button: ' + text); return n; }
async function click(text) { const n = named(text); assert.ok(!n.disabled, 'Disabled: '+text); n.dispatch('click'); await settle(); }
async function toFive() {
  await clickId('wz-weiter'); await clickId('wz-weiter');
  if (descendants(host).some(n => n.tagName === 'BUTTON' && n.textContent === 'Spalte 2 ▾')) {
    await click('Spalte 2 ▾'); await click('Einheit');
  }
  await clickId('wz-weiter');
  await click('Probenahme: 12.03.2025'); await click('Stimmt – weiter');
  await skipBirth(); await click('Steht nicht im Bericht');
}
function fundKnopf(data) {
  const b = new Element('button'); b.dataset = data; document.getElementById('wz-vorschau').append(b); return b;
}
async function clickId(id) { document.getElementById(id).dispatch('click'); await settle(); }
"""


def browser(scenario, setup=""):
    source = WIZARD_JS.read_text(encoding="utf-8")
    script = BROWSER + "\n" + setup + "\n" + source + "\n(async () => { await settle();\n" + scenario + "\n})().catch(e => {console.error(e);process.exitCode=1;});"
    result = subprocess.run(["node"], input=script, capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr[:1500]


def test_wizard_flow_preserves_columns_and_checks_before_save():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.equal(calls.filter(c => c.url.endsWith('/spalten')).length, 1);
      await click('Spalte 2 ▾'); await click('Einheit');
      await clickId('wz-zurueck'); await clickId('wz-weiter');
      assert.equal(calls.filter(c => c.url.endsWith('/spalten')).length, 2);
      named('2 · Einheit ▾');
      await clickId('wz-weiter');
      await click('Probenahme: 12.03.2025');
      assert.equal(named('Probenahme: 12.03.2025').attrs['aria-pressed'], 'true');
      assert.ok(descendants(host).some(n => n.textContent === 'Gelesen – Probendatum: 12.03.2025'));
      await click('Stimmt – weiter'); await skipBirth();
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Befunddatum')));
      await click('Steht nicht im Bericht');
      assert.match(document.getElementById('wz-vorschau').innerHTML, /Synthetische Vorschau/);
      const input = descendants(host).find(n => n.tagName === 'INPUT');
      input.value = 'Neues Testlabor'; input.dispatch('input');
      await click('Als Vorlage speichern');
      assert.equal(window.location.href, '/dokumente/7');
      assert.equal(calls.filter(c => c.url.endsWith('/pruefen')).length, 2);
      const saved = calls.at(-1).body;
      assert.equal(saved.einteilung.labor, 'Neues Testlabor');
      assert.equal(saved.einmalig, false);
      assert.equal(saved.einteilung.tabellen[0].rollen[1], 'einheit');
      assert.equal(saved.einteilung.felder.probendatum.seite, 0);
      assert.equal(saved.einteilung.felder.geburtsdatum, null);
      assert.equal(saved.einteilung.felder.befunddatum, null);
    """)


def test_open_column_requires_explicit_confirmation():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.ok(descendants(host).some(n => n.textContent === 'Spalte 2 hat noch keine Bedeutung. Weglassen?'));
      await click('Bedeutung wählen');
      named('Spalte 2 ▾');
      assert.ok(!calls.some(c => c.url.endsWith('/pruefen')));
      await clickId('wz-weiter'); await click('Ja, weglassen');
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Datum, an dem die Probe genommen wurde.')));
    """)


def test_new_table_section_keeps_previous_column_edits():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      await click('Spalte 2 ▾'); await click('Einheit');
      await click('Nächste Tabellenseite ansehen'); await click('Ab dieser Seite andere Spalten');
      named('2 · Einheit ▾'); named('Spalte 2 ▾');
      const request = calls.filter(c => c.url.endsWith('/spalten')).at(-1);
      assert.equal(request.body.einteilung.streifen[1].neu, true);
    """)


def test_text_only_report_skips_table_step():
    # Start with the normal response, then choose text for both pages.
    browser(r"""
      for (let i=1;i<=2;i++) { await click(`Seite ${i} · Tabellen ▾`); await click('Erklärtext'); }
      await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.ok(!calls.some(c => c.url.endsWith('/spalten')));
      await click('Probenahme: 12.03.2025'); await click('Stimmt – weiter'); await skipBirth();
      await click('Steht nicht im Bericht');
      await click('Nur für diesen Bericht');
      assert.equal(calls.at(-1).body.einmalig, true);
      assert.deepEqual(calls.at(-1).body.einteilung.tabellen, []);
    """)


def test_wizard_template_renders_document_and_start_step():
    from jinja2 import Environment, FileSystemLoader
    from labor_app.marke import Marke

    templates = WIZARD_JS.parent.parent / "templates"
    from jinja2 import Undefined

    class Leer(Undefined):  # app-wide globals of base.html (banners, counters) are not under test here
        def __getattr__(self, name):
            raise AttributeError(name)

        def __call__(self, *args, **kwargs):
            return ""

    environment = Environment(loader=FileSystemLoader(templates), autoescape=True, undefined=Leer)
    html = environment.get_template("wizard.html").render(
        dok={"dokument_id": 7}, schritt=3, ID_BANNER=lambda: "", MARKE=Marke())
    assert 'data-dokument="7"' in html
    assert 'data-schritt="3"' in html
    assert '<script src="/static/wizard.js"></script>' in html


def test_briefkopf_kante_nur_oben_auf_seite_1():
    oben = [dict(strip(label="briefkopf"), y_bis=0.22), dict(strip(), y_von=0.22), strip(1)]
    assert node(f"briefkopfKante({json.dumps(oben)})") == 0.22
    # whole cover page, briefkopf further down, or only on a follow page: no proposal
    assert node(f"briefkopfKante({json.dumps([strip(label='briefkopf'), strip(1)])})") is None
    unten = [dict(strip(), y_bis=0.5), dict(strip(label="briefkopf"), y_von=0.5)]
    assert node(f"briefkopfKante({json.dumps(unten)})") is None
    folge = [strip(), dict(strip(1, "briefkopf"), y_bis=0.2), dict(strip(1), y_von=0.2)]
    assert node(f"briefkopfKante({json.dumps(folge)})") is None


def test_linie_am_blattrand_rastet_ein():
    assert node("randEinrasten(0.006)") == 0
    assert node("randEinrasten(0.994)") == 1
    assert node("randEinrasten(0.3)") == 0.3


def test_kopfzeile_je_folgeseite_umschalten():
    kopf = {"erste": 0.2, "folge": 0.1, "folge_ohne_kopf": []}
    ohne = node(f"kopfSeiteUmschalten({json.dumps(kopf)}, 3)")
    assert ohne == {"erste": 0.2, "folge": 0.1, "folge_ohne_kopf": [3]}
    assert node(f"kopfSeiteUmschalten({json.dumps(ohne)}, 1)")["folge_ohne_kopf"] == [1, 3]
    assert node(f"kopfSeiteUmschalten({json.dumps(ohne)}, 3)")["folge_ohne_kopf"] == []
    # first follow page with a header while no line exists yet: the line appears at the top edge to be dragged
    leer = {"erste": 0.2, "folge": None, "folge_ohne_kopf": [1, 2]}
    assert node(f"kopfSeiteUmschalten({json.dumps(leer)}, 2)") == {"erste": 0.2, "folge": 0, "folge_ohne_kopf": [1]}


OFFEN = "[{gruppe:'vorlage',status:'offen',regel:'bereich|werte_nach_ende|t0'}]"
FERTIG_SETUP = "initial.einteilung.tabellen[0].rollen = ['parameter','einheit','wert']; initial.aus_vorlage = true;"


def test_akzeptieren_schreibt_regel_und_prueft_neu():
    browser(f"""
      global.funde = {OFFEN};
      await toFive();
      assert.ok(named('Als Vorlage speichern').disabled);
      assert.match(descendants(host).find(n => n.className === 'wz-speichern-hinweis').textContent, /Prüfpunkt/);
      const pruefungen = calls.filter(c => c.url.endsWith('/pruefen')).length;
      const b = fundKnopf({{aktion: 'akzeptieren', regel: 'bereich|werte_nach_ende|t0'}});
      global.funde = [];
      b.dispatch('click'); await settle();
      const pruef = calls.filter(c => c.url.endsWith('/pruefen'));
      assert.equal(pruef.length, pruefungen + 1);
      assert.deepEqual(pruef.at(-1).body.einteilung.akzeptiert, ['bereich|werte_nach_ende|t0']);
      assert.ok(!named('Als Vorlage speichern').disabled);
    """, FERTIG_SETUP)


def test_speichern_nicht_gesperrt_bei_offener_berichtskarte():
    browser("""
      global.funde = [{gruppe:'bericht',status:'offen',regel:null}];
      await toFive();
      assert.ok(!named('Als Vorlage speichern').disabled);
    """, FERTIG_SETUP)


def test_sprung_setzt_schritt_seite_und_markiert_stelle():
    browser("""
      await toFive();
      const b = fundKnopf({aktion: 'sprung', schritt: '4', seite: '1', bbox: '[0.1,0.2,0.5,0.23]', regel: ''});
      b.dispatch('click'); await settle();
      const hinweis = document.getElementById('wz-hinweis');
      assert.equal(hinweis.textContent, 'Deine Einstellungen bleiben erhalten. Wenn du fertig bist: Weiter bis Schritt 5.');
      assert.ok(!hinweis.hidden);
      const marker = descendants(host).find(n => n.className === 'wz-stelle');
      assert.ok(marker);
      assert.equal(marker.parent.dataset.seite, '1');
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Datum, an dem die Probe')));
    """, FERTIG_SETUP)


def test_einstieg_ueber_url_schlaegt_seite_auf():
    browser("""
      const marker = descendants(host).find(n => n.className === 'wz-stelle');
      assert.ok(marker);
      assert.equal(marker.parent.dataset.seite, '1');
      assert.equal(document.getElementById('wz-hinweis').hidden, false);
    """, FERTIG_SETUP + " host.dataset.schritt = '4';"
         " window.location = {search: '?schritt=4&seite=1&stelle=0.1,0.2,0.5,0.23'};")


ENTWURF = """
  const draft = structuredClone(initial.einteilung); draft.name = 'Entwurfsname';
  draft.tabellen[0].rollen = ['parameter','einheit','wert'];
  sessionStorage.setItem('labor-app.entwurf.7', JSON.stringify(draft));"""


def test_entwurf_rundreise_weitermachen():
    browser("""
      await click('Weitermachen');
      assert.equal(JSON.parse(sessionStorage.getItem('labor-app.entwurf.7')).name, 'Entwurfsname');
      await click('5 Prüfen und speichern');
      assert.ok(descendants(host).some(n => n.tagName === 'INPUT' && n.value === 'Entwurfsname'));
    """, ENTWURF)


def test_entwurf_verwerfen():
    browser("""
      assert.ok(descendants(host).some(n => n.textContent === 'Du warst mittendrin. Weitermachen?'));
      await click('Verwerfen');
      assert.equal(JSON.parse(sessionStorage.getItem('labor-app.entwurf.7')).name, 'Testlabor Standard');
    """, ENTWURF)


def test_entwurf_wird_geschrieben_und_nach_speichern_geloescht():
    browser("""
      assert.equal(JSON.parse(sessionStorage.getItem('labor-app.entwurf.7')).name, 'Testlabor Standard');
      await toFive();
      await click('Als Vorlage speichern');
      assert.equal(sessionStorage.getItem('labor-app.entwurf.7'), null);
    """, FERTIG_SETUP)


def test_wizard_laeuft_ohne_storage():
    browser("""
      await toFive();
      await click('Als Vorlage speichern');
      assert.equal(window.location.href, '/dokumente/7');
    """, FERTIG_SETUP + " global.sessionStorage = { getItem() { throw new Error('x'); },"
         " setItem() { throw new Error('x'); }, removeItem() { throw new Error('x'); } };")


def test_409_dialog_sendet_entscheidung():
    browser("""
      await toFive();
      saveAnswers.push({rueckfrage: 'umbenennen_oder_kopie', name: 'Neu', basis: 'Alt'});
      await click('Als Vorlage speichern');
      await click('Als Kopie speichern');
      assert.equal(calls.at(-1).body.entscheidung, 'kopie');
      assert.equal(window.location.href, '/dokumente/7');
    """, FERTIG_SETUP)


def test_409_ersetzen_und_anderer_name():
    browser("""
      await toFive();
      saveAnswers.push({rueckfrage: 'ersetzen_oder_anderer_name', name: 'Neu', basis: null});
      await click('Als Vorlage speichern');
      await click('Ersetzen');
      assert.equal(calls.at(-1).body.entscheidung, 'ersetzen');
      window.location.href = undefined;
      saveAnswers.push({rueckfrage: 'ersetzen_oder_anderer_name', name: 'Neu', basis: null});
      const before = calls.filter(c => c.url.endsWith('/speichern')).length;
      await click('Als Vorlage speichern');
      await click('Anderen Namen wählen');
      await new Promise(r => setTimeout(r, 5));
      assert.equal(calls.filter(c => c.url.endsWith('/speichern')).length, before + 1);
      assert.equal(window.location.href, undefined);
      assert.equal(document.activeElement.id, 'wz-feld-name');
    """, FERTIG_SETUP)


def test_abdeckung_neu_und_trenner_umschalten():
    assert node("abdeckungNeu([], {x: .6, y: .7}, {x: .2, y: .3})") == [[.2, .3, .6, .7]]
    # a tap or a sliver is no cover; coordinates stay on the sheet
    assert node("abdeckungNeu([], {x: .2, y: .3}, {x: .205, y: .7})") == []
    assert node("abdeckungNeu([[0,0,.1,.1]], {x: -1, y: .5}, {x: .3, y: 2})") == [[0, 0, .1, .1], [0, .5, .3, 1]]
    assert node("trennerUmschalten({spalten_trenner: null, vorschlag: .52}, true)")["spalten_trenner"] == .52
    assert node("trennerUmschalten({spalten_trenner: null}, true)")["spalten_trenner"] == .5
    assert node("trennerUmschalten({spalten_trenner: .4, vorschlag: .52}, false)")["spalten_trenner"] is None
    assert node("offeneSpalten([{typ:'bild', grenzen:[0,1]}, {rollen:[null]}])") == [[1, 0]]


BILD_SETUP = ("initial.einteilung.streifen[1].etikett = 'grafik';"
              " Element.prototype.getBoundingClientRect = function () { return {left: 0, top: 0, width: 100, height: 100}; };")
BIS_SPEICHERN = r"""
      await click('Spalte 2 ▾'); await click('Einheit');
      await clickId('wz-weiter');
      await click('Probenahme: 12.03.2025'); await click('Stimmt – weiter');
      await skipBirth(); await click('Steht nicht im Bericht');
      await click('Als Vorlage speichern');
"""


def test_grafik_als_bild_erzeugt_bild_bereich():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.ok(descendants(host).some(n => n.textContent.includes('Claude sieht dann die Grafik, die App prüft sie vorher auf Namen')));
      await click('Als Bild an Claude geben');
      named('Nicht als Bild an Claude geben');
      assert.ok(!descendants(host).some(n => n.textContent === 'Als Bild an Claude geben'));
    """ + BIS_SPEICHERN + r"""
      const saved = calls.at(-1).body.einteilung;
      assert.equal(saved.streifen[1].etikett, 'tabellen');
      assert.equal(saved.streifen[1].neu, true);
      assert.equal(saved.tabellen.length, 2);
      assert.equal(saved.tabellen[1].typ, 'bild');
      assert.deepEqual(saved.tabellen[1].grenzen, [0, 1]);
      assert.equal(saved.tabellen[1].nur_seite, 1);
      assert.deepEqual(saved.tabellen[1].abdeckungen, []);
      assert.equal(saved.tabellen[0].typ, undefined);
    """, BILD_SETUP)


def test_grafik_zurueck_auf_verworfen():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      await click('Als Bild an Claude geben'); await click('Nicht als Bild an Claude geben');
      named('Als Bild an Claude geben');
    """ + BIS_SPEICHERN + r"""
      const saved = calls.at(-1).body.einteilung;
      assert.equal(saved.streifen[1].etikett, 'grafik');
      assert.equal(saved.tabellen.length, 1);
    """, BILD_SETUP)


def test_abdeckung_landet_in_einteilung():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      await click('Als Bild an Claude geben');
      const frame = descendants(host).find(n => n.dataset.seite === '1' && n.className.includes('wz-seite'));
      const img = frame.children.find(n => n.tagName === 'IMG');
      frame.dispatch('pointerdown', {target: img, clientX: 20, clientY: 30});
      frame.dispatch('pointerup', {target: img, clientX: 60, clientY: 70});
      await settle();
      await click('+ Abdeckung hinzufügen');
    """ + BIS_SPEICHERN + r"""
      const cover = calls.at(-1).body.einteilung.tabellen[1].abdeckungen;
      assert.equal(cover.length, 2);
      assert.deepEqual(cover[0], [.2, .3, .6, .7]);
    """, BILD_SETUP)


def test_abdeckung_loeschen():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      await click('Als Bild an Claude geben'); await click('+ Abdeckung hinzufügen');
      descendants(host).find(n => n.attrs['aria-label'] === 'Abdeckung 1 löschen').dispatch('click'); await settle();
    """ + BIS_SPEICHERN + r"""
      assert.deepEqual(calls.at(-1).body.einteilung.tabellen[1].abdeckungen, []);
    """, BILD_SETUP)


TEXT_SETUP = ("initial.einteilung.streifen[1].etikett = 'text';"
              " initial.einteilung.texte = [{spalten_trenner: null, vorschlag: .52}];")


def test_trenner_vorbelegt_und_ziehbar():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.equal(named('zweispaltig').attrs['aria-pressed'], 'true');
      const line = descendants(host).find(n => n.attrs['aria-label'] === 'Trennlinie Spalten');
      assert.ok(line);
      line.dispatch('keydown', {key: 'ArrowRight'}); await settle();
    """ + BIS_SPEICHERN + r"""
      const saved = calls.at(-1).body.einteilung;
      assert.ok(Math.abs(saved.texte[0].spalten_trenner - .525) < 1e-9);
    """, TEXT_SETUP)


def test_trenner_ausschalten_und_ohne_vorschlag():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      await click('zweispaltig');
      assert.equal(named('zweispaltig').attrs['aria-pressed'], 'false');
      assert.ok(!descendants(host).some(n => n.attrs['aria-label'] === 'Trennlinie Spalten'));
    """ + BIS_SPEICHERN + r"""
      assert.equal(calls.at(-1).body.einteilung.texte[0].spalten_trenner, null);
    """, TEXT_SETUP)
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.equal(named('zweispaltig').attrs['aria-pressed'], 'false');
      await click('zweispaltig');
    """ + BIS_SPEICHERN + r"""
      assert.equal(calls.at(-1).body.einteilung.texte[0].spalten_trenner, 0.5);
    """, "initial.einteilung.streifen[1].etikett = 'text';")


def test_schalter_rot_wirkt():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      const box = document.getElementById('wz-rot');
      assert.equal(box.checked, true);
      box.checked = false; box.dispatch('change'); await settle();
    """ + BIS_SPEICHERN + r"""
      assert.equal(calls.at(-1).body.einteilung.rot_als_markierung, false);
    """)
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
    """ + BIS_SPEICHERN + r"""
      assert.equal(calls.at(-1).body.einteilung.rot_als_markierung, true);
    """)


def test_t07_abdeckung_verschieben_bleibt_auf_dem_blatt():
    assert node("abdeckungVerschieben([[.1,.1,.3,.2],[.5,.5,.6,.6]], 0, .2, .1)") == [[.3, .2, .5, .3], [.5, .5, .6, .6]]
    assert node("abdeckungVerschieben([[.1,.1,.3,.2]], 0, 5, -5)") == [[.8, 0, 1, .1]]


def test_t07_passt_so_setzt_regel_erst_nach_erfolgreichem_check():
    browser(f"""
      await toFive();
      const b = fundKnopf({{aktion: 'akzeptieren', regel: 'bereich|werte_nach_ende|t0'}});
      const orig = global.fetch;
      global.fetch = async (url, options) => {{
        if (url.endsWith('/pruefen')) return {{ok: false, status: 500, json: async () => ({{}}), text: async () => ''}};
        return orig(url, options);
      }};
      b.dispatch('click'); await settle();
      assert.ok(!(e_akzeptiert() || []).includes('bereich|werte_nach_ende|t0'));
      assert.ok(!descendants(host).some(n => n.className === 'wz-passt'));
    """, FERTIG_SETUP + " function e_akzeptiert() { return null; }")


def test_t07_abdeckung_css_ziehbar():
    css = (WIZARD_JS.parent / "wizard.css").read_text(encoding="utf-8")
    assert "touch-action: none" in css and "cursor: move" in css


# --- Step 4: way out in the task box, tap checks, stop window (synthetic data only) ---

ZU_DATEN = r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      if (descendants(host).some(n => n.tagName === 'BUTTON' && n.textContent === 'Spalte 2 ▾')) {
        await click('Spalte 2 ▾'); await click('Einheit');
      }
      await clickId('wz-weiter');
"""
ABWEICHEND = r"""
      global.kundeGeburtsdatum = '09.09.1999';
      await click('Probenahme: 12.03.2025'); await click('Stimmt – weiter');
      await click('geb.: 01.02.1990');
"""


def test_helfer_feld_geprueft_und_tipp_ergebnis():
    assert node('feldGeprueft(null, "geburtsdatum", "abweichung")') == {"geburtsdatum": "abweichung"}
    assert node('feldGeprueft({geburtsdatum: "abweichung", name: "x"}, "geburtsdatum", null)') == {"name": "x"}
    assert node('feldGeprueft(undefined, "probendatum", null)') == {}
    assert node('tippErgebnis({pruefungen: []})') == "ok"
    assert node('tippErgebnis(null)') == "ok"
    assert node('tippErgebnis({pruefungen: [{art: "kein_datum"}, {art: "x"}]})') == "kein_datum"
    assert node("WZ_AUSWEG") == {"probendatum": "Kein Probendatum im Bericht",
                                 "geburtsdatum": "Dieses Labor druckt kein Geburtsdatum",
                                 "befunddatum": "Steht nicht im Bericht"}


def test_ausweg_steht_in_der_aufgabenbox():
    browser(ZU_DATEN + r"""
      const box = descendants(host).find(n => n.className === 'wz-aufgabe');
      assert.ok(descendants(box).some(n => n.tagName === 'BUTTON' && n.textContent === 'Kein Probendatum im Bericht'));
      // the box comes before the page with the tappable texts
      const kids = document.getElementById('wz-inhalt').children;
      assert.ok(kids.indexOf(box) < kids.findIndex(n => n.className === 'wz-seite'));
      await click('Probenahme: 12.03.2025'); await click('Stimmt – weiter');
      const box2 = descendants(host).find(n => n.className === 'wz-aufgabe');
      assert.ok(descendants(box2).some(n => n.textContent === 'Dieses Labor druckt kein Geburtsdatum'));
      assert.ok(descendants(box2).some(n => (n.textContent || '').includes('Achte beim Hochladen besonders')));
    """)


def test_kein_probendatum_ist_pflichtfenster_und_setzt_nichts():
    browser(ZU_DATEN + r"""
      await click('Kein Probendatum im Bericht');
      const d = descendants(host).filter(n => n.tagName === 'DIALOG' && n.className === 'wz-dialog').at(-1);
      assert.ok(d.open);
      assert.ok(descendants(d).some(n => n.textContent.startsWith('Was du tust: Tippe stattdessen das Datum an')));
      assert.ok(descendants(d).some(n => n.textContent.startsWith('Was passiert:')));
      assert.ok(descendants(d).some(n => n.textContent.startsWith('Warum:')));
      d.dispatch('cancel'); await settle();  // Escape does not close it
      assert.ok(descendants(host).includes(d));
      await click('Verstanden – Datum antippen');
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Datum, an dem die Probe')));
      assert.equal(JSON.parse(sessionStorage.getItem('labor-app.entwurf.7')).felder.probendatum, null);
    """)


def test_kein_geburtsdatum_fragt_nach_und_doch_antippen_bleibt():
    browser(ZU_DATEN + r"""
      await click('Probenahme: 12.03.2025'); await click('Stimmt – weiter');
      await click('Dieses Labor druckt kein Geburtsdatum');
      await click('Doch antippen');
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Geburtsdatum')));
      await skipBirth();
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Befunddatum')));
    """)


def test_kein_datum_wird_nicht_uebernommen():
    browser(ZU_DATEN + r"""
      await click('Hämatologie');
      assert.ok(descendants(host).some(n => n.textContent === 'Hier steht kein Datum: „Hämatologie“'));
      await click('Anderes Feld wählen');
      assert.equal(calls.filter(c => c.url.endsWith('/feld-pruefen')).at(-1).body.rolle, 'probendatum');
      assert.ok(!descendants(host).some(n => n.tagName === 'BUTTON' && n.textContent === 'Auswahl behalten – weiter'));
    """, "initial.seiten[0].boxen.push({x0:.6,y0:.6,x1:.8,y1:.63,text:'Hämatologie'});")


def test_geburtsdatum_als_probendatum_wird_abgelehnt():
    browser(ZU_DATEN + r"""
      await click('geb.: 01.02.1990');
      assert.ok(descendants(host).some(n => n.textContent === 'Titel probendatum_wie_geburtsdatum'));
      await click('Anderes Datum antippen');
      assert.ok(!descendants(host).some(n => n.tagName === 'BUTTON' && n.textContent === 'Auswahl behalten – weiter'));
    """)


def test_abweichendes_geburtsdatum_stoppt_mit_drei_wegen():
    browser(ZU_DATEN + ABWEICHEND + r"""
      const d = descendants(host).filter(n => n.tagName === 'DIALOG' && n.className === 'wz-dialog').at(-1);
      for (const t of ['Falscher Kunde – Bericht hier entfernen', 'Falsches Datum angetippt – anderes wählen',
                       'Der Kunde stimmt – das Labor hat sich vertippt …']) named(t);
      assert.ok(descendants(d).some(n => n.textContent === 'Im Bericht: 01.02.1990 · Beim Kunden KD-TEST: 09.09.1999'));
      d.dispatch('cancel'); await settle();  // a stop window: Escape does nothing
      assert.ok(d.open);
      await click('Falsches Datum angetippt – anderes wählen');
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Geburtsdatum')));
      assert.equal(JSON.parse(sessionStorage.getItem('labor-app.entwurf.7')).felder.geburtsdatum, null);
    """)


def test_labor_vertippt_nur_mit_haken_und_wird_gemerkt():
    browser(ZU_DATEN + ABWEICHEND + r"""
      await click('Der Kunde stimmt – das Labor hat sich vertippt …');
      const ja = named('Richtiger Kunde – so bestätigen');
      assert.ok(ja.disabled);
      assert.ok(descendants(host).some(n => (n.textContent || '').includes('mit Erika Beispiel verglichen')));
      ja.dispatch('click'); await settle();  // without the tick nothing happens
      assert.ok(descendants(host).some(n => n.tagName === 'DIALOG' && n.className === 'wz-dialog' && n.open));
      const haken = descendants(host).find(n => n.id === 'wz-vertippt-haken');
      haken.checked = true; haken.dispatch('change');
      assert.ok(!ja.disabled);
      ja.dispatch('click'); await settle();
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Befunddatum')));
      await click('Steht nicht im Bericht');
      await click('Als Vorlage speichern');
      const saved = calls.filter(c => c.url.endsWith('/speichern')).at(-1).body.einteilung;
      assert.deepEqual(saved.felder_geprueft, {geburtsdatum: 'abweichung'});
      assert.equal(saved.felder.geburtsdatum.seite, 0);
    """, FERTIG_SETUP)


def test_neues_antippen_verwirft_bestaetigung():
    browser(ZU_DATEN + ABWEICHEND + r"""
      await click('Der Kunde stimmt – das Labor hat sich vertippt …');
      const haken = descendants(host).find(n => n.id === 'wz-vertippt-haken');
      haken.checked = true; haken.dispatch('change');
      await click('Richtiger Kunde – so bestätigen');
      await clickId('wz-zurueck');
      assert.ok(descendants(host).some(n => (n.textContent || '').startsWith('Beim Antippen bestätigt')));
      global.kundeGeburtsdatum = '01.02.1990';
      await click('geb.: 01.02.1990'); await click('Stimmt – weiter');
      assert.deepEqual(JSON.parse(sessionStorage.getItem('labor-app.entwurf.7')).felder_geprueft, {});
    """)


def test_falscher_kunde_entfernt_bericht_nach_rueckfrage():
    browser(ZU_DATEN + ABWEICHEND + r"""
      await click('Falscher Kunde – Bericht hier entfernen');
      assert.ok(descendants(host).some(n => n.textContent === 'Bericht bei KD-TEST entfernen?'));
      await click('Abbrechen');
      assert.equal(submitted.length, 0);
      await click('geb.: 01.02.1990');
      await click('Falscher Kunde – Bericht hier entfernen');
      await click('Ja, Bericht entfernen');
      assert.equal(submitted.length, 1);
      assert.equal(submitted[0].action, '/dokumente/7/entfernen');
      assert.equal(submitted[0].method, 'post');
      assert.equal(sessionStorage.getItem('labor-app.entwurf.7'), null);
    """)


def test_offene_spalte_fenster_nennt_folge():
    browser(r"""
      await clickId('wz-weiter'); await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.ok(descendants(host).some(n => n.textContent === 'Was passiert: Diese Spalte geht bei keinem Bericht dieses Labors an Claude.'));
    """)


VORBELEGT = ("initial.einteilung.felder = {probendatum: {seite:0,x:.3,y:.215}, geburtsdatum: {seite:0,x:.3,y:.315}};"
             " global.kundeGeburtsdatum = '09.09.1999';")


def test_vorbelegtes_feld_wird_beim_weiter_geprueft():
    # a field set by the template or a suggestion gets the same check: here the birth date of another person
    browser(ZU_DATEN + r"""
      await click('Auswahl behalten – weiter');
      assert.equal(calls.filter(c => c.url.endsWith('/feld-pruefen')).length, 1);
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Geburtsdatum')));
      await clickId('wz-weiter');  // the footer button runs the same check
      named('Falscher Kunde – Bericht hier entfernen');
      await click('Falsches Datum angetippt – anderes wählen');
      assert.ok(descendants(host).some(n => n.textContent.startsWith('Tippe auf das Geburtsdatum')));
    """, VORBELEGT)


def test_vorbelegtes_geburtsdatum_als_probendatum_wird_geleert():
    browser(ZU_DATEN + r"""
      await click('Auswahl behalten – weiter');
      assert.ok(descendants(host).some(n => n.textContent === 'Titel probendatum_wie_geburtsdatum'));
      await click('Anderes Datum antippen');
      assert.equal(JSON.parse(sessionStorage.getItem('labor-app.entwurf.7')).felder.probendatum, null);
      assert.ok(!descendants(host).some(n => n.tagName === 'BUTTON' && n.textContent === 'Auswahl behalten – weiter'));
    """, "initial.einteilung.felder = {probendatum: {seite:0,x:.3,y:.315}, geburtsdatum: null};")


# t11: settings that belong to one page sit in the column beside that page (.seiten-zeile__spalte).
IN_SPALTE = r"""
function inSpalte(text) {
  const b = named(text);
  for (let n = b.parent; n; n = n.parent) if ((n.className || '').split(' ').includes('seiten-zeile__spalte')) return true;
  return false;
}
"""


def test_t11_tabellenseite_einstellungen_stehen_in_der_spalte():
    browser(IN_SPALTE + r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.ok(inSpalte('Nächste Tabellenseite ansehen'));
      assert.ok(inSpalte('Ab dieser Seite andere Spalten'));
      assert.ok(!inSpalte('+ Linie einfügen'));  // template-wide: stays below the page
    """)


def test_t11_grafik_als_bild_steht_in_der_spalte():
    browser(IN_SPALTE + r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.ok(inSpalte('Als Bild an Claude geben'));
      await click('Als Bild an Claude geben');
      assert.ok(inSpalte('+ Abdeckung hinzufügen'));
      assert.ok(inSpalte('Nicht als Bild an Claude geben'));
    """, BILD_SETUP)


def test_t11_zweispaltig_steht_in_der_spalte():
    browser(IN_SPALTE + r"""
      await clickId('wz-weiter'); await clickId('wz-weiter');
      assert.ok(inSpalte('zweispaltig'));
    """, TEXT_SETUP)


def test_t11_muster_blendet_nur_fuer_diesen_bericht_aus():
    browser(r"""
      await toFive();
      assert.ok(descendants(host).some(n => n.tagName === 'BUTTON' && n.textContent === 'Nur für diesen Bericht'));
    """)
    browser(r"""
      await toFive();
      named('Als Vorlage speichern');
      assert.ok(!descendants(host).some(n => n.tagName === 'BUTTON' && n.textContent === 'Nur für diesen Bericht'));
    """, "initial.muster = true;")


def test_tabellen_hinweise_mit_bildelementen():
    from pathlib import Path
    static = Path(__file__).resolve().parents[1] / "src/labor_app/web/static"
    source = (static / "wizard.js").read_text(encoding="utf-8")
    assert 'LG.bahn("vorlage", "Tabellen-Vorlage – jeder künftige Bericht"' in source
    assert "tippBild(step)" in source.split("function tip()")[1].split("\n  }\n")[0]
    html = (static.parent / "templates" / "wizard.html").read_text(encoding="utf-8")
    assert html.index("/static/legende.js") < html.index("/static/wizard.js")
