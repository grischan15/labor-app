"""Remove a report (e.g. read in at the wrong customer): vault folder, originals copy and row go, the inbox PDF stays
and is offered again. Synthetic data only."""
import json
import shutil
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from labor_app import db, dokument_entfernen, waechter
from labor_app.einstellungen import Einstellungen
from labor_app.kunden import originale_ordner, originale_spiegeln
from labor_app.pipeline import pdfweg
from labor_app.web.app import create_app

from conftest import HEUTE, SYNTH_DIR, TEST_HOSTS

PDF = SYNTH_DIR / "labor_a_basis.pdf"


@pytest.fixture
def einst(tmp_path):
    archiv = tmp_path / "Kunden"
    archiv.mkdir()
    return Einstellungen(kundenarchiv=archiv, labordaten=tmp_path / "LABOR")


@pytest.fixture
def umgebung(pfade, einst):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    app = create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=einst)
    conn = db.verbinden(pfade.db)
    k = db.kunde_anlegen(conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    eingang = einst.kundenarchiv / "Musterfrau_Erika" / einst.labor_eingang
    eingang.mkdir(parents=True)
    db.kundenordner_setzen(conn, k.kunden_id, "Musterfrau_Erika")
    yield TestClient(app), app, conn, db.kunde_laden(conn, k.kunden_id), eingang
    conn.close()


def _tresor_dateien(pfade) -> set[str]:
    return {p.relative_to(pfade.tresor).as_posix() for p in pfade.tresor.rglob("*")
            if p.is_file() and not p.name.startswith("labor.db")}


def _hochladen(client, kid) -> str:
    r = client.post(f"/kunden/{kid}/dokumente", files={"datei": ("bericht.pdf", PDF.read_bytes(), "application/pdf")},
                    follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"].split("?")[0].rsplit("/", 1)[1]


def test_entfernen_raeumt_tresor_und_db(umgebung, pfade):
    client, app, conn, k, _ = umgebung
    vorher = _tresor_dateien(pfade)
    dok_id = _hochladen(client, k.kunden_id)
    originale_spiegeln(pfade, conn, k)
    (pfade.dokumente / dok_id / pdfweg.ZUSTAND).write_text(json.dumps({"status": "pruefen"}), encoding="utf-8")
    app.state.assistent_zuletzt[dok_id] = {"name": "x"}
    app.state.grafik_cache[(dok_id, "h", 1)] = b"png"
    assert len(list(originale_ordner(pfade, k).glob("*.pdf"))) == 1
    assert _tresor_dateien(pfade) != vorher

    r = client.post(f"/dokumente/{dok_id}/entfernen", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/kunden/{k.kunden_id}?meldung=")
    assert db.dokument_laden(conn, dok_id) is None
    assert not (pfade.dokumente / dok_id).exists()
    assert list(pfade.dokumente.iterdir()) == []  # nothing moved aside either
    assert list(originale_ordner(pfade, k).iterdir()) == []
    assert _tresor_dateien(pfade) == vorher  # the file count is back to before the import
    assert dok_id not in app.state.assistent_zuletzt and not app.state.grafik_cache
    seite = client.get(r.headers["location"]).text
    assert "Bericht entfernt." in seite and "Lies ihn jetzt beim richtigen Kunden ein." in seite
    assert "Noch keine Berichte." in seite


def test_freigegebener_bericht_wird_abgelehnt(umgebung, pfade):
    client, _, conn, k, _ = umgebung
    dok_id = _hochladen(client, k.kunden_id)
    assert client.post(f"/dokumente/{dok_id}/freigeben").status_code == 200
    assert db.dokument_laden(conn, dok_id).status == "freigegeben"
    assert 'data-bericht-entfernen="' not in client.get(f"/kunden/{k.kunden_id}").text
    seite = client.get(f"/dokumente/{dok_id}").text
    assert f'data-bericht-entfernen="{dok_id}"' not in seite and "Zieh zuerst die Freigabe zurück" in seite
    r = client.post(f"/dokumente/{dok_id}/entfernen", follow_redirects=False)
    assert r.status_code == 409 and "Zieh zuerst die Freigabe zurück" in r.text
    assert db.dokument_laden(conn, dok_id) is not None and (pfade.dokumente / dok_id / "original.pdf").is_file()


def test_als_pdf_freigegebener_bericht_wird_abgelehnt(umgebung, pfade):
    client, _, conn, k, _ = umgebung
    dok_id = _hochladen(client, k.kunden_id)
    (pfade.dokumente / dok_id / pdfweg.ZUSTAND).write_text(
        json.dumps({"status": "freigegeben", "ausgabe": f"{k.kunden_id}_x.pdf"}), encoding="utf-8")
    r = client.post(f"/dokumente/{dok_id}/entfernen", follow_redirects=False)
    assert r.status_code == 409 and "Zieh zuerst die Freigabe zurück" in r.text
    assert db.dokument_laden(conn, dok_id) is not None and (pfade.dokumente / dok_id).is_dir()


def test_unlesbarer_pdf_zustand_sperrt(umgebung, pfade):
    client, _, conn, k, _ = umgebung
    dok_id = _hochladen(client, k.kunden_id)
    (pfade.dokumente / dok_id / pdfweg.ZUSTAND).write_text("{kaputt", encoding="utf-8")
    with pytest.raises(dokument_entfernen.EntfernenGesperrt):
        dokument_entfernen.entfernen(pfade, conn, dok_id)
    assert db.dokument_laden(conn, dok_id) is not None


def test_fremder_origin_wird_abgelehnt(umgebung, pfade):
    client, _, conn, k, _ = umgebung
    dok_id = _hochladen(client, k.kunden_id)
    r = client.post(f"/dokumente/{dok_id}/entfernen", headers={"Origin": "https://boese.example"},
                    follow_redirects=False)
    assert r.status_code == 403
    assert db.dokument_laden(conn, dok_id) is not None and (pfade.dokumente / dok_id).is_dir()
    r = client.post(f"/dokumente/{dok_id}/entfernen", headers={"Origin": "http://127.0.0.1:5188"},
                    follow_redirects=False)
    assert r.status_code == 303 and db.dokument_laden(conn, dok_id) is None


def test_unbekannter_bericht_404(umgebung):
    client = umgebung[0]
    assert client.post(f"/dokumente/{'f' * 32}/entfernen").status_code == 404
    assert client.post("/dokumente/kaputt/entfernen").status_code == 404


def test_eingang_bietet_pdf_wieder_an(umgebung, einst):
    client, _, conn, k, eingang = umgebung
    pdf = eingang / "bericht.pdf"
    pdf.write_bytes(PDF.read_bytes())
    vorher = (pdf.read_bytes(), pdf.stat().st_mtime_ns)
    r = client.post(f"/kunden/{k.kunden_id}/eingang", data={"datei": "bericht.pdf", "aktion": "importieren"},
                    follow_redirects=False)
    assert r.status_code == 303
    dok_id = r.headers["location"].rsplit("/", 1)[1]
    assert waechter.neue_berichte(conn, einst, [k]) == []
    assert client.post(f"/dokumente/{dok_id}/entfernen", follow_redirects=False).status_code == 303
    neu = waechter.neue_berichte(conn, einst, [k])
    assert [n.datei.name for n in neu] == ["bericht.pdf"]
    assert (pdf.read_bytes(), pdf.stat().st_mtime_ns) == vorher  # the inbox PDF is never touched
    assert "bericht.pdf" in client.get(f"/kunden/{k.kunden_id}").text


def test_kopie_eines_anderen_berichts_bleibt(umgebung, pfade):
    client, _, conn, k, _ = umgebung
    erster = _hochladen(client, k.kunden_id)
    zweiter = _hochladen(client, k.kunden_id)  # same PDF twice: two reports, two copies
    originale_spiegeln(pfade, conn, k)
    assert len(list(originale_ordner(pfade, k).glob("*.pdf"))) == 2
    assert client.post(f"/dokumente/{erster}/entfernen", follow_redirects=False).status_code == 303
    rest = list(originale_ordner(pfade, k).glob("*.pdf"))
    assert [p.name.endswith(f"_{zweiter[:6]}.pdf") for p in rest] == [True]
    assert (pfade.dokumente / zweiter / "original.pdf").is_file() and db.dokument_laden(conn, zweiter) is not None


def test_offene_datei_aendert_nichts(umgebung, pfade, monkeypatch):
    client, _, conn, k, _ = umgebung
    dok_id = _hochladen(client, k.kunden_id)

    def gesperrt(self, ziel):
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "rename", gesperrt)
    r = client.post(f"/dokumente/{dok_id}/entfernen", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/dokumente/{dok_id}?fehler=")
    assert db.dokument_laden(conn, dok_id) is not None and (pfade.dokumente / dok_id / "original.pdf").is_file()


def test_knopf_und_fenster_auf_beiden_seiten(umgebung):
    client, _, _, k, _ = umgebung
    dok_id = _hochladen(client, k.kunden_id)
    for url in (f"/kunden/{k.kunden_id}", f"/dokumente/{dok_id}"):
        seite = client.get(url).text
        assert f'data-bericht-entfernen="{dok_id}"' in seite
        assert '<dialog id="bericht-entfernen"' in seite and f"Bericht bei {k.kunden_id} entfernen?" in seite
        assert "Was passiert:" in seite and "Warum:" in seite and "Eine PDF-Datei, die du selbst in den Kundenordner gelegt hast, bleibt" in seite
        assert "beim falschen Kunden eingelesen" in seite


def test_db_entfernt_zeile_und_ignorier_marke(pfade):
    conn = db.verbinden(pfade.db)
    try:
        a = db.kunde_anlegen(conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
        db.dokument_anlegen(conn, "a" * 32, a.kunden_id, "unbekannt")
        db.datei_hash_setzen(conn, "a" * 32, "h1")
        db.ignoriert_merken(conn, "h1", a.kunden_id)
        assert db.dokument_entfernen(conn, "a" * 32) is True
        assert db.dokument_laden(conn, "a" * 32) is None and not db.ist_ignoriert(conn, "h1")
        assert db.dokument_entfernen(conn, "a" * 32) is False
    finally:
        conn.close()
