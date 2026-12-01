import json
import shutil
import subprocess
from pathlib import Path

import pytest

EDITOR_JS = Path(__file__).resolve().parents[1] / "src" / "labor_app" / "web" / "static" / "editor.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")


def _beginnt(paare: list[tuple[str, str]]) -> list[bool]:
    js = EDITOR_JS.read_text(encoding="utf-8")
    teil = js.split("// <anker-vergleich>")[1].split("// </anker-vergleich>")[0]
    skript = teil + f"\nconsole.log(JSON.stringify({json.dumps(paare)}.map(([t, a]) => Boolean(beginnt(t, a)))));"
    aus = subprocess.run(["node", "-e", skript], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(aus.stdout)


def test_editor_markierung_verlangt_wortgrenze_wie_server():
    paare = [("Untersuchungsauftrag vom Hausarzt", "Untersuchung"), ("Enderlein", "Ende"),
             ("Datumsangabe 12", "Datum"),
             ("Untersuchung", "Untersuchung"), ("LANR: 688", "LANR"), ("Ende der Tabelle", "Ende"),
             ("Geb.-Datum: 01.02.2025", "Geb.-Datum"), ("Hämoglobin  1", "Haemoglobin")]
    assert _beginnt(paare) == [False, False, False, True, True, True, True, True]


def test_zeiger_position_klemmt_auf_naechste_seite():
    js = EDITOR_JS.read_text(encoding="utf-8")
    teil = js.split("// <zeiger-position>")[1].split("// </zeiger-position>")[0]
    rects = [{"left": 100, "right": 300, "top": 0, "bottom": 400}, {"left": 100, "right": 300, "top": 410, "bottom": 810}]
    faelle = [[200, 200], [200, 600], [50, 405], [999, 2000], [200, -50]]
    skript = teil + f"\nconsole.log(JSON.stringify({json.dumps(faelle)}.map(([x, y]) => zeigerPosition(x, y, {json.dumps(rects)}))));"
    aus = subprocess.run(["node", "-e", skript], capture_output=True, text=True, encoding="utf-8", check=True)
    p = json.loads(aus.stdout)
    assert p[0] == {"seite": 0, "x": 0.5, "y": 0.5}
    assert p[1]["seite"] == 1 and p[1]["y"] == 0.475
    assert p[2]["seite"] == 0 and p[2]["x"] == 0 and p[2]["y"] == 1  # gap closer to page 0 bottom
    assert p[3] == {"seite": 1, "x": 1, "y": 1}
    assert p[4] == {"seite": 0, "x": 0.5, "y": 0}


def _node(marker: str, ausdruck: str):
    js = EDITOR_JS.read_text(encoding="utf-8")
    teil = js.split(f"// <{marker}>")[1].split(f"// </{marker}>")[0]
    aus = subprocess.run(["node", "-e", teil + f"\nconsole.log(JSON.stringify({ausdruck}));"],
                         capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(aus.stdout)


def test_grenze_loeschen_behaelt_rolle_links_ausser_ignorieren():
    g = [0.0, 0.3, 0.5, 1.0]
    r = _node("grenze-loeschen", f"grenzeLoeschen({g}, ['parameter', 'ignorieren', 'wert'], 1)")
    assert r == {"grenzen": [0.0, 0.5, 1.0], "rollen": ["parameter", "wert"]}
    r = _node("grenze-loeschen", f"grenzeLoeschen({g}, ['ignorieren', 'wert', 'einheit'], 1)")
    assert r == {"grenzen": [0.0, 0.5, 1.0], "rollen": ["wert", "einheit"]}
    r = _node("grenze-loeschen", f"grenzeLoeschen({g}, ['parameter', 'wert', 'einheit'], 2)")
    assert r == {"grenzen": [0.0, 0.3, 1.0], "rollen": ["parameter", "wert"]}


def test_grenze_loeschen_laesst_aussengrenzen_stehen():
    g = [0.0, 0.3, 0.5, 1.0]
    rollen = ["parameter", "wert", "einheit"]
    for k in (0, 3, -1, 7):
        r = _node("grenze-loeschen", f"grenzeLoeschen({g}, {json.dumps(rollen)}, {k})")
        assert r == {"grenzen": g, "rollen": rollen}


def test_grenzen_dedupe_legt_nahe_linien_zusammen():
    r = _node("grenzen-dedupe", "grenzenDedupe([0.0, 0.300, 0.303, 1.0], ['parameter', 'wert', 'einheit'])")
    assert r["grenzen"] == [0.0, 0.3015, 1.0]
    assert r["rollen"] == ["parameter", "einheit"]
    r = _node("grenzen-dedupe", "grenzenDedupe([0.0, 0.300, 0.303, 1.0], ['parameter', 'ignorieren', 'einheit'])")
    assert r["rollen"] == ["parameter", "einheit"]
    r = _node("grenzen-dedupe", "grenzenDedupe([0.0, 0.300, 0.303, 1.0], ['ignorieren', 'ignorieren', 'einheit'])")
    assert r["rollen"] == ["ignorieren", "einheit"]


def test_grenzen_dedupe_sortiert_und_laesst_ferne_linien():
    ohne = _node("grenzen-dedupe", "grenzenDedupe([0.0, 0.5, 1.0], ['a', 'b'])")
    assert ohne == {"grenzen": [0.0, 0.5, 1.0], "rollen": ["a", "b"]}


def test_grenzen_dedupe_mit_unsortierter_eingabe():
    # b.grenzen.push / dragging produce unsorted boundaries
    r = _node("grenzen-dedupe", "grenzenDedupe([0.0, 0.303, 0.300, 1.0], ['parameter', 'wert', 'einheit'])")
    assert r == {"grenzen": [0.0, 0.3015, 1.0], "rollen": ["parameter", "einheit"]}
    r = _node("grenzen-dedupe", "grenzenDedupe([1.0, 0.5, 0.0], ['a', 'b'])")
    assert r == {"grenzen": [0.0, 0.5, 1.0], "rollen": ["a", "b"]}


def test_grenze_loeschen_mit_unsortierter_eingabe_und_fehlender_rolle():
    r = _node("grenze-loeschen", "grenzeLoeschen([1.0, 0.3, 0.0, 0.5], ['parameter', 'ignorieren', 'wert'], 1)")
    assert r == {"grenzen": [0.0, 0.5, 1.0], "rollen": ["parameter", "wert"]}
    # undefined role slot (fewer roles than columns): left undefined -> right one is used / nothing invented
    r = _node("grenze-loeschen", "grenzeLoeschen([0.0, 0.3, 0.5, 1.0], ['parameter'], 2)")
    assert r == {"grenzen": [0.0, 0.3, 1.0], "rollen": ["parameter"]}
    r = _node("grenze-loeschen", "grenzeLoeschen([0.0, 0.3, 0.5, 1.0], ['ignorieren'], 1)")
    assert r == {"grenzen": [0.0, 0.5, 1.0], "rollen": ["ignorieren"]}


def _seiten_node(b: dict, seiten: list, kopf: float = 0.1, fuss: float = 0.9):
    js = EDITOR_JS.read_text(encoding="utf-8")
    vergleich = js.split("// <anker-vergleich>")[1].split("// </anker-vergleich>")[0]
    teil = js.split("// <bereich-seiten>")[1].split("// </bereich-seiten>")[0]
    skript = vergleich + teil + f"\nconsole.log(JSON.stringify(bereichSeiten({json.dumps(b)}, {json.dumps(seiten)}, {kopf}, {fuss})));"
    aus = subprocess.run(["node", "-e", skript], capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(aus.stdout)


def _box(text, y0, x0=0.1):
    return {"text": text, "x0": x0, "x1": x0 + 0.2, "y0": y0, "y1": y0 + 0.02}


def _bereich(**kw):
    b = {"start_anker": "", "ende_anker": [], "x0": 0, "x1": 1, "bis_ende": False, "ab_anfang": False}
    b.update(kw)
    return b


def test_seitenbereich_eines_bereichs():
    seiten = [{"boxen": [_box("Kopf", 0.02), _box("Untersuchung", 0.3)]},
              {"boxen": [_box("Wert", 0.2), _box("Validiert durch", 0.5)]},
              {"boxen": [_box("Nachtrag", 0.2)]},
              {"boxen": []}]
    # start on page 0, end text on page 1 -> pages 0..1 (0-based)
    assert _seiten_node(_bereich(start_anker="Untersuchung", ende_anker=["Validiert durch"]), seiten) == {"von": 0, "bis": 1}
    # no end text found -> runs to the last page
    assert _seiten_node(_bereich(start_anker="Untersuchung", ende_anker=["Gibt es nicht"]), seiten) == {"von": 0, "bis": 3}
    # bis_ende ignores end texts
    assert _seiten_node(_bereich(start_anker="Untersuchung", ende_anker=["Validiert durch"], bis_ende=True), seiten) == {"von": 0, "bis": 3}
    # ab_anfang starts on page 0 without a start text
    assert _seiten_node(_bereich(ab_anfang=True, ende_anker=["Validiert durch"]), seiten) == {"von": 0, "bis": 1}
    # start on a later page
    assert _seiten_node(_bereich(start_anker="Nachtrag"), seiten) == {"von": 2, "bis": 3}
    # start not found / not chosen -> null
    assert _seiten_node(_bereich(start_anker="Fehlt"), seiten) is None
    assert _seiten_node(_bereich(), seiten) is None


def test_grenze_einfuegen_verschiebt_keine_rollen():
    # Important 4: a new line splits one column; every role right of it stays with its column.
    g = [0.0, 0.3, 0.5, 0.7, 1.0]
    rollen = ["parameter", "wert", "einheit", "referenz"]
    r = _node("grenze-einfuegen", f"grenzeEinfuegen({g}, {json.dumps(rollen)}, 0.4)")
    assert r == {"grenzen": [0.0, 0.3, 0.4, 0.5, 0.7, 1.0],
                 "rollen": ["parameter", "wert", "ignorieren", "einheit", "referenz"]}
    # left of all lines: the new first column is ignored
    r = _node("grenze-einfuegen", "grenzeEinfuegen([0.1, 0.5, 0.9], ['parameter', 'wert'], 0.05)")
    assert r == {"grenzen": [0.05, 0.1, 0.5, 0.9], "rollen": ["ignorieren", "parameter", "wert"]}
    # right of all lines: the last column keeps its role, the new one is ignored
    r = _node("grenze-einfuegen", "grenzeEinfuegen([0.1, 0.5, 0.9], ['parameter', 'wert'], 0.95)")
    assert r == {"grenzen": [0.1, 0.5, 0.9, 0.95], "rollen": ["parameter", "wert", "ignorieren"]}
    # unsorted input
    r = _node("grenze-einfuegen", "grenzeEinfuegen([0.9, 0.1, 0.5], ['parameter', 'wert'], 0.3)")
    assert r == {"grenzen": [0.1, 0.3, 0.5, 0.9], "rollen": ["parameter", "ignorieren", "wert"]}


def test_grenze_einfuegen_beim_aufbau_und_nah_an_linie():
    # building from scratch (no roles yet): nothing is invented, the defaults fill in later
    assert _node("grenze-einfuegen", "grenzeEinfuegen([], [], 0.3)") == {"grenzen": [0.3], "rollen": []}
    assert _node("grenze-einfuegen", "grenzeEinfuegen([0.3], [], 0.6)") == {"grenzen": [0.3, 0.6], "rollen": []}
    # a click right next to an existing line changes nothing (no role is lost to the dedupe)
    r = _node("grenze-einfuegen", "grenzeEinfuegen([0.0, 0.3, 1.0], ['parameter', 'wert'], 0.302)")
    assert r == {"grenzen": [0.0, 0.3, 1.0], "rollen": ["parameter", "wert"]}


def test_vorlage_behaelt_kopfzonen():
    zonen = [{"anker": "Befund", "y": 0.1, "bis": 0.17, "seiten": "erste"}]
    r = _node("durchreichen", f"vorlageDurchreichen({json.dumps(zonen)}, {{name: 'x'}})")
    assert r == {"name": "x", "kopfzonen": zonen}
    # nothing stored -> nothing added (templates without the key stay as they were)
    assert _node("durchreichen", "vorlageDurchreichen(undefined, {name: 'x'})") == {"name": "x"}
    assert _node("durchreichen", "bereichDurchreichen({nach_vorherigem: true}, {typ: 't'})") == \
        {"typ": "t", "nach_vorherigem": True}
    assert _node("durchreichen", "bereichDurchreichen({}, {typ: 't'})") == {"typ": "t"}
    # the editor really uses the helpers on load and save
    js = EDITOR_JS.read_text(encoding="utf-8")
    assert "v.kopfzonen = vorlage.kopfzonen" in js and "vorlageDurchreichen(v.kopfzonen," in js
    assert "nach_vorherigem: b.nach_vorherigem" in js and "bereichDurchreichen(b," in js


def test_flaeche_klick_nutzt_grenze_einfuegen_und_haken_beenden_klickmodus():
    js = EDITOR_JS.read_text(encoding="utf-8")
    klick = js.split("function flaecheKlick")[1].split("\n  }\n")[0]
    assert "grenzeEinfuegen(" in klick and "b.grenzen.push" not in klick
    for text, feld, art in (("ab Berichtsanfang", "ab_anfang", "start"), ("bis zum Ende des Berichts", "bis_ende", "ende")):
        handler = js.split(f'haken("{text}"')[1].split(f'"{feld}"));')[0]
        assert f'modus === "{art}"' in handler and "modusSetzen(null)" in handler, handler
