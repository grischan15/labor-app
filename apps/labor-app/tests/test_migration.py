import os
import sqlite3
import sys
from pathlib import Path
import zipfile
from datetime import date

import pytest
from docx import Document
from fastapi.testclient import TestClient

from labor_app import __main__ as cli
from labor_app import db, migration
from labor_app.kunden import fertig_ordner, originale_ordner
from labor_app.rueckweg import berichte_einsetzen
from labor_app.web.app import create_app

from conftest import TEST_HOSTS

NAMEN = ("Erika", "Musterfrau", "Hans", "Beispiel")


def _alt_anlegen(conn, vorname, nachname, alt_id, heute=date(2026, 9, 5)):
    k = db.kunde_anlegen(conn, vorname, nachname, date(1980, 1, 1), "w", heute)
    conn.execute("PRAGMA defer_foreign_keys = ON")
    conn.execute("UPDATE kunde SET kunden_id=?, angelegt=? WHERE kunden_id=?",
                 (alt_id, f"{heute.isoformat()}T10:00:00", k.kunden_id))
    conn.execute("UPDATE dokument SET kunden_id=? WHERE kunden_id=?", (alt_id, k.kunden_id))
    conn.commit()
    return db.kunde_laden(conn, alt_id)


def _docx(pfad, text, zelle):
    d = Document()
    d.add_paragraph(text)
    t = d.add_table(rows=1, cols=1)
    t.rows[0].cells[0].paragraphs[0].text = zelle
    pfad.parent.mkdir(parents=True, exist_ok=True)
    d.save(pfad)


@pytest.fixture
def sandbox(pfade):
    conn = db.verbinden(pfade.db)
    conn.execute("PRAGMA user_version = 1")  # a database from before the migration
    k1 = _alt_anlegen(conn, "Erika", "Musterfrau", "K0001")
    k2 = _alt_anlegen(conn, "Hans", "Beispiel", "K0002")
    db.dokument_anlegen(conn, "a" * 32, "K0001", "x.pdf")
    for k in (k1, k2):
        (pfade.claude_arbeit / k.kunden_id / "anonym").mkdir(parents=True)
        (pfade.claude_arbeit / k.kunden_id / "berichte").mkdir(parents=True)
        originale_ordner(pfade, k).mkdir(parents=True)
        (originale_ordner(pfade, k) / "o.pdf").write_bytes(b"%PDF")
    (pfade.claude_arbeit / "K0001/anonym/freigabe.md").write_text("# Laborbericht [K0001]\n", encoding="utf-8")
    (pfade.claude_arbeit / "K0001/berichte/bericht.md").write_text(
        "# Bericht [K0001]\n\nHallo {{K0001.NAME}}, geboren {{K0001.GEBURTSDATUM}}.\n", encoding="utf-8")
    _docx(fertig_ordner(pfade, k1) / "alt.docx", "Hallo {{K0001.NAME}}", "{{K0001.VORNAME}}")
    yield pfade, conn, k1, k2
    conn.close()


def test_plan_zeigt_alt_neu_und_zaehlt_dateien(sandbox):
    pfade, conn, *_ = sandbox
    plan = migration.plan_erstellen(pfade, conn)
    assert plan.eintraege == [("K0001", "2026-09-EMU"), ("K0002", "2026-09-HBE")]
    assert plan.ordner == 5  # K0001: claude, fertig, originale; K0002: claude, originale
    assert plan.dateien == 3  # two md + one docx


