"""End to end of the new redaction flow (synthetic pages and synthetic reports only):
1. teach a template with the box answers of every kind, then read a second, longer report of the same lab;
2. two reports in a row "Ohne Vorlage": the template folder stays untouched and the output has no leak."""
import json

import pytest

from conftest import SYNTH_DIR
from labor_app.pipeline import pdfweg
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.boxes import Seite
from labor_app.pipeline.funde import RAND_NICHT_ERKANNT
from labor_app.pipeline.schwaerz_assistent import vorlage_aus_einteilung
from labor_app.pipeline.schwaerzung import SchwaerzVorlage, flaechen_je_seite, masken, rand_je_seite, speichern
from test_leak_pdf import kein_leck, wie_anwenderin
from test_ohne_vorlage import PATIENT_KAESTEN, _einzel, _ordner_stand
from test_pdfweg import _box, bericht, conn, lehr_seiten, vorlage_f  # noqa: F401 (fixtures)
from test_raender_lernen import VERBOTEN, seite

VALIDIERT = "Befund validiert durch Frau Fiktiva Beispiel am 01.02.26"


def _seite_eins(titel: str = "Testlabor Ampelhausen") -> Seite:
    return seite(0, (0.05, 0.02, 0.40, 0.04, titel), (0.05, 0.12, 0.20, 0.14, "Probennahme:"),
                 (0.22, 0.12, 0.34, 0.14, "03.05.2026"), (0.05, 0.40, 0.18, 0.42, "Patient(in):"),
                 (0.20, 0.40, 0.40, 0.42, "Greta Fiktivhain"), (0.05, 0.60, 0.30, 0.62, "Natrium 140 mmol/l"))


def _folgeseite(nr: int, titel: str = "Fortsetzung", validiert_y: float | None = None) -> Seite:
    boxen = [(0.05, 0.02, 0.40, 0.04, titel), (0.05, 0.20, 0.18, 0.22, "Patient(in):"),
             (0.20, 0.20, 0.40, 0.22, "Greta Fiktivhain"), (0.05, 0.50, 0.30, 0.52, "Kalium 4.1 mmol/l")]
    if validiert_y is not None:
        boxen.append((0.10, validiert_y, 0.65, validiert_y + 0.012, VALIDIERT))
    return seite(nr, *boxen)


# One box per answer kind of the wizard (page 1 "nein", follow page "ja", "nur wo X", "nur hier").
KASTEN_SEITE_1 = {"seite": 0, "x0": 0.20, "y0": 0.395, "x1": 0.45, "y1": 0.425, "seiten": "erste"}
KASTEN_JEDE_FOLGE = {"seite": 1, "x0": 0.20, "y0": 0.195, "x1": 0.45, "y1": 0.225, "seiten": "folge"}
KASTEN_NUR_WO = {"seite": 1, "x0": 0.70, "y0": 0.695, "x1": 0.95, "y1": 0.725, "seiten": "folge", "optional": True,
                 "anker_punkt": {"seite": 1, "x": 0.12, "y": 0.705}}
KASTEN_NUR_HIER = {"seite": 2, "x0": 0.50, "y0": 0.30, "x1": 0.70, "y1": 0.35, "seiten": "folge", "nur_hier": True}


def _einteilung() -> dict:
    return {"kopf_seiten": [0.3, 0.08, 0.08], "fuss_seiten": [1.0, 1.0, 1.0],
            "kaesten": [KASTEN_SEITE_1, KASTEN_JEDE_FOLGE, KASTEN_NUR_WO, KASTEN_NUR_HIER], "freigaben": [],
            "felder": {"probendatum": {"seite": 0, "x": 0.28, "y": 0.13}, "name": None},
            "labor": "Testlabor Ampelhausen", "name": "Testlabor Ampelhausen (PDF)",
            "erkennungsmerkmal": ["Testlabor Ampelhausen"]}


