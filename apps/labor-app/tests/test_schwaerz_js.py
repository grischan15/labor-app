import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "src/labor_app/web/static/schwaerz.js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")


def node(expression):
    source = SCRIPT.read_text(encoding="utf-8")
    helpers = source.split("// <schwaerz-helfer>")[1].split("// </schwaerz-helfer>")[0]
    result = subprocess.run(
        ["node", "-e", helpers + f"\nconsole.log(JSON.stringify({expression}));"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(result.stdout)


@needs_node
def test_kasten_normieren():
    assert node('kastenNormieren({x0:1.4,y0:.8,x1:-.2,y1:.2,seiten:"folge",optional:true})') == {
        "x0": 0, "y0": .2, "x1": 1, "y1": .8, "seiten": "folge", "optional": True}
    assert node('(() => {const k={x0:.8,y0:.7,x1:.2,y1:.1};kastenNormieren(k);return k.x0;})()') == .8
    for rectangle in ['{x0:0,y0:0,x1:0,y1:1}', '{x0:NaN,y0:0,x1:1,y1:1}']:
        assert node(f'(() => {{try {{kastenNormieren({rectangle});return false;}} catch {{return true;}}}})()')


@needs_node
def test_kasten_aus_zug():
    assert node('kastenAusZug({x:.8,y:.7},{x:.2,y:.1},2)') == {
        "seite": 2, "x0": .2, "y0": .1, "x1": .8, "y1": .7, "seiten": "folge"}
    assert node('kastenAusZug({x:.2,y:.1},{x:.8,y:.7},0)')["seiten"] == "erste"
    for end in ['{x:.205,y:.5}', '{x:.5,y:.205}', '{x:NaN,y:.5}']:
        assert node(f'kastenAusZug({{x:.2,y:.2}},{end},0)') is None
    assert node('kastenAusZug({x:-.2,y:-.2},{x:.005,y:.5},0)') is None
    assert node('kastenAusZug({x:0,y:0},{x:.01,y:.01},0)') is not None
    assert node('kastenAusZug({x:0,y:0},{x:.2,y:.2},-1)') is None


@needs_node
def test_punkt_in_flaechen():
    # areas of one page as the server sends them (schwaerzung.flaechen_je_seite); only black ones count
    flaechen = json.dumps([
        dict(art="kopf", kasten=None, bbox=[0, 0, 1, .2], schwarz=True, beschriftung=None),
        dict(art="kasten", kasten=0, bbox=[.4, .4, .6, .6], schwarz=True, beschriftung="Patient"),
        dict(art="kasten", kasten=1, bbox=[.1, .7, .3, .8], schwarz=False, beschriftung="Arzt"),
    ])
    assert node(f'punktInFlaechen({{x:.5,y:.1}},{flaechen})') is True
    assert node(f'punktInFlaechen({{x:.5,y:.5}},{flaechen})') is True
    assert node(f'punktInFlaechen({{x:.6,y:.6}},{flaechen})') is True  # edge counts
    assert node(f'punktInFlaechen({{x:.2,y:.75}},{flaechen})') is False  # dashed outline: stays free
    assert node(f'punktInFlaechen({{x:.5,y:.3}},{flaechen})') is False
    assert node(f'punktInFlaechen(null,{flaechen})') is False
    assert node(f'punktInFlaechen({{x:NaN,y:.1}},{flaechen})') is False
    assert node('punktInFlaechen({x:.5,y:.5},null)') is False
    assert node('punktInFlaechen({x:.5,y:.5},[{bbox:[0,0,1,1]}])') is False  # schwarz missing: not black
    assert node('punktInFlaechen({x:.5,y:.5},[{schwarz:true,bbox:[0,0,1]}])') is False  # broken area: not black


@needs_node
def test_schritte_fertig():
    assert node('schritteFertig({})') == {"1": False, "2": False, "3": False}
    layout = dict(kopf_seiten=[0, .1], fuss_seiten=[1, .9], kaesten=[],
                  felder={key: dict(seite=0, x=.3, y=.4) for key in ["name", "geburtsdatum", "probendatum"]})
    assert node(f'schritteFertig({json.dumps(layout)})') == {"1": True, "2": True, "3": True}
    layout["felder"]["name"] = None
    layout["kopf_seiten"][0] = 2
    assert node(f'schritteFertig({json.dumps(layout)})') == {"1": False, "2": True, "3": False}
    layout["felder"]["name"] = dict(seite=0, x=.3, y=.4)
    layout["felder"]["befunddatum"] = dict(seite=-1, x=.3, y=.4)
    assert node(f'schritteFertig({json.dumps(layout)})')["3"] is False


@needs_node
def test_schritte_fertig_linien_je_seite():
    ok = dict(kopf_seiten=[.3, .08, 0], fuss_seiten=[.9, 1, .95], kaesten=[])
    assert node(f'schritteFertig({json.dumps(ok)})')["1"] is True
    for kaputt in (dict(ok, fuss_seiten=[.9, 1]),          # one page without a footer line
                   dict(ok, kopf_seiten=[.3, .08, .96]),    # header below the footer on page 3
                   dict(ok, kopf_seiten=[.3, None, 0]),
                   dict(ok, kopf_seiten=[]), {k: v for k, v in ok.items() if k != "fuss_seiten"},
                   # the old keys alone are no longer a step 1 (the wizard converts them when loading)
                   dict(kopf=dict(erste=0, folge=None, folge_ohne_kopf=[]), fuss=1, kaesten=[])):
        assert node(f'schritteFertig({json.dumps(kaputt)})')["1"] is False, kaputt


@needs_node
def test_linien_aus_alter_einteilung_und_vorbelegung():
    alt = dict(kopf=dict(erste=.3, folge=.08, folge_ohne_kopf=[2]), fuss=.9)
    assert node(f'linienAusEinteilung({json.dumps(alt)},4)') == {
        "kopf_seiten": [.3, .08, 0, .08], "fuss_seiten": [.9, .9, .9, .9]}
    neu = dict(kopf_seiten=[.2, .1], fuss_seiten=[1, .95])
    assert node(f'linienAusEinteilung({json.dumps(neu)},2)') == neu
    assert node(f'linienAusEinteilung({json.dumps(neu)},3)')["kopf_seiten"] == [0, 0, 0]  # wrong length: old keys
    # a line drawn on page 2 fills pages 3..n that were not drawn by hand
    assert node('linieSetzen([.3,.08,.08,.08],[],1,.12)') == [.3, .12, .12, .12]
    assert node('linieSetzen([.3,.12,.05,.12],[1,2],1,.2)') == [.3, .2, .05, .2]
    assert node('linieSetzen([.3,.08,.08],[],2,0)') == [.3, .08, 0]
    assert node('linieSetzen([.3,.08,.08],[],0,.25)') == [.25, .25, .25]


@needs_node
def test_einzel_einteilung_alle_kaesten_nur_hier():
    e = dict(kaesten=[dict(seite=1, x0=.1, y0=.1, x1=.2, y1=.2, seiten="folge", beschriftung="Arzt")],
             felder=dict(probendatum=False, name=dict(seite=0, x=.1, y=.1)))
    out = node(f'einzelEinteilung({json.dumps(e)})')
    assert out["kaesten"] == [dict(seite=1, x0=.1, y0=.1, x1=.2, y1=.2, seiten="folge", nur_hier=True)]
    assert out["felder"]["probendatum"] is None  # check page asks for it
    assert out["felder"]["name"] == dict(seite=0, x=.1, y=.1)
    felder = dict(name=False, geburtsdatum=dict(seite=0, x=.3, y=.4), probendatum=False)
    layout = json.dumps(dict(kopf_seiten=[0], fuss_seiten=[1], kaesten=[], felder=felder))
    assert node(f'schritteFertig({layout}, p => true, true)')["3"] is True
    assert node(f'schritteFertig({layout}, p => true)')["3"] is False  # with a template: tap the sample date


@needs_node
def test_schritte_fertig_seitenarten_und_kein_name():
    felder = {key: dict(seite=0, x=.3, y=.4) for key in ["name", "geburtsdatum", "probendatum"]}
    layout = dict(kopf_seiten=[0], fuss_seiten=[1], felder=felder,
                  kaesten=[dict(x0=.1, y0=.1, x1=.2, y1=.2, seiten=s) for s in ("erste", "folge", "letzte", "alle")])
    assert node(f'schritteFertig({json.dumps(layout)})') == {"1": True, "2": True, "3": True}  # no physician switch
    layout["kaesten"].append(dict(x0=.1, y0=.1, x1=.2, y1=.2, seiten="vorletzte"))
    assert node(f'schritteFertig({json.dumps(layout)})')["2"] is False
    layout["kaesten"].pop()
    felder["name"] = False  # "not in the report"
    assert node(f'schritteFertig({json.dumps(layout)})')["3"] is True
    felder["name"] = None  # not answered yet
    assert node(f'schritteFertig({json.dumps(layout)})')["3"] is False
    felder["name"] = False
    felder["geburtsdatum"] = None  # without a name the birth date stays required (tapped or "not printed")
    assert node(f'schritteFertig({json.dumps(layout)})')["3"] is False
    felder["geburtsdatum"] = False  # lab prints neither: allowed, the question stays on every report
    assert node(f'schritteFertig({json.dumps(layout)})')["3"] is True
    felder["name"] = None
    assert node(f'schritteFertig({json.dumps(layout)})')["3"] is False


def test_template_laedt_script(pfade):
    from fastapi.testclient import TestClient
    from conftest import TEST_HOSTS
    from labor_app.web.app import create_app
    from test_wizard_web import importieren

    with TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS)) as client:
        doc = importieren(client)
        response = client.get(f"{doc}/schwaerzen")
        if response.status_code == 404:
            pytest.skip("Task 5 has not installed the redaction wizard route yet")
        assert response.status_code == 200
        assert "schwaerz.js?v=" in response.text
        assert f'data-dokument="{doc.rsplit("/", 1)[1]}"' in response.text


def test_template_contract():
    from jinja2 import Environment, FileSystemLoader
    from labor_app.marke import Marke

    environment = Environment(loader=FileSystemLoader(SCRIPT.parent.parent / "templates"), autoescape=True)
    html = environment.get_template("schwaerz.html").render(
        dok={"dokument_id": "synthetic"}, V="?v=test", ID_BANNER=lambda: "", MARKE=Marke(),
        NEUE_AUSWERTUNGEN=lambda: 0, SICHERUNG_HINWEIS=lambda: None)
    assert 'id="schwaerz"' in html
    assert 'data-dokument="synthetic"' in html
    assert 'Schwärzen anlernen' in html
    assert '/static/schwaerz.js?v=test' in html
    assert html.index('/static/kasten_fragen.js?v=test') < html.index('/static/schwaerz.js?v=test')


