"""Template management: rename (file + DB + vault states, all or nothing), trash, restore, save checks."""
import json
import shutil
from datetime import date

import pytest

from conftest import HEUTE, SYNTH_DIR
from labor_app import db
from labor_app import vorlagen_verwaltung as vw
from labor_app.kunden import neuer_kunde
from labor_app.pipeline import pdfweg
from labor_app.pipeline import schwaerzung as sz
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline import vorlage as vl
from test_pdfweg import alle_ansehen, bericht, lehr_seiten, vorlage_f  # noqa: F401  (fixture re-export)

BASIS = "Labor A Basis"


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


def zwei_berichte(pfade, conn) -> list[str]:
    ids = []
    for nachname in ("Musterfrau", "Beispiel"):
        k = neuer_kunde(pfade, conn, "Erika", nachname, date(1981, 8, 12), "w", HEUTE)
        ids.append(v.importieren(pfade, conn, k.kunden_id, (SYNTH_DIR / "labor_a_basis.pdf").read_bytes()))
    return ids


def zustand_bytes(pfade, ids, datei="zustand.json") -> list[bytes]:
    return [(v.dokument_ordner(pfade, d) / datei).read_bytes() for d in ids]


def dateien(ordner) -> list[str]:
    return sorted(p.name for p in ordner.glob("*.json"))


def test_umbenennen_rundreise(mit_vorlagen, conn):
    pfade = mit_vorlagen
    ids = zwei_berichte(pfade, conn)
    assert [db.dokument_laden(conn, d).vorlage for d in ids] == [BASIS, BASIS]
    assert vw.nutzungen(conn, BASIS) == 2
    vw.umbenennen(pfade, conn, "tabelle", BASIS, "Labor A Neu")
    assert not (pfade.vorlagen / "labor_a_basis.json").exists()
    neu = json.loads((pfade.vorlagen / "labor_a_neu.json").read_text(encoding="utf-8"))
    assert neu["name"] == "Labor A Neu"
    for d in ids:
        assert db.dokument_laden(conn, d).vorlage == "Labor A Neu"
        assert v.zustand_laden(pfade, d)["vorlage"]["name"] == "Labor A Neu"
        v._neu_pruefen(pfade, conn, d)  # the next check must not bring back the old name
        assert db.dokument_laden(conn, d).vorlage == "Labor A Neu"
    assert vw.existiert(pfade, "tabelle", "Labor A Neu") and not vw.existiert(pfade, "tabelle", BASIS)
    assert vw.nutzungen(conn, "Labor A Neu") == 2 and vw.nutzungen(conn, BASIS) == 0
    assert v.auswerten(pfade, conn, ids[0]) == "bereit"  # "Neu auswerten" finds the renamed template
    assert db.dokument_laden(conn, ids[0]).vorlage == "Labor A Neu"


def test_umbenennen_auf_belegten_namen_aendert_nichts(mit_vorlagen, conn):
    pfade = mit_vorlagen
    ids = zwei_berichte(pfade, conn)
    vorher_dateien, vorher_zustand = dateien(pfade.vorlagen), zustand_bytes(pfade, ids)
    vorher_inhalt = (pfade.vorlagen / "labor_a_basis.json").read_bytes()
    for belegt in ("Labor B", "labor-b", "LABOR B"):  # same file name, case does not matter
        with pytest.raises(vw.VerwaltungsFehler) as e:
            vw.umbenennen(pfade, conn, "tabelle", BASIS, belegt)
        assert "Labor B" in str(e.value)
    assert dateien(pfade.vorlagen) == vorher_dateien
    assert (pfade.vorlagen / "labor_a_basis.json").read_bytes() == vorher_inhalt
    assert zustand_bytes(pfade, ids) == vorher_zustand
    assert [db.dokument_laden(conn, d).vorlage for d in ids] == [BASIS, BASIS]


