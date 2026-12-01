import io
import json
import re
import shutil

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from labor_app import vorlagen_verwaltung
from labor_app.pipeline import pruefpunkte as pp
from labor_app.pipeline.funde import (BEFUNDDATUM, BEREICH, ECHTWERT, EINHEIT, FLAG, FORMAT, OCR_UNSICHER, PROBENDATUM,
                                      VOLLSTAENDIGKEIT, ZEICHEN, ZUORDNUNG, Fund)
from labor_app.pipeline.pruefpunkt_text import GENERISCH, knoepfe, satz
from labor_app.web.app import create_app

from conftest import SYNTH_DIR, TEST_HOSTS

UMSCHREIBUNG = re.compile(r"(?i)ae|oe|ue")

VORLAGEN_FUNDE = [
    Fund(BEREICH, "m", regel=pp.mit_tabelle(pp.START_FEHLT, 0)),
    Fund(BEREICH, "m", regel=pp.mit_tabelle(pp.ENDE_FEHLT, 0)),
    Fund(BEREICH, "m", regel=pp.mit_tabelle(pp.WERTE_NACH_ENDE, 0)),
    Fund(BEREICH, "m", regel=pp.BRIEFKOPF_FEHLT),
    Fund(BEREICH, "m", regel=pp.AUSSCHLUSS_FEHLT),
    Fund(VOLLSTAENDIGKEIT, "m", seite=0, bbox=[0.1, 0.2, 0.3, 0.25], regel=pp.mit_tabelle(pp.TEXT_AUSSERHALB, 1)),
    Fund(VOLLSTAENDIGKEIT, "m", seite=0, bbox=[0.1, 0.2, 0.3, 0.25], regel=pp.mit_tabelle(pp.IGNORIERTE_SPALTE, 1)),
    Fund(VOLLSTAENDIGKEIT, "m", seite=0, bbox=[0.1, 0.2, 0.3, 0.25], regel=pp.AUSSERHALB_BEREICH),
    Fund(EINHEIT, "m", regel=pp.mit_tabelle(pp.EINHEIT_SAMMEL, 0)),
    Fund(PROBENDATUM, "m", regel=pp.DATUM_PROBENDATUM),
    Fund(BEFUNDDATUM, "m", regel=pp.DATUM_BEFUNDDATUM),
    Fund(ZUORDNUNG, "kein Geburtsdatum", regel=pp.KEIN_GEBURTSDATUM),
]
WERT_FUNDE = [
    Fund(OCR_UNSICHER, "m", zeile=1, rolle="wert"), Fund(ZEICHEN, "m", zeile=1, rolle="wert"),
    Fund(EINHEIT, "m", zeile=1, rolle="einheit"), Fund(FLAG, "m", zeile=1, rolle="wert"),
    Fund(FORMAT, "m", zeile=1, rolle="parameter"), Fund(VOLLSTAENDIGKEIT, "m", zeile=1),
    Fund(ECHTWERT, "m", zeile=1, rolle="parameter", hart=True),
    Fund(ZUORDNUNG, "Geburtsdatum passt nicht"),
]


def aktionen(f):
    return [k["aktion"] for k in knoepfe(f)]


@pytest.mark.parametrize("f", VORLAGEN_FUNDE + WERT_FUNDE)
def test_satz_je_art_ohne_umschreibung(f):
    s = satz(f)
    assert s and s != GENERISCH and not UMSCHREIBUNG.search(s)


def test_satz_fallback_generisch():
    assert satz(Fund("unbekannt", "m")) == GENERISCH


def test_knoepfe_vorlagen_tabelle():
    k = knoepfe(VORLAGEN_FUNDE[0])
    assert [x["aktion"] for x in k[:2]] == ["sprung", "akzeptieren"]
    assert k[0]["schritt"] == 3 and "Schritt 3" in k[0]["text"] and k[1]["text"] == "Passt so, gehört so"
    # head / unit / date
    assert knoepfe(VORLAGEN_FUNDE[3])[0]["schritt"] == 2 and "akzeptieren" not in aktionen(VORLAGEN_FUNDE[3])
    assert knoepfe(VORLAGEN_FUNDE[5])[1]["text"] == "Passt so, gehört nicht zu den Werten"
    assert knoepfe(VORLAGEN_FUNDE[7])[0]["text"] == "Bereich im Schritt 3 erweitern"
    assert knoepfe(VORLAGEN_FUNDE[8])[1]["text"] == "Passt so, Einheit steht im Wert"
    assert knoepfe(VORLAGEN_FUNDE[9])[0]["schritt"] == 4 and "akzeptieren" not in aktionen(VORLAGEN_FUNDE[9])
    assert "akzeptieren" in aktionen(VORLAGEN_FUNDE[10])
    assert "akzeptieren" not in aktionen(VORLAGEN_FUNDE[11])


def test_knoepfe_wertfunde_wie_heute():
    assert aktionen(WERT_FUNDE[0]) == ["bestaetigen", "korrigieren", "zeile_weg", "kein_messwert", "hinweis_weg"]
    assert all("akzeptieren" not in aktionen(f) and "sprung" not in aktionen(f) for f in WERT_FUNDE)
    assert aktionen(WERT_FUNDE[7]) == ["bestaetigen"]


