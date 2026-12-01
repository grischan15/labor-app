"""First-run setup page, shared form logic for the settings page, folder-dialog API and the request guards."""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from labor_app import marke
from labor_app.config import APP_DIR, PORT
from labor_app.einstellungen import (Einstellungen, kundenarchiv_pruefen, labordaten_pruefen, labordaten_vorschlag,
                                     speichern)
from labor_app.web import hilfe_web

HIER = Path(__file__).parent
LOKALE_HOSTS = ("127.0.0.1", "localhost")
NAMEN_FELDER = (("muster", "Muster-Kundenordner"), ("labor_eingang", "Eingangsordner für Laborberichte"),
                ("protokolle", "Ordner für Protokolle"), ("verknuepfung", "Name der Verknüpfung"))
STANDARD = Einstellungen(kundenarchiv=Path(), labordaten=Path())


def schutz_anbringen(app: FastAPI, erlaubte_hosts: list[str] | tuple[str, ...]) -> None:
    """Origin check for POST requests and DNS-rebinding protection (only local Host headers)."""
    erlaubte_origins = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}

    class OriginPruefung(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            origin = request.headers.get("origin")
            if request.method == "POST" and origin and origin not in erlaubte_origins:
                return Response("Nicht erlaubt", status_code=403)
            return await call_next(request)

    app.add_middleware(OriginPruefung)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(erlaubte_hosts))


def programmordner() -> Path:
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else APP_DIR


def werte_aus(e: Einstellungen | None) -> dict[str, str]:
    e = e or STANDARD
    leer = lambda p: "" if p is None or str(p) in ("", ".") else str(p)  # noqa: E731
    return {"kundenarchiv": leer(e.kundenarchiv), "labordaten": leer(e.labordaten), "muster": e.muster,
            "labor_eingang": e.labor_eingang, "protokolle": e.protokolle, "verknuepfung": e.verknuepfung,
            "autostart": "on" if e.autostart else "", "desktop": "on" if e.desktop else ""}


def _name_fehler(label: str, name: str) -> str | None:
    if not name or name in (".", "..") or any(z in name for z in '/\\:*?"<>|'):
        return f"{label}: Bitte einen einfachen Ordnernamen ohne Sonderzeichen und Schrägstriche eintragen."
    return None


def pruefen(werte: dict[str, str], vorher: Einstellungen | None = None,
            labordaten_fest: bool = False) -> tuple[Einstellungen | None, list[str]]:
    """Validate the submitted form. Returns the new settings (nothing written yet) or the list of messages."""
    fehler: list[str] = []
    archiv_text = werte.get("kundenarchiv", "").strip()
    if not archiv_text:
        fehler.append("Bitte wähle den Ordner mit deinen Kundenordnern.")
    archiv = Path(archiv_text) if archiv_text else None
    if archiv is not None:
        fehler += kundenarchiv_pruefen(archiv)
    if labordaten_fest and vorher is not None:
        labordaten = vorher.labordaten
    else:
        text = werte.get("labordaten", "").strip()
        if not text and archiv is not None:
            text = str(labordaten_vorschlag(archiv))
        labordaten = Path(text) if text else None
        if labordaten is None:
            fehler.append("Bitte wähle den Ordner für die Labordaten.")
    if archiv is not None and labordaten is not None:
        fehler += labordaten_pruefen(labordaten, archiv, programmordner())
    namen = {}
    for feld, label in NAMEN_FELDER:
        namen[feld] = werte.get(feld, "").strip()
        meldung = _name_fehler(label, namen[feld])
        if meldung:
            fehler.append(meldung)
    if fehler or archiv is None or labordaten is None:
        return None, fehler
    basis = vorher or STANDARD
    return Einstellungen(kundenarchiv=archiv, labordaten=labordaten, autostart=bool(werte.get("autostart")),
                         desktop=bool(werte.get("desktop")), sicherung_ziel=basis.sicherung_ziel, sicherung_zuletzt=basis.sicherung_zuletzt,
                         **namen), []


def anlegen_und_speichern(e: Einstellungen, datei: Path) -> list[str]:
    """Create the labor data folder, then write the settings. Returns messages on failure."""
    try:
        e.labordaten.mkdir(parents=True, exist_ok=True)
        speichern(e, datei)
    except OSError:
        return ["Der Labordaten-Ordner oder die Einstellungen konnten nicht angelegt werden. "
                "Prüfe, ob du dort schreiben darfst."]
    if getattr(sys, "frozen", False):
        from labor_app import windows

        try:
            windows.desktop_setzen(e.desktop, Path(sys.executable))
        except (OSError, subprocess.SubprocessError) as exc:  # not fatal: the app runs without the shortcut
            print(f"Desktop-Verknuepfung konnte nicht gesetzt werden: {type(exc).__name__}", file=sys.stderr)
    return []


