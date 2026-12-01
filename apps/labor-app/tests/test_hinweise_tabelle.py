"""Table path: every hard check point can be accepted consciously (only with confirmation, bound to unchanged content,
per report only); the final check before writing becomes a check point `schlusspruefung`. All data synthetic."""
import json
import shutil
from datetime import date

import pytest

from conftest import HEUTE, SYNTH_DIR
from labor_app import db
from labor_app.kunden import claude_ordner, neuer_kunde
from labor_app.pipeline import grafik
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.funde import (BEFUNDDATUM, ECHTWERT, GRAFIK, PROBENDATUM, SCHLUSSPRUEFUNG, ZUORDNUNG,
                                      Fund)
from labor_app.pipeline.pruefpunkt_text import knoepfe, satz
from test_grafik import FakeOcr, boxen, dokument, grafik_funde, kunde_anlegen, rest_bestaetigen, vorlage


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


@pytest.fixture
def mit_vorlagen(pfade):
    for p in (SYNTH_DIR / "vorlagen").glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    return pfade


def _pdf(stamm):
    return (SYNTH_DIR / f"{stamm}.pdf").read_bytes()


def _funde(pfade, doc, art=None):
    return [f for f in v.zustand_laden(pfade, doc)["funde"] if art is None or f.art == art]


def _weiche_bestaetigen(pfade, conn, doc):
    for _ in range(100):
        offen = [f for f in _funde(pfade, doc) if f.status == "offen" and not f.hart]
        if not offen:
            return
        v.fund_bestaetigen(pfade, conn, doc, offen[0].schluessel)
    raise AssertionError("Pruefpunkte nehmen kein Ende")


def _ausgaben(pfade):
    return [p for p in pfade.claude_arbeit.rglob("*") if p.is_file()]


def _ferritin(pfade, conn, labor: str | None = None):
    """Customer whose surname is a parameter name: hard ECHTWERT check points in the table."""
    k = neuer_kunde(pfade, conn, "Erika", "Ferritin", date(1981, 8, 12), "w", HEUTE)
    doc = v.importieren(pfade, conn, k.kunden_id, _pdf("labor_a_basis"))
    if labor is not None:
        roh = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
        roh["labor"] = labor
        v.vorlage_anwenden(pfade, conn, doc, roh, speichern=False)
    return k, doc


def _echtwerte_akzeptieren(pfade, conn, doc):
    for f in _funde(pfade, doc, ECHTWERT):
        if f.status == "offen":
            v.fund_akzeptieren(pfade, conn, doc, f.schluessel, bestaetigt=True)


# ---------------------------------------------------------------- echtwert


def test_echtwert_nur_mit_bestaetigung_akzeptierbar(mit_vorlagen, conn):
    pfade = mit_vorlagen
    _, doc = _ferritin(pfade, conn)
    harte = _funde(pfade, doc, ECHTWERT)
    assert harte and all(f.hart and f.status == "offen" for f in harte)
    with pytest.raises(ValueError, match="bestätige"):
        v.fund_akzeptieren(pfade, conn, doc, harte[0].schluessel)
    assert v._roh_laden(pfade, doc).get("ausnahmen", []) == []
    v.fund_akzeptieren(pfade, conn, doc, harte[0].schluessel, bestaetigt=True)
    f = next(f for f in _funde(pfade, doc, ECHTWERT) if f.schluessel == harte[0].schluessel)
    assert f.status == "ausnahme"
    # the vault protocol names kind and key, never the value
    protokoll = (v.dokument_ordner(pfade, doc) / v.PROTOKOLL).read_text(encoding="utf-8")
    assert "ausnahme" in protokoll and ECHTWERT in protokoll and "Ferritin" not in protokoll


