from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass

OCR_UNSICHER = "ocr_unsicher"
ZEICHEN = "zeichen"
EINHEIT = "einheit"
FLAG = "flag"
FORMAT = "format"
ECHTWERT = "echtwert"
ZUORDNUNG = "zuordnung"
VOLLSTAENDIGKEIT = "vollstaendigkeit"
PLAUSIBEL = "plausibel"  # value outside the plausibility range of the parameter table (soft)
REFERENZ = "referenz"  # reference range differs from the one remembered for this lab (soft)
BEREICH = "bereich"
PROBENDATUM = "probendatum"
BEFUNDDATUM = "befunddatum"
# PDF path (redaction)
SCHWAERZ_TREFFER = "schwaerz_treffer"
LESBARKEIT = "lesbarkeit"
NAME_FEHLT = "name_fehlt"
BESCHRIFTUNG_FEHLT = "beschriftung_fehlt"
FARBE = "farbe"
# Final check right before writing found customer data (hard, acceptable per report and content hash)
SCHLUSSPRUEFUNG = "schlusspruefung"
# PDF path: name missing but the birth date matches - shown as settled, never blocks (decision 2026-11-18/1)
ZUGEORDNET = "zugeordnet"
GRAFIK = "grafik"  # graphic area: customer value (hard) or date/number pattern (soft, rule grafik|format|bN)
# PDF path: no learned header/footer kind recognised on a page (largest margin applied; soft, blocks until confirmed)
RAND_NICHT_ERKANNT = "rand_nicht_erkannt"
# PDF path: a template box "only where X is" found X on no page (black nowhere; soft, blocks until confirmed)
BESCHRIFTUNG_NIRGENDS = "beschriftung_nirgends"


def kurz_hash(text: str) -> str:
    """Short stable hash for check point keys: a key may depend on a value, but never contain it."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


@dataclass
class Fund:
    """Ein Pruef-Fund. Meldungen koennen Echtdaten enthalten und bleiben im Tresor."""

    art: str
    meldung: str
    zeile: int | None = None
    rolle: str | None = None
    seite: int | None = None
    bbox: list[float] | None = None
    hart: bool = False
    vorschlag: str | None = None
    status: str = "offen"
    regel: str | None = None  # report-independent rule key of a template check point (see pruefpunkte), never values

    @property
    def schluessel(self) -> str:
        return f"{self.art}|{self.zeile}|{self.rolle}|{self.meldung}"

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> Fund:
        return Fund(**d)