# Exercise the actual event handlers with synthetic pages and server replies.
BROWSER = r"""
const assert = require('node:assert/strict');
class Element {
  constructor(tag) { this.tagName=tag.toUpperCase(); this.children=[]; this.events={};
    this.style={}; this.dataset={}; this.attrs={}; this.textContent=''; }
  append(...nodes) { for (const n of nodes) if (n instanceof Element) {
    n.parent=this; this.children.push(n); } }
  replaceChildren(...nodes) { this.children=[]; this.append(...nodes); }
  addEventListener(name, callback) { (this.events[name] ||= []).push(callback); }
  dispatch(name, extra={}) { for (const fn of this.events[name] || [])
    fn({target:this,preventDefault(){},stopPropagation(){},...extra}); }
  setAttribute(k,v) { this.attrs[k]=v; }
  querySelector(selector) { return descendants(this).find(n => n.tagName.toLowerCase()===selector); }
  remove() { this.parent.children=this.parent.children.filter(n => n!==this); }
  showModal() { this.open=true; }
  close() { this.open=false; }
  submit() { submitted.push({method:this.method,action:this.action}); }
  focus() {}
  scrollIntoView() {}
  setPointerCapture() {}
  getBoundingClientRect() { return {left:0,top:0,width:1000,height:1000}; }
}
function descendants(n) { return n.children.flatMap(c => [c,...descendants(c)]); }
const submitted=[];
const host=new Element('div'); host.id='schwaerz'; host.dataset.dokument='7'; host.dataset.kunde='KD-TEST';
const body=new Element('body');
const everything=()=>[host,...descendants(host),body,...descendants(body)];
for (const id of ['sw-schritte','sw-fehler','sw-inhalt','sw-zurueck','sw-weiter','sw-tipps-aus','sw-weiter-grund','sw-werkzeug']) {
  const n=new Element('div'); n.id=id; host.append(n);
}
global.document={body,createElement:tag=>new Element(tag),
  createTextNode:t=>{const n=new Element('#text');n.textContent=String(t);return n;},
  getElementById:id=>everything().find(n=>n.id===id)};
global.window={location:{}};
let hideTips=true;
global.localStorage={getItem:key=>hideTips?'aus':'an',setItem:(key,value)=>{
  assert.equal(key,'labor-app.schwaerz.hinweise'); hideTips=value==='aus'; }};
const calls=[];
const initial={seiten:[0,1].map(i=>({bild:`/original-${i}.png`,boxen:[
  {x0:.1,y0:.1,x1:.3,y1:.12,text:'Greta Fiktivhain'},
  {x0:.1,y0:.15,x1:.3,y1:.17,text:'14.03.1979',datum:true},
  {x0:.1,y0:.3,x1:.3,y1:.32,text:'12.03.2025',datum:true}]})),
  einteilung:{kopf_seiten:[.2,.1],fuss_seiten:[1,1],kaesten:[],freigaben:[],
    felder:{},labor:'Testlabor',name:'Testvorlage',erkennungsmerkmal:['Testlabor']}};
let previewState, responseMode='normal', revision=0, labelAnswer=null, previewExtra=null, checkAnswers={};
let angabenAnswer=[];  // server answer of step 4 "Benennen" (list, or function of the layout)
const NICHT_SCHWARZ={art:'nicht_unter_schwarz',stufe:'stopp',titel:'Liegt nicht unter Schwarz.',
  was_passiert:'So bliebe es lesbar.',warum:'Claude liest alles, was nicht schwarz ist.',
  aktionen:[{art:'kasten_darueber',text:'Kasten darüberlegen'},{art:'kasten_bis_rand',text:'Kasten bis zum rechten Rand'},
    {art:'selbst_ziehen',text:'Selbst ziehen (Schritt 2)',schritt:2}]};
const NAME_ANDERS={art:'name_abweichend',stufe:'entscheiden',titel:'Der angetippte Name passt nicht zu KD-TEST.',
  was_passiert:'Merkt sich das.',warum:'Sonst sucht die App falsch.',im_bericht:'Greta Fiktivhain',beim_kunden:'Greta Fiktiv',
  aktionen:[{art:'dieselbe_person',text:'Dieselbe Person, anders geschrieben',geprueft:'name_schreibweise'},
    {art:'anderes_feld',text:'Anderes Feld antippen'},{art:'falscher_kunde',text:'Falscher Kunde'}]};
const GEB_ANDERS={art:'geburtsdatum_abweichend',stufe:'stopp',titel:'Stopp: Das Geburtsdatum passt nicht zu KD-TEST.',
  was_passiert:'Die App macht hier nicht weiter.',warum:'Falsche Person.',im_bericht:'14.03.1979',beim_kunden:'15.03.1979',
  aktionen:[{art:'bericht_entfernen',text:'Falscher Kunde – Bericht hier entfernen'},
    {art:'anderes_datum',text:'Falsches Datum angetippt – anderes wählen'},
    {art:'kunde_stimmt',text:'Der Kunde stimmt – das Datum ist falsch …',geprueft:'geburtsdatum_abweichung'}]};
function recompute() {
  const offen=previewState.funde.some(f=>!['bestaetigt','ausnahme','erledigt'].includes(f.status));
  if(responseMode!=='finding') previewState.status=!offen&&previewState.seiten.every(s=>s.angesehen)?'bereit':'pruefen';
}
global.fetch=async(url,options)=>{
  const body=options?.body?JSON.parse(options.body):null; calls.push({url,body});
  let result=initial;
  if (url.endsWith('/vorschau')) {
    revision++;
    previewState={status:'bereit',seiten:[0,1].map(i=>({bild:`/result-${i}.png?h=${revision}`,angesehen:false})),funde:[],hinweise:[]};
    if(responseMode==='finding') { previewState.status='pruefen'; previewState.funde=[{status:'offen',meldung:'Bitte pruefen'}]; }
    if(previewExtra) Object.assign(previewState,structuredClone(typeof previewExtra==='function'?previewExtra(body):previewExtra));
    recompute();
    result=previewState;
  }
  if (url.endsWith('/angesehen')) {
    if(responseMode==='error') throw new Error('Synthetic network failure');
    previewState.seiten[body.seite].angesehen=true; recompute();
    result=structuredClone(previewState);
    if(responseMode==='changed') result.seiten[0].bild='/different.png';
    if(responseMode==='new-finding') {result.status='pruefen';result.funde=[{status:'offen',meldung:'Bitte pruefen'}];}
  }
  if (url.endsWith('/pdf/bestaetigen')&&responseMode==='refuse')
    return {ok:false,status:400,json:async()=>({fehler:[{text:'Synthetisch abgelehnt.'}]})};
  if (url.endsWith('/pdf/bestaetigen')||url.endsWith('/pdf/ausnahme')) {
    const f=previewState.funde.find(x=>x.schluessel===body.schluessel);
    f.status=url.endsWith('/ausnahme')?'ausnahme':'bestaetigt'; f.herkunft=body.wo||'pruefseite';
    recompute(); result=previewState;
  }
  if (url.endsWith('/pdf/probendatum')) {
    previewState.funde=previewState.funde.filter(x=>x.art!=='probendatum'); recompute(); result=previewState;
  }
  if (url.endsWith('/api/dokumente/7/pdf')) result=previewState;
  if (url.endsWith('/speichern')&&responseMode==='save-refuse')
    return {ok:false,status:400,json:async()=>({fehler:[{schritt:4,text:'Kläre zuerst, wessen Bericht das ist.'}]})};
  if (url.endsWith('/feld-pruefen')) {
    const pt=body.punkt, b=initial.seiten[pt.seite].boxen.find(x=>pt.x>=x.x0&&pt.x<=x.x1&&pt.y>=x.y0&&pt.y<=x.y1);
    const e=body.einteilung, top=e.kopf_seiten[pt.seite]||0;
    const unter=top>=b.y1||(e.kaesten||[]).some(k=>(k.seiten==='alle'||(k.seiten==='erste')===(pt.seite===0))
      &&k.x0<=b.x0&&k.x1>=b.x1&&k.y0<=b.y0&&k.y1>=b.y1);
    const pruefungen=structuredClone(checkAnswers[body.rolle]||[]);
    if(['name','geburtsdatum'].includes(body.rolle)&&!unter) pruefungen.push(structuredClone(NICHT_SCHWARZ));
    result={text:b.text,seite:pt.seite,bbox:[b.x0,b.y0,b.x1,b.y1],pruefungen};
  }
  if (url.endsWith('/speichern')||url.endsWith('/einzel')) result={weiter:'/dokumente/7/pdf'};
  if (url.endsWith('/beschriftung')&&body.kasten.anker_punkt&&responseMode==='label-refuse')
    return {ok:false,status:400,json:async()=>({fehler:[{schritt:2,text:'Diesen Text kann die App nicht als Erkennung nehmen.'}]})};
  if (url.endsWith('/beschriftung')) result={beschriftung:labelAnswer};
  if (url.endsWith('/angaben-pruefen')) result={fehler:structuredClone(typeof angabenAnswer==='function'
    ?angabenAnswer(body.einteilung):angabenAnswer)};
  if (url.endsWith('/flaechen')) result={seiten:initial.seiten.map((_,i)=>mockFlaechen(body.einteilung,i,initial.seiten.length))};
  return {ok:true,json:async()=>structuredClone(result)};
};
// Synthetic server areas (schwaerzung.flaechen_je_seite): a box with the tick finds its label only on its own page.
function mockFlaechen(e,i,n) {
  const out=[], top=e.kopf_seiten[i]||0, unten=e.fuss_seiten[i];
  if(top>0) out.push({art:'kopf',kasten:null,bbox:[0,0,1,top],schwarz:true,beschriftung:null});
  if(unten!=null&&unten<1) out.push({art:'fuss',kasten:null,bbox:[0,unten,1,1],schwarz:true,beschriftung:null});
  (e.kaesten||[]).forEach((k,j)=>{
    if(k.nur_hier) {  // a box of this report only: exactly its own page, marked as such
      if(k.seite===i) out.push({art:'kasten',kasten:j,bbox:[k.x0,k.y0,k.x1,k.y1],schwarz:true,beschriftung:null,nur_hier:true});
      return;
    }
    const s=k.seiten||'alle';
    if(!(s==='alle'||(s==='erste'&&i===0)||(s==='folge'&&i>0)||(s==='letzte'&&i===n-1))) return;
    out.push({art:'kasten',kasten:j,bbox:[k.x0,k.y0,k.x1,k.y1],schwarz:!(k.optional&&labelAnswer)||k.seite===i,
      beschriftung:labelAnswer});
  });
  return out;
}
const settle=async()=>{for(let i=0;i<12;i++)await new Promise(setImmediate);};
function find(text) {return everything().find(n=>n.tagName==='BUTTON'&&n.textContent===text);}
function named(text) {const n=find(text);assert.ok(n,'Missing button: '+text);return n;}
function openDialog() {return everything().filter(n=>n.tagName==='DIALOG'&&n.open).at(-1);}
function texts() {return everything().map(n=>n.textContent).join('\n');}
function lastBody(end) {return calls.filter(c=>c.url.endsWith(end)).at(-1).body;}
async function clickIn(text) {const n=descendants(openDialog()).find(n=>n.tagName==='BUTTON'&&n.textContent===text);
  assert.ok(n,'Missing in window: '+text);assert.ok(!n.disabled,'Disabled: '+text);n.dispatch('click');await settle();}
async function click(text) {const n=named(text);assert.ok(!n.disabled,'Disabled: '+text);n.dispatch('click');await settle();}
async function clickId(id) {const n=document.getElementById(id);assert.ok(!n.disabled,id);n.dispatch('click');await settle();}
async function toPreview() {
  await clickId('sw-weiter');await clickId('sw-weiter');
  for(const text of ['Greta Fiktivhain','14.03.1979','12.03.2025']) {
    await click(text);await click('Stimmt – weiter'); }
  await click('Steht nicht im Bericht');
  await benennenWeiter();
}
// Step 4 "Benennen" with the prefilled (valid) values: on to the result, which computes the preview.
async function benennenWeiter() {await clickId('sw-weiter');}
// Draw a box on page row `row` (1-based), in frame pixels of 1000 x 1000.
async function drawBox(row,x0=400,y0=400,x1=600,y1=500) {
  const frame=descendants(document.getElementById(`sw-zeile-${row}`)).find(n=>(n.className||'').includes('sw-zeichnen'));
  frame.dispatch('pointerdown',{clientX:x0,clientY:y0,button:0,pointerId:1});
  frame.dispatch('pointerup',{clientX:x1,clientY:y1,pointerId:1});await settle();
}
// From step 2 through the taps of step 3 and step 4 to the result.
async function fromStepTwoToPreview() {
  await clickId('sw-weiter');
  for(const text of ['Greta Fiktivhain','14.03.1979','12.03.2025']) {await click(text);await click('Stimmt – weiter');}
  await click('Steht nicht im Bericht');await benennenWeiter();
}
function resultImages() {return descendants(host).filter(n=>n.tagName==='IMG'&&n.src.startsWith('/result-'));}
async function viewPages() {
  for(const img of resultImages()) {
    if (!descendants(host).includes(img)) break;
    img.dispatch('load');await click('Seite angesehen');
  }
}
"""


