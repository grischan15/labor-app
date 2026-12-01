import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from labor_app.web.app import create_app
from labor_app.web.einrichtung import create_einrichtung_app
from labor_app.web.hilfe_web import ANKER, HINWEIS_SCHLUESSEL, TITEL

from conftest import TEST_HOSTS

WEB = Path(__file__).parent.parent / "src" / "labor_app" / "web"
SEITEN = ("kunden", "kunde", "dokument", "editor", "wizard", "schwaerz", "pdf_pruefung", "vorlagen",
          "einheiten", "echtdaten", "sicherung", "einrichtung")


@pytest.fixture
def client(pfade):
    return TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))


def test_hilfe_seite_hat_alle_abschnitte(client):
    r = client.get("/hilfe")
    assert r.status_code == 200
    for anker in ANKER:
        assert r.text.count(f'id="{anker}"') == 1, anker
        assert TITEL[anker] in r.text


def test_hilfe_nennt_bestehende_kundenordner(client):
    assert "bestehende-kundenordner" in ANKER
    r = client.get("/hilfe")
    assert 'href="#bestehende-kundenordner"' in r.text
    vorlage = (WEB / "templates" / "hilfe" / "bestehende-kundenordner.html").read_text(encoding="utf-8")
    for teil in ("Was du tust", "Warum", "„Ist kein Kunde“", "„Fehlende Ordner anlegen“", "„Nicht anlegen“",
                 "„Einrichten“", "„Vertauschen“", "leere Ordner"):
        assert teil in vorlage, teil
    ablauf = (WEB / "templates" / "hilfe" / "ablauf.html").read_text(encoding="utf-8")
    for teil in ("Unterordner", "„Zu tun“", "„Nächsten bearbeiten“", "Hinweis:"):
        assert teil in ablauf, teil
    pdf = (WEB / "templates" / "hilfe" / "tabelle-oder-pdf.html").read_text(encoding="utf-8")
    assert "✕" in pdf
    assert "Arzt schwärzen" not in pdf and "Haken Arzt" not in pdf


def test_hilfe_zu_dieser_seite_fuehrt_zum_abschnitt(tmp_path, pfade):
    from labor_app import archiv
    from labor_app.einstellungen import Einstellungen

    a = tmp_path / "Kunden"
    (a / "00_Muster_Kunde" / "30_Protokolle").mkdir(parents=True)
    (a / "Beispiel_Hans").mkdir()
    e = Einstellungen(kundenarchiv=a, labordaten=tmp_path / "LABOR")
    c = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS, einstellungen=e))
    seite = c.get(f"/archiv/einrichten/{archiv.token('Beispiel_Hans')}")
    assert seite.status_code == 200
    treffer = re.search(r'<a class="hilfe-knopf" href="/hilfe#([\w-]+)"', seite.text)
    assert treffer and treffer.group(1) == "bestehende-kundenordner"
    assert "Beispiel_Hans" in seite.text
    assert c.get("/hilfe").text.count('id="bestehende-kundenordner"') == 1


def test_hilfe_nennt_die_app_nur_ueber_die_marke():
    for t in (WEB / "templates" / "hilfe").glob("*.html"):
        text = t.read_text(encoding="utf-8")
        text = re.sub(r"<code>[^<]*</code>", "", text)
        text = text.replace("aus meiner Labor-App", "")  # Cowork prompt: generic, shown as is
        assert "Labor-App" not in text, t.name


def test_hilfe_vor_einrichtung_erreichbar(tmp_path):
    app = create_einrichtung_app(tmp_path / "e" / "einstellungen.json", lambda t, s: None, lambda: None,
                                 erlaubte_hosts=TEST_HOSTS)
    c = TestClient(app)
    assert c.get("/hilfe").status_code == 200
    assert 'href="/hilfe"' in c.get("/").text


@pytest.mark.parametrize("seite", SEITEN)
def test_kontext_knopf_zeigt_auf_vorhandenen_anker(seite):
    text = (WEB / "templates" / f"{seite}.html").read_text(encoding="utf-8")
    treffer = re.search(r"{% block hilfe_anker %}(\S+?){% endblock %}", text)
    assert treffer, seite
    assert treffer.group(1) in ANKER


def test_hinweis_schluessel_vollstaendig():
    gefunden = set()
    for name in ("wizard.js", "schwaerz.js", "pdf_pruefung.js"):
        text = (WEB / "static" / name).read_text(encoding="utf-8")
        gefunden |= set(re.findall(r"""["'](labor-app\.[\w.-]*\.hinweise)["']""", text))
    assert gefunden
    assert gefunden <= set(HINWEIS_SCHLUESSEL)


