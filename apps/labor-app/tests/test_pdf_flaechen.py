"""Switchable redaction areas and the plausibility check of detected codes (synthetic data only)."""
import json

import numpy as np
import pytest
from PIL import Image

from labor_app.pipeline import pdfweg
from labor_app.pipeline import schwaerzen as sw
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.funde import SCHWAERZ_TREFFER
from labor_app.pipeline.schwaerzen import Code, codes_finden
from labor_app.pipeline.schwaerzung import Kasten, masken, speichern
from test_pdfweg import alle_ansehen, bericht, conn, lehr_seiten, vorlage_f  # noqa: F401 (fixtures)

VERDACHT = (0.40, 0.55, 0.60, 0.65)  # area of a mocked suspected code (lab values, never patient data)
ARZT = "0|kasten|1"  # box on the physician line of page 1 (no customer data below it)
PATIENT = "0|kasten|0"  # patient block on page 1 (name and birth date below it)
ECHT_CODES = sw.codes_finden  # the real detection, before any test patches it


# ---------------------------------------------------------------- helpers

def _qr_bild(text: str = "Testcode 4711", groesse: int = 240) -> Image.Image:
    import cv2
    matrix = cv2.QRCodeEncoder.create().encode(text)
    qr = Image.fromarray(matrix).convert("L").resize((groesse, groesse), Image.NEAREST)
    seite = Image.new("RGB", (1600, 2200), "white")
    seite.paste(qr.convert("RGB"), (150, 150))
    return seite


def _dunkel(pfade, did, seite: int, r) -> float:
    with Image.open(v.dokument_ordner(pfade, did) / f"geschwaerzt_{seite + 1}.png") as b:
        grau = np.asarray(b.convert("L"))
    h, w = grau.shape
    stueck = grau[int(r[1] * h) + 2:int(r[3] * h) - 2, int(r[0] * w) + 2:int(r[2] * w) - 2]
    return float((stueck < 40).mean())


def _bild_hash(pfade, did, seite: int) -> bytes:
    return (v.dokument_ordner(pfade, did) / f"geschwaerzt_{seite + 1}.png").read_bytes()


def _flaeche(pfade, did, schluessel):
    return next(f for seite in pdfweg.flaechen(pfade, did) for f in seite if f["schluessel"] == schluessel)


def _offen(z, art=None):
    return [f for f in z["funde"] if f["status"] == "offen" and (art is None or f["art"] == art)]


def _mit_verdacht(monkeypatch):
    """Every page: the real codes plus one suspected code at VERDACHT."""
    monkeypatch.setattr(pdfweg.sw, "codes_finden", lambda bild: [*ECHT_CODES(bild), Code(VERDACHT, False, "qr")])


def _bereit(pfade, conn, lehr_seiten):  # noqa: F811
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"
    return did, kunde


def _verdacht_schluessel(pfade, did, seite: int) -> str:
    return next(f["schluessel"] for f in pdfweg.flaechen(pfade, did)[seite] if f["verdacht"])


def _zustand_aendern(pfade, did, **aenderung):
    pfad = v.dokument_ordner(pfade, did) / pdfweg.ZUSTAND
    z = json.loads(pfad.read_text(encoding="utf-8"))
    z.update(aenderung)
    pfad.write_text(json.dumps(z), encoding="utf-8")


# ---------------------------------------------------------------- code plausibility

def test_kleiner_qr_ist_sicher():
    (code,) = codes_finden(_qr_bild())
    assert code.art == "qr" and code.sicher is True
    assert code.rechteck[2] - code.rechteck[0] < 0.25


def test_schiefes_grosses_viereck_ist_verdacht(monkeypatch):
    schief = np.array([[100, 200], [1100, 330], [1000, 1400], [160, 1250]], dtype=float)  # > 60 % of 1600 px
    monkeypatch.setattr(sw, "_qr_treffer", lambda grau: [(schief, False)])
    monkeypatch.setattr(sw, "_barcode_treffer", lambda grau: [])
    (code,) = codes_finden(Image.new("RGB", (1600, 2200), "white"))
    assert code.sicher is False and code.art == "qr"
    # Decodable is always safe, whatever the shape.
    monkeypatch.setattr(sw, "_qr_treffer", lambda grau: [(schief, True)])
    assert codes_finden(Image.new("RGB", (1600, 2200), "white"))[0].sicher is True
    # Small and square but not decodable: plausible shape, safe.
    klein = np.array([[100, 100], [300, 100], [300, 300], [100, 300]], dtype=float)
    monkeypatch.setattr(sw, "_qr_treffer", lambda grau: [(klein, False)])
    assert codes_finden(Image.new("RGB", (1600, 2200), "white"))[0].sicher is True