def test_echtwert_akzeptanz_gilt_nur_fuer_unveraenderten_zellentext(mit_vorlagen, conn):
    pfade = mit_vorlagen
    _, doc = _ferritin(pfade, conn)
    f = _funde(pfade, doc, ECHTWERT)[0]
    v.fund_akzeptieren(pfade, conn, doc, f.schluessel, bestaetigt=True)
    roh = v._roh_laden(pfade, doc)
    # same key, other cell text (hash differs): the check point is open again
    roh["ausnahmen"] = [a.rsplit("|", 1)[0] + "|0000000000000000" for a in roh["ausnahmen"]]
    v._roh_speichern(pfade, doc, roh)
    v._neu_pruefen(pfade, conn, doc)
    assert next(x for x in _funde(pfade, doc, ECHTWERT) if x.schluessel == f.schluessel).status == "offen"
    # changing the cell text by a correction leaves an open check point
    v.fund_akzeptieren(pfade, conn, doc, f.schluessel, bestaetigt=True)
    v.zelle_korrigieren(pfade, conn, doc, f.zeile, f.rolle, "Ferritin gesamt")
    assert any(x.status == "offen" for x in _funde(pfade, doc, ECHTWERT))


def test_freigabe_mit_akzeptiertem_echtwert_schreibt(mit_vorlagen, conn):
    pfade = mit_vorlagen
    _, doc = _ferritin(pfade, conn)
    _echtwerte_akzeptieren(pfade, conn, doc)
    _weiche_bestaetigen(pfade, conn, doc)
    ziel = v.freigeben(pfade, conn, doc)
    assert ziel.is_file() and "Ferritin" in ziel.read_text(encoding="utf-8")


def test_nicht_akzeptierte_zweite_art_sperrt_und_wird_pruefpunkt(mit_vorlagen, conn):
    pfade = mit_vorlagen
    _, doc = _ferritin(pfade, conn, labor="Erika Labor")  # first name in the Markdown, not in a table cell
    _echtwerte_akzeptieren(pfade, conn, doc)
    _weiche_bestaetigen(pfade, conn, doc)
    assert db.dokument_laden(conn, doc).status == "bereit"
    with pytest.raises(v.FreigabeGesperrt, match="Prüfpunkt"):
        v.freigeben(pfade, conn, doc)
    assert not _ausgaben(pfade)
    assert db.dokument_laden(conn, doc).status == "pruefen"
    (s,) = _funde(pfade, doc, SCHLUSSPRUEFUNG)
    assert s.hart and s.status == "offen" and s.zeile is None and s.seite is None
    assert "Vorname" in s.meldung and "Erika" not in s.meldung
    assert "Nachname" not in s.meldung  # covered by the accepted table cells
    assert [k["aktion"] for k in knoepfe(s)] == ["akzeptieren_hart"]
    assert satz(s) and "Erika" not in satz(s)
    with pytest.raises(ValueError):
        v.fund_akzeptieren(pfade, conn, doc, s.schluessel)
    assert v.fund_akzeptieren(pfade, conn, doc, s.schluessel, bestaetigt=True) == "bereit"
    assert v.freigeben(pfade, conn, doc).is_file()
    protokoll = (v.dokument_ordner(pfade, doc) / v.PROTOKOLL).read_text(encoding="utf-8")
    assert "schlusspruefung|Vorname|" in protokoll and "Erika" not in protokoll