def browser(scenario, setup=""):
    karten = (SCRIPT.parent / "fund_karten.js").read_text(encoding="utf-8")
    fragen = (SCRIPT.parent / "kasten_fragen.js").read_text(encoding="utf-8")
    fragen += "\n" + (SCRIPT.parent / "legende.js").read_text(encoding="utf-8")
    script = BROWSER + "\n" + setup + "\n" + karten + "\n" + fragen + "\n" + SCRIPT.read_text(encoding="utf-8")
    script += "\n(async()=>{await settle();\n" + scenario
    script += "\n})().catch(e=>{console.error(e);process.exitCode=1;});"
    result = subprocess.run(["node"], input=script, capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr


@needs_node
def test_preview_requires_loaded_and_viewed_pages_then_saves_exact_layout():
    browser(r"""
      await toPreview();
      assert.ok(named('Stimmt so, speichern').disabled);
      assert.ok(named('Seite angesehen').disabled);
      resultImages()[0].dispatch('load');await click('Seite angesehen');
      assert.ok(named('Stimmt so, speichern').disabled);
      resultImages()[1].dispatch('load');await click('Seite angesehen');
      await click('Stimmt so, speichern');
      assert.equal(window.location.href,'/dokumente/7/pdf');
      const saved=calls.at(-1);
      assert.ok(saved.url.endsWith('/schwaerz-assistent/speichern'));
      assert.deepEqual(saved.body,calls.find(c=>c.url.endsWith('/vorschau')).body);
      assert.equal(saved.body.einteilung.felder.name.seite,0);
    """)


@needs_node
@pytest.mark.parametrize("mode", ["changed", "new-finding", "finding"])
def test_changed_preview_or_open_findings_block_save(mode):
    browser(r"""
      await toPreview();await viewPages();
      assert.ok(named('Stimmt so, speichern').disabled);
      assert.ok(!calls.some(c=>c.url.endsWith('/speichern')));
    """, setup=f"responseMode={json.dumps(mode)};")


@needs_node
def test_edit_and_back_clear_viewed_pages_without_saving():
    # naming moved to step 4: changing it there drops the preview; step 5 computes a new one on entering
    browser(r"""
      await toPreview();await viewPages();
      assert.ok(!named('Stimmt so, speichern').disabled);
      assert.ok(!descendants(host).some(n=>n.tagName==='INPUT'&&n.type==='text'),'no name fields in step 5');
      await clickId('sw-zurueck');
      const input=document.getElementById('sw-feld-labor');
      input.value='Anderes Testlabor';input.dispatch('input');
      const n=calls.filter(c=>c.url.endsWith('/vorschau')).length;
      await clickId('sw-weiter');
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,n+1);
      assert.equal(lastBody('/vorschau').einteilung.labor,'Anderes Testlabor');
      assert.ok(named('Stimmt so, speichern').disabled);
      assert.ok(!calls.some(c=>c.url.endsWith('/speichern')));
    """)


@needs_node
def test_failed_page_confirmation_invalidates_previous_approval():
    browser(r"""
      await toPreview();await viewPages();
      assert.ok(!named('Stimmt so, speichern').disabled);
      responseMode='error';await click('Seite angesehen ✓');
      assert.ok(named('Stimmt so, speichern').disabled);
      assert.ok(!document.getElementById('sw-fehler').hidden);
    """)


@needs_node
def test_required_tips_and_field_confirmation():
    browser(r"""
      let dialog=descendants(host).find(n=>n.tagName==='DIALOG');
      dialog.dispatch('cancel');assert.ok(dialog.open);
      await click('Verstanden');await clickId('sw-weiter');await click('Verstanden');
      await clickId('sw-weiter');await click('Verstanden');
      await click('Greta Fiktivhain');await click('Anderes Feld antippen');
      assert.ok(document.getElementById('sw-weiter').disabled);
      await click('Greta Fiktivhain');await click('Stimmt – weiter');
      await click('14.03.1979');await click('Stimmt – weiter');
      await click('12.03.2025');await click('Stimmt – weiter');
      await click('Steht nicht im Bericht');
      // step 4 "Benennen" has its own mandatory window on the first visit, no preview yet
      assert.ok(texts().includes('Was du tust: Gib der Vorlage drei Angaben'));
      dialog=openDialog();dialog.dispatch('cancel');assert.ok(dialog.open);
      await clickIn('Verstanden');
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,0);
      await clickId('sw-weiter');await click('Verstanden');
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,1);
    """, setup="hideTips=false;")


@needs_node
def test_lines_rectangles_and_visible_patient_warning():
    browser(r"""
      const line=descendants(host).find(n=>n.className==='sw-linie');
      assert.equal(line.dataset.etikett,'▲ Kopf – darüber schwarz');
      line.dispatch('keydown',{key:'Home'});await settle();
      await click('Stelle im Kopf freigeben');
      let frame=descendants(host).find(n=>(n.className||'').includes('sw-zeichnen'));
      frame.dispatch('pointerdown',{clientX:100,clientY:100,button:0,pointerId:1});
      frame.dispatch('pointerup',{clientX:300,clientY:180,pointerId:1});await settle();
      assert.ok(document.getElementById('sw-fehler').children.some(n=>n.textContent.includes('innerhalb')));
      await clickId('sw-weiter');
      frame=descendants(host).find(n=>(n.className||'').includes('sw-zeichnen'));
      frame.dispatch('pointerdown',{clientX:400,clientY:400,button:0,pointerId:1});
      frame.dispatch('pointerup',{clientX:600,clientY:500,pointerId:1});await settle();
      const asked=calls.find(c=>c.url.endsWith('/schwaerz-assistent/beschriftung'));
      assert.equal(asked.body.kasten.seite,0);
      // questions instead of a page choice and a tick
      assert.ok(!descendants(host).some(n=>n.tagName==='INPUT'&&n.type==='checkbox'&&n.parent!==host));
      assert.ok(!descendants(host).some(n=>n.tagName==='SELECT'));
      assert.ok(!descendants(host).some(n=>/Arzt/.test(n.textContent)));
      await click('Für jeden Bericht von diesem Labor');await click('Ja, auf jeder Seite');
      assert.ok(texts().includes('Kasten 1 · jeder Bericht · auf jeder Seite'));
      await clickId('sw-weiter');await click('Greta Fiktivhain');
      // the name is not under black: the window offers boxes, never "go on"
      assert.ok(texts().includes('Liegt nicht unter Schwarz.'));
      assert.ok(!find('Stimmt – weiter'));
      let d=openDialog();d.dispatch('cancel');assert.ok(d.open,'stop window must not close on Escape');
      await click('Kasten darüberlegen');
      assert.ok(texts().includes('Kasten 2 angelegt'));
      await click('Stimmt – weiter');
      await click('14.03.1979');await click('Kasten bis zum rechten Rand');await click('Stimmt – weiter');
      await click('12.03.2025');await click('Stimmt – weiter');await click('Steht nicht im Bericht');
      await benennenWeiter();
      const layout=calls.find(c=>c.url.endsWith('/vorschau')).body.einteilung;
      assert.deepEqual(layout.kopf_seiten,[0,0]);  // page 2 took the line of page 1 (not drawn by hand)
      assert.ok(!('kopf' in layout) && !('fuss' in layout),'only lines per page go to the server');
      assert.equal(layout.freigaben.length,0);
      assert.equal(layout.kaesten.length,3);
      assert.equal(layout.kaesten[0].seiten,'alle');
      assert.ok(!('arzt' in layout.kaesten[0]) && !('arzt_schwaerzen' in layout));
      assert.ok(!layout.kaesten[0].optional);
      const near=(a,b)=>Math.abs(a-b)<1e-9;
      const name=layout.kaesten[1];
      assert.equal(name.seite,0);assert.equal(name.seiten,'erste');
      assert.ok(near(name.x0,.096)&&near(name.y0,.096)&&near(name.x1,.304)&&near(name.y1,.124),JSON.stringify(name));
      assert.ok(near(layout.kaesten[2].x1,.99)&&near(layout.kaesten[2].x0,.096),JSON.stringify(layout.kaesten[2]));
      assert.equal(calls.filter(c=>c.url.endsWith('/feld-pruefen')).length,5);  // name and birth date twice (box, then check again)
    """)


@needs_node
def test_schritt_2_zeichnet_server_flaechen_und_einstellungen_neben_der_seite():
    browser(r"""
      const cls=(n,c)=>(n.className||'').split(' ').includes(c);
      const row=(i)=>document.getElementById(`sw-zeile-${i}`);
      // step 1: every page has its own two lines, no header tick; what they mean stands beside the page
      assert.ok(!texts().includes('Mit Kopfzeile'));
      for (const i of [1,2]) {
        assert.equal(descendants(row(i)).filter(n=>cls(n,'sw-linie')).length,2,`two lines on page ${i}`);
        assert.ok(descendants(row(i)).some(n=>cls(n.parent,'seiten-zeile__spalte')&&n.textContent.startsWith('Kopf:')));
      }
      await clickId('sw-weiter');
      assert.ok(calls.some(c=>c.url.endsWith('/schwaerz-assistent/flaechen')),'areas loaded when entering step 2');
      await drawBox(2);
      await click('Für jeden Bericht von diesem Labor');await click('Nur wo „Befund validiert durch“ steht');
      const k=lastBody('/flaechen').einteilung.kaesten[0];
      assert.equal(k.seiten,'folge');assert.equal(k.optional,true);
      // page 2: black box from the server; page 3: label missing -> dashed outline, stays free
      assert.ok(descendants(row(2)).some(n=>cls(n,'sw-kasten')));
      assert.ok(!descendants(row(1)).some(n=>cls(n,'sw-kasten')));
      assert.ok(!descendants(row(3)).some(n=>cls(n,'sw-kasten')));
      const umriss=descendants(row(3)).find(n=>cls(n,'sw-umriss'));
      assert.ok(umriss,'dashed outline on page 3');
      assert.equal(umriss.children[0].textContent,'Hier steht „Befund validiert durch“ nicht – bleibt frei');
      // the box row stands beside the page it was drawn on, page 3 only links to it
      const zeilen=descendants(host).filter(n=>cls(n,'sw-kasten-zeile'));
      assert.equal(zeilen.length,1);
      assert.ok(cls(zeilen[0].parent,'seiten-zeile__spalte') && descendants(row(2)).includes(zeilen[0]));
      assert.ok(texts().includes('Kasten 1 · jeder Bericht · nur wo „Befund validiert durch“ steht'));
      const verweis=descendants(row(3)).find(n=>cls(n,'seiten-zeile__verweis'));
      assert.equal(verweis.textContent,'Kasten 1 (gezogen auf Seite 2)');
      assert.equal(verweis.href,'#sw-zeile-2');
      // the general sentence stands once at the top, not per page
      assert.equal(descendants(host).filter(n=>n.textContent.startsWith('Warum: Was nur in diesem Bericht steht')).length,1);
    """, setup="labelAnswer='Befund validiert durch';initial.seiten.push(structuredClone(initial.seiten[1]));"
               "initial.einteilung.kopf_seiten=[.2,.1,.1];initial.einteilung.fuss_seiten=[1,1,1];")


# --- Step 2 and 5: box questions (spec Z3) -------------------------------------------------------------------------

@needs_node
def test_neuer_kasten_fragt_frage_1_und_nur_hier_bleibt_im_bericht():
    browser(r"""
      const cls=(n,c)=>(n.className||'').split(' ').includes(c);
      await clickId('sw-weiter');
      assert.ok(!document.getElementById('sw-weiter').disabled);
      await drawBox(1);
      const karte=descendants(host).find(n=>cls(n,'sw-kasten-karte'));
      assert.ok(karte,'question card beside the page');
      assert.ok(descendants(document.getElementById('sw-zeile-1')).includes(karte));
      assert.ok(texts().includes('Wofür gilt dieser Kasten?'));
      named('Für jeden Bericht von diesem Labor');
      assert.ok(texts().includes('Warum: Ein Kasten „für jeden Bericht“ kommt in die Vorlage'));
      assert.ok(document.getElementById('sw-weiter').disabled,'open questions block step 2');
      await click('Nur hier, in diesem Bericht');
      assert.ok(!descendants(host).some(n=>cls(n,'sw-kasten-karte')),'card closed after the last answer');
      assert.ok(texts().includes('Kasten 1 · nur hier'));
      named('In die Vorlage übernehmen …');named('Entfernen');
      assert.ok(!document.getElementById('sw-weiter').disabled);
      const k=lastBody('/flaechen').einteilung.kaesten[0];
      assert.equal(k.nur_hier,true);assert.equal(k.seite,0);
      assert.ok(!('antworten' in k) && !('warteAufAntippen' in k),'no wizard state goes to the server');
      // the box of this report carries the word "nur hier" in the picture (never colour alone)
      const etikett=descendants(document.getElementById('sw-zeile-1')).find(n=>cls(n,'sw-kasten-hier'));
      assert.ok(etikett,'label on the report box');assert.equal(etikett.children[0].textContent,'1 · nur hier');
      await fromStepTwoToPreview();
      assert.equal(lastBody('/vorschau').einteilung.kaesten[0].nur_hier,true);
    """)


@needs_node
def test_kasten_seite_1_folgeseiten_und_zurueck():
    browser(r"""
      await clickId('sw-weiter');await drawBox(1);
      await click('Für jeden Bericht von diesem Labor');
      assert.ok(texts().includes('Steht das auch auf den Folgeseiten?'));
      await click('Zurück');
      assert.ok(texts().includes('Wofür gilt dieser Kasten?'));
      await click('Für jeden Bericht von diesem Labor');await click('Nein, nur Seite 1');
      const k=lastBody('/flaechen').einteilung.kaesten[0];
      assert.equal(k.seiten,'erste');assert.ok(!k.nur_hier && !k.optional);
      assert.ok(texts().includes('Kasten 1 · jeder Bericht · nur Seite 1'));
      const vorlageEtikett=descendants(host).find(n=>(n.className||'').includes('sw-kasten-hier--vorlage'));
      assert.ok(vorlageEtikett,'template box carries its own tag');
      assert.equal(vorlageEtikett.children[0].textContent,'1 · Vorlage');
      assert.ok(!descendants(host).some(n=>(n.className||'').includes('sw-kasten-hier--bericht')),'template box: no "nur hier"');
    """)


@needs_node
def test_musterbericht_ohne_frage_1():
    browser(r"""
      await clickId('sw-weiter');await drawBox(2);
      assert.ok(!texts().includes('Wofür gilt dieser Kasten?'));
      assert.ok(texts().includes('Steht das in anderen Berichten auf jeder Folgeseite?'));
      assert.ok(texts().includes('Die App findet neben dem Kasten keinen festen Text'));
      assert.ok(!descendants(host).some(n=>n.tagName==='BUTTON'&&n.textContent.startsWith('Nur wo')));
      await click('Ja, auf jeder Folgeseite');
      const k=lastBody('/flaechen').einteilung.kaesten[0];
      assert.equal(k.seiten,'folge');assert.ok(!k.optional);
    """, setup="initial.muster=true;")


@needs_node
def test_antippen_setzt_anker_punkt():
    browser(r"""
      await clickId('sw-weiter');await drawBox(2);
      await click('Für jeden Bericht von diesem Labor');await click('Anderen Text als Erkennung antippen');
      assert.ok(texts().includes('Tippe auf Seite 2 die Zeile an'));
      assert.ok(document.getElementById('sw-weiter').disabled,'step 2 waits for the tap');
      assert.ok(!find('14.03.1979') && !find('12.03.2025'),'lines with a digit are never offered');
      responseMode='label-refuse';labelAnswer='Befund validiert durch';
      await click('Befund validiert durch');
      assert.ok(document.getElementById('sw-fehler').children.some(n=>n.textContent.includes('nicht als Erkennung')));
      assert.ok(document.getElementById('sw-weiter').disabled,'refused tap: still waiting');
      responseMode='normal';
      await click('Befund validiert durch');
      assert.deepEqual(lastBody('/beschriftung').kasten.anker_punkt,{seite:1,x:.25,y:.6});
      assert.equal(lastBody('/beschriftung').kasten.optional,true);
      const k=lastBody('/flaechen').einteilung.kaesten[0];
      assert.deepEqual(k.anker_punkt,{seite:1,x:.25,y:.6});
      assert.equal(k.seiten,'folge');assert.equal(k.optional,true);
      assert.ok(texts().includes('Kasten 1 · jeder Bericht · nur wo „Befund validiert durch“ steht'));
      assert.ok(!document.getElementById('sw-weiter').disabled);
      await fromStepTwoToPreview();
      assert.deepEqual(lastBody('/vorschau').einteilung.kaesten[0].anker_punkt,{seite:1,x:.25,y:.6});
    """, setup="initial.seiten[1].boxen.push({x0:.1,y0:.5,x1:.4,y1:.7,text:'Befund validiert durch'});")


@needs_node
def test_kreuz_auf_fremder_seite_fragt_ganz_entfernen_oder_fragen_aendern():
    browser(r"""
      const row=(i)=>document.getElementById(`sw-zeile-${i}`);
      const kreuz=(i)=>descendants(row(i)).find(n=>n.className==='kasten-x-klein');
      await clickId('sw-weiter');await drawBox(1);
      await click('Für jeden Bericht von diesem Labor');await click('Ja, auf jeder Seite');
      kreuz(2).dispatch('click');await settle();
      const knoepfe=descendants(openDialog()).filter(n=>n.tagName==='BUTTON').map(n=>n.textContent);
      assert.deepEqual(knoepfe,['Kasten ganz entfernen (alle Seiten)','Fragen ändern','Abbrechen']);
      assert.ok(!knoepfe.some(t=>/frei/i.test(t)),'no releasing on one page in the wizard');
      await clickIn('Abbrechen');
      assert.equal(lastBody('/flaechen').einteilung.kaesten.length,1);
      kreuz(2).dispatch('click');await settle();await clickIn('Fragen ändern');
      assert.ok(texts().includes('Wofür gilt dieser Kasten?'));
      await click('Nur hier, in diesem Bericht');
      assert.equal(lastBody('/flaechen').einteilung.kaesten[0].nur_hier,true);
      assert.ok(!kreuz(2),'a box of this report stands on its own page only');
      // a second box for every page, removed from a page it was not drawn on
      await drawBox(1,700,700,800,800);
      await click('Für jeden Bericht von diesem Labor');await click('Ja, auf jeder Seite');
      kreuz(2).dispatch('click');await settle();await clickIn('Kasten ganz entfernen (alle Seiten)');
      assert.equal(lastBody('/flaechen').einteilung.kaesten.length,1);
      // on its own page the X removes at once
      kreuz(1).dispatch('click');await settle();
      assert.ok(!openDialog());
      assert.equal(lastBody('/flaechen').einteilung.kaesten.length,0);
    """)


@needs_node
def test_ergebnis_zeigt_kasten_zeilen_mit_aendern_und_entfernen():
    browser(r"""
      await clickId('sw-weiter');await drawBox(1);await click('Nur hier, in diesem Bericht');
      await fromStepTwoToPreview();
      assert.ok(texts().includes('Kasten 1 · nur hier'));
      const n=calls.filter(c=>c.url.endsWith('/vorschau')).length;
      await click('In die Vorlage übernehmen …');
      assert.ok(texts().includes('Wofür gilt dieser Kasten?'),'questions again in step 2');
      assert.ok(document.getElementById('sw-schritte').children[1].attrs['aria-current']==='step');
      await click('Zurück zum Ergebnis');
      assert.ok(document.getElementById('sw-fehler').children.some(n=>n.textContent.includes('vorherigen Schritte')),
        'open questions block the way back');
      // after step 4 the lab has a name
      await click('Für jeden Bericht von Testlabor');await click('Nein, nur Seite 1');
      await click('Zurück zum Ergebnis');
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,n+1);
      const k=lastBody('/vorschau').einteilung.kaesten[0];
      assert.equal(k.seiten,'erste');assert.ok(!k.nur_hier);
      assert.ok(texts().includes('Kasten 1 · jeder Bericht · nur Seite 1'));
      await click('Entfernen');
      assert.ok(texts().includes('Tippe „Vorschau erneuern“'));
      await click('Vorschau erneuern');
      assert.equal(lastBody('/vorschau').einteilung.kaesten.length,0);
    """)


@needs_node
def test_haken_nur_bei_beschriftung():
    assert node('kastenKannOptional({beschriftung:"Befund validiert durch"})') is True
    assert node('kastenKannOptional({beschriftung:"Unterschrift",arzt:true})') is True  # no physician exception
    assert node('kastenKannOptional({beschriftung:""})') is False
    assert node('kastenKannOptional({beschriftung:null})') is False
    assert node('kastenKannOptional({beschriftung:undefined})') is False  # not known yet
    assert node('kastenKannOptional({})') is False
    assert node('kastenKannOptional({beschriftung:true})') is False  # the old bool form is no label text
    assert node('kastenKannOptional(null)') is False


# --- Step 3 (tap check, way out per field) and step 4 (cards) -------------------------------------------------

LAYOUT = dict(kopf_seiten=[0], fuss_seiten=[1], kaesten=[])


@needs_node
def test_schritte_fertig_verlangt_schwarz_ueber_name_und_geburtsdatum():
    felder = {key: dict(seite=0, x=.3, y=.4) for key in ["name", "geburtsdatum", "probendatum"]}
    layout = json.dumps({**LAYOUT, "felder": felder})
    assert node(f'schritteFertig({layout}, p => true)')["3"] is True
    assert node(f'schritteFertig({layout}, p => false)')["3"] is False  # tapped but readable: not done
    felder = dict(name=False, geburtsdatum=False, probendatum=dict(seite=0, x=.9, y=.9))
    # nothing tapped that must be black; the sample date is never checked for black
    assert node(f'schritteFertig({json.dumps({**LAYOUT, "felder": felder})}, p => false)')["3"] is True
    felder["geburtsdatum"] = dict(seite=0, x=.3, y=.4)
    assert node(f'schritteFertig({json.dumps({**LAYOUT, "felder": felder})}, p => p.x < .5)')["3"] is True
    assert node(f'schritteFertig({json.dumps({**LAYOUT, "felder": felder})}, p => p.x > .5)')["3"] is False


@needs_node
def test_kasten_aus_box_und_bis_zum_rand():
    k = node('kastenAusBox([.1,.1,.3,.12],0,false)')
    assert (k["seite"], k["seiten"]) == (0, "erste")
    assert [round(k[n], 6) for n in ("x0", "y0", "x1", "y1")] == [.096, .096, .304, .124]
    rand = node('kastenAusBox([.1,.1,.3,.12],2,true)')
    assert (rand["x1"], rand["seiten"]) == (.99, "folge")
    assert round(node('kastenAusBox([.1,.1,.995,.12],0,true)')["x1"], 6) == .999  # never narrower than the text
    for bad in ['kastenAusBox(null,0,false)', 'kastenAusBox([.1,.1,.3],0,false)',
                'kastenAusBox([.1,.1,.3,.12],-1,false)', 'kastenAusBox([NaN,.1,.3,.12],0,false)']:
        assert node(bad) is None
    assert node('bisZumRand({x0:.1,y0:.1,x1:.3,y1:.2,seiten:"alle",beschriftung:"Patient:"})') == {
        "x0": .1, "y0": .1, "x1": .99, "y1": .2, "seiten": "alle", "beschriftung": "Patient:"}
    assert node('bisZumRand({x0:.1,y0:.1,x1:1,y1:.2})')["x1"] == 1


@needs_node
def test_boxen_fuer_feld_zeigt_bei_daten_nur_daten():
    # the server marks dates (werte.ist_datum); the browser has no date pattern of its own
    boxen = json.dumps([{"text": "Greta Fiktivhain", "datum": False}, {"text": "geb. 14.03.1979", "datum": True},
                        {"text": "2026-6-11", "datum": True}, {"text": "Seite 1"}, {"text": "2025-03-12"}])
    assert node(f'boxenFuerFeld({boxen},"probendatum").map(b=>b.text)') == ["geb. 14.03.1979", "2026-6-11"]
    assert len(node(f'boxenFuerFeld({boxen},"name")')) == 5
    assert node('boxenFuerFeld(null,"befunddatum")') == []


@needs_node
def test_tipp_aktionen_und_bestaetigungen():
    assert node('geprueftOhneFeld(["name_schreibweise","geburtsdatum_abweichung"],"name")') == ["geburtsdatum_abweichung"]
    assert node('geprueftOhneFeld(undefined,"name")') == []
    assert node('geprueftMit(["name_schreibweise"],["name_schreibweise","geburtsdatum_abweichung","quatsch"])') == [
        "name_schreibweise", "geburtsdatum_abweichung"]
    checks = json.dumps([{"art": "name_abweichend", "aktionen": [{"art": "dieselbe_person", "geprueft": "name_schreibweise"}]},
                         {"art": "nicht_unter_schwarz", "aktionen": [{"art": "kasten_darueber"}]}])
    assert len(node(f'offenePruefungen({checks},[])')) == 2
    assert node(f'offenePruefungen({checks},["name_schreibweise"]).map(p=>p.art)') == ["nicht_unter_schwarz"]
    assert node('offenePruefungen(undefined,[])') == []
    assert node('tippAktion({art:"kasten_darueber"})') == {"typ": "kasten", "bisRand": False}
    assert node('tippAktion({art:"kasten_bis_rand"})') == {"typ": "kasten", "bisRand": True}
    assert node('tippAktion({art:"selbst_ziehen",schritt:2})') == {"typ": "schritt", "schritt": 2}
    assert node('tippAktion({art:"dieselbe_person",geprueft:"name_schreibweise"})') == {
        "typ": "geprueft", "wert": "name_schreibweise"}
    assert node('tippAktion({art:"kunde_stimmt"})') == {"typ": "kunde_stimmt", "wert": "geburtsdatum_abweichung"}
    for art in ("falscher_kunde", "bericht_entfernen"):
        assert node(f'tippAktion({{art:"{art}"}})') == {"typ": "entfernen"}
    for art in ("anderes_feld", "anderes_datum", "unbekannt"):
        assert node(f'tippAktion({{art:"{art}"}})') == {"typ": "bleiben"}
    assert node('tippAktion(null)') == {"typ": "bleiben"}


@needs_node
def test_karten_aktionen_im_assistenten():
    # without server actions (finding model not there yet): named actions, hard ones never with one click
    zuordnung = node('kartenFund({schluessel:"z",art:"zuordnung",status:"offen"},[],[])')
    assert zuordnung["aktion"]["art"] == "bestaetigen" and zuordnung["aktion"]["pflichtfenster"] is True
    assert zuordnung["aktionen_weitere"][0]["art"] == "bericht_entfernen"
    assert node('kartenAktion({schluessel:"z"},{art:"bestaetigen",pflichtfenster:true,grund:"labor_vertippt"})') == {
        "typ": "post", "pfad": "/pdf/bestaetigen",
        "body": {"schluessel": "z", "wo": "anlernen", "bestaetigt": True, "grund": "labor_vertippt"}}
    assert node('kartenAktion({schluessel:"n"},{art:"bestaetigen"})')["body"] == {"schluessel": "n", "wo": "anlernen"}
    hart = node('kartenFund({schluessel:"0|t",art:"schwaerz_treffer",hart:true,ausnahme_moeglich:true},[],[])')
    assert [hart["aktion"]["art"], hart["aktionen_weitere"][0]["art"]] == ["kasten_ziehen", "akzeptieren"]
    assert hart["aktionen_weitere"][0]["pflichtfenster"] is True
    assert node('kartenAktion({schluessel:"0|t"},{art:"akzeptieren"})')["body"] == {
        "schluessel": "0|t", "bestaetigt": False, "wo": "anlernen"}
    assert node('kartenAktion({},{art:"kasten_ziehen"})') == {"typ": "schritt", "schritt": 2}
    assert node('kartenAktion({art:"probendatum"},{art:"zu_schritt"})') == {"typ": "schritt", "schritt": 3, "feld": "probendatum"}
    assert node('kartenAktion({},{art:"code_antwort"})') == {"typ": "unbekannt"}
    assert node('kartenAktion({},{art:"bericht_entfernen"})') == {"typ": "entfernen"}
    # label missing without server action: matched to the wizard hint with the box index -> "only where the label is"
    text = "Seite 2: Die Beschriftung 'Befund validiert durch' wurde nicht gefunden."
    fund = json.dumps({"art": "beschriftung_fehlt", "meldung": text})
    hinweise = json.dumps([{"schritt": 2, "text": text, "kasten": 1}])
    mit = node(f'kartenFund({fund},{hinweise},[{{}},{{beschriftung:"Befund validiert durch"}}])')
    assert mit["aktionen_weitere"] == [{"art": "nur_mit_beschriftung", "kasten": 1,
                                        "text": "Nur dort schwärzen, wo die Beschriftung steht"}]
    assert node(f'kartenFund({fund},{hinweise},[{{}},{{beschriftung:"X",optional:true}}])')["aktionen_weitere"] == []
    assert node(f'kartenFund({fund},{hinweise},[{{}},{{beschriftung:null}}])')["aktionen_weitere"] == []
    assert node('kartenAktion({},{art:"nur_beschriftung",kasten:1})') == {"typ": "nur_beschriftung", "kasten": 1}


# Findings as pdfweg._funde builds them (pipeline/pdf_fund_text.py): stage, texts, server actions.
def _aktion(art, text, pflichtfenster=False, schritt=None, wert=None):
    return {"art": art, "text": text, "pflichtfenster": pflichtfenster, "schritt": schritt, "wert": wert}


TREFFER = {"schluessel": "0|t", "art": "schwaerz_treffer", "status": "offen", "stufe": "stopp", "seite": 0,
           "bbox": [.1, .1, .3, .12], "hart": True, "ausnahme_moeglich": True, "rolle": "Nachname",
           "titel": "Seite 1: Ein Nachname ist noch lesbar.", "was_passiert": "Synthetisch.", "warum": "Synthetisch.",
           "aktion": _aktion("kasten_ziehen", "Kasten darüberlegen"),
           "aktionen_weitere": [_aktion("akzeptieren", "Ist kein Kundendatum", True),
                                _aktion("zu_schritt", "In Schritt 2 ziehen", schritt=2)],
           "herkunft": None, "gewicht": 8}
ABWEICHUNG = {"schluessel": "zuordnung|abweichung|x", "art": "zuordnung", "regel": "abweichung", "status": "offen",
              "stufe": "stopp", "seite": None, "hart": False, "titel": "Stopp: Das Geburtsdatum passt nicht.",
              "was_passiert": "Synthetisch.", "warum": "Synthetisch.",
              "aktion": _aktion("bericht_entfernen", "Falscher Kunde – Bericht hier entfernen", True),
              "aktionen_weitere": [_aktion("bestaetigen", "Der Kunde stimmt – das Datum ist falsch …", True)],
              "herkunft": None, "gewicht": 5}
PROBE = {"schluessel": "probendatum|x", "art": "probendatum", "status": "offen", "stufe": "entscheiden", "seite": None,
         "hart": False, "titel": "Das Probendatum fehlt oder ist nicht lesbar.", "was_passiert": "Synthetisch.",
         "warum": "Synthetisch.", "aktion": _aktion("probendatum_eintippen", "Übernehmen"),
         "aktionen_weitere": [_aktion("zu_schritt", "Datum in Schritt 3 antippen", schritt=3)],
         "herkunft": None, "gewicht": 0}
BESCHRIFTUNG = {"schluessel": "beschriftung_fehlt|1|x", "art": "beschriftung_fehlt", "status": "offen",
                "stufe": "entscheiden", "seite": 1, "kasten": 0, "hart": False,
                "titel": "Seite 2: Die Beschriftung „Befund validiert durch“ steht hier nicht.",
                "was_passiert": "Synthetisch.", "warum": "Synthetisch.",
                "aktion": _aktion("bestaetigen", "Kasten sitzt richtig"),
                "aktionen_weitere": [_aktion("nur_mit_beschriftung", "Nur dort schwärzen, wo die Beschriftung steht",
                                             schritt=2)],
                "herkunft": None, "gewicht": 1}


@needs_node
def test_server_aktionen_im_assistenten():
    karte = lambda fund, kaesten="[]", geprueft="undefined": node(
        f'kartenFund({json.dumps(fund)},[],{kaesten},{geprueft})')
    # "Kasten darüberlegen" lays a template box over the marked spot; "In Schritt 2 ziehen" jumps there
    t = karte(TREFFER)
    assert [a["art"] for a in [t["aktion"], *t["aktionen_weitere"]]] == ["kasten_ziehen", "akzeptieren", "zu_schritt"]
    assert node(f'kartenAktion({json.dumps(TREFFER)},{json.dumps(TREFFER["aktion"])})') == {
        "typ": "kasten", "seite": 0, "bbox": [.1, .1, .3, .12]}
    assert node(f'kartenAktion({json.dumps(TREFFER)},{json.dumps(TREFFER["aktionen_weitere"][1])})') == {
        "typ": "schritt", "schritt": 2, "feld": None}
    assert node(f'kartenAktion({json.dumps(TREFFER)},{json.dumps(TREFFER["aktionen_weitere"][0])})')["body"] == {
        "schluessel": "0|t", "bestaetigt": True, "wo": "anlernen"}
    # differing birth date: the removal window replaces the card window; confirming uses the wizard's own window
    z = karte(ABWEICHUNG)
    assert z["aktion"]["art"] == "bericht_entfernen" and z["aktion"]["pflichtfenster"] is False
    best = z["aktionen_weitere"][0]
    assert best["fenster"] == "kunde_stimmt" and best["pflichtfenster"] is False
    assert node(f'kartenAktion({json.dumps(ABWEICHUNG)},{json.dumps(best)})') == {
        "typ": "post", "pfad": "/pdf/bestaetigen", "fenster": "kunde_stimmt",
        "body": {"schluessel": ABWEICHUNG["schluessel"], "wo": "anlernen", "bestaetigt": True, "grund": "labor_vertippt"}}
    kein_beleg = {**ABWEICHUNG, "regel": "kein_beleg"}
    kb = karte(kein_beleg)["aktionen_weitere"][0]
    assert kb["pflichtfenster"] is True and "fenster" not in kb
    assert node(f'kartenAktion({json.dumps(kein_beleg)},{json.dumps(kb)})')["body"]["grund"] == "kein_beleg"
    # the sample date is typed in on the card (fixed, weight 0) or tapped again in step 3
    p = karte(PROBE)
    assert [p["aktion"]["art"], p["aktionen_weitere"][0]["feld"]] == ["probendatum_eintippen", "probendatum"]
    assert node(f'kartenAktion({json.dumps(PROBE)},{json.dumps(PROBE["aktion"])},{{wert:"03.11.2026"}})') == {
        "typ": "post", "pfad": "/pdf/probendatum", "body": {"datum": "03.11.2026"}}
    # label missing: the server's "only where the label is" needs a label on that box
    b = karte(BESCHRIFTUNG, '[{beschriftung:"Befund validiert durch"}]')
    assert [a["art"] for a in [b["aktion"], *b["aktionen_weitere"]]] == ["bestaetigen", "nur_mit_beschriftung"]
    assert b["aktionen_weitere"][0]["kasten"] == 0
    assert node(f'kartenAktion({json.dumps(BESCHRIFTUNG)},{json.dumps(b["aktionen_weitere"][0])})') == {
        "typ": "nur_beschriftung", "kasten": 0}
    assert karte(BESCHRIFTUNG, '[{beschriftung:null}]')["aktionen_weitere"] == []
    assert karte(BESCHRIFTUNG, '[{beschriftung:"X",optional:true}]')["aktionen_weitere"] == []
    # final check without a place: look at the pages again
    assert node('kartenAktion({},{art:"seiten_durchsehen"})') == {"typ": "durchsehen"}
    # a code question is answered on the check page after saving
    code = karte({"art": "code_verdacht", "status": "offen", "warum": "Ein Code enthält oft eine Nummer.",
                  "aktion": _aktion("code_antwort", "Schwärzen", wert="schwaerzen"),
                  "aktionen_weitere": [_aktion("code_antwort", "Kein Code", wert="kein_code")]})
    assert [code["aktion"]["art"], code["aktionen_weitere"]] == ["zum_speichern", []]
    assert code["was_passiert"].startswith("Beantworte die Code-Frage nach dem Speichern auf der Prüfseite.")
    assert code["warum"].startswith("Ein Code enthält oft eine Nummer.")


@needs_node
def test_erledigte_funde_nennen_wo_bestaetigt():
    name = {"schluessel": "name_fehlt|ohne_datum|x", "art": "name_fehlt", "regel": "ohne_datum", "status": "bestaetigt",
            "titel": "Der Name deiner Kundin/deines Kunden steht nirgends in diesem Bericht.", "herkunft": "anlernen",
            "gewicht": 3}
    karte = lambda fund, geprueft: node(f'kartenFund({json.dumps(fund)},[],[],{json.dumps(geprueft)})')
    # confirmed while tapping (felder_geprueft): "beim Antippen bestätigt", never asked again
    beim = karte(name, ["name_schreibweise"])
    assert [beim["titel"], beim["herkunft"]] == ["Name: anders geschrieben als beim Kunden", "anlernen"]
    geb = karte({**ABWEICHUNG, "status": "bestaetigt", "herkunft": "anlernen"}, ["geburtsdatum_abweichung"])
    assert geb["titel"].startswith("Geburtsdatum: weicht ab") and geb["herkunft"] == "anlernen"
    # confirmed with a button in step 4: "hier bestätigt"
    hier = karte({**BESCHRIFTUNG, "status": "bestaetigt", "herkunft": "anlernen"}, ["name_schreibweise"])
    assert hier["herkunft"] is None and hier["titel"].endswith(" – hier bestätigt")
    assert karte(name, [])["titel"].endswith(" – hier bestätigt")
    # confirmed on the check page or settled by itself: unchanged
    assert karte({**name, "herkunft": "pruefseite"}, [])["herkunft"] == "pruefseite"
    assert karte({**name, "status": "erledigt", "herkunft": None}, [])["titel"] == name["titel"]
    # the risk items follow the cards
    risiko = {"stufe": "niedrig", "summe": 1, "posten": [
        {"art": "beschriftung_fehlt", "titel": "x", "gewicht": 1, "schluessel": BESCHRIFTUNG["schluessel"], "wo": "anlernen"},
        {"art": "name_fehlt", "titel": "y", "gewicht": 3, "schluessel": name["schluessel"], "wo": "anlernen"}]}
    funde = json.dumps([hier, beim])
    angezeigt = node(f'risikoAnzeige({json.dumps(risiko)},{funde})')["posten"]
    assert [(p["titel"], p["wo"]) for p in angezeigt] == [(hier["titel"], None), ("y", "anlernen")]
    assert node('risikoAnzeige(null,[])') is None


@needs_node
def test_speicherbar_nur_ohne_offene_punkte_ausser_code():
    gesehen = [{"angesehen": True}, {"angesehen": True}]
    def ok(status, funde, seiten=gesehen):
        return node(f'speicherbar({json.dumps(dict(status=status, funde=funde, seiten=seiten))})')
    assert ok("bereit", []) is True
    code = {"art": "code_verdacht", "status": "offen"}
    assert ok("pruefen", [code]) is True  # answered on the check page after saving
    assert ok("pruefen", [code], [{"angesehen": True}, {"angesehen": False}]) is False
    assert ok("pruefen", [code, {"art": "name_fehlt", "status": "offen"}]) is False
    assert ok("bereit", [{"art": "name_fehlt"}]) is False  # no status = open
    assert ok("bereit", [{"art": "lesbarkeit", "status": "komisch"}]) is False  # unknown status = open
    assert ok("pruefen", []) is False
    assert ok("bereit", [{"art": "x", "status": "bestaetigt"}, {"art": "y", "status": "ausnahme"}]) is True
    assert node('speicherbar(null)') is False


@needs_node
def test_hinweis_gruppen_und_was_fehlt():
    text = "Seite 2: Die Beschriftung 'X' wurde nicht gefunden."
    hinweise = json.dumps([{"schritt": 2, "text": text, "kasten": 0},
                           {"schritt": 2, "text": "Seite 3: Die Beschriftung 'Y' wurde nicht gefunden.", "kasten": 1},
                           {"schritt": 3, "text": "Das Geburtsdatum (Seite 1) ist im PDF noch sichtbar."},
                           {"schritt": 2, "text": "Dieser Kasten haengt an keiner Beschriftung."}])
    g = node(f'hinweisGruppen({hinweise},[{{meldung:{json.dumps(text)}}}])')
    assert [h["kasten"] for h in g["kasten"]] == [1]
    assert [h["rolle"] for h in g["feld"]] == ["geburtsdatum"]
    assert g["info"] == ["Dieser Kasten haengt an keiner Beschriftung."]
    # server findings carry the box index and the page: matched by both, not by the text
    server = json.dumps([{"art": "beschriftung_fehlt", "kasten": 1, "seite": 2, "meldung": "anders"}])
    assert node(f'hinweisGruppen({hinweise},{server})')["kasten"] == [
        {"schritt": 2, "text": text, "kasten": 0, "index": 0}]
    andere_seite = json.dumps([{"art": "beschriftung_fehlt", "kasten": 1, "seite": 0, "meldung": "anders"}])
    assert [h["kasten"] for h in node(f'hinweisGruppen({hinweise},{andere_seite})')["kasten"]] == [0, 1]
    assert node('speichernFehlt(["① Seite 1: Name lesbar"],[2],false)') == (
        "Speichern geht, sobald erledigt ist: ① Seite 1: Name lesbar · Seite 2 ansehen.")
    assert node('speichernFehlt([],[],false)') == ""
    assert node('speichernFehlt([],[],false,true)') == "Beantworte die Code-Frage nach dem Speichern auf der Prüfseite."
    assert node('speichernFehlt([],[1],false,true)').endswith(
        "Seite 1 ansehen. Beantworte die Code-Frage nach dem Speichern auf der Prüfseite.")
    assert node('speichernFehlt([],[],true)').startswith("Speichern geht, sobald die Vorschau")


@needs_node
def test_anders_geschriebener_name_wird_gemerkt_und_verfaellt_beim_neu_antippen():
    browser(r"""
      await clickId('sw-weiter');await clickId('sw-weiter');
      checkAnswers.name=[NAME_ANDERS];
      await click('Greta Fiktivhain');
      assert.ok(texts().includes('Im Bericht: Greta Fiktivhain'));
      assert.ok(texts().includes('Beim Kunden KD-TEST: Greta Fiktiv'));
      assert.ok(!find('Stimmt – weiter'));
      await click('Dieselbe Person, anders geschrieben');
      assert.ok(texts().includes('du hast bestätigt: dieselbe Person'));
      await click('Stimmt – weiter');
      await click('14.03.1979');await click('Stimmt – weiter');await click('12.03.2025');await click('Stimmt – weiter');
      await click('Steht nicht im Bericht');await benennenWeiter();
      assert.deepEqual(lastBody('/vorschau').einteilung.felder_geprueft,['name_schreibweise']);
      checkAnswers.name=[];
      await click('3 Daten antippen');await click('Name');
      await click('Greta Fiktivhain');
      assert.deepEqual(lastBody('/feld-pruefen').einteilung.felder_geprueft,[]);
      await click('Stimmt – weiter');
      await clickId('sw-weiter');await benennenWeiter();
      assert.ok(!('felder_geprueft' in lastBody('/vorschau').einteilung));
    """)


@needs_node
def test_abweichendes_geburtsdatum_stoppt_bis_bestaetigt():
    browser(r"""
      await clickId('sw-weiter');await clickId('sw-weiter');
      checkAnswers.geburtsdatum=[GEB_ANDERS];
      await click('Greta Fiktivhain');await click('Stimmt – weiter');
      await click('14.03.1979');
      assert.ok(texts().includes('Beim Kunden KD-TEST: 15.03.1979'));
      let d=openDialog();d.dispatch('cancel');assert.ok(d.open);
      await click('Falsches Datum angetippt – anderes wählen');
      assert.ok(!openDialog());
      named('Geburtsdatum');assert.ok(texts().includes('offen'));
      await click('14.03.1979');await click('Der Kunde stimmt – das Datum ist falsch …');
      assert.ok(texts().includes('Zur Kundenseite'));
      const ok=named('Richtiger Kunde – so bestätigen');assert.ok(ok.disabled);
      d=openDialog();d.dispatch('cancel');assert.ok(d.open);
      const tick=descendants(d).find(n=>n.tagName==='INPUT'&&n.type==='checkbox');
      tick.checked=true;tick.dispatch('change');
      await clickIn('Richtiger Kunde – so bestätigen');
      assert.ok(texts().includes('Das Labor hat sich vertippt'));
      await click('Stimmt – weiter');
      await click('12.03.2025');await click('Stimmt – weiter');await click('Steht nicht im Bericht');
      await benennenWeiter();
      assert.deepEqual(lastBody('/vorschau').einteilung.felder_geprueft,['geburtsdatum_abweichung']);
    """)


@needs_node
def test_falscher_kunde_entfernt_den_bericht_nach_pflichtfenster():
    browser(r"""
      await clickId('sw-weiter');await clickId('sw-weiter');
      checkAnswers.geburtsdatum=[GEB_ANDERS];
      await click('Greta Fiktivhain');await click('Stimmt – weiter');
      await click('14.03.1979');await click('Falscher Kunde – Bericht hier entfernen');
      assert.ok(texts().includes('Bericht bei KD-TEST entfernen?'));
      const d=openDialog();d.dispatch('cancel');assert.ok(d.open);
      await clickIn('Abbrechen');assert.equal(submitted.length,0);
      await click('14.03.1979');await click('Falscher Kunde – Bericht hier entfernen');await clickIn('Bericht entfernen');
      assert.deepEqual(submitted,[{method:'post',action:'/dokumente/7/entfernen'}]);
    """)


@needs_node
def test_selbst_ziehen_und_bis_zum_rechten_rand():
    browser(r"""
      descendants(host).find(n=>n.className==='sw-linie').dispatch('keydown',{key:'Home'});await settle();
      await clickId('sw-weiter');await clickId('sw-weiter');
      await click('Greta Fiktivhain');await click('Selbst ziehen (Schritt 2)');
      assert.ok(texts().includes('Seite 1: Hier fehlt Schwarz.'));
      assert.ok(everything().some(n=>n.className==='sw-ziel'));
      await click('Kasten genau hier anlegen');
      assert.ok(!find('Kasten genau hier anlegen'));
      await click('bis zum rechten Rand verlängern');
      assert.ok(named('bis zum rechten Rand verlängern').disabled);
      await click('Zurück zu Schritt 3 – Name');
      await click('Greta Fiktivhain');await click('Stimmt – weiter');
      await click('14.03.1979');await click('Kasten darüberlegen');await click('Stimmt – weiter');
      await click('12.03.2025');await click('Stimmt – weiter');await click('Steht nicht im Bericht');
      await benennenWeiter();
      const k=lastBody('/vorschau').einteilung.kaesten;
      assert.equal(k.length,2);assert.equal(k[0].x1,.99);assert.equal(k[0].seiten,'erste');
    """)


@needs_node
def test_labor_ohne_name_und_geburtsdatum_und_ohne_probendatum():
    browser(r"""
      await clickId('sw-weiter');await clickId('sw-weiter');
      await click('Dieses Labor druckt keinen Patientennamen');
      assert.ok(texts().includes('Achtung: Eine Patienten-Nummer (z. B. Pat.ID) muss trotzdem unter einem Kasten liegen.'));
      let d=openDialog();d.dispatch('cancel');assert.ok(d.open);
      await clickIn('Stimmt, kein Name');
      await click('Dieses Labor druckt kein Geburtsdatum');
      assert.ok(texts().includes('bei jedem Bericht: Richtiger Kunde?'));
      await clickIn('Verstanden');
      assert.ok(texts().includes('Tippe im Bild auf das Probendatum. (Pflicht)'));
      assert.ok(texts().includes('Daten als Liste zeigen (Tastatur, 2 auf dieser Seite)'));
      await click('Kein Probendatum im Bericht');
      assert.ok(texts().includes('das der Probe am nächsten ist'));
      await clickIn('Verstanden – Datum antippen');
      assert.ok(texts().includes('Tippe im Bild auf das Probendatum. (Pflicht)'));
      assert.ok(document.getElementById('sw-weiter').disabled);
      await click('12.03.2025');await click('Stimmt – weiter');await click('Steht nicht im Bericht');
      await benennenWeiter();
      const f=lastBody('/vorschau').einteilung.felder;
      assert.equal(f.name,false);assert.equal(f.geburtsdatum,false);assert.equal(f.befunddatum,null);
    """)


@needs_node
def test_ergebnis_karten_bestaetigen_und_nur_wo_beschriftung():
    browser(r"""
      await clickId('sw-weiter');
      const frame=descendants(host).find(n=>(n.className||'').includes('sw-zeichnen'));
      frame.dispatch('pointerdown',{clientX:400,clientY:400,button:0,pointerId:1});
      frame.dispatch('pointerup',{clientX:600,clientY:500,pointerId:1});await settle();
      await click('Für jeden Bericht von diesem Labor');await click('Ja, auf jeder Seite');
      await fromStepTwoToPreview();
      assert.ok(texts().includes('2 Dinge sind noch zu tun.'));
      assert.ok(!texts().includes('ergänze Schwarz'));
      assert.ok(texts().includes('Zur Kenntnis (1)'));
      const n=calls.filter(c=>c.url.endsWith('/vorschau')).length;
      await click('Nur dort schwärzen, wo die Beschriftung steht');
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,n+1);
      assert.equal(lastBody('/vorschau').einteilung.kaesten[0].optional,true);
      assert.ok(!find('Nur dort schwärzen, wo die Beschriftung steht'));
      await viewPages();
      assert.ok(named('Stimmt so, speichern').disabled);
      assert.ok(document.getElementById('sw-was-fehlt').textContent.startsWith('Speichern geht, sobald erledigt ist: ①'));
      await click('Richtiger Kunde – Name steht nicht drin');
      assert.deepEqual(lastBody('/pdf/bestaetigen'),{schluessel:'name_fehlt|',wo:'anlernen'});
      await click('Kasten sitzt richtig');
      assert.ok(!named('Stimmt so, speichern').disabled);
      assert.equal(document.getElementById('sw-was-fehlt').textContent,'');
    """, setup=r"""
      labelAnswer='Befund validiert durch';
      const meldung="Seite 2: Die Beschriftung 'Befund validiert durch' wurde nicht gefunden.";
      previewExtra=()=>({funde:[
        {schluessel:'name_fehlt|',art:'name_fehlt',status:'offen',meldung:'Name fehlt',hart:false},
        {schluessel:'beschriftung_fehlt|1',art:'beschriftung_fehlt',status:'offen',seite:1,meldung,hart:false}],
        hinweise:[{schritt:2,text:meldung,kasten:0},{schritt:2,text:'Dieser Kasten haengt an keiner Beschriftung.'}]});
    """)


@needs_node
def test_lesbarer_name_im_ergebnis_kasten_in_schritt_2_oder_ausnahme():
    browser(r"""
      await toPreview();
      assert.ok(texts().includes('ergänze Schwarz'));
      assert.ok(everything().some(n=>(n.className||'').includes('fk-marke-stopp')));
      await click('In Schritt 2 Kasten ziehen');
      assert.ok(texts().includes('Seite 1: Hier fehlt Schwarz.'));
      await click('Kasten genau hier anlegen');await click('Zurück zum Ergebnis');
      const k=lastBody('/vorschau').einteilung.kaesten;
      assert.equal(k.length,1);assert.equal(k[0].seiten,'erste');
      await click('Ist kein Kundendatum');
      assert.ok(texts().includes('Wirklich so an Claude geben?'));
      await clickIn('Abbrechen');
      assert.ok(!calls.some(c=>c.url.endsWith('/pdf/ausnahme')));
      await click('Ist kein Kundendatum');await clickIn('Ist kein Kundendatum');
      assert.deepEqual(lastBody('/pdf/ausnahme'),{schluessel:'0|t',bestaetigt:true,wo:'anlernen'});
      assert.ok(!texts().includes('ergänze Schwarz'));
    """, setup=r"""
      previewExtra=()=>({funde:[{schluessel:'0|t',art:'schwaerz_treffer',status:'offen',seite:0,bbox:[.1,.1,.3,.12],
        hart:true,ausnahme_moeglich:true,meldung:'Seite 1: Ein Nachname ist noch sichtbar.'}]});
    """)


@needs_node
def test_code_frage_sperrt_das_speichern_der_vorlage_nicht():
    browser(r"""
      await toPreview();
      named('Erst speichern, dann auf der Prüfseite beantworten');
      assert.ok(!find('Kein Code'));
      assert.ok(texts().includes('nach dem Speichern auf der Prüfseite'));
      await viewPages();
      await click('Stimmt so, speichern');
      assert.equal(window.location.href,'/dokumente/7/pdf');
    """, setup=r"""
      previewExtra={funde:[{schluessel:'code|0|code|0',art:'code_verdacht',status:'offen',seite:0,bbox:[.5,.5,.6,.6],
        flaeche:'0|code|0',aktion:{art:'code_antwort',text:'Schwärzen'},aktionen_weitere:[{art:'code_antwort',text:'Kein Code'}]}]};
    """)


@needs_node
def test_risiko_hoch_fragt_vor_dem_speichern():
    browser(r"""
      await toPreview();await viewPages();
      assert.ok(texts().includes('Risiko: hoch · 2 Punkte bestätigt'));
      await click('Stimmt so, speichern');
      // the wizard's own window, not the release window of the check page; a warning, not a lock (spec goal 5)
      const d=openDialog(), t=descendants(d).map(n=>n.textContent);
      assert.equal(d.children[0].textContent,'Vorlage speichern – bei diesem Bericht ist noch unklar, wem er gehört');
      assert.ok(!texts().includes('Du gibst frei mit Risiko hoch.'));
      assert.ok(t.includes('Das hast du auf deine eigene Prüfung bestätigt:'));
      assert.ok(t.includes('Was passiert: Die Vorlage wird gespeichert. Sie merkt sich nur, wo Name, Datum und Kästen '
        +'stehen – nie, was dort steht. Dass du den Kunden bestätigt hast, gilt nur für diesen einen Bericht. Beim '
        +'nächsten Bericht dieses Labors prüft die App wieder neu. Diesen Bericht gibt die App erst an Claude frei, '
        +'wenn du die Zuordnung vor der Freigabe noch einmal bestätigst.'));
      assert.ok(t.includes('Warum: Die Vorlage ist für alle künftigen Berichte da. Wem ein einzelner Bericht gehört, '
        +'entscheidest du bei jedem Bericht neu.'));
      assert.ok(texts().includes('Seite 1: Ein Nachname war lesbar'));
      assert.ok(!texts().includes('Trotzdem speichern'));
      const knoepfe=descendants(d).filter(n=>n.tagName==='BUTTON');
      assert.deepEqual(knoepfe.map(b=>[b.textContent,b.className||'']),
        [['Vorlage speichern',''],['Noch einmal ansehen','zweitrangig']]);
      d.dispatch('cancel');assert.ok(d.open);
      await clickIn('Noch einmal ansehen');
      assert.ok(!calls.some(c=>c.url.endsWith('/speichern')));
      await click('Stimmt so, speichern');await clickIn('Vorlage speichern');
      assert.equal(window.location.href,'/dokumente/7/pdf');
    """, setup=r"""
      previewExtra={risiko:{stufe:'hoch',summe:13,posten:[{art:'schwaerz_treffer',titel:'Seite 1: Ein Nachname war lesbar',
        gewicht:8,seite:0,schluessel:'0|t',wo:'pruefseite'},{art:'zuordnung',titel:'Geburtsdatum weicht ab',
        gewicht:5,seite:null,schluessel:'z',wo:'anlernen'}]}};
    """)


@needs_node
def test_kasten_darueberlegen_legt_einen_vorlagen_kasten_und_zeichnet_neu():
    browser(r"""
      await toPreview();
      assert.ok(texts().includes('legt „Kasten darüberlegen“ den Kasten in die Vorlage'));
      const n=calls.filter(c=>c.url.endsWith('/vorschau')).length;
      await click('Kasten darüberlegen');
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,n+1);
      const k=lastBody('/vorschau').einteilung.kaesten;
      assert.equal(k.length,1);assert.equal(k[0].seiten,'erste');
      assert.ok(k[0].x0<.1&&k[0].x1>.3&&k[0].y0<.1&&k[0].y1>.12);
      assert.ok(!texts().includes('ergänze Schwarz'));
      assert.equal(resultImages().length,2);
    """, setup=f"const TREFFER={json.dumps(TREFFER)};" + r"""
      previewExtra=(body)=>(body.einteilung.kaesten.length?{}:{funde:[TREFFER]});
    """)


@needs_node
def test_abweichendes_geburtsdatum_im_ergebnis_und_gesperrtes_speichern():
    browser(r"""
      await toPreview();await viewPages();
      assert.ok(named('Stimmt so, speichern').disabled);
      await click('Der Kunde stimmt – das Datum ist falsch …');
      assert.ok(texts().includes('Das Labor hat sich vertippt'));
      assert.ok(texts().includes('Zählt für den Risikowert: mittel.'));
      await clickIn('Zurück');
      assert.ok(!calls.some(c=>c.url.endsWith('/pdf/bestaetigen')));
      await click('Der Kunde stimmt – das Datum ist falsch …');
      const tick=descendants(openDialog()).find(n=>n.tagName==='INPUT'&&n.type==='checkbox');
      tick.checked=true;tick.dispatch('change');
      await clickIn('Richtiger Kunde – so bestätigen');
      assert.deepEqual(lastBody('/pdf/bestaetigen'),{schluessel:'zuordnung|abweichung|x',wo:'anlernen',bestaetigt:true,
        grund:'labor_vertippt'});
      assert.ok(texts().includes('– hier bestätigt'));
      // the server still refuses (state changed meanwhile): its message stands on the card, the preview stays
      responseMode='save-refuse';
      previewState.funde[0].status='offen';
      await click('Stimmt so, speichern');
      assert.ok(texts().includes('Kläre zuerst, wessen Bericht das ist.'));
      assert.ok(descendants(host).some(n=>n.attrs&&n.attrs.role==='alert'&&n.textContent==='Kläre zuerst, wessen Bericht das ist.'));
      assert.equal(window.location.href,undefined);
      assert.equal(resultImages().length,2);
      named('Falscher Kunde – Bericht hier entfernen');
    """, setup=f"const ABWEICHUNG={json.dumps(ABWEICHUNG)};" + r"""
      previewExtra={funde:[ABWEICHUNG]};
    """)


@needs_node
def test_probendatum_im_ergebnis_eintippen():
    browser(r"""
      await toPreview();
      const input=everything().find(n=>n.tagName==='INPUT'&&n.placeholder==='TT.MM.JJJJ');
      input.value='03.11.2026';
      await click('Übernehmen');
      assert.deepEqual(lastBody('/pdf/probendatum'),{datum:'03.11.2026'});
      assert.ok(!find('Übernehmen'));
    """, setup=f"const PROBE={json.dumps(PROBE)};" + r"""
      previewExtra={funde:[PROBE]};
    """)


@needs_node
def test_abgelehnte_karten_aktion_laesst_die_vorschau_stehen():
    browser(r"""
      await toPreview();await viewPages();
      const n=calls.filter(c=>c.url.endsWith('/vorschau')).length;
      responseMode='refuse';
      await click('Richtiger Kunde – Name steht nicht drin');
      assert.ok(texts().includes('Synthetisch abgelehnt.'));
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,n);
      assert.equal(resultImages().length,2);
      named('Seite angesehen ✓');
    """, setup=r"""
      previewExtra={funde:[{schluessel:'name_fehlt|',art:'name_fehlt',status:'offen',meldung:'Name fehlt',hart:false}]};
    """)


# --- Step 4 "Benennen" and step 5 "Ergebnis" (spec 2026-11-20, goals 4 and 5) ----------------------------------------

@needs_node
def test_benennen_fehlt_und_name_vorschlag():
    voll = json.dumps({"labor": "Omega", "name": "Omega (PDF)", "erkennungsmerkmal": ["Omega Labor"]})
    assert node(f'benennenFehlt({voll},[])') == ""
    ohne_merkmal = json.dumps({"labor": "Omega", "name": "Omega (PDF)", "erkennungsmerkmal": []})
    assert node(f'benennenFehlt({ohne_merkmal},[])') == "Es fehlt noch: Erkennungsmerkmal"
    assert node('benennenFehlt({labor:" ",name:"",erkennungsmerkmal:["  "]},[])') == (
        "Es fehlt noch: Labor, Name der Vorlage, Erkennungsmerkmal")
    # a server message at a field counts as missing; one without a field keeps "Weiter" locked (fail closed)
    assert node(f'benennenFehlt({voll},[{{feld:"name",text:"vergeben"}}])') == "Es fehlt noch: Name der Vorlage"
    assert node(f'benennenFehlt({voll},[{{text:"keine Antwort"}}])') == "Es fehlt noch: die Prüfung der Angaben"
    assert node('benennenFehlt(null,null)').startswith("Es fehlt noch: Labor")
    assert node('vorschlagName("Omega")') == "Omega (PDF)"
    assert node('vorschlagName("  Omega ")') == "Omega (PDF)"
    assert node('vorschlagName("")') == "" and node('vorschlagName(null)') == ""


@needs_node
def test_fuenf_schritte_mit_benennen_an_stelle_4():
    browser(r"""
      const titel=document.getElementById('sw-schritte').children.map(b=>b.textContent);
      assert.deepEqual(titel,['1 Seiten einteilen','2 Was muss weg','3 Daten antippen','4 Benennen','5 Ergebnis']);
    """)


@needs_node
def test_benennen_sperrt_weiter_meldet_am_feld_und_prueft_beim_tippen():
    browser(r"""
      await clickId('sw-weiter');await clickId('sw-weiter');
      for(const text of ['Greta Fiktivhain','14.03.1979','12.03.2025']) {await click(text);await click('Stimmt – weiter');}
      await click('Steht nicht im Bericht');
      // step 4: no preview yet, the server checked the values on entering
      assert.equal(document.getElementById('sw-schritte').children[3].attrs['aria-current'],'step');
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,0);
      assert.equal(calls.filter(c=>c.url.endsWith('/angaben-pruefen')).length,1);
      for(const satz of ['Was passiert: Die App zeigt diesen Namen','Was passiert: Unter diesem Namen findest du',
          'Was passiert: An diesem Text erkennt die App','Warum: Der Text muss in jedem Bericht']) {
        assert.ok(texts().includes(satz),satz);
      }
      // the server's message stands at its field, "Weiter" is locked, the sentence below says what is missing
      const fehler=document.getElementById('sw-fehler-erkennungsmerkmal');
      assert.equal(fehler.children[0].textContent,'Ein Erkennungsmerkmal ist zu kurz.');
      assert.ok(document.getElementById('sw-weiter').disabled);
      assert.equal(document.getElementById('sw-benennen-fehlt').textContent,'Es fehlt noch: Erkennungsmerkmal');
      // typing removes the old message at once; the check runs again after a short pause
      const input=document.getElementById('sw-feld-erkennungsmerkmal');
      input.value='Testlabor Ampelhausen';input.dispatch('input');
      assert.equal(fehler.children.length,0);
      assert.equal(document.getElementById('sw-benennen-fehlt').textContent,'');
      assert.equal(calls.filter(c=>c.url.endsWith('/angaben-pruefen')).length,1);
      await new Promise(r=>setTimeout(r,600));await settle();
      assert.equal(calls.filter(c=>c.url.endsWith('/angaben-pruefen')).length,2);
      assert.deepEqual(lastBody('/angaben-pruefen').einteilung.erkennungsmerkmal,['Testlabor Ampelhausen']);
      assert.ok(!document.getElementById('sw-weiter').disabled);
      // an empty field locks "Weiter" without asking the server
      input.value='';input.dispatch('input');
      assert.ok(document.getElementById('sw-weiter').disabled);
      assert.equal(document.getElementById('sw-benennen-fehlt').textContent,'Es fehlt noch: Erkennungsmerkmal');
      // "Weiter" checks on the server before the result: a new message stops it at the field
      input.value='Testlabor Ampelhausen';input.dispatch('input');
      angabenAnswer=[{feld:'name',text:'Den Namen hat schon eine Vorlage für ein anderes Labor.'}];
      await clickId('sw-weiter');
      assert.equal(document.getElementById('sw-schritte').children[3].attrs['aria-current'],'step');
      assert.equal(document.getElementById('sw-fehler-name').children[0].textContent,
        'Den Namen hat schon eine Vorlage für ein anderes Labor.');
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,0);
      angabenAnswer=[];
      const name=document.getElementById('sw-feld-name');name.value='Testvorlage PDF';name.dispatch('input');
      await clickId('sw-weiter');
      assert.equal(document.getElementById('sw-schritte').children[4].attrs['aria-current'],'step');
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,1);
      assert.equal(lastBody('/vorschau').einteilung.name,'Testvorlage PDF');
    """, setup=r"""
      angabenAnswer=(e)=>(e.erkennungsmerkmal||[]).some(m=>m.length<4)?
        [{feld:'erkennungsmerkmal',text:'Ein Erkennungsmerkmal ist zu kurz.'}]:[];
      initial.einteilung.erkennungsmerkmal=['Te'];
    """)


@needs_node
def test_benennen_schlaegt_namen_vor():
    browser(r"""
      await clickId('sw-weiter');await clickId('sw-weiter');
      for(const text of ['Greta Fiktivhain','14.03.1979','12.03.2025']) {await click(text);await click('Stimmt – weiter');}
      await click('Steht nicht im Bericht');
      const name=document.getElementById('sw-feld-name');
      assert.equal(name.value,'Omega (PDF)');
      assert.equal(name.className,'sw-vorschlag');
      assert.ok(texts().includes('Vorschlag der App – ändere ihn, wenn er nicht passt.'));
      // the suggestion follows the lab while it is untouched
      const labor=document.getElementById('sw-feld-labor');
      labor.value='Omega Diagnostik';labor.dispatch('input');
      assert.equal(name.value,'Omega Diagnostik (PDF)');
      // typed by the user: no longer a suggestion, the lab does not overwrite it
      name.value='Omega Spezial';name.dispatch('input');
      assert.equal(name.className,'');
      labor.value='Omega';labor.dispatch('input');
      assert.equal(name.value,'Omega Spezial');
      await clickId('sw-weiter');
      assert.equal(lastBody('/vorschau').einteilung.name,'Omega Spezial');
    """, setup=r"""
      initial.einteilung.labor='Omega';initial.einteilung.name='';
    """)


@needs_node
def test_ergebnis_nach_aenderung_vorschau_erneuern_in_der_aufgabe():
    browser(r"""
      await toPreview();
      assert.equal(document.getElementById('sw-schritte').children[4].attrs['aria-current'],'step');
      assert.ok(!texts().includes('Vorlage benennen'));
      named('Stimmt so, speichern');
      // the result images changed under the wizard: the preview is dropped, the sticky task asks to renew it
      responseMode='changed';resultImages()[0].dispatch('load');await click('Seite angesehen');
      responseMode='normal';
      const aufgabe=descendants(host).find(n=>(n.className||'').includes('sw-aufgabe'));
      assert.ok((aufgabe.className||'').includes('sw-aufgabe-haftend'));
      assert.ok(descendants(aufgabe).some(n=>n.textContent===
        'Du hast etwas geändert. Tippe „Vorschau erneuern“, dann siehst du das neue Ergebnis.'));
      const knopf=descendants(aufgabe).find(n=>n.tagName==='BUTTON'&&n.textContent==='Vorschau erneuern');
      assert.ok(knopf,'renew button in the sticky task');
      const n=calls.filter(c=>c.url.endsWith('/vorschau')).length;
      knopf.dispatch('click');await settle();
      assert.equal(calls.filter(c=>c.url.endsWith('/vorschau')).length,n+1);
      assert.equal(resultImages().length,2);
    """)


@needs_node
def test_fundkarten_springen_auf_die_neuen_schrittnummern():
    browser(r"""
      await toPreview();
      await click('In Schritt 2 Kasten ziehen');
      assert.equal(document.getElementById('sw-schritte').children[1].attrs['aria-current'],'step');
      await click('Zurück zum Ergebnis');
      assert.equal(document.getElementById('sw-schritte').children[4].attrs['aria-current'],'step');
      assert.equal(resultImages().length,2);
    """, setup=r"""
      previewExtra=()=>({funde:[{schluessel:'0|t',art:'schwaerz_treffer',status:'offen',seite:0,bbox:[.1,.1,.3,.12],
        hart:true,ausnahme_moeglich:true,meldung:'Seite 1: Ein Nachname ist noch sichtbar.'}]});
    """)


@needs_node
def test_risiko_fenster_ohne_zuordnung_hat_eigenen_titel():
    browser(r"""
      await toPreview();await viewPages();
      await click('Stimmt so, speichern');
      const d=openDialog();
      assert.equal(d.children[0].textContent,'Vorlage speichern – du hast Punkte auf eigene Prüfung bestätigt');
      assert.ok(descendants(d).some(n=>n.textContent.startsWith('Was passiert: Die Vorlage wird gespeichert.')));
      await clickIn('Vorlage speichern');
      assert.equal(window.location.href,'/dokumente/7/pdf');
    """, setup=r"""
      previewExtra={risiko:{stufe:'hoch',summe:13,posten:[{art:'schwaerz_treffer',titel:'Seite 1: Ein Nachname war lesbar',
        gewicht:8,seite:0,schluessel:'0|t',wo:'pruefseite'},{art:'lesbarkeit',titel:'Seite 2 schlecht lesbar',
        gewicht:5,seite:1,schluessel:'l',wo:'pruefseite'}]}};
    """)


# --- Step 1: a line per page; mode "Ohne Vorlage" ------------------------------------------------------------------

VIER_SEITEN = r"""
  for (let i=0;i<2;i++) initial.seiten.push(structuredClone(initial.seiten[1]));
  initial.einteilung.kopf_seiten=[.2,.1,.1,.1]; initial.einteilung.fuss_seiten=[1,1,1,1];
"""


@needs_node
def test_linie_auf_seite_2_belegt_folgende_seiten_vor():
    browser(r"""
      const kopf=()=>descendants(host).filter(n=>n.className==='sw-linie');
      const fuss=()=>descendants(host).filter(n=>n.className==='sw-linie sw-linie-fuß');
      assert.equal(kopf().length,4);assert.equal(fuss().length,4);
      kopf()[3].dispatch('keydown',{key:'Home'});await settle();    // page 4 drawn by hand: no header
      kopf()[1].dispatch('keydown',{key:'ArrowDown'});await settle(); // page 2: pages 3 takes it, page 4 keeps its own
      fuss()[0].dispatch('keydown',{key:'ArrowUp'});await settle();   // page 1 footer: every later page takes it
      assert.ok(texts().includes('Kopf: keiner (selbst gezogen)'));
      assert.ok(texts().includes('Kopf: oben bis 11 % schwarz (vorbelegt)'));
      await clickId('sw-weiter');
      const e=lastBody('/flaechen').einteilung, near=(a,b)=>Math.abs(a-b)<1e-9;
      assert.ok([.2,.11,.11,0].every((v,i)=>near(e.kopf_seiten[i],v)),JSON.stringify(e.kopf_seiten));
      assert.ok(e.fuss_seiten.every(v=>near(v,.99)),JSON.stringify(e.fuss_seiten));
      assert.ok(!('kopf' in e) && !('fuss' in e));
    """, setup=VIER_SEITEN)


@needs_node
def test_alte_einteilung_wird_linie_je_seite():
    browser(r"""
      await clickId('sw-weiter');
      const e=lastBody('/flaechen').einteilung;
      assert.deepEqual(e.kopf_seiten,[.2,0,.1]);assert.deepEqual(e.fuss_seiten,[.9,.9,.9]);
      assert.ok(!('kopf' in e) && !('fuss' in e));
    """, setup=r"""
      initial.seiten.push(structuredClone(initial.seiten[1]));
      initial.einteilung={...initial.einteilung,kopf:{erste:.2,folge:.1,folge_ohne_kopf:[1]},fuss:.9};
      delete initial.einteilung.kopf_seiten;delete initial.einteilung.fuss_seiten;
    """)


@needs_node
def test_kopf_unter_fuss_sperrt_weiter():
    browser(r"""
      const kopf=descendants(host).find(n=>n.className==='sw-linie');
      kopf.dispatch('keydown',{key:'End'});await settle();
      assert.ok(document.getElementById('sw-weiter').disabled);
      assert.ok(texts().includes('Seite 1: Die Kopflinie liegt unter der Fußlinie.'));
    """)


@needs_node
def test_ohne_vorlage_drei_schritte_dann_pruefseite():
    browser(r"""
      const schritte=document.getElementById('sw-schritte').children.map(n=>n.textContent);
      assert.deepEqual(schritte,['1 Seiten einteilen','2 Was muss weg','3 Daten antippen']);
      await clickId('sw-weiter');
      assert.ok(texts().includes('Die Kästen gelten nur für diesen Bericht'));
      assert.ok(texts().includes('Kasten 1 · nur hier'),'loaded report box shown');
      const frame=descendants(document.getElementById('sw-zeile-1')).find(n=>(n.className||'').includes('sw-zeichnen'));
      frame.dispatch('pointerdown',{clientX:400,clientY:400,button:0,pointerId:1});
      frame.dispatch('pointerup',{clientX:600,clientY:450,pointerId:1});await settle();
      assert.ok(texts().includes('Kasten 2 · nur hier'));
      assert.ok(!descendants(host).some(n=>n.tagName==='SELECT'),'no page choice without a template');
      assert.ok(!calls.some(c=>c.url.endsWith('/beschriftung')),'no label lookup without a template');
      assert.ok(lastBody('/flaechen').einteilung.kaesten.every(k=>k.nur_hier===true));
      await clickId('sw-weiter');
      await click('Greta Fiktivhain');await click('Stimmt – weiter');
      await click('14.03.1979');await click('Stimmt – weiter');
      await click('Probendatum steht nicht im Bericht');await clickIn('Stimmt, Datum auf der Prüfseite eintippen');
      await click('Steht nicht im Bericht');
      assert.equal(window.location.href,undefined,'the last tap does not leave the wizard');
      const weiter=document.getElementById('sw-weiter');
      assert.equal(weiter.textContent,'Weiter zur Prüfseite');assert.ok(!weiter.hidden);
      await clickId('sw-weiter');
      assert.equal(window.location.href,'/dokumente/7/pdf');
      const e=lastBody('/einzel').einteilung;
      assert.equal(e.kaesten.length,2);assert.ok(e.kaesten.every(k=>k.nur_hier===true));
      assert.deepEqual([e.kaesten[0].seite,e.kaesten[0].x0],[1,.5],'report box loaded at the start goes back');
      assert.equal(e.felder.probendatum,null);assert.equal(e.felder.name.seite,0);
      assert.ok(!calls.some(c=>/\/(vorschau|speichern|angaben-pruefen)$/.test(c.url)),'never a template');
    """, setup=r"""
      host.dataset.modus='ohne';
      initial.einteilung.kaesten=[{seite:1,x0:.5,y0:.5,x1:.6,y1:.6,seiten:'folge',nur_hier:true}];
    """)


@needs_node
def test_schritt_2_zeigt_lesbaren_namen_und_schwaerzt_alle_nur_hier():
    browser(r"""
      const cls=(n,c)=>(n.className||'').split(' ').includes(c);
      const row=(i)=>document.getElementById(`sw-zeile-${i}`);
      await clickId('sw-weiter');
      assert.ok(texts().includes('Noch lesbar auf dieser Seite: 2 Stellen'));
      assert.equal(descendants(row(2)).filter(n=>cls(n,'sw-fund')).length,2,'two dashed frames on page 2');
      assert.ok(!descendants(row(1)).some(n=>cls(n,'sw-fund')));
      await click('Alle 2 schwärzen');
      const kaesten=lastBody('/flaechen').einteilung.kaesten;
      assert.equal(kaesten.length,2);
      assert.ok(kaesten.every(k=>k.nur_hier===true&&k.seite===1),'boxes of this report only, on page 2');
      assert.ok(!descendants(row(2)).some(n=>cls(n,'sw-fund')),'covered now: no frame left');
      assert.ok(!texts().includes('Wofür gilt dieser Kasten?'),'no questions for these boxes');
    """, setup="initial.treffer=[{seite:1,bbox:[.1,.5,.4,.52],art:'Name'},{seite:1,bbox:[.1,.6,.4,.62],art:'Geburtsdatum'}];")


@needs_node
def test_treffer_kasten_aendern_fragt_wie_gezogener_kasten():
    browser(r"""
      await clickId('sw-weiter');
      await click('Alle 2 schwärzen');
      const n=calls.filter(c=>c.url.endsWith('/beschriftung')).length;
      await click('In die Vorlage übernehmen …');
      assert.equal(calls.filter(c=>c.url.endsWith('/beschriftung')).length,n+1,'label fetched before the questions');
      assert.ok(texts().includes('Wofür gilt dieser Kasten?'));
      await click('Für jeden Bericht von diesem Labor');
      assert.ok(texts().includes('Steht das in anderen Berichten auf jeder Folgeseite?'));
    """, setup="initial.treffer=[{seite:1,bbox:[.1,.5,.4,.52],art:'Name'},{seite:1,bbox:[.1,.6,.4,.62],art:'Geburtsdatum'}];")



def test_beschriftung_waehrend_arbeit_wird_nachgezeichnet():
    # a label answer that arrives while another action runs must not leave the card at "sucht …"
    source = SCRIPT.read_text(encoding="utf-8")
    holen = source.split("async function beschriftungHolen(k)")[1].split("\n  }\n")[0]
    assert "if (busy) nachherZeichnen = true; else render();" in holen
    lauf = source.split("async function run(action)")[1].split("\n  }\n")[0]
    assert "if (nachherZeichnen) { nachherZeichnen = false; if (step === 2) render(); }" in lauf


@needs_node
def test_gesperrtes_weiter_sagt_warum_und_springt_zum_kasten():
    browser(r"""
      await clickId('sw-weiter');
      await drawBox(2);
      assert.ok(document.getElementById('sw-weiter').disabled,'open questions block step 2');
      const grund=document.getElementById('sw-weiter-grund');
      assert.ok(!grund.hidden);
      const inhalt=descendants(grund).map(n=>n.textContent).join('');
      assert.ok(inhalt.startsWith('Kästen fertig: 0 von 1. Weiter geht erst, wenn die Fragen zu Kasten 1 beantwortet sind.'),inhalt);
      assert.ok(texts().includes('Wofür gilt er?') && texts().includes('Auf welchen Seiten?') && texts().includes('Fertig'),'guide inside the card');
      assert.ok(inhalt.includes('Zu Kasten 1'));
      await click('Nur hier, in diesem Bericht');
      const danach=descendants(grund).map(n=>n.textContent).join('');
      assert.ok(danach.startsWith('Alle Fragen beantwortet ✓ – Kästen fertig: 1 von 1.'),danach);
      assert.ok(texts().includes('✓ Fertig. Gilt nur in diesem Bericht.'),'the row says the box is done');
    """)


def test_karte_holt_fehlende_beschriftung_selbst():
    source = SCRIPT.read_text(encoding="utf-8")
    karte = source.split('"Die App sucht neben dem Kasten nach festem Text …"')[1].split("\n")[1]
    assert "if (!holtBeschriftung.has(k)) beschriftungHolen(k);" in karte


@needs_node
def test_box_was_gilt_wofuer_trennt_vorlage_und_bericht():
    browser(r"""
      const box=document.getElementById('sw-werkzeug');
      const bahn=(art)=>descendants(box).find(n=>(n.className||'').includes(`legende-bahn--${art}`));
      const inhalt=(n)=>descendants(n).map(x=>x.textContent).join(' ');
      assert.ok(!box.hidden);
      assert.ok(inhalt(box).includes('Was du ziehst, gilt für jeden künftigen Bericht'));
      await clickId('sw-weiter');
      await drawBox(2);
      assert.ok(inhalt(box).includes('Noch offen'),'drawn box waits for its questions');
      await click('Nur hier, in diesem Bericht');
      assert.ok(inhalt(bahn('bericht')).includes('Kasten 1'));
      assert.ok(!inhalt(bahn('vorlage')).includes('Kasten 1'));
      await drawBox(1);
      await click('Für jeden Bericht von diesem Labor');await click('Nein, nur Seite 1');
      assert.ok(inhalt(bahn('vorlage')).includes('Kasten 2'),inhalt(box));
    """)


def test_start_hinweis_sagt_was_in_die_vorlage_geht():
    source = SCRIPT.read_text(encoding="utf-8")
    start = source.split("const TIPPS = [")[1].split("],")[0]
    assert "gilt für JEDEN künftigen" in start and "„Alle schwärzen“" in start and "„Was gilt wofür“" in start
    schritt2 = source.split("const TIPPS = [")[1].split("],")[1]
    assert "Ein Kasten, den du ziehst, ist für die Vorlage gedacht" in schritt2


@needs_node
def test_hinweis_und_box_zeigen_die_bildelemente():
    browser(r"""
      const cls=(n,c)=>(n.className||'').split(' ').includes(c);
      const box=document.getElementById('sw-werkzeug');
      for (const art of ['linie','kasten','fund','hier'])
        assert.ok(descendants(box).some(n=>cls(n,`legende-muster--${art}`)),`picture ${art} in the box`);
      const dialog=everything().find(n=>n.tagName==='DIALOG');
      assert.ok(dialog,'start hint open');
      assert.ok(descendants(dialog).some(n=>cls(n,'legende-bahn--vorlage')),'template lane in the start hint');
      assert.ok(descendants(dialog).some(n=>cls(n,'legende-muster--fund')),'red dashed hit in the start hint');
    """, setup="hideTips=false;")


@needs_node
def test_vorschlag_in_schritt3_erst_nach_bestaetigen_mit_haken():
    # the app filled in all fields (suggestions): no tick and no "Weiter" before the user confirmed each one
    browser(r"""
      await clickId('sw-weiter');await clickId('sw-weiter');
      assert.ok(texts().includes('„Greta Fiktivhain“ · S. 1'),'suggestion shown with its value');
      assert.ok(texts().includes('Vorschlag'),'not shown as done');
      assert.ok(texts().includes('Daten bestätigt: 0 von 4'));
      assert.ok(texts().includes('Die App hat erkannt (Seite 1): '),'recognised value named in the task');
      assert.ok(document.getElementById('sw-weiter').disabled,'step 3 waits for the confirmations');
      const grund=document.getElementById('sw-weiter-grund');
      const inhalt=descendants(grund).map(n=>n.textContent).join('');
      assert.ok(inhalt.includes('Weiter geht erst, wenn du jeden Vorschlag bestätigt'),inhalt);
      assert.ok(inhalt.includes('Probendatum'));
    """, setup="initial.einteilung.felder={name:{seite:0,x:.2,y:.11},geburtsdatum:{seite:0,x:.2,y:.16},"
               "probendatum:{seite:0,x:.2,y:.31}};initial.einteilung.kopf_seiten=[.4,.1];")


@needs_node
def test_erkennung_auf_der_seite_markiert_und_kaesten_in_bahnfarbe():
    browser(r"""
      const cls=(n,c)=>(n.className||'').split(' ').includes(c);
      const row=(i)=>document.getElementById(`sw-zeile-${i}`);
      await clickId('sw-weiter');
      await drawBox(2,400,400,600,500);
      await click('Für jeden Bericht von diesem Labor');
      const mark=descendants(row(2)).find(n=>cls(n,'sw-erkennung'));
      assert.ok(mark,'the recognition line is framed while the questions are open');
      assert.equal(mark.children[0].textContent,'Erkennung Kasten 1');
      await click('Nur wo „Greta Fiktivhain“ steht');
      assert.ok(descendants(row(2)).some(n=>cls(n,'sw-erkennung')),'still shown for a template box "nur wo"');
      assert.ok(descendants(row(2)).some(n=>cls(n,'sw-kasten--vorlage')),'template box outlined in the template colour');
      assert.ok(descendants(row(2)).every(n=>!(n.tagName==='BUTTON'&&/✕ \d/.test(n.textContent||''))),'cross without number');
    """, setup="labelAnswer='Greta Fiktivhain';")


@needs_node
def test_kastenkarte_fuehrt_wie_die_leiste():
    browser(r"""
      const cls=(n,c)=>(n.className||'').split(' ').includes(c);
      await clickId('sw-weiter');
      await drawBox(2);
      const schritte=()=>descendants(host).filter(n=>cls(n,'sw-kasten-schritt'));
      assert.deepEqual(schritte().map(n=>n.className.split('--')[1]),['aktiv','offen','offen']);
      await click('Für jeden Bericht von diesem Labor');
      const s=schritte();
      assert.ok(cls(s[0],'sw-kasten-schritt--erledigt'));
      assert.ok(descendants(s[0]).map(n=>n.textContent).join('').includes('Wofür gilt er?: Für jeden Bericht von diesem Labor'));
      assert.ok(cls(s[1],'sw-kasten-schritt--aktiv'));
      assert.equal(s[1].attrs['aria-current'],'step');
    """, setup="labelAnswer='Greta Fiktivhain';")


def test_kleines_kreuz_schlaegt_die_48px_regel():
    html = (SCRIPT.parent.parent / "templates" / "schwaerz.html").read_text(encoding="utf-8")
    regel = html.split(".sw-root button.kasten-x-klein {")[1].split("}")[0]
    for teil in ("min-height: 0", "min-width: 0", "height: 1.3em", "width: 1.3em", "align-items: center",
                 "justify-content: center", "padding: 0"):
        assert teil in regel, teil


@needs_node
def test_haken_in_der_zeile_bestaetigt_jedes_feld():
    browser(r"""
      const haken=(f)=>descendants(host).find(n=>n.tagName==='BUTTON'&&n.attrs['aria-label']===`${f} bestätigen`);
      await clickId('sw-weiter');await clickId('sw-weiter');
      assert.ok(texts().includes('Daten bestätigt: 0 von 4'));
      haken('Probendatum').dispatch('click');await settle();
      await click('Stimmt – weiter');
      assert.ok(texts().includes('Daten bestätigt: 1 von 4'),'a later row confirmed on its own, not only the current one');
      assert.ok(descendants(host).some(n=>n.tagName==='BUTTON'&&n.attrs['aria-label']==='Probendatum bestätigt'));
    """, setup="initial.einteilung.felder={name:{seite:0,x:.2,y:.11},geburtsdatum:{seite:0,x:.2,y:.16},"
               "probendatum:{seite:0,x:.2,y:.31}};initial.einteilung.kopf_seiten=[.4,.1];")
