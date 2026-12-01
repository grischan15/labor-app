"""PDF path per report: preview, check points, release (synthetic `labor_f` only)."""
import hashlib
import json
import shutil
from dataclasses import asdict, replace
from datetime import date

import pytest
from PIL import Image

from conftest import HEUTE, SYNTH_DIR
from labor_app import db
from labor_app.kunden import claude_ordner, neuer_kunde
from labor_app.pipeline import leck, pdfweg
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.boxes import beginnt_mit
from labor_app.pipeline.extract import seiten_extrahieren, seiten_laden
from labor_app.pipeline.funde import BESCHRIFTUNG_FEHLT, SCHWAERZ_TREFFER, ZUORDNUNG
from labor_app.pipeline.schwaerzung import Kasten, SchwaerzVorlage, alle_laden, dateiname, speichern
from labor_app.pipeline.vorlage import Feld

WAHR = json.loads((SYNTH_DIR / "wahrheit.json").read_text(encoding="utf-8"))
LABOR = "Testlabor Ampelhausen"


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


@pytest.fixture(scope="module")
def lehr_seiten(tmp_path_factory):
    """Reading of labor_f.pdf the template is taught on (like the wizard would)."""
    return seiten_extrahieren(SYNTH_DIR / "labor_f.pdf", tmp_path_factory.mktemp("lehr"))


def _box(seite, anker):
    return next(b for b in seite.boxes if beginnt_mit(b.text, anker))


def vorlage_f(seiten, patient: bool = True, name: str = LABOR, signatur: list[str] | None = None) -> SchwaerzVorlage:
    """Patient block box hanging on "Patient(in):", header line of the follow pages, box on the physician line."""
    p0, p1 = seiten[0], seiten[1]
    pat, geb, arzt = _box(p0, "Patient(in)"), _box(p0, "Geburtsdatum"), _box(p0, "Befundender Arzt")
    kopf = _box(p1, "Patient(in)")
    kaesten = []
    if patient:
        kaesten.append(Kasten(0.05, pat.y0 - 0.012, 0.66, geb.y1 + 0.008, seiten="erste", anker="Patient(in):",
                              anker_x=pat.x0, anker_y=pat.y0))
    kaesten.append(Kasten(0.0, kopf.y0 - 0.012, 1.0, kopf.y1 + 0.012, seiten="folge", anker="Patient(in):",
                          anker_x=kopf.x0, anker_y=kopf.y0))
    kaesten.append(Kasten(max(0.0, arzt.x0 - 0.01), arzt.y0 - 0.008, 0.7, arzt.y1 + 0.008, seiten="erste",
                          anker="Befundender Arzt:", anker_x=arzt.x0, anker_y=arzt.y0))
    return SchwaerzVorlage(name=name, labor=LABOR, signatur=signatur or [LABOR],
                           felder=[Feld("probendatum", "Probennahme"), Feld("geburtsdatum", "Geburtsdatum")],
                           kaesten=kaesten)


def bericht(pfade, conn, stamm: str = "labor_f", kunde: dict | None = None) -> tuple[str, db.Kunde]:
    k = kunde or WAHR[stamm.removesuffix("_scan")]["kunde"]
    kd = neuer_kunde(pfade, conn, k["vorname"], k["nachname"], date.fromisoformat(k["geburtsdatum"]),
                     k["geschlecht"], HEUTE)
    return v.importieren(pfade, conn, kd.kunden_id, (SYNTH_DIR / f"{stamm}.pdf").read_bytes()), kd


def alle_ansehen(pfade, conn, dokument_id) -> str:
    status = ""
    for nr in range(pdfweg.zustand(pfade, dokument_id)["seiten"]):
        status = pdfweg.seite_angesehen(pfade, conn, dokument_id, nr)
    return status


def _offen(z, hart=None):
    return [f for f in z["funde"] if f["status"] == "offen" and (hart is None or f["hart"] == hart)]


def test_ohne_vorlage_status_vorlage_fehlt(pfade, conn):
    did, _ = bericht(pfade, conn)
    assert db.dokument_laden(conn, did).status == "vorlage_fehlt"  # table path: no table template either
    assert pdfweg.zustand(pfade, did)["status"] == "vorlage_fehlt"
    assert pdfweg.zustand(pfade, did)["vorlage"] is None
    assert pdfweg.vorbereiten(pfade, conn, did) == "vorlage_fehlt"
    assert not list(v.dokument_ordner(pfade, did).glob("geschwaerzt_*.png"))
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)


