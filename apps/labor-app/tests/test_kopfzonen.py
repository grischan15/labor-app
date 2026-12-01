"""Per-page header zones and `nach_vorherigem` on the synthetic report labor_e (header on every other page, the same
table header in two table sections, separated by a graphic page)."""
import dataclasses
import json

import pytest

from labor_app.pipeline.extract import seiten_extrahieren
from labor_app.pipeline.tabelle import _grenzen, extrahieren, wert_von
from labor_app.pipeline.vorlage import Vorlage, kopf_je_seite

from conftest import SYNTH_DIR

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))["labor_e"]


@pytest.fixture(scope="module")
def seiten(tmp_path_factory):
    return seiten_extrahieren(SYNTH_DIR / "labor_e.pdf", tmp_path_factory.mktemp("labor_e"))


@pytest.fixture
def vorlage() -> Vorlage:
    return Vorlage.from_dict(json.loads((SYNTH_DIR / "vorlagen" / "labor_e.json").read_text(encoding="utf-8")))


def ergebnisse(ex):
    return [z for z in ex.zeilen if z.art == "ergebnis" and not z.entfernt]


def alle_texte(ex) -> str:
    return " ".join(c.text for z in ex.zeilen for c in z.zellen.values())


def test_kopf_nur_auf_seiten_mit_beschriftung(seiten, vorlage):
    assert len(seiten) == 5
    kopf = kopf_je_seite(vorlage, seiten)
    assert kopf[0] > 0 and kopf[2] > 0 and kopf[4] > 0
    assert vorlage.seitenkopf_bis == 0.0
    assert kopf[1] == vorlage.seitenkopf_bis and kopf[3] == vorlage.seitenkopf_bis


def test_erste_zone_schneidet_folgeseiten_nicht(seiten, vorlage):
    erste, folge = vorlage.kopfzonen
    assert (erste.anker, folge.anker, erste.seiten, folge.seiten) == ("Patient", "Patient", "erste", "folge")
    nur_erste = kopf_je_seite(dataclasses.replace(vorlage, kopfzonen=[erste]), seiten)
    assert nur_erste[0] > 0 and nur_erste[2] == 0.0 and nur_erste[4] == 0.0
    kopf = kopf_je_seite(vorlage, seiten)
    nur_folge = kopf_je_seite(dataclasses.replace(vorlage, kopfzonen=[folge]), seiten)
    assert nur_folge[0] == 0.0
    assert kopf[2] == nur_folge[2] and 0 < kopf[2] < kopf[0]
    # The page-3 label lies within the tolerance of the page-1 zone: only `seiten` keeps that zone off page 3.
    ueberall = dataclasses.replace(vorlage, kopfzonen=[dataclasses.replace(erste, seiten="alle"), folge])
    assert kopf_je_seite(ueberall, seiten)[2] > kopf[2]


def test_seite_ohne_kopf_verliert_keine_zeile(seiten, vorlage):
    ex = extrahieren(vorlage, seiten)
    zeilen = ergebnisse(ex)
    assert [(z.zellen["parameter"].text, wert_von(z).zahl_text) for z in zeilen] == \
        [(r["parameter"], r["wert"]) for r in WAHR["zeilen"]]
    seite_je_zeile = [z.seite for z in zeilen]
    assert (seite_je_zeile.count(0), seite_je_zeile.count(1), seite_je_zeile.count(3)) == (8, 6, 5)
    # the topmost result row of page 2 and page 4 (no header there)
    assert zeilen[8].seite == 1 and zeilen[8].zellen["parameter"].text == WAHR["zeilen"][8]["parameter"]
    assert zeilen[14].seite == 3 and zeilen[14].zellen["parameter"].text == WAHR["zeilen"][14]["parameter"]
    assert [f.meldung for f in ex.funde] == []


