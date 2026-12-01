import json
import socket
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

import uvicorn

from labor_app import einstellungen, windows
from labor_app.config import HOST, PORT, pfade_aus_umgebung, pfade_bestimmen
from labor_app.einstellungen import Einstellungen


def port_frei(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def ids_migrieren(ausfuehren_ja: bool) -> int:
    from labor_app import db, migration

    pfade = pfade_aus_umgebung()
    if not pfade.db.exists():
        print("Keine Datenbank gefunden - nichts zu migrieren.")
        return 0
    conn = db.verbinden(pfade.db)
    try:
        try:
            plan = migration.plan_erstellen(pfade, conn)
        except migration.MigrationFehler as exc:  # MigrationFehler: message is name-free by construction
            print(f"Abbruch: {exc}", file=sys.stderr)
            return 1
        except Exception as exc:  # OS error texts contain paths (= names): print the type only
            print(f"Abbruch: {type(exc).__name__} beim Pruefen.", file=sys.stderr)
            return 1
        if not plan.eintraege:
            print("Alle Kunden-IDs haben schon das neue Format. Nichts zu tun.")
            return 0
        print(f"{len(plan.eintraege)} Kunden-IDs werden umgestellt "
              f"({plan.ordner} Ordner, {plan.dateien} Dateien mit Platzhaltern):")
        for alt, neu in plan.eintraege:
            print(f"  {alt} -> {neu}")
        if not ausfuehren_ja:
            print("Das war nur die Vorschau. Zum Ausfuehren: uv run labor-app --ids-migrieren --ja "
                  "(vorher wird eine Sicherung angelegt).")
            return 0
        try:
            print(migration.ausfuehren(pfade, conn, plan))
        except migration.MigrationFehler as exc:
            print(f"Abbruch: {exc}", file=sys.stderr)
            return 1
        except Exception as exc:
            print(f"Abbruch: {type(exc).__name__}. Bitte die Sicherung pruefen.", file=sys.stderr)
            return 1
        return 0
    finally:
        conn.close()


def app_laeuft() -> bool:
    """True if something on our port answers /gesund like the Labor-App."""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/gesund", timeout=2) as antwort:
            return bool(json.load(antwort).get("ok"))
    except (OSError, ValueError, AttributeError):
        return False


def _autostart_anwenden(e: Einstellungen | None) -> None:
    if e is None or not getattr(sys, "frozen", False):
        return
    try:
        windows.autostart_setzen(e.autostart, Path(sys.executable))
    except (OSError, subprocess.SubprocessError) as exc:  # not fatal: the app runs without autostart
        print(f"Autostart konnte nicht gesetzt werden: {type(exc).__name__}", file=sys.stderr)


def _einmal_laufen() -> bool:
    """Run one server (setup page or main app). True if a restart was requested."""
    from labor_app.web.app import create_app
    from labor_app.web.einrichtung import create_einrichtung_app

    e = einstellungen.laden()
    pfade = pfade_bestimmen(e)
    zustand: dict = {"server": None, "neustart": False}

    def stoppen() -> None:
        zustand["server"].should_exit = True

    def neustart() -> None:
        zustand["neustart"] = True
        stoppen()

    if pfade is None:
        app = create_einrichtung_app(einstellungen.einstellungs_datei(), windows.ordner_waehlen, neustart)
    else:
        _autostart_anwenden(e)
        app = create_app(pfade, einstellungen=e, neustart=neustart, beenden=stoppen)
    # No access log: request paths carry customer ids, and the packaged program writes its output to a log file.
    zustand["server"] = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, access_log=False))
    zustand["server"].run()
    return zustand["neustart"]


def main() -> None:
    if "--ids-migrieren" in sys.argv:
        if not port_frei(HOST, PORT):
            print(f"Port {PORT} ist belegt - die Labor-App laeuft noch. Bitte erst beenden.", file=sys.stderr)
            sys.exit(2)
        sys.exit(ids_migrieren("--ja" in sys.argv))
    kein_browser = "--kein-browser" in sys.argv
    if not port_frei(HOST, PORT):
        if app_laeuft():
            if not kein_browser:
                webbrowser.open(f"http://{HOST}:{PORT}/")
            sys.exit(0)
        print(f"Port {PORT} ist belegt - laeuft die Labor-App schon? Abbruch.", file=sys.stderr)
        sys.exit(1)
    if not kein_browser:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://{HOST}:{PORT}/")).start()
    while True:
        if not _einmal_laufen():
            break


if __name__ == "__main__":
    main()