def test_zwei_vorlagen_mehrdeutig(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten, name="Ampel A"), pfade.schwaerz_vorlagen)
    speichern(vorlage_f(lehr_seiten, name="Ampel B"), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "vorlage_mehrdeutig"
    assert pdfweg.zustand(pfade, did)["vorlage"] is None
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)


def test_vorschau_bilder_und_status(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"
    ordner = v.dokument_ordner(pfade, did)
    assert (ordner / "geschwaerzt_1.png").is_file() and (ordner / "geschwaerzt_2.png").is_file()
    z = pdfweg.zustand(pfade, did)
    assert z["status"] == "pruefen" and z["seiten"] == 2
    assert _offen(z) == []  # pages not looked at are no check point, they only block the release
    assert z["angesehen"] == [] and z["bilder_hash"]
    assert z["vorlage"]["name"] == LABOR
    assert z["kontrolle"]["codes"][0], "QR code on page 1 must be found and blacked out automatically"


def test_vorschau_speichert_codes_und_flaechen(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    z = pdfweg.zustand(pfade, did)
    assert z["aus"] == [] and z["code_antwort"] == {}
    (qr, *_) = z["kontrolle"]["codes"][0]
    assert qr["sicher"] is True and qr["art"] == "qr" and len(qr["rechteck"]) == 4
    seiten = pdfweg.flaechen(pfade, did)
    assert len(seiten) == 2 and all(seiten)
    assert {"0|kasten|0", "0|kasten|1", "0|code|0", "1|kasten|0"} <= {f["schluessel"] for s in seiten for f in s}
    assert all(set(f) == {"schluessel", "art", "rechteck", "an", "gesperrt", "verdacht"} for s in seiten for f in s)
    assert all(f["an"] for s in seiten for f in s)
    assert all("flaeche" in f for f in z["funde"])


def test_freigabe_nur_nach_vorschau_und_allen_seiten(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)  # no preview yet
    pdfweg.vorbereiten(pfade, conn, did)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    assert pdfweg.seite_angesehen(pfade, conn, did, 0) == "pruefen"
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    assert pdfweg.seite_angesehen(pfade, conn, did, 1) == "bereit"
    anonym = claude_ordner(pfade, kunde.kunden_id) / "anonym"
    assert list(anonym.iterdir()) == []
    ziel = pdfweg.freigeben(pfade, conn, did)
    assert ziel == anonym / f"{kunde.kunden_id}_2026-10-09_01.pdf" and ziel.is_file()
    assert [p.name for p in anonym.iterdir()] == [ziel.name]
    z = pdfweg.zustand(pfade, did)
    assert z["status"] == "freigegeben" and z["ausgabe"] == ziel.name
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    with pytest.raises(ValueError):
        pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 0, "x0": 0.1, "y0": 0.5, "x1": 0.2, "y1": 0.6})
    assert db.dokument_laden(conn, did).status == "vorlage_fehlt"  # table path untouched


def test_seite_angesehen_ungueltig(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    with pytest.raises(ValueError):
        pdfweg.seite_angesehen(pfade, conn, did, 0)  # no preview yet
    pdfweg.vorbereiten(pfade, conn, did)
    with pytest.raises(ValueError):
        pdfweg.seite_angesehen(pfade, conn, did, 2)


def test_freigabe_lehnt_veraenderte_bilder_ab(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    assert alle_ansehen(pfade, conn, did) == "bereit"
    bild_pfad = v.dokument_ordner(pfade, did) / "geschwaerzt_1.png"
    with Image.open(bild_pfad) as b:
        bild = b.convert("RGB")
    bild.paste((255, 255, 255), (0, 0, bild.width // 2, bild.height // 2))
    bild.save(bild_pfad)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    assert list((claude_ordner(pfade, kunde.kunden_id) / "anonym").iterdir()) == []


def test_aenderung_leert_angesehen(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    alle_ansehen(pfade, conn, did)
    hash1 = pdfweg.zustand(pfade, did)["bilder_hash"]
    assert pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.5, "x1": 0.3,
                                                        "y1": 0.55}) == "pruefen"
    z = pdfweg.zustand(pfade, did)
    assert z["angesehen"] == [0] and z["bilder_hash"] != hash1  # only the repainted page 2 must be looked at again
    assert len(z["extra"]) == 1 and z["extra"][0]["nur_seite"] == 1
    alle_ansehen(pfade, conn, did)
    assert pdfweg.kasten_entfernen(pfade, conn, did, 0) == "pruefen"
    z3 = pdfweg.zustand(pfade, did)
    assert z3["extra"] == [] and z3["angesehen"] == [0]
    with pytest.raises(ValueError):
        pdfweg.kasten_entfernen(pfade, conn, did, 0)
    with pytest.raises(ValueError):
        pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 0, "x0": 0.3, "y0": 0.5, "x1": 0.3, "y1": 0.6})
    with pytest.raises(ValueError):
        pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 5, "x0": 0.1, "y0": 0.5, "x1": 0.3, "y1": 0.6})


