"""Redaction template model and per-page mask computation (synthetic pages, no PDF needed)."""
import dataclasses
import json
import logging

import pytest

from labor_app.pipeline.boxes import Box, Seite
from labor_app.pipeline.schwaerzung import (
    Kasten,
    SchwaerzVorlage,
    alle_laden,
    masken,
    passende,
    speichern,
)
from labor_app.pipeline.vorlage import Feld, Kopfzone


def box(nr: int, x0: float, y0: float, text: str, w: float = 0.2, h: float = 0.02) -> Box:
    return Box(seite=nr, x0=x0, y0=y0, x1=x0 + w, y1=y0 + h, text=text)


def seite(nr: int, *boxes: Box) -> Seite:
    return Seite(nr=nr, boxes=list(boxes), bild=f"seite_{nr + 1}.png", quelle="text")


def vorlage(**kw) -> SchwaerzVorlage:
    basis = dict(name="Testlabor Schwaerzen", labor="Testlabor", signatur=["Testlabor Musterstadt"],
                 felder=[Feld(rolle="probendatum", anker="Probenentnahme")])
    basis.update(kw)
    return SchwaerzVorlage(**basis)


def nah(a, b) -> bool:
    return len(a) == len(b) and all(abs(x - y) < 1e-9 for x, y in zip(a, b))


def test_roundtrip_und_unbekannter_schluessel():
    v = vorlage(kopfzonen=[Kopfzone(anker="Patient", anker_y=0.05, bis=0.2, seiten="erste")],
                seitenkopf_bis=0.1, seitenfuss_ab=0.9,
                kaesten=[Kasten(0.1, 0.3, 0.5, 0.34, seiten="folge", anker="Patient(in):", anker_x=0.1, anker_y=0.3,
                                nur_seite=2)],
                freigaben=[Kasten(0.0, 0.0, 0.3, 0.05)])
    assert SchwaerzVorlage.from_dict(v.to_dict()) == v
    with pytest.raises(ValueError):
        SchwaerzVorlage.from_dict({**v.to_dict(), "zusatz": 1})
    d = v.to_dict()
    d["kaesten"][0]["zusatz"] = 1
    with pytest.raises(ValueError):
        SchwaerzVorlage.from_dict(d)


def test_validieren():
    assert vorlage(kaesten=[Kasten(0.1, 0.3, 0.5, 0.34, anker="Patient(in):", anker_x=0.1, anker_y=0.3)]).validieren() == []
    assert len(vorlage(felder=[]).validieren()) == 1
    assert len(vorlage(kaesten=[Kasten(0.5, 0.3, 0.5, 0.34)]).validieren()) == 1
    assert len(vorlage(kaesten=[Kasten(0.1, 0.3, 0.5, 0.34, seiten="zweite")]).validieren()) == 1
    assert len(vorlage(kaesten=[Kasten(0.1, 0.3, 0.5, 0.34, anker="Geb. 01.02.1980")]).validieren()) == 1
    assert len(vorlage(kaesten=[Kasten(0.1, 0.3, 0.5, 0.34, anker="Auftrag 4711")]).validieren()) == 1
    assert len(vorlage(freigaben=[Kasten(0.1, 0.3, 0.1, 0.34)]).validieren()) == 1


def test_kopf_und_fuss_volle_breite():
    m, hinweise = masken(vorlage(seitenkopf_bis=0.2, seitenfuss_ab=0.9), [seite(0), seite(1)], extra=[])
    assert [s.seite for s in m] == [0, 1]
    assert m[0].schwarz == [(0, 0, 1, 0.2), (0, 0.9, 1, 1)]
    assert m[0].frei == [] and m[0].kaesten == []
    assert hinweise == []


def test_kopfzone_erste_und_folge():
    seiten = [seite(0, box(0, 0.1, 0.05, "Patient")), seite(1, box(1, 0.1, 0.05, "Patient"))]
    erste = vorlage(kopfzonen=[Kopfzone(anker="Patient", anker_y=0.05, bis=0.2, seiten="erste")])
    m, _ = masken(erste, seiten, extra=[])
    assert nah(m[0].schwarz[0], (0, 0, 1, 0.2))
    assert m[1].schwarz == []
    folge = vorlage(kopfzonen=[Kopfzone(anker="Patient", anker_y=0.05, bis=0.2, seiten="folge")])
    m, _ = masken(folge, seiten, extra=[])
    assert m[0].schwarz == []
    assert nah(m[1].schwarz[0], (0, 0, 1, 0.2))