def test_ausfuehren_sichert_zuerst_und_benennt_alles_um(sandbox):
    pfade, conn, k1, k2 = sandbox
    plan = migration.plan_erstellen(pfade, conn)
    alt_fertig, alt_orig = fertig_ordner(pfade, k1), originale_ordner(pfade, k1)
    bericht = migration.ausfuehren(pfade, conn, plan)
    assert plan.sicherung.is_file() and plan.sicherung.parent.name == "_sicherung"
    assert plan.sicherung.parent.parent == pfade.claude_arbeit.parent
    with zipfile.ZipFile(plan.sicherung) as z:
        namen = z.namelist()
    assert any(n.startswith("Claude_Arbeit/K0001/") for n in namen) and "_tresor/labor.db" in namen
    assert not any("_sicherung" in n for n in namen)
    assert str(plan.sicherung) in bericht
    assert db.alte_ids(conn) == []
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert db.dokumente_von(conn, "2026-09-EMU")[0].dokument_id == "a" * 32
    neu1 = db.kunde_laden(conn, "2026-09-EMU")
    assert not alt_fertig.exists() and not alt_orig.exists() and not (pfade.claude_arbeit / "K0001").exists()
    assert fertig_ordner(pfade, neu1).is_dir() and originale_ordner(pfade, neu1).is_dir()
    md = (pfade.claude_arbeit / "2026-09-EMU/berichte/bericht.md").read_text(encoding="utf-8")
    assert "{{2026-09-EMU.NAME}}" in md and "[2026-09-EMU]" in md and "K0001" not in md
    assert "[2026-09-EMU]" in (pfade.claude_arbeit / "2026-09-EMU/anonym/freigabe.md").read_text(encoding="utf-8")
    d = Document(fertig_ordner(pfade, neu1) / "alt.docx")
    assert d.paragraphs[0].text == "Hallo {{2026-09-EMU.NAME}}"
    assert d.tables[0].rows[0].cells[0].text == "{{2026-09-EMU.VORNAME}}"
    ergebnisse = berichte_einsetzen(pfade, conn)
    assert ergebnisse and all(not e.fehler for e in ergebnisse)


def test_platzhalter_ueber_mehrere_runs_wird_ersetzt(sandbox):
    pfade, conn, k1, _ = sandbox
    d = Document()
    p = d.add_paragraph()
    p.add_run("Hallo {{K00").bold = True
    p.add_run("01.NAME}}")
    d.save(fertig_ordner(pfade, k1) / "split.docx")
    migration.ausfuehren(pfade, conn, migration.plan_erstellen(pfade, conn))
    neu = fertig_ordner(pfade, db.kunde_laden(conn, "2026-09-EMU")) / "split.docx"
    assert Document(neu).paragraphs[0].text == "Hallo {{2026-09-EMU.NAME}}"


def test_abbruch_wenn_zielordner_existiert_ohne_rename(sandbox):
    pfade, conn, k1, _ = sandbox
    plan = migration.plan_erstellen(pfade, conn)
    (pfade.claude_arbeit / "2026-09-HBE").mkdir()
    with pytest.raises(ValueError) as exc:
        migration.ausfuehren(pfade, conn, plan)
    assert not any(n in str(exc.value) for n in NAMEN)
    assert (pfade.claude_arbeit / "K0001").is_dir() and fertig_ordner(pfade, k1).is_dir()
    assert originale_ordner(pfade, k1).is_dir()
    assert db.alte_ids(conn) == ["K0001", "K0002"]
    assert "K0001" in (pfade.claude_arbeit / "K0001/berichte/bericht.md").read_text(encoding="utf-8")


def test_kollision_im_selben_monat_bekommt_zaehler(pfade):
    conn = db.verbinden(pfade.db)
    _alt_anlegen(conn, "Erika", "Musterfrau", "K0001")
    _alt_anlegen(conn, "Emil", "Musterfrau", "K0002")
    plan = migration.plan_erstellen(pfade, conn)
    assert [n for _, n in plan.eintraege] == ["2026-09-EMU", "2026-09-EMU2"]
    migration.ausfuehren(pfade, conn, plan)
    assert db.alte_ids(conn) == [] and len(db.kunden_liste(conn)) == 2


def test_plan_und_bericht_enthalten_keine_namen(sandbox):
    pfade, conn, *_ = sandbox
    plan = migration.plan_erstellen(pfade, conn)
    bericht = migration.ausfuehren(pfade, conn, plan)
    text = f"{plan.eintraege} {plan.ordner} {plan.dateien} {bericht}".lower()
    assert not any(n.lower() in text for n in NAMEN)


def test_lokale_variante_wird_auch_migriert(pfade):
    conn = db.verbinden(pfade.db)
    _alt_anlegen(conn, "Erika", "Musterfrau", "2026-10-ABC-1")
    _alt_anlegen(conn, "Hans", "Beispiel", "KD-0007")
    _alt_anlegen(conn, "Neu", "Kunde", "2026-09-NKU")
    plan = migration.plan_erstellen(pfade, conn)
    assert [a for a, _ in plan.eintraege] == ["2026-10-ABC-1", "KD-0007"]
    migration.ausfuehren(pfade, conn, plan)
    assert db.alte_ids(conn) == []


