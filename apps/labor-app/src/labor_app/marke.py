"""Branding next to the program: app name, help contact, footer. Without marke.json the app is plain "Labor-App".

marke.json (all fields optional): {"app_name": "...", "kontakt": "...", "fuss_name": "...", "logo_hell": "logo.svg",
"logo_dunkel": "logo-dunkel.svg", "logo_text": "..."}. Logo files sit in the same folder as marke.json.
A missing or broken file never stops the app; the affected field falls back to its default.
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.templating import Jinja2Templates

from labor_app.config import APP_DIR

if TYPE_CHECKING:
    from labor_app.einstellungen import Einstellungen

STANDARD_NAME = "Labor-App"
NAME_MAX = 40
TEXT_MAX = 80
LOGO_ENDUNGEN = (".svg", ".png")
_KEIN_DATEINAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')  # the name becomes a shortcut file name


@dataclass(frozen=True)
class Marke:
    app_name: str = STANDARD_NAME
    kontakt: str = ""
    fuss_name: str = ""
    logo_hell: Path | None = None
    logo_dunkel: Path | None = None
    logo_text: str = ""

    @property
    def kontakt_satz(self) -> str:
        if self.kontakt:
            return f"Ruf {self.kontakt} an."
        return "Frag die Person, die dir die App eingerichtet hat."


@dataclass(frozen=True)
class Ordner:
    """Folder names shown in the help: the user's own ones, or neutral examples before setup."""
    basis: str = "C:\\Praxis"
    archiv: str = "Kundenarchiv"
    labor: str = "LABOR"


def datei() -> Path:
    if os.environ.get("LABOR_MARKE"):
        return Path(os.environ["LABOR_MARKE"])
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "marke.json"
    return APP_DIR / "marke.json"


def _text(roh: dict, feld: str) -> str:
    wert = roh.get(feld)
    return wert.strip()[:TEXT_MAX] if isinstance(wert, str) else ""


def _name(roh: dict) -> str:
    wert = roh.get("app_name")
    name = wert.strip() if isinstance(wert, str) else ""
    if not name or len(name) > NAME_MAX or _KEIN_DATEINAME.search(name) or name.endswith("."):
        return STANDARD_NAME
    return name


def _logo(roh: dict, feld: str, ordner: Path) -> Path | None:
    """Only a plain file name in the folder of marke.json: no path, no link out of it."""
    wert = roh.get(feld)
    if not isinstance(wert, str) or not wert or _KEIN_DATEINAME.search(wert) or wert.startswith("."):
        return None
    pfad = ordner / wert
    try:
        if pfad.suffix.lower() not in LOGO_ENDUNGEN or not pfad.is_file() or pfad.resolve().parent != ordner.resolve():
            return None
    except OSError:
        return None
    return pfad


def laden(pfad: Path | None = None) -> Marke:
    pfad = pfad or datei()
    try:
        roh = json.loads(pfad.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return Marke()
    if not isinstance(roh, dict):
        return Marke()
    hell = _logo(roh, "logo_hell", pfad.parent)
    return Marke(app_name=_name(roh), kontakt=_text(roh, "kontakt"), fuss_name=_text(roh, "fuss_name"), logo_hell=hell,
                 logo_dunkel=_logo(roh, "logo_dunkel", pfad.parent) or hell, logo_text=_text(roh, "logo_text"))


def ordner_aus(e: Einstellungen | None) -> Ordner:
    if e is None:
        return Ordner()
    return Ordner(basis=str(e.kundenarchiv.parent).rstrip("\\/"), archiv=e.kundenarchiv.name, labor=e.labordaten.name)


def anbringen(app: FastAPI, vorlagen: Jinja2Templates, m: Marke, e: Einstellungen | None) -> None:
    vorlagen.env.globals["MARKE"] = m
    vorlagen.env.globals["ORDNER"] = ordner_aus(e)
    logos = {"hell": m.logo_hell, "dunkel": m.logo_dunkel}

    @app.get("/marke/{art}")
    def logo(art: str):
        pfad = logos.get(art)
        if pfad is None or not pfad.is_file():
            raise HTTPException(404)
        return FileResponse(pfad)