def test_bilder_vollstaendig():
    ordner = WEB / "static" / "hilfe"
    eintraege = {e["datei"]: e for e in json.loads((ordner / "bilder.json").read_text(encoding="utf-8"))["bilder"]}
    pngs = {p.name for p in ordner.glob("*.png")}
    for name in pngs:
        assert name in eintraege, name
        assert eintraege[name]["quelle"] == "synthetisch"
    referenziert = set()
    for t in (WEB / "templates" / "hilfe").glob("*.html"):
        referenziert |= set(re.findall(r"/static/hilfe/([\w.-]+\.png)", t.read_text(encoding="utf-8")))
    assert referenziert <= pngs
    assert pngs <= referenziert


def test_hilfe_ohne_veraltete_begriffe(client):
    text = client.get("/hilfe").text
    assert "05_LABOR" not in text
    assert "Ampel" not in text
    assert not re.search(r"%[^<]{0,80}Abweichung|Abweichung[^<]{0,80}%", text)


def test_bilder_sind_klickbar():
    for t in (WEB / "templates" / "hilfe").glob("*.html"):
        text = t.read_text(encoding="utf-8")
        bilder = re.findall(r'<img src="(/static/hilfe/[\w.-]+\.png)"', text)
        links = re.findall(r'<a href="(/static/hilfe/[\w.-]+\.png)" target="_blank"><img src="\1"', text)
        assert links == bilder, t.name


def test_hilfe_nennt_kein_messwert(client):
    text = client.get("/hilfe").text
    assert "Ist kein Messwert" in text
    assert "Vorwert (frühere Messung)" in text
    assert "Name unvollständig?" in text
    for datei in ("ablauf.html", "wenn-es-hakt.html"):
        vorlage = (WEB / "templates" / "hilfe" / datei).read_text(encoding="utf-8")
        assert "„Ist kein Messwert“" in vorlage, datei


def test_hilfe_nennt_neuen_schwaerz_ablauf(client):
    pdf = (WEB / "templates" / "hilfe" / "tabelle-oder-pdf.html").read_text(encoding="utf-8")
    # box questions
    for teil in ("Zwei Fragen nach jedem Kasten", "„Wofür gilt dieser Kasten?“", "„Nur hier, in diesem Bericht“",
                 "„Für jeden Bericht“", "„Steht das auch auf den Folgeseiten?“", "„Nein, nur Seite 1“",
                 "„Ja, auf jeder Seite“", "„Steht das in anderen Berichten auf jeder Folgeseite?“",
                 "„Ja, auf jeder Folgeseite“", "„Nur wo …“", "„Anderen Text als Erkennung antippen“", "Warum"):
        assert teil in pdf, teil
    # line per page
    for teil in ("Linie je Seite", "Kopf- und Fußlinie", "„nur hier“", "größten angelernten Rand", "Prüfpunkt"):
        assert teil in pdf, teil
    # without template
    for teil in ("Nur diesen Bericht schwärzen (ohne Vorlage)", "Diesen Bericht ohne Vorlage schwärzen?",
                 "„Doch mit Vorlage schwärzen“", "legt keine Vorlage an"):
        assert teil in pdf, teil
    # picture with two lanes: present, linked, inline-capable (colours only through CSS variables)
    svg = (WEB / "static" / "hilfe" / "vorlage_bericht.svg").read_text(encoding="utf-8")
    assert "/static/hilfe/vorlage_bericht.svg" in pdf
    assert "<svg" in svg and "var(--" in svg and "linear-gradient" not in svg and "<linearGradient" not in svg
    assert "für jeden Bericht" in svg and "nur hier" in svg.lower()
    # the old selection and the old tick sentence are gone
    for alt in ("„letzte Seite“", "„ab Seite 2“", "Nur auf Seiten schwärzen, auf denen",
                "Nur dort schwärzen, wo die Beschriftung steht", "Für welche Seiten ein Kasten gilt",
                "Setze dann den Haken"):
        assert alt not in pdf, alt
    # the sections reach the help page
    text = client.get("/hilfe").text
    for teil in ("Linie je Seite", "Zwei Fragen nach jedem Kasten", "Nur diesen Bericht schwärzen: Ohne Vorlage"):
        assert text.count(teil) >= 1, teil
    for datei in ("ablauf.html", "anlernen.html"):
        vorlage = (WEB / "templates" / "hilfe" / datei).read_text(encoding="utf-8")
        assert "Ohne Vorlage" in vorlage or "Linie je Seite" in vorlage, datei


def test_hilfe_nennt_flaechen_schalten():
    tabelle = (WEB / "templates" / "hilfe" / "tabelle-oder-pdf.html").read_text(encoding="utf-8")
    for text in ("Fläche an", "Schloss", "dauerhaft", "Schwärzen anpassen", "vielleicht ein Code",
                 "„Schwärzen“", "„Kein Code“", "Was du tust", "Warum"):
        assert text in tabelle, text
    wenn = (WEB / "templates" / "hilfe" / "wenn-es-hakt.html").read_text(encoding="utf-8")
    assert "Eine große schwarze Fläche über den Werten" in wenn
    assert "„Kein Code“" in wenn