def test_umbenennen_unbekannt_oder_leer(mit_vorlagen, conn):
    with pytest.raises(vw.VerwaltungsFehler):
        vw.umbenennen(mit_vorlagen, conn, "tabelle", "Gibt es nicht", "Irgendwas")
    with pytest.raises(vw.VerwaltungsFehler):
        vw.umbenennen(mit_vorlagen, conn, "tabelle", BASIS, "   ")
    with pytest.raises(vw.VerwaltungsFehler):
        vw.umbenennen(mit_vorlagen, conn, "falsch", BASIS, "X")


def test_fehler_beim_zustand_schreiben_rollt_alles_zurueck(mit_vorlagen, conn, monkeypatch):
    pfade = mit_vorlagen
    ids = zwei_berichte(pfade, conn)
    vorher_dateien, vorher_zustand = dateien(pfade.vorlagen), zustand_bytes(pfade, ids)
    echt = vw._zustand_schreiben
    aufrufe = []

    def kaputt(pfad, daten):
        aufrufe.append(pfad)
        if len(aufrufe) == 2:
            raise OSError("Datei gesperrt")
        echt(pfad, daten)

    monkeypatch.setattr(vw, "_zustand_schreiben", kaputt)
    with pytest.raises(vw.VerwaltungsFehler):
        vw.umbenennen(pfade, conn, "tabelle", BASIS, "Labor A Neu")
    assert len(aufrufe) == 2
    assert dateien(pfade.vorlagen) == vorher_dateien
    assert zustand_bytes(pfade, ids) == vorher_zustand
    assert [db.dokument_laden(conn, d).vorlage for d in ids] == [BASIS, BASIS]
    # a fresh connection sees the old names too (nothing committed)
    andere = db.verbinden(pfade.db)
    try:
        assert vw.nutzungen(andere, BASIS) == 2
    finally:
        andere.close()


def test_loeschen_in_papierkorb_bericht_bleibt_pruefbar(mit_vorlagen, conn):
    pfade = mit_vorlagen
    ids = zwei_berichte(pfade, conn)
    ziel = vw.loeschen(pfade, conn, "tabelle", BASIS)
    assert ziel.parent == pfade.vorlagen / "_papierkorb" and ziel.is_file()
    assert ziel.name.endswith("_labor_a_basis.json") and len(ziel.name) == len("JJJJMMTT_HHMMSS_labor_a_basis.json")
    assert not (pfade.vorlagen / "labor_a_basis.json").exists()
    assert BASIS not in [x.name for x in vl.alle_laden(pfade.vorlagen)]  # the trash is not loaded
    assert not vw.existiert(pfade, "tabelle", BASIS)
    assert db.dokument_laden(conn, ids[0]).vorlage == BASIS  # reports keep their copy and their name
    assert v._neu_pruefen(pfade, conn, ids[0]) == "bereit"
    assert v.freigeben(pfade, conn, ids[0]).is_file()
    eintraege = vw.papierkorb(pfade, "tabelle")
    assert [(e["datei"], e["name"]) for e in eintraege] == [(ziel.name, BASIS)]
    assert eintraege[0]["geloescht_am"]
    with pytest.raises(vw.VerwaltungsFehler):
        vw.loeschen(pfade, conn, "tabelle", BASIS)


def test_wiederherstellen_ohne_kollision(mit_vorlagen, conn):
    pfade = mit_vorlagen
    vorher = (pfade.vorlagen / "labor_a_basis.json").read_bytes()
    ziel = vw.loeschen(pfade, conn, "tabelle", BASIS)
    assert vw.wiederherstellen(pfade, "tabelle", ziel.name) == BASIS
    assert (pfade.vorlagen / "labor_a_basis.json").read_bytes() == vorher
    assert vw.papierkorb(pfade, "tabelle") == []