def test_echtwert_ohne_passt_so():
    assert "bestaetigen" not in aktionen(WERT_FUNDE[6])
    # a hard point is never "Passt so", but can be accepted consciously (last button, confirmation on the page)
    assert aktionen(WERT_FUNDE[6]) == ["korrigieren", "zeile_weg", "hinweis_weg", "akzeptieren_hart"]


def test_akzeptieren_nur_wenn_akzeptierbar():
    hart = Fund(BEREICH, "m", regel=pp.mit_tabelle(pp.START_FEHLT, 0), hart=True)
    assert "akzeptieren" not in aktionen(hart)


# ---------------------------------------------------------------- pages

@pytest.fixture
def client(pfade):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def _dokument(client):
    r = client.post("/kunden", data={"vorname": "Erika", "nachname": "Musterfrau", "geburtsdatum": "1981-08-12",
                                     "geschlecht": "w"}, follow_redirects=False)
    kunde = r.headers["location"]
    r = client.post(f"{kunde}/dokumente", files={"datei": ("x.pdf", (SYNTH_DIR / "labor_a_basis.pdf").read_bytes(),
                    "application/pdf")}, follow_redirects=False)
    return r.headers["location"]


def _funde_setzen(pfade, doc, funde):
    pfad = pfade.dokumente / doc.rsplit("/", 1)[1] / "zustand.json"
    roh = json.loads(pfad.read_text(encoding="utf-8"))
    roh["funde"] = [f.to_dict() for f in funde]
    pfad.write_text(json.dumps(roh, ensure_ascii=False), encoding="utf-8")


def test_dokumentseite_zwei_gruppen_ohne_akzeptieren(client, pfade):
    doc = _dokument(client)
    bestaetigt = Fund(BEREICH, "bestaetigt hier", regel=pp.mit_tabelle(pp.ENDE_FEHLT, 0), status="bestaetigt")
    _funde_setzen(pfade, doc, [VORLAGEN_FUNDE[5], WERT_FUNDE[0], WERT_FUNDE[6], bestaetigt])
    text = client.get(doc).text
    assert "In der Vorlage klären" in text and "Prüfst du nach dem Speichern" in text
    assert "kommen bei jedem Bericht dieses Labors wieder" in text and "betreffen nur die Werte" in text
    assert 'data-aktion="akzeptieren"' not in text
    assert 'data-aktion="sprung"' in text
    assert "In der Vorlage als passend markiert" in text
    # hard check point: no "Passt so" form for it, only for the value check point and the template one
    assert text.count('data-aktion="bestaetigen"') == 2


def test_sprung_link_mit_seite_und_stelle(client, pfade):
    doc = _dokument(client)
    _funde_setzen(pfade, doc, [VORLAGEN_FUNDE[5]])
    text = client.get(doc).text
    assert re.search(r'href="/dokumente/[0-9a-f]{32}/anlernen\?schritt=3&seite=0&stelle=0\.1000,0\.2000,0\.3000,0\.2500"',
                     text)
    assert "mark=0.1000,0.2000,0.3000,0.2500" in text


def test_hinweis_bei_geloeschter_vorlage(client, pfade):
    doc = _dokument(client)
    text = client.get(doc).text
    assert "Vorlage gelöscht" not in text
    from labor_app import db
    conn = db.verbinden(pfade.db)
    name = conn.execute("select vorlage from dokument where dokument_id = ?", (doc.rsplit("/", 1)[1],)).fetchone()[0]
    conn.close()
    assert name and vorlagen_verwaltung.existiert(pfade, "tabelle", name)
    for p in pfade.vorlagen.glob("*.json"):
        p.unlink()
    text = client.get(doc).text
    assert "Vorlage gelöscht, dieser Bericht nutzt seine gespeicherte Fassung" in text


def test_vergleich_gruppiert_ueber_pruefpunkte_gruppe(client):
    from test_assistent import einteilung_e
    doc = _dokument(client)
    r = client.post(doc.replace("/dokumente/", "/api/dokumente/") + "/assistent/pruefen",
                    json={"einteilung": einteilung_e()})
    assert r.status_code == 200
    funde = r.json()["funde"]
    text = client.get(f"{doc}/anlernen/vorschau").text
    offen_vorlage = [f for f in funde if f["status"] == "offen" and f["gruppe"] == pp.GRUPPE_VORLAGE]
    offen_bericht = [f for f in funde if f["status"] == "offen" and f["gruppe"] == pp.GRUPPE_BERICHT]
    assert ("In der Vorlage klären" in text) == bool(offen_vorlage)
    assert ('class="gruppe-bericht"' in text) == bool(offen_bericht)


def _zeile(y0, y1, ueberschrift=False, seite=0, art="ergebnis"):
    from labor_app.pipeline.boxes import Box
    from labor_app.pipeline.tabelle import Zelle, Zeile
    box = Box(seite, 0.1, y0, 0.4, y1, "x")
    return Zeile(art, {"parameter": Zelle("x", [box]), "wert": Zelle("1", [Box(seite, 0.5, y0, 0.6, y1, "1")]),
                       "vorwert": Zelle("2", [Box(seite, 0.7, y0, 0.8, y1, "2")])}, ueberschrift=ueberschrift)


