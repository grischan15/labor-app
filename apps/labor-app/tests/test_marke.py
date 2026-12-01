import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import TEST_HOSTS
from labor_app import marke
from labor_app.einstellungen import Einstellungen
from labor_app.web.app import create_app
from labor_app.web.einrichtung import create_einrichtung_app

SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'


def _schreiben(ordner: Path, **felder) -> Path:
    ordner.mkdir(parents=True, exist_ok=True)
    datei = ordner / "marke.json"
    datei.write_text(json.dumps(felder), encoding="utf-8")
    return datei


def _client(pfade, monkeypatch, datei: Path, einstellungen=None) -> TestClient:
    monkeypatch.setenv("LABOR_MARKE", str(datei))
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=einstellungen))


def test_ohne_datei_standard(tmp_path):
    assert marke.laden(tmp_path / "fehlt.json") == marke.Marke()
    assert marke.Marke().app_name == "Labor-App"


def test_gueltige_datei(tmp_path):
    (tmp_path / "l.svg").write_text(SVG, encoding="utf-8")
    m = marke.laden(_schreiben(tmp_path, app_name="Meine App", kontakt="Alex", fuss_name="Praxis X", logo_hell="l.svg"))
    assert (m.app_name, m.kontakt, m.fuss_name) == ("Meine App", "Alex", "Praxis X")
    assert m.logo_hell == m.logo_dunkel == tmp_path / "l.svg"


@pytest.mark.parametrize("inhalt", ["kein json", "[]", '"x"', "", "\ufeff{"])
def test_kaputte_datei_standard(tmp_path, inhalt):
    (tmp_path / "marke.json").write_text(inhalt, encoding="utf-8")
    assert marke.laden(tmp_path / "marke.json") == marke.Marke()


@pytest.mark.parametrize("name", ["a/b", "a\\b", "a:b", "a*", "a?", 'a"', "<b>", "a|b", "", "   ", "x" * 41, "a\n", "a.", 7, None])
def test_ungueltiger_name_standard(tmp_path, name):
    m = marke.laden(_schreiben(tmp_path, app_name=name, kontakt="Alex"))
    assert m.app_name == ("a" if name == "a\n" else "Labor-App")
    assert m.kontakt == "Alex"


@pytest.mark.parametrize("logo", ["../x.svg", "..\\x.svg", "C:\\x.svg", "/x.svg", "x.exe", "x.html", ".svg", "fehlt.svg", 3])
def test_logo_nur_bild_im_ordner(tmp_path, logo):
    (tmp_path / "x.svg").write_text(SVG, encoding="utf-8")
    ordner = tmp_path / "o"
    datei = _schreiben(ordner, logo_hell=logo)
    for n in ("x.exe", "x.html"):
        (ordner / n).write_text("x", encoding="utf-8")
    assert marke.laden(datei).logo_hell is None


def test_kontakt_satz():
    assert marke.Marke(kontakt="Alex").kontakt_satz == "Ruf Alex an."
    assert marke.Marke().kontakt_satz == "Frag die Person, die dir die App eingerichtet hat."


def test_seite_ohne_marke_neutral(pfade, monkeypatch, tmp_path):
    c = _client(pfade, monkeypatch, tmp_path / "fehlt.json")
    seite = c.get("/").text
    assert '<a class="marke" href="/">Labor-App</a>' in seite
    assert "gebaut von" not in seite and 'class="fuss"' not in seite
    assert c.get("/marke/hell").status_code == 404
    assert c.get("/marke/passwd").status_code == 404
    hilfe = c.get("/hilfe").text
    assert "Frag die Person, die dir die App eingerichtet hat." in hilfe
    assert "Kundenarchiv\\" in hilfe and "C:\\Praxis\\" in hilfe


def test_seite_mit_marke(pfade, monkeypatch, tmp_path):
    datei = _schreiben(tmp_path / "m", app_name="Meine App", kontakt="Alex", fuss_name="Praxis X",
                       logo_hell="h.svg", logo_dunkel="d.svg", logo_text="Praxis")
    for n in ("h.svg", "d.svg"):
        (tmp_path / "m" / n).write_text(SVG, encoding="utf-8")
    c = _client(pfade, monkeypatch, datei)
    seite = c.get("/vorlagen").text
    assert "Vorlagen – Meine App</title>" in seite and "Praxis X" in seite and 'alt="Praxis"' in seite
    assert c.get("/marke/hell").status_code == c.get("/marke/dunkel").status_code == 200
    assert c.get("/marke/hell").headers["content-type"].startswith("image/svg")
    assert "Ruf Alex an." in c.get("/hilfe").text


def test_name_wird_escaped(pfade, monkeypatch, tmp_path):
    datei = _schreiben(tmp_path, app_name="A & B", fuss_name="<b>x</b>")
    seite = _client(pfade, monkeypatch, datei).get("/").text
    assert "A &amp; B" in seite and "<b>x</b>" not in seite


def test_hilfe_nennt_eigene_ordner(pfade, monkeypatch, tmp_path):
    archiv = tmp_path / "HQ" / "04_KUNDEN"
    archiv.mkdir(parents=True)
    e = Einstellungen(kundenarchiv=archiv, labordaten=tmp_path / "HQ" / "07_LABOR")
    hilfe = _client(pfade, monkeypatch, tmp_path / "fehlt.json", e).get("/hilfe").text
    assert "04_KUNDEN" in hilfe and "07_LABOR" in hilfe and "Kundenarchiv\\" not in hilfe


def test_einrichtung_zeigt_marke(monkeypatch, tmp_path):
    monkeypatch.setenv("LABOR_MARKE", str(_schreiben(tmp_path, app_name="Meine App")))
    c = TestClient(create_einrichtung_app(tmp_path / "e.json", lambda t, s: None, lambda: None,
                                          erlaubte_hosts=TEST_HOSTS))
    assert "Meine App" in c.get("/").text and c.get("/hilfe").status_code == 200
