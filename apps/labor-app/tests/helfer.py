import shutil
from datetime import date
from pathlib import Path

from conftest import HEUTE
from labor_app.kunden import neuer_kunde
from labor_app.pipeline import leck
from labor_app.pipeline import verarbeiten as v


def wie_anwenderin_pruefen(pfade, conn, dokument_id: str) -> None:
    for _ in range(200):
        offen = [f for f in v.zustand_laden(pfade, dokument_id)["funde"] if f.status == "offen"]
        if not offen:
            return
        f = offen[0]
        assert not f.hart, f"Harter Fund (Kundendaten) im Test: {f.art}"
        if f.vorschlag and f.zeile is not None and f.rolle:
            v.zelle_korrigieren(pfade, conn, dokument_id, f.zeile, f.rolle, f.vorschlag)
        else:
            v.fund_bestaetigen(pfade, conn, dokument_id, f.schluessel)
    raise AssertionError("Pruefpunkte nehmen kein Ende")


def leck_suche(pfade, verbotene: list[str]) -> list[str]:
    """Same reading and matching as the release gate of the PDF path (`labor_app.pipeline.leck`)."""
    werte = [(w, w) for w in verbotene]
    treffer = []
    for pfad in pfade.claude_arbeit.rglob("*"):
        rel = str(pfad.relative_to(pfade.claude_arbeit))
        treffer += [f"Name/Pfad '{rel.lower()}' enthaelt verbotenen Wert" for _ in leck.treffer(rel, werte)]
        treffer += [f"Inhalt von '{rel.lower()}' enthaelt verbotenen Wert" for _ in leck.treffer(leck.inhalt(pfad), werte)]
    return treffer


def durchlauf(pfade, conn, pdf: Path, kunde: dict, vorlagen_ordner: Path) -> tuple[str, Path]:
    for p in vorlagen_ordner.glob("*.json"):
        shutil.copy(p, pfade.vorlagen / p.name)
    k = neuer_kunde(pfade, conn, kunde["vorname"], kunde["nachname"], date.fromisoformat(kunde["geburtsdatum"]),
                    kunde["geschlecht"], HEUTE)
    dokument_id = v.importieren(pfade, conn, k.kunden_id, pdf.read_bytes())
    assert v.zustand_laden(pfade, dokument_id)["vorlage"] is not None, "Vorlage nicht erkannt"
    wie_anwenderin_pruefen(pfade, conn, dokument_id)
    return dokument_id, v.freigeben(pfade, conn, dokument_id)
