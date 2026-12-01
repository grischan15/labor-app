"""Withdraw a release: both ways, synthetic reports only."""
import shutil
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import HEUTE, SYNTH_DIR, TEST_HOSTS
from labor_app import db
from labor_app.kunden import claude_ordner, neuer_kunde
from labor_app.pipeline import pdfweg
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.schwaerzung import speichern
from labor_app.web.app import create_app
from test_pdfweg import alle_ansehen, bericht, vorlage_f
from labor_app.pipeline.extract import seiten_extrahieren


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


def tabellen_bericht(pfade, conn):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    doc = v.importieren(pfade, conn, k.kunden_id, (SYNTH_DIR / "labor_a_basis.pdf").read_bytes())
    return doc, k


def pdf_bericht(pfade, conn, tmp_path):
    lehr = seiten_extrahieren(SYNTH_DIR / "labor_f.pdf", tmp_path / "lehr")
    speichern(vorlage_f(lehr), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    assert alle_ansehen(pfade, conn, did) == "bereit"
    return did, kunde


def auswertung_ablegen(pfade, kunden_id):
    ordner = claude_ordner(pfade, kunden_id) / "berichte"
    ordner.mkdir(parents=True, exist_ok=True)
    (ordner / "auswertung.md").write_text("# Auswertung\n", encoding="utf-8")


def test_tabellenweg_zurueck_entfernt_datei_und_ist_bearbeitbar(mit_vorlagen, conn):
    pfade = mit_vorlagen
    doc, k = tabellen_bericht(pfade, conn)
    ziel = v.freigeben(pfade, conn, doc)
    assert ziel.is_file()
    assert v.freigabe_zurueckziehen(pfade, conn, doc) is False
    assert not ziel.exists()
    d = db.dokument_laden(conn, doc)
    assert d.status == "bereit" and d.ausgabe is None
    assert v.zeile_entfernen(pfade, conn, doc, 0) in ("bereit", "pruefen")  # editable again
    neu = v.freigeben(pfade, conn, doc)
    assert neu.is_file() and db.dokument_laden(conn, doc).status == "freigegeben"


def test_pdfweg_zurueck(pfade, conn, tmp_path):
    did, kunde = pdf_bericht(pfade, conn, tmp_path)
    ziel = pdfweg.freigeben(pfade, conn, did)
    assert ziel.is_file()
    assert pdfweg.freigabe_zurueckziehen(pfade, conn, did) is False
    assert not ziel.exists()
    z = pdfweg.zustand(pfade, did)
    assert z["ausgabe"] is None and z["status"] != "freigegeben"
    protokoll = (v.dokument_ordner(pfade, did) / pdfweg.PROTOKOLL).read_text(encoding="utf-8")
    assert f"freigabe zurueckgezogen {ziel.name}" in protokoll
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.8, "x1": 0.2, "y1": 0.85})  # editable again
    alle_ansehen(pfade, conn, did)
    assert pdfweg.freigeben(pfade, conn, did).is_file()


def test_zurueck_meldet_vorhandene_auswertung(mit_vorlagen, conn, tmp_path):
    pfade = mit_vorlagen
    doc, k = tabellen_bericht(pfade, conn)
    v.freigeben(pfade, conn, doc)
    auswertung_ablegen(pfade, k.kunden_id)
    assert v.freigabe_zurueckziehen(pfade, conn, doc) is True
    pdf_doc, kunde = pdf_bericht(pfade, conn, tmp_path)
    pdfweg.freigeben(pfade, conn, pdf_doc)
    auswertung_ablegen(pfade, kunde.kunden_id)
    assert pdfweg.freigabe_zurueckziehen(pfade, conn, pdf_doc) is True


def test_nicht_freigegeben_fehler(mit_vorlagen, conn, tmp_path):
    pfade = mit_vorlagen
    doc, _ = tabellen_bericht(pfade, conn)
    with pytest.raises(ValueError):
        v.freigabe_zurueckziehen(pfade, conn, doc)
    pdf_doc, _ = pdf_bericht(pfade, conn, tmp_path)
    with pytest.raises(ValueError):
        pdfweg.freigabe_zurueckziehen(pfade, conn, pdf_doc)


def test_route_zurueckziehen(mit_vorlagen, conn, tmp_path):
    pfade = mit_vorlagen
    doc, k = tabellen_bericht(pfade, conn)
    ziel = v.freigeben(pfade, conn, doc)
    auswertung_ablegen(pfade, k.kunden_id)
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    seite = client.get(f"/dokumente/{doc}")
    assert "freigabe-zurueckziehen" in seite.text
    r = client.post(f"/dokumente/{doc}/freigabe-zurueckziehen")
    assert r.status_code == 200
    assert "Claude hat diesen Bericht evtl. schon gesehen" in r.text
    assert not ziel.exists() and db.dokument_laden(conn, doc).status == "bereit"
    r = client.post(f"/dokumente/{doc}/freigabe-zurueckziehen")  # not released any more
    assert r.status_code == 200 and "nicht freigegeben" in r.text
    # PDF way: the route picks the way by the document
    pdf_doc, kunde = pdf_bericht(pfade, conn, tmp_path)
    pdf_ziel = pdfweg.freigeben(pfade, conn, pdf_doc)
    assert "freigabe-zurueckziehen" in client.get(f"/dokumente/{pdf_doc}/pdf").text
    r = client.post(f"/dokumente/{pdf_doc}/freigabe-zurueckziehen")
    assert r.status_code == 200 and not pdf_ziel.exists()
    assert pdfweg.zustand(pfade, pdf_doc)["ausgabe"] is None


def test_route_waehlt_den_genannten_weg(mit_vorlagen, conn):
    """The path comes from the report state (`Stand.wege`); a named path that is not released withdraws nothing."""
    pfade = mit_vorlagen
    doc, _ = tabellen_bericht(pfade, conn)
    ziel = v.freigeben(pfade, conn, doc)
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    seite = client.get(f"/dokumente/{doc}?weg=tabelle").text
    assert 'name="weg" value="tabelle"' in seite
    r = client.post(f"/dokumente/{doc}/freigabe-zurueckziehen", data={"weg": "pdf"})
    assert r.status_code == 200 and "nicht freigegeben" in r.text
    assert ziel.is_file() and db.dokument_laden(conn, doc).status == "freigegeben"
    r = client.post(f"/dokumente/{doc}/freigabe-zurueckziehen", data={"weg": "tabelle"})
    assert r.status_code == 200 and "Freigabe zurückgezogen" in r.text
    assert not ziel.exists() and db.dokument_laden(conn, doc).status == "bereit"
