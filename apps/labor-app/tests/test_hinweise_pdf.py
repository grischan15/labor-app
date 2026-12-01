"""PDF path: every check point can be accepted (hard ones only when confirmed), the final check before writing is a
check point bound to the image hash, and the leak search no longer reads compressed image bytes (synthetic only)."""
import re
from datetime import date

import numpy as np
import pytest
from PIL import Image

from labor_app import db
from labor_app.kunden import claude_ordner
from labor_app.pipeline import leck, pdfweg
from labor_app.pipeline import schwaerzen as sw
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.funde import BEFUNDDATUM, NAME_FEHLT, PROBENDATUM, SCHWAERZ_TREFFER, ZUORDNUNG
from labor_app.pipeline.schwaerzung import SchwaerzVorlage, speichern
from labor_app.pipeline.vorlage import Feld
from test_pdfweg import WAHR, alle_ansehen, bericht, conn, lehr_seiten, vorlage_f  # noqa: F401 (fixtures)

PATIENT = "0|kasten|0"  # patient block on page 1 (name and birth date below it)


def _offen(z, hart=None):
    return [f for f in z["funde"] if f["status"] == "offen" and (hart is None or f["hart"] == hart)]


def _protokoll(pfade, did) -> str:
    pfad = v.dokument_ordner(pfade, did) / pdfweg.PROTOKOLL
    return pfad.read_text(encoding="utf-8") if pfad.is_file() else ""


def _kunde(vorname: str, nachname: str = "Quaderwolkig", geburt: date = date(1971, 6, 23)) -> db.Kunde:
    return db.Kunde("K-2026-0001", vorname, nachname, geburt, "w", "2026-01-01")


# ---------------------------------------------------------------- part A: leak search without image bytes

def _rausch_pdf(tmp_path, seed: int):
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, size=(400, 300, 3), dtype=np.uint8)
    png = tmp_path / f"rausch_{seed}.png"
    Image.fromarray(arr).save(png, dpi=(200, 200))
    ziel = tmp_path / f"rausch_{seed}.pdf"
    sw.pdf_bauen([png], ziel, dpi=200)
    return ziel


def _name_nur_in_bilddaten(pfad) -> str | None:
    """A 3-letter word that occurs inside the image stream bytes, but nowhere else in the file."""
    roh = pfad.read_bytes()
    start = roh.index(b"/Subtype /Image")
    daten_start = roh.index(b"stream\n", start) + len(b"stream\n")
    daten_ende = roh.index(b"endstream", daten_start)
    rest = (roh[:daten_start] + roh[daten_ende:]).decode("latin-1").lower()
    for m in re.finditer(rb"(?=([A-Za-z]{3}))", roh[daten_start:daten_ende]):
        wort = m.group(1).decode("ascii")
        if wort.lower() not in rest:
            return wort.capitalize()
    return None


def test_inhalt_ignoriert_bild_bytes(tmp_path):
    for seed in range(20):
        ziel = _rausch_pdf(tmp_path, seed)
        name = _name_nur_in_bilddaten(ziel)
        if name:
            break
    else:
        pytest.skip("no 3-letter word in the noise bytes")
    kunde = _kunde(name)
    # The raw bytes really contain the name (old reading would have found it by chance).
    assert leck.treffer(ziel.read_bytes().decode("latin-1"), [("Name", name)]) == ["Name"]
    assert name.lower() not in leck.inhalt(ziel).lower()
    assert leck.pdf_pruefen(ziel, kunde) == []


def _pdf_roh(objekte: list[bytes], info: bytes | None = None) -> bytes:
    """Tiny hand-written PDF from object bodies (object n = index n - 1), optional info dictionary."""
    aus = bytearray(b"%PDF-1.4\n")
    offsets = []
    alle = list(objekte) + ([info] if info else [])
    for nr, obj in enumerate(alle, start=1):
        offsets.append(len(aus))
        aus += b"%d 0 obj\n" % nr + obj + b"\nendobj\n"
    xref = len(aus)
    aus += b"xref\n0 %d\n0000000000 65535 f \n" % (len(alle) + 1)
    aus += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    info_ref = b" /Info %d 0 R" % len(alle) if info else b""
    aus += b"trailer\n<< /Size %d /Root 1 0 R%s >>\nstartxref\n%d\n%%%%EOF\n" % (len(alle) + 1, info_ref, xref)
    return bytes(aus)


def _seite_mit(inhalt: bytes, bild: bytes = b"\x00" * 12) -> list[bytes]:
    return [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources << /XObject << /Im0 5 0 R >> >> "
        b"/Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(inhalt) + inhalt + b"\nendstream",
        b"<< /Type /XObject /Subtype/Image /Width 2 /Height 2 /ColorSpace /DeviceRGB /BitsPerComponent 8 "
        b"/Length %d >>\nstream\n" % len(bild) + bild + b"\nendstream",
    ]