def test_wiederherstellen_mit_kollision(mit_vorlagen, conn):
    pfade = mit_vorlagen
    ziel = vw.loeschen(pfade, conn, "tabelle", BASIS)
    roh = json.loads(ziel.read_text(encoding="utf-8"))
    (pfade.vorlagen / "labor_a_basis.json").write_text(json.dumps(roh), encoding="utf-8")  # learned again
    besetzt = (pfade.vorlagen / "labor_a_basis.json").read_bytes()
    with pytest.raises(vw.VerwaltungsFehler):
        vw.wiederherstellen(pfade, "tabelle", ziel.name)
    assert ziel.is_file() and (pfade.vorlagen / "labor_a_basis.json").read_bytes() == besetzt
    with pytest.raises(vw.VerwaltungsFehler):
        vw.wiederherstellen(pfade, "tabelle", ziel.name, neuer_name="Labor-A-Basis")  # same file name
    assert vw.wiederherstellen(pfade, "tabelle", ziel.name, neuer_name="Labor A Alt") == "Labor A Alt"
    alt = json.loads((pfade.vorlagen / "labor_a_alt.json").read_text(encoding="utf-8"))
    assert alt["name"] == "Labor A Alt" and alt["bereiche"] == roh["bereiche"]
    assert (pfade.vorlagen / "labor_a_basis.json").read_bytes() == besetzt
    assert not ziel.exists()


def test_wiederherstellen_kein_pfad_ausbruch(mit_vorlagen, conn):
    pfade = mit_vorlagen
    (pfade.vorlagen / "x.json").write_text("{}", encoding="utf-8")
    vw.loeschen(pfade, conn, "tabelle", BASIS)
    for datei in ("../x.json", "..\\x.json", "x.json", "/x.json", "", "labor_b.json", "_papierkorb/../x.json"):
        with pytest.raises(vw.VerwaltungsFehler):
            vw.wiederherstellen(pfade, "tabelle", datei)


def test_speichern_pruefen_alle_faelle(pfade):
    roh = json.loads((SYNTH_DIR / "vorlagen" / "labor_a_basis.json").read_text(encoding="utf-8"))
    (pfade.vorlagen / "labor_a.json").write_text(json.dumps({**roh, "name": "Labor A"}), encoding="utf-8")
    assert vw.speichern_pruefen(pfade, "tabelle", "Labor Z", None) == "neu"
    assert vw.speichern_pruefen(pfade, "tabelle", "Labor A", "Labor A") == "aktualisieren"
    assert vw.speichern_pruefen(pfade, "tabelle", "Labor Z", "Labor A") == "umbenennen_oder_kopie"
    assert vw.speichern_pruefen(pfade, "tabelle", "Labor A", None) == "ersetzen_oder_anderer_name"
    assert vw.speichern_pruefen(pfade, "tabelle", "Labor-A", None) == "ersetzen_oder_anderer_name"
    assert vw.speichern_pruefen(pfade, "tabelle", "labor a", "Labor Q") == "ersetzen_oder_anderer_name"
    # started from "Labor A", now "Labor-A": same file, different name -> never a silent overwrite
    assert vw.speichern_pruefen(pfade, "tabelle", "Labor-A", "Labor A") == "ersetzen_oder_anderer_name"
    assert vw.kollision(pfade, "tabelle", "Labor-A") == "Labor A"
    assert vw.kollision(pfade, "tabelle", "Labor-A", ausser="Labor A") is None
    assert vw.kollision(pfade, "tabelle", "Labor Z") is None
    assert vw.speichern_pruefen(pfade, "schwaerz", "Labor A", None) == "neu"  # separate folders


