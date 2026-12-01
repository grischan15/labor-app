import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "src/labor_app/web/static/kasten_fragen.js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")

K = '{seite:%d,x0:.1,y0:.1,x1:.5,y1:.2,seiten:"folge"}'


def node(expression):
    source = SCRIPT.read_text(encoding="utf-8")
    helpers = source.split("// <kasten-helfer>")[1].split("// </kasten-helfer>")[0]
    result = subprocess.run(
        ["node", "-e", helpers + f"\nconsole.log(JSON.stringify({expression}));"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return json.loads(result.stdout)


def ctx(seite=0, muster="false", ohne="false", labor='"Labor X"', beschriftung="undefined"):
    return (f"{{seite:{seite},muster:{muster},ohneVorlage:{ohne},labor:{labor},"
            f"beschriftung:{beschriftung}}}")


@needs_node
def test_first_question_texts():
    frage = node(f"ersteFrage({ctx()})")
    assert frage["id"] == "wofuer"
    assert frage["text"] == "Wofür gilt dieser Kasten?"
    assert [a["id"] for a in frage["antworten"]] == ["nur_hier", "vorlage"]
    assert frage["antworten"][0]["text"] == "Nur hier, in diesem Bericht"
    assert frage["antworten"][1]["text"] == "Für jeden Bericht von Labor X"
    frage = node(f"ersteFrage({ctx(labor='null')})")
    assert frage["antworten"][1]["text"] == "Für jeden Bericht von diesem Labor"


@needs_node
def test_nur_hier_ends_without_second_question():
    assert node(f'naechsteFrage({ctx(1)}, {{wofuer:"nur_hier"}})') is None
    box = node(f'kastenAus({K % 1}, {ctx(1)}, {{wofuer:"nur_hier"}})')
    assert box["nur_hier"] is True
    assert "optional" not in box


@needs_node
def test_first_page_question_and_answers():
    frage = node(f'naechsteFrage({ctx(0)}, {{wofuer:"vorlage"}})')
    assert frage["id"] == "folgeseiten"
    assert frage["text"] == "Steht das auch auf den Folgeseiten?"
    assert [a["id"] for a in frage["antworten"]] == ["nein", "ja"]
    nein = node(f'kastenAus({K % 0}, {ctx(0)}, {{wofuer:"vorlage",folgeseiten:"nein"}})')
    ja = node(f'kastenAus({K % 0}, {ctx(0)}, {{wofuer:"vorlage",folgeseiten:"ja"}})')
    assert nein["seiten"] == "erste" and not nein.get("nur_hier")
    assert ja["seiten"] == "alle"
    assert node(f'naechsteFrage({ctx(0)}, {{wofuer:"vorlage",folgeseiten:"ja"}})') is None


@needs_node
def test_later_page_answers():
    answers = '{wofuer:"vorlage",jede_folgeseite:"%s"}'
    frage = node(f'naechsteFrage({ctx(1, beschriftung=chr(34) + "Seite" + chr(34))}, {{wofuer:"vorlage"}})')
    assert frage["id"] == "jede_folgeseite"
    assert frage["text"] == "Steht das in anderen Berichten auf jeder Folgeseite?"
    assert [a["id"] for a in frage["antworten"]] == ["ja", "nur_wo", "antippen"]
    assert frage["antworten"][1]["text"] == "Nur wo „Seite“ steht"
    context = ctx(1, beschriftung='"Seite"')
    ja = node(f'kastenAus({K % 1}, {context}, {answers % "ja"})')
    assert ja["seiten"] == "folge" and not ja.get("optional")
    nur_wo = node(f'kastenAus({K % 1}, {context}, {answers % "nur_wo"})')
    assert nur_wo["seiten"] == "folge" and nur_wo["optional"] is True and "anker_punkt" not in nur_wo
    tippen = node(f'kastenAus({{...{K % 1},anker_punkt:{{seite:1,x:.2,y:.3}}}}, {context}, {answers % "antippen"})')
    assert tippen["seiten"] == "folge" and tippen["optional"] is True
    assert tippen["anker_punkt"] == {"seite": 1, "x": .2, "y": .3}


@needs_node
def test_nur_wo_missing_without_label():
    for beschriftung in ["undefined", "null", '""']:
        frage = node(f'naechsteFrage({ctx(1, beschriftung=beschriftung)}, {{wofuer:"vorlage"}})')
        assert [a["id"] for a in frage["antworten"]] == ["ja", "antippen"]
        assert "keinen festen Text" in frage["hinweis"]
        # a stale nur_wo answer must not produce a box
        assert node(f'kastenAus({K % 1}, {ctx(1, beschriftung=beschriftung)}, '
                    f'{{wofuer:"vorlage",jede_folgeseite:"nur_wo"}})') is None


@needs_node
def test_incomplete_answers_give_no_box():
    assert node(f'kastenAus({K % 0}, {ctx(0)}, {{}})') is None
    assert node(f'kastenAus({K % 0}, {ctx(0)}, {{wofuer:"vorlage"}})') is None
    assert node(f'kastenAus({K % 0}, {ctx(0)}, {{wofuer:"vorlage",folgeseiten:"x"}})') is None


@needs_node
def test_muster_skips_first_question():
    frage = node(f"ersteFrage({ctx(0, muster='true')})")
    assert frage["id"] == "folgeseiten"
    box = node(f'kastenAus({K % 0}, {ctx(0, muster="true")}, {{folgeseiten:"ja"}})')
    assert box["seiten"] == "alle" and not box.get("nur_hier")


@needs_node
def test_without_template_is_nur_hier_at_once():
    assert node(f"ersteFrage({ctx(0, ohne='true')})") is None
    assert node(f"ersteFrage({ctx(2, ohne='true')})") is None
    box = node(f'kastenAus({K % 2}, {ctx(2, ohne="true")}, {{}})')
    assert box["nur_hier"] is True and box["x0"] == .1


@needs_node
def test_kasten_zeile():
    def zeile(box):
        return node(f"kastenZeile({box})")
    assert zeile('{seiten:"erste"}') == "jeder Bericht · nur Seite 1"
    assert zeile('{seiten:"alle"}') == "jeder Bericht · auf jeder Seite"
    assert zeile('{seiten:"folge"}') == "jeder Bericht · auf jeder Folgeseite"
    assert zeile('{seiten:"folge",optional:true,anker:"Befund"}') == "jeder Bericht · nur wo „Befund“ steht"
    assert zeile('{seiten:"folge",optional:true}') == "jeder Bericht · nur wo die Erkennung steht"
    assert zeile('{seiten:"letzte"}') == "nur letzte Seite"
    assert zeile('{seiten:"folge",nur_hier:true}') == "nur hier"
