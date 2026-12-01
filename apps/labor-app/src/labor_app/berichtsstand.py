"""State of one report across both paths (PDF and table): one status text, one link, one release rule.

The customer page reads only `Stand`. The check pages keep their own texts (`STATUS_TEXT`, `PDF_STATUS_TEXT`).
Fail closed: if the PDF path state cannot be read, the report counts as released ("unklar"), so it cannot be removed,
and its status never claims the lab is unknown.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from labor_app import db
from labor_app.config import Pfade
from labor_app.kunden import claude_ordner
from labor_app.pipeline import pdfweg

RISIKO_STUFEN = ("kein", "niedrig", "mittel", "hoch")  # as in fund_karten.js
STRICH = "–"
OHNE_VORLAGE = "Ohne Vorlage"  # lab text of a report redacted without template


@dataclass(frozen=True)
class Stand:
    dokument_id: str
    kunden_id: str
    wege: tuple[str, ...]  # released paths: (), ("pdf",), ("tabelle",), ("pdf", "tabelle")
    art: str  # "fertig" | "offen" | "anlernen" | "fehler" | "unklar" (CSS class s-<art>)
    status_text: str
    link: str  # page where the next step happens
    labor: str  # template name(s); both: "A · B"; none: "–"
    probendatum: str | None  # ISO; from the released path, else PDF, else table
    risiko: dict | None  # PDF path risk value (frozen at the release); table path: None
    risiko_text: str  # like the JS badge (fund_karten.js plaketteText), else "–"
    dateien: tuple[str, ...]  # file names for Claude of the released paths
    freigegeben_am: dict[str, str] = field(default_factory=dict)  # path -> "TT.MM.JJJJ"
    ohne_vorlage: bool = False  # PDF path runs "without template" (only this report is redacted)

    @property
    def freigegeben(self) -> bool:
        """True if any path is released or the PDF state is unreadable (fail closed for removing)."""
        return bool(self.wege) or self.art == "unklar"

    @property
    def offen(self) -> bool:
        return self.art in ("offen", "anlernen", "fehler")


def risiko_text(wert: dict | None) -> str:
    """Same text as `plaketteText` in fund_karten.js; "–" where the badge shows nothing."""
    stufe = wert.get("stufe") if isinstance(wert, dict) else None
    if not stufe or stufe == "kein" or stufe not in RISIKO_STUFEN:
        return STRICH
    posten = wert.get("posten") or []
    n = len(posten) if isinstance(posten, list) else 0
    return f"Risiko: {stufe} · {'1 Punkt' if n == 1 else f'{n} Punkte'} bestätigt"


def _tag(dt: datetime) -> str:
    return dt.strftime("%d.%m.%Y")


def _pdf_tag(risiko) -> str | None:
    if not isinstance(risiko, dict) or not isinstance(risiko.get("eingefroren"), str):
        return None
    try:
        return _tag(datetime.fromisoformat(risiko["eingefroren"]))
    except ValueError:
        return None


def _tabelle_tag(pfade: Pfade, dok: db.Dokument) -> str | None:
    if not dok.ausgabe:
        return None
    try:
        datei = claude_ordner(pfade, dok.kunden_id) / "anonym" / dok.ausgabe
        return _tag(datetime.fromtimestamp(datei.stat().st_mtime))
    except (OSError, ValueError):
        return None


def _pdf_vorlage(z: dict) -> str | None:
    v = z.get("vorlage")
    name = v.get("name") if isinstance(v, dict) else None
    return name if isinstance(name, str) and name else None


def _pdf_probendatum(z: dict) -> str | None:
    try:
        d = pdfweg._probendatum(z)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return d.isoformat() if d else None


def _labor(namen: list[str | None]) -> str:
    sichtbar: list[str] = []
    for n in namen:
        if n and n not in sichtbar:
            sichtbar.append(n)
    return " · ".join(sichtbar) if sichtbar else STRICH


def stand(pfade: Pfade, dok: db.Dokument, schwaerz_passt: Callable[[db.Dokument], bool] | None = None) -> Stand:
    """State of `dok` on both paths; the first matching row of the status table in the plan wins."""
    did = dok.dokument_id
    pdf_link, tab_link, dok_link = f"/dokumente/{did}/pdf", f"/dokumente/{did}?weg=tabelle", f"/dokumente/{did}"
    tab_frei = dok.status == "freigegeben" or bool(dok.ausgabe)
    tab_tag = _tabelle_tag(pfade, dok) if tab_frei else None

    try:
        z = pdfweg.zustand(pfade, did)
        if not isinstance(z, dict):
            raise ValueError("pdf path state is not an object")
    except (OSError, ValueError, TypeError):
        # unreadable: never "Labor unbekannt", counts as released so removing stays locked
        return Stand(dokument_id=did, kunden_id=dok.kunden_id, wege=("tabelle",) if tab_frei else (),
                     art="unklar", status_text="Stand nicht lesbar – bitte öffnen", link=pdf_link,
                     labor=_labor([dok.vorlage]), probendatum=dok.probendatum, risiko=None, risiko_text=STRICH,
                     dateien=(dok.ausgabe,) if tab_frei and dok.ausgabe else (),
                     freigegeben_am={"tabelle": tab_tag} if tab_tag else {})

    p = z.get("status")
    ohne = z.get("ohne_vorlage") is True
    pdf_frei = p == "freigegeben" or bool(z.get("ausgabe"))
    wege = tuple(w for w, frei in (("pdf", pdf_frei), ("tabelle", tab_frei)) if frei)
    pdf_tag = _pdf_tag(z.get("risiko")) if pdf_frei else None

    if pdf_frei and tab_frei:
        art, text, link = "fertig", "✓ Als PDF und als Tabelle an Claude übergeben", pdf_link
    elif pdf_frei:
        art, text, link = "fertig", "✓ Als PDF an Claude übergeben" + (f" am {pdf_tag}" if pdf_tag else ""), pdf_link
    elif tab_frei:
        art, text, link = ("fertig", "✓ Als Tabelle an Claude übergeben" + (f" am {tab_tag}" if tab_tag else ""),
                           tab_link)
    elif p == "pruefen":
        art, text, link = "offen", "PDF: bitte prüfen", pdf_link
    elif p == "bereit":
        art, text, link = "offen", "PDF: bereit zur Freigabe", pdf_link
    elif p == "vorlage_mehrdeutig":
        art, text, link = "offen", "PDF: mehrere Schwärz-Vorlagen passen", pdf_link
    elif dok.status == "pruefen":
        art, text, link = "offen", "Tabelle: bitte prüfen", tab_link
    elif dok.status == "bereit":
        art, text, link = "offen", "Tabelle: bereit zur Freigabe", tab_link
    elif dok.status == "fehler":
        art, text, link = "fehler", "Fehler beim Einlesen", dok_link
    elif dok.status == "neu":
        art, text, link = "offen", "Neu – noch nicht gelesen", dok_link
    elif dok.status == "vorlage_fehlt" and ohne:
        art, text, link = "offen", "PDF: bitte prüfen", pdf_link
    elif dok.status == "vorlage_fehlt" and schwaerz_passt is not None and schwaerz_passt(dok):
        art, text, link = "offen", "PDF: bitte vorbereiten", dok_link
    elif dok.status == "vorlage_fehlt":
        art, text, link = "anlernen", "Labor unbekannt – bitte anlernen", dok_link
    else:
        # status outside the table: show it as open, never as released
        art, text, link = "offen", str(dok.status), dok_link

    pdf_name, pdf_datum = _pdf_vorlage(z), _pdf_probendatum(z)
    if ohne and not pdf_name:
        pdf_name = OHNE_VORLAGE
    if wege == ("tabelle",):
        labor, probendatum = _labor([dok.vorlage]), dok.probendatum or pdf_datum
    elif wege == ("pdf",):
        labor, probendatum = _labor([pdf_name]), pdf_datum or dok.probendatum
    else:
        labor, probendatum = _labor([pdf_name, dok.vorlage]), pdf_datum or dok.probendatum

    risiko = z.get("risiko") if wege != ("tabelle",) and isinstance(z.get("risiko"), dict) else None
    dateien = tuple(n for n in ((z.get("ausgabe") if pdf_frei else None), (dok.ausgabe if tab_frei else None))
                    if isinstance(n, str) and n)
    am = {w: t for w, t in (("pdf", pdf_tag), ("tabelle", tab_tag)) if t}
    return Stand(dokument_id=did, kunden_id=dok.kunden_id, wege=wege, art=art, status_text=text, link=link,
                 labor=labor, probendatum=probendatum, risiko=risiko, risiko_text=risiko_text(risiko),
                 dateien=dateien, freigegeben_am=am, ohne_vorlage=ohne)


# --- flow rail (left column on report page, assistant and check page) ---

VORLAGE_SCHRITTE = ("Anlernen", "Gespeichert", "Ändern (für künftige Berichte)")
BERICHT_SCHRITTE = ("Hochgeladen", "Prüfen", "Freigeben", "Cowork → Word")
OHNE_ZEILE = "Ohne Vorlage – nur dieser Bericht"
ORTE = ("assistent", "assistent_ohne", "bericht", "pruefseite")


def _bahn(texte: tuple[str, ...], aktiv: int | None, links: dict[int, str]) -> list[dict]:
    """Steps before `aktiv` are done; `aktiv` None means all done. Only done/active steps carry a link."""
    out = []
    for i, t in enumerate(texte):
        zustand = "aktiv" if i == aktiv else ("erledigt" if aktiv is None or i < aktiv else "offen")
        out.append({"text": t, "zustand": zustand, "link": links.get(i) if zustand != "offen" else None})
    return out


def _vorlage_zeile(vorlagen: list[str] | None) -> tuple[str | None, str]:
    """Which redaction template the rail names: (name line, sentence). None = not looked up at this place."""
    if vorlagen is None:
        return None, "Was du dort lernst, gilt für jeden künftigen Bericht dieses Labors."
    if not vorlagen:
        return ("Keine Vorlage erkannt",
                "Für diesen Bericht passt noch keine Vorlage. „PDF vorbereiten“ führt dich durchs Anlernen "
                "oder du schwärzt ihn ohne Vorlage.")
    if len(vorlagen) == 1:
        return (f"Erkannt: {vorlagen[0]}",
                "Diese Vorlage schwärzt den Bericht. Änderst du sie, gilt das für jeden künftigen Bericht "
                "dieses Labors.")
    return (f"Mehrere passen: {', '.join(vorlagen)}",
            "Beim Vorbereiten wählst du, welche Vorlage für diesen Bericht gilt.")


def ablauf(stand: Stand, ort: str, ohne_vorlage: bool = False, labor: str | None = None,
           kuerzel: str = "", probendatum: str | None = None, vorlagen: list[str] | None = None) -> dict:
    """Data for the flow rail partial `_ablauf.html`; the browser computes nothing itself. Each lane carries its
    own sentence, so what concerns the template and what concerns only this report stay apart. `vorlagen`: names of
    the redaction templates that fit this report (None = not looked up here)."""
    if ort not in ORTE:
        raise ValueError(f"unknown place: {ort}")
    ohne = bool(ohne_vorlage or ort == "assistent_ohne" or stand.ohne_vorlage)
    did = stand.dokument_id
    links = {0: f"/dokumente/{did}", 1: f"/dokumente/{did}/pdf", 2: f"/dokumente/{did}/pdf"}
    datum = probendatum or "ohne Datum"
    wer = f"{kuerzel}, {datum}" if kuerzel else datum

    if ort == "assistent" and not ohne:
        vorlage_satz = (f"Du arbeitest an der Vorlage für {labor}. " if labor
                        else "Du arbeitest an der Vorlage für dieses Labor. ")
        vorlage_satz += "Was du hier änderst, gilt für jeden künftigen Bericht dieses Labors."
        vorlage = _bahn(VORLAGE_SCHRITTE, 0, {})
        bericht = _bahn(BERICHT_SCHRITTE, 1, {0: links[0]})
        return {"vorlage_satz": vorlage_satz, "vorlage_name": None, "vorlage": vorlage,
                "bericht_satz": f"Dieser Bericht ({wer}) geht weiter, sobald die Vorlage gespeichert ist.",
                "bericht": bericht, "ohne_vorlage": False}

    bericht_satz = f"Du arbeitest an diesem Bericht ({wer}). Was du hier änderst, gilt nur für ihn."
    if stand.art == "fertig":
        aktiv = None
    elif ort == "assistent_ohne" or stand.art == "unklar":
        aktiv = 1
    elif "bereit zur Freigabe" in stand.status_text:
        aktiv = 2
    elif ort == "bericht" and stand.art in ("anlernen", "fehler"):
        aktiv = 0
    elif ort == "pruefseite" or stand.art == "offen":
        aktiv = 1
    else:
        aktiv = 1
    bericht = _bahn(BERICHT_SCHRITTE, aktiv, links)
    if ohne:
        vorlage = [{"text": OHNE_ZEILE, "zustand": "aktiv", "link": None}]
        name, vorlage_satz = None, "Dieser Bericht wird ohne Vorlage geschwärzt. Für künftige Berichte ändert sich nichts."
    else:
        name, vorlage_satz = _vorlage_zeile(vorlagen)
        if vorlagen == []:
            vorlage = _bahn(VORLAGE_SCHRITTE, None, {})
            for s in vorlage:
                s["zustand"] = "offen"
        else:
            vorlage = _bahn(VORLAGE_SCHRITTE, 2, {})  # template exists: learned and saved; changing is optional
            vorlage[2]["zustand"] = "offen"
    return {"vorlage_satz": vorlage_satz, "vorlage_name": name, "vorlage": vorlage,
            "bericht_satz": bericht_satz, "bericht": bericht, "ohne_vorlage": ohne}