def routen_ordner(app: FastAPI, ordner_waehler: Callable[[str, Path | None], Path | None]) -> None:
    """Folder dialog and suggestion endpoints used by the form script."""

    @app.post("/api/ordner-waehlen")
    async def ordner_waehlen(request: Request):
        try:
            daten = await request.json()
            titel = str(daten.get("titel") or "Ordner wählen")
            start = Path(daten["start"]) if daten.get("start") else None
        except (ValueError, AttributeError, TypeError):
            return JSONResponse({"fehler": "Ungültige Anfrage."}, status_code=400)
        gewaehlt = ordner_waehler(titel, start)
        return {"pfad": str(gewaehlt) if gewaehlt else None}

    @app.get("/api/labordaten-vorschlag")
    def vorschlag(kundenarchiv: str = ""):
        return {"pfad": str(labordaten_vorschlag(Path(kundenarchiv))) if kundenarchiv.strip() else None}


def vorlagen_umgebung() -> Jinja2Templates:
    t = Jinja2Templates(directory=HIER / "templates")
    stand = max((f.stat().st_mtime_ns for f in (HIER / "static").iterdir() if f.is_file()), default=0)
    t.env.globals.update(CLOUD_WARNUNG=None, ID_BANNER=lambda: None, V=f"?v={stand}", EINRICHTUNG=True)
    return t


def create_einrichtung_app(datei: Path, ordner_waehler, fertig: Callable[[], None],
                           vorher: Einstellungen | None = None,
                           erlaubte_hosts: list[str] | tuple[str, ...] = LOKALE_HOSTS,
                           beenden: Callable[[], None] | None = None) -> FastAPI:
    app = FastAPI(title="Labor-App Einrichtung", docs_url=None, redoc_url=None, openapi_url=None)
    schutz_anbringen(app, erlaubte_hosts)
    app.mount("/static", StaticFiles(directory=HIER / "static"), name="static")
    vorlagen = vorlagen_umgebung()
    marke.anbringen(app, vorlagen, marke.laden(), vorher)
    routen_ordner(app, ordner_waehler)
    hilfe_web.routen_hilfe(app, vorlagen)

    def formular(request: Request, werte: dict[str, str], fehler: list[str] | None = None,
                 neu_starten: bool = False) -> HTMLResponse:
        return vorlagen.TemplateResponse(request, "einrichtung.html", {
            "modus": "einrichtung", "aktion": "/", "werte": werte, "fehler_liste": fehler or [],
            "neu_starten": neu_starten, "meldung": None, "fehler": None, "namen_felder": NAMEN_FELDER})

    @app.get("/gesund")
    def gesund() -> dict:
        return {"ok": True, "einrichtung": True}

    @app.post("/beenden", response_class=HTMLResponse)
    def app_beenden():
        if beenden is not None:
            beenden()
        return HTMLResponse("<!doctype html><html lang=\"de\"><meta charset=\"utf-8\"><title>Beendet</title>"
                            "<p>Die Labor-App wurde beendet. Du kannst dieses Fenster schließen.</p></html>")

    @app.get("/", response_class=HTMLResponse)
    def start(request: Request, kundenarchiv: str = ""):
        werte = werte_aus(vorher)
        if kundenarchiv.strip():
            werte["kundenarchiv"] = kundenarchiv.strip()
        if werte["kundenarchiv"] and not werte["labordaten"]:
            werte["labordaten"] = str(labordaten_vorschlag(Path(werte["kundenarchiv"])))
        return formular(request, werte)

    @app.post("/", response_class=HTMLResponse)
    def absenden(request: Request, kundenarchiv: str = Form(""), labordaten: str = Form(""),
                 muster: str = Form(""), labor_eingang: str = Form(""), protokolle: str = Form(""),
                 verknuepfung: str = Form(""), autostart: str = Form(""), desktop: str = Form("")):
        werte = {"kundenarchiv": kundenarchiv, "labordaten": labordaten, "muster": muster,
                 "labor_eingang": labor_eingang, "protokolle": protokolle, "verknuepfung": verknuepfung,
                 "autostart": autostart, "desktop": desktop}
        e, fehler = pruefen(werte, vorher)
        if e is not None:
            fehler = anlegen_und_speichern(e, datei)
        if fehler or e is None:
            return formular(request, werte, fehler)
        fertig()
        return formular(request, werte_aus(e), neu_starten=True)

    return app
