import json
from datetime import date
from types import SimpleNamespace

import pytest

from labor_app import db, kundenkreis, zu_tun
from labor_app.pipeline import pdfweg
from labor_app.waechter import NeuerBericht

from conftest import HEUTE

PDF = b"%PDF-1.4 synthetic"


@pytest.fixture
def conn(tmp_path):
    c = db.verbinden(tmp_path / "t.db")
    yield c
    c.close()


def _staende(neue: int):
    return [SimpleNamespace(neue=neue)]


def _neu(kunden_id):
    return NeuerBericht(kunden_id, None, "h", "x.pdf")


def test_naechster_reihenfolge(conn, pfade):
    k = db.kunde_anlegen(conn, "Erika", "Muster", date(1981, 8, 12), "w", HEUTE)
    db.dokument_anlegen(conn, "a" * 32, k.kunden_id, "unbekannt")
    db.dokument_anlegen(conn, "b" * 32, k.kunden_id, "unbekannt")
    z = zu_tun.berechnen(conn, pfade, None, [k], [_neu(k.kunden_id)], _staende(2))
    assert (z.nicht_eingelesen, z.pruefung_offen, z.ohne_word) == (1, 2, 2)
    assert z.naechster == f"/kunden/{k.kunden_id}"
    z = zu_tun.berechnen(conn, pfade, None, [k], [], _staende(2))
    assert z.naechster == f"/dokumente/{'a' * 32}"
    db.dokument_aktualisieren(conn, "a" * 32, status="freigegeben")
    db.dokument_aktualisieren(conn, "b" * 32, status="freigegeben")
    z = zu_tun.berechnen(conn, pfade, None, [k], [], _staende(2))
    assert z.pruefung_offen == 0 and z.naechster == "/echtdaten"
    z = zu_tun.berechnen(conn, pfade, None, [k], [], _staende(0))
    assert z.naechster is None


def _pdf_zustand(pfade, dokument_id: str, z: dict) -> None:
    ordner = pfade.dokumente / dokument_id
    ordner.mkdir(parents=True, exist_ok=True)
    (ordner / pdfweg.ZUSTAND).write_text(json.dumps(z), encoding="utf-8")


def test_offen_ueber_beide_wege(conn, pfade):
    """A report released as PDF is done even if its table path is still open; an open PDF path counts."""
    k = db.kunde_anlegen(conn, "Erika", "Muster", date(1981, 8, 12), "w", HEUTE)
    for did in ("a" * 32, "b" * 32, "c" * 32):
        db.dokument_anlegen(conn, did, k.kunden_id, "text")
        db.dokument_aktualisieren(conn, did, status="vorlage_fehlt")
    _pdf_zustand(pfade, "a" * 32, {"status": "freigegeben", "ausgabe": f"{k.kunden_id}_x.pdf"})
    _pdf_zustand(pfade, "b" * 32, {"status": "pruefen"})
    db.dokument_aktualisieren(conn, "c" * 32, status="freigegeben")
    z = zu_tun.berechnen(conn, pfade, None, [k], [], _staende(0))
    assert z.pruefung_offen == 1 and z.naechster == f"/dokumente/{'b' * 32}/pdf"


def test_muster_zaehlt_nie(conn, pfade):
    m = kundenkreis.muster_anlegen(conn, "Max", "Beispiel", date(1970, 1, 1))
    db.dokument_anlegen(conn, "d" * 32, m.kunden_id, "text")
    z = zu_tun.berechnen(conn, pfade, None, [], [], _staende(0))
    assert z.pruefung_offen == 0 and z.naechster is None


def test_fremde_pdf_im_claude_ordner_gezaehlt(pfade):
    pfade.anlegen()
    assert zu_tun.fremde_dateien(pfade) == []
    (pfade.claude_arbeit / "lose.pdf").write_bytes(PDF)
    (pfade.claude_arbeit / "2026-11-ABC").mkdir()
    (pfade.claude_arbeit / "2026-11-ABC" / "x.pdf").write_bytes(PDF)
    (pfade.tresor / "irgendwo.pdf").write_bytes(PDF)
    assert zu_tun.fremde_dateien(pfade) == [("Tresor", 1), ("Claude-Ordner", 2)]


def test_app_eigene_dateien_nicht_fremd(pfade):
    pfade.anlegen()
    (pfade.dokumente / ("d" * 32)).mkdir()
    (pfade.dokumente / ("d" * 32) / "original.pdf").write_bytes(PDF)
    for unter in ("anonym", "berichte"):
        ordner = pfade.claude_arbeit / "2026-11-ABC" / unter
        ordner.mkdir(parents=True)
        (ordner / "x.pdf").write_bytes(PDF)
    assert zu_tun.fremde_dateien(pfade) == []