def test_inhalt_findet_metadaten_und_textstreams(tmp_path):
    kunde = _kunde("Zorabel")
    info = tmp_path / "info.pdf"
    info.write_bytes(_pdf_roh(_seite_mit(b"q Q"), info=b"<< /Title (Zorabel) >>"))
    assert "Name" in leck.pdf_pruefen(info, kunde)
    text = tmp_path / "text.pdf"
    text.write_bytes(_pdf_roh(_seite_mit(b"% Zorabel\nq Q")))
    assert "Name" in leck.pdf_pruefen(text, kunde)
    # The same value inside the image stream only is not searched; the stream dictionary still is.
    bild = tmp_path / "bild.pdf"
    bild.write_bytes(_pdf_roh(_seite_mit(b"q Q", bild=b"xxZorabelxx")))
    assert leck.pdf_pruefen(bild, kunde) == []
    assert "Name" in leck.pdf_pruefen(tmp_path / "info.pdf", kunde)


# ---------------------------------------------------------------- part C: hard hits acceptable

def test_geburtsdatum_treffer_akzeptierbar_nur_mit_bestaetigung(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten, patient=False), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    harte = _offen(pdfweg.zustand(pfade, did), hart=True)
    assert harte and all(f["art"] == SCHWAERZ_TREFFER and f["ausnahme_moeglich"] for f in harte)
    geburt = [f for f in harte if f["rolle"] == "Geburtsdatum"]
    assert geburt and all("Ist kein Kundendatum" in f["meldung"] for f in geburt)
    with pytest.raises(ValueError, match="bestätige"):
        pdfweg.ausnahme_setzen(pfade, conn, did, geburt[0]["schluessel"])
    assert pdfweg.zustand(pfade, did)["ausnahmen"] == []
    for f in harte:
        pdfweg.ausnahme_setzen(pfade, conn, did, f["schluessel"], bestaetigt=True)
    z = pdfweg.zustand(pfade, did)
    assert not _offen(z, hart=True)
    assert all(f["status"] == "ausnahme" for f in z["funde"] if f["art"] == SCHWAERZ_TREFFER)
    log = _protokoll(pfade, did)
    assert f"ausnahme {geburt[0]['schluessel']}" in log
    assert kunde.nachname not in log and "14.03.1979" not in log


# ---------------------------------------------------------------- part D: locked areas

def test_gesperrte_flaeche_nur_mit_bestaetigung_aus(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    assert not _offen(pdfweg.zustand(pfade, did), hart=True)
    with pytest.raises(ValueError, match="Bestätige"):
        pdfweg.flaeche_schalten(pfade, conn, did, PATIENT)
    assert pdfweg.zustand(pfade, did)["aus_bestaetigt"] == []
    pdfweg.flaeche_schalten(pfade, conn, did, PATIENT, bestaetigt=True)
    z = pdfweg.zustand(pfade, did)
    assert z["aus_bestaetigt"] == [PATIENT]
    f = next(f for f in pdfweg.flaechen(pfade, did)[0] if f["schluessel"] == PATIENT)
    assert f["gesperrt"] is True and f["an"] is False
    # Now visible: the final check reports the hit, which has to be accepted on its own.
    harte = _offen(z, hart=True)
    assert harte and all(f["art"] == SCHWAERZ_TREFFER and f["seite"] == 0 for f in harte)
    assert f"flaeche {PATIENT} aus (bestaetigt)" in _protokoll(pfade, did)
    # Switching it back on needs no confirmation.
    pdfweg.flaeche_schalten(pfade, conn, did, PATIENT)
    z = pdfweg.zustand(pfade, did)
    assert z["aus_bestaetigt"] == [] and not _offen(z, hart=True)


def test_alter_zustand_ohne_neue_felder_laedt(pfade, conn, lehr_seiten):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    pfad = v.dokument_ordner(pfade, did) / pdfweg.ZUSTAND
    import json
    roh = json.loads(pfad.read_text(encoding="utf-8"))
    roh.pop("aus_bestaetigt")
    roh.pop("schluss")
    pfad.write_text(json.dumps(roh), encoding="utf-8")
    z = pdfweg.zustand(pfade, did)
    assert z["aus_bestaetigt"] == [] and z["schluss"] == []
    assert alle_ansehen(pfade, conn, did) == "bereit"


# ---------------------------------------------------------------- part B: final check becomes a check point

def test_schlusspruefung_wird_fund_und_akzeptanz_gilt_nur_fuer_hash_und_art(pfade, conn, lehr_seiten, monkeypatch):
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    assert alle_ansehen(pfade, conn, did) == "bereit"
    anonym = claude_ordner(pfade, kunde.kunden_id) / "anonym"
    gefunden = ["Name"]
    monkeypatch.setattr(pdfweg.leck, "pdf_pruefen", lambda pfad, k: list(gefunden))

    with pytest.raises(v.FreigabeGesperrt, match="Nichts wurde geschrieben"):
        pdfweg.freigeben(pfade, conn, did)
    assert list(anonym.iterdir()) == []
    z = pdfweg.zustand(pfade, did)
    assert z["status"] == "pruefen" and z["ausgabe"] is None
    (fund,) = [f for f in z["funde"] if f["art"] == pdfweg.SCHLUSSPRUEFUNG]
    assert fund["hart"] and fund["ausnahme_moeglich"] and fund["status"] == "offen" and fund["seite"] is None
    assert fund["schluessel"] == f"schlusspruefung|Name|{z['bilder_hash']}"
    assert "Nichts wurde geschrieben" in fund["meldung"] and kunde.nachname not in fund["meldung"]
    with pytest.raises(ValueError):
        pdfweg.fund_bestaetigen(pfade, conn, did, fund["schluessel"])
    with pytest.raises(ValueError):
        pdfweg.ausnahme_setzen(pfade, conn, did, fund["schluessel"])
    assert pdfweg.ausnahme_setzen(pfade, conn, did, fund["schluessel"], bestaetigt=True) == "bereit"
    assert f"ausnahme {fund['schluessel']}" in _protokoll(pfade, did)

    # Accepted: risk "hoch", the release needs the confirmation of the risk window.
    with pytest.raises(pdfweg.RisikoBestaetigen):
        pdfweg.freigeben(pfade, conn, did)
    # Another kind still blocks, nothing written.
    gefunden[:] = ["Name", "Geburtsdatum"]
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did, bestaetigt_risiko=True)
    assert list(anonym.iterdir()) == []
    z = pdfweg.zustand(pfade, did)
    schluss = {f["rolle"]: f["status"] for f in z["funde"] if f["art"] == pdfweg.SCHLUSSPRUEFUNG}
    assert schluss == {"Name": "ausnahme", "Geburtsdatum": "offen"}

    # Repainting changes the image hash: the old check points disappear, the old acceptance no longer applies.
    pdfweg.kasten_hinzufuegen(pfade, conn, did, {"seite": 1, "x0": 0.1, "y0": 0.8, "x1": 0.2, "y1": 0.85})
    z = pdfweg.zustand(pfade, did)
    assert not [f for f in z["funde"] if f["art"] == pdfweg.SCHLUSSPRUEFUNG]
    alle_ansehen(pfade, conn, did)
    gefunden[:] = ["Name"]
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.freigeben(pfade, conn, did)
    z = pdfweg.zustand(pfade, did)
    (neu,) = [f for f in z["funde"] if f["art"] == pdfweg.SCHLUSSPRUEFUNG]
    assert neu["status"] == "offen" and neu["schluessel"] != fund["schluessel"]
    pdfweg.ausnahme_setzen(pfade, conn, did, neu["schluessel"], bestaetigt=True)
    ziel = pdfweg.freigeben(pfade, conn, did, bestaetigt_risiko=True)
    assert ziel.is_file() and pdfweg.zustand(pfade, did)["status"] == "freigegeben"