def test_hilfe_link_oeffnet_neuen_tab(client):
    text = client.get("/").text
    assert re.search(r'<a class="hilfe-knopf" href="/hilfe#[\w-]+" target="_blank"', text)
    assert re.search(r'<a href="/hilfe" target="_blank"', text)


def test_hilfe_nennt_akzeptieren():
    for datei in ("ablauf.html", "tabelle-oder-pdf.html"):
        text = (WEB / "templates" / "hilfe" / datei).read_text(encoding="utf-8")
        for teil in ("Akzeptieren</", "„Akzeptieren“", "„Wirklich akzeptieren?“", "„Ja, akzeptieren“", "„Abbrechen“",
                     "kein Kundendatum", "falsch geschriebener Name", "nur für diesen Bericht", "Protokoll",
                     "Bei der letzten Kontrolle vor dem Schreiben", "„Passt so“"):
            assert teil in text, (datei, teil)
    pdf = (WEB / "templates" / "hilfe" / "tabelle-oder-pdf.html").read_text(encoding="utf-8")
    for teil in ("„Ja, ausschalten“", "Seiten angesehen x von y", "„Seite angesehen“", "direkt unter dem Knopf"):
        assert teil in pdf, teil
    wenn = (WEB / "templates" / "hilfe" / "wenn-es-hakt.html").read_text(encoding="utf-8")
    for teil in ("Bei der letzten Kontrolle vor dem Schreiben", "„Ja, akzeptieren“", "„Ja, ausschalten“"):
        assert teil in wenn, teil


def test_hilfe_nennt_labor_ohne_kunde_anlernen():
    anlernen = (WEB / "templates" / "hilfe" / "anlernen.html").read_text(encoding="utf-8")
    for teil in ("Labor ohne Kunde anlernen", "Labor anlernen (ohne Kunde)", "Was du tust", "Warum", "Musterbericht",
                 "„Verstanden“", "„Fertig – Musterbericht löschen“", "geht nie an Claude"):
        assert teil in anlernen, teil


def test_hilfe_nennt_fuenf_schritte_benennen_und_freigabe_ende():
    pdf = (WEB / "templates" / "hilfe" / "tabelle-oder-pdf.html").read_text(encoding="utf-8")
    for teil in ("Schwärzen anlernen: fünf Schritte", "Seiten einteilen", "Was muss weg", "Daten antippen", "Benennen",
                 "Ergebnis", "Erkennungsmerkmal"):
        assert teil in pdf, teil
    assert "Schritt 4 „Ergebnis“" not in pdf
    ablauf = (WEB / "templates" / "hilfe" / "ablauf.html").read_text(encoding="utf-8")
    for teil in ("ist an Claude übergeben", "Nächster Schritt: Öffne in deinem Cowork-Projekt einen neuen Chat", "Startprompt kopieren", "✓ Als PDF an Claude übergeben",
                 "„PDF: bereit zur Freigabe“", "„Labor unbekannt – bitte anlernen“"):
        assert teil in ablauf, teil
    wenn = (WEB / "templates" / "hilfe" / "wenn-es-hakt.html").read_text(encoding="utf-8")
    assert "Musterbericht" in wenn


def test_hilfe_ohne_alte_sperr_texte():
    alt = ("nicht meine Kundin", "laesst sich nur schwaerzen, nicht freigeben", "lässt sich nur schwärzen, nicht freigeben",
           "lassen sich nicht ausschalten", "lässt sich nicht wegklicken", "laesst sich nicht wegklicken",
           "lässt sich nie mit „Passt so“ wegklicken", "Kundendaten im Ergebnis gefunden")
    for t in (WEB / "templates" / "hilfe").glob("*.html"):
        text = t.read_text(encoding="utf-8")
        for satz in alt:
            assert satz not in text, (t.name, satz)


def test_hilfe_cowork_ein_projekt_mit_einrichtungs_prompt(client):
    text = client.get("/hilfe").text
    assert "Weg 1" not in text and "Weg 2" not in text and "Weg 3" not in text
    assert "So arbeitest du mit Cowork" in text and 'id="notloesungen"' in text
    assert "Werte bitte den neuesten Laborbericht von &lt;Kürzel&gt; aus" in text
    assert "Antwort aus einem Chat einfügen" in text and "Pfad für Cowork kopieren" not in text
    assert "Einrichtungs-Prompt" in text and "Projektanweisung" in text
    # The placeholders must reach the page literally (Jinja must not eat the double braces)
    assert "{{&lt;Kürzel&gt;.VORNAME}}" in text or "{{<Kürzel>.VORNAME}}" in text
    assert "Claude_Arbeit\CLAUDE.md" in text
    assert "<code>Claude_Arbeit</code> als Ganzes nur so wie oben beschrieben" in text
    assert "<code>30_Protokolle</code>" in text