def test_freigabe_mit_name_wird_gefunden(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten, patient=False), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"
    z = pdfweg.zustand(pfade, did)
    harte = _offen(z, hart=True)
    assert harte and all(f["art"] == SCHWAERZ_TREFFER for f in harte)
    for f in harte:  # the message names the page, never the value
        assert f["seite"] == 0 and "Seite 1" in f["meldung"]
        assert kunde.nachname not in f["meldung"] and "14.03.1979" not in f["meldung"]
    nachname = [f for f in harte if f["rolle"] == "Nachname"]
    geburt = [f for f in harte if f["rolle"] == "Geburtsdatum"]
    assert nachname and geburt
    for f in geburt:  # acceptable, but only with explicit confirmation; never with "Passt so"
        assert f["ausnahme_moeglich"] is True
        with pytest.raises(ValueError):
            pdfweg.ausnahme_setzen(pfade, conn, did, f["schluessel"])
        with pytest.raises(ValueError):
            pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])
    with pytest.raises(ValueError):
        pdfweg.ausnahme_setzen(pfade, conn, did, "lesung|0|Nachname|0,0,0,0", bestaetigt=True)
    with pytest.raises(ValueError):
        pdfweg.ausnahme_setzen(pfade, conn, did, nachname[0]["schluessel"])
    pdfweg.ausnahme_setzen(pfade, conn, did, nachname[0]["schluessel"], bestaetigt=True)
    z = pdfweg.zustand(pfade, did)
    assert nachname[0]["schluessel"] in z["ausnahmen"]
    neu = next(f for f in z["funde"] if f["schluessel"] == nachname[0]["schluessel"])
    assert neu["status"] == "ausnahme"
    assert any(f["rolle"] == "Geburtsdatum" for f in _offen(z, hart=True))
    alle_ansehen(pfade, conn, did)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    # "Hier schwaerzen": a box over the birth date removes the hit.
    lesung = next(f for f in geburt if f["schluessel"].startswith("lesung|"))
    x0, y0, x1, y1 = lesung["bbox"]
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 0, "x0": x0 - 0.01, "y0": y0 - 0.005, "x1": x1 + 0.01,
                                                 "y1": y1 + 0.005})
    assert not any(f["rolle"] == "Geburtsdatum" for f in _offen(pdfweg.zustand(pfade, did), hart=True))


BERICHT_K = {"seite": 1, "x0": 0.1, "y0": 0.5, "x1": 0.3, "y1": 0.55}
BERICHT_K_GESPEICHERT = asdict(Kasten(0.1, 0.5, 0.3, 0.55, nur_seite=1))


def _dritte_seite(pfade, did) -> None:
    """Make the synthetic report three pages long: page 3 is a copy of page 2 (reading and image)."""
    ordner = v.dokument_ordner(pfade, did)
    pfad = ordner / "seiten.json"
    roh = json.loads(pfad.read_text(encoding="utf-8"))
    shutil.copy2(ordner / roh[1]["bild"], ordner / "seite_3_kopie.png")
    roh.append({**roh[1], "nr": 2, "bild": "seite_3_kopie.png"})
    pfad.write_text(json.dumps(roh), encoding="utf-8")


def _datei(pfade) -> dict:
    return json.loads((pfade.schwaerz_vorlagen / dateiname(LABOR)).read_text(encoding="utf-8"))


def test_assistent_vorschau_behaelt_bericht_kaesten(pfade, conn, lehr_seiten):
    """Boxes "only here" from the wizard survive the preview and the saving; the template file never gets them."""
    did, _ = bericht(pfade, conn)
    d = vorlage_f(lehr_seiten).to_dict()
    assert pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1", extra=[BERICHT_K]) == "pruefen"
    z = pdfweg.zustand(pfade, did)
    assert z["extra"] == [BERICHT_K_GESPEICHERT]
    assert any(f["art"] == "kasten" and f["an"] and f["rechteck"] == [0.1, 0.5, 0.3, 0.55]
               for f in pdfweg.flaechen(pfade, did)[1])
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1", extra=[])  # not the previewed report boxes
    assert pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1", extra=[BERICHT_K]) == "pruefen"
    datei = _datei(pfade)
    assert len(datei["kaesten"]) == len(d["kaesten"]) and all(k["nur_seite"] is None for k in datei["kaesten"])
    assert pdfweg.zustand(pfade, did)["extra"] == [BERICHT_K_GESPEICHERT]
    with pytest.raises(ValueError):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h2", extra=[{**BERICHT_K, "seite": 7}])


