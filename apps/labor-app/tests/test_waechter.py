from datetime import date

import pytest
from fastapi.testclient import TestClient

from labor_app import db, waechter
from labor_app.einstellungen import Einstellungen
from labor_app.web.app import create_app

from conftest import HEUTE, SYNTH_DIR, TEST_HOSTS

PDF = b"%PDF-1.4 synthetic"


@pytest.fixture
def conn(tmp_path):
    c = db.verbinden(tmp_path / "t.db")
    yield c
    c.close()


@pytest.fixture
def einst(tmp_path):
    archiv = tmp_path / "Kunden"
    archiv.mkdir()
    return Einstellungen(kundenarchiv=archiv, labordaten=tmp_path / "LABOR")


def _kunde_mit_ordner(conn, einst, name="Muster_Erika"):
    k = db.kunde_anlegen(conn, "Erika", "Muster", date(1981, 8, 12), "w", HEUTE)
    eingang = einst.kundenarchiv / name / einst.labor_eingang
    eingang.mkdir(parents=True)
    db.kundenordner_setzen(conn, k.kunden_id, name)
    return db.kunde_laden(conn, k.kunden_id), eingang


def test_neues_pdf_gefunden(conn, einst):
    k, eingang = _kunde_mit_ordner(conn, einst)
    (eingang / "bericht.pdf").write_bytes(PDF)
    gefunden = waechter.neue_berichte(conn, einst, [k])
    assert [(n.kunden_id, n.datei.name) for n in gefunden] == [(k.kunden_id, "bericht.pdf")]
    assert gefunden[0].hash == waechter.hash_von(eingang / "bericht.pdf")


def test_importiertes_pdf_nicht_mehr_gelistet(conn, einst):
    k, eingang = _kunde_mit_ordner(conn, einst)
    pdf = eingang / "bericht.pdf"
    pdf.write_bytes(PDF)
    db.dokument_anlegen(conn, "d1", k.kunden_id, "unbekannt")
    db.datei_hash_setzen(conn, "d1", waechter.hash_von(pdf))
    assert waechter.neue_berichte(conn, einst, [k]) == []


def test_ignoriertes_pdf_nicht_gelistet(conn, einst):
    k, eingang = _kunde_mit_ordner(conn, einst)
    pdf = eingang / "bericht.pdf"
    pdf.write_bytes(PDF)
    db.ignoriert_merken(conn, waechter.hash_von(pdf), k.kunden_id)
    assert waechter.neue_berichte(conn, einst, [k]) == []


def test_nur_eigener_eingang(conn, einst):
    k, eingang = _kunde_mit_ordner(conn, einst)
    (eingang / "notiz.txt").write_bytes(PDF)
    (eingang / "ordner.pdf").mkdir()
    (einst.kundenarchiv / "Muster_Erika" / "anderes.pdf").write_bytes(PDF)
    ohne_ordner = db.kunde_anlegen(conn, "Max", "Mann", date(1970, 1, 1), "m", HEUTE)
    assert waechter.neue_berichte(conn, einst, [k, ohne_ordner]) == []


def test_unterordner_werden_gefunden(conn, einst):
    k, eingang = _kunde_mit_ordner(conn, einst)
    (eingang / "a" / "b").mkdir(parents=True)
    (eingang / "a" / "b" / "tief.pdf").write_bytes(PDF + b" 1")
    (eingang / "oben.pdf").write_bytes(PDF + b" 2")
    gefunden = waechter.neue_berichte(conn, einst, [k])
    assert [n.relativ for n in gefunden] == ["a/b/tief.pdf", "oben.pdf"]


def test_unterstrich_ordner_uebersprungen(conn, einst):
    k, eingang = _kunde_mit_ordner(conn, einst)
    (eingang / "_erledigt" / "x").mkdir(parents=True)
    (eingang / "_erledigt" / "x" / "alt.pdf").write_bytes(PDF)
    (eingang / "neu").mkdir()
    (eingang / "neu" / "ok.pdf").write_bytes(PDF + b" 3")
    assert [n.relativ for n in waechter.neue_berichte(conn, einst, [k])] == ["neu/ok.pdf"]


def test_eingang_fehlt_meldet_kunden(conn, einst):
    k, eingang = _kunde_mit_ordner(conn, einst)
    k2 = db.kunde_anlegen(conn, "Max", "Mann", date(1970, 1, 1), "m", HEUTE)
    (einst.kundenarchiv / "Mann_Max").mkdir()
    db.kundenordner_setzen(conn, k2.kunden_id, "Mann_Max")
    k2 = db.kunde_laden(conn, k2.kunden_id)
    k3 = db.kunde_anlegen(conn, "Anna", "Ohne", date(1990, 1, 1), "w", HEUTE)
    assert waechter.eingang_fehlt(einst, [k, k2, k3]) == [k2.kunden_id]