def test_barcode_plausibilitaet(monkeypatch):
    monkeypatch.setattr(sw, "_qr_treffer", lambda grau: [])
    flach = np.array([[100, 100], [600, 100], [600, 250], [100, 250]], dtype=float)
    riesig = np.array([[100, 100], [1500, 100], [1500, 1500], [100, 1500]], dtype=float)
    monkeypatch.setattr(sw, "_barcode_treffer", lambda grau: [(flach, False), (riesig, False)])
    a, b = codes_finden(Image.new("RGB", (1600, 2200), "white"))
    assert (a.art, a.sicher) == ("barcode", True)
    assert (b.art, b.sicher) == ("barcode", False)


# ---------------------------------------------------------------- area list

def test_flaechen_schluessel_aus_masken(lehr_seiten):  # noqa: F811
    vorlage = vorlage_f(lehr_seiten)
    vorlage.seitenfuss_ab = 0.95
    extra = [Kasten(0.1, 0.5, 0.2, 0.6, nur_seite=1)]
    m, _ = masken(vorlage, lehr_seiten, extra)
    assert [f.schluessel for f in m[0].flaechen] == ["0|fuss", "0|kasten|0", "0|kasten|1"]
    assert [f.schluessel for f in m[1].flaechen] == ["1|fuss", "1|kasten|0", "1|kasten|1"]
    assert [f.art for f in m[1].flaechen] == ["fuss", "kasten", "kasten"]
    assert [f.rechteck for f in m[0].flaechen if f.art == "kasten"] == m[0].kaesten


# ---------------------------------------------------------------- suspected codes

def test_verdacht_wird_nicht_geschwaerzt_und_blockiert(pfade, conn, lehr_seiten, monkeypatch):  # noqa: F811
    _mit_verdacht(monkeypatch)
    did, _ = _bereit(pfade, conn, lehr_seiten)
    assert _dunkel(pfade, did, 0, VERDACHT) < 0.9
    z = pdfweg.zustand(pfade, did)
    verdacht = _offen(z, pdfweg.CODE_VERDACHT)
    assert len(verdacht) == 2 and {f["seite"] for f in verdacht} == {0, 1}
    f = verdacht[0]
    assert f["hart"] is False and f["flaeche"] == _verdacht_schluessel(pfade, did, f["seite"])
    assert f["bbox"] == list(VERDACHT) and f["meldung"] == pdfweg.CODE_MELDUNG
    assert all(x["flaeche"] is None for x in z["funde"] if x["art"] != pdfweg.CODE_VERDACHT)
    sicht = _flaeche(pfade, did, f["flaeche"])
    assert sicht["verdacht"] is True and sicht["an"] is False and sicht["gesperrt"] is False
    with pytest.raises(ValueError):
        pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])  # no "Passt so" for a code
    assert alle_ansehen(pfade, conn, did) == "pruefen"
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)


def test_code_antwort_schwaerzen_macht_schwarz(pfade, conn, lehr_seiten, monkeypatch):  # noqa: F811
    _mit_verdacht(monkeypatch)
    did, _ = _bereit(pfade, conn, lehr_seiten)
    s = _verdacht_schluessel(pfade, did, 0)
    with pytest.raises(ValueError):
        pdfweg.code_antwort_setzen(pfade, conn, did, s, "vielleicht")
    with pytest.raises(ValueError):
        pdfweg.code_antwort_setzen(pfade, conn, did, ARZT, "schwaerzen")  # not a suspected code
    pdfweg.code_antwort_setzen(pfade, conn, did, s, "schwaerzen")
    assert _dunkel(pfade, did, 0, VERDACHT) > 0.99
    z = pdfweg.zustand(pfade, did)
    assert z["code_antwort"] == {s: "schwaerzen"}
    assert next(f for f in z["funde"] if f["flaeche"] == s)["status"] == "bestaetigt"
    assert _flaeche(pfade, did, s)["an"] is True
    # Switching the answered code: off = "kein_code", the check point stays settled.
    pdfweg.flaeche_schalten(pfade, conn, did, s)
    z = pdfweg.zustand(pfade, did)
    assert z["code_antwort"] == {s: "kein_code"} and _dunkel(pfade, did, 0, VERDACHT) < 0.9
    assert next(f for f in z["funde"] if f["flaeche"] == s)["status"] == "bestaetigt"


