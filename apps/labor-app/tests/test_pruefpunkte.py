import json
import re
from datetime import date

import pytest

from labor_app import db
from labor_app.kunden import neuer_kunde
from labor_app.pipeline import pruefpunkte as pp
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.funde import (BEFUNDDATUM, BEREICH, ECHTWERT, EINHEIT, FLAG, FORMAT, OCR_UNSICHER,
                                      PROBENDATUM, VOLLSTAENDIGKEIT, ZEICHEN, ZUORDNUNG, Fund)
from labor_app.pipeline.pruefung import plausibilitaet
from labor_app.pipeline.tabelle import AUSGABE_ROLLEN, Zeile, Zelle, extrahieren
from labor_app.pipeline.vorlage import Ausschluss, Kopfzone, Vorlage

from conftest import HEUTE, SYNTH_DIR
from test_tabelle import bx, ergebnis, kopfzeile, seite, vorlage

VORLAGE_A = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))


def _ohne_tabelle(regel: str) -> str:
    return re.sub(r"\|[tb]\d+$", "", regel)


def _regel_ok(regel: str) -> bool:
    return bool(pp.REGEL_MUSTER.fullmatch(regel)) and not re.search(r"\d", _ohne_tabelle(regel))


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


@pytest.fixture
def dokument(pfade, conn):
    (pfade.vorlagen / "labor_a_basis.json").write_text(json.dumps(VORLAGE_A), encoding="utf-8")
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    return v.importieren(pfade, conn, k.kunden_id, (SYNTH_DIR / "labor_a_basis.pdf").read_bytes())


def _vorlage_mit(**aenderung) -> dict:
    d = json.loads(json.dumps(VORLAGE_A))
    for k, wert in aenderung.items():
        d[k] = wert
    return d


def _ende_kaputt() -> dict:
    d = _vorlage_mit()
    d["bereiche"][0]["ende_anker"] = ["Gibtsnicht"]
    return d


def test_regelmuster_mit_parameter_id():
    assert pp.REGEL_MUSTER.fullmatch(pp.mit_parameter(pp.EINHEIT_UNGEWOEHNLICH, "vitamin_d_25oh"))
    assert pp.REGEL_MUSTER.fullmatch("einheit|ungewoehnlich|t3")
    assert pp.REGEL_MUSTER.fullmatch(pp.mit_tabelle(pp.EINHEIT_SAMMEL, 2))
    assert not pp.REGEL_MUSTER.fullmatch("einheit|ungewoehnlich|Ferritin 48")
    assert pp._tabelle_von("einheit|ungewoehnlich|t3") is None


# --- groups -----------------------------------------------------------------------------------------------------------

def test_gruppe_je_art():
    faelle = [
        (Fund(OCR_UNSICHER, "m", zeile=0), pp.GRUPPE_BERICHT),
        (Fund(ZEICHEN, "m", zeile=0), pp.GRUPPE_BERICHT),
        (Fund(EINHEIT, "m", zeile=0), pp.GRUPPE_BERICHT),
        (Fund(FLAG, "m", zeile=0), pp.GRUPPE_BERICHT),
        (Fund(FORMAT, "m", zeile=0), pp.GRUPPE_BERICHT),
        (Fund(VOLLSTAENDIGKEIT, "leerer Wert"), pp.GRUPPE_BERICHT),
        (Fund(ZUORDNUNG, "passt nicht"), pp.GRUPPE_BERICHT),
        (Fund(ECHTWERT, "m", hart=True), pp.GRUPPE_BERICHT),
        (Fund(ECHTWERT, "m", hart=True, regel="bereich|start_fehlt|t0"), pp.GRUPPE_BERICHT),
        (Fund(BEREICH, "m", regel="bereich|start_fehlt|t0"), pp.GRUPPE_VORLAGE),
        (Fund(VOLLSTAENDIGKEIT, "m", regel="struktur|text_ausserhalb|t1"), pp.GRUPPE_VORLAGE),
        (Fund(VOLLSTAENDIGKEIT, "m", regel=pp.AUSSERHALB_BEREICH), pp.GRUPPE_VORLAGE),
        (Fund(PROBENDATUM, "m", regel=pp.DATUM_PROBENDATUM), pp.GRUPPE_VORLAGE),
        (Fund(BEFUNDDATUM, "m", regel=pp.DATUM_BEFUNDDATUM), pp.GRUPPE_VORLAGE),
        (Fund(ZUORDNUNG, "m", regel=pp.KEIN_GEBURTSDATUM), pp.GRUPPE_VORLAGE),
        (Fund(EINHEIT, "m", regel="einheit|sammel|t0"), pp.GRUPPE_VORLAGE),
    ]
    for f, erwartet in faelle:
        assert pp.gruppe(f) == erwartet, f
        assert pp.akzeptierbar(f) == (erwartet == pp.GRUPPE_VORLAGE)
    # Old state files lack the field.
    alt = Fund(BEREICH, "m").to_dict()
    del alt["regel"]
    assert Fund.from_dict(alt).regel is None
    f = Fund(BEREICH, "m", regel="bereich|briefkopf_fehlt")
    assert Fund.from_dict(f.to_dict()) == f