def test_gesamt_anlernen_und_zweiter_bericht():
    # --- teach: three pages, two header kinds (large first page, small follow pages)
    lehr = [_seite_eins(), _folgeseite(1, validiert_y=0.70), _folgeseite(2)]
    vorlage, _, bericht_kaesten = vorlage_aus_einteilung(lehr, _einteilung(), VERBOTEN, mit_bericht_kaesten=True)
    assert vorlage.validieren() == []
    assert [k.seiten for k in vorlage.kaesten] == ["erste", "folge", "folge"]
    assert [k.optional for k in vorlage.kaesten] == [False, False, True]
    assert vorlage.kaesten[2].anker == "Befund validiert durch"
    assert len([r for r in vorlage.raender if r.art == "kopf"]) == 2
    # the box "nur hier" belongs to the taught report only, never into the template
    assert bericht_kaesten == [{"seite": 2, "x0": 0.5, "y0": 0.3, "x1": 0.7, "y1": 0.35}]
    assert "nur_hier" not in str(vorlage.to_dict())
    assert all(k.nur_seite is None for k in vorlage.kaesten)
    vorlage = SchwaerzVorlage.from_dict(json.loads(json.dumps(vorlage.to_dict())))  # as stored and loaded again

    # --- second report of the same lab: four pages, one page with an unknown header, the label moved on page 2
    zwei = [_seite_eins(), _folgeseite(1, validiert_y=0.80), _folgeseite(2),
            _folgeseite(3, titel="Anhang zum Befund")]
    flaechen = flaechen_je_seite(vorlage, zwei)
    ueberblick = [[(f["art"], f["kasten"], f["schwarz"]) for f in s] for s in flaechen]
    assert ueberblick[0] == [("kopf", None, True), ("kasten", 0, True)]
    assert ueberblick[1] == [("kopf", None, True), ("kasten", 1, True), ("kasten", 2, True)]
    assert ueberblick[2] == [("kopf", None, True), ("kasten", 1, True), ("kasten", 2, False)]
    assert ueberblick[3] == [("kopf", None, True), ("kasten", 1, True), ("kasten", 2, False)]
    # header per page kind: large on page 1, small on the known follow pages, the largest on the unknown one
    assert [s[0]["bbox"][3] for s in flaechen] == pytest.approx([0.3, 0.08, 0.08, 0.3])
    # "nur wo X": the box followed the label down on page 2 (0.80 instead of 0.70)
    assert flaechen[1][2]["bbox"][1] == pytest.approx(0.795)
    # no box "nur hier" of the first report anywhere
    assert not any(f["bbox"] == pytest.approx([0.5, 0.3, 0.7, 0.35]) for s in flaechen for f in s)
    assert len(vorlage.kaesten) == 3

    # --- the unknown header blocks: a hint that becomes an open check point; the known pages give none
    _, hinweise = masken(vorlage, zwei, [])
    rand = [h for h in hinweise if h.get("art") == "rand_nicht_erkannt"]
    assert [h["seite"] for h in rand] == [3] and rand[0]["kopf"] is True
    lagen = [rand_je_seite(vorlage, s) for s in zwei]
    assert [lage.kopf_erkannt for lage in lagen] == [True, True, True, False]
    fund = pdfweg._rand_fund(rand[0], {"ohne_vorlage": False}, "abc123def456")
    assert fund["art"] == RAND_NICHT_ERKANNT and fund["seite"] == 3 and fund["status"] == "offen"


def _arzt_kasten(lehr_seiten) -> dict:
    arzt = _box(lehr_seiten[0], "Befundender Arzt")
    return {"seite": 0, "x0": max(0.0, arzt.x0 - 0.01), "y0": arzt.y0 - 0.008, "x1": 0.7, "y1": arzt.y1 + 0.008}


def test_gesamt_arztscan_ohne_vorlage(pfade, conn, lehr_seiten):
    # a template of another lab is there; two reports without a template must neither add to it nor change it
    speichern(vorlage_f(lehr_seiten, name="Fremd", signatur=["Ganz anderes Fiktivlabor"]), pfade.schwaerz_vorlagen)
    vorher = _ordner_stand(pfade)
    assert vorher
    erste, kunde = bericht(pfade, conn)
    zweite = v.importieren(pfade, conn, kunde.kunden_id, (SYNTH_DIR / "labor_f.pdf").read_bytes())
    kaesten = [*PATIENT_KAESTEN, _arzt_kasten(lehr_seiten)]
    for did in (erste, zweite):
        assert pdfweg.vorbereiten(pfade, conn, did) == "vorlage_fehlt"
        pdfweg.ohne_vorlage_starten(pfade, conn, did, uebernehmen=False)
        assert pdfweg.einzel_einlernen(pfade, conn, did, _einzel(lehr_seiten, kaesten, probendatum=True)) == "pruefen"
        z = pdfweg.zustand(pfade, did)
        assert z["ohne_vorlage"] and z["vorlage"]["name"] == ""
        ziel = wie_anwenderin(pfade, conn, did)  # soft points confirmed, every page seen, a hard hit fails the test
        assert pdfweg.zustand(pfade, did)["status"] == "freigegeben"
        kein_leck(pfade, ziel, "labor_f", kunde)  # files, text layer, raw bytes, OCR, codes
        assert _ordner_stand(pfade) == vorher
    assert erste != zweite