def test_kein_code_erledigt_pruefpunkt(pfade, conn, lehr_seiten, monkeypatch):  # noqa: F811
    _mit_verdacht(monkeypatch)
    did, _ = _bereit(pfade, conn, lehr_seiten)
    pdfweg.code_antwort_setzen(pfade, conn, did, _verdacht_schluessel(pfade, did, 0), "kein_code")
    s1 = _verdacht_schluessel(pfade, did, 1)
    pdfweg.flaeche_schalten(pfade, conn, did, s1)  # tapping an unanswered (white) code = "Schwaerzen"
    z = pdfweg.zustand(pfade, did)
    assert z["code_antwort"][s1] == "schwaerzen"
    assert _offen(z, pdfweg.CODE_VERDACHT) == []
    assert _dunkel(pfade, did, 0, VERDACHT) < 0.9
    assert alle_ansehen(pfade, conn, did) == "bereit"


# ---------------------------------------------------------------- switching areas

def test_flaeche_aus_und_wieder_an(pfade, conn, lehr_seiten):  # noqa: F811
    did, _ = _bereit(pfade, conn, lehr_seiten)
    original = _bild_hash(pfade, did, 0)
    vorlage_vorher = pdfweg.zustand(pfade, did)["vorlage"]
    arzt = _flaeche(pfade, did, ARZT)
    assert arzt["an"] is True and arzt["gesperrt"] is False and arzt["verdacht"] is False
    assert _dunkel(pfade, did, 0, arzt["rechteck"]) > 0.99
    assert pdfweg.flaeche_schalten(pfade, conn, did, ARZT) == "pruefen"
    z = pdfweg.zustand(pfade, did)
    assert z["aus"] == [ARZT] and z["vorlage"] == vorlage_vorher  # the template is never touched
    assert _flaeche(pfade, did, ARZT)["an"] is False
    assert _dunkel(pfade, did, 0, arzt["rechteck"]) < 0.9
    pdfweg.flaeche_schalten(pfade, conn, did, ARZT)
    assert pdfweg.zustand(pfade, did)["aus"] == []
    assert _bild_hash(pfade, did, 0) == original
    with pytest.raises(ValueError):
        pdfweg.flaeche_schalten(pfade, conn, did, "0|kasten|99")


def test_gesperrte_flaeche_ueber_name(pfade, conn, lehr_seiten):  # noqa: F811
    did, _ = _bereit(pfade, conn, lehr_seiten)
    for s in (PATIENT, "1|kasten|0"):  # patient block page 1, header line with the name on page 2
        assert _flaeche(pfade, did, s)["gesperrt"] is True
        with pytest.raises(ValueError, match="Name oder Geburtsdatum"):
            pdfweg.flaeche_schalten(pfade, conn, did, s)
    assert pdfweg.zustand(pfade, did)["aus"] == []


def test_unlesbare_seite_alles_gesperrt(pfade, conn, lehr_seiten, monkeypatch):  # noqa: F811
    did, _ = _bereit(pfade, conn, lehr_seiten)
    pdfweg.flaeche_schalten(pfade, conn, did, ARZT)
    rechteck = _flaeche(pfade, did, ARZT)["rechteck"]
    assert _dunkel(pfade, did, 0, rechteck) < 0.9
    echt = sw.endkontrolle_b
    monkeypatch.setattr(pdfweg.sw, "endkontrolle_b", lambda bild, nr, kunde: (echt(bild, nr, kunde)[0], False))
    z, vorlage = pdfweg._mit_vorlage(pfade, did)
    pdfweg._vorschau(pfade, conn, did, z, vorlage, seiten={0})
    seite = pdfweg.flaechen(pfade, did)[0]
    assert seite and all(f["gesperrt"] and f["an"] for f in seite)
    assert _dunkel(pfade, did, 0, rechteck) > 0.99  # repainted with every area on
    with pytest.raises(ValueError, match="Bestätige"):
        pdfweg.flaeche_schalten(pfade, conn, did, ARZT)
    # With explicit confirmation the lock can be switched off (logged), and back on without one.
    pdfweg.flaeche_schalten(pfade, conn, did, ARZT, bestaetigt=True)
    f = _flaeche(pfade, did, ARZT)
    assert f["gesperrt"] is True and f["an"] is False and pdfweg.zustand(pfade, did)["aus_bestaetigt"] == [ARZT]
    assert _dunkel(pfade, did, 0, rechteck) < 0.9
    pdfweg.flaeche_schalten(pfade, conn, did, ARZT)
    assert _flaeche(pfade, did, ARZT)["an"] is True and pdfweg.zustand(pfade, did)["aus_bestaetigt"] == []


