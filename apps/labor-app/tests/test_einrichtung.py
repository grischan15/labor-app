from pathlib import Path

from fastapi.testclient import TestClient

from labor_app import einstellungen as einst
from labor_app.einstellungen import Einstellungen
from labor_app.web.app import create_app
from labor_app.web.einrichtung import create_einrichtung_app

from conftest import TEST_HOSTS


def _app(tmp_path, waehler=None, vorher=None):
    aufrufe = []
    datei = tmp_path / "einst" / "einstellungen.json"
    app = create_einrichtung_app(datei, waehler or (lambda titel, start: None), lambda: aufrufe.append(1),
                                 vorher=vorher, erlaubte_hosts=TEST_HOSTS)
    return TestClient(app), datei, aufrufe


def _form(archiv: Path, labordaten: Path, **extra) -> dict:
    return {"kundenarchiv": str(archiv), "labordaten": str(labordaten), "muster": "00_Muster_Kunde",
            "labor_eingang": "20_Anamnese_Labor", "protokolle": "30_Protokolle", "verknuepfung": "40_Claude",
            "autostart": "on", **extra}


def test_einrichtung_zeigt_vorschlag_neben_archiv(tmp_path):
    archiv = tmp_path / "Kunden"
    archiv.mkdir()
    client, _, _ = _app(tmp_path)
    r = client.get("/", params={"kundenarchiv": str(archiv)})
    assert r.status_code == 200
    assert "05_LABOR" in r.text
    assert "Was du tust" in r.text and "Warum" in r.text


def test_einrichtung_lehnt_labordaten_im_archiv_ab(tmp_path):
    archiv = tmp_path / "Kunden"
    archiv.mkdir()
    ziel = archiv / "Labor"
    client, datei, aufrufe = _app(tmp_path)
    r = client.post("/", data=_form(archiv, ziel))
    assert r.status_code == 200
    assert "nicht im Kundenarchiv" in r.text
    assert not datei.exists()
    assert not ziel.exists()
    assert aufrufe == []


def test_einrichtung_speichert_und_ruft_fertig(tmp_path):
    archiv = tmp_path / "Kunden"
    archiv.mkdir()
    ziel = tmp_path / "05_LABOR"
    client, datei, aufrufe = _app(tmp_path)
    r = client.post("/", data=_form(archiv, ziel))
    assert r.status_code == 200
    assert aufrufe == [1]
    e = einst.laden(datei)
    assert e is not None and e.kundenarchiv == archiv and e.labordaten == ziel and e.autostart is True


def test_zwei_haken_vorausgewaehlt(tmp_path):
    client, _, _ = _app(tmp_path)
    html = client.get("/").text
    assert 'name="desktop" value="on" checked' in html
    assert 'name="autostart" value="on" checked' in html
    assert "Verknüpfung auf dem Desktop" in html and "Mit Windows starten" in html


def test_desktop_wird_gespeichert(tmp_path):
    archiv = tmp_path / "Kunden"
    archiv.mkdir()
    client, datei, _ = _app(tmp_path)
    client.post("/", data=_form(archiv, tmp_path / "05_LABOR", desktop="on"))
    assert einst.laden(datei).desktop is True
    client.post("/", data=_form(archiv, tmp_path / "05_LABOR"))
    assert einst.laden(datei).desktop is False


def test_einrichtung_legt_labordaten_an(tmp_path):
    archiv = tmp_path / "Kunden"
    archiv.mkdir()
    ziel = tmp_path / "tief" / "05_LABOR"
    client, _, _ = _app(tmp_path)
    client.post("/", data=_form(archiv, ziel))
    assert ziel.is_dir()


def test_einrichtung_beenden_ruft_callback(tmp_path):
    aufrufe = []
    app = create_einrichtung_app(tmp_path / "e.json", lambda t, s: None, lambda: None,
                                 erlaubte_hosts=TEST_HOSTS, beenden=lambda: aufrufe.append(1))
    assert TestClient(app).post("/beenden").status_code == 200
    assert aufrufe == [1]


def test_neustartseite_gibt_nach_60_sekunden_auf(tmp_path):
    archiv = tmp_path / "Kunden"
    archiv.mkdir()
    client, _, _ = _app(tmp_path)
    r = client.post("/", data=_form(archiv, tmp_path / "05_LABOR"))
    assert "60000" in r.text and "Bitte die App von Hand neu starten" in r.text


def test_ordner_waehlen_api_nutzt_injizierten_waehler(tmp_path):
    gesehen = []

    def waehler(titel, start):
        gesehen.append((titel, start))
        return tmp_path / "gewaehlt"

    client, _, _ = _app(tmp_path, waehler)
    r = client.post("/api/ordner-waehlen", json={"titel": "Test", "start": None})
    assert r.json() == {"pfad": str(tmp_path / "gewaehlt")}
    assert gesehen == [("Test", None)]
    leer = TestClient(create_einrichtung_app(tmp_path / "x.json", lambda t, s: None, lambda: None,
                                             erlaubte_hosts=TEST_HOSTS))
    assert leer.post("/api/ordner-waehlen", json={"titel": "T", "start": "C:/x"}).json() == {"pfad": None}


def test_einrichtung_prueft_origin(tmp_path):
    client, datei, _ = _app(tmp_path)
    r = client.post("/api/ordner-waehlen", json={"titel": "T"}, headers={"Origin": "http://boese.example"})
    assert r.status_code == 403


def _haupt(tmp_path, pfade, monkeypatch, **kw):
    datei = tmp_path / "einst" / "einstellungen.json"
    monkeypatch.setenv("LABOR_EINSTELLUNGEN", str(datei))
    archiv = tmp_path / "Kunden"
    archiv.mkdir(exist_ok=True)
    e = Einstellungen(kundenarchiv=archiv, labordaten=tmp_path / "05_LABOR")
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=e, **kw)), datei, archiv


def test_einstellungen_seite_speichert_und_startet_neu(tmp_path, pfade, monkeypatch):
    aufrufe = []
    client, datei, archiv = _haupt(tmp_path, pfade, monkeypatch, neustart=lambda: aufrufe.append(1))
    seite = client.get("/einstellungen")
    assert seite.status_code == 200 and str(archiv) in seite.text
    r = client.post("/einstellungen", data=_form(archiv, tmp_path / "anderswo", protokolle="35_Berichte",
                                                 autostart=""))
    assert r.status_code == 200
    assert aufrufe == [1]
    e = einst.laden(datei)
    assert e.protokolle == "35_Berichte" and e.autostart is False
    assert e.labordaten == tmp_path / "05_LABOR"  # unchanged: the database stays where it is


def test_beenden_ruft_callback(tmp_path, pfade, monkeypatch):
    aufrufe = []
    client, _, _ = _haupt(tmp_path, pfade, monkeypatch, beenden=lambda: aufrufe.append(1))
    assert client.post("/beenden").status_code == 200
    assert aufrufe == [1]
    assert "App beenden" in client.get("/").text


def test_standardvorlagen_beim_start_eingespielt(tmp_path, pfade, monkeypatch):
    quelle = tmp_path / "paket" / "standardvorlagen"
    (quelle / "vorlagen").mkdir(parents=True)
    (quelle / "vorlagen" / "lab.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr("labor_app.standardvorlagen.quelle_im_paket", lambda: quelle)
    create_app(pfade, erlaubte_hosts=TEST_HOSTS)
    assert (pfade.vorlagen / "lab.json").is_file()