def test_hashes_nachtragen(conn, tmp_path, pfade):
    k = db.kunde_anlegen(conn, "Erika", "Muster", date(1981, 8, 12), "w", HEUTE)
    db.dokument_anlegen(conn, "d" * 32, k.kunden_id, "unbekannt")
    ordner = pfade.dokumente / ("d" * 32)
    ordner.mkdir(parents=True)
    (ordner / "original.pdf").write_bytes(PDF)
    db.dokument_anlegen(conn, "e" * 32, k.kunden_id, "unbekannt")  # no original on disk: stays empty
    assert waechter.hashes_nachtragen(pfade, conn) == 1
    assert db.dokument_laden(conn, "d" * 32).datei_hash == waechter.hash_von(ordner / "original.pdf")
    assert db.dokument_laden(conn, "e" * 32).datei_hash is None
    assert waechter.hashes_nachtragen(pfade, conn) == 0


def test_hash_wird_gemerkt_und_bei_aenderung_neu_berechnet(conn, einst, monkeypatch):
    k, eingang = _kunde_mit_ordner(conn, einst)
    pdf = eingang / "bericht.pdf"
    pdf.write_bytes(PDF)
    waechter._HASH_CACHE.clear()
    aufrufe = []
    echt = waechter.hash_von
    monkeypatch.setattr(waechter, "hash_von", lambda d: aufrufe.append(d) or echt(d))
    waechter.neue_berichte(conn, einst, [k])
    waechter.neue_berichte(conn, einst, [k])
    assert len(aufrufe) == 1
    pdf.write_bytes(PDF + b" geaendert")
    (neu,) = waechter.neue_berichte(conn, einst, [k])
    assert len(aufrufe) == 2 and neu.hash == echt(pdf)


def _abschnitt(seite: str, html_id: str) -> str:
    """The HTML from the element with this id to the next '</section>' or end of its block."""
    start = seite.index(f'id="{html_id}"')
    return seite[start:seite.find("</ul>", start)]


@pytest.fixture
def web(pfade, einst):
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=einst))
    conn = db.verbinden(pfade.db)
    try:
        k, eingang = _kunde_mit_ordner(conn, einst)
    finally:
        conn.close()
    return client, k, eingang


def test_route_lehnt_fremden_dateinamen_ab(web):
    client, k, eingang = web
    (eingang.parent / "x.pdf").write_bytes(PDF)
    for name in ("../x.pdf", "x.pdf", "..\\x.pdf"):
        r = client.post(f"/kunden/{k.kunden_id}/eingang", data={"datei": name, "aktion": "ignorieren"},
                        follow_redirects=False)
        assert r.status_code == 400


def test_route_ignorieren_und_anzeige(web):
    client, k, eingang = web
    (eingang / "b.pdf").write_bytes(PDF)
    assert "b.pdf" in client.get(f"/kunden/{k.kunden_id}").text
    assert "b.pdf" in client.get("/").text
    r = client.post(f"/kunden/{k.kunden_id}/eingang", data={"datei": "b.pdf", "aktion": "ignorieren"},
                    follow_redirects=False)
    assert r.status_code == 303
    seite = client.get(f"/kunden/{k.kunden_id}").text
    assert 'id="neue-berichte"' not in seite
    assert "b.pdf" in _abschnitt(seite, "eingang-bekannt") and "Von dir ignoriert" in seite
    r = client.post(f"/kunden/{k.kunden_id}/eingang", data={"datei": "b.pdf", "aktion": "wieder_anbieten"},
                    follow_redirects=False)
    assert r.status_code == 303
    seite = client.get(f"/kunden/{k.kunden_id}").text
    assert "b.pdf" in _abschnitt(seite, "neue-berichte") and 'id="eingang-bekannt"' not in seite


def test_route_importieren(web):
    client, k, eingang = web
    pdf = eingang / "mueller.pdf"
    pdf.write_bytes(next(iter(sorted(SYNTH_DIR.glob("*.pdf")))).read_bytes())
    r = client.post(f"/kunden/{k.kunden_id}/eingang", data={"datei": "mueller.pdf", "aktion": "importieren"},
                    follow_redirects=False)
    assert r.status_code == 303
    seite = client.get(f"/kunden/{k.kunden_id}").text
    assert 'id="neue-berichte"' not in seite
    assert "mueller.pdf" in _abschnitt(seite, "eingang-bekannt") and "Schon eingelesen am" in seite


def test_app_aendert_eingang_nicht(web):
    client, k, eingang = web
    pdf = eingang / "b.pdf"
    pdf.write_bytes(PDF)
    vorher = (sorted(p.name for p in eingang.iterdir()), pdf.stat().st_mtime_ns, pdf.read_bytes())
    client.get("/")
    client.get(f"/kunden/{k.kunden_id}")
    client.post(f"/kunden/{k.kunden_id}/eingang", data={"datei": "b.pdf", "aktion": "ignorieren"})
    assert (sorted(p.name for p in eingang.iterdir()), pdf.stat().st_mtime_ns, pdf.read_bytes()) == vorher