def test_gesperrter_code_kein_code_nur_mit_bestaetigung(pfade, conn, lehr_seiten, monkeypatch):  # noqa: F811
    _mit_verdacht(monkeypatch)
    did, _ = _bereit(pfade, conn, lehr_seiten)
    monkeypatch.setattr(pdfweg, "_gesperrt", lambda f, sperre: True)
    z, vorlage = pdfweg._mit_vorlage(pfade, did)
    pdfweg._vorschau(pfade, conn, did, z, vorlage, seiten={0})
    s = _verdacht_schluessel(pfade, did, 0)
    assert _flaeche(pfade, did, s)["gesperrt"] is True
    with pytest.raises(ValueError, match="Bestätige"):
        pdfweg.code_antwort_setzen(pfade, conn, did, s, "kein_code")
    assert pdfweg.zustand(pfade, did)["code_antwort"] == {}
    pdfweg.code_antwort_setzen(pfade, conn, did, s, "kein_code", bestaetigt=True)
    z = pdfweg.zustand(pfade, did)
    assert z["code_antwort"] == {s: "kein_code"} and z["aus_bestaetigt"] == [s]
    assert _flaeche(pfade, did, s)["an"] is False and _dunkel(pfade, did, 0, VERDACHT) < 0.9
    pdfweg.code_antwort_setzen(pfade, conn, did, s, "schwaerzen")
    assert pdfweg.zustand(pfade, did)["aus_bestaetigt"] == [] and _flaeche(pfade, did, s)["an"] is True


def test_schalten_setzt_angesehen_zurueck_nur_fuer_seite(pfade, conn, lehr_seiten, monkeypatch):  # noqa: F811
    did, _ = _bereit(pfade, conn, lehr_seiten)
    assert alle_ansehen(pfade, conn, did) == "bereit"
    seite2 = _bild_hash(pfade, did, 1)
    gelaufen = []
    echt = sw.endkontrolle_a
    monkeypatch.setattr(pdfweg.sw, "endkontrolle_a", lambda s, m, k: gelaufen.append(s.nr) or echt(s, m, k))
    assert pdfweg.flaeche_schalten(pfade, conn, did, ARZT) == "pruefen"
    assert gelaufen == [0]
    assert pdfweg.zustand(pfade, did)["angesehen"] == [1]
    assert _bild_hash(pfade, did, 1) == seite2


def test_endkontrolle_nach_schalten(pfade, conn, lehr_seiten, monkeypatch):  # noqa: F811
    did, kunde = _bereit(pfade, conn, lehr_seiten)
    assert not [f for f in _offen(pdfweg.zustand(pfade, did)) if f["hart"]]
    # Area over the name switched off by direct state manipulation: the lock still keeps it black.
    _zustand_aendern(pfade, did, aus=[PATIENT])
    z, vorlage = pdfweg._mit_vorlage(pfade, did)
    pdfweg._vorschau(pfade, conn, did, z, vorlage, seiten={0})
    assert not [f for f in _offen(pdfweg.zustand(pfade, did)) if f["hart"]]
    # If the lock missed it, the final check is the second line: a hard hit on that page.
    monkeypatch.setattr(pdfweg, "_gesperrt", lambda f, sperre: False)
    z, vorlage = pdfweg._mit_vorlage(pfade, did)
    pdfweg._vorschau(pfade, conn, did, z, vorlage, seiten={0})
    harte = [f for f in _offen(pdfweg.zustand(pfade, did)) if f["hart"]]
    assert harte and all(f["art"] == SCHWAERZ_TREFFER and f["seite"] == 0 for f in harte)
    assert all(kunde.nachname not in f["meldung"] for f in harte)
    alle_ansehen(pfade, conn, did)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)


# ---------------------------------------------------------------- clearing

