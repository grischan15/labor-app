from __future__ import annotations

import hashlib
import os
import re
import shutil
from datetime import date
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document

from labor_app import db, kundenkreis
from labor_app.config import Pfade
from labor_app.kunden import fertig_ordner

FELDER = ("NAME", "VORNAME", "NACHNAME", "GEBURTSDATUM", "GESCHLECHT")
_PLATZHALTER = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")
_ID_MARKE = re.compile(r"\[(K\d{4}|\d{4}-\d{2}-[A-Z]{3}\d*)\]")
_FREIE_ID = re.compile(r"(?<![\w-])(?:K\d{4}|\d{4}-\d{2}-[A-Z]{3}\d*)(?![\w-])")
_GESCHLECHT = {"m": "männlich", "w": "weiblich", "d": "divers"}
_TRENNZEILE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_FETT = re.compile(r"\*\*(.+?)\*\*")


def _wert(kunde: db.Kunde, feld: str) -> str:
    return {
        "NAME": kunde.name,
        "VORNAME": kunde.vorname,
        "NACHNAME": kunde.nachname,
        "GEBURTSDATUM": kunde.geburtsdatum.strftime("%d.%m.%Y"),
        "GESCHLECHT": _GESCHLECHT.get(kunde.geschlecht, kunde.geschlecht),
    }[feld]


def ersetzen(text: str, kunde: db.Kunde) -> tuple[str, list[str]]:
    fehler: list[str] = []

    def platzhalter(m: re.Match) -> str:
        inhalt = m[1]
        teile = inhalt.split(".")
        if len(teile) != 2:
            fehler.append(f"Unbekannter Platzhalter {{{{{inhalt}}}}}")
            return m[0]
        kid, feld = teile[0].strip(), teile[1].strip()
        if kid != kunde.kunden_id:
            fehler.append(f"Fremde Kunden-ID in {{{{{inhalt}}}}} (erwartet {kunde.kunden_id})")
            return m[0]
        if feld not in FELDER:
            fehler.append(f"Unbekanntes Feld in {{{{{inhalt}}}}} (erlaubt: {', '.join(FELDER)})")
            return m[0]
        return _wert(kunde, feld)

    def marke(m: re.Match) -> str:
        if m[1] != kunde.kunden_id:
            fehler.append(f"Fremde Kunden-ID [{m[1]}] (erwartet {kunde.kunden_id})")
            return m[0]
        return kunde.name

    ergebnis = _PLATZHALTER.sub(platzhalter, text)
    ergebnis = _ID_MARKE.sub(marke, ergebnis)
    for m in _FREIE_ID.finditer(ergebnis):
        if m[0] != kunde.kunden_id:
            fehler.append(f"Fremde Kunden-ID {m[0]} im Text")
    if "{{" in ergebnis or "}}" in ergebnis:
        fehler.append("Unvollständiger Platzhalter ({{ oder }} ohne Gegenstück)")
    return ergebnis, fehler


def _absatz_mit_fett(absatz, text: str) -> None:
    pos = 0
    for m in _FETT.finditer(text):
        if m.start() > pos:
            absatz.add_run(text[pos:m.start()])
        absatz.add_run(m[1]).bold = True
        pos = m.end()
    if pos < len(text):
        absatz.add_run(text[pos:])


def _zellen(zeile: str) -> list[str]:
    inhalt = zeile.strip()
    if inhalt.startswith("|"):
        inhalt = inhalt[1:]
    if inhalt.endswith("|") and not inhalt.endswith("\\|"):
        inhalt = inhalt[:-1]
    return [z.replace("\\|", "|").strip() for z in re.split(r"(?<!\\)\|", inhalt)]


def markdown_zu_docx(md: str, ziel: Path) -> None:
    doc = Document()
    zeilen = md.splitlines()
    i = 0
    while i < len(zeilen):
        zeile = zeilen[i]
        if zeile.lstrip().startswith("|"):
            block = []
            while i < len(zeilen) and zeilen[i].lstrip().startswith("|"):
                if not _TRENNZEILE.match(zeilen[i].strip()):
                    block.append(_zellen(zeilen[i]))
                i += 1
            if not block:
                continue
            spalten = max(len(r) for r in block)
            tabelle = doc.add_table(rows=len(block), cols=spalten)
            tabelle.style = "Table Grid"
            for r, werte in enumerate(block):
                for c, wert in enumerate(werte):
                    tabelle.cell(r, c).text = wert
                    if r == 0:
                        for run in tabelle.cell(r, c).paragraphs[0].runs:
                            run.bold = True
            continue
        kopf = re.match(r"^(#{1,6})\s+(.*)$", zeile)
        if kopf:
            doc.add_heading(kopf[2].strip(), level=min(len(kopf[1]), 4))
        elif zeile.startswith(("- ", "* ")):
            _absatz_mit_fett(doc.add_paragraph(style="List Bullet"), zeile[2:].strip())
        elif zeile.strip():
            _absatz_mit_fett(doc.add_paragraph(), zeile.strip())
        i += 1
    ziel.parent.mkdir(parents=True, exist_ok=True)
    tmp = ziel.with_name(ziel.name + ".tmp")
    try:
        doc.save(str(tmp))
        os.replace(tmp, ziel)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@dataclass
