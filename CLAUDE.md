# CLAUDE.md – Labor-App (Quellcode)

> Diese Datei liest Claude Code bei jedem Start in diesem Ordner. Sie gilt fuer jede Aenderung an der App.

## Was die App ist

Lokale Browser-App fuer die Ernaehrungsberatung: Laborberichte von Kundinnen und Kunden pseudonymisieren (Name,
Geburtsdatum usw. raus), mit Claude (Cowork) auswerten lassen, echte Daten danach ohne KI wieder einsetzen.

- Stack: Python 3.12 + uv · FastAPI + Jinja2 + Vanilla-JS (kein Build-Schritt) · SQLite · pdfplumber/pypdfium2 ·
  RapidOCR · python-docx · pytest · PyInstaller (Windows-Programm)
- Code: `apps/labor-app/src/labor_app/` (`pipeline/` = Lesen, Pruefen, Schwaerzen; `web/` = Oberflaeche)
- Tests: `apps/labor-app/tests/`
- Windows-Programm bauen: `apps/labor-app/packaging/bauen.ps1`

## Befehle (im Ordner `apps/labor-app/`)

- `uv run labor-app` – App aus dem Quellcode starten (http://127.0.0.1:5188). Vorher die installierte App beenden
  (gleicher Port).
- `uv run pytest -m "not langsam"` – schnelle Tests (dauert einige Minuten)
- `uv run pytest -m langsam` – langsame Tests (Texterkennung)

## Datenschutz-Regeln (NICHT verhandelbar)

- **Echte Laborberichte und Kundendaten kommen nie in diesen Ordner**, nie in Code, Tests, Commits oder in
  Antworten. Zum Ausprobieren nur die App selbst benutzen mit den Berichten aus `50_testdaten/synthetisch/`.
  Tests arbeiten ausschliesslich mit erfundenen Daten (`50_testdaten/synthetisch/`).
- **Positivliste:** Nur was eine Vorlage ausdruecklich uebernimmt, geht nach `Claude_Arbeit`. Alles andere faellt weg.
- **Offene Pruefpunkte sperren die Freigabe.** Jeder Pruefpunkt laesst sich bewusst akzeptieren – Kundendaten nur
  mit Bestaetigungsfenster, nur fuer diesen Bericht, im Protokoll vermerkt.
- **Rueckweg ohne KI:** Platzhalter -> Datenbank; Unbekanntes -> Abbruch mit Fehlerliste.
- **Leak-Tests muessen gruen sein** (`tests/test_leak.py`, `tests/test_leak_pdf.py`, `tests/test_leck_gleich.py`).
  Nie abschwaechen, um eine Aenderung durchzubekommen.
- Server bindet nur an `127.0.0.1`.
- Nie in einem Cloud-Ordner (OneDrive, Dropbox) entwickeln – Dateisperren brechen Builds.

## Arbeitsweise

- Vor jeder Aenderung: kurz sagen, was geaendert wird und warum. Danach Tests laufen lassen.
- Kleine Schritte, je Schritt ein Git-Commit mit kurzer Nachricht (englisch, z. B. `fix: ...`, `feat: ...`).
- Oberflaeche: Deutsch, Du-Form, ruhig und neutral. Knoepfe mindestens 48 px hoch, keine Animationen. Jede
  Hilfestellung erklaert zuerst das Warum.
- Code und Commits Englisch, Kommentare ohne Umlaute.
