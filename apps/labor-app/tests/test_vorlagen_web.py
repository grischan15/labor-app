"""Overview page of the learned templates (/vorlagen): what each template does, and where to adjust it."""
import html
import json

from test_web import client, hochladen, kunde_anlegen  # noqa: F401  (fixture re-export)


def text(r) -> str:
    return html.unescape(r.text)


def test_header_verlinkt_vorlagen(client):
    assert 'href="/vorlagen"' in client.get("/").text


def test_liste_zeigt_alle_vorlagen(client):
    seite = text(client.get("/vorlagen"))
    for name, labor in (("Labor B", "Praxislabor Suedhang"), ("Labor D", "Beispiellabor Darmanalytik"),
                        ("Labor E", "Fiktivlabor Ostufer")):
        assert name in seite and labor in seite


def test_details_zeigen_was_die_vorlage_tut(client):
    seite = text(client.get("/vorlagen"))
    # areas with their column meanings in plain words
    assert "Messwerte" in seite and "Einordnung der Ergebnisse" in seite
    assert "Parameter" in seite and "Referenz" in seite
    # recognition text and page header zones of Labor E
    assert "Fiktivlabor Ostufer" in seite
    assert "Seite 1" in seite and "ab Seite 2" in seite


def test_ungueltige_vorlage_wird_angezeigt_statt_verschwiegen(client, pfade):
    (pfade.vorlagen / "kaputt.json").write_text("{nicht json", encoding="utf-8")
    roh = json.loads((pfade.vorlagen / "labor_b.json").read_text(encoding="utf-8"))
    roh["felder"] = []  # no sample date -> invalid
    (pfade.vorlagen / "ohne_datum.json").write_text(json.dumps(roh), encoding="utf-8")
    r = client.get("/vorlagen")
    assert r.status_code == 200
    seite = text(r)
    assert "kaputt.json" in seite and "nicht lesbar" in seite
    assert "ohne_datum.json" in seite and "Probendatum" in seite and "wird nicht benutzt" in seite


def test_dokument_der_vorlage_mit_links_zum_nachjustieren(client):
    dok_url = hochladen(client, kunde_anlegen(client), "labor_b")
    dok_id = dok_url.rsplit("/", 1)[1]
    seite = client.get("/vorlagen").text
    assert f'href="/dokumente/{dok_id}/anlernen"' in seite
    assert f'href="/dokumente/{dok_id}/editor"' in seite


def test_vorlage_ohne_dokument_erklaert_den_weg(client):
    seite = text(client.get("/vorlagen"))
    assert "Lade einen Bericht dieses Labors hoch" in seite


def test_route_kommt_aus_eigenem_router(client):
    from labor_app.web import vorlagen_web
    assert "/vorlagen" in {r.path for r in vorlagen_web.router.routes}
    assert client.get("/vorlagen").status_code == 200  # included in the app


def test_keine_vorlagen(client, pfade):
    for p in pfade.vorlagen.glob("*.json"):
        p.unlink()
    seite = text(client.get("/vorlagen"))
    assert "Noch keine Vorlage angelernt" in seite


# ---------------------------------------------------------------- rename, trash, restore

def _ort(r) -> str:
    import urllib.parse
    return urllib.parse.unquote(r.headers["location"])


def _post(client, pfad, **daten):
    return client.post(pfad, data=daten, follow_redirects=False)


def test_umbenennen_erfolg(client, pfade):
    r = _post(client, "/vorlagen/umbenennen", art="tabelle", alt="Labor B", neu="Labor B neu")
    assert r.status_code == 303 and _ort(r).startswith("/vorlagen?meldung=")
    assert (pfade.vorlagen / "labor_b_neu.json").exists() and not (pfade.vorlagen / "labor_b.json").exists()
    assert "Labor B neu" in text(client.get(_ort(r)))


def test_umbenennen_kollision_ist_meldung_kein_500(client, pfade):
    r = _post(client, "/vorlagen/umbenennen", art="tabelle", alt="Labor B", neu="Labor D")
    assert r.status_code == 303 and _ort(r).startswith("/vorlagen?fehler=")
    assert "gibt es schon" in text(client.get(_ort(r)))
    assert (pfade.vorlagen / "labor_b.json").exists()