def test_kasten_wandert_mit_beschriftung():
    v = vorlage(kaesten=[Kasten(0.1, 0.30, 0.5, 0.34, anker="Patient(in):", anker_x=0.1, anker_y=0.30)])
    m, hinweise = masken(v, [seite(0, box(0, 0.1, 0.33, "Patient(in):"))], extra=[])
    assert len(m[0].kaesten) == 1
    assert nah(m[0].kaesten[0], (0.1, 0.33, 0.5, 0.37))
    assert hinweise == []


def test_kasten_wandert_zur_naechsten_beschriftung_und_bleibt_auf_der_seite():
    v = vorlage(kaesten=[Kasten(0.1, 0.80, 0.5, 0.95, anker="Patient(in):", anker_x=0.1, anker_y=0.80)])
    s = seite(0, box(0, 0.1, 0.60, "Patient(in):"), box(0, 0.1, 0.90, "Patient(in): Beispiel"))
    m, _ = masken(v, [s], extra=[])
    assert nah(m[0].kaesten[0], (0.1, 0.90, 0.5, 1.0))


def test_kasten_ohne_gefundene_beschriftung_bleibt_an_alter_stelle():
    v = vorlage(kaesten=[Kasten(0.1, 0.30, 0.5, 0.34, seiten="alle", anker="Patient(in):", anker_x=0.1, anker_y=0.30)])
    seiten = [seite(0, box(0, 0.1, 0.30, "Patient(in):")), seite(1, box(1, 0.1, 0.30, "Ergebnis"))]
    m, hinweise = masken(v, seiten, extra=[])
    assert nah(m[1].kaesten[0], (0.1, 0.30, 0.5, 0.34))
    assert [h["seite"] for h in hinweise] == [1]
    assert hinweise[0]["text"]
    # too far away (> KASTEN_SUCHE) counts as not found
    weit = [seite(0, box(0, 0.1, 0.70, "Patient(in):"))]
    m, hinweise = masken(v, weit, extra=[])
    assert nah(m[0].kaesten[0], (0.1, 0.30, 0.5, 0.34))
    assert [h["seite"] for h in hinweise] == [0]


def test_kasten_seiten_erste_und_folge():
    v = vorlage(kaesten=[Kasten(0.1, 0.1, 0.2, 0.2, seiten="erste"), Kasten(0.3, 0.3, 0.4, 0.4, seiten="folge")])
    m, _ = masken(v, [seite(0), seite(1), seite(2)], extra=[])
    assert m[0].kaesten == [(0.1, 0.1, 0.2, 0.2)]
    assert m[1].kaesten == [(0.3, 0.3, 0.4, 0.4)] and m[2].kaesten == [(0.3, 0.3, 0.4, 0.4)]


def test_extra_kasten_nur_seite():
    extra = [Kasten(0.2, 0.5, 0.4, 0.6, nur_seite=1)]
    m, _ = masken(vorlage(), [seite(0), seite(1), seite(2)], extra=extra)
    assert [s.kaesten for s in m] == [[], [(0.2, 0.5, 0.4, 0.6)], []]


def test_freigabe_landet_in_frei():
    v = vorlage(seitenkopf_bis=0.2, freigaben=[Kasten(0.1, 0.02, 0.4, 0.06, anker="Testlabor", anker_x=0.1,
                                                     anker_y=0.02)])
    m, _ = masken(v, [seite(0, box(0, 0.12, 0.03, "Testlabor Musterstadt"))], extra=[])
    assert m[0].kaesten == []
    assert len(m[0].frei) == 1 and nah(m[0].frei[0], (0.12, 0.03, 0.42, 0.07))


def test_passende_mehrdeutig():
    a = vorlage(name="A")
    b = vorlage(name="B")
    c = vorlage(name="C", signatur=["Ganz anderes Labor"])
    seiten = [seite(0, box(0, 0.1, 0.02, "Testlabor Musterstadt GmbH"))]
    assert [v.name for v in passende([a, b, c], seiten)] == ["A", "B"]
    assert passende([c], seiten) == []
    assert passende([a], []) == []
    assert not hasattr(a, "einmalig")