# --- rule keys at the source --------------------------------------------------------------------------------------------

def test_regel_ohne_werte(pfade, conn, dokument):
    # Table level: missing end, text outside the columns, number from an ignored column, missing exclusion, letterhead.
    boxen = kopfzeile(0.20) + ergebnis("Glucose", "112", "mg/dl", "74 - 100", 0.23) + [
        bx("4711", 0.76, 0.23, w=0.05), bx("Rest", 0.99, 0.23, w=0.005)]
    vl = vorlage()
    vl.ausschluesse = [Ausschluss("Patient", "Patientin Name", [])]
    vl.kopfzonen = [Kopfzone("Laborkopf", 0.02, 0.1, "erste")]
    ex = extrahieren(vl, [seite(boxen)])
    regeln = {f.regel for f in ex.funde}
    assert {"bereich|ende_fehlt|t0", "struktur|text_ausserhalb|t0", "struktur|ignorierte_spalte|t0",
            pp.AUSSCHLUSS_FEHLT, pp.BRIEFKOPF_FEHLT} <= regeln
    # Document level: dates and birth date not found, end text missing.
    d = _ende_kaputt()
    d["felder"] = [{"rolle": "probendatum", "anker": "Gibtsnicht"}, {"rolle": "geburtsdatum", "anker": "Auchnicht"},
                   {"rolle": "befunddatum", "anker": "Ebensowenig"}]
    v.vorlage_anwenden(pfade, conn, dokument, d, speichern=False)
    funde = v.zustand_laden(pfade, dokument)["funde"]
    assert {pp.DATUM_PROBENDATUM, pp.DATUM_BEFUNDDATUM, pp.KEIN_GEBURTSDATUM, "bereich|ende_fehlt|t0"} <= \
        {f.regel for f in funde}
    for f in ex.funde + funde:
        if f.art in (BEREICH, PROBENDATUM, BEFUNDDATUM):
            assert f.regel, f
        if f.regel:
            assert _regel_ok(f.regel), f.regel
            assert not f.hart
    # Value check points never carry a rule key.
    assert not [f for f in funde if f.zeile is not None and f.regel]


# --- accepted rules -----------------------------------------------------------------------------------------------------

def test_akzeptierte_regel_bestaetigt_nur_passende():
    funde = [Fund(BEREICH, "a", regel="bereich|werte_nach_ende|t0"),
             Fund(BEREICH, "b", regel="bereich|werte_nach_ende|t1"),
             Fund(ECHTWERT, "c", hart=True, regel="bereich|werte_nach_ende|t0"),
             Fund(FORMAT, "d", zeile=0)]
    erg = pp.akzeptierte_anwenden(funde, [], ["bereich|werte_nach_ende|t0"])
    assert [f.status for f in erg] == ["bestaetigt", "offen", "offen", "offen"]


def test_akzeptierte_regel_wirkt_im_dokument(pfade, conn, dokument):
    d = _ende_kaputt()
    v.vorlage_anwenden(pfade, conn, dokument, d, speichern=False)
    (f,) = [f for f in v.zustand_laden(pfade, dokument)["funde"] if f.regel == "bereich|ende_fehlt|t0"]
    assert f.status == "offen"
    d["akzeptiert"] = ["bereich|ende_fehlt|t0"]
    v.vorlage_anwenden(pfade, conn, dokument, d, speichern=False)
    (f,) = [f for f in v.zustand_laden(pfade, dokument)["funde"] if f.regel == "bereich|ende_fehlt|t0"]
    assert f.status == "bestaetigt"


def _zeilen(einheiten: list[str], abschnitt: int = 0, y0: float = 0.2) -> list[Zeile]:
    zeilen = []
    for i, e in enumerate(einheiten):
        y = y0 + i * 0.02
        zellen = {r: Zelle() for r in AUSGABE_ROLLEN}
        zellen["parameter"] = Zelle(f"Para{chr(65 + i)}", [bx("p", 0.06, y)])
        zellen["wert"] = Zelle("5.0", [bx("5.0", 0.39, y)])
        zellen["einheit"] = Zelle(e, [bx(e, 0.51, y)] if e else [])
        zellen["kommentar"] = Zelle()
        zeilen.append(Zeile("ergebnis", zellen, abschnitt))
    return zeilen


