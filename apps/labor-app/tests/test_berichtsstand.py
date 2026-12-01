"""Report state for both paths (PDF and table): one status per report, synthetic states only."""
import json
import os
from datetime import datetime

import pytest

from labor_app import berichtsstand, db
from labor_app.kunden import claude_ordner
from labor_app.pipeline import pdfweg

DOK_ID = "a" * 32
KUNDE = "K-TEST-01"


def _dok(status="neu", ausgabe=None, vorlage=None, probendatum=None) -> db.Dokument:
    return db.Dokument(dokument_id=DOK_ID, kunden_id=KUNDE, vorlage=vorlage, quelle="synthetisch.pdf",
                       probendatum=probendatum, status=status, ausgabe=ausgabe, importiert="2026-11-20T10:00:00")


def _pdf_zustand(pfade, **felder) -> None:
    ordner = pfade.dokumente / DOK_ID
    ordner.mkdir(parents=True, exist_ok=True)
    (ordner / pdfweg.ZUSTAND).write_text(json.dumps(felder, ensure_ascii=False), encoding="utf-8")


PDF = f"/dokumente/{DOK_ID}/pdf"
TAB = f"/dokumente/{DOK_ID}?weg=tabelle"
DOK = f"/dokumente/{DOK_ID}"
EINGEFROREN = {"stufe": "kein", "summe": 0, "posten": [], "eingefroren": "2026-11-18T09:30:00"}

# (case, T, P-state, passt, art, status_text, link)
ZEILEN = [
    ("beide frei", "freigegeben", {"status": "freigegeben", "ausgabe": "x.pdf", "risiko": EINGEFROREN}, None,
     "fertig", "✓ Als PDF und als Tabelle an Claude übergeben", PDF),
    ("pdf frei", "pruefen", {"status": "freigegeben", "ausgabe": "x.pdf", "risiko": EINGEFROREN}, None,
     "fertig", "✓ Als PDF an Claude übergeben am 18.11.2026", PDF),
    ("pdf ausgabe gesetzt", "neu", {"status": "bereit", "ausgabe": "x.pdf", "risiko": EINGEFROREN}, None,
     "fertig", "✓ Als PDF an Claude übergeben am 18.11.2026", PDF),
    ("tab frei", "freigegeben", None, None,
     "fertig", "✓ Als Tabelle an Claude übergeben", TAB),
    ("pdf pruefen", "bereit", {"status": "pruefen"}, None, "offen", "PDF: bitte prüfen", PDF),
    ("pdf bereit", "neu", {"status": "bereit"}, None, "offen", "PDF: bereit zur Freigabe", PDF),
    ("pdf mehrdeutig", "vorlage_fehlt", {"status": "vorlage_mehrdeutig"}, None,
     "offen", "PDF: mehrere Schwärz-Vorlagen passen", PDF),
    ("tab pruefen", "pruefen", None, None, "offen", "Tabelle: bitte prüfen", TAB),
    ("tab bereit", "bereit", {"status": "vorlage_fehlt"}, None, "offen", "Tabelle: bereit zur Freigabe", TAB),
    ("fehler", "fehler", None, None, "fehler", "Fehler beim Einlesen", DOK),
    ("neu", "neu", None, None, "offen", "Neu – noch nicht gelesen", DOK),
    ("vorbereiten", "vorlage_fehlt", None, True, "offen", "PDF: bitte vorbereiten", DOK),
    ("anlernen ohne passt", "vorlage_fehlt", None, None, "anlernen", "Labor unbekannt – bitte anlernen", DOK),
    ("anlernen passt nicht", "vorlage_fehlt", None, False, "anlernen", "Labor unbekannt – bitte anlernen", DOK),
]


@pytest.mark.parametrize("fall,t,p,passt,art,text,link", ZEILEN, ids=[z[0] for z in ZEILEN])
def test_statustabelle(pfade, fall, t, p, passt, art, text, link):
    if p is not None:
        _pdf_zustand(pfade, **p)
    ausgabe = "K-TEST-01_2026-11-01_01.md" if t == "freigegeben" else None
    s = berichtsstand.stand(pfade, _dok(status=t, ausgabe=ausgabe),
                            None if passt is None else (lambda d: passt))
    assert (s.art, s.status_text, s.link) == (art, text, link)
    assert s.offen == (art in ("offen", "anlernen", "fehler"))
    assert s.freigegeben == (art == "fertig")


def test_tabelle_ausgabe_ohne_status_ist_frei(pfade):
    s = berichtsstand.stand(pfade, _dok(status="bereit", ausgabe="t.md"))
    assert s.art == "fertig" and s.wege == ("tabelle",) and s.dateien == ("t.md",)


def test_tabelle_frei_mit_datum(pfade):
    anonym = claude_ordner(pfade, KUNDE) / "anonym"
    anonym.mkdir(parents=True)
    datei = anonym / "t.md"
    datei.write_text("x", encoding="utf-8")
    zeit = datetime(2026, 11, 3, 12, 0).timestamp()
    os.utime(datei, (zeit, zeit))
    s = berichtsstand.stand(pfade, _dok(status="freigegeben", ausgabe="t.md", vorlage="Labor B",
                                        probendatum="2026-10-30"))
    assert s.status_text == "✓ Als Tabelle an Claude übergeben am 03.11.2026"
    assert s.freigegeben_am == {"tabelle": "03.11.2026"}
    assert s.labor == "Labor B" and s.probendatum == "2026-10-30"
    assert s.risiko is None and s.risiko_text == "–"