class Ergebnis:
    quelle: str
    ziel: Path | None
    fehler: list[str] = field(default_factory=list)
    uebersprungen: bool = False
    # protocols folder missing in the customer folder: the Word went to Fertig only, the page asks before creating it
    ordner_fehlt: Path | None = None
    kunden_id: str | None = None


MAX_AUSWERTUNG = 1_000_000  # characters; a pasted evaluation is far smaller


def auswertung_speichern(pfade: Pfade, kunde: db.Kunde, text: str, heute: date | None = None) -> Path:
    """Store an evaluation pasted from a Claude chat as Claude_Arbeit/<ID>/berichte/<date>_Auswertung.md.
    Fail closed: that folder is visible to Claude, so text containing this person's name or birth date is refused."""
    text = text.replace("\r\n", "\n")
    if not text.strip():
        raise ValueError("Das Textfeld ist leer. Kopiere Claudes Antwort aus dem Chat und füge sie ein.")
    if len(text) > MAX_AUSWERTUNG:
        raise ValueError("Der Text ist zu lang für eine Auswertung.")
    from labor_app.pipeline.pruefung import echtwerte_im_text  # late import: keeps the Word path light
    treffer = echtwerte_im_text(text, kunde)
    if treffer:
        raise ValueError(f"Im Text steht {' und '.join(treffer)} der Person. Der Ordner ist für Claude sichtbar, "
                         f"deshalb speichert die App das nicht. Nimm Claudes Antwort unverändert (mit Platzhaltern) "
                         f"oder entferne den Namen.")
    ordner = pfade.claude_arbeit / kunde.kunden_id / "berichte"
    ordner.mkdir(parents=True, exist_ok=True)
    stamm = f"{(heute or date.today()):%Y-%m-%d}_Auswertung"
    ziel, n = ordner / f"{stamm}.md", 1
    while ziel.exists():
        n += 1
        ziel = ordner / f"{stamm}_{n:02d}.md"
    tmp = ziel.with_name(ziel.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, ziel)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return ziel


@dataclass
class KundenStand:
    """What "Echtdaten einsetzen" would do for one customer - read only, nothing is written."""
    kunde: db.Kunde
    auswertungen: list[tuple[str, str]]  # (file name, "neu" | "eingesetzt" | "geaendert")
    problem: str | None = None

    @property
    def neue(self) -> int:
        return sum(1 for _, stand in self.auswertungen if stand != "eingesetzt")


def uebersicht(pfade: Pfade, conn, ziel_ordner: Callable[[db.Kunde], Path | None] | None = None) -> list[KundenStand]:
    """Every customer with the evaluations in Claude_Arbeit/<ID>/berichte and their state, before inserting."""
    staende: list[KundenStand] = []
    for kunde in kundenkreis.echte(conn):
        auswertungen = []
        for md in sorted((pfade.claude_arbeit / kunde.kunden_id / "berichte").glob("*.md")):
            gemerkt = db.eingesetzt_hash(conn, f"{kunde.kunden_id}/berichte/{md.name}")
            if gemerkt is None:
                stand = "neu"
            else:
                h = hashlib.sha256(md.read_text(encoding="utf-8-sig").encode("utf-8")).hexdigest()
                stand = "eingesetzt" if h == gemerkt else "geaendert"
            auswertungen.append((md.name, stand))
        problem = None
        if auswertungen and ziel_ordner is not None:
            ordner = ziel_ordner(kunde)
            if ordner is None:
                problem = "Der Kundenordner ist nicht zugeordnet. Ordne ihn auf der Kundenseite zu. Warum: Sonst weiß die App nicht, wohin das Word gehört, und sie rät nie."
            elif not ordner.is_dir():
                problem = f"Ordner {ordner.name} fehlt"
        staende.append(KundenStand(kunde, auswertungen, problem))
    return staende


def _freier_name(ordner: Path, stem: str) -> Path:
    """First free '<stem>.docx', '<stem>_02.docx', ... - never overwrites an existing file."""
    ziel = ordner / f"{stem}.docx"
    n = 2
    while ziel.exists():
        ziel = ordner / f"{stem}_{n:02d}.docx"
        n += 1
    return ziel