def test_uebernahme_kasten_seite2_folge(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    _dritte_seite(pfade, did)
    pdfweg.vorbereiten(pfade, conn, did)
    assert alle_ansehen(pfade, conn, did) == "bereit"
    erg = pdfweg.vorlage_kasten_uebernehmen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.6, "x1": 0.3,
                                                               "y1": 0.65, "seiten": "folge"})
    assert erg == {"status": "pruefen", "neu_ansehen": [1, 2], "umgestellt": False}
    z = pdfweg.zustand(pfade, did)
    assert z["angesehen"] == [0] and z["extra"] == []
    datei = _datei(pfade)
    assert len(datei["kaesten"]) == 4
    neu = datei["kaesten"][-1]
    assert neu["seiten"] == "folge" and neu["nur_seite"] is None and (neu["x0"], neu["y0"]) == (0.1, 0.6)
    assert pdfweg.gleiche_vorlage(z["vorlage"], datei)  # the report follows the saved template
    assert list((pfade.schwaerz_vorlagen / f"_alt_{date.today():%Y_%m_%d}").glob("*.json"))  # old one backed up
    assert len(alle_laden(pfade.schwaerz_vorlagen)) == 1


def test_uebernahme_auf_aktueller_datei(pfade, conn, lehr_seiten):
    """The report's copy is older than the file: the box is added to the current file, never to the old copy."""
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    neuer = vorlage_f(lehr_seiten)
    neuer.kaesten.append(Kasten(0.1, 0.85, 0.3, 0.9, seiten="alle"))  # box X, saved meanwhile from another report
    speichern(neuer, pfade.schwaerz_vorlagen)
    erg = pdfweg.vorlage_kasten_uebernehmen(pfade, conn, did, {"seite": 0, "x0": 0.1, "y0": 0.7, "x1": 0.3,
                                                               "y1": 0.75, "seiten": "erste"})
    assert erg["umgestellt"] is True
    datei = _datei(pfade)
    assert len(datei["kaesten"]) == 5
    assert any(k["y0"] == 0.85 and k["seiten"] == "alle" for k in datei["kaesten"])
    assert datei["kaesten"][-1]["y0"] == 0.7 and datei["kaesten"][-1]["seiten"] == "erste"
    assert pdfweg.gleiche_vorlage(pdfweg.zustand(pfade, did)["vorlage"], datei)


def test_uebernahme_fehler_kasten_bleibt_nur_hier(pfade, conn, lehr_seiten, monkeypatch):
    alt_pfad = speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    alt_text = alt_pfad.read_text(encoding="utf-8")
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    alle_ansehen(pfade, conn, did)

    def kaputt(*_a, **_k):
        raise ValueError("Die App koennte diesen Bericht danach nicht eindeutig einer Vorlage zuordnen.")
    monkeypatch.setattr(pdfweg, "_eindeutig", kaputt)
    with pytest.raises(ValueError, match="nur für diesen Bericht"):
        pdfweg.vorlage_kasten_uebernehmen(pfade, conn, did, {**BERICHT_K, "seiten": "folge"})
    assert alt_pfad.read_text(encoding="utf-8") == alt_text
    assert not (pfade.schwaerz_vorlagen / f"_alt_{date.today():%Y_%m_%d}").exists()
    z = pdfweg.zustand(pfade, did)
    assert z["extra"] == [BERICHT_K_GESPEICHERT] and len(z["vorlage"]["kaesten"]) == 3
    assert z["angesehen"] == [0]  # the page with the box must be looked at again
    with pytest.raises(ValueError):  # changing a template box fails the same way: old box stays, new one only here
        pdfweg.vorlage_kasten_aendern(pfade, conn, did, 2, {**BERICHT_K, "seite": 0, "seiten": "erste"})
    assert alt_pfad.read_text(encoding="utf-8") == alt_text
    assert len(pdfweg.zustand(pfade, did)["extra"]) == 2