def test_fehler_beim_schreiben_rollt_alles_zurueck(sandbox, monkeypatch):
    pfade, conn, k1, _ = sandbox

    def kaputt(pfad, inhalt):
        raise OSError("disk full")

    monkeypatch.setattr(migration, "_atomar_schreiben", kaputt)
    with pytest.raises(migration.MigrationFehler):
        migration.ausfuehren(pfade, conn, migration.plan_erstellen(pfade, conn))
    assert db.alte_ids(conn) == ["K0001", "K0002"]
    assert (pfade.claude_arbeit / "K0001").is_dir() and fertig_ordner(pfade, k1).is_dir()
    assert originale_ordner(pfade, k1).is_dir()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1


def test_app_zeigt_banner_bei_alten_ids(pfade):
    conn = db.verbinden(pfade.db)
    client = TestClient(create_app(pfade, erlaubte_hosts=TEST_HOSTS))
    assert "--ids-migrieren" not in client.get("/").text
    _alt_anlegen(conn, "Erika", "Musterfrau", "K0001")
    assert "Kunden-IDs sind noch im alten Format" in client.get("/").text
    migration.ausfuehren(pfade, conn, migration.plan_erstellen(pfade, conn))
    assert "--ids-migrieren" not in client.get("/").text


def test_cli_vorschau_und_ausfuehren(sandbox, monkeypatch, capsys):
    pfade, conn, *_ = sandbox
    conn.close()
    monkeypatch.setenv("LABOR_BASIS", str(pfade.claude_arbeit.parent))
    monkeypatch.setenv("LABOR_TRESOR", str(pfade.tresor))
    monkeypatch.setattr(cli, "port_frei", lambda h, p: True)
    monkeypatch.setattr(sys, "argv", ["labor-app", "--ids-migrieren"])
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "K0001 -> 2026-09-EMU" in out and "Vorschau" in out
    assert not any(n in out for n in NAMEN)
    c = sqlite3.connect(pfade.db)
    assert c.execute("SELECT COUNT(*) FROM kunde WHERE kunden_id LIKE 'K%'").fetchone()[0] == 2
    c.close()
    monkeypatch.setattr(sys, "argv", ["labor-app", "--ids-migrieren", "--ja"])
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code == 0
    assert "Migration fertig" in capsys.readouterr().out
    monkeypatch.setattr(cli, "port_frei", lambda h, p: False)
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code == 2


def _rename_fehler(monkeypatch, scheitern):
    """Path.rename raises PermissionError (text contains the full path, like Windows) for chosen sources."""
    echt = Path.rename

    def fake(self, ziel):
        if scheitern(self, Path(ziel)):
            raise PermissionError(13, f"Zugriff verweigert: '{self}' -> '{ziel}'")
        return echt(self, ziel)

    monkeypatch.setattr(Path, "rename", fake)


def test_cli_gibt_bei_betriebssystemfehler_keine_pfade_aus(sandbox, monkeypatch, capsys):
    pfade, conn, k1, _ = sandbox
    conn.close()
    monkeypatch.setenv("LABOR_BASIS", str(pfade.claude_arbeit.parent))
    monkeypatch.setenv("LABOR_TRESOR", str(pfade.tresor))
    monkeypatch.setattr(cli, "port_frei", lambda h, p: True)
    monkeypatch.setattr(sys, "argv", ["labor-app", "--ids-migrieren", "--ja"])
    _rename_fehler(monkeypatch, lambda q, z: q == fertig_ordner(pfade, k1))
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code == 1
    aus = capsys.readouterr()
    text = aus.out + aus.err
    assert "PermissionError" in text and "K0001" in text
    assert not any(n in text for n in NAMEN) and "Fertig" not in text
    c = db.verbinden(pfade.db)
    assert db.alte_ids(c) == ["K0001", "K0002"]
    c.close()


def test_cli_plan_fehler_gibt_keine_pfade_aus(sandbox, monkeypatch, capsys):
    pfade, conn, k1, _ = sandbox
    conn.close()
    monkeypatch.setenv("LABOR_BASIS", str(pfade.claude_arbeit.parent))
    monkeypatch.setenv("LABOR_TRESOR", str(pfade.tresor))
    monkeypatch.setattr(cli, "port_frei", lambda h, p: True)
    monkeypatch.setattr(sys, "argv", ["labor-app", "--ids-migrieren"])
    echt = Path.read_bytes

    def kaputt(self):
        if self.suffix == ".docx":
            raise PermissionError(13, f"gesperrt: '{self}'")
        return echt(self)

    monkeypatch.setattr(Path, "read_bytes", kaputt)
    with pytest.raises(SystemExit) as e:
        cli.main()
    assert e.value.code == 1
    aus = capsys.readouterr()
    text = aus.out + aus.err
    assert "PermissionError" in text and "K0001" in text
    assert not any(n in text for n in NAMEN) and "Fertig" not in text


