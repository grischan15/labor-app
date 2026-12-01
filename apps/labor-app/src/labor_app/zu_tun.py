"""Overview box 'Zu tun' for the start page: counts only, no file contents, nothing is written."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from labor_app import berichtsstand, db, kundenkreis
from labor_app.config import Pfade
from labor_app.einstellungen import Einstellungen
from labor_app.waechter import NeuerBericht

_APP_UNTERORDNER_CLAUDE = ("anonym", "berichte")


@dataclass
class ZuTun:
    nicht_eingelesen: int = 0
    pruefung_offen: int = 0
    ohne_word: int = 0
    naechster: str | None = None
    fremde: list[tuple[str, int]] = field(default_factory=list)


def _pdfs_zaehlen(wurzel: Path, ausgenommen) -> int:
    """Count PDFs below wurzel; ausgenommen(relative_parts) -> True skips a file. Names only, never opened."""
    anzahl = 0
    try:
        for ordner, _unter, dateien in os.walk(wurzel):
            for name in dateien:
                if not name.lower().endswith(".pdf"):
                    continue
                teile = Path(ordner, name).relative_to(wurzel).parts
                if not ausgenommen(teile):
                    anzahl += 1
    except OSError:
        pass
    return anzahl


def fremde_dateien(pfade: Pfade) -> list[tuple[str, int]]:
    """PDFs lying where the app does not read: in the vault outside its own folders, in Claude_Arbeit outside
    '<ID>/anonym' and '<ID>/berichte'. Empty places are left out."""
    def im_tresor_eigen(teile: tuple[str, ...]) -> bool:
        # Spec: only 'dokumente/' is the app's own PDF place in the vault (no exemption for 'fertig').
        return len(teile) > 1 and teile[0] == "dokumente"

    def im_claude_eigen(teile: tuple[str, ...]) -> bool:
        return len(teile) >= 3 and teile[1] in _APP_UNTERORDNER_CLAUDE

    ergebnis = []
    for ort, wurzel, eigen in (("Tresor", pfade.tresor, im_tresor_eigen),
                               ("Claude-Ordner", pfade.claude_arbeit, im_claude_eigen)):
        n = _pdfs_zaehlen(wurzel, eigen)
        if n:
            ergebnis.append((ort, n))
    return ergebnis


def _offene(conn, pfade: Pfade) -> list[berichtsstand.Stand]:
    """Open reports of real customers on either path (`Stand.offen`), oldest first. Sample persons never count."""
    doks = [d for k in kundenkreis.echte(conn) for d in reversed(db.dokumente_von(conn, k.kunden_id))]
    doks.sort(key=lambda d: d.importiert)  # stable: same time keeps the import order of one customer
    return [s for s in (berichtsstand.stand(pfade, d) for d in doks) if s.offen]


def berechnen(conn, pfade: Pfade, e: Einstellungen | None, kunden, neue: list[NeuerBericht], staende) -> ZuTun:
    """Counts and the next thing to do: not yet read in > check open > released without Word (oldest first)."""
    offene = _offene(conn, pfade)
    ohne_word = sum(s.neue for s in staende)
    naechster = None
    if neue:
        naechster = f"/kunden/{neue[0].kunden_id}"
    elif offene:
        naechster = offene[0].link
    elif ohne_word:
        naechster = "/echtdaten"
    return ZuTun(nicht_eingelesen=len(neue), pruefung_offen=len(offene), ohne_word=ohne_word,
                 naechster=naechster, fremde=fremde_dateien(pfade))