def test_vorlage_kasten_aendern_ersetzt(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    erg = pdfweg.vorlage_kasten_aendern(pfade, conn, did, 2, {"seite": 0, "x0": 0.05, "y0": 0.8, "x1": 0.7,
                                                              "y1": 0.84, "seiten": "erste"})
    assert erg["umgestellt"] is False and 0 in erg["neu_ansehen"]
    datei = _datei(pfade)
    assert len(datei["kaesten"]) == 3 and datei["kaesten"][2]["y0"] == 0.8
    with pytest.raises(ValueError):
        pdfweg.vorlage_kasten_aendern(pfade, conn, did, 9, {**BERICHT_K, "seiten": "folge"})
    with pytest.raises(ValueError):
        pdfweg.vorlage_kasten_uebernehmen(pfade, conn, did, {**BERICHT_K, "seiten": "letzte"})


def test_kasten_hinzufuegen_nur_eigene_seite(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    aus = next(f for f in pdfweg.flaechen(pfade, did)[0] if f["art"] == "kasten" and not f["gesperrt"])
    pdfweg.flaeche_schalten(pfade, conn, did, aus["schluessel"])
    assert aus["schluessel"] in pdfweg.zustand(pfade, did)["aus"]
    pdfweg.kasten_hinzufuegen(pfade, conn, did, BERICHT_K)
    assert aus["schluessel"] in pdfweg.zustand(pfade, did)["aus"]  # page 1 keeps its switch
    assert not next(f for f in pdfweg.flaechen(pfade, did)[0] if f["schluessel"] == aus["schluessel"])["an"]
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {**BERICHT_K, "seite": 0})
    assert aus["schluessel"] not in pdfweg.zustand(pfade, did)["aus"]  # a box on page 1 resets page 1 (more black)


def test_auffrischen_nach_neuer_lesung(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    alle_ansehen(pfade, conn, did)
    assert pdfweg.auffrischen(pfade, conn, did) is False
    assert pdfweg.zustand(pfade, did)["angesehen"] == [0, 1]
    pfad = v.dokument_ordner(pfade, did) / "seiten.json"
    pfad.write_text(json.dumps(json.loads(pfad.read_text(encoding="utf-8")), indent=1), encoding="utf-8")
    assert pdfweg.auffrischen(pfade, conn, did) is True
    z = pdfweg.zustand(pfade, did)
    assert z["angesehen"] == [] and z["neu_gelesen"] is True and z["status"] == "pruefen"
    assert z["lesung_hash"] == hashlib.sha256(pfad.read_bytes()).hexdigest() and z["bilder_hash"]
    assert pdfweg.auffrischen(pfade, conn, did) is False


def test_bild_hashes(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    bilder = pdfweg._bild_pfade(pfade, did, 3)
    h = pdfweg._bild_hashes(bilder)
    assert h[0] == hashlib.sha256(bilder[0].read_bytes()).hexdigest() and h[1] and h[2] is None


def test_alte_aenderung_entfernt():
    assert not hasattr(pdfweg, "aenderung_speichern") and not hasattr(pdfweg, "MODI")
    assert not hasattr(pdfweg, "_als_vorlage")


def test_wizard_speichern_nur_nach_vorschau(pfade, conn, lehr_seiten):
    did, _ = bericht(pfade, conn)
    d = vorlage_f(lehr_seiten).to_dict()
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1")  # no preview at all
    assert pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1") == "pruefen"
    assert not list(pfade.schwaerz_vorlagen.glob("*.json"))
    assert (v.dokument_ordner(pfade, did) / "geschwaerzt_1.png").is_file()
    assert pdfweg.zustand(pfade, did)["vorschau_einteilung"] == "h1"
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h2")
    assert not list(pfade.schwaerz_vorlagen.glob("*.json"))
    pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1")
    assert (pfade.schwaerz_vorlagen / dateiname(LABOR)).is_file()
    ungueltig = {**d, "felder": []}
    with pytest.raises(ValueError):
        pdfweg.vorlage_einlernen(pfade, conn, did, ungueltig, False, "h3")


def test_falscher_kunde_zuordnung(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    anders = {**WAHR["labor_f"]["kunde"], "geburtsdatum": "1980-01-01"}
    did, _ = bericht(pfade, conn, kunde=anders)
    pdfweg.vorbereiten(pfade, conn, did)
    funde = _offen(pdfweg.zustand(pfade, did))
    assert any(f["art"] == ZUORDNUNG and not f["hart"] for f in funde)


def test_freigabe_ignoriert_namen_im_bilddatenstrom(pfade, conn, lehr_seiten, monkeypatch):
    """Compressed image data is not searched (random byte runs matched short names); what the images show is
    covered by the final checks A and B before the release."""
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    assert alle_ansehen(pfade, conn, did) == "bereit"
    echt_jpeg = pdfweg.sw._jpeg
    monkeypatch.setattr(pdfweg.sw, "_jpeg", lambda bild: echt_jpeg(bild) + f" {kunde.nachname} ".encode("latin-1"))
    ziel = pdfweg.freigeben(pfade, conn, did)
    assert ziel.is_file() and pdfweg.zustand(pfade, did)["schluss"] == []


def test_leckpruefung_findet_kurzen_namen_ausserhalb_der_bilddaten(pfade, conn, lehr_seiten, monkeypatch, tmp_path):
    """Short names outside the image data (here: a comment after the file end) are still found."""
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    kurz = replace(kunde, vorname="Li")
    ziel = tmp_path / "aus.pdf"
    pdfweg.sw.pdf_bauen(pdfweg._bild_pfade(pfade, did, 2), ziel, dpi=pdfweg.AUSGABE_DPI)
    assert leck.pdf_pruefen(ziel, kurz) == []
    ziel.write_bytes(ziel.read_bytes() + b"% Li\n")
    assert "Name" in leck.pdf_pruefen(ziel, kurz)


def test_wizard_speichern_nach_eigenem_kasten_gesperrt(pfade, conn, lehr_seiten):
    """A box of this report drawn after the wizard preview voids it: the saved template would not match. Removing
    the box again still needs a new preview of the layout."""
    did, _ = bericht(pfade, conn)
    d = vorlage_f(lehr_seiten).to_dict()
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1")
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.5, "x1": 0.3, "y1": 0.55})
    alle_ansehen(pfade, conn, did)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1")
    assert not list(pfade.schwaerz_vorlagen.glob("*.json"))
    pdfweg.kasten_entfernen(pfade, conn, did, 0)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1")
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1")
    pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1")
    assert (pfade.schwaerz_vorlagen / dateiname(LABOR)).is_file()


def test_beschriftung_aus_kundendaten_abgelehnt(pfade, conn, lehr_seiten):
    did, kunde = bericht(pfade, conn)
    gut = vorlage_f(lehr_seiten).to_dict()
    kasten = {**gut["kaesten"][0], "anker": f"{kunde.nachname}:"}
    for d in ({**gut, "kaesten": [kasten, *gut["kaesten"][1:]]},
              {**gut, "signatur": [LABOR, f"Herr {kunde.vorname} {kunde.nachname}"]},
              {**gut, "felder": [*gut["felder"], {"rolle": "befunddatum", "anker": kunde.nachname}]}):
        with pytest.raises(ValueError):
            pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1")
        assert not list(v.dokument_ordner(pfade, did).glob("geschwaerzt_*.png"))
    # A stored template with patient data as label is not used either.
    speichern(SchwaerzVorlage.from_dict({**gut, "kaesten": [kasten, *gut["kaesten"][1:]]}), pfade.schwaerz_vorlagen)
    with pytest.raises(ValueError):
        pdfweg.vorbereiten(pfade, conn, did)
    assert not list(v.dokument_ordner(pfade, did).glob("geschwaerzt_*.png"))


def test_uebernahme_ohne_vorlage_bericht_schreibt_nie(pfade, conn, lehr_seiten):
    """A report "Ohne Vorlage" (flag set by T6) never writes into the template folder."""
    alt_pfad = speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    alt_text = alt_pfad.read_text(encoding="utf-8")
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    z = pdfweg.zustand(pfade, did)
    z["ohne_vorlage"] = True
    pdfweg._speichern(pfade, did, z)
    with pytest.raises(ValueError):
        pdfweg.vorlage_kasten_uebernehmen(pfade, conn, did, {**BERICHT_K, "seiten": "folge"})
    assert alt_pfad.read_text(encoding="utf-8") == alt_text
    assert sorted(p.name for p in pfade.schwaerz_vorlagen.iterdir()) == [alt_pfad.name]


def test_beschriftung_fehlt_ist_pruefpunkt(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pfad = v.dokument_ordner(pfade, did) / "seiten.json"
    seiten = seiten_laden(pfad)
    roh = json.loads(pfad.read_text(encoding="utf-8"))
    for b in roh[1]["boxes"]:
        if beginnt_mit(b["text"], "Patient(in)"):
            b["text"] = "Pt."
    pfad.write_text(json.dumps(roh), encoding="utf-8")
    assert len(seiten_laden(pfad)[1].boxes) == len(seiten[1].boxes)
    pdfweg.vorbereiten(pfade, conn, did)
    funde = _offen(pdfweg.zustand(pfade, did))
    assert any(f["art"] == BESCHRIFTUNG_FEHLT and f["seite"] == 1 and not f["hart"] for f in funde)


def test_wizard_ersetzt_keine_gleichnamige_vorlage_eines_anderen_labors(pfade, conn, lehr_seiten):
    fremd = speichern(vorlage_f(lehr_seiten, signatur=["Ganz anderes Fiktivlabor"]), pfade.schwaerz_vorlagen)
    fremd_text = fremd.read_text(encoding="utf-8")
    did, _ = bericht(pfade, conn)
    d = vorlage_f(lehr_seiten).to_dict()
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1")
    with pytest.raises(ValueError, match="anderes Labor"):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1")
    assert fremd.read_text(encoding="utf-8") == fremd_text
    assert not any(p.name.startswith("_alt_") for p in pfade.schwaerz_vorlagen.iterdir())


def test_sicherung_laesst_alte_vorlage_aktiv_wenn_schreiben_scheitert(pfade, conn, lehr_seiten, monkeypatch):
    alt_pfad = speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    alt_text = alt_pfad.read_text(encoding="utf-8")
    did, _ = bericht(pfade, conn)
    d = vorlage_f(lehr_seiten).to_dict()
    pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1")

    def kaputt(*_a, **_k):
        raise OSError("Platte voll")
    monkeypatch.setattr(pdfweg.sz, "speichern", kaputt)
    with pytest.raises(OSError):
        pdfweg.vorlage_einlernen(pfade, conn, did, d, True, "h1")
    assert alt_pfad.read_text(encoding="utf-8") == alt_text


def _bild_stand(pfade, did, nr):
    p = v.dokument_ordner(pfade, did) / f"geschwaerzt_{nr + 1}.png"
    return p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()


def _kontrolle_zaehlen(monkeypatch) -> list[int]:
    """Spy on check A: returns the page numbers it ran for."""
    gelaufen: list[int] = []
    echt = pdfweg.sw.endkontrolle_a

    def spion(s, maske, kunde):
        gelaufen.append(s.nr)
        return echt(s, maske, kunde)
    monkeypatch.setattr(pdfweg.sw, "endkontrolle_a", spion)
    return gelaufen


def test_kasten_malt_nur_seine_seite_neu(pfade, conn, lehr_seiten, monkeypatch):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    seite1, seite2 = _bild_stand(pfade, did, 0), _bild_stand(pfade, did, 1)
    gelaufen = _kontrolle_zaehlen(monkeypatch)
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.5, "x1": 0.3, "y1": 0.55})
    assert gelaufen == [1]
    assert _bild_stand(pfade, did, 0) == seite1  # same file, not even rewritten
    assert _bild_stand(pfade, did, 1)[1] != seite2[1]
    gelaufen.clear()
    pdfweg.kasten_entfernen(pfade, conn, did, 0)
    assert gelaufen == [1]
    assert _bild_stand(pfade, did, 0) == seite1
    assert _bild_stand(pfade, did, 1)[1] == seite2[1]  # without the box page 2 looks like before


def test_angesehen_bleibt_fuer_andere_seiten(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    assert alle_ansehen(pfade, conn, did) == "bereit"
    assert pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.5, "x1": 0.3,
                                                        "y1": 0.55}) == "pruefen"
    assert pdfweg.zustand(pfade, did)["angesehen"] == [0]
    assert pdfweg.seite_angesehen(pfade, conn, did, 1) == "bereit"
    assert pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 0, "x0": 0.1, "y0": 0.9, "x1": 0.3,
                                                        "y1": 0.95}) == "pruefen"
    assert pdfweg.zustand(pfade, did)["angesehen"] == [1]