def test_umbenennen_unbekannte_art_ist_fehler(client):
    r = _post(client, "/vorlagen/umbenennen", art="quatsch", alt="a", neu="b")
    assert r.status_code == 303 and "fehler=" in r.headers["location"]


def test_loeschen_erfolg_und_papierkorb(client, pfade):
    r = _post(client, "/vorlagen/loeschen", art="tabelle", name="Labor B")
    assert r.status_code == 303 and _ort(r).startswith("/vorlagen?meldung=")
    assert not (pfade.vorlagen / "labor_b.json").exists()
    seite = text(client.get("/vorlagen"))
    assert "Papierkorb" in seite and "Wiederherstellen" in seite
    korb = [p.name for p in (pfade.vorlagen / "_papierkorb").glob("*.json")]
    assert len(korb) == 1 and f'value="{korb[0]}"' in client.get("/vorlagen").text


def test_loeschen_unbekannt_ist_fehler(client):
    r = _post(client, "/vorlagen/loeschen", art="tabelle", name="Gibt es nicht")
    assert r.status_code == 303 and _ort(r).startswith("/vorlagen?fehler=")


def test_loeschen_dialog_nennt_anzahl_berichte(client):
    assert "0 Berichte" in text(client.get("/vorlagen"))
    hochladen(client, kunde_anlegen(client), "labor_b")
    seite = text(client.get("/vorlagen"))
    assert "1 Bericht " in seite or "1 Bericht." in seite
    assert "Warum" in seite and "Papierkorb" in seite


def test_wiederherstellen_erfolg(client, pfade):
    _post(client, "/vorlagen/loeschen", art="tabelle", name="Labor B")
    datei = next((pfade.vorlagen / "_papierkorb").glob("*.json")).name
    r = _post(client, "/vorlagen/wiederherstellen", art="tabelle", datei=datei)
    assert r.status_code == 303 and _ort(r).startswith("/vorlagen?meldung=")
    assert (pfade.vorlagen / "labor_b.json").exists()


def test_wiederherstellen_kollision_mit_neuem_namen(client, pfade):
    import shutil
    _post(client, "/vorlagen/loeschen", art="tabelle", name="Labor B")
    korb = next((pfade.vorlagen / "_papierkorb").glob("*.json"))
    shutil.copy(korb, pfade.vorlagen / "labor_b.json")  # name taken again
    r = _post(client, "/vorlagen/wiederherstellen", art="tabelle", datei=korb.name)
    assert r.status_code == 303 and _ort(r).startswith("/vorlagen?fehler=")
    r = _post(client, "/vorlagen/wiederherstellen", art="tabelle", datei=korb.name, neuer_name="Labor B zwei")
    assert _ort(r).startswith("/vorlagen?meldung=")
    assert (pfade.vorlagen / "labor_b_zwei.json").exists()


def test_wiederherstellen_fremde_datei_ist_fehler(client):
    r = _post(client, "/vorlagen/wiederherstellen", art="tabelle", datei="../labor_b.json")
    assert r.status_code == 303 and "fehler=" in r.headers["location"]


def test_schwaerz_art_wird_unterstuetzt(client):
    r = _post(client, "/vorlagen/loeschen", art="schwaerz", name="Gibt es nicht")
    assert r.status_code == 303 and "fehler=" in r.headers["location"]


def test_post_routen_pruefen_origin(client):
    for pfad, daten in (("/vorlagen/umbenennen", {"art": "tabelle", "alt": "Labor B", "neu": "X"}),
                        ("/vorlagen/loeschen", {"art": "tabelle", "name": "Labor B"}),
                        ("/vorlagen/wiederherstellen", {"art": "tabelle", "datei": "x.json"})):
        r = client.post(pfad, data=daten, headers={"Origin": "https://boese.example"}, follow_redirects=False)
        assert r.status_code == 403
