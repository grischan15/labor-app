from datetime import date

import pytest
from docx import Document

from labor_app import db
from labor_app.db import Kunde
from conftest import HEUTE
from labor_app.kunden import claude_ordner, fertig_ordner, neuer_kunde
from labor_app.rueckweg import berichte_einsetzen, ersetzen, markdown_zu_docx

ERIKA = Kunde("2026-10-EMU", "Erika", "Musterfrau", date(1981, 8, 12), "w", "2026-10-07")


def test_ersetzen_ok():
    text, fehler = ersetzen("Bericht fuer {{2026-10-EMU.NAME}}, geb. {{ 2026-10-EMU.GEBURTSDATUM }}, [2026-10-EMU], "
                            "{{2026-10-EMU.VORNAME}} {{2026-10-EMU.NACHNAME}} ({{2026-10-EMU.GESCHLECHT}})", ERIKA)
    assert fehler == []
    assert text == "Bericht fuer Erika Musterfrau, geb. 12.08.1981, Erika Musterfrau, Erika Musterfrau (weiblich)"


@pytest.mark.parametrize("text", [
    "IBAN: {{2026-10-EMU.IBAN}}", "Fuer {{2026-10-ABC.NAME}}", "Siehe [2026-10-ABC]", "Vergleich mit 2026-10-ABC", "Siehe K0009", "Vergleich mit K0009", "Hallo {{2026-10-EMU.NAME",
    "{{NAME}}",
])
def test_ersetzen_fehler(text):
    _, fehler = ersetzen(text, ERIKA)
    assert fehler


def test_markdown_zu_docx(tmp_path):
    md = ("# Bericht\n\nHallo **Erika**.\n\n- Punkt eins\n\n| Parameter | Wert |\n|---|---|\n| Ferritin | 18 |\n"
          "| A\\|B | 1 |\n")
    ziel = tmp_path / "x" / "b.docx"
    markdown_zu_docx(md, ziel)
    doc = Document(str(ziel))
    texte = [p.text for p in doc.paragraphs]
    assert "Bericht" in texte and "Hallo Erika." in texte and "Punkt eins" in texte
    fett = [r.text for p in doc.paragraphs for r in p.runs if r.bold]
    assert "Erika" in fett
    t = doc.tables[0]
    assert [[c.text for c in r.cells] for r in t.rows] == [["Parameter", "Wert"], ["Ferritin", "18"], ["A|B", "1"]]


@pytest.fixture
def conn(pfade):
    c = db.verbinden(pfade.db)
    yield c
    c.close()


def test_berichte_einsetzen(pfade, conn):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    berichte = claude_ordner(pfade, k.kunden_id) / "berichte"
    (berichte / "2026-10-EMU_Bericht.md").write_text("# Bericht fuer {{2026-10-EMU.NAME}}\n\nFerritin niedrig.\n", encoding="utf-8")
    (berichte / "2026-10-EMU_Kaputt.md").write_text("Hallo {{2026-10-EMU.IBAN}}\n", encoding="utf-8")
    ergebnisse = {e.quelle: e for e in berichte_einsetzen(pfade, conn)}
    ok = ergebnisse["2026-10-EMU/berichte/2026-10-EMU_Bericht.md"]
    assert ok.fehler == [] and ok.ziel == fertig_ordner(pfade, k) / "2026-10-EMU_Bericht.docx"
    assert "Bericht fuer Erika Musterfrau" in [p.text for p in Document(str(ok.ziel)).paragraphs]
    kaputt = ergebnisse["2026-10-EMU/berichte/2026-10-EMU_Kaputt.md"]
    assert kaputt.fehler and kaputt.ziel is None
    assert not (fertig_ordner(pfade, k) / "2026-10-EMU_Kaputt.docx").exists()
    zweiter = {e.quelle: e for e in berichte_einsetzen(pfade, conn)}
    assert zweiter["2026-10-EMU/berichte/2026-10-EMU_Bericht.md"].uebersprungen


def test_unbekannte_kunden_id_im_ordner(pfade, conn):
    (pfade.claude_arbeit / "K0042" / "berichte").mkdir(parents=True)
    (pfade.claude_arbeit / "K0042" / "berichte" / "x.md").write_text("x", encoding="utf-8")
    (e,) = berichte_einsetzen(pfade, conn)
    assert e.fehler and e.ziel is None


