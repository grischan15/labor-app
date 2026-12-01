import json
import re
import shutil
from datetime import date

import pytest

from labor_app import db
from labor_app.kunden import neuer_kunde
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.boxes import Seite
from labor_app.pipeline.funde import ECHTWERT, FORMAT, ZUORDNUNG
from labor_app.pipeline.markdown import rendern
from labor_app.pipeline.tabelle import AUSGABE_ROLLEN, Zeile, Zelle

from conftest import HEUTE, SYNTH_DIR

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


@pytest.fixture
def mit_vorlagen(pfade):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    return pfade


def erika(pfade, conn, nachname="Musterfrau"):
    return neuer_kunde(pfade, conn, "Erika", nachname, date(1981, 8, 12), "w", HEUTE)


def pdf(stamm):
    return (SYNTH_DIR / f"{stamm}.pdf").read_bytes()


def test_rendern_formatiert_tabelle_text_und_abschnitte():
    zellen = {r: Zelle(t) for r, t in zip(AUSGABE_ROLLEN, ("Fer|ritin", "18", "ug/l", "30 - 300", "-", ""))}
    zeilen = [Zeile("ergebnis", zellen, 0), Zeile("text", {"text": Zelle("Hinweis")}, 0),
              Zeile("text", {"text": Zelle("Weg")}, 0, entfernt=True), Zeile("text", {"text": Zelle("Gut so.")}, 1)]
    md = rendern("2026-10-EMU", "Labor X", date(2025, 3, 14), 43, "w", ["Ergebnisse", "Beurteilung"], zeilen)
    assert md.startswith("# Laborbericht [2026-10-EMU]\n")
    assert "- Labor: Labor X" in md and "- Probendatum: 2025-03-14" in md
    assert "- Alter bei Probenahme: 43" in md and "- Geschlecht: w" in md
    assert "| Fer\\|ritin | 18 | µg/l | 30 - 300 | L | 0,60 × UG |  |  |  |" in md
    assert "## Ergebnisse" in md and "## Beurteilung" in md and "Weg" not in md
    assert md.index("Hinweis") < md.index("## Beurteilung") < md.index("Gut so.")


def test_textpdf_durchlauf_bis_freigabe(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    assert db.dokument_laden(conn, doc).status == "bereit"
    ziel = v.freigeben(pfade, conn, doc)
    assert ziel.name == "2026-10-EMU_2025-03-14_01.md" and ziel.parent == pfade.claude_arbeit / "2026-10-EMU" / "anonym"
    md = ziel.read_text(encoding="utf-8")
    assert "| Ferritin | 18 | µg/l | 30 - 300 | L |" in md
    assert "Alter bei Probenahme: 43" in md and "Labor: Laborgemeinschaft Nordstadt" in md
    for pii in WAHR["labor_a_basis"]["pii"]:
        assert pii not in md
    d = db.dokument_laden(conn, doc)
    assert (d.status, d.ausgabe, d.vorlage, d.probendatum) == ("freigegeben", ziel.name, "Labor A Basis", "2025-03-14")
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, doc)


def test_offener_fund_sperrt_bis_bestaetigung(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_gross"))
    assert db.dokument_laden(conn, doc).status == "pruefen"
    funde = v.zustand_laden(pfade, doc)["funde"]
    assert [f.art for f in funde] == [FORMAT]  # Datum im Kommentar
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, doc)
    assert v.fund_bestaetigen(pfade, conn, doc, funde[0].schluessel) == "bereit"
    md = v.freigeben(pfade, conn, doc).read_text(encoding="utf-8")
    assert "## Beurteilung" in md and "Eisenspeicher erniedrigt" in md


