"""In-app help page: one static page with ten fixed anchors, reachable before setup is done."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

TITEL = {
    "wo-liegt-was": "Wo liegt was",
    "einrichtung": "Einrichtung",
    "ablauf": "Täglicher Ablauf",
    "bestehende-kundenordner": "Bestehende Kundenordner einrichten",
    "tabelle-oder-pdf": "Tabelle oder PDF?",
    "anlernen": "Ein neues Labor anlernen",
    "was-claude-bekommt": "Was Claude bekommt",
    "cowork": "Cowork",
    "sicherung": "Sicherung, Kunde löschen, Freigabe zurückziehen",
    "wenn-es-hakt": "Wenn etwas hakt",
    "hinweise": "Hinweisfenster wieder einschalten",
}
ANKER = tuple(TITEL)
HINWEIS_SCHLUESSEL = ("labor-app.wizard.hinweise", "labor-app.schwaerz.hinweise")


def routen_hilfe(app: FastAPI, vorlagen: Jinja2Templates) -> None:
    @app.get("/hilfe", response_class=HTMLResponse)
    def hilfe(request: Request):
        return vorlagen.TemplateResponse(request, "hilfe.html", {
            "anker": ANKER, "titel_je_anker": TITEL, "hinweis_schluessel": list(HINWEIS_SCHLUESSEL),
            "meldung": None, "fehler": None})
