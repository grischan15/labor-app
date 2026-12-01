import socket
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from labor_app import __main__ as start
from labor_app.__main__ import port_frei
from labor_app.config import HOST, PORT, Pfade, cloud_warnung
from labor_app.web.app import create_app

from conftest import TEST_HOSTS


def test_port_konstanten():
    assert HOST == "127.0.0.1"
    assert PORT == 5188


def test_port_frei_erkennt_belegten_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        belegt = s.getsockname()[1]
        assert port_frei("127.0.0.1", belegt) is False


def test_zweiter_start_oeffnet_nur_browser(monkeypatch):
    geoeffnet = []
    monkeypatch.setattr(sys, "argv", ["labor-app"])
    monkeypatch.setattr(start, "port_frei", lambda host, port: False)
    monkeypatch.setattr(start, "app_laeuft", lambda: True)
    monkeypatch.setattr(start.webbrowser, "open", lambda url: geoeffnet.append(url))
    with pytest.raises(SystemExit) as ende:
        start.main()
    assert ende.value.code == 0
    assert geoeffnet == [f"http://{HOST}:{PORT}/"]


def test_pfade_anlegen(pfade):
    for p in (pfade.tresor, pfade.vorlagen, pfade.dokumente, pfade.claude_arbeit, pfade.fertig):
        assert p.is_dir()
    assert pfade.db == pfade.tresor / "labor.db"


def test_produktion_erlaubt_nur_lokale_hosts(pfade):
    client = TestClient(create_app(pfade))
    assert client.get("/gesund").status_code == 400  # Host "testserver" is not allowed outside tests
    assert client.get("/gesund", headers={"Host": "127.0.0.1:5188"}).status_code == 200
    assert client.get("/gesund", headers={"Host": "localhost:5188"}).status_code == 200


def test_app_antwortet(pfade):
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    r = client.get("/gesund")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


@pytest.mark.parametrize("pfad", ["C:/Users/x/OneDrive - Firma/labor/_tresor", "C:/Users/x/onedrive/_tresor",
                                  "G:/Google Drive/_tresor", "C:/GoogleDrive/_tresor", "D:/DROPBOX/labor/_tresor"])
def test_cloud_warnung_erkennt_sync_ordner(pfad):
    assert "Cloud" in cloud_warnung(Path(pfad))


def test_cloud_warnung_lokaler_ordner():
    assert cloud_warnung(Path("C:/Labor/_tresor")) is None


def test_cloud_tresor_warnt_beim_start(tmp_path, capsys):
    basis = tmp_path / "OneDrive - Test"
    pfade = Pfade(tresor=basis / "_tresor", claude_arbeit=basis / "Claude_Arbeit", fertig=basis / "Fertig")
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    assert "Cloud" in capsys.readouterr().err
    assert 'class="hinweis fehler warnung-cloud"' in client.get("/").text


def test_lokaler_tresor_ohne_warnung(pfade, capsys):
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    assert capsys.readouterr().err == ""
    assert "warnung-cloud" not in client.get("/").text