def test_schlusspruefung_akzeptanz_nur_fuer_art_und_inhalt(mit_vorlagen, conn, monkeypatch):
    pfade = mit_vorlagen
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    doc = v.importieren(pfade, conn, k.kunden_id, _pdf("labor_a_basis"))
    assert db.dokument_laden(conn, doc).status == "bereit"
    gefunden = ["Nachname"]
    monkeypatch.setattr(v, "echtwerte_im_text", lambda text, kunde: list(gefunden))
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, doc)
    (s,) = _funde(pfade, doc, SCHLUSSPRUEFUNG)
    v.fund_akzeptieren(pfade, conn, doc, s.schluessel, bestaetigt=True)
    assert [f.status for f in _funde(pfade, doc, SCHLUSSPRUEFUNG)] == ["ausnahme"]
    # accepting "Nachname" does not let "Geburtsdatum" through
    gefunden[:] = ["Nachname", "Geburtsdatum"]
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, doc)
    assert not _ausgaben(pfade)
    offen = [f for f in _funde(pfade, doc, SCHLUSSPRUEFUNG) if f.status == "offen"]
    assert len(offen) == 1 and "Geburtsdatum" in offen[0].meldung
    # changed content: the acceptance no longer applies, the old check points vanish
    gefunden[:] = ["Nachname"]
    zeile = next(i for i, z in enumerate(v.zustand_laden(pfade, doc)["zeilen"]) if not z.entfernt)
    v.zeile_entfernen(pfade, conn, doc, zeile)
    assert _funde(pfade, doc, SCHLUSSPRUEFUNG) == []
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, doc)
    assert not _ausgaben(pfade)
    (neu,) = _funde(pfade, doc, SCHLUSSPRUEFUNG)
    assert neu.status == "offen"
    v.fund_akzeptieren(pfade, conn, doc, neu.schluessel, bestaetigt=True)
    assert v.freigeben(pfade, conn, doc).is_file()


# ---------------------------------------------------------------- graphic


def test_harter_grafik_fund_akzeptierbar(pfade, conn, monkeypatch):
    monkeypatch.setattr(grafik, "ocr_lesen", FakeOcr("Erika Musterfrau", "0 10 20"))
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage())
    rest_bestaetigen(pfade, conn, did)
    (hart,) = [f for f in grafik_funde(pfade, did) if f.hart]
    assert [k_["aktion"] for k_ in knoepfe(hart)][-1] == "akzeptieren_hart"
    with pytest.raises(ValueError):
        v.fund_akzeptieren(pfade, conn, did, hart.schluessel)
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, did)
    assert v.fund_akzeptieren(pfade, conn, did, hart.schluessel, bestaetigt=True) == "bereit"
    ziel = v.freigeben(pfade, conn, did)
    assert ziel.is_file() and (ziel.parent / f"{ziel.stem}_grafik_1.png").is_file()
    protokoll = (v.dokument_ordner(pfade, did) / v.PROTOKOLL).read_text(encoding="utf-8")
    assert GRAFIK in protokoll and "Musterfrau" not in protokoll and "Erika" not in protokoll


def test_grafik_akzeptanz_gilt_nur_fuer_dasselbe_bild(pfade, conn, monkeypatch):
    monkeypatch.setattr(grafik, "ocr_lesen", FakeOcr("Erika Musterfrau"))
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage())
    rest_bestaetigen(pfade, conn, did)
    (hart,) = [f for f in grafik_funde(pfade, did) if f.hart]
    v.fund_akzeptieren(pfade, conn, did, hart.schluessel, bestaetigt=True)
    # a cover over the first bar changes the image: same check point, but open again
    v.auswerten(pfade, conn, did, vorlage(abdeckungen=[[0.1, 0.3, 0.25, 0.9]]))
    (neu,) = [f for f in grafik_funde(pfade, did) if f.hart]
    assert neu.schluessel == hart.schluessel and neu.status == "offen"
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, did)
    assert not list((claude_ordner(pfade, k.kunden_id) / "anonym").glob("*"))


def test_grafik_name_erst_bei_freigabe_wird_schlusspruefung(pfade, conn, monkeypatch):
    fake = FakeOcr("0 10 20")
    monkeypatch.setattr(grafik, "ocr_lesen", fake)
    k = kunde_anlegen(pfade, conn)
    did = dokument(pfade, conn, k, [boxen(0)])
    v.auswerten(pfade, conn, did, vorlage())
    rest_bestaetigen(pfade, conn, did)
    fake.texte = ["Musterfrau"]
    with pytest.raises(v.FreigabeGesperrt):
        v.freigeben(pfade, conn, did)
    assert not list((claude_ordner(pfade, k.kunden_id) / "anonym").glob("*"))
    (s,) = _funde(pfade, did, SCHLUSSPRUEFUNG)
    assert "Nachname" in s.meldung and s.status == "offen"
    v.fund_akzeptieren(pfade, conn, did, s.schluessel, bestaetigt=True)
    assert v.freigeben(pfade, conn, did).is_file()