def test_nur_trennzeilen_block_crasht_nicht(tmp_path):
    ziel = tmp_path / "t.docx"
    markdown_zu_docx("Text\n\n|---|---|\n\nEnde\n", ziel)
    assert "Ende" in [p.text for p in Document(str(ziel)).paragraphs]
    assert not list(tmp_path.glob("*.tmp"))


def test_fehlerhafte_datei_stoppt_batch_nicht(pfade, conn):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    berichte = claude_ordner(pfade, k.kunden_id) / "berichte"
    (berichte / "2026-10-EMU_a_kaputt.md").write_bytes(b"\xff\xfebad \x80")
    (berichte / "2026-10-EMU_b_ok.md").write_text("# Ok {{2026-10-EMU.NAME}}\n", encoding="utf-8")
    erg = {e.quelle: e for e in berichte_einsetzen(pfade, conn)}
    bad = erg["2026-10-EMU/berichte/2026-10-EMU_a_kaputt.md"]
    assert bad.fehler and bad.ziel is None
    assert not (fertig_ordner(pfade, k) / "2026-10-EMU_a_kaputt.docx").exists()
    assert erg["2026-10-EMU/berichte/2026-10-EMU_b_ok.md"].fehler == []
    assert (fertig_ordner(pfade, k) / "2026-10-EMU_b_ok.docx").exists()


def test_tabelle_mit_hinweis_spalte_wird_siebenspaltig(tmp_path):
    md = ("| Parameter | Wert | Einheit | Referenz | Flag | Vorwert | Hinweis |\n|---|---|---|---|---|---|---|\n"
          "| Ferritin | 18 | µg/l | 30 - 300 | L |  | Nuechtern abgenommen |\n")
    ziel = tmp_path / "h.docx"
    markdown_zu_docx(md, ziel)
    t = Document(str(ziel)).tables[0]
    assert len(t.columns) == 7
    assert [c.text for c in t.rows[1].cells][-1] == "Nuechtern abgenommen"
    text, fehler = ersetzen(md, ERIKA)
    assert fehler == [] and "Nuechtern abgenommen" in text


def test_datum_ist_keine_fremde_id():
    _, fehler = ersetzen("Probe vom 2026-10-15 und 2026-10-15x", ERIKA)
    assert fehler == []


def test_eigene_id_im_freitext_ist_ok():
    _, fehler = ersetzen("Siehe 2026-10-EMU.", ERIKA)
    assert fehler == []


def test_berichte_einsetzen_findet_beide_formate(pfade, conn):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    conn.execute("INSERT INTO kunde (kunden_id, vorname, nachname, geburtsdatum, geschlecht, angelegt) VALUES ('K0001','Max','Testmann','1975-02-03','m','2026-01-01')")
    conn.commit()
    alt = pfade.claude_arbeit / "K0001" / "berichte"
    alt.mkdir(parents=True)
    (alt / "a.md").write_text("Hallo {{K0001.NAME}}\n", encoding="utf-8")
    neu = claude_ordner(pfade, k.kunden_id) / "berichte"
    (neu / "b.md").write_text("Hallo [2026-10-EMU]\n", encoding="utf-8")
    erg = {e.quelle: e for e in berichte_einsetzen(pfade, conn)}
    assert erg["K0001/berichte/a.md"].fehler == []
    assert erg["2026-10-EMU/berichte/b.md"].fehler == []


def test_eckige_klammern_ohne_id_sind_kein_fehler():
    _, fehler = ersetzen("Quellen [1] und [Quelle], Liste [x]", ERIKA)
    assert fehler == []
    for fremd in ("[2026-10-ABC]", "[K0009]"):
        assert ersetzen(f"Siehe {fremd}", ERIKA)[1]


def _protokolle(tmp_path):
    ordner = tmp_path / "archiv" / "Musterfrau_Erika" / "30_Protokolle"
    ordner.mkdir(parents=True)
    return ordner


def _bericht(pfade, k, text="# Bericht {{2026-10-EMU.NAME}}\n"):
    md = claude_ordner(pfade, k.kunden_id) / "berichte" / "b.md"
    md.write_text(text, encoding="utf-8")
    return md


def test_word_landet_in_protokolle(pfade, conn, tmp_path):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    prot = _protokolle(tmp_path)
    _bericht(pfade, k)
    (e,) = berichte_einsetzen(pfade, conn, lambda _k: prot)
    assert e.fehler == [] and e.ziel == prot / "b.docx" and e.ziel.exists()
    assert not (fertig_ordner(pfade, k) / "b.docx").exists()


