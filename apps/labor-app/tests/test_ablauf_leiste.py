"""Flow rail: data from berichtsstand.ablauf and the partial _ablauf.html (synthetic states only)."""
import json
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from labor_app import berichtsstand, db
from labor_app.pipeline import pdfweg

DOK_ID = "b" * 32
KUNDE = "K-TEST-02"
TEMPLATES = Path(berichtsstand.__file__).parent / "web" / "templates"


def _dok(status="neu") -> db.Dokument:
    return db.Dokument(dokument_id=DOK_ID, kunden_id=KUNDE, vorlage=None, quelle="synthetisch.pdf",
                       probendatum=None, status=status, ausgabe=None, importiert="2026-11-20T10:00:00")


def _stand(pfade, dok_status="neu", **z) -> berichtsstand.Stand:
    if z:
        ordner = pfade.dokumente / DOK_ID
        ordner.mkdir(parents=True, exist_ok=True)
        (ordner / pdfweg.ZUSTAND).write_text(json.dumps(z), encoding="utf-8")
    return berichtsstand.stand(pfade, _dok(dok_status))


def _zustaende(bahn):
    return {s["text"]: s["zustand"] for s in bahn}


def test_ablauf_assistent_satz(pfade):
    s = _stand(pfade)
    mit = berichtsstand.ablauf(s, "assistent", labor="Labor A")
    assert mit["vorlage_satz"].startswith("Du arbeitest an der Vorlage für Labor A. ")
    assert "gilt für jeden künftigen Bericht dieses Labors" in mit["vorlage_satz"]
    assert "Du arbeitest" not in mit["bericht_satz"]
    ohne_name = berichtsstand.ablauf(s, "assistent")
    assert "für dieses Labor." in ohne_name["vorlage_satz"]
    assert _zustaende(mit["vorlage"])["Anlernen"] == "aktiv"


def test_ablauf_pruefseite_aktiv_pruefen(pfade):
    a = berichtsstand.ablauf(_stand(pfade, status="pruefen"), "pruefseite", kuerzel="K1", probendatum="01.10.2026")
    assert a["bericht_satz"] == "Du arbeitest an diesem Bericht (K1, 01.10.2026). Was du hier änderst, gilt nur für ihn."
    z = _zustaende(a["bericht"])
    assert z == {"Hochgeladen": "erledigt", "Prüfen": "aktiv", "Freigeben": "offen", "Cowork → Word": "offen"}
    assert "ohne Datum" in berichtsstand.ablauf(_stand(pfade), "pruefseite", kuerzel="K1")["bericht_satz"]
    offen = [s for s in a["bericht"] if s["zustand"] == "offen"]
    assert all(s["link"] is None for s in offen)


def test_ablauf_ohne_vorlage_bahn(pfade):
    a = berichtsstand.ablauf(_stand(pfade), "assistent_ohne", kuerzel="K1")
    assert a["ohne_vorlage"] is True
    assert [s["text"] for s in a["vorlage"]] == ["Ohne Vorlage – nur dieser Bericht"]
    assert a["bericht_satz"].startswith("Du arbeitest an diesem Bericht")
    assert "ohne Vorlage" in a["vorlage_satz"]


def test_ablauf_fertig_alle_erledigt(pfade):
    s = _stand(pfade, status="freigegeben", ausgabe="x.pdf")
    assert s.art == "fertig"
    a = berichtsstand.ablauf(s, "bericht", kuerzel="K1")
    assert set(_zustaende(a["bericht"]).values()) == {"erledigt"}


def test_stand_ohne_vorlage_labor_text(pfade):
    s = _stand(pfade, "vorlage_fehlt", ohne_vorlage=True)
    assert s.ohne_vorlage is True
    assert s.labor == "Ohne Vorlage"
    assert s.status_text == "PDF: bitte prüfen"
    assert "unbekannt" not in s.status_text and s.art == "offen"
    bereit = _stand(pfade, "vorlage_fehlt", ohne_vorlage=True, status="bereit")
    assert bereit.status_text == "PDF: bereit zur Freigabe" and bereit.labor == "Ohne Vorlage"


def test_partial_rendert_worte(pfade):
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape())
    a = berichtsstand.ablauf(_stand(pfade, status="pruefen"), "pruefseite", kuerzel="K1")
    html = env.get_template("_ablauf.html").render(ablauf=a)
    for wort in ("Vorlage – je Labor", "Dieser Bericht", "Anlernen", "Gespeichert", "Hochgeladen", "Prüfen",
                 "Freigeben", "Cowork → Word"):
        assert wort in html
    assert html.count('aria-current="step"') == 1
    assert 'aria-current="step"' in html.split("Prüfen")[0].rsplit("<li", 1)[1]
    ohne = berichtsstand.ablauf(_stand(pfade), "assistent_ohne", kuerzel="K1")
    assert "Ohne Vorlage – nur dieser Bericht" in env.get_template("_ablauf.html").render(ablauf=ohne)


def test_ablauf_nennt_erkannte_vorlage(pfade):
    s = _stand(pfade)
    eine = berichtsstand.ablauf(s, "bericht", kuerzel="K1", vorlagen=["Labor A Basis"])
    assert eine["vorlage_name"] == "Erkannt: Labor A Basis"
    assert _zustaende(eine["vorlage"])["Gespeichert"] == "erledigt"
    keine = berichtsstand.ablauf(s, "bericht", kuerzel="K1", vorlagen=[])
    assert keine["vorlage_name"] == "Keine Vorlage erkannt"
    assert set(_zustaende(keine["vorlage"]).values()) == {"offen"}
    zwei = berichtsstand.ablauf(s, "bericht", kuerzel="K1", vorlagen=["A", "B"])
    assert zwei["vorlage_name"] == "Mehrere passen: A, B"
    assert berichtsstand.ablauf(s, "bericht", kuerzel="K1")["vorlage_name"] is None


def test_partial_satz_steht_im_eigenen_block(pfade):
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape())
    a = berichtsstand.ablauf(_stand(pfade), "bericht", kuerzel="K1", vorlagen=["Labor A Basis"])
    html = env.get_template("_ablauf.html").render(ablauf=a)
    vorlage_teil, bericht_teil = html.split("Dieser Bericht</h3>")
    assert "Erkannt: Labor A Basis" in vorlage_teil and "gilt nur für ihn" not in vorlage_teil
    assert "gilt nur für ihn" in bericht_teil
