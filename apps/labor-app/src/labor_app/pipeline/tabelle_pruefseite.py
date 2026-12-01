"""Answers on the report page of the table path that need more than "Passt so", and confirmations carried over from
"Labor anlernen": "Ist rot" at an unclear colour, a sample date typed by hand, and a birth date deviation the user
already confirmed while tapping it. All of them hold for this report only. The log names kind and position, never
values."""
from __future__ import annotations

from labor_app.config import Pfade
from labor_app.pipeline import assistent
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline.boxes import Seite
from labor_app.pipeline.funde import FARBE, ZUORDNUNG, Fund
from labor_app.pipeline import tabelle
from labor_app.pipeline.tabelle import AUFFAELLIG, probendatum_von_hand

BEIM_ANLERNEN = "geburtsdatum_abweichung"  # value of `bestaetigt_beim_anlernen[key]`
# Texts of the check point cards (report page): what each extra answer does, and why.
TEXTE = {
    "farbe_was_passiert": tabelle.FARBE_WAS_PASSIERT,
    "farbe_warum": tabelle.FARBE_WARUM,
    "probendatum_was_passiert": tabelle.PROBENDATUM_WAS_PASSIERT,
    "probendatum_warum": tabelle.PROBENDATUM_WARUM,
    "beim_anlernen": "beim Antippen im Assistenten bestätigt",
}


def als_rot_markieren(pfade: Pfade, conn, dokument_id: str, zeile: int) -> str:
    """"Ist rot": the value of row `zeile` goes to Claude marked "auffällig". Only where the colour is an open
    question. -> status"""
    v._nicht_freigegeben(conn, dokument_id)
    roh = v._roh_laden(pfade, dokument_id)
    if not any(f.art == FARBE and f.zeile == zeile and f.status == "offen" for f in map(Fund.from_dict, roh["funde"])):
        raise ValueError("Bei dieser Zeile ist die Farbe keine offene Frage mehr.")
    status = v.zelle_korrigieren(pfade, conn, dokument_id, zeile, "flag", AUFFAELLIG)
    v._protokoll(pfade, dokument_id, f"farbe zeile={zeile} ist rot (von Hand)")
    return status


def probendatum_eintragen(pfade: Pfade, conn, dokument_id: str, text: str) -> str:
    """Sample date typed by hand (TT.MM.JJJJ) for this report, when the template reads none. -> status"""
    v._nicht_freigegeben(conn, dokument_id)
    roh = v._roh_laden(pfade, dokument_id)
    if roh["vorlage"] is None:
        raise ValueError("Für diesen Bericht gibt es noch keine Vorlage. Lerne zuerst das Labor an.")
    datum = probendatum_von_hand(text, v._kunde_zum_dokument(conn, dokument_id).geburtsdatum)
    roh["felder"]["probendatum"] = datum
    roh["probendatum_von_hand"] = datum
    v._roh_speichern(pfade, dokument_id, roh)
    v._protokoll(pfade, dokument_id, "probendatum von Hand eingetragen")
    return v._neu_pruefen(pfade, conn, dokument_id)


def _abweichungen(funde: list[Fund]) -> list[Fund]:
    """Open soft assignment check points. Called only when the read birth date differs from the customer's: then
    the deviation is the only assignment check point there is."""
    return [f for f in funde if f.art == ZUORDNUNG and not f.hart and f.status == "offen"]


def vorschau_markieren(funde: list[Fund], seiten: list[Seite], einteilung: dict, gelesen: str | None,
                       geburtsdatum) -> list[str]:
    """Wizard preview (nothing stored): the deviation confirmed while tapping shows as confirmed. -> its keys"""
    if not assistent.anlernen_bestaetigt(seiten, einteilung, gelesen, geburtsdatum):
        return []
    treffer = _abweichungen(funde)
    for f in treffer:
        f.status = "bestaetigt"
    return [f.schluessel for f in treffer]


def beim_anlernen_bestaetigen(pfade: Pfade, conn, dokument_id: str, seiten: list[Seite], einteilung: dict) -> str | None:
    """After the wizard applied its template: a birth date deviation confirmed in step 4 ("Labor hat sich vertippt",
    with the tick) is confirmed for this report too, so the report page does not ask again. Only if the template
    reads exactly the tapped date for this very customer. -> new status, or None if nothing was confirmed."""
    roh = v._roh_laden(pfade, dokument_id)
    if roh["vorlage"] is None:
        return None
    kunde = v._kunde_zum_dokument(conn, dokument_id)
    if not assistent.anlernen_bestaetigt(seiten, einteilung, roh["felder"].get("geburtsdatum"), kunde.geburtsdatum):
        return None
    treffer = _abweichungen([Fund.from_dict(f) for f in roh["funde"]])
    if not treffer:
        return None
    vermerk = roh.setdefault("bestaetigt_beim_anlernen", {})
    for f in treffer:
        if f.schluessel not in roh["bestaetigt"]:
            roh["bestaetigt"].append(f.schluessel)
        vermerk[f.schluessel] = BEIM_ANLERNEN
    v._roh_speichern(pfade, dokument_id, roh)
    v._protokoll(pfade, dokument_id, f"{ZUORDNUNG} {BEIM_ANLERNEN} beim Anlernen bestaetigt")
    return v._neu_pruefen(pfade, conn, dokument_id)
