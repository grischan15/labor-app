"""Entry point of the packaged program (PyInstaller, no console window).

Without a console `sys.stdout`/`sys.stderr` are None and every print would crash, so both go to a log file first.
The log never gets real data: the app logs no access lines and prints no names (see labor_app.__main__).
"""
import os
import sys
from pathlib import Path


def _log_umleiten() -> None:
    if sys.stdout is not None and sys.stderr is not None:
        return
    ordner = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Labor-App"
    ordner.mkdir(parents=True, exist_ok=True)
    datei = open(ordner / "log.txt", "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - lives as long as the app
    sys.stdout = sys.stdout or datei
    sys.stderr = sys.stderr or datei


_log_umleiten()

from labor_app.__main__ import main  # noqa: E402 - after the redirect on purpose

main()