def test_falscher_kunde(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = neuer_kunde(pfade, conn, "Max", "Testmann", date(1975, 2, 3), "m", HEUTE)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    assert ZUORDNUNG in [f.art for f in v.zustand_laden(pfade, doc)["funde"]]
    assert db.dokument_laden(conn, doc).status == "pruefen"


def test_harter_fund_nur_durch_entfernen_loesbar(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn, nachname="Ferritin")
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    harte = [f for f in v.zustand_laden(pfade, doc)["funde"] if f.art == ECHTWERT]
    assert harte and all(f.hart for f in harte)
    with pytest.raises(ValueError):
        v.fund_bestaetigen(pfade, conn, doc, harte[0].schluessel)
    for zeile in sorted({f.zeile for f in harte}):
        v.zeile_entfernen(pfade, conn, doc, zeile)
    funde = v.zustand_laden(pfade, doc)["funde"]
    assert not [f for f in funde if f.art == ECHTWERT]


def test_zelle_korrigieren(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    zeilen = v.zustand_laden(pfade, doc)["zeilen"]
    i = next(i for i, z in enumerate(zeilen) if z.art == "ergebnis" and z.zellen["parameter"].text == "Glucose")
    v.zelle_korrigieren(pfade, conn, doc, i, "wert", "93")
    assert "| Glucose | 93 | mg/dl |" in v.vorschau(pfade, conn, doc)


def test_doppelter_upload_und_dateinamen(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    for _ in range(2):
        v.freigeben(pfade, conn, v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis")))
    namen = sorted(p.name for p in pfade.claude_arbeit.rglob("*") if p.is_file())
    assert namen == ["2026-10-EMU_2025-03-14_01.md", "2026-10-EMU_2025-03-14_02.md"]
    assert all(re.fullmatch(r"\d{4}-\d{2}-[A-Z]{3}\d*_\d{4}-\d{2}-\d{2}_\d{2}\.md", n) for n in namen)


def test_unbekanntes_labor_dann_vorlage_anwenden(pfade, conn):
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    assert db.dokument_laden(conn, doc).status == "vorlage_fehlt"
    vorlage = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    assert v.vorlage_anwenden(pfade, conn, doc, vorlage, speichern=True) == "bereit"
    assert list(pfade.vorlagen.glob("*.json"))
    with pytest.raises(ValueError):
        v.vorlage_anwenden(pfade, conn, doc, {**vorlage, "bereiche": []}, speichern=False)


def test_mehrere_passende_vorlagen_werden_gemeldet(pfade, conn):
    roh = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    (pfade.vorlagen / "a.json").write_text(json.dumps(roh), encoding="utf-8")
    (pfade.vorlagen / "b.json").write_text(json.dumps({**roh, "name": "Labor A Kopie"}), encoding="utf-8")
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    assert db.dokument_laden(conn, doc).status == "vorlage_fehlt"
    assert v.zustand_laden(pfade, doc)["vorlage_mehrdeutig"] is True
    (pfade.vorlagen / "b.json").unlink()
    assert v.auswerten(pfade, conn, doc) == "bereit"
    assert v.zustand_laden(pfade, doc)["vorlage_mehrdeutig"] is False


def test_einmalige_vorlage_wird_nicht_gespeichert(pfade, conn):
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    vorlage = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    assert v.vorlage_anwenden(pfade, conn, doc, vorlage, speichern=False) == "bereit"
    assert list(pfade.vorlagen.glob("*.json")) == []


def test_kein_pdf_und_ungueltige_id(pfade, conn):
    k = erika(pfade, conn)
    with pytest.raises(ValueError):
        v.importieren(pfade, conn, k.kunden_id, b"hallo")
    with pytest.raises(ValueError):
        v.dokument_ordner(pfade, "../../etc")


def test_geburtsdatum_anker_nicht_gefunden_gibt_zuordnungsfund(pfade, conn):
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    vorlage = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    for f in vorlage["felder"]:
        if f["rolle"] == "geburtsdatum":
            f["anker"] = "Gibt-es-nicht-im-Bericht"
    assert v.vorlage_anwenden(pfade, conn, doc, vorlage, speichern=False) == "pruefen"
    funde = v.zustand_laden(pfade, doc)["funde"]
    assert [f.art for f in funde] == [ZUORDNUNG]


def test_leckpruefung_im_ergebnis_blockiert_freigabe(pfade, conn):
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    vorlage = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    vorlage["labor"] = "Musterfrau Labor"
    status = v.vorlage_anwenden(pfade, conn, doc, vorlage, speichern=False)
    for f in v.zustand_laden(pfade, doc)["funde"]:
        if f.status == "offen" and not f.hart:
            status = v.fund_bestaetigen(pfade, conn, doc, f.schluessel)
    assert status == "bereit"
    with pytest.raises(v.FreigabeGesperrt, match="Prüfpunkt"):
        v.freigeben(pfade, conn, doc)
    assert not [p for p in pfade.claude_arbeit.rglob("*") if p.is_file()]
    # the final check became a hard check point, the report is back to "pruefen"
    from labor_app.pipeline.funde import SCHLUSSPRUEFUNG
    schluss = [f for f in v.zustand_laden(pfade, doc)["funde"] if f.art == SCHLUSSPRUEFUNG]
    assert len(schluss) == 1 and schluss[0].hart and "Nachname" in schluss[0].meldung
    assert db.dokument_laden(conn, doc).status == "pruefen"


def test_freigegebenes_dokument_ist_gesperrt(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    v.freigeben(pfade, conn, doc)
    with pytest.raises(ValueError, match="bereits freigegeben"):
        v.zeile_entfernen(pfade, conn, doc, 0)
    with pytest.raises(ValueError, match="bereits freigegeben"):
        v.vorlage_anwenden(pfade, conn, doc, {}, speichern=False)
    assert v.auswerten(pfade, conn, doc) == "freigegeben"
    assert db.dokument_laden(conn, doc).status == "freigegeben"


def test_kommentar_entfernen_leert_nur_den_hinweis(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    zeilen = v.zustand_laden(pfade, doc)["zeilen"]
    i = next(i for i, z in enumerate(zeilen) if z.art == "ergebnis" and z.zellen["parameter"].text == "Glucose")
    roh = v._roh_laden(pfade, doc)
    roh["zeilen"][i]["zellen"]["kommentar"] = {"text": "Nuechtern entnommen.", "boxen": []}
    v._roh_speichern(pfade, doc, roh)
    assert "Nuechtern entnommen." in v.vorschau(pfade, conn, doc)
    v.kommentar_entfernen(pfade, conn, doc, i)
    z = v.zustand_laden(pfade, doc)["zeilen"][i]
    assert z.zellen["kommentar"].text == "" and z.zellen["parameter"].text == "Glucose" and z.zellen["wert"].text
    assert "Nuechtern entnommen." not in v.vorschau(pfade, conn, doc)


def test_zustand_enthaelt_aussen_und_ausgeschlossen(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    z = v.zustand_laden(pfade, doc)
    assert isinstance(z["aussen"], list) and z["aussen"] and z["ausgeschlossen"] == []
    pfad = v.dokument_ordner(pfade, doc) / "zustand.json"
    roh = json.loads(pfad.read_text(encoding="utf-8"))
    assert roh["ausgeschlossen"] == []
    # State files from before exclusions: missing keys load as empty lists.
    del roh["ausgeschlossen"], roh["aussen"]
    pfad.write_text(json.dumps(roh), encoding="utf-8")
    z = v.zustand_laden(pfade, doc)
    assert z["aussen"] == [] and z["ausgeschlossen"] == []


def test_labor_d_pruefansicht_zustand(pfade, conn):
    from helfer import durchlauf

    w = WAHR["labor_d"]
    dokument_id, _ = durchlauf(pfade, conn, SYNTH_DIR / "labor_d.pdf", w["kunde"], SYNTH_DIR / "vorlagen")
    z = v.zustand_laden(pfade, dokument_id)
    assert z["ausgeschlossen"]
    assert all(b in z["aussen"] for b in z["ausgeschlossen"])


def test_labor_d_ausschluss_start_fehlt_sperrt_freigabe(pfade, conn):
    # Critical 1: an exclusion whose start text is missing in this report must never fail open.
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    pfad = pfade.vorlagen / "labor_d.json"
    daten = json.loads(pfad.read_text(encoding="utf-8"))
    daten["ausschluesse"][0]["start_anker"] = "Patientendaten"
    pfad.write_text(json.dumps(daten), encoding="utf-8")
    w = WAHR["labor_d"]["kunde"]
    k = neuer_kunde(pfade, conn, w["vorname"], w["nachname"], date.fromisoformat(w["geburtsdatum"]),
                    w["geschlecht"], HEUTE)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_d"))
    z = v.zustand_laden(pfade, doc)
    assert z["ausgeschlossen"] == []
    (fund,) = [f for f in z["funde"] if "wurde in diesem Bericht nicht gefunden" in f.meldung]
    assert fund.status == "offen" and fund.meldung.startswith(
        "Die ausgeschlossene Stelle 'Patientenblock' (Start-Text 'Patientendaten')")
    assert db.dokument_laden(conn, doc).status != "bereit"
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, doc)
    assert not list(pfade.claude_arbeit.rglob("*.md"))


def _befund_vorlage(pfade, anker):
    p = pfade.vorlagen / "labor_a_basis.json"
    roh = json.loads(p.read_text(encoding="utf-8"))
    roh["felder"].append({"rolle": "befunddatum", "anker": anker})
    p.write_text(json.dumps(roh), encoding="utf-8")


def test_befunddatum_geht_an_claude(mit_vorlagen, conn):
    pfade = mit_vorlagen
    _befund_vorlage(pfade, "Entnahme")  # the fixture has no report date: any labelled date stands in
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    assert db.dokument_laden(conn, doc).status == "bereit"
    md = v.freigeben(pfade, conn, doc).read_text(encoding="utf-8")
    assert "- Befunddatum: 2025-03-14" in md


def test_befunddatum_nicht_gefunden_ist_pruefpunkt(mit_vorlagen, conn):
    from labor_app.pipeline.funde import BEFUNDDATUM
    pfade = mit_vorlagen
    _befund_vorlage(pfade, "Befundausgang")
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    funde = [f for f in v.zustand_laden(pfade, doc)["funde"] if f.art == BEFUNDDATUM]
    assert len(funde) == 1 and not funde[0].hart
    assert db.dokument_laden(conn, doc).status == "pruefen"
    v.fund_bestaetigen(pfade, conn, doc, funde[0].schluessel)
    assert db.dokument_laden(conn, doc).status == "bereit"
    assert "- Befunddatum: unbekannt" in v.freigeben(pfade, conn, doc).read_text(encoding="utf-8")


def test_veraltete_lesung_wird_neu_gelesen(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    ordner = v.dokument_ordner(pfade, doc)
    assert v.lesung_auffrischen(pfade, conn, doc) is False  # current reading: nothing to do
    # a document read by an older app version: no marker, stale text
    (ordner / v.LESE_MARKE).unlink()
    seiten = json.loads((ordner / "seiten.json").read_text(encoding="utf-8"))
    seiten[0]["boxes"][0]["text"] = "veraltet"
    (ordner / "seiten.json").write_text(json.dumps(seiten), encoding="utf-8")
    assert v.lesung_auffrischen(pfade, conn, doc) is True
    neu = json.loads((ordner / "seiten.json").read_text(encoding="utf-8"))
    assert all(b["text"] != "veraltet" for s in neu for b in s["boxes"])
    assert (ordner / v.LESE_MARKE).exists()
    assert db.dokument_laden(conn, doc).status == "bereit"


def test_freigegebenes_dokument_wird_nicht_neu_gelesen(mit_vorlagen, conn):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    v.freigeben(pfade, conn, doc)
    (v.dokument_ordner(pfade, doc) / v.LESE_MARKE).unlink()
    assert v.lesung_auffrischen(pfade, conn, doc) is False


@pytest.mark.parametrize("rot_an", [True, False])
def test_vorschau_beachtet_rot_als_markierung_der_vorlage(mit_vorlagen, conn, rot_an):
    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    roh = v._roh_laden(pfade, doc)
    i = next(i for i, z in enumerate(roh["zeilen"])
             if z["art"] == "ergebnis" and z["zellen"]["parameter"]["text"] == "Glucose")
    for b in roh["zeilen"][i]["zellen"]["wert"]["boxen"]:
        b["farbe"] = "rot"
    roh["vorlage"]["rot_als_markierung"] = rot_an
    v._roh_speichern(pfade, doc, roh)
    zeile = next(l for l in v.vorschau(pfade, conn, doc).splitlines() if l.startswith("| Glucose |"))
    assert ("auffällig" in zeile) is rot_an


def test_einheiten_merken_nur_bekannte(mit_vorlagen, conn):
    from labor_app import einheiten
    from labor_app.pipeline import vorlage as vl

    pfade = mit_vorlagen
    k = erika(pfade, conn)
    doc = v.importieren(pfade, conn, k.kunden_id, pdf("labor_a_basis"))
    roh = v._roh_laden(pfade, doc)
    i = next(i for i, z in enumerate(roh["zeilen"])
             if z["art"] == "ergebnis" and z["zellen"]["parameter"]["text"] == "Ferritin")
    roh["zeilen"][i]["zellen"]["einheit"]["text"] = "Zork/ml"  # a unit the app does not know
    v._roh_speichern(pfade, doc, roh)
    name = roh["vorlage"]["name"]

    def gemerkt():
        return next(x for x in vl.alle_laden(pfade.vorlagen) if x.name == name).einheiten

    v._einheiten_merken(pfade, doc, k)
    assert "Ferritin" not in gemerkt() and gemerkt()  # other known units are remembered
    einheiten.eigene_speichern(pfade, ["Zork/ml"])
    v._einheiten_merken(pfade, doc, k)
    assert gemerkt()["Ferritin"] == "Zork/ml"


def test_t07_bild_start_fehlt_hinweis_landet_in_bereichs_funden():
    from test_grafik import boxen, vorlage

    seiten = [Seite(0, [b for b in boxen(0) if b.text != "Grafik Mikrobiom"], "s1", "text")]
    zustand = v._zustand_berechnen(vorlage(), seiten, [])
    assert "grafik|start_fehlt|b1" in [f["regel"] for f in zustand["bereichs_funde"]]
    assert zustand["grafiken"] == []
