"""Routes of the template overview (/vorlagen). Helpers come from `app.state` (set in `create_app`):
`pfade` and `seite` (template rendering)."""
from __future__ import annotations

import json
from datetime import datetime

from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from labor_app import db, kundenkreis
from labor_app import vorlagen_verwaltung as verwaltung
from labor_app.pipeline import pdfweg
from labor_app.pipeline import schwaerzung as sz
from labor_app.pipeline import vorlage as vorlage_mod

router = APIRouter()


def verbindung(request: Request):
    conn = db.verbinden(request.app.state.pfade.db)
    try:
        yield conn
    finally:
        conn.close()


def schwaerz_je_labor(pfade, conn) -> dict[str, list[dict]]:
    """Redaction templates grouped by lab, each with the reports that currently follow it."""
    je_name: dict[str, list[db.Dokument]] = {}
    for k in kundenkreis.echte(conn):  # reports of sample persons are no list entry
        for dok in db.dokumente_von(conn, k.kunden_id):
            vorlage = pdfweg.zustand(pfade, dok.dokument_id)["vorlage"]
            if vorlage:
                je_name.setdefault(vorlage["name"], []).append(dok)
    gruppen: dict[str, list[dict]] = {}
    for vl in sorted(sz.alle_laden(pfade.schwaerz_vorlagen), key=lambda x: (x.labor.lower(), x.name.lower())):
        datei = pfade.schwaerz_vorlagen / sz.dateiname(vl.name)
        geaendert = datetime.fromtimestamp(datei.stat().st_mtime).strftime("%d.%m.%Y %H:%M") if datei.exists() else "–"
        gruppen.setdefault(vl.labor, []).append(
            {"vorlage": vl, "dokumente": je_name.get(vl.name, []), "geaendert": geaendert})
    return gruppen


@router.get("/vorlagen", response_class=HTMLResponse)
def vorlagen_uebersicht(request: Request, conn=Depends(verbindung)):
    pfade = request.app.state.pfade
    eintraege = []
    for p in sorted(pfade.vorlagen.glob("*.json")):
        eintrag = {"datei": p.name, "geaendert": datetime.fromtimestamp(p.stat().st_mtime).strftime("%d.%m.%Y %H:%M"),
                   "vorlage": None, "fehler": None, "probleme": [], "dokumente": []}
        eintraege.append(eintrag)
        try:
            vorlage = vorlage_mod.Vorlage.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except (ValueError, OSError, TypeError) as e:
            eintrag["fehler"] = str(e)
            continue
        eintrag["vorlage"] = vorlage
        eintrag["probleme"] = vorlage.validieren()
        for dok in db.dokumente_mit_vorlage(conn, vorlage.name):
            eintrag["dokumente"].append({"dok": dok, "kunde": db.kunde_laden(conn, dok.kunden_id)})
    return request.app.state.seite(request, "vorlagen.html", eintraege=eintraege,
                                   schwaerz_je_labor=schwaerz_je_labor(pfade, conn),
                                   korb={art: verwaltung.papierkorb(pfade, art) for art in verwaltung.ARTEN})


def _zurueck(meldung: str | None = None, fehler: str | None = None) -> RedirectResponse:
    url = "/vorlagen"
    if meldung:
        url += f"?meldung={quote(meldung)}"
    elif fehler:
        url += f"?fehler={quote(fehler)}"
    return RedirectResponse(url, status_code=303)


@router.post("/vorlagen/umbenennen")
def vorlage_umbenennen(request: Request, art: str = Form(""), alt: str = Form(""), neu: str = Form(""),
                       conn=Depends(verbindung)):
    try:
        verwaltung.umbenennen(request.app.state.pfade, conn, art, alt, neu)
    except verwaltung.VerwaltungsFehler as e:
        return _zurueck(fehler=str(e))
    if neu.strip() == alt:
        return _zurueck(meldung="Der Name ist gleich geblieben.")
    return _zurueck(meldung=f"Die Vorlage heißt jetzt „{neu.strip()}“.")


@router.post("/vorlagen/loeschen")
def vorlage_loeschen(request: Request, art: str = Form(""), name: str = Form(""), conn=Depends(verbindung)):
    try:
        verwaltung.loeschen(request.app.state.pfade, conn, art, name)
    except verwaltung.VerwaltungsFehler as e:
        return _zurueck(fehler=str(e))
    return _zurueck(meldung=f"Die Vorlage „{name}“ liegt jetzt im Papierkorb. Du kannst sie von dort zurückholen.")


@router.post("/vorlagen/wiederherstellen")
def vorlage_wiederherstellen(request: Request, art: str = Form(""), datei: str = Form(""),
                             neuer_name: str = Form("")):
    try:
        name = verwaltung.wiederherstellen(request.app.state.pfade, art, datei, neuer_name or None)
    except verwaltung.VerwaltungsFehler as e:
        return _zurueck(fehler=str(e))
    return _zurueck(meldung=f"Die Vorlage „{name}“ ist wieder da.")
