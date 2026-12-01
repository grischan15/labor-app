"""Customer page: one state per report (both paths), risk badge, the one-time message after a release, sample persons
hidden. Synthetic data only."""
import json
import re
from datetime import date

from fastapi.testclient import TestClient

from labor_app import db, kundenkreis
from labor_app.pipeline import pdfweg
from labor_app.web.app import create_app

from conftest import TEST_HOSTS
from test_web import client, hochladen, kunde_anlegen  # noqa: F401  (client is a fixture)

SPALTEN = ["Eingelesen", "Labor", "Probendatum", "Status", "Risiko", "Datei für Claude"]


def _pdf_freigeben(pfade, dok_id: str, kid: str, posten: int = 1) -> str:
    """Synthetic released PDF path state (as pdfweg writes it after the release)."""
    name = f"{kid}_2025-03-14_01.pdf"
    (pfade.dokumente / dok_id / pdfweg.ZUSTAND).write_text(json.dumps({
        "status": "freigegeben", "ausgabe": name, "vorlage": {"name": "Omega (PDF)"},
        "risiko": {"stufe": "hoch", "summe": 5, "posten": [{"art": "x"}] * posten,
                   "eingefroren": "2026-11-18T10:00:00"}}), encoding="utf-8")
    return name


def _kopf(seite: str) -> list[str]:
    kopf = re.search(r"<thead>(.*?)</thead>", seite, re.S)[1]
    return [t for t in re.findall(r"<th>(.*?)</th>", kopf) if t]


def test_tabelle_hat_die_neuen_spalten(client):
    kunde = kunde_anlegen(client)
    hochladen(client, kunde, "labor_a_basis")
    seite = client.get(kunde).text
    assert _kopf(seite) == SPALTEN
    assert "Tabelle: bereit zur Freigabe" in seite


def test_pdf_freigegeben_nie_bitte_anlernen(pfade):
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))  # no table template: lab unknown
    kunde = kunde_anlegen(client)
    kid = kunde.rsplit("/", 1)[1]
    dok_id = hochladen(client, kunde, "labor_a_basis").rsplit("/", 1)[1]
    assert "Labor unbekannt – bitte anlernen" in client.get(kunde).text
    name = _pdf_freigeben(pfade, dok_id, kid)
    seite = client.get(kunde).text
    assert "✓ Als PDF an Claude übergeben am 18.11.2026" in seite
    assert "bitte anlernen" not in seite
    assert "Risiko: hoch · 1 Punkt bestätigt" in seite
    assert name in seite and "Omega (PDF)" in seite
    assert f'href="/dokumente/{dok_id}/pdf"' in seite
    assert 'data-bericht-entfernen="' not in seite  # released: cannot be removed


def test_risiko_strich_ohne_pdf_weg(client):
    kunde = kunde_anlegen(client)
    hochladen(client, kunde, "labor_a_basis")
    seite = client.get(kunde).text
    zeile = re.search(r"<tbody>(.*?)</tbody>", seite, re.S)[1]
    assert "Risiko:" not in zeile and "<td>–</td>" in zeile


def _tabelle_freigeben(client, kunde: str) -> tuple[str, str]:
    doc = hochladen(client, kunde, "labor_a_basis")
    r = client.post(f"{doc}/freigeben", follow_redirects=False)
    assert r.status_code == 303
    return doc.rsplit("/", 1)[1], r.headers["location"]


def test_tabellen_freigabe_springt_zum_kunden_mit_meldung(client):
    kunde = kunde_anlegen(client)
    kid = kunde.rsplit("/", 1)[1]
    dok_id, ort = _tabelle_freigeben(client, kunde)
    assert ort == f"/kunden/{kid}?freigegeben={dok_id}&weg=tabelle"
    seite = client.get(ort).text
    assert (f"Bericht vom 14.03.2025 ist an Claude übergeben. Er liegt im Claude-Ordner von {kid} "
            f"({kid}_2025-03-14_01.md). Nächster Schritt: Öffne in deinem Cowork-Projekt einen neuen Chat und füge den Startprompt ein.") in seite
    meldung = seite[seite.index('id="fertig-meldung"'):]
    assert 'data-kopieren-von="startprompt-text"' in meldung[:2000] and 'id="startprompt-text"' in seite
    assert "history.replaceState" in seite
    assert "✓ Als Tabelle an Claude übergeben am " in seite
    assert "Bericht vom" not in client.get(kunde).text  # reload without the parameter: no message