def test_kein_name_in_zeilen(seiten, vorlage):
    ex = extrahieren(vorlage, seiten)
    texte = alle_texte(ex).lower()
    for pii in WAHR["pii"]:
        assert pii.lower() not in texte, pii
    absaetze = [z.zellen["text"].text for z in ex.zeilen if z.art == "text"]
    for erste_zeile in WAHR["textseiten"]:
        assert any(erste_zeile in t for t in absaetze), erste_zeile
    # Without the zones the short header of pages 3 and 5 would be content: the test above really checks them.
    ohne = alle_texte(extrahieren(dataclasses.replace(vorlage, kopfzonen=[]), seiten)).lower()
    assert WAHR["kunde"]["nachname"].lower() in ohne


def test_zweiter_tabellenbereich_nach_dem_ersten(seiten, vorlage):
    assert vorlage.bereiche[1].nach_vorherigem and vorlage.bereiche[0].start_anker == vorlage.bereiche[1].start_anker
    ex = extrahieren(vorlage, seiten)
    zweite = [z for z in ergebnisse(ex) if z.abschnitt == 1]
    assert len(zweite) == 5 and min(z.seite for z in zweite) == 3
    erste = [z for z in ergebnisse(ex) if z.abschnitt == 0]
    assert len(erste) == 14 and max(z.seite for z in erste) == 1
    boxen = [b for z in ex.zeilen for c in z.zellen.values() for b in c.boxen]
    assert len(boxen) == len(set(boxen))
    namen = [z.zellen["parameter"].text for z in ergebnisse(ex)]
    assert len(namen) == len(set(namen))
    assert not any("kommt mehrmals vor" in f.meldung for f in ex.funde)


def test_ohne_nach_vorherigem_bleibt_alt(seiten, vorlage):
    zweiter = dataclasses.replace(vorlage.bereiche[1], nach_vorherigem=False)
    alle = sorted((b for s in seiten for b in s.boxes), key=lambda b: (b.seite, b.yc))
    kopf = kopf_je_seite(vorlage, seiten)

    def start(ab=None):
        return _grenzen(alle, vorlage, zweiter.start_anker, zweiter.start_anker_x, zweiter.x0, zweiter.x1,
                        zweiter.ende_anker, kopf=kopf, ab=ab).start.seite

    # The start search is unchanged without `ab`: the first match (page 1) wins.
    assert start() == 0
    ende_erster = _grenzen(alle, vorlage, vorlage.bereiche[0].start_anker, vorlage.bereiche[0].start_anker_x, 0.0,
                           1.0, vorlage.bereiche[0].ende_anker, kopf=kopf).ende
    assert start((ende_erster.seite, ende_erster.y0)) == 3
    # A section without the flag starts at the first match, as before.
    allein = ergebnisse(extrahieren(dataclasses.replace(vorlage, bereiche=[zweiter]), seiten))
    assert len(allein) == 19 and min(z.seite for z in allein) == 0
    # The flag on the first section has nothing to refer to and changes nothing.
    mit_flag = dataclasses.replace(vorlage, bereiche=[vorlage.bereiche[1]])
    assert extrahieren(mit_flag, seiten).zeilen == extrahieren(dataclasses.replace(vorlage, bereiche=[zweiter]),
                                                               seiten).zeilen
    # Whole template without the flag: consumption by the first table still keeps every row exactly once.
    alt = dataclasses.replace(vorlage, bereiche=[vorlage.bereiche[0], zweiter, vorlage.bereiche[2]])
    zeilen = ergebnisse(extrahieren(alt, seiten))
    assert [z.zellen["parameter"].text for z in zeilen] == [r["parameter"] for r in WAHR["zeilen"]]


def test_erste_zone_nicht_gefunden_ist_pruefpunkt(seiten, vorlage):
    assert not any("Briefkopf" in f.meldung for f in extrahieren(vorlage, seiten).funde)
    erste, folge = vorlage.kopfzonen
    fehlt = dataclasses.replace(vorlage, kopfzonen=[dataclasses.replace(erste, anker="Versichertennummer"), folge])
    funde = extrahieren(fehlt, seiten).funde
    assert len(funde) == 1
    assert "Briefkopf" in funde[0].meldung and "Das geht NICHT an Claude" in funde[0].meldung