def test_endkontrolle_laeuft_fuer_geaenderte_seite(pfade, conn, lehr_seiten, monkeypatch):
    """Without the patient box the name is visible on page 1. Changes on page 2 keep these hits (results of the
    untouched page stay); covering and uncovering them on page 1 runs the checks there again."""
    speichern(vorlage_f(lehr_seiten, patient=False), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    vorher = [f["schluessel"] for f in _offen(pdfweg.zustand(pfade, did), hart=True)]
    assert vorher
    gelaufen = _kontrolle_zaehlen(monkeypatch)
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.5, "x1": 0.3, "y1": 0.55})
    assert gelaufen == [1]
    assert [f["schluessel"] for f in _offen(pdfweg.zustand(pfade, did), hart=True)] == vorher
    gelaufen.clear()
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 0, "x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 0.5})
    assert gelaufen == [0]
    assert not _offen(pdfweg.zustand(pfade, did), hart=True)
    gelaufen.clear()
    pdfweg.kasten_entfernen(pfade, conn, did, 1)
    assert gelaufen == [0]
    harte = _offen(pdfweg.zustand(pfade, did), hart=True)
    assert harte and all(f["art"] == SCHWAERZ_TREFFER and f["seite"] == 0 for f in harte)


def test_freigabe_prueft_hash_ueber_alle_seiten(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.5, "x1": 0.3, "y1": 0.55})
    z = pdfweg.zustand(pfade, did)
    assert z["bilder_hash"] == pdfweg._bilder_hash(pdfweg._bild_pfade(pfade, did, 2))
    assert alle_ansehen(pfade, conn, did) == "bereit"
    bild_pfad = v.dokument_ordner(pfade, did) / "geschwaerzt_1.png"  # the page that was NOT repainted
    with Image.open(bild_pfad) as b:
        bild = b.convert("RGB")
    bild.paste((255, 255, 255), (0, 0, bild.width // 2, bild.height // 2))
    bild.save(bild_pfad)
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    assert list((claude_ordner(pfade, kunde.kunden_id) / "anonym").iterdir()) == []


def test_teil_neuzeichnen_faellt_auf_alle_zurueck_wenn_vorschau_veraltet(pfade, conn, lehr_seiten, monkeypatch):
    """Fail closed: if the stored images do not match the stored hash any more, every page is painted again."""
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    (v.dokument_ordner(pfade, did) / "geschwaerzt_1.png").write_bytes(b"kaputt")
    gelaufen = _kontrolle_zaehlen(monkeypatch)
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.5, "x1": 0.3, "y1": 0.55})
    assert gelaufen == [0, 1]
    assert pdfweg.zustand(pfade, did)["bilder_hash"] == pdfweg._bilder_hash(pdfweg._bild_pfade(pfade, did, 2))