def test_keine_meldung_bei_fremden_oder_kaputten_parametern(client):
    kunde = kunde_anlegen(client)
    kid = kunde.rsplit("/", 1)[1]
    dok_id, _ = _tabelle_freigeben(client, kunde)
    fremd = kunde_anlegen(client, "Paula", "Probe", "1990-01-02", "w")
    offen = hochladen(client, kunde, "labor_a_basis").rsplit("/", 1)[1]
    for url in (f"{fremd}?freigegeben={dok_id}&weg=tabelle",  # other customer
                f"{kunde}?freigegeben={dok_id}&weg=pdf",  # not released on this path
                f"{kunde}?freigegeben={offen}&weg=tabelle",  # not released at all
                f"{kunde}?freigegeben=kaputt&weg=tabelle",
                f"{kunde}?freigegeben={'f' * 32}&weg=tabelle",
                f"{kunde}?freigegeben={dok_id}&weg=kaputt"):
        r = client.get(url)
        assert r.status_code == 200
        assert 'id="fertig-meldung"' not in r.text and "ist an Claude übergeben" not in r.text
    assert kid in client.get(kunde).text


def test_freigegebene_tabellen_pruefseite_ist_fertig(client):
    kunde = kunde_anlegen(client)
    dok_id, _ = _tabelle_freigeben(client, kunde)
    seite = client.get(f"/dokumente/{dok_id}?weg=tabelle").text
    heute = date.today().strftime("%d.%m.%Y")
    assert f"Freigegeben am {heute} – hier ist nichts mehr zu tun." in seite
    fertig = seite[seite.index('id="fertig-tabelle"'):]
    assert f'href="{kunde}"' in fertig[:1500] and "Zurück zum Kunden" in fertig[:1500]
    assert "Falls etwas falsch war: Freigabe zurückziehen." in fertig[:1500]
    assert "freigabe-zurueckziehen" in fertig[:1500]
    assert "Vorlage bearbeiten (Seiten, Kopf/Fuß, Datum)" not in seite  # editing is hidden
    assert 'id="freigabe"' not in seite  # no second release


def test_muster_ist_kein_kunde(client, pfade):
    kunde_anlegen(client)
    conn = db.verbinden(pfade.db)
    try:
        m = kundenkreis.muster_anlegen(conn, "Max", "Beispiel", date(1970, 1, 1))
    finally:
        conn.close()
    mid = m.kunden_id
    assert client.get(f"/kunden/{mid}").status_code == 404
    r = client.post(f"/kunden/{mid}/dokumente", files={"datei": ("x.pdf", b"%PDF-1.4", "application/pdf")})
    assert r.status_code == 404
    assert client.post(f"/kunden/{mid}/ordner/claude").status_code == 404
    assert not (pfade.claude_arbeit / mid).exists()
    start = client.get("/").text
    assert mid not in start and "Beispiel" not in start


def test_tabelle_erklaert_die_zwei_links(pfade):
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    kunde = kunde_anlegen(client)
    hochladen(client, kunde, "labor_a_basis")
    seite = client.get(kunde).text
    hilfe = seite.split('class="tabellen-hilfe"')[1].split("</div>")[0]
    assert "Eingelesen (Datum)</strong> öffnet die <strong>Berichtsseite" in hilfe
    assert "<strong>Status</strong> springt zum <strong>Ergebnis" in hilfe
    assert 'title="Berichtsseite öffnen: am Bericht arbeiten"' in seite
