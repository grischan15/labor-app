"""Table UI: hard check points can be accepted only through the confirmation window (bestaetigt=1); a refused
release shows its message at the release button and opens the check point list. All data synthetic."""
import html
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import SYNTH_DIR
from labor_app import db
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.funde import ECHTWERT, SCHLUSSPRUEFUNG

from test_web import client, hochladen, kunde_anlegen  # noqa: F401 (fixture)


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


def _ferritin(client):
    """Customer whose surname is a parameter name: hard ECHTWERT check points in the table."""
    doc = hochladen(client, kunde_anlegen(client, "Erika", "Ferritin"), "labor_a_basis")
    return doc, doc.rsplit("/", 1)[1]


def _funde(pfade, dok, art=None):
    return [f for f in v.zustand_laden(pfade, dok)["funde"] if art is None or f.art == art]


def _formulare(seite):
    return re.findall(r'<form method="post" action="[^"]*/funde/akzeptieren" data-bestaetigen>.*?</form>', seite,
                      flags=re.S)


def test_akzeptieren_nur_mit_bestaetigung(client, pfade):
    doc, dok = _ferritin(client)
    (f, *_) = [f for f in _funde(pfade, dok, ECHTWERT) if f.status == "offen"]
    vorher = v._roh_laden(pfade, dok).get("ausnahmen", [])
    for daten in ({"schluessel": f.schluessel}, {"schluessel": f.schluessel, "bestaetigt": ""},
                  {"schluessel": f.schluessel, "bestaetigt": "ja"}):
        r = client.post(f"{doc}/funde/akzeptieren", data=daten, follow_redirects=False)
        assert r.status_code == 303 and "fehler=" in r.headers["location"]
        assert v._roh_laden(pfade, dok).get("ausnahmen", []) == vorher
        assert next(g for g in _funde(pfade, dok) if g.schluessel == f.schluessel).status == "offen"
    assert "Bitte bestätige das Akzeptieren." in client.get(r.headers["location"]).text

    r = client.post(f"{doc}/funde/akzeptieren", data={"schluessel": f.schluessel, "bestaetigt": "1"},
                    follow_redirects=False)
    assert r.status_code == 303 and "fehler=" not in r.headers["location"]
    assert r.headers["location"].endswith("#pruefpunkte") and "weg=tabelle" in r.headers["location"]
    assert next(g for g in _funde(pfade, dok) if g.schluessel == f.schluessel).status == "ausnahme"
    assert "(akzeptiert)" in client.get(r.headers["location"]).text


def test_weicher_oder_unbekannter_punkt_wird_abgelehnt(client, pfade):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_gross")
    dok = doc.rsplit("/", 1)[1]
    weich = next(f for f in _funde(pfade, dok) if not f.hart and f.status == "offen")
    for schluessel in (weich.schluessel, "gibt|es|nicht"):
        r = client.post(f"{doc}/funde/akzeptieren", data={"schluessel": schluessel, "bestaetigt": "1"},
                        follow_redirects=False)
        assert r.status_code == 303 and "fehler=" in r.headers["location"]
    assert next(g for g in _funde(pfade, dok) if g.schluessel == weich.schluessel).status == "offen"


def test_akzeptieren_formular_nur_bei_harten_punkten(client, pfade):
    doc, dok = _ferritin(client)
    seite = client.get(doc).text
    formulare = _formulare(seite)
    harte = [f for f in _funde(pfade, dok) if f.hart and f.status == "offen"]
    assert harte and len(formulare) == len(harte)
    schluessel = {html.unescape(re.search(r'name="schluessel" value="([^"]+)"', x)[1]) for x in formulare}
    assert schluessel == {f.schluessel for f in harte}
    for x in formulare:
        assert '<input type="hidden" name="bestaetigt" value="">' in x and ">Akzeptieren</button>" in x
    # A report without hard check points has no such form.
    ohne = hochladen(client, kunde_anlegen(client, "Paula", "Probe"), "labor_a_gross")
    assert not _formulare(client.get(ohne).text)


def test_seite_laedt_bestaetigungsfenster(client):
    doc, _ = _ferritin(client)
    seite = client.get(doc).text
    assert re.search(r'<script src="/static/hinweis_bestaetigen\.js\?v=\d+"></script>', seite)
    js = client.get("/static/hinweis_bestaetigen.js")
    assert js.status_code == 200
    for text in ("Wirklich akzeptieren?", "Ja, akzeptieren", "Abbrechen", "data-bestaetigen",
                 "Akzeptierst du, geht diese Stelle so an Claude.", "Warum: Mach das nur"):
        assert text in js.text
    assert 'value = "1"' in js.text


def test_freigabe_fehler_beim_knopf_und_sprung_zum_pruefpunkt(client, pfade, conn):
    doc = hochladen(client, kunde_anlegen(client, "Erika", "Ferritin"), "labor_a_basis")
    dok = doc.rsplit("/", 1)[1]
    roh = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    roh["labor"] = "Erika Labor"  # first name in the Markdown, not in a table cell
    v.vorlage_anwenden(pfade, conn, dok, roh, speichern=False)
    for _ in range(100):
        offen = [f for f in _funde(pfade, dok) if f.status == "offen"]
        if not offen:
            break
        if offen[0].hart:
            v.fund_akzeptieren(pfade, conn, dok, offen[0].schluessel, bestaetigt=True)
        else:
            v.fund_bestaetigen(pfade, conn, dok, offen[0].schluessel)
    assert db.dokument_laden(conn, dok).status == "bereit"

    r = client.post(f"{doc}/freigeben", follow_redirects=False)
    assert r.status_code == 303
    ort = r.headers["location"]
    teile = urlsplit(ort)
    assert teile.fragment == "pruefpunkte" and parse_qs(teile.query)["weg"] == ["tabelle"]
    assert not [p for p in pfade.claude_arbeit.rglob("*") if p.is_file()]
    (s,) = _funde(pfade, dok, SCHLUSSPRUEFUNG)

    seite = client.get(ort).text
    meldung = parse_qs(teile.query)["freigabe_fehler"][0]
    knopf = seite.index("An Claude übergeben</button>")
    fehler_beim_knopf = seite.index('id="freigabe-fehler"')
    assert knopf < fehler_beim_knopf and html.escape(meldung) in seite[fehler_beim_knopf:fehler_beim_knopf + 500]
    liste = seite.index('id="pruefpunkte"')
    assert html.escape(meldung) in seite[liste:liste + 500]
    # The new final-check point can be accepted from the list (only the accept form, nothing else).
    assert html.escape(s.schluessel) in "".join(_formulare(seite))


def test_freigabe_fehler_ohne_offenen_punkt_springt_zur_meldung(client, monkeypatch):
    doc = hochladen(client, kunde_anlegen(client), "labor_a_basis")

    def gesperrt(*a, **k):
        raise v.FreigabeGesperrt("Gesperrt zum Test.")

    monkeypatch.setattr(v, "freigeben", gesperrt)
    r = client.post(f"{doc}/freigeben", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#freigabe-fehler")
    seite = client.get(r.headers["location"]).text
    assert 'id="freigabe-fehler"' in seite and "Gesperrt zum Test." in seite
