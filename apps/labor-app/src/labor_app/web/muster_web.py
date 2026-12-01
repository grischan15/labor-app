"""Training a lab without a customer: a sample report (Musterbericht) of an internal sample person.

The report is read in with the same function as an upload on a customer page (`verarbeiten.importieren`), but no
copy goes into an intake folder and no folder is created anywhere: a sample report never reaches Claude_Arbeit, a
customer or intake folder, or a list of customers. Deleting it removes the person row, the report and its originals.
Helpers come from `app.state` (set in `create_app`): `pfade`, `seite`."""
from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from labor_app import db, kundenkreis
from labor_app.pipeline import verarbeiten as v

router = APIRouter()

MAX_UPLOAD = 30 * 1024 * 1024  # same limit as the upload on a customer page

# The mandatory window of the page: (what you do, why) - text of spec goal 8
HINWEIS = (
    "Wähle die PDF des Musterberichts und tippe Name und Geburtsdatum der Person im Musterbericht ein. Danach lernst "
    "du mit denselben Assistenten wie beim Kunden an: „Schwärzen anlernen“ und/oder „Tabelle anlernen“.",
    "Die App prüft beim Anlernen, dass genau diese Angaben schwarz werden. Sie werden nur für das Anlernen gebraucht "
    "und mit dem Musterbericht gelöscht. Ein Musterbericht geht nie an Claude und landet in keinem Kundenordner.",
)


def verbindung(request: Request):
    conn = db.verbinden(request.app.state.pfade.db)
    try:
        yield conn
    finally:
        conn.close()


def _muster_dokument_oder_404(conn, dokument_id: str) -> db.Dokument:
    """A report of a sample person; any other id (a real customer's report, unknown, malformed) is a 404."""
    dok = db.dokument_laden(conn, dokument_id) if re.fullmatch(r"[0-9a-f]{32}", dokument_id) else None
    if dok is None or not kundenkreis.ist_muster(conn, dok.kunden_id):
        raise HTTPException(404, "Musterbericht nicht gefunden")
    return dok


def _seite(request: Request, conn, status: int = 200, **daten) -> HTMLResponse:
    offen = [d for _k, doks in kundenkreis.muster_liste(conn) for d in doks]
    antwort = request.app.state.seite(request, "muster.html", hinweis=HINWEIS, offen=offen, **daten)
    antwort.status_code = status
    return antwort


@router.get("/labore/anlernen", response_class=HTMLResponse)
def anlernen_ansicht(request: Request, conn=Depends(verbindung)):
    return _seite(request, conn, werte={})


@router.post("/labore/anlernen", response_class=HTMLResponse)
def anlernen_anlegen(request: Request, datei: UploadFile = File(...), vorname: str = Form(""),
                     nachname: str = Form(""), geburtsdatum: str = Form(""), conn=Depends(verbindung)):
    werte = {"vorname": vorname, "nachname": nachname, "geburtsdatum": geburtsdatum}

    def fehler(text: str) -> HTMLResponse:
        return _seite(request, conn, status=400, werte=werte, fehler=text)

    try:
        geb = datetime.strptime(geburtsdatum.strip(), "%d.%m.%Y").date()
    except ValueError:
        return fehler("Bitte gib das Geburtsdatum als TT.MM.JJJJ ein, zum Beispiel 05.03.1980.")
    inhalt = datei.file.read(MAX_UPLOAD + 1)
    if len(inhalt) > MAX_UPLOAD:
        return fehler("Datei ist größer als 30 MB.")
    if not inhalt.startswith(b"%PDF"):
        return fehler("Das ist keine PDF-Datei.")
    try:
        kunde = kundenkreis.muster_anlegen(conn, vorname, nachname, geb)
    except ValueError as e:
        return fehler(str(e))
    pfade = request.app.state.pfade
    try:
        dokument_id = v.importieren(pfade, conn, kunde.kunden_id, inhalt)  # no copy into an intake folder
    except Exception as e:
        kundenkreis.muster_loeschen(pfade, conn, kunde.kunden_id)  # fail closed: nothing stays behind
        return fehler(str(e) if isinstance(e, ValueError) else "Die PDF-Datei konnte nicht gelesen werden.")
    return RedirectResponse(f"/dokumente/{dokument_id}/anlernen", status_code=303)


@router.get("/labore/anlernen/{dokument_id}", response_class=HTMLResponse)
def anlernen_gespeichert(request: Request, dokument_id: str, conn=Depends(verbindung)):
    dok = _muster_dokument_oder_404(conn, dokument_id)
    return _seite(request, conn, werte={}, gespeichert=dok)


@router.post("/labore/anlernen/{dokument_id}/loeschen")
def anlernen_loeschen(request: Request, dokument_id: str, conn=Depends(verbindung)):
    dok = _muster_dokument_oder_404(conn, dokument_id)
    try:
        kundenkreis.muster_loeschen(request.app.state.pfade, conn, dok.kunden_id)
    except (ValueError, OSError):
        return RedirectResponse("/labore/anlernen?fehler=" + quote(
            "Der Musterbericht konnte nicht ganz gelöscht werden. Versuch es noch einmal."), status_code=303)
    return RedirectResponse("/labore/anlernen?meldung=" + quote("Musterbericht gelöscht."), status_code=303)
