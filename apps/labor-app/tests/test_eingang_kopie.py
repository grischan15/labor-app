"""A report dragged into the browser also lands as a copy in '<customer folder>/20_Anamnese_Labor', so every
original lies in one place; removing the report takes back only that own, unchanged copy. Synthetic data only."""
import shutil
from datetime import date
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from labor_app import db, waechter
from labor_app.einstellungen import Einstellungen
from labor_app.web.app import create_app

from conftest import HEUTE, SYNTH_DIR, TEST_HOSTS

PDF = (SYNTH_DIR / "labor_a_basis.pdf").read_bytes()
ANDERES = next(p for p in sorted(SYNTH_DIR.glob("*.pdf")) if p.name != "labor_a_basis.pdf").read_bytes()


@pytest.fixture
def einst(tmp_path):
    archiv = tmp_path / "Kunden"
    archiv.mkdir()
    return Einstellungen(kundenarchiv=archiv, labordaten=tmp_path / "LABOR")


@pytest.fixture
def umgebung(pfade, einst):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=einst))
    conn = db.verbinden(pfade.db)
    k = db.kunde_anlegen(conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    eingang = einst.kundenarchiv / "Musterfrau_Erika" / einst.labor_eingang
    eingang.mkdir(parents=True)
    db.kundenordner_setzen(conn, k.kunden_id, "Musterfrau_Erika")
    yield client, conn, db.kunde_laden(conn, k.kunden_id), eingang
    conn.close()


def _hochladen(client, kid, name="Musterfrau_Labor.pdf", inhalt=PDF):
    r = client.post(f"/kunden/{kid}/dokumente", files={"datei": (name, inhalt, "application/pdf")},
                    follow_redirects=False)
    assert r.status_code == 303
    ort = r.headers["location"]
    return ort.split("?")[0].rsplit("/", 1)[1], unquote(ort)


def _pdfs(ordner):
    return sorted(p.relative_to(ordner).as_posix() for p in ordner.rglob("*.pdf"))


def test_hochladen_legt_kopie_in_den_eingang(umgebung):
    client, _, k, eingang = umgebung
    _, ort = _hochladen(client, k.kunden_id)
    assert _pdfs(eingang) == ["Musterfrau_Labor.pdf"]
    assert (eingang / "Musterfrau_Labor.pdf").read_bytes() == PDF
    assert "Eine Kopie liegt jetzt auch im Kundenordner unter 20_Anamnese_Labor" in ort
    assert "Musterfrau" not in ort  # the file name never travels in the URL
    seite = client.get(f"/kunden/{k.kunden_id}").text
    assert 'id="neue-berichte"' not in seite  # the copy is not offered as new: same content, already read in
    assert 'id="eingang-bekannt"' in seite and "Schon eingelesen am" in seite


def test_meldung_auf_der_berichtsseite(umgebung):
    client, _, k, _ = umgebung
    r = client.post(f"/kunden/{k.kunden_id}/dokumente", files={"datei": ("b.pdf", PDF, "application/pdf")})
    assert "Eine Kopie liegt jetzt auch im Kundenordner" in r.text


def test_gleicher_name_wird_nie_ueberschrieben(umgebung):
    client, _, k, eingang = umgebung
    (eingang / "bericht.pdf").write_bytes(ANDERES)
    _hochladen(client, k.kunden_id, "bericht.pdf")
    assert _pdfs(eingang) == ["bericht (2).pdf", "bericht.pdf"]
    assert (eingang / "bericht.pdf").read_bytes() == ANDERES
    assert (eingang / "bericht (2).pdf").read_bytes() == PDF


def test_gleicher_inhalt_schon_da_keine_zweite_kopie(umgebung):
    client, _, k, eingang = umgebung
    (eingang / "2025").mkdir()
    (eingang / "2025" / "alt.pdf").write_bytes(PDF)
    _, ort = _hochladen(client, k.kunden_id, "neu.pdf")
    assert _pdfs(eingang) == ["2025/alt.pdf"]
    assert "lag schon im Kundenordner" in ort


def test_ohne_kundenordner_nichts_im_archiv(pfade, einst):
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=einst))
    conn = db.verbinden(pfade.db)
    k = db.kunde_anlegen(conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    conn.close()
    _, ort = _hochladen(client, k.kunden_id)
    assert list(einst.kundenarchiv.iterdir()) == []
    assert "noch keinen Kundenordner" in ort


def test_fehlender_eingang_wird_nicht_angelegt(umgebung):
    client, _, k, eingang = umgebung
    eingang.rmdir()
    _, ort = _hochladen(client, k.kunden_id)
    assert not eingang.exists()
    assert "fehlt der Ordner 20_Anamnese_Labor" in ort


@pytest.mark.parametrize("name, erwartet", [
    ("../../boese.pdf", "boese.pdf"), ("..\\..\\boese.pdf", "boese.pdf"), ("a:b?c.PDF", "abc.pdf"),
    ("ohne_endung", "ohne_endung.pdf"), (" . ", "Laborbericht.pdf")])
def test_dateiname_bleibt_im_eingang(umgebung, name, erwartet):
    client, _, k, eingang = umgebung
    _hochladen(client, k.kunden_id, name)
    assert _pdfs(eingang.parent.parent) == [f"Musterfrau_Erika/20_Anamnese_Labor/{erwartet}"]


def test_schreibfehler_bericht_bleibt_eingelesen(umgebung, monkeypatch):
    client, conn, k, eingang = umgebung

    def kaputt(*a, **kw):
        raise OSError("voll")
    monkeypatch.setattr(waechter, "kopie_in_eingang", kaputt)
    dok_id, ort = _hochladen(client, k.kunden_id)
    assert db.dokument_laden(conn, dok_id) is not None
    assert "ist nicht gelungen" in ort and "fehler=" in ort


def test_entfernen_nimmt_nur_die_eigene_kopie_mit(umgebung):
    client, conn, k, eingang = umgebung
    (eingang / "eigenes.pdf").write_bytes(ANDERES)
    dok_id, _ = _hochladen(client, k.kunden_id, "falscher_kunde.pdf")
    assert (eingang / "falscher_kunde.pdf").is_file()
    r = client.post(f"/dokumente/{dok_id}/entfernen", follow_redirects=False)
    assert r.status_code == 303 and "ist auch weg" in unquote(r.headers["location"])
    assert _pdfs(eingang) == ["eigenes.pdf"]  # the user's own PDF stays


def test_entfernen_laesst_veraenderte_kopie_liegen(umgebung):
    client, conn, k, eingang = umgebung
    dok_id, _ = _hochladen(client, k.kunden_id, "b.pdf")
    (eingang / "b.pdf").write_bytes(ANDERES)  # replaced by the user meanwhile: no longer the app's copy
    r = client.post(f"/dokumente/{dok_id}/entfernen", follow_redirects=False)
    assert r.status_code == 303 and "ist auch weg" not in unquote(r.headers["location"])
    assert (eingang / "b.pdf").read_bytes() == ANDERES


def test_entfernen_nach_einlesen_aus_dem_eingang_laesst_pdf_liegen(umgebung):
    client, conn, k, eingang = umgebung
    (eingang / "b.pdf").write_bytes(PDF)
    r = client.post(f"/kunden/{k.kunden_id}/eingang", data={"datei": "b.pdf", "aktion": "importieren"},
                    follow_redirects=False)
    dok_id = r.headers["location"].split("?")[0].rsplit("/", 1)[1]
    client.post(f"/dokumente/{dok_id}/entfernen")
    assert (eingang / "b.pdf").read_bytes() == PDF
    assert "b.pdf" in client.get(f"/kunden/{k.kunden_id}").text  # offered again


def test_wieder_anbieten_nur_fuer_ignorierte(umgebung):
    client, _, k, eingang = umgebung
    (eingang / "b.pdf").write_bytes(PDF)
    r = client.post(f"/kunden/{k.kunden_id}/eingang", data={"datei": "b.pdf", "aktion": "wieder_anbieten"},
                    follow_redirects=False)
    assert r.status_code == 400


def test_sicherer_name_randfaelle():
    assert waechter._sicherer_name("") == "Laborbericht.pdf"
    assert waechter._sicherer_name(r"C:\Users\x\b.pdf") == "b.pdf"
    assert waechter._sicherer_name("x" * 400 + ".pdf") == "x" * 150 + ".pdf"