def _link_anlegen(link: Path, ziel: Path) -> None:
    try:
        os.symlink(ziel, link, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    try:
        import _winapi
        _winapi.CreateJunction(str(ziel), str(link))
    except Exception:
        pytest.skip("neither symlink nor junction can be created here")


def test_links_werden_weder_gesichert_noch_angefasst(sandbox, tmp_path):
    pfade, conn, k1, _ = sandbox
    draussen = tmp_path / "draussen"
    draussen.mkdir()
    fremd = draussen / "fremd.md"
    fremd.write_text("Hallo {{K0001.NAME}} [K0001]\n", encoding="utf-8")
    _link_anlegen(pfade.claude_arbeit / "K0001" / "berichte" / "link", draussen)
    plan = migration.plan_erstellen(pfade, conn)
    assert plan.dateien == 3
    migration.ausfuehren(pfade, conn, plan)
    with zipfile.ZipFile(plan.sicherung) as z:
        assert not any("fremd" in n for n in z.namelist())
    assert fremd.read_text(encoding="utf-8") == "Hallo {{K0001.NAME}} [K0001]\n"


def test_nackte_alte_id_und_anonym_dateiname_werden_umgestellt(sandbox):
    pfade, conn, k1, _ = sandbox
    (pfade.claude_arbeit / "K0001/berichte/bericht.md").write_text(
        "# Bericht [K0001]\n\nFuer K0001 gilt: {{K0001.NAME}}. Datei K0001_2026-09-01_01.md.\n", encoding="utf-8")
    (pfade.claude_arbeit / "K0001/anonym/K0001_2026-09-01_01.md").write_text("x [K0001]\n", encoding="utf-8")
    plan = migration.plan_erstellen(pfade, conn)
    assert plan.dateien == 4  # two md, one docx, one renamed anonymised file (it has content to rewrite too)
    migration.ausfuehren(pfade, conn, plan)
    anonym = pfade.claude_arbeit / "2026-09-EMU/anonym"
    assert (anonym / "2026-09-EMU_2026-09-01_01.md").is_file()
    assert not (anonym / "K0001_2026-09-01_01.md").exists()
    assert "[2026-09-EMU]" in (anonym / "2026-09-EMU_2026-09-01_01.md").read_text(encoding="utf-8")
    ergebnisse = berichte_einsetzen(pfade, conn)
    assert ergebnisse and all(not e.fehler for e in ergebnisse)


def test_rollback_bei_fehler_im_zweiten_ordner_stellt_den_ersten_wieder_her(sandbox, monkeypatch):
    pfade, conn, k1, _ = sandbox
    plan = migration.plan_erstellen(pfade, conn)
    _rename_fehler(monkeypatch, lambda q, z: q == fertig_ordner(pfade, k1))
    with pytest.raises(migration.MigrationFehler) as exc:
        migration.ausfuehren(pfade, conn, plan)
    assert not any(n in str(exc.value) for n in NAMEN) and "Fertig" not in str(exc.value)
    assert (pfade.claude_arbeit / "K0001").is_dir() and not (pfade.claude_arbeit / "2026-09-EMU").exists()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    assert migration._journale(pfade) == []


def test_teilweises_zurueckrollen_meldet_sicherung_ohne_namen(sandbox, monkeypatch):
    pfade, conn, k1, _ = sandbox
    plan = migration.plan_erstellen(pfade, conn)
    neu_claude = pfade.claude_arbeit / "2026-09-EMU"
    _rename_fehler(monkeypatch, lambda q, z: q == fertig_ordner(pfade, k1) or q == neu_claude)
    with pytest.raises(migration.MigrationFehler) as exc:
        migration.ausfuehren(pfade, conn, plan)
    text = str(exc.value)
    assert "Teilweise zurueckgerollt" in text and str(plan.sicherung) in text
    assert not any(n in text for n in NAMEN) and "Fertig" not in text
    assert len(migration._journale(pfade)) == 1  # kept: the state needs the backup


def test_unterbrochene_migration_bricht_ab(sandbox):
    pfade, conn, *_ = sandbox
    ordner = pfade.claude_arbeit.parent / "_sicherung"
    ordner.mkdir(exist_ok=True)
    (ordner / f"2026-09-05_1000{migration.JOURNAL_ENDUNG}").write_text("{}", encoding="utf-8")
    for aufruf in (lambda: migration.plan_erstellen(pfade, conn),
                   lambda: migration.ausfuehren(pfade, conn, migration.MigrationsPlan([("K0001", "x")], 0, 0))):
        with pytest.raises(migration.MigrationFehler) as exc:
            aufruf()
        assert "unterbrochen" in str(exc.value) and not any(n in str(exc.value) for n in NAMEN)
    assert db.alte_ids(conn) == ["K0001", "K0002"]


def test_unlesbares_anlegedatum_bricht_ab(sandbox):
    pfade, conn, *_ = sandbox
    conn.execute("UPDATE kunde SET angelegt = 'kaputt' WHERE kunden_id = 'K0002'")
    conn.commit()
    with pytest.raises(ValueError, match="K0002"):
        migration.plan_erstellen(pfade, conn)


def test_umgeschriebene_datei_behaelt_zeitstempel_und_docx_bleibt(sandbox):
    # Important 1: a rewritten report must not look newer than its (hand-edited) Word file.
    pfade, conn, k1, _ = sandbox
    md = pfade.claude_arbeit / "K0001/berichte/bericht.md"
    docx = fertig_ordner(pfade, k1) / "bericht.docx"
    _docx(docx, "Von Hand bearbeitet", "ohne ID")
    os.utime(md, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    os.utime(docx, ns=(1_700_000_100_000_000_000, 1_700_000_100_000_000_000))
    migration.ausfuehren(pfade, conn, migration.plan_erstellen(pfade, conn))
    neu_md = pfade.claude_arbeit / "2026-09-EMU/berichte/bericht.md"
    assert "{{2026-09-EMU.NAME}}" in neu_md.read_text(encoding="utf-8")
    assert neu_md.stat().st_mtime_ns == 1_700_000_000_000_000_000
    (e,) = [e for e in berichte_einsetzen(pfade, conn) if e.quelle.endswith("bericht.md")]
    assert e.uebersprungen and not e.fehler
    neu_docx = fertig_ordner(pfade, db.kunde_laden(conn, "2026-09-EMU")) / "bericht.docx"
    assert "Von Hand bearbeitet" in "\n".join(p.text for p in Document(neu_docx).paragraphs)


def test_ausgabe_spalte_bekommt_neuen_dateinamen(sandbox):
    # Important 2: the customer page shows dokument.ausgabe; it must follow the renamed anonymised file.
    pfade, conn, *_ = sandbox
    (pfade.claude_arbeit / "K0001/anonym/K0001_2026-09-01_01.md").write_text("x [K0001]\n", encoding="utf-8")
    db.dokument_aktualisieren(conn, "a" * 32, status="freigegeben", ausgabe="K0001_2026-09-01_01.md")
    db.dokument_anlegen(conn, "b" * 32, "K0001", "y.pdf")
    db.dokument_aktualisieren(conn, "b" * 32, ausgabe="k0001_klein.md")  # not the id prefix (case differs)
    migration.ausfuehren(pfade, conn, migration.plan_erstellen(pfade, conn))
    assert db.dokument_laden(conn, "a" * 32).ausgabe == "2026-09-EMU_2026-09-01_01.md"
    assert db.dokument_laden(conn, "b" * 32).ausgabe == "k0001_klein.md"
    assert (pfade.claude_arbeit / "2026-09-EMU/anonym/2026-09-EMU_2026-09-01_01.md").is_file()


def test_neues_format_mit_namensteil_wird_migriert(pfade):
    # Important 3: a local id variant may already contain a name part ("UWE" for Uwe Weber).
    conn = db.verbinden(pfade.db)
    _alt_anlegen(conn, "Uwe", "Weber", "2026-10-UWE", heute=date(2026, 10, 3))
    _alt_anlegen(conn, "Neu", "Kunde", "2026-09-NKU")
    _alt_anlegen(conn, "Eva", "Ott", "2026-09-EOT2")
    _alt_anlegen(conn, "Ida", "Ott", "2026-09-OTT3")
    assert db.alte_ids(conn) == ["2026-09-OTT3", "2026-10-UWE"]
    plan = migration.plan_erstellen(pfade, conn)
    assert plan.eintraege == [("2026-09-OTT3", "2026-09-IOT"), ("2026-10-UWE", "2026-10-UWB")]
    migration.ausfuehren(pfade, conn, plan)
    assert db.alte_ids(conn) == []