def test_unveraendert_wird_uebersprungen(pfade, conn, tmp_path):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    prot = _protokolle(tmp_path)
    _bericht(pfade, k)
    berichte_einsetzen(pfade, conn, lambda _k: prot)
    (e,) = berichte_einsetzen(pfade, conn, lambda _k: prot)
    assert e.uebersprungen and sorted(p.name for p in prot.iterdir()) == ["b.docx"]


def test_geaendert_bekommt_02(pfade, conn, tmp_path):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    prot = _protokolle(tmp_path)
    _bericht(pfade, k)
    berichte_einsetzen(pfade, conn, lambda _k: prot)
    _bericht(pfade, k, "# Neu {{2026-10-EMU.NAME}}\n")
    (e,) = berichte_einsetzen(pfade, conn, lambda _k: prot)
    assert e.ziel == prot / "b_02.docx"
    assert sorted(p.name for p in prot.iterdir()) == ["b.docx", "b_02.docx"]


def test_umbenannte_word_bleibt_unberuehrt(pfade, conn, tmp_path):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    prot = _protokolle(tmp_path)
    _bericht(pfade, k)
    (e,) = berichte_einsetzen(pfade, conn, lambda _k: prot)
    umbenannt = prot / "Mein Protokoll.docx"
    e.ziel.rename(umbenannt)
    inhalt = umbenannt.read_bytes()
    (e2,) = berichte_einsetzen(pfade, conn, lambda _k: prot)
    assert e2.uebersprungen
    assert [p.name for p in prot.iterdir()] == ["Mein Protokoll.docx"]
    assert umbenannt.read_bytes() == inhalt


def test_ohne_zuordnung_fehler_und_nichts_geschrieben(pfade, conn, tmp_path):
    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    _bericht(pfade, k)
    (e,) = berichte_einsetzen(pfade, conn, lambda _k: None)
    assert e.ziel is None and "nicht zugeordnet" in e.fehler[0]
    assert not list(fertig_ordner(pfade, k).glob("*.docx"))


def test_word_ohne_protokolle_fragt(pfade, conn, tmp_path):
    from labor_app.rueckweg import in_protokolle_ablegen

    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)
    _bericht(pfade, k)
    kordner = tmp_path / "archiv" / "Musterfrau_Erika"
    kordner.mkdir(parents=True)
    prot = kordner / "30_Protokolle"
    (e,) = berichte_einsetzen(pfade, conn, lambda _k: prot)
    # written only to Fertig, never a silent mkdir in the customer archive
    assert e.fehler == [] and e.ziel == fertig_ordner(pfade, k) / "b.docx" and e.ziel.is_file()
    assert e.ordner_fehlt == prot and e.kunden_id == k.kunden_id
    assert not prot.exists()
    # run again: still asks, the Word is not written twice
    (e2,) = berichte_einsetzen(pfade, conn, lambda _k: prot)
    assert e2.uebersprungen and e2.ordner_fehlt == prot and e2.ziel == e.ziel
    assert sorted(p.name for p in fertig_ordner(pfade, k).iterdir()) == ["b.docx"]
    for boese in ("../b.docx", "b.md", "fehlt.docx"):
        with pytest.raises(ValueError):
            in_protokolle_ablegen(pfade, k, prot, boese)
    assert not prot.exists()
    ziel = in_protokolle_ablegen(pfade, k, prot, "b.docx")
    assert ziel == prot / "b.docx" and ziel.read_bytes() == e.ziel.read_bytes()
    assert in_protokolle_ablegen(pfade, k, prot, "b.docx") == prot / "b_02.docx"  # never overwrites
    with pytest.raises(ValueError):  # the customer folder itself is gone: nothing is created
        in_protokolle_ablegen(pfade, k, tmp_path / "weg" / "30_Protokolle", "b.docx")
    assert not (tmp_path / "weg").exists()


def test_auswertung_speichern_atomar_bei_fehler(pfade, conn, monkeypatch):
    from labor_app.rueckweg import auswertung_speichern

    k = neuer_kunde(pfade, conn, "Erika", "Musterfrau", date(1981, 8, 12), "w", HEUTE)

    def kaputt(*a, **kw):
        raise OSError("platte voll")

    monkeypatch.setattr("labor_app.rueckweg.os.replace", kaputt)
    with pytest.raises(OSError):
        auswertung_speichern(pfade, k, "Ferritin niedrig.", HEUTE)
    assert list((claude_ordner(pfade, k.kunden_id) / "berichte").iterdir()) == []
