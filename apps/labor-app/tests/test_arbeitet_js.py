import json
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "src/labor_app/web"
JS = WEB / "static/arbeitet.js"


def node(expression):
    helpers = JS.read_text(encoding="utf-8").split("// <arbeitet-helfer>")[1].split("// </arbeitet-helfer>")[0]
    result = subprocess.run(["node", "-e", helpers + f"\nconsole.log(JSON.stringify({expression}));"],
                            capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(result.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node nicht installiert")
def test_wartetext_zeigt_sekunden_und_minuten():
    assert "seit 5 s" in node("wartetext(5)")
    assert "seit 2 min 5 s" in node("wartetext(125)")
    assert "Bitte warten" in node("wartetext(0)")


def test_jede_seite_laedt_die_arbeitet_anzeige():
    assert '<script src="/static/arbeitet.js' in (WEB / "templates/base.html").read_text(encoding="utf-8")