def berichte_einsetzen(pfade: Pfade, conn, ziel_ordner: Callable[[db.Kunde], Path | None] | None = None) -> list[Ergebnis]:
    ergebnisse: list[Ergebnis] = []
    for kid_ordner in sorted(p for p in pfade.claude_arbeit.iterdir() if p.is_dir() and db.ID_REGEX.fullmatch(p.name)):
        berichte = sorted((kid_ordner / "berichte").glob("*.md"))
        kunde = db.kunde_laden(conn, kid_ordner.name)
        for md in berichte:
            quelle = f"{kid_ordner.name}/berichte/{md.name}"
            if kunde is None:
                ergebnisse.append(Ergebnis(quelle, None, [f"Unbekannte Kunden-ID {kid_ordner.name}"]))
                continue
            fehlt: Path | None = None
            if ziel_ordner is None:
                ordner = fertig_ordner(pfade, kunde)
            else:
                ordner = ziel_ordner(kunde)
                if ordner is None:
                    ergebnisse.append(Ergebnis(quelle, None, ["Der Kundenordner ist nicht zugeordnet. Ordne ihn auf der Kundenseite zu. Warum: Sonst weiß die App nicht, wohin das Word gehört, und sie rät nie."]))
                    continue
                if not ordner.is_dir():
                    # never create it silently in the customer archive: write to Fertig, the page asks first
                    fehlt, ordner = ordner, fertig_ordner(pfade, kunde)
                    ordner.mkdir(parents=True, exist_ok=True)
            try:
                roh = md.read_text(encoding="utf-8-sig")
                h = hashlib.sha256(roh.encode("utf-8")).hexdigest()
                gemerkt = db.eingesetzt_hash(conn, quelle)
                if gemerkt == h:
                    if fehlt is not None:  # keep asking while the folder is missing
                        ergebnisse.append(Ergebnis(quelle, _letzte_word(ordner, md.stem), [], uebersprungen=True,
                                                   ordner_fehlt=fehlt, kunden_id=kunde.kunden_id))
                    else:
                        ergebnisse.append(Ergebnis(quelle, None, [], uebersprungen=True))
                    continue
                if gemerkt is None and ziel_ordner is None:
                    # sandbox target without a remembered hash (e.g. after the ID migration): a Word file that is
                    # not older than the report stays as it is (it may have been edited by hand)
                    alt = ordner / f"{md.stem}.docx"
                    if alt.exists() and alt.stat().st_mtime >= md.stat().st_mtime:
                        ergebnisse.append(Ergebnis(quelle, alt, [], uebersprungen=True))
                        continue
                text, fehler = ersetzen(roh, kunde)
                if fehler:
                    ergebnisse.append(Ergebnis(quelle, None, fehler))
                    continue
                ziel = _freier_name(ordner, md.stem)
                markdown_zu_docx(text, ziel)
                db.eingesetzt_merken(conn, quelle, h, str(ziel))
            except Exception as exc:
                ergebnisse.append(Ergebnis(quelle, None, [f"Verarbeitung fehlgeschlagen: {type(exc).__name__}: {exc}"]))
                continue
            ergebnisse.append(Ergebnis(quelle, ziel, ordner_fehlt=fehlt,
                                       kunden_id=kunde.kunden_id if fehlt is not None else None))
    return ergebnisse


def _letzte_word(ordner: Path, stem: str) -> Path | None:
    """Newest '<stem>.docx' / '<stem>_NN.docx' in a folder (the Word written there last), or None."""
    treffer = [p for p in ordner.glob(f"{stem}*.docx") if re.fullmatch(re.escape(stem) + r"(_\d{2,})?", p.stem)]
    return max(treffer, key=lambda p: p.stat().st_mtime_ns, default=None)


def in_protokolle_ablegen(pfade: Pfade, kunde: db.Kunde, protokolle: Path, datei: str) -> Path:
    """After the click 'Anlegen und Word hineinlegen': create the (empty) protocols folder inside the existing
    customer folder and copy one Word file from Fertig into it. Never overwrites, never creates the customer folder."""
    if not datei or datei != Path(datei).name or not datei.lower().endswith(".docx"):
        raise ValueError("Diese Datei gibt es nicht.")
    quelle = fertig_ordner(pfade, kunde) / datei
    if not quelle.is_file():
        raise ValueError("Diese Datei gibt es nicht.")
    if not protokolle.parent.is_dir():
        raise ValueError(f"Den Kundenordner {protokolle.parent.name} gibt es nicht (mehr). Prüfe die Zuordnung "
                         f"auf der Kundenseite.")
    protokolle.mkdir(exist_ok=True)  # only this one empty folder, no parents
    ziel = _freier_name(protokolle, Path(datei).stem)
    shutil.copy2(quelle, ziel)
    return ziel