def test_unlesbarer_pdf_zustand(pfade):
    ordner = pfade.dokumente / DOK_ID
    ordner.mkdir(parents=True)
    (ordner / pdfweg.ZUSTAND).write_text("{kaputt", encoding="utf-8")
    s = berichtsstand.stand(pfade, _dok(status="vorlage_fehlt"), lambda d: False)
    assert s.art == "unklar"
    assert s.freigegeben is True
    assert s.offen is False
    assert "anlernen" not in s.status_text
    assert s.status_text == "Stand nicht lesbar – bitte öffnen"
    assert s.link == PDF


def test_unlesbarer_pdf_zustand_kein_objekt(pfade):
    ordner = pfade.dokumente / DOK_ID
    ordner.mkdir(parents=True)
    (ordner / pdfweg.ZUSTAND).write_text("[1, 2]", encoding="utf-8")
    s = berichtsstand.stand(pfade, _dok(status="neu"))
    assert s.art == "unklar" and s.freigegeben is True


def test_beide_wege(pfade):
    _pdf_zustand(pfade, status="freigegeben", ausgabe="K-TEST-01_2026-11-01_01.pdf", risiko=EINGEFROREN,
                 vorlage={"name": "A"})
    s = berichtsstand.stand(pfade, _dok(status="freigegeben", ausgabe="K-TEST-01_2026-11-01_01.md", vorlage="B"))
    assert s.wege == ("pdf", "tabelle")
    assert s.dateien == ("K-TEST-01_2026-11-01_01.pdf", "K-TEST-01_2026-11-01_01.md")
    assert s.labor == "A · B"
    assert s.freigegeben_am == {"pdf": "18.11.2026"}


def test_ohne_vorlage_labor_strich(pfade):
    s = berichtsstand.stand(pfade, _dok(status="neu"))
    assert s.labor == "–" and s.wege == () and s.dateien == () and s.freigegeben_am == {}
    assert s.dokument_id == DOK_ID and s.kunden_id == KUNDE


def test_probendatum_pdf_vor_tabelle(pfade):
    _pdf_zustand(pfade, status="bereit", kontrolle={"felder": {"probendatum": "01.10.2026"}})
    s = berichtsstand.stand(pfade, _dok(status="bereit", probendatum="2026-09-30"))
    assert s.probendatum == "2026-10-01"


def test_probendatum_aus_freigegebenem_weg(pfade):
    _pdf_zustand(pfade, status="bereit", kontrolle={"felder": {"probendatum": "01.10.2026"}})
    s = berichtsstand.stand(pfade, _dok(status="freigegeben", ausgabe="t.md", probendatum="2026-09-30"))
    assert s.probendatum == "2026-09-30"


@pytest.mark.parametrize("wert,text", [
    (None, "–"),
    ({"stufe": "kein", "summe": 0, "posten": []}, "–"),
    ({"stufe": "kein", "summe": 0, "posten": [{"gewicht": 1}]}, "–"),
    ({"stufe": "niedrig", "summe": 1, "posten": [{"gewicht": 1}]}, "Risiko: niedrig · 1 Punkt bestätigt"),
    ({"stufe": "niedrig", "summe": 2, "posten": [{"gewicht": 1}, {"gewicht": 1}]},
     "Risiko: niedrig · 2 Punkte bestätigt"),
    ({"stufe": "hoch", "summe": 8, "posten": [{"gewicht": 8}]}, "Risiko: hoch · 1 Punkt bestätigt"),
    ({"stufe": "hoch", "summe": 9, "posten": [{"gewicht": 8}, {"gewicht": 1}]}, "Risiko: hoch · 2 Punkte bestätigt"),
    ({"stufe": "mittel", "summe": 4, "posten": []}, "Risiko: mittel · 0 Punkte bestätigt"),
    ({"stufe": "unbekannt", "posten": [{}]}, "–"),
])
def test_risiko_text_wie_plakette(wert, text):
    assert berichtsstand.risiko_text(wert) == text


def test_risiko_im_stand(pfade):
    risiko = {"stufe": "hoch", "summe": 8, "posten": [{"gewicht": 8}], "eingefroren": "2026-11-18T09:30:00"}
    _pdf_zustand(pfade, status="freigegeben", ausgabe="x.pdf", risiko=risiko)
    s = berichtsstand.stand(pfade, _dok(status="neu"))
    assert s.risiko == risiko
    assert s.risiko_text == "Risiko: hoch · 1 Punkt bestätigt"


def test_freigegeben_am(pfade):
    _pdf_zustand(pfade, status="freigegeben", ausgabe="x.pdf",
                 risiko={**EINGEFROREN, "eingefroren": "2026-02-05T23:59:59"})
    s = berichtsstand.stand(pfade, _dok(status="neu"))
    assert s.freigegeben_am == {"pdf": "05.02.2026"}
    assert s.status_text.endswith("am 05.02.2026")


def test_pdf_frei_ohne_datum(pfade):
    _pdf_zustand(pfade, status="freigegeben", ausgabe="x.pdf", risiko={"stufe": "kein", "posten": []})
    s = berichtsstand.stand(pfade, _dok(status="neu"))
    assert s.freigegeben_am == {}
    assert s.status_text == "✓ Als PDF an Claude übergeben"


def test_stand_ohne_vorlage_labor_text(pfade):
    _pdf_zustand(pfade, status="pruefen", ohne_vorlage=True)
    s = berichtsstand.stand(pfade, _dok(status="vorlage_fehlt"))
    assert s.ohne_vorlage is True and s.labor == "Ohne Vorlage"
    assert s.status_text == "PDF: bitte prüfen"
    _pdf_zustand(pfade, ohne_vorlage=True)
    s = berichtsstand.stand(pfade, _dok(status="vorlage_fehlt"), lambda d: False)
    assert s.status_text == "PDF: bitte prüfen" and s.art == "offen" and "unbekannt" not in s.labor