def test_listen_geleert_bei_extra_aenderung(pfade, conn, lehr_seiten, monkeypatch):  # noqa: F811
    _mit_verdacht(monkeypatch)
    did, _ = _bereit(pfade, conn, lehr_seiten)

    def schalten():
        pdfweg.flaeche_schalten(pfade, conn, did, ARZT)
        pdfweg.code_antwort_setzen(pfade, conn, did, _verdacht_schluessel(pfade, did, 1), "kein_code")
        z = pdfweg.zustand(pfade, did)
        assert z["aus"] and z["code_antwort"]

    schalten()
    # A box of this report on page 2 resets only the switches of page 2 (its code answer); the switched-off area
    # of page 1 stays off - keys of other pages do not move.
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.8, "x1": 0.2, "y1": 0.85})
    z = pdfweg.zustand(pfade, did)
    assert z["aus"] == [ARZT] and z["code_antwort"] == {}
    assert _flaeche(pfade, did, ARZT)["an"] is False
    pdfweg.flaeche_schalten(pfade, conn, did, ARZT)  # back on, so the next round starts like the first
    schalten()
    pdfweg.kasten_entfernen(pfade, conn, did, 0)
    assert (pdfweg.zustand(pfade, did)["aus"], pdfweg.zustand(pfade, did)["code_antwort"]) == ([], {})
    # A new reading clears them as well.
    schalten()
    pfad = v.dokument_ordner(pfade, did) / "seiten.json"
    pfad.write_text(pfad.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    pdfweg.vorbereiten(pfade, conn, did)
    assert (pdfweg.zustand(pfade, did)["aus"], pdfweg.zustand(pfade, did)["code_antwort"]) == ([], {})
    # Same template, same reading: a fresh preview keeps them.
    schalten()
    pdfweg.vorbereiten(pfade, conn, did)
    z = pdfweg.zustand(pfade, did)
    assert z["aus"] == [ARZT] and len(z["code_antwort"]) == 1


def test_code_aenderung_leert_nur_code_eintraege(pfade, conn, lehr_seiten, monkeypatch):  # noqa: F811
    _mit_verdacht(monkeypatch)
    did, _ = _bereit(pfade, conn, lehr_seiten)
    s0 = _verdacht_schluessel(pfade, did, 0)
    pdfweg.code_antwort_setzen(pfade, conn, did, s0, "kein_code")
    pdfweg.flaeche_schalten(pfade, conn, did, ARZT)
    monkeypatch.setattr(pdfweg.sw, "codes_finden",
                        lambda bild: [*ECHT_CODES(bild), Code((0.40, 0.55, 0.62, 0.65), False, "qr")])
    z, vorlage = pdfweg._mit_vorlage(pfade, did)
    pdfweg._vorschau(pfade, conn, did, z, vorlage, seiten={0})
    z = pdfweg.zustand(pfade, did)
    assert z["aus"] == [ARZT] and s0 not in z["code_antwort"]
    assert [f["flaeche"] for f in _offen(z, pdfweg.CODE_VERDACHT) if f["seite"] == 0] == [s0]


# ---------------------------------------------------------------- old states

def test_alter_zustand_ohne_felder_laedt(pfade, conn, lehr_seiten):  # noqa: F811
    did, _ = _bereit(pfade, conn, lehr_seiten)
    pfad = v.dokument_ordner(pfade, did) / pdfweg.ZUSTAND
    z = json.loads(pfad.read_text(encoding="utf-8"))
    for feld in ("aus", "code_antwort"):
        z.pop(feld)
    z["kontrolle"].pop("flaechen")
    z["kontrolle"]["codes"] = [[c["rechteck"] for c in seite] for seite in z["kontrolle"]["codes"]]
    for f in z["funde"]:
        f.pop("flaeche")
    pfad.write_text(json.dumps(z), encoding="utf-8")
    geladen = pdfweg.zustand(pfade, did)
    assert geladen["aus"] == [] and geladen["code_antwort"] == {}
    assert pdfweg.flaechen(pfade, did) == [[], []]
    with pytest.raises(ValueError):
        pdfweg.flaeche_schalten(pfade, conn, did, ARZT)
    assert alle_ansehen(pfade, conn, did) == "bereit"
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.8, "x1": 0.2, "y1": 0.85})
    assert _flaeche(pfade, did, ARZT)["an"] is True


def test_alte_codes_als_rechtecke(pfade, conn, lehr_seiten):  # noqa: F811
    assert pdfweg._codes_normal([[0.1, 0.2, 0.3, 0.4], {"rechteck": [0, 0, 1, 1], "sicher": False, "art": "barcode"}]) \
        == [{"rechteck": [0.1, 0.2, 0.3, 0.4], "sicher": True, "art": "qr"},
            {"rechteck": [0.0, 0.0, 1.0, 1.0], "sicher": False, "art": "barcode"}]
    did, _ = _bereit(pfade, conn, lehr_seiten)
    qr = _flaeche(pfade, did, "0|code|0")
    assert qr["art"] == "code" and qr["verdacht"] is False and qr["an"] is True
    pdfweg.flaeche_schalten(pfade, conn, did, "0|code|0")
    z = json.loads((v.dokument_ordner(pfade, did) / pdfweg.ZUSTAND).read_text(encoding="utf-8"))
    alte = [[c["rechteck"] for c in seite] for seite in z["kontrolle"]["codes"]]
    _zustand_aendern(pfade, did, kontrolle={**z["kontrolle"], "codes": alte})
    pdfweg.flaeche_schalten(pfade, conn, did, ARZT)  # repaints page 1: same codes -> the code entry stays
    assert pdfweg.zustand(pfade, did)["aus"] == ["0|code|0", ARZT]