# ---------------------------------------------------------------- soft points stay soft

def test_weiche_punkte_nie_hart(pfade, conn, lehr_seiten):
    # Other customer: name missing in the report, birth date differs from the one in the report.
    speichern(vorlage_f(lehr_seiten), pfade.schwaerz_vorlagen)
    anders = {**WAHR["labor_f"]["kunde"], "vorname": "Ottilie", "nachname": "Brennesselweg",
              "geburtsdatum": "1980-01-01"}
    did, _ = bericht(pfade, conn, kunde=anders)
    pdfweg.vorbereiten(pfade, conn, did)
    offen = _offen(pdfweg.zustand(pfade, did))
    arten = {f["art"] for f in offen}
    # Name missing and birth date differs: one stop point "kein Beleg" (no separate NAME_FEHLT).
    assert ZUORDNUNG in arten and NAME_FEHLT not in arten
    assert all(not f["hart"] for f in offen)
    for f in offen:  # the differing birth date only with the explicit confirmation of the window
        with pytest.raises(ValueError):
            pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])
        pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"], bestaetigt=True)
    assert alle_ansehen(pfade, conn, did) == "bereit"


def test_weiche_punkte_fehlende_daten(pfade, conn, lehr_seiten):
    # Template whose fields are never found: no birth date, no sample date, no report date.
    basis = vorlage_f(lehr_seiten)
    vorlage = SchwaerzVorlage(name=basis.name, labor=basis.labor, signatur=basis.signatur,
                              felder=[Feld("probendatum", "Gibt es nicht A"), Feld("geburtsdatum", "Gibt es nicht B"),
                                      Feld("befunddatum", "Gibt es nicht C")],
                              kaesten=basis.kaesten)
    speichern(vorlage, pfade.schwaerz_vorlagen)
    did, _ = bericht(pfade, conn)
    pdfweg.vorbereiten(pfade, conn, did)
    offen = _offen(pdfweg.zustand(pfade, did))
    arten = {f["art"] for f in offen}
    assert {PROBENDATUM, BEFUNDDATUM, ZUORDNUNG} <= arten
    assert all(not f["hart"] for f in offen)
    for f in offen:
        if f["art"] == PROBENDATUM:  # never without a date: typed at the check point
            pdfweg.probendatum_eintragen(pfade, conn, did, "03.01.2026")
        else:
            pdfweg.fund_bestaetigen(pfade, conn, did, f["schluessel"])
    assert alle_ansehen(pfade, conn, did) == "bereit"