def test_sammel_einheit():
    zeilen = _zeilen(["quatsch"] + [""] * 9)
    funde = plausibilitaet(zeilen)
    einzel = [f for f in funde if f.art == EINHEIT]
    assert len(einzel) == 10  # 9 missing + 1 unknown
    erg = pp.sammel_einheit(funde, zeilen)
    sammel = [f for f in erg if f.regel == "einheit|sammel|t0"]
    assert len(sammel) == 1
    erste = next(f for f in einzel if f.zeile == 1)
    assert (sammel[0].art, sammel[0].seite, sammel[0].bbox) == (EINHEIT, erste.seite, erste.bbox)
    rest = [f for f in erg if f.art == EINHEIT and f.regel is None]
    assert [f.zeile for f in rest] == [0]  # the unknown unit stays single
    # 5 of 10 without unit: singles stay.
    zeilen = _zeilen(["mg/dl"] * 5 + [""] * 5)
    funde = plausibilitaet(zeilen)
    erg = pp.sammel_einheit(funde, zeilen)
    assert not [f for f in erg if f.regel]
    assert len([f for f in erg if f.art == EINHEIT]) == 5


def test_sammel_akzeptiert_entfernt_einzelne():
    zeilen = _zeilen(["mg/dl"] * 5 + [""] * 5) + _zeilen([""] * 2, abschnitt=1, y0=0.6)
    funde = pp.sammel_einheit(plausibilitaet(zeilen), zeilen)
    erg = pp.akzeptierte_anwenden(funde, zeilen, ["einheit|sammel|t0"])
    assert len([f for f in funde if f.art == EINHEIT and f.zeile is not None]) == 5  # below the threshold in t0
    # The 5 singles of t0 are gone. Table 1 reaches the threshold on its own: its collection is not accepted and stays open.
    assert [(f.regel, f.status) for f in erg if f.art == EINHEIT] == [("einheit|sammel|t1", "offen")]
    # Above the threshold the accepted collection itself is shown as confirmed.
    zeilen = _zeilen([""] * 10)
    erg = pp.akzeptierte_anwenden(pp.sammel_einheit(plausibilitaet(zeilen), zeilen), zeilen, ["einheit|sammel|t0"])
    assert [(f.regel, f.status) for f in erg if f.art == EINHEIT] == [("einheit|sammel|t0", "bestaetigt")]


# --- checking without side effects, confirmations survive -----------------------------------------------------------

def test_funde_trocken_ohne_nebenwirkung(pfade, conn, dokument):
    pfad = v.dokument_ordner(pfade, dokument) / "zustand.json"
    vorher, status = pfad.read_bytes(), db.dokument_laden(conn, dokument).status
    funde = v.funde_trocken(pfade, conn, dokument, Vorlage.from_dict(_ende_kaputt()))
    assert "bereich|ende_fehlt|t0" in {f.regel for f in funde}
    assert pfad.read_bytes() == vorher
    assert db.dokument_laden(conn, dokument).status == status


def test_bestaetigung_bleibt_bei_neuanwendung(pfade, conn, dokument):
    def ende_fund():
        return next(f for f in v.zustand_laden(pfade, dokument)["funde"] if f.regel == "bereich|ende_fehlt|t0")

    v.vorlage_anwenden(pfade, conn, dokument, _ende_kaputt(), speichern=False)
    v.fund_bestaetigen(pfade, conn, dokument, ende_fund().schluessel)
    assert ende_fund().status == "bestaetigt"
    v.vorlage_anwenden(pfade, conn, dokument, _ende_kaputt(), speichern=False)
    assert ende_fund().status == "bestaetigt"
    # The key vanishes with the right template and lapses: it is open again when it comes back.
    v.vorlage_anwenden(pfade, conn, dokument, _vorlage_mit(), speichern=False)
    assert not [f for f in v.zustand_laden(pfade, dokument)["funde"] if f.regel == "bereich|ende_fehlt|t0"]
    v.vorlage_anwenden(pfade, conn, dokument, _ende_kaputt(), speichern=False)
    assert ende_fund().status == "offen"


# --- template field -----------------------------------------------------------------------------------------------------

def test_vorlage_akzeptiert_rundreise_und_validierung():
    alt = Vorlage.from_dict(VORLAGE_A)  # old template JSON without the field
    assert alt.akzeptiert == [] and alt.validieren() == []
    gut = Vorlage.from_dict(_vorlage_mit(akzeptiert=["bereich|werte_nach_ende|t0", "einheit|sammel|t1",
                                                     "datum|befunddatum"]))
    assert gut.validieren() == []
    assert Vorlage.from_dict(gut.to_dict()) == gut
    for falsch in (["bereich|x|12|3"], ["Ferritin 18 passt so"], ["bereich|start_fehlt|t0", "BEREICH|x"]):
        fehler = Vorlage.from_dict(_vorlage_mit(akzeptiert=falsch)).validieren()
        assert fehler
        assert not [m for m in fehler if any(x in m for x in falsch)]  # entry never echoed
    with pytest.raises(ValueError):
        Vorlage.from_dict(_vorlage_mit(akzeptiert="bereich|start_fehlt|t0"))
