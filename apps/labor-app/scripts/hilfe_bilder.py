"""Take the screenshots for the in-app help from a throw-away environment with synthetic data only.

Run from apps/labor-app:  uv run python scripts/hilfe_bilder.py

Everything (settings file, customer archive, labor data, APPDATA, USERPROFILE) lives in one temp folder. Sources are
restricted to 50_testdaten/synthetisch; anything named 'echt' aborts. The app runs in this process (uvicorn in a
thread, 127.0.0.1, free port): the packaged entry point has no port option and skips the setup page when run from
source, so it cannot produce the setup screenshot. No autostart entry, no browser window of the app.
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from datetime import date
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
REPO = APP_DIR.parents[1]
SYNTH = Path("50_testdaten") / "synthetisch"
ZIEL_BILDER = APP_DIR / "src" / "labor_app" / "web" / "static" / "hilfe"
HOST = "127.0.0.1"
KUNDE = {"vorname": "Erika", "nachname": "Musterfrau", "geburtsdatum": "1981-08-12", "geschlecht": "w"}
IMPORTE = ("labor_a_basis.pdf", "labor_b.pdf")

# (file name, path or action); filled in by task 5. Path starts with "/" (or "{kunde}" / "{dokument}" placeholders);
# actions are "klick:<selector>" steps appended with ">" after the path.
AUFNAHMEN: list[tuple[str, str]] = [
    ("kundenliste.png", "/ > voll"),
    ("kunde.png", "{kunde} > voll"),
    ("kunde-ordner.png", "{kunde} > element:#ordner div.karte"),
    ("dokument-pruefpunkt.png", "{dokument_b}?weg=tabelle > element:ul.funde li.fund"),
    ("dokument-zwei-wege.png", "{dokument} > element:.zwei-wege"),
    ("vorschau-spalten.png", "{dokument}?weg=tabelle > element:section.karte:has(h2:has-text('Das bekommt Claude'))"),
    ("assistent-schritt1.png", "{dokument}/anlernen > warte:#wz-weiter:not([disabled]) > voll"),
    ("assistent-schritt5.png", "{dokument}/anlernen > warte:#wz-weiter:not([disabled])"
                               " > klick:text=5 Prüfen und speichern > voll"),
    # Redaction wizard (flow with a header/footer line per page, two box questions, mode "Ohne Vorlage"):
    #   step 1 "Seiten einteilen" = one line pair per page (the shot below), step 2 "Was muss weg" = boxes + questions,
    #   step 3 "Daten antippen", step 4 "Benennen", step 5 "Ergebnis" (page by page "Seite angesehen", then save).
    ("schwaerzen.png", "{dokument}/schwaerzen > warte:#sw-weiter:not([disabled]) > voll"),
    ("pdf-pruefung.png", "{dokument}/schwaerzen > warte:#sw-weiter:not([disabled])"
                         " > klickN:2:#sw-weiter:not([disabled])"  # steps 1-2 -> 3
                         " > felder"  # step 3
                         " > klickN:2:#sw-weiter:not([disabled])"  # steps 3-4 -> 5, which builds the preview on entering
                         " > klick:text=Seite angesehen"
                         " > warte:button:has-text('Stimmt so, speichern'):not([disabled])"
                         " > klick:button:has-text('Stimmt so, speichern')"
                         " > warte:#pdf img > voll"),
    ("vorlagen.png", "/vorlagen > voll"),
    ("einheiten.png", "/einheiten > voll"),
    ("echtdaten.png", "/echtdaten > klick:button:has-text('Jetzt einsetzen') > warte:ul.funde li > voll"),
    ("sicherung.png", "/sicherung > klick:button:has-text('Jetzt sichern') > voll"),
]


# Synthetic customer archive for the "existing folders" shots. The shots are taken BEFORE the customer fixture
# is created (a folder named like the fixture customer would trigger the "folder exists" question) and the two
# folders are removed again afterwards. Folder names are made up.
ARCHIV_ORDNER = ("Musterfrau_Erika", "Beispiel_Hans")
ARCHIV_AUFNAHMEN: list[tuple[str, str]] = [
    ("kundenliste-archiv.png", "/ > element:#archiv-offen"),
    ("archiv-schritt1.png", "/archiv/einrichten/{tok_erika} > voll"),
    ("archiv-schritt3.png", "/archiv/einrichten/{tok_erika}"
                            " > klick:button[name=aktion][value=weiter]"
                            " > fuelle:geburtsdatum|1981-08-12 > waehle:geschlecht|w"
                            " > klick:button[name=aktion][value=weiter] > voll"),
    ("archiv-schritt4.png", "/archiv/einrichten/{tok_erika}"
                            " > klick:button[name=aktion][value=weiter]"
                            " > fuelle:geburtsdatum|1981-08-12 > waehle:geschlecht|w"
                            " > klick:button[name=aktion][value=weiter]"
                            " > fuelle:buchstaben|EKM"
                            " > klick:button[name=aktion][value=weiter] > voll"),
]


def archiv_beispiele_anlegen(archiv: Path) -> None:
    """Two empty folders with made-up names in the temp customer archive."""
    for name in ARCHIV_ORDNER:
        (archiv / name).mkdir(parents=True, exist_ok=True)


def archiv_beispiele_entfernen(archiv: Path) -> None:
    for name in ARCHIV_ORDNER:
        shutil.rmtree(archiv / name, ignore_errors=True)


def quelle_pruefen(pfad: Path, repo: Path) -> Path:
    """Resolved path if it lies below <repo>/50_testdaten/synthetisch, else SystemExit."""
    erlaubt = (repo / SYNTH).resolve()
    voll = Path(pfad).resolve()
    if any(teil.lower() == "echt" for teil in voll.parts):
        raise SystemExit(f"Abbruch: {pfad} gehoert zu den Echtdaten.")
    if voll != erlaubt and erlaubt not in voll.parents:
        raise SystemExit(f"Abbruch: {pfad} liegt nicht unter {SYNTH}.")
    return voll


def umgebung_anlegen(ziel: Path) -> dict[str, str]:
    muster = ziel / "Praxis" / "04_KUNDEN" / "00_Muster_Kunde"
    for name in ("10_Admin", "20_Anamnese_Labor", "30_Protokolle"):
        (muster / name).mkdir(parents=True, exist_ok=True)
    (ziel / "Praxis" / "07_LABOR").mkdir(parents=True, exist_ok=True)
    appdata = ziel / "appdata"
    profil = ziel / "profil"
    appdata.mkdir(exist_ok=True)
    profil.mkdir(exist_ok=True)
    return {
        "LABOR_EINSTELLUNGEN": str(appdata / "Labor-App" / "einstellungen.json"),  # not created: empty setup state
        "LABOR_BASIS": str(ziel / "Praxis" / "07_LABOR"),
        "APPDATA": str(appdata),
        "USERPROFILE": str(profil),
    }


def umgebung_pruefen(env: dict[str, str], ziel: Path) -> None:
    wurzel = ziel.resolve()
    for name, wert in env.items():
        voll = Path(wert).resolve()
        if voll != wurzel and wurzel not in voll.parents:
            raise SystemExit(f"Abbruch: {name} liegt nicht unter dem Temp-Ordner.")


def _pfade_unter_ziel(pfade, einstellungs_datei: Path, ziel: Path) -> None:
    """Fail closed: every path the app will write must lie below the temp folder."""
    if pfade is None:
        raise SystemExit("Abbruch: Die App liefert keine Pfade.")
    umgebung_pruefen({"tresor": str(pfade.tresor), "claude_arbeit": str(pfade.claude_arbeit),
                      "fertig": str(pfade.fertig), "db": str(pfade.db), "vorlagen": str(pfade.vorlagen),
                      "dokumente": str(pfade.dokumente), "einstellungen": str(einstellungs_datei)}, ziel)


def _app_port() -> int:
    """The app only accepts POSTs whose Origin is its fixed port, so the script has to use that port as well."""
    from labor_app.config import PORT

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, PORT))
        except OSError:
            raise SystemExit(f"Abbruch: Port {PORT} ist belegt. Bitte die Labor-App beenden und neu starten.")
    return PORT


class _Server:
    """uvicorn in a thread on 127.0.0.1."""

    def __init__(self, app) -> None:
        import uvicorn

        self.port = _app_port()
        self.server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=self.port, access_log=False,
                                                    log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}"

    def start(self) -> "_Server":
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                return self
            time.sleep(0.1)
        raise SystemExit("Abbruch: Der lokale Server startet nicht.")

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


def _alte_bilder_loeschen() -> None:
    liste = ZIEL_BILDER / "bilder.json"
    if not liste.is_file():
        return
    try:
        alt = json.loads(liste.read_text(encoding="utf-8"))
    except ValueError:
        return
    namen = [e if isinstance(e, str) else e.get("datei", "") for e in alt] if isinstance(alt, list) else []
    for name in namen:
        if name.lower().endswith(".png") and Path(name).name == name:
            (ZIEL_BILDER / name).unlink(missing_ok=True)


_MASKE_JS = """(tmp) => {
  const re = /[A-Za-z]:\\\\[^\\s"<]*hilfe_bilder_[a-z0-9_]+/g;
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) n.nodeValue = n.nodeValue.replace(re, 'D:\\\\Beispiel');
  for (const el of document.querySelectorAll('input[type=text]')) el.value = el.value.replace(re, 'D:\\\\Beispiel');
}"""


def _hinweis_schliessen(page) -> None:
    """Close the first-visit help window ("Verstanden") so it does not cover the page."""
    knopf = page.locator("button:has-text('Verstanden'):visible")
    for _ in range(3):
        if knopf.count() == 0:
            return
        knopf.first.click()
        page.wait_for_timeout(200)


def bilder_verzeichnis(aufgenommen: list[tuple[str, str]], erzeugt: str) -> dict:
    """Content of bilder.json: per shot the page it was taken from and the date. No browser needed."""
    return {"bilder": [{"datei": n, "quelle": "synthetisch", "seite": s, "erzeugt": erzeugt}
                       for n, s in sorted(aufgenommen)]}


def _aufnehmen(page, basis: str, datei: str, ziel: str, werte: dict[str, str]) -> str:
    """Steps after the path (separated by ">"): klick:<sel>, klickN:<n>:<sel>, felder, warte:<sel>, element:<sel>, voll.
    Returns the page path that was shown (placeholders filled in)."""
    pfad, *schritte = [t.strip() for t in ziel.split(">")]
    seite = pfad.format(**werte)
    page.goto(basis + seite)
    page.wait_for_load_state("networkidle")
    _hinweis_schliessen(page)
    ziel_element = None
    voll = False
    for schritt in schritte:
        art, _, rest = schritt.partition(":")
        if art == "klick":
            page.locator(rest).first.click()
            page.wait_for_load_state("networkidle")
            _hinweis_schliessen(page)
        elif art == "klickN":
            anzahl, _, sel = rest.partition(":")
            for _ in range(int(anzahl)):
                page.locator(sel).first.click()
                page.wait_for_timeout(500)
                _hinweis_schliessen(page)
        elif art == "felder":  # step 3 of the redaction wizard: confirm every field the app suggested
            for _ in range(10):
                haken = page.locator(".sw-feld-stand:text-is('Vorschlag') ~ .sw-feld-rechts .sw-feld-haken")
                if not haken.count():
                    break
                haken.first.click()
                page.locator("dialog.sw-dialog button:has-text('Stimmt – weiter')").click(timeout=5000)
                page.wait_for_timeout(500)
                _hinweis_schliessen(page)
        elif art == "warte":
            try:
                page.wait_for_selector(rest, timeout=60000)
            except Exception:
                print(f"{datei}: '{rest}' nicht gefunden. Seite:\n{page.inner_text('body')[:800]}", file=sys.stderr)
                raise
        elif art == "fuelle":
            feld, _, wert = rest.partition("|")
            page.fill(f"[name={feld}]", wert)
        elif art == "waehle":
            feld, _, wert = rest.partition("|")
            page.select_option(f"[name={feld}]", wert)
        elif art == "gehe":
            page.goto(basis + rest.format(**werte))
            page.wait_for_load_state("networkidle")
            _hinweis_schliessen(page)
        elif art == "element":
            ziel_element = rest
        elif art == "voll":
            voll = True
    page.wait_for_timeout(800)
    _hinweis_schliessen(page)
    page.wait_for_timeout(300)
    page.add_style_tag(content="header.kopf { position: static !important }")  # sticky header would cover the shot
    page.evaluate(_MASKE_JS)  # also hides the temp path of the archive
    if ziel_element:
        page.locator(ziel_element).first.screenshot(path=str(ZIEL_BILDER / datei))
    else:
        page.screenshot(path=str(ZIEL_BILDER / datei), full_page=voll)
    return seite


def main() -> None:
    nur = set(sys.argv[1:])  # optional: only these file names (for checking one shot)
    quelle = quelle_pruefen(REPO / SYNTH, REPO)
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright fehlt. Installieren: uv sync (Gruppe dev).", file=sys.stderr)
        raise SystemExit(1)

    ziel = Path(tempfile.mkdtemp(prefix="hilfe_bilder_"))
    env = umgebung_anlegen(ziel)
    umgebung_pruefen(env, ziel)
    for name in [n for n in os.environ if n.upper().startswith("LABOR_")]:
        del os.environ[name]  # e.g. LABOR_TRESOR from the caller's shell would point into the real vault
    browser_env = dict(os.environ)  # Edge needs the real APPDATA/USERPROFILE to start; it uses a temp profile
    os.environ.update(env)
    try:
        from labor_app import einstellungen
        from labor_app.config import pfade_bestimmen
        from labor_app.web.app import create_app
        from labor_app.web.einrichtung import create_einrichtung_app

        pfade_pruefen_vorab = pfade_bestimmen(None)
        _pfade_unter_ziel(pfade_pruefen_vorab, einstellungen.einstellungs_datei(), ziel)
        zustand = {"fertig": threading.Event()}
        einricht = _Server(create_einrichtung_app(einstellungen.einstellungs_datei(), _kein_waehler,
                                                  zustand["fertig"].set)).start()
        ZIEL_BILDER.mkdir(parents=True, exist_ok=True)
        if not nur:
            _alte_bilder_loeschen()
        aufgenommen: list[tuple[str, str]] = []  # (file name, page path)
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(channel="msedge", env=browser_env)
            except PlaywrightError as exc:
                print(f"Microsoft Edge nicht startbar: {str(exc).splitlines()[0]}", file=sys.stderr)
                raise SystemExit(1)
            try:
                kontext = browser.new_context(viewport={"width": 1280, "height": 800}, color_scheme="light",
                                              reduced_motion="reduce")
                page = kontext.new_page()
                page.on("dialog", lambda dialog: dialog.accept())  # confirm() questions of the app
                page.goto(einricht.url + "/")
                page.wait_for_load_state("networkidle")
                page.screenshot(path=str(ZIEL_BILDER / "einrichtung.png"), full_page=True)
                aufgenommen.append(("einrichtung.png", "/"))
                page.fill("[name=kundenarchiv]", str(ziel / "Praxis" / "04_KUNDEN"))
                page.fill("[name=labordaten]", str(ziel / "Praxis" / "07_LABOR"))
                page.click("button[type=submit]")
                if not zustand["fertig"].wait(timeout=30):
                    print(page.inner_text("body")[:600], file=sys.stderr)
                    raise SystemExit("Abbruch: Die Einrichtung wurde nicht abgeschlossen.")
                einricht.stop()

                e = einstellungen.laden()
                backup_ziel = ziel / "sicherung_ziel"
                backup_ziel.mkdir()
                e.sicherung_ziel = backup_ziel  # the folder dialog cannot be driven; the target is set directly
                einstellungen.speichern(e)
                pfade = pfade_bestimmen(e)
                _pfade_unter_ziel(pfade, einstellungen.einstellungs_datei(), ziel)
                hauptapp = _Server(create_app(pfade, einstellungen=e)).start()
                try:
                    pfade.anlegen()
                    for vorlage in quelle_pruefen(quelle / "vorlagen", REPO).glob("*.json"):
                        shutil.copy2(vorlage, pfade.vorlagen / vorlage.name)
                    from labor_app import archiv

                    archiv_ordner = ziel / "Praxis" / "04_KUNDEN"
                    archiv_beispiele_anlegen(archiv_ordner)
                    try:
                        archiv_werte = {"tok_erika": archiv.token(ARCHIV_ORDNER[0])}
                        for datei, ziel_pfad in ARCHIV_AUFNAHMEN:
                            if nur and datei not in nur:
                                continue
                            seite = _aufnehmen(page, hauptapp.url, datei, ziel_pfad, archiv_werte)
                            aufgenommen.append((datei, "/archiv/einrichten/<token>" if "einrichten" in seite else seite))
                    finally:
                        archiv_beispiele_entfernen(archiv_ordner)
                    werte = _fixtur_anlegen(page, hauptapp.url, quelle)
                    berichte = pfade.claude_arbeit / werte["kunde"].rstrip("/").rsplit("/", 1)[-1] / "berichte"
                    berichte.mkdir(parents=True, exist_ok=True)  # stands in for what Claude writes in Cowork
                    (berichte / "auswertung_beispiel.md").write_text(
                        "# Auswertung\n\nFerritin liegt mit 0,60 × UG unter der Referenz. Kontrolle in 8 Wochen.\n",
                        encoding="utf-8")
                    for datei, ziel_pfad in AUFNAHMEN:
                        if nur and datei not in nur:
                            continue
                        seite = _aufnehmen(page, hauptapp.url, datei, ziel_pfad, werte)
                        aufgenommen.append((datei, seite))
                finally:
                    hauptapp.stop()
            finally:
                browser.close()
        if nur:
            print(f"Nur {', '.join(nur)} aufgenommen; bilder.json bleibt unveraendert.")
            return
        (ZIEL_BILDER / "bilder.json").write_text(
            json.dumps(bilder_verzeichnis(aufgenommen, date.today().isoformat()), indent=2), encoding="utf-8")
        print(f"{len(aufgenommen)} Bilder nach {ZIEL_BILDER}")
    finally:
        shutil.rmtree(ziel, ignore_errors=True)


def _kein_waehler(*_args, **_kwargs):
    return None  # the folder dialog is never opened; the fields are filled by hand


def _fixtur_anlegen(page, basis: str, quelle: Path) -> dict[str, str]:
    """Create the customer and import the synthetic reports; returns placeholder values for AUFNAHMEN paths."""
    page.goto(basis + "/")
    for feld, wert in KUNDE.items():
        if feld == "geschlecht":
            page.select_option(f"[name={feld}]", wert)
        else:
            page.fill(f"[name={feld}]", wert)
    with page.expect_navigation():
        page.click("form[action='/kunden'] button[type=submit]")
    kunde_url = page.url.replace(basis, "")
    dokumente: list[str] = []
    for name in IMPORTE:
        pdf = quelle_pruefen(quelle / name, REPO)
        page.goto(basis + kunde_url)
        page.set_input_files("input[type=file][name=datei]", str(pdf))
        with page.expect_navigation():
            page.click("form[action$='/dokumente'] button[type=submit]")
        dokumente.append(page.url.replace(basis, "").split("?")[0])  # drop "?meldung=..." of the upload
    return {"kunde": kunde_url, "dokument": dokumente[0], "dokument_b": dokumente[1]}


if __name__ == "__main__":
    main()