def test_ersetzen_legt_alte_fassung_in_papierkorb(mit_vorlagen):
    pfade = mit_vorlagen
    alt = (pfade.vorlagen / "labor_b.json").read_bytes()
    roh = json.loads(alt)
    vw.ersetzen(pfade, "tabelle", {**roh, "name": "Labor-B", "labor": "Neues Labor"})
    neu = json.loads((pfade.vorlagen / "labor_b.json").read_text(encoding="utf-8"))
    assert neu["name"] == "Labor-B" and neu["labor"] == "Neues Labor"
    korb = vw.papierkorb(pfade, "tabelle")
    assert [e["name"] for e in korb] == ["Labor B"]
    assert (pfade.vorlagen / "_papierkorb" / korb[0]["datei"]).read_bytes() == alt
    with pytest.raises(vw.VerwaltungsFehler):
        vw.ersetzen(pfade, "tabelle", {**roh, "felder": []})  # invalid: nothing replaced
    assert json.loads((pfade.vorlagen / "labor_b.json").read_text(encoding="utf-8"))["name"] == "Labor-B"


def test_schwaerz_vorlage_umbenennen_vorschau_bleibt_gueltig(pfade, conn, lehr_seiten):
    sz.speichern(vorlage_f(lehr_seiten, name="Ampel Alt"), pfade.schwaerz_vorlagen)
    did, kunde = bericht(pfade, conn)
    assert pdfweg.vorbereiten(pfade, conn, did) == "pruefen"
    assert alle_ansehen(pfade, conn, did) == "bereit"
    tabelle_vorher = (v.dokument_ordner(pfade, did) / "zustand.json").read_bytes()
    vw.umbenennen(pfade, conn, "schwaerz", "Ampel Alt", "Ampel Neu")
    assert dateien(pfade.schwaerz_vorlagen) == ["ampel_neu.json"]
    assert [x.name for x in sz.alle_laden(pfade.schwaerz_vorlagen)] == ["Ampel Neu"]
    z = pdfweg.zustand(pfade, did)
    assert z["vorlage"]["name"] == "Ampel Neu" and z["status"] == "bereit"
    assert (v.dokument_ordner(pfade, did) / "zustand.json").read_bytes() == tabelle_vorher  # table path untouched
    assert pdfweg._neu_pruefen(pfade, conn, did) == "bereit"
    assert pdfweg.zustand(pfade, did)["vorlage"]["name"] == "Ampel Neu"
    assert pdfweg.freigeben(pfade, conn, did).is_file()  # the preview is still trusted


def test_schwaerz_loeschen_und_wiederherstellen(pfade, conn, lehr_seiten):
    sz.speichern(vorlage_f(lehr_seiten, name="Ampel Alt"), pfade.schwaerz_vorlagen)
    ziel = vw.loeschen(pfade, conn, "schwaerz", "Ampel Alt")
    assert ziel.parent == pfade.schwaerz_vorlagen / "_papierkorb"
    assert sz.alle_laden(pfade.schwaerz_vorlagen) == []
    assert [e["name"] for e in vw.papierkorb(pfade, "schwaerz")] == ["Ampel Alt"]
    assert vw.papierkorb(pfade, "tabelle") == []
    assert vw.wiederherstellen(pfade, "schwaerz", ziel.name) == "Ampel Alt"
    assert vw.existiert(pfade, "schwaerz", "Ampel Alt")


def test_wizard_vergleich_ignoriert_namen(pfade, conn, lehr_seiten):
    """Preview taught under one name, saved under another (e.g. renamed in between): same layout, still valid."""
    did, _ = bericht(pfade, conn)
    d = vorlage_f(lehr_seiten, name="Ampel Alt").to_dict()
    assert pdfweg.vorlage_einlernen(pfade, conn, did, d, False, "h1") == "pruefen"
    alle_ansehen(pfade, conn, did)
    pdfweg.vorlage_einlernen(pfade, conn, did, {**d, "name": "Ampel Neu"}, True, "h1")
    assert dateien(pfade.schwaerz_vorlagen) == ["ampel_neu.json"]
    assert pdfweg.zustand(pfade, did)["vorlage"]["name"] == "Ampel Neu"
    anders = {**d, "name": "Ampel Neu", "seitenfuss_ab": 0.95}
    with pytest.raises(v.FreigabeGesperrt):
        pdfweg.vorlage_einlernen(pfade, conn, did, anders, True, "h1")  # other content is still refused