def test_speichern_laden(tmp_path, caplog):
    v = vorlage(kaesten=[Kasten(0.1, 0.3, 0.5, 0.34)])
    pfad = speichern(v, tmp_path)
    assert pfad.parent == tmp_path and pfad.suffix == ".json"
    (tmp_path / "kaputt.json").write_text("{nicht json", encoding="utf-8")
    (tmp_path / "ungueltig.json").write_text('{"name": "X"}', encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        geladen = alle_laden(tmp_path)
    assert geladen == [v]
    assert "kaputt.json" in caplog.text and "ungueltig.json" in caplog.text
    assert alle_laden(tmp_path / "fehlt") == []
    with pytest.raises(ValueError):
        speichern(dataclasses.replace(v, felder=[]), tmp_path)


def test_optionaler_kasten_nicht_gefunden_ohne_hinweis():
    v = vorlage(kaesten=[Kasten(0.1, 0.30, 0.5, 0.34, anker="Unterschrift", anker_x=0.1, anker_y=0.30, optional=True)])
    seiten = [seite(0, box(0, 0.1, 0.30, "Unterschrift")), seite(1, box(1, 0.1, 0.30, "Ergebnis"))]
    m, hinweise = masken(v, seiten, extra=[])
    assert len(m[0].kaesten) == 1
    assert m[1].kaesten == [] and m[1].flaechen == []
    assert hinweise == []


def test_optionaler_kasten_gefunden_schwaerzt():
    v = vorlage(kaesten=[Kasten(0.1, 0.30, 0.5, 0.34, anker="Unterschrift", anker_x=0.1, anker_y=0.30, optional=True)])
    m, hinweise = masken(v, [seite(0, box(0, 0.1, 0.33, "Unterschrift"))], extra=[])
    assert len(m[0].kaesten) == 1 and nah(m[0].kaesten[0], (0.1, 0.33, 0.5, 0.37))
    assert hinweise == []


def test_optional_ohne_anker_abgelehnt():
    f = vorlage(kaesten=[Kasten(0.1, 0.3, 0.5, 0.34, optional=True)]).validieren()
    assert len(f) == 1 and "Beschriftung" in f[0]


def test_optional_braucht_keinen_arzt_haken_mehr():
    k = Kasten(0.1, 0.3, 0.5, 0.34, anker="Unterschrift", anker_x=0.1, anker_y=0.3, optional=True)
    assert vorlage(kaesten=[k]).validieren() == []


# ---------------------------------------------------------------- legacy physician switch

def test_alte_vorlage_mit_arzt_laedt_und_schwaerzt_immer():
    """Templates saved while the physician switch existed still load. A physician box now always applies, whatever
    the old switch said (more black never leaks)."""
    d = vorlage(kaesten=[Kasten(0.1, 0.1, 0.2, 0.2), Kasten(0.6, 0.1, 0.9, 0.2)]).to_dict()
    d["kaesten"][1]["arzt"] = True
    d["kaesten"][0]["arzt"] = False
    for schalter in (False, True):
        v = SchwaerzVorlage.from_dict({**d, "arzt_schwaerzen": schalter})
        assert v.validieren() == []
        assert len(v.kaesten) == 2 and not hasattr(v.kaesten[1], "arzt") and not hasattr(v, "arzt_schwaerzen")
        m, _ = masken(v, [seite(0)], extra=[])
        assert m[0].kaesten == [(0.1, 0.1, 0.2, 0.2), (0.6, 0.1, 0.9, 0.2)]


def test_alte_arzt_freigabe_faellt_weg():
    """A released spot that only applied with the physician switch on is dropped: the header stays black there."""
    d = vorlage(seitenkopf_bis=0.2, freigaben=[Kasten(0.1, 0.02, 0.4, 0.06), Kasten(0.5, 0.02, 0.8, 0.06)]).to_dict()
    d["freigaben"][1]["arzt"] = True
    d["freigaben"][0]["arzt"] = False
    v = SchwaerzVorlage.from_dict({**d, "arzt_schwaerzen": True})
    assert v.freigaben == [Kasten(0.1, 0.02, 0.4, 0.06)]
    m, _ = masken(v, [seite(0)], extra=[])
    assert m[0].frei == [(0.1, 0.02, 0.4, 0.06)]


def test_alte_arzt_vorlage_laedt_aus_ordner(tmp_path):
    d = vorlage(kaesten=[Kasten(0.6, 0.1, 0.9, 0.2)]).to_dict()
    d["kaesten"][0]["arzt"] = True
    (tmp_path / "alt.json").write_text(json.dumps({**d, "arzt_schwaerzen": False}), encoding="utf-8")
    (geladen,) = alle_laden(tmp_path)
    assert geladen.kaesten == [Kasten(0.6, 0.1, 0.9, 0.2)]


def test_gespeicherte_vorlage_ohne_arzt(tmp_path):
    d = vorlage(kaesten=[Kasten(0.6, 0.1, 0.9, 0.2)], freigaben=[Kasten(0.0, 0.0, 0.3, 0.05)]).to_dict()
    d["kaesten"][0]["arzt"] = True
    pfad = speichern(SchwaerzVorlage.from_dict({**d, "arzt_schwaerzen": True}), tmp_path)
    gespeichert = json.loads(pfad.read_text(encoding="utf-8"))
    assert "arzt_schwaerzen" not in gespeichert
    assert all("arzt" not in k for k in [*gespeichert["kaesten"], *gespeichert["freigaben"]])


# ---------------------------------------------------------------- page kinds

def test_gilt_fuer_letzte_seite():
    k = Kasten(0.1, 0.1, 0.2, 0.2, seiten="letzte")
    assert [k.gilt_fuer(nr, 3) for nr in range(3)] == [False, False, True]
    assert k.gilt_fuer(0, 1)  # a one-page report: the first page is the last one
    assert [Kasten(0.1, 0.1, 0.2, 0.2, seiten="erste").gilt_fuer(nr, 3) for nr in range(3)] == [True, False, False]
    assert [Kasten(0.1, 0.1, 0.2, 0.2, seiten="folge").gilt_fuer(nr, 3) for nr in range(3)] == [False, True, True]
    assert [Kasten(0.1, 0.1, 0.2, 0.2).gilt_fuer(nr, 3) for nr in range(3)] == [True, True, True]
    assert [Kasten(0.1, 0.1, 0.2, 0.2, seiten="letzte", nur_seite=1).gilt_fuer(nr, 3) for nr in range(3)] == [
        False, True, False]  # an extra box of one report keeps its own page


def test_masken_kasten_nur_auf_letzter_seite():
    v = vorlage(kaesten=[Kasten(0.1, 0.8, 0.5, 0.9, seiten="letzte")])
    m, hinweise = masken(v, [seite(0), seite(1), seite(2)], extra=[])
    assert [s.kaesten for s in m] == [[], [], [(0.1, 0.8, 0.5, 0.9)]]
    assert hinweise == []
    m, _ = masken(v, [seite(0)], extra=[])
    assert m[0].kaesten == [(0.1, 0.8, 0.5, 0.9)]


def test_validieren_seitenarten():
    for art in ("erste", "folge", "alle", "letzte"):
        assert vorlage(kaesten=[Kasten(0.1, 0.3, 0.5, 0.34, seiten=art)]).validieren() == [], art
    f = vorlage(kaesten=[Kasten(0.1, 0.3, 0.5, 0.34, seiten="vorletzte")]).validieren()
    assert len(f) == 1 and "letzte" in f[0]


# ---------------------------------------------------------------- hints carry the box index

def test_hinweis_nennt_kasten_index():
    v = vorlage(kaesten=[Kasten(0.1, 0.1, 0.2, 0.2),
                         Kasten(0.1, 0.30, 0.5, 0.34, anker="Patient(in):", anker_x=0.1, anker_y=0.30)])
    extra = [Kasten(0.1, 0.50, 0.5, 0.54, anker="Einsender:", anker_x=0.1, anker_y=0.50, nur_seite=0)]
    m, hinweise = masken(v, [seite(0, box(0, 0.1, 0.9, "Ergebnis"))], extra=extra)
    assert len(m[0].kaesten) == 3  # not found: every box stays at its taught place
    vorlage_hinweise = [h for h in hinweise if "kasten" in h]
    assert [h["kasten"] for h in vorlage_hinweise] == [1]
    assert len(hinweise) == 2  # the extra box gets a hint too, but without an index into the template's boxes
    assert all(h["seite"] == 0 and h["text"] for h in hinweise)


def test_optionaler_kasten_ohne_beschriftung_kein_kasten_kein_seitenhinweis():
    """No box and no per-page hint where the label is missing; only the report-wide "nowhere" hint."""
    v = vorlage(kaesten=[Kasten(0.1, 0.1, 0.2, 0.2),
                         Kasten(0.1, 0.30, 0.5, 0.34, anker="Unterschrift", anker_x=0.1, anker_y=0.30, optional=True)])
    m, hinweise = masken(v, [seite(0, box(0, 0.1, 0.9, "Ergebnis"))], extra=[])
    assert m[0].kaesten == [(0.1, 0.1, 0.2, 0.2)]
    assert [(h["seite"], h.get("art"), h.get("kasten")) for h in hinweise] == [(None, "beschriftung_nirgends", 1)]