# ---------------------------------------------------------------- buttons and soft points


def test_knoepfe_akzeptieren_hart_nur_fuer_harte_funde():
    hart = Fund(ECHTWERT, "m", zeile=1, rolle="parameter", hart=True)
    assert knoepfe(hart)[-1] == {"aktion": "akzeptieren_hart", "text": "Akzeptieren", "schritt": None}
    assert knoepfe(Fund(GRAFIK, "m", hart=True))[-1]["aktion"] == "akzeptieren_hart"
    assert knoepfe(Fund(SCHLUSSPRUEFUNG, "m", hart=True)) == [knoepfe(hart)[-1]]
    weich = [Fund(ZUORDNUNG, "Geburtsdatum passt nicht"), Fund(PROBENDATUM, "m"), Fund(BEFUNDDATUM, "m"),
             Fund(GRAFIK, "m", regel="grafik|format|b0"), Fund(ECHTWERT, "m", zeile=1, rolle="wert")]
    for f in weich:
        assert "akzeptieren_hart" not in [k["aktion"] for k in knoepfe(f)]


def test_weiche_punkte_bleiben_weich(mit_vorlagen, conn):
    """Birth date missing or different, sample/report date missing: soft, confirmable, never accepted as hard."""
    pfade = mit_vorlagen
    k = neuer_kunde(pfade, conn, "Max", "Testmann", date(1975, 2, 3), "m", HEUTE)  # other birth date
    doc = v.importieren(pfade, conn, k.kunden_id, _pdf("labor_a_basis"))
    roh = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    roh["felder"] = [{"rolle": "probendatum", "anker": "Gibt-es-nicht"},
                     {"rolle": "geburtsdatum", "anker": "Gibt-es-auch-nicht"},
                     {"rolle": "befunddatum", "anker": "Befundausgang"}]
    v.vorlage_anwenden(pfade, conn, doc, roh, speichern=False)
    arten = {f.art for f in _funde(pfade, doc)}
    assert {ZUORDNUNG, PROBENDATUM, BEFUNDDATUM} <= arten
    k2 = neuer_kunde(pfade, conn, "Max", "Testmann", date(1975, 2, 3), "m", HEUTE)
    doc2 = v.importieren(pfade, conn, k2.kunden_id, _pdf("labor_a_basis"))
    abweichend = [f for f in _funde(pfade, doc2, ZUORDNUNG)]
    assert abweichend
    for d, funde in ((doc, [f for f in _funde(pfade, doc) if f.art in (ZUORDNUNG, PROBENDATUM, BEFUNDDATUM)]),
                     (doc2, abweichend)):
        for f in funde:
            assert not f.hart
            with pytest.raises(ValueError):
                v.fund_akzeptieren(pfade, conn, d, f.schluessel, bestaetigt=True)
            v.fund_bestaetigen(pfade, conn, d, f.schluessel)
    assert db.dokument_laden(conn, doc2).status == "bereit"


def test_alter_zustand_ohne_neue_felder_laedt(mit_vorlagen, conn):
    pfade = mit_vorlagen
    _, doc = _ferritin(pfade, conn)
    roh = v._roh_laden(pfade, doc)
    roh.pop("ausnahmen", None)
    roh.pop("schluss", None)
    roh.pop("grafik_hashes", None)
    v._roh_speichern(pfade, doc, roh)
    assert v._neu_pruefen(pfade, conn, doc) == "pruefen"
    _echtwerte_akzeptieren(pfade, conn, doc)
    assert all(f.status == "ausnahme" for f in _funde(pfade, doc, ECHTWERT))