def test_kontext_bereich_bis_ueberschrift():
    from labor_app.web.pruefpunkt_bild import kontext_bereich
    zeilen = [_zeile(0.10, 0.12, ueberschrift=True), _zeile(0.12, 0.14), _zeile(0.14, 0.16), _zeile(0.16, 0.18)]
    y0, y1 = kontext_bereich(zeilen, 3, zeilen[3].bbox)
    assert y0 == pytest.approx(0.10)  # starts at the heading, which is within four row heights
    assert y1 == pytest.approx(0.18 + 2 * 0.02)


def test_kontext_bereich_max_vier_zeilen():
    from labor_app.web.pruefpunkt_bild import kontext_bereich
    zeilen = [_zeile(0.01, 0.03, ueberschrift=True)] + [_zeile(0.30 + i * 0.03, 0.32 + i * 0.03) for i in range(2)]
    y0, y1 = kontext_bereich(zeilen, 2, zeilen[2].bbox)
    assert y0 == pytest.approx(0.33 - 4 * 0.02)  # heading too far away: capped at four row heights
    ohne = kontext_bereich([], None, [0.1, 0.02, 0.4, 0.04])
    assert ohne[0] == 0.0 and 0.0 < ohne[1] <= 1.0  # clamped to the page


def test_zellen_rahmen_nur_gleiche_seite():
    from labor_app.pipeline.boxes import Box
    from labor_app.web.pruefpunkt_bild import zellen_rahmen
    z = _zeile(0.2, 0.22)
    assert zellen_rahmen(z) == {"wert": [0.5, 0.2, 0.6, 0.22], "vorwert": [0.7, 0.2, 0.8, 0.22]}
    z.zellen["vorwert"].boxen.append(Box(1, 0.7, 0.9, 0.8, 0.95, "2"))
    assert zellen_rahmen(z)["vorwert"] == [0.7, 0.2, 0.8, 0.22]


def test_ausschnitt_mit_wert_und_vorwert_rahmen(client):
    doc = _dokument(client)
    basis = client.get(f"{doc}/ausschnitt.png?seite=0&y0=0.2&y1=0.3")
    r = client.get(f"{doc}/ausschnitt.png?seite=0&y0=0.2&y1=0.3&wert=0.5,0.2,0.6,0.22&vorwert=0.7,0.2,0.8,0.22")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(r.content)).convert("RGB").tobytes() != \
        Image.open(io.BytesIO(basis.content)).convert("RGB").tobytes()


def test_ausschnitt_ungueltiger_rahmen_400(client):
    doc = _dokument(client)
    for param in ("wert=1,2", "vorwert=0.5,0.2,0.4,0.3", "wert=a,b,c,d", "vorwert=0,0,2,1"):
        assert client.get(f"{doc}/ausschnitt.png?seite=0&y0=0.2&y1=0.3&{param}").status_code == 400


def test_karte_hat_miniatur_und_sprung(client, pfade):
    doc = _dokument(client)
    _funde_setzen(pfade, doc, [VORLAGEN_FUNDE[5]])
    text = client.get(doc).text
    assert 'class="miniatur"' in text and "Seite 1 von" in text
    assert f"{doc}/seite/0.png" in text
    assert "#original-seite-0" in text and 'id="original-seite-0"' in text
    mit_stelle = client.get(f"{doc}?seite=0&stelle=0.1,0.2,0.3,0.25").text
    assert "stelle-markiert" in mit_stelle
    assert "stelle-markiert" not in client.get(f"{doc}?seite=0&stelle=kaputt").text


def test_karte_im_assistenten_oeffnet_seitenbild_im_neuen_tab(client):
    from test_assistent import einteilung_e
    doc = _dokument(client)
    r = client.post(doc.replace("/dokumente/", "/api/dokumente/") + "/assistent/pruefen",
                    json={"einteilung": einteilung_e()})
    assert r.status_code == 200
    text = client.get(f"{doc}/anlernen/vorschau").text
    if 'class="miniatur"' in text:
        assert 'target="_blank"' in text and "kein-messwert" not in text


def test_ausschnitt_mit_markierung(client):
    doc = _dokument(client)
    r = client.get(f"{doc}/ausschnitt.png?seite=0&y0=0.2&y1=0.3&mark=0.1,0.2,0.4,0.3")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    markiert = Image.open(io.BytesIO(r.content)).convert("RGB")
    r2 = client.get(f"{doc}/ausschnitt.png?seite=0&y0=0.2&y1=0.3")
    ohne = Image.open(io.BytesIO(r2.content)).convert("RGB")
    assert markiert.size == ohne.size and markiert.tobytes() != ohne.tobytes()
    assert client.get(f"{doc}/ausschnitt.png?seite=0&y0=0.2&y1=0.3&x0=0.1&x1=0.5").status_code == 200
    assert client.get(f"{doc}/ausschnitt.png?seite=0&y0=0.2&y1=0.3&mark=1,2").status_code == 400
