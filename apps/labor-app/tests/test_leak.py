import json
import re

import pytest
from docx import Document

from labor_app import db
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.extract import seiten_laden
from labor_app.pipeline.tabelle import wert_von
from labor_app.rueckweg import berichte_einsetzen

from conftest import SYNTH_DIR
from helfer import durchlauf, leck_suche

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))
STAEMME = ["labor_a_basis", "labor_a_gross", "labor_b", "labor_c"]


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


def _werte(pfade, dokument_id):
    zeilen = v.zustand_laden(pfade, dokument_id)["zeilen"]
    return {z.zellen["parameter"].text: wert_von(z).zahl_text for z in zeilen if z.art == "ergebnis" and not z.entfernt}


@pytest.mark.parametrize("stamm", STAEMME)
def test_textpdf_kein_leck_und_alle_werte(pfade, conn, stamm):
    w = WAHR[stamm]
    dokument_id, _ = durchlauf(pfade, conn, SYNTH_DIR / f"{stamm}.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    assert leck_suche(pfade, w["pii"]) == []
    assert _werte(pfade, dokument_id) == {r["parameter"]: r["wert"] for r in w["zeilen"] if r["wert"] != "-folgt-"}


@pytest.mark.langsam
@pytest.mark.parametrize("stamm", STAEMME)
def test_scan_kein_leck_und_werte_mindestens_90_prozent(pfade, conn, stamm):
    w = WAHR[stamm]
    dokument_id, _ = durchlauf(pfade, conn, SYNTH_DIR / f"{stamm}_scan.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    assert leck_suche(pfade, w["pii"]) == []
    erkannt = _werte(pfade, dokument_id)
    soll = [r for r in w["zeilen"] if r["wert"] != "-folgt-"]
    richtig = sum(1 for r in soll if erkannt.get(r["parameter"]) == r["wert"])
    assert richtig / len(soll) >= 0.9, f"{richtig}/{len(soll)} richtig: {erkannt}"


def test_leak_labor_e_ueber_wizard(pfade, conn):
    """A lab taught only through the wizard (no template file given): layout -> save -> check -> release."""
    from fastapi.testclient import TestClient

    from conftest import TEST_HOSTS
    from helfer import wie_anwenderin_pruefen
    from test_assistent import einteilung_e
    from labor_app.web.app import create_app

    w = WAHR["labor_e"]
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    kunde = client.post("/kunden", data=w["kunde"], follow_redirects=False).headers["location"]
    doc = client.post(f"{kunde}/dokumente", files={"datei": ("labor_e.pdf", (SYNTH_DIR / "labor_e.pdf").read_bytes(),
                                                              "application/pdf")}, follow_redirects=False)
    dokument_id = doc.headers["location"].rsplit("/", 1)[1]
    assert v.zustand_laden(pfade, dokument_id)["vorlage"] is None
    r = client.post(f"/api/dokumente/{dokument_id}/assistent/speichern", json={"einteilung": einteilung_e()})
    assert r.status_code == 200, r.text
    wie_anwenderin_pruefen(pfade, conn, dokument_id)
    ziel = v.freigeben(pfade, conn, dokument_id)
    assert ziel.is_file()
    assert leck_suche(pfade, w["pii"]) == []
    assert _werte(pfade, dokument_id) == {r["parameter"]: r["wert"] for r in w["zeilen"] if r["wert"] != "-folgt-"}


def test_grafik_kein_leck(pfade, conn, monkeypatch):
    """A released graphic area: PNG next to the Markdown, file names and Markdown free of customer data."""
    import test_grafik as tg
    from labor_app.pipeline import grafik

    monkeypatch.setattr(grafik, "ocr_lesen", tg.FakeOcr("0 10 20"))
    k = tg.kunde_anlegen(pfade, conn)
    did = tg.dokument(pfade, conn, k, [tg.boxen(0)])
    v.auswerten(pfade, conn, did, tg.vorlage())
    tg.rest_bestaetigen(pfade, conn, did)
    ziel = v.freigeben(pfade, conn, did)
    assert list(ziel.parent.glob("*_grafik_*.png"))
    assert leck_suche(pfade, ["Erika", "Musterfrau", "12.08.1981", "1981-08-12"]) == []


@pytest.mark.langsam
def test_grafik_mit_gezeichnetem_namen_blockiert_echte_ocr(pfade, conn):
    """Real OCR: a name drawn into the graphic (not in any text layer) blocks the release, nothing is written."""
    from PIL import ImageDraw, ImageFont

    import test_grafik as tg

    k = tg.kunde_anlegen(pfade, conn)
    bild = tg.seite_bild()
    ImageDraw.Draw(bild).text((300, int(0.36 * tg.HOEHE)), "Erika Musterfrau", fill=(0, 0, 0),
                              font=ImageFont.load_default(size=40))
    did = tg.dokument(pfade, conn, k, [tg.boxen(0)], [bild])
    v.auswerten(pfade, conn, did, tg.vorlage())
    tg.rest_bestaetigen(pfade, conn, did)
    assert any(f.hart for f in tg.grafik_funde(pfade, did))
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, did)
    assert not list(pfade.claude_arbeit.rglob("*.png")) and not list(pfade.claude_arbeit.rglob("*.md"))


def test_rundreise_mit_claude_bericht(pfade, conn):
    w = WAHR["labor_a_basis"]
    _, ausgabe = durchlauf(pfade, conn, SYNTH_DIR / "labor_a_basis.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    kid = ausgabe.parent.parent.name
    (pfade.claude_arbeit / kid / "berichte" / f"{kid}_Auswertung.md").write_text(
        f"# Auswertung fuer {{{{{kid}.NAME}}}}\n\nFerritin ist erniedrigt.\n", encoding="utf-8")
    (ergebnis,) = berichte_einsetzen(pfade, conn)
    assert ergebnis.fehler == []
    texte = [p.text for p in Document(str(ergebnis.ziel)).paragraphs]
    assert "Auswertung fuer Erika Musterfrau" in texte
    assert leck_suche(pfade, w["pii"]) == []


@pytest.mark.parametrize("stamm", ["labor_a_gross", "labor_b"])
def test_schmaler_rahmen_nichts_rechts_davon_geht_an_claude(stamm, tmp_path):
    """Positivliste end to end: a frame-derived template that ends at x1=0.75 lets nothing right of it into the markdown."""
    from datetime import date

    from labor_app.db import Kunde
    from labor_app.pipeline.boxes import Box, beginnt_mit
    from labor_app.pipeline.extract import seiten_extrahieren
    from labor_app.pipeline.markdown import KOPF, rendern
    from labor_app.pipeline.pruefung import alle_pruefungen
    from labor_app.pipeline.rahmen import Rahmen, vorschlag
    from labor_app.pipeline.tabelle import extrahieren
    from labor_app.pipeline.vorlage import Vorlage

    hand = Vorlage.from_dict(json.loads((SYNTH_DIR / "vorlagen" / f"{stamm}.json").read_text(encoding="utf-8")))
    seiten = seiten_extrahieren(SYNTH_DIR / f"{stamm}.pdf", tmp_path)
    tab = hand.bereiche[0]
    alle = sorted((b for s in seiten for b in s.boxes), key=lambda b: (b.seite, b.yc))
    start = next(b for b in alle if beginnt_mit(b.text, tab.start_anker))
    ende = next(b for b in alle if (b.seite, b.yc) > (start.seite, start.yc)
                and any(beginnt_mit(b.text, e) for e in tab.ende_anker))
    neu, _ = vorschlag(seiten, Rahmen(start.seite, start.y0 - 0.002, ende.seite, ende.y0 - 0.002, 0.04, 0.75),
                       "tabelle", hand.seitenkopf_bis, hand.seitenfuss_ab)
    neu.titel = "Ergebnisse"
    vorlage = Vorlage(**{**hand.__dict__, "bereiche": [neu]})
    assert vorlage.validieren() == []
    # A synthetic name right of the frame, in the middle of the table.
    name = Box(start.seite, 0.80, start.y0 + 0.04, 0.95, start.y1 + 0.04, "Dr. med. Rechtsa Fiktiv", 1.0, "text")
    seiten[start.seite].boxes.append(name)
    ex = extrahieren(vorlage, seiten)
    kunde = Kunde("2026-10-EMU", "Erika", "Musterfrau", date(1981, 8, 12), "w", "2026-10-08")
    alle_pruefungen(ex.zeilen, kunde, ex.aussen, None)
    md = rendern("2026-10-EMU", hand.labor, None, None, "w", [neu.titel], ex.zeilen).replace(KOPF[0], "")  # fixed header
    assert any(z.art == "ergebnis" for z in ex.zeilen)
    dx = start.x0 - neu.start_anker_x
    rechts = [b for s in seiten for b in s.boxes if b.xc > neu.x1 + dx]
    links = [b.text for s in seiten for b in s.boxes if b.xc <= neu.x1 + dx]
    assert name in rechts and all(b in ex.aussen for b in rechts)
    nur_rechts = [b.text.strip() for b in rechts if b.text.strip() and not any(b.text.strip() in t for t in links)]
    assert "Dr. med. Rechtsa Fiktiv" in nur_rechts
    assert [t for t in nur_rechts if t in md] == []


def test_vorname_im_kuerzel_kein_leck(pfade, conn):
    """Uwe Weber: the id initials must not spell the first name (UWB, not UWE)."""
    w = WAHR["labor_a_basis"]
    kunde = {**w["kunde"], "vorname": "Uwe", "nachname": "Weber"}
    _, ausgabe = durchlauf(pfade, conn, SYNTH_DIR / "labor_a_basis.pdf", kunde, SYNTH_DIR / "vorlagen")
    assert ausgabe.parent.parent.name == "2026-10-UWB"
    assert leck_suche(pfade, ["Uwe", "Weber"]) == []


def test_bindestrich_vorname_kein_leck(pfade, conn):
    w = WAHR["labor_a_basis"]
    kunde = {**w["kunde"], "vorname": "Uwe-Jens", "nachname": "Weber"}
    _, ausgabe = durchlauf(pfade, conn, SYNTH_DIR / "labor_a_basis.pdf", kunde, SYNTH_DIR / "vorlagen")
    assert ausgabe.parent.parent.name == "2026-10-UWB"
    assert leck_suche(pfade, ["Uwe", "Jens", "Weber"]) == []


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _tabellenzeilen(md: str) -> list[list[str]]:
    """Cells of every Markdown table row (header and separator rows included)."""
    zeilen = []
    for z in md.splitlines():
        z = z.strip()
        if not z.startswith("|"):
            continue
        inhalt = z[1:]
        if inhalt.endswith("|") and not inhalt.endswith("\\|"):
            inhalt = inhalt[:-1]
        zeilen.append([c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", inhalt)])
    return zeilen


def _ohne_folgt(w):
    """Result rows the pipeline can read as numbers: the '-folgt-' row is a text row, not a result."""
    return {r["parameter"]: r["wert"] for r in w["zeilen"] if r["wert"] != "-folgt-"}


def test_labor_c_parameternamen_ohne_marker_und_methode(pfade, conn):
    w = WAHR["labor_c"]
    dokument_id, _ = durchlauf(pfade, conn, SYNTH_DIR / "labor_c.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    assert _werte(pfade, dokument_id) == _ohne_folgt(w)


def test_labor_c_werte_gruppen_und_folgt_zeile(pfade, conn):
    w = WAHR["labor_c"]
    dokument_id, _ = durchlauf(pfade, conn, SYNTH_DIR / "labor_c.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    assert leck_suche(pfade, w["pii"]) == []
    erwartet = _ohne_folgt(w)
    erkannt = _werte(pfade, dokument_id)
    # Names are matched by prefix here (the exact names are covered by the test above).
    assert len(w["zeilen"]) == 6  # 6 rows in the report, one of them the text row "-folgt-"
    assert len(erkannt) == 5
    assert len(erkannt) == len(erwartet)
    for name, wert in erwartet.items():
        treffer = [n for n in erkannt if n.startswith(name)]
        assert len(treffer) == 1 and erkannt[treffer[0]] == wert, f"{name}: {erkannt}"
    assert not any(("*" in n) for n in erkannt)

    md = v.vorschau(pfade, conn, dokument_id)
    assert _tabellenzeilen(md)[0][-1] == "Hinweis" and "Umgerechnet" in _tabellenzeilen(md)[0]
    folgt = next(r for r in w["zeilen"] if r["wert"] == "-folgt-")["parameter"]
    assert not any(n.startswith(folgt) for n in erkannt)
    name = folgt.split(" (")[0]  # the text row keeps the footnote marks between name and method
    text_zeilen = [z for z in md.splitlines() if name in z and not z.strip().startswith("|")]
    assert text_zeilen, "the -folgt- row must appear as a text row"


def test_labor_c_gruppen_als_fett_ueberschrift(pfade, conn):
    w = WAHR["labor_c"]
    dokument_id, _ = durchlauf(pfade, conn, SYNTH_DIR / "labor_c.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    md = v.vorschau(pfade, conn, dokument_id)
    for g in w["gruppen"]:
        assert f"**{g}**" in md, g


def test_labor_c_kommentare_in_hinweis_spalte(pfade, conn):
    w = WAHR["labor_c"]
    dokument_id, _ = durchlauf(pfade, conn, SYNTH_DIR / "labor_c.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    zeilen = _tabellenzeilen(v.vorschau(pfade, conn, dokument_id))
    for k in w["kommentare"]:
        if k["parameter"].startswith("Holotranscobalamin"):
            continue  # a text row, not a result row: its comment stays a text row
        passend = [z for z in zeilen if z[0].startswith(k["parameter"])]
        assert len(passend) == 1, f"Zeile fuer {k['parameter']}: {passend}"
        assert _norm(passend[0][-1]) == _norm(k["hinweis"]), f"Hinweis falsch: {k['parameter']}: {passend[0]}"


def test_labor_d_nichts_verloren_ausser_patientenblock(pfade, conn):
    w = WAHR["labor_d"]
    dokument_id, _ = durchlauf(pfade, conn, SYNTH_DIR / "labor_d.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    assert leck_suche(pfade, w["pii"]) == []
    erkannt = _werte(pfade, dokument_id)
    assert len(erkannt) == 30
    assert erkannt == {r["parameter"]: r["wert"] for r in w["zeilen"]}

    md = _norm(v.vorschau(pfade, conn, dokument_id))
    for satz in w["textseiten"]:
        assert _norm(satz) in md, f"Satz fehlt: {satz}"

    zustand = v.zustand_laden(pfade, dokument_id)
    aus = zustand["ausgeschlossen"]
    assert aus and all(b.seite == 0 for b in aus)
    text = _norm(" ".join(b.text for b in aus))
    assert w["kunde"]["vorname"] in text and w["kunde"]["nachname"] in text
    assert "04.11.1968" in text

    seiten = seiten_laden(v.dokument_ordner(pfade, dokument_id) / "seiten.json")
    assert len(seiten) == 15
    assert not [z for z in zustand["zeilen"] if z.seite == w["grafikseite"]]

    # Nothing but the patient block, the title block (page 0) and footers may stay outside the areas.
    fuss = zustand["vorlage"]["seitenfuss_ab"]
    rest = [b for b in zustand["aussen"] if b not in aus]
    texte_aussen = _norm(" ".join(b.text for b in rest))
    for satz in w["textseiten"]:
        assert _norm(satz) not in texte_aussen
    for r in w["zeilen"]:
        assert r["parameter"] not in texte_aussen
    assert [b for b in rest if b.seite != 0 and b.y0 < fuss] == []


@pytest.mark.langsam
def test_labor_c_scan_mindestens_90_prozent(pfade, conn):
    w = WAHR["labor_c"]
    dokument_id, _ = durchlauf(pfade, conn, SYNTH_DIR / "labor_c_scan.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    assert leck_suche(pfade, w["pii"]) == []
    erkannt = _werte(pfade, dokument_id)
    assert len(erkannt) == 5  # 6 report rows minus the "-folgt-" text row
    soll = [r for r in w["zeilen"] if r["wert"] != "-folgt-"]
    richtig = sum(1 for r in soll if erkannt.get(r["parameter"]) == r["wert"])
    assert richtig / len(soll) >= 0.9, f"{richtig}/{len(soll)} richtig: {erkannt}"