def test_ein_einziges_verbotene_werte(pfade):
    from labor_app.web.app import create_app
    assert create_app(pfade).state.verbotene_werte is pdfweg.verbotene_werte


def test_muster_freigabe_gesperrt(pfade, conn, lehr_seiten):
    from labor_app import kundenkreis
    k = WAHR["labor_f"]["kunde"]
    m = kundenkreis.muster_anlegen(conn, k["vorname"], k["nachname"], date.fromisoformat(k["geburtsdatum"]))
    did = v.importieren(pfade, conn, m.kunden_id, (SYNTH_DIR / "labor_f.pdf").read_bytes())
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    pdfweg.vorbereiten(pfade, conn, did)
    assert alle_ansehen(pfade, conn, did) == "bereit"  # the same report of a real customer could be released now
    with pytest.raises(v.FreigabeGesperrt) as e:
        pdfweg.freigeben(pfade, conn, did, bestaetigt_risiko=True)
    assert str(e.value) == kundenkreis.MUSTER_GESPERRT
    with pytest.raises(v.FreigabeGesperrt) as e:
        v.freigeben(pfade, conn, did)
    assert str(e.value) == kundenkreis.MUSTER_GESPERRT
    with pytest.raises(v.FreigabeGesperrt) as e:  # no boxes "only here" from the wizard either
        pdfweg.vorlage_einlernen(pfade, conn, did, vorlage_f(lehr_seiten).to_dict(), False, "h1", extra=[BERICHT_K])
    assert str(e.value) == kundenkreis.MUSTER_GESPERRT
    vorher = pdfweg.zustand(pfade, did)["extra"]
    with pytest.raises(v.FreigabeGesperrt) as e:
        pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 0, "x0": 0.1, "y0": 0.5, "x1": 0.2, "y1": 0.6})
    assert str(e.value) == kundenkreis.MUSTER_GESPERRT
    assert pdfweg.zustand(pfade, did)["extra"] == vorher
    assert pdfweg.zustand(pfade, did)["status"] != "freigegeben" and not pdfweg.zustand(pfade, did)["ausgabe"]
    assert [p for p in pfade.claude_arbeit.rglob("*") if p.is_file()] == []
    assert not (pfade.claude_arbeit / m.kunden_id).exists()
    # training the template stays possible: taking a box into it is no release
    erg = pdfweg.vorlage_kasten_uebernehmen(pfade, conn, did, {**BERICHT_K, "seiten": "folge"})
    assert erg["neu_ansehen"] == [1] and len(_datei(pfade)["kaesten"]) == 4
    assert [p for p in pfade.claude_arbeit.rglob("*") if p.is_file()] == []
