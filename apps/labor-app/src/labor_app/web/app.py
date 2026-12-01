from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict
from datetime import date, datetime
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageDraw, ImageFont

from types import SimpleNamespace

from labor_app import archiv, db, kundenarchiv, marke, parameter, sicherung, standardvorlagen, waechter, windows, zu_tun
from labor_app.config import Pfade, cloud_warnung, pfade_aus_umgebung
from labor_app.einstellungen import Einstellungen, einstellungs_datei, ist_cloud
from labor_app.einstellungen import speichern as einstellungen_schreiben
from labor_app.kunden import (claude_ordner, fertig_ordner, kunde_loeschen, neuer_kunde, originale_ordner,
                              originale_spiegeln)
from labor_app import vorlagen_verwaltung
from labor_app import dokument_entfernen
from labor_app import berichtsstand, kundenkreis
from labor_app.pipeline import assistent, markdown, pdfweg, pruefpunkt_text, pruefpunkte, schwaerz_assistent, vorschlag
from labor_app.pipeline import rahmen as rahmen_mod
from labor_app.pipeline import schwaerzung as sz
from labor_app.pipeline import kundenabgleich
from labor_app.pipeline import tabelle_pruefseite
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline import vorlage as vorlage_mod
from labor_app.pipeline.boxes import Box
from labor_app.pipeline.extract import seiten_laden
from labor_app.pipeline.tabelle import Zeile
from labor_app.pipeline.werte import EINHEITEN, alter, ist_datum, parse_datum
from labor_app.rueckweg import berichte_einsetzen, in_protokolle_ablegen
from labor_app.rueckweg import auswertung_speichern
from labor_app.rueckweg import uebersicht as rueckweg_uebersicht
from labor_app.web import archiv_web, einheiten_web, einrichtung, hilfe_web, pdfweg_web, pruefpunkt_bild, vorlagen_web
from labor_app.web import muster_web
from labor_app.pipeline.tabelle import name_schluessel

HIER = Path(__file__).parent
ID_BANNER_TEXT = ("Kunden-IDs sind noch im alten Format. Bitte die App beenden und "
                  "`uv run labor-app --ids-migrieren` ausfuehren (siehe UPDATE_LIES_MICH).")
MAX_UPLOAD = 30 * 1024 * 1024
STATUS_TEXT = {
    "neu": "Neu",
    "vorlage_fehlt": "Labor unbekannt – bitte anlernen",
    "pruefen": "Bitte prüfen",
    "bereit": "Bereit zur Freigabe",
    "freigegeben": "An Claude übergeben",
    "fehler": "Fehler beim Einlesen",
}


def _weiter(url: str, meldung: str | None = None, fehler: str | None = None) -> RedirectResponse:
    if meldung:
        url += f"?meldung={quote(meldung)}"
    elif fehler:
        url += f"?fehler={quote(fehler)}"
    return RedirectResponse(url, status_code=303)


def _tag_de(iso: str | None) -> str | None:
    """ISO date (or timestamp) -> "TT.MM.JJJJ"; None if missing or unreadable."""
    try:
        return date.fromisoformat((iso or "")[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return None


LOKALE_HOSTS = ("127.0.0.1", "localhost")


def _etikett_schrift(groesse: int):
    """Font for the labels drawn into the crop; a TrueType font with umlauts if one is found, else Pillow's default."""
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, groesse)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=groesse)
    except TypeError:  # old Pillow without a size argument
        return ImageFont.load_default()


def explorer_oeffnen(ordner: Path) -> None:
    """Open a folder in the file manager of this PC (the server only listens on 127.0.0.1)."""
    if hasattr(os, "startfile"):
        os.startfile(ordner)  # Windows
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(ordner)])


def _kuerzen(text: str, grenze: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= grenze else text[:grenze - 1] + "…"


def _weggelassen(seiten, aussen, ausgeschlossen) -> tuple[list[dict], bool]:
    """Per page: what stays outside the areas (count, first three texts by y, graphic-only flag)."""
    ausgeschlossen_ids = {id(b) for b in ausgeschlossen}
    zeilen = []
    for s in seiten:
        hier = sorted((b for b in aussen if b.seite == s.nr), key=lambda b: (b.y0, b.x0))
        vorschau = [_kuerzen(b.text) for b in hier[:3] if b.text.strip()]
        zeilen.append({
            "seite": s.nr + 1, "anzahl": len(hier), "vorschau": vorschau, "rest": max(len(hier) - 3, 0),
            "grafik": not s.boxes,
            "ausgeschlossen": sum(1 for b in hier if id(b) in ausgeschlossen_ids or b in ausgeschlossen),
        })
    gesamt = sum(len(s.boxes) for s in seiten)
    return zeilen, bool(gesamt) and len(aussen) / gesamt > 0.2


def create_app(pfade: Pfade | None = None, erlaubte_hosts: list[str] | tuple[str, ...] = LOKALE_HOSTS,
               oeffner=explorer_oeffnen, einstellungen: Einstellungen | None = None,
               ordner_waehler=windows.ordner_waehlen, neustart: Callable[[], None] | None = None,
               beenden: Callable[[], None] | None = None,
               verknuepfung_schreiber=windows.verknuepfung_schreiben,
               datei_waehler=windows.datei_waehlen) -> FastAPI:
    pfade = pfade or pfade_aus_umgebung()
    pfade.anlegen()
    quelle = standardvorlagen.quelle_im_paket()
    if quelle is not None:
        standardvorlagen.einspielen(quelle, pfade)
    app = FastAPI(title="Labor-App", docs_url=None, redoc_url=None, openapi_url=None)
    try:  # documents from before the watcher get their file hash, so their PDFs are not offered again
        _conn = db.verbinden(pfade.db)
        try:
            waechter.hashes_nachtragen(pfade, _conn)
        finally:
            _conn.close()
    except Exception as fehler:
        print(f"Hashes konnten nicht nachgetragen werden: {fehler}", file=sys.stderr)
    if einstellungen is not None:  # set up: Cowork may bind Claude_Arbeit as a whole, its rules must be there
        try:
            kundenarchiv.cowork_wurzel_schreiben(pfade.claude_arbeit)
        except OSError as fehler:
            print(f"Claude_Arbeit\\CLAUDE.md konnte nicht angelegt werden: {fehler}", file=sys.stderr)
    app.state.pfade = pfade
    app.state.einstellungen = einstellungen
    app.state.verknuepfung_schreiber = verknuepfung_schreiber  # used by archiv_web
    app.state.assistent_zuletzt = {}  # per report: last checked template (memory only, never written)
    app.state.assistent_felder = {}  # per report: tapped fields of that check, for confirmations (memory only)
    app.state.grafik_cache = {}  # (report, hash of that template, n) -> PNG bytes of the wizard preview
    app.state.cloud_warnung = cloud_warnung(pfade.tresor)
    if app.state.cloud_warnung:
        print(app.state.cloud_warnung, file=sys.stderr)

    # Origin check for POST + DNS-rebinding protection (only local Host headers)
    einrichtung.schutz_anbringen(app, erlaubte_hosts)
    app.mount("/static", StaticFiles(directory=HIER / "static"), name="static")
    vorlagen = Jinja2Templates(directory=HIER / "templates")
    marke.anbringen(app, vorlagen, marke.laden(), einstellungen)
    vorlagen.env.globals["STATUS_TEXT"] = STATUS_TEXT
    vorlagen.env.globals["CLOUD_WARNUNG"] = app.state.cloud_warnung
    vorlagen.env.globals["EINHEITEN"] = EINHEITEN
    vorlagen.env.globals["PDF_STATUS_TEXT"] = pdfweg_web.PDF_STATUS_TEXT
    vorlagen.env.globals["PP_SATZ"] = pruefpunkt_text.satz
    vorlagen.env.globals["PP_KNOEPFE"] = pruefpunkt_text.knoepfe
    vorlagen.env.globals["PP_AKZEPTIERBAR"] = pruefpunkte.akzeptierbar
    vorlagen.env.globals["TABELLE_TEXTE"] = tabelle_pruefseite.TEXTE  # "Ist rot", sample date by hand

    def pp_ausschnitt(zeilen, f) -> dict:
        """Crop strip and cell frames of a check point card: {"y0", "y1", "extra"} (extra = query tail)."""
        zeilen = list(zeilen or [])
        idx = f.zeile if f.zeile is not None and 0 <= f.zeile < len(zeilen) else None
        y0, y1 = pruefpunkt_bild.kontext_bereich(zeilen, idx, f.bbox)
        extra = ""
        if idx is not None and zeilen[idx].seite == f.seite:
            for rolle, r in pruefpunkt_bild.zellen_rahmen(zeilen[idx]).items():
                extra += f"&{rolle}={r[0]:.4f},{r[1]:.4f},{r[2]:.4f},{r[3]:.4f}"
        return {"y0": y0, "y1": y1, "extra": extra}

    vorlagen.env.globals["PP_AUSSCHNITT"] = pp_ausschnitt
    vorlagen.env.tests["pp_vorlage"] = lambda f: pruefpunkte.gruppe(f) == pruefpunkte.GRUPPE_VORLAGE
    vorlagen.env.globals["PP_GRUPPEN_TITEL"] = pruefpunkt_text.GRUPPEN_TITEL
    vorlagen.env.globals["PP_GRUPPEN_WARUM"] = pruefpunkt_text.GRUPPEN_WARUM
    # per render: the template file may be deleted or renamed while the app runs
    vorlagen.env.globals["VORLAGE_EXISTIERT"] = lambda name: vorlagen_verwaltung.existiert(pfade, "tabelle", name)
    # per render: state of the PDF path of one report; only the PDF check page (pdf_pruefung.html) still reads it
    vorlagen.env.globals["PDF_ZUSTAND"] = lambda dokument_id: pdfweg.zustand(pfade, dokument_id)

    def schwaerz_pruefer() -> Callable[[db.Dokument], bool]:
        """-> passt(dok): does at least one redaction template recognise this report? Templates are loaded
        once per checker (one page render), only when a report needs it. Unreadable -> False."""
        geladen: list = []

        def passt(dok: db.Dokument) -> bool:
            try:
                if not geladen:
                    geladen.append(sz.alle_laden(pfade.schwaerz_vorlagen))
                seiten_dok = seiten_laden(v.dokument_ordner(pfade, dok.dokument_id) / "seiten.json")
                return bool(sz.passende(geladen[0], seiten_dok))
            except (OSError, ValueError, KeyError, TypeError):
                return False

        return passt

    def stand_von(dok: db.Dokument, passt: Callable[[db.Dokument], bool] | None = None) -> berichtsstand.Stand:
        return berichtsstand.stand(pfade, dok, passt or schwaerz_pruefer())

    # per render: the one state of a report on both paths (customer page, report page)
    vorlagen.env.globals["STAND"] = stand_von
    # Cache busting: the browser reloads scripts and styles whenever one of them changed (after an update, too).
    stand = max((f.stat().st_mtime_ns for f in (HIER / "static").iterdir() if f.is_file()), default=0)
    vorlagen.env.globals["V"] = f"?v={stand}"

    def id_banner() -> str | None:
        # per render: the migration runs while the app is stopped, so a startup value would be stale
        try:
            conn = db.verbinden(pfade.db)
            try:
                alt = db.alte_ids(conn)
            finally:
                conn.close()
        except Exception:
            return None
        return ID_BANNER_TEXT if alt else None

    vorlagen.env.globals["ID_BANNER"] = id_banner
    # per render: the reminder depends on the time and on the settings, which can change while the app runs
    vorlagen.env.globals["SICHERUNG_HINWEIS"] = lambda: sicherung.erinnerung(app.state.einstellungen, datetime.now())

    def neue_auswertungen() -> int:
        """Menu badge: evaluations from Claude that are not yet in Word. Never breaks a page."""
        try:
            conn = db.verbinden(pfade.db)
            try:
                return sum(s.neue for s in rueckweg_uebersicht(pfade, conn))
            finally:
                conn.close()
        except Exception:
            return 0

    vorlagen.env.globals["NEUE_AUSWERTUNGEN"] = neue_auswertungen

    def verbindung():
        conn = db.verbinden(pfade.db)
        try:
            yield conn
        finally:
            conn.close()

    def seite(request: Request, name: str, **daten) -> HTMLResponse:
        daten.setdefault("meldung", request.query_params.get("meldung"))
        daten.setdefault("fehler", request.query_params.get("fehler"))
        return vorlagen.TemplateResponse(request, name, daten)

    app.state.seite = seite  # used by the routers in other modules (vorlagen_web)

    def kunde_oder_404(conn, kid: str) -> db.Kunde:
        """A real customer; a sample person (training without customer) is never served by a customer route."""
        kunde = kundenkreis.echter_kunde(conn, kid) if db.ID_REGEX.fullmatch(kid) else None
        if kunde is None:
            raise HTTPException(404, "Kunde nicht gefunden")
        return kunde

    def dokument_oder_404(conn, dokument_id: str) -> db.Dokument:
        dok = db.dokument_laden(conn, dokument_id) if re.fullmatch(r"[0-9a-f]{32}", dokument_id) else None
        if dok is None:
            raise HTTPException(404, "Dokument nicht gefunden")
        return dok

    @app.get("/gesund")
    def gesund() -> dict:
        return {"ok": True}

    def kunden_zeilen(conn) -> list[dict]:
        zeilen = []
        passt = schwaerz_pruefer()
        for k in kundenkreis.echte(conn):
            doks = db.dokumente_von(conn, k.kunden_id)
            offen = sum(1 for d in doks if stand_von(d, passt).offen)
            zeilen.append({"kunde": k, "anzahl": len(doks), "offen": offen})
        return zeilen

    def neue_fuer(conn, kunden: list[db.Kunde]) -> list[dict]:
        """New reports in the customer folders, with their customer, for the template _neue_berichte.html."""
        e = app.state.einstellungen
        if e is None:
            return []
        nach_id = {k.kunden_id: k for k in kunden}
        return [{"kunde": nach_id[n.kunden_id], "bericht": n} for n in waechter.neue_berichte(conn, e, kunden)]

    def kunden_liste_seite(request: Request, conn, **extra) -> HTMLResponse:
        """Start page: to-do box, customers, archive folders not set up yet, hidden folders."""
        e = app.state.einstellungen
        kunden = kundenkreis.echte(conn)
        neue_roh = waechter.neue_berichte(conn, e, kunden) if e is not None else []
        nach_id = {k.kunden_id: k for k in kunden}
        extra.setdefault("formular", {})
        return seite(request, "kunden.html", zeilen=kunden_zeilen(conn), monat=f"{date.today():%Y-%m}-",
                     neue=[{"kunde": nach_id[n.kunden_id], "bericht": n} for n in neue_roh],
                     zu_tun=zu_tun.berechnen(conn, pfade, e, kunden, neue_roh, rueckweg_uebersicht(pfade, conn)),
                     archiv_aktiv=e is not None,
                     archiv_offen=archiv.uneingerichtete(e, conn) if e is not None else [],
                     archiv_aus=archiv.ausgeblendet_liste(e, conn) if e is not None else [],
                     eingang_fehlt=waechter.eingang_fehlt(e, kunden) if e is not None else [],
                     eingang_name=e.labor_eingang if e is not None else "", **extra)

    @app.get("/", response_class=HTMLResponse)
    def startseite(request: Request, conn=Depends(verbindung)):
        return kunden_liste_seite(request, conn)

    def passende_archiv_ordner(conn, vorname: str, nachname: str) -> list[archiv.ArchivOrdner]:
        """Archive folders not set up yet whose name fits this person (same tolerant match as the customer page)."""
        e = app.state.einstellungen
        if e is None:
            return []
        namen = set(kundenarchiv.kandidaten(e.kundenarchiv, SimpleNamespace(vorname=vorname, nachname=nachname),
                                            set()))
        return [o for o in archiv.uneingerichtete(e, conn) if o.name in namen]

    @app.post("/kunden/kuerzel-vorschlag")
    def kuerzel_vorschlag(vorname: str = Form(""), nachname: str = Form("")):
        """Suggested three letters for the new-customer form (names only in the POST body, never in a URL)."""
        if not (db.ascii_buchstaben(vorname) and db.ascii_buchstaben(nachname)):
            return JSONResponse({"buchstaben": ""})
        return JSONResponse({"buchstaben": db.initialen(vorname, nachname)})

    @app.post("/kunden")
    def kunde_neu(request: Request, vorname: str = Form(""), nachname: str = Form(""), geburtsdatum: str = Form(""),
                  geschlecht: str = Form(""), buchstaben: str = Form(""), trotzdem: str = Form(""),
                  conn=Depends(verbindung)):
        formular = {"vorname": vorname, "nachname": nachname, "geburtsdatum": geburtsdatum,
                    "geschlecht": geschlecht, "buchstaben": buchstaben}
        kuerzel = buchstaben.strip() or None  # empty: initials as before
        if trotzdem != "ja":
            try:
                db.kunde_pruefen(vorname, nachname, date.fromisoformat(geburtsdatum), geschlecht, date.today(),
                                 kuerzel)
            except ValueError:
                passend = []  # invalid input: neuer_kunde below reports it
            else:
                passend = passende_archiv_ordner(conn, vorname, nachname)
            if passend:  # ask before creating a second folder for a person who already has one
                return kunden_liste_seite(request, conn, formular=formular, frage=passend[0])
        vorher = {k.kunden_id for k in kundenkreis.echte(conn)}
        meldungen: list[str] = []
        try:
            k = neuer_kunde(pfade, conn, vorname, nachname, date.fromisoformat(geburtsdatum), geschlecht,
                            e=app.state.einstellungen, schreiber=verknuepfung_schreiber, buchstaben=kuerzel,
                            meldungen=meldungen)
        except OSError:
            # folders could not be created: remove the half-created customer, so no ghost stays in the list
            rest: list[str] = []
            for halb in [k for k in kundenkreis.echte(conn) if k.kunden_id not in vorher]:
                try:
                    rest.extend(str(p) for p in kunde_loeschen(pfade, conn, halb.kunden_id, app.state.einstellungen))
                except (OSError, ValueError) as grund:
                    rest.append(f"Kunde {halb.kunden_id} ({grund})")
            text = ("Der Kunde konnte nicht angelegt werden, weil ein Ordner nicht erstellt werden konnte. ")
            if rest:
                text += (f"Das Aufräumen ist nicht ganz gelungen. Lösche von Hand: {'; '.join(rest)}. ")
            else:
                text += "Es wurde nichts angelegt. "
            text += "Prüfe, ob der Speicherort der App beschreibbar ist."
            return kunden_liste_seite(request, conn, formular=formular, fehler=text)
        except ValueError as e:
            text = str(e) if any(w in str(e) for w in ("Pflicht", "Geschlecht", "Zukunft", "Kürzel")) \
                else "Geburtsdatum ungültig."
            return kunden_liste_seite(request, conn, formular=formular, fehler=text)
        if meldungen:  # created, but e.g. the shortcut failed: shown as an error line on the customer page
            text = " ".join(meldungen)
            if k.kundenordner:  # the folder name is a plain name and never goes into a URL
                text = text.replace(k.kundenordner, "(Kundenordner)")
            return _weiter(f"/kunden/{k.kunden_id}", fehler=text)
        return _weiter(f"/kunden/{k.kunden_id}")

    def kunden_ordner(kunde) -> dict[str, Path]:
        ordner = {"original": originale_ordner(pfade, kunde),
                  "claude": claude_ordner(pfade, kunde.kunden_id), "fertig": fertig_ordner(pfade, kunde)}
        e = app.state.einstellungen
        k_ordner = kundenarchiv.kundenordner(e, kunde) if e is not None else None
        if k_ordner is not None:
            ordner["kundenordner"] = k_ordner
            ordner["protokolle"] = k_ordner / e.protokolle
        return ordner

    def archiv_daten(conn, kunde) -> dict:
        """Customer-folder block of the customer page: suggestions, taken folders, Cowork path, missing shortcut."""
        e = app.state.einstellungen
        daten = {"archiv_aktiv": e is not None, "vorschlaege": [], "vergeben": [], "verknuepfung_fehlt": False,
                 "ordner_fehlen": [],
                 "ordner_namen": {"eingang": e.labor_eingang if e is not None else ""}}
        k_ordner = kundenarchiv.kundenordner(e, kunde) if e is not None else None
        if k_ordner is not None:  # read only: the shortcut is written by the retry button, never by viewing the page
            daten["verknuepfung_fehlt"] = not (k_ordner / f"{e.verknuepfung}.lnk").exists()
            if k_ordner.is_dir():  # inbox / protocols missing: ask, create only after the click
                daten["ordner_fehlen"] = archiv.benoetigte_fehlen(e, kunde)
        if e is not None and kunde.kundenordner is None:
            for name in kundenarchiv.kandidaten(e.kundenarchiv, kunde, set()):
                besitzer = db.kunde_mit_ordner(conn, name)
                if besitzer is None:
                    daten["vorschlaege"].append(name)
                else:
                    daten["vergeben"].append({"name": name, "kunden_id": besitzer})
        return daten

    def kunde_seite(request: Request, conn, kunde, **extra) -> HTMLResponse:
        dokumente = db.dokumente_von(conn, kunde.kunden_id)
        passt = schwaerz_pruefer()
        return seite(request, "kunde.html", kunde=kunde, dokumente=dokumente,
                     staende=[(d, stand_von(d, passt)) for d in dokumente],
                     ordner=kunden_ordner(kunde), neue=neue_fuer(conn, [kunde]),
                     bekannte=waechter.bekannte_im_eingang(conn, app.state.einstellungen, kunde)
                     if app.state.einstellungen is not None else [],
                     **archiv_daten(conn, kunde), **extra)

    @app.post("/kunden/{kid}/eingang")
    def eingang_bearbeiten(request: Request, kid: str, datei: str = Form(""), aktion: str = Form(""),
                           conn=Depends(verbindung)):
        kunde = kunde_oder_404(conn, kid)
        if aktion == "wieder_anbieten":  # only a file in this customer's intake the user ignored before
            ignoriert = [b for b in waechter.bekannte_im_eingang(conn, app.state.einstellungen, kunde)
                         if b.art == "ignoriert" and b.relativ == datei] if app.state.einstellungen is not None else []
            if not ignoriert:
                raise HTTPException(400, "Diese Datei ist nicht ignoriert.")
            db.ignoriert_vergessen(conn, ignoriert[0].hash)
            return _weiter(f"/kunden/{kid}", meldung="Der Bericht wird wieder angeboten.")
        # only a report the watcher currently offers for this customer; the name is never used as a path
        passend = [n for n in waechter.neue_berichte(conn, app.state.einstellungen, [kunde])
                   if n.datei.name == datei] if app.state.einstellungen is not None else []
        if not passend or aktion not in ("importieren", "ignorieren"):
            raise HTTPException(400, "Diese Datei wird nicht angeboten.")
        bericht = passend[0]
        if aktion == "ignorieren":
            db.ignoriert_merken(conn, bericht.hash, kid)
            return _weiter(f"/kunden/{kid}", meldung="Der Bericht wird nicht mehr angeboten.")
        try:
            inhalt = bericht.datei.read_bytes()
            if len(inhalt) > MAX_UPLOAD:
                return kunde_seite(request, conn, kunde, fehler="Datei ist größer als 30 MB.")
            dokument_id = v.importieren(pfade, conn, kid, inhalt)
        except ValueError as fehler:
            return kunde_seite(request, conn, kunde, fehler=str(fehler))
        except Exception:
            return kunde_seite(request, conn, kunde, fehler="Die PDF-Datei konnte nicht gelesen werden.")
        return _weiter(f"/dokumente/{dokument_id}")

    @app.get("/kunden/{kid}", response_class=HTMLResponse)
    def kunde_ansicht(request: Request, kid: str, conn=Depends(verbindung)):
        kunde = kunde_oder_404(conn, kid)
        return kunde_seite(request, conn, kunde, fertig_meldung=fertig_meldung(conn, kunde, request))

    def fertig_meldung(conn, kunde, request: Request) -> str | None:
        """One-time message after a release (`?freigegeben=<id>&weg=pdf|tabelle`): only for a report of this customer
        that is really released on that path; any other or broken parameter shows nothing."""
        did, weg = request.query_params.get("freigegeben"), request.query_params.get("weg")
        if not did or weg not in ("pdf", "tabelle") or not re.fullmatch(r"[0-9a-f]{32}", did):
            return None
        dok = db.dokument_laden(conn, did)
        if dok is None or dok.kunden_id != kunde.kunden_id:
            return None
        s = berichtsstand.stand(pfade, dok)
        if weg not in s.wege:
            return None
        if weg == "tabelle":
            datei, datum = dok.ausgabe, dok.probendatum
        else:
            datei, datum = next((n for n in s.dateien if n != dok.ausgabe), None), s.probendatum
        if not datei:
            return None
        tag = _tag_de(datum) or _tag_de(dok.importiert)
        return (f"Bericht vom {tag} ist an Claude übergeben. Er liegt im Claude-Ordner von {kunde.kunden_id} "
                f"({datei}). Nächster Schritt: Öffne in deinem Cowork-Projekt einen neuen Chat und füge den Startprompt ein.")

    def kundenordner_zuordnen(conn, kunde, name: str) -> str | None:
        """Assign the folder and write the shortcut. -> reason in German if the shortcut failed, else None."""
        e = app.state.einstellungen
        db.kundenordner_setzen(conn, kunde.kunden_id, name)
        return kundenarchiv.verknuepfung_sicherstellen(e, db.kunde_laden(conn, kunde.kunden_id),
                                                       claude_ordner(pfade, kunde.kunden_id), verknuepfung_schreiber)

    @app.post("/kunden/{kid}/verknuepfung")
    def verknuepfung_erneut(kid: str, conn=Depends(verbindung)):
        kunde = kunde_oder_404(conn, kid)
        e = app.state.einstellungen
        if e is None or kunde.kundenordner is None:
            return _weiter(f"/kunden/{kid}", fehler="Dieser Kunde hat noch keinen Kundenordner.")
        try:
            grund = kundenarchiv.verknuepfung_sicherstellen(e, kunde, claude_ordner(pfade, kid), verknuepfung_schreiber)
        except OSError:
            grund = "Die Verknüpfung konnte nicht angelegt werden. Versuche es erneut."
        if grund:
            return _weiter(f"/kunden/{kid}", fehler=grund)
        return _weiter(f"/kunden/{kid}", meldung="Verknüpfung angelegt.")

    @app.post("/kunden/{kid}/kundenordner")
    def kundenordner_festlegen(kid: str, ordnername: str = Form(""), aktion: str = Form(""),
                               conn=Depends(verbindung)):
        kunde = kunde_oder_404(conn, kid)
        e = app.state.einstellungen
        url = f"/kunden/{kid}"
        if e is None:
            return _weiter(url, fehler="Die App ist noch nicht eingerichtet.")
        if kunde.kundenordner is not None:
            return _weiter(url, fehler="Dieser Kunde hat schon einen Kundenordner.")
        if aktion == "waehlen":
            gewaehlt = ordner_waehler("Kundenordner wählen", e.kundenarchiv)
            if gewaehlt is None:
                return _weiter(url)
            if not gewaehlt.is_dir() or os.path.normcase(os.path.abspath(gewaehlt.parent)) != \
                    os.path.normcase(os.path.abspath(e.kundenarchiv)):
                return _weiter(url, fehler=f"Der Ordner liegt nicht direkt im Kundenarchiv ({e.kundenarchiv}). "
                                           f"Wähle einen Kundenordner aus diesem Archiv.")
            name = gewaehlt.name
        elif aktion == "muster":
            ziel = e.kundenarchiv / kundenarchiv._ordner_ziel_name(kunde)
            gab_es = ziel.exists()
            try:
                name = kundenarchiv.aus_muster_anlegen(e.kundenarchiv, e.muster, kunde)
            except ValueError as fehler:
                return _weiter(url, fehler=str(fehler))
            except OSError:
                if not gab_es and ziel.exists():  # a half-copied folder created just now: remove it again
                    try:
                        shutil.rmtree(ziel)
                    except OSError:
                        pass
                    if ziel.exists():
                        return _weiter(url, fehler=f"Der Ordner konnte im Kundenarchiv nicht vollständig angelegt "
                                                   f"werden. Es liegt noch ein Rest dort. Lösche ihn von Hand: "
                                                   f"{ziel}. Es wurde nichts zugeordnet.")
                return _weiter(url, fehler="Der Ordner konnte im Kundenarchiv nicht angelegt werden. "
                                           "Es wurde nichts zugeordnet. Prüfe, ob das Kundenarchiv beschreibbar ist.")
        else:
            name = ordnername
            if not name or name != Path(name).name or name in (".", "..") or not (e.kundenarchiv / name).is_dir():
                return _weiter(url, fehler="Diesen Ordner gibt es im Kundenarchiv nicht.")
        try:
            grund = kundenordner_zuordnen(conn, kunde, name)
        except ValueError as fehler:
            return _weiter(url, fehler=str(fehler).replace("Ordner gehoert", "Dieser Ordner gehört"))
        except OSError:
            return _weiter(url, fehler="Die Verknüpfung im Kundenordner konnte nicht angelegt werden.")
        if grund:  # assigned, but the shortcut failed: the customer page offers "Erneut versuchen"
            return _weiter(url, fehler=f"Kundenordner zugeordnet. {grund}")
        return _weiter(url, meldung="Kundenordner zugeordnet.")

    @app.post("/kunden/{kid}/loeschen")
    def kunde_loeschen_route(kid: str, bestaetigung: str = Form(""), conn=Depends(verbindung)):
        kunde = kunde_oder_404(conn, kid)
        if bestaetigung.strip() != kunde.kunden_id:
            return _weiter(f"/kunden/{kid}", fehler=f"Zum Löschen tippe das Kürzel {kunde.kunden_id} ein. "
                                                    f"Nichts wurde gelöscht.")
        try:
            offen = kunde_loeschen(pfade, conn, kid, app.state.einstellungen)
        except OSError as fehler:
            return _weiter(f"/kunden/{kid}", fehler=f"Das Löschen ist fehlgeschlagen: {fehler}")
        if offen:  # the customer is gone from the app, but some files could not be removed
            return _weiter("/", fehler=f"Kunde {kid} ist aus der App gelöscht, aber diese Pfade konnten nicht "
                                       f"gelöscht werden. Lösche sie von Hand: {'; '.join(offen)}. "
                                       f"Lösche auch das Cowork-Projekt {kid}.")
        return _weiter("/", meldung=f"Kunde {kid} ist gelöscht. Lösche auch das Cowork-Projekt {kid}. "
                                    f"Sicherungen enthalten den Kunden weiter.")

    @app.post("/kunden/{kid}/ordner/{art}")
    def ordner_oeffnen(kid: str, art: str, conn=Depends(verbindung)):
        kunde = kunde_oder_404(conn, kid)
        ordner = kunden_ordner(kunde)
        if art not in ordner:
            raise HTTPException(404, "Ordner unbekannt")
        if art == "original":
            originale_spiegeln(pfade, conn, kunde)
        if art not in ("kundenordner", "protokolle"):  # nothing is created in the customer archive here
            ordner[art].mkdir(parents=True, exist_ok=True)
        try:
            oeffner(ordner[art])
        except OSError:
            return _weiter(f"/kunden/{kid}", fehler=f"Ordner konnte nicht geöffnet werden: {ordner[art]}")
        return _weiter(f"/kunden/{kid}", meldung="Ordner im Explorer geöffnet.")

    @app.post("/kunden/{kid}/dokumente")
    def hochladen(request: Request, kid: str, datei: UploadFile = File(...), conn=Depends(verbindung)):
        kunde = kunde_oder_404(conn, kid)
        inhalt = datei.file.read(MAX_UPLOAD + 1)
        if len(inhalt) > MAX_UPLOAD:
            return kunde_seite(request, conn, kunde, fehler="Datei ist größer als 30 MB.")
        try:
            dokument_id = v.importieren(pfade, conn, kid, inhalt)
        except ValueError as e:
            return kunde_seite(request, conn, kunde, fehler=str(e))
        except Exception:
            return kunde_seite(request, conn, kunde, fehler="Die PDF-Datei konnte nicht gelesen werden.")
        meldung, fehler = kopie_melden(kunde, datei.filename or "", inhalt, dokument_id)
        return _weiter(f"/dokumente/{dokument_id}", meldung=meldung, fehler=fehler)

    def kopie_melden(kunde, dateiname: str, inhalt: bytes, dokument_id: str) -> tuple[str | None, str | None]:
        """Copy of a browser upload into the customer's intake folder -> (message, error) for the next page.
        The texts never hold the file name: they travel in the URL."""
        e = app.state.einstellungen
        if e is None:
            return None, None
        try:
            ergebnis = waechter.kopie_in_eingang(e, kunde, dateiname, inhalt,
                                                 v.dokument_ordner(pfade, dokument_id) / waechter.KOPIE_VERMERK)
        except OSError:
            return None, (f"Eingelesen. Die Kopie in den Kundenordner ({e.labor_eingang}) ist nicht gelungen. "
                          f"Lege das PDF dort selbst ab, damit alle Originale an einem Ort liegen.")
        return {
            "abgelegt": (f"Eingelesen. Eine Kopie liegt jetzt auch im Kundenordner unter {e.labor_eingang}, "
                         f"bei deinen anderen Originalen.", None),
            "schon_da": (f"Eingelesen. Das PDF lag schon im Kundenordner unter {e.labor_eingang}, die App hat "
                         f"keine zweite Kopie angelegt.", None),
            "kein_ordner": ("Eingelesen. Dieser Kunde hat noch keinen Kundenordner, darum liegt das PDF nur in der "
                            "App (Kundenseite → Originale). Ordne den Kundenordner auf der Kundenseite zu.", None),
            "kein_eingang": (f"Eingelesen. Im Kundenordner fehlt der Ordner {e.labor_eingang}, darum liegt dort "
                             f"keine Kopie. Lege ihn auf der Kundenseite an.", None),
        }[ergebnis]

    def trockener_zustand(conn, dokument_id: str, kunde, seiten, vorlage: vorlage_mod.Vorlage) -> tuple[dict, str]:
        """State and Markdown preview `vorlage` would give this report, computed in memory: nothing is written."""
        alt = v._roh_laden(pfade, dokument_id)
        roh = v._zustand_berechnen(vorlage, seiten, alt.get("bestaetigt", []))  # the one extraction of this call
        # Same steps as `v.funde_trocken`, but on `roh`, so the report is not extracted a second time.
        stand = dict(roh, ausnahmen=list(alt.get("ausnahmen", [])))
        v._grafik_funde_setzen(v.dokument_ordner(pfade, dokument_id), seiten, stand, kunde)
        funde, _ = v._funde_berechnen(stand, kunde, pfade)  # includes the graphic check points
        beim_anlernen = tabelle_pruefseite.vorschau_markieren(
            funde, seiten, app.state.assistent_felder.get(dokument_id) or {}, roh["felder"].get("geburtsdatum"),
            kunde.geburtsdatum)
        probendatum = parse_datum(roh["felder"].get("probendatum") or "")
        zeilen = [Zeile.from_dict(z) for z in roh["zeilen"]]
        zustand = {"vorlage": roh["vorlage"], "zeilen": zeilen, "funde": funde,
                   "aussen": [Box.from_dict(b) for b in roh["aussen"]],
                   "ausgeschlossen": [Box.from_dict(b) for b in roh["ausgeschlossen"]], "vorlage_mehrdeutig": False,
                   "grafiken": roh.get("grafiken", []), "beim_anlernen": beim_anlernen}
        jahre = alter(kunde.geburtsdatum, probendatum) if probendatum else None
        text = markdown.rendern(kunde.kunden_id, vorlage.labor, probendatum, jahre, kunde.geschlecht,
                                [b.titel for b in vorlage.bereiche], zeilen,
                                befunddatum=parse_datum(roh["felder"].get("befunddatum") or ""),
                                rot_als_markierung=vorlage.rot_als_markierung,
                                grafiken=[(g["bereich_index"], n, v.grafik_datei(v.VORSCHAU_NAME, n))
                                          for n, g in enumerate(roh.get("grafiken", []), 1)],
                                tabelle=parameter.laden(pfade))
        return zustand, text

    def dokument_kontext(conn, dokument_id: str, trocken: vorlage_mod.Vorlage | None = None) -> dict:
        """Context of the report page; with `trocken` the check points and preview of that template (not stored)."""
        dok = dokument_oder_404(conn, dokument_id)
        kunde = db.kunde_laden(conn, dok.kunden_id)
        try:
            seiten = seiten_laden(v.dokument_ordner(pfade, dokument_id) / "seiten.json")
        except FileNotFoundError:
            seiten = []
        grafiken = []
        beim_anlernen: list[str] = []
        if trocken is None:
            zustand, vorschau_text = v.zustand_laden(pfade, dokument_id), v.vorschau(pfade, conn, dokument_id)
            try:
                roh = v._roh_laden(pfade, dokument_id)
                grafiken = [{"n": n, "titel": g["titel"], "seite": int(g["seite"]) + 1,
                             "bild": f"/dokumente/{dokument_id}/grafik/{n}.png"}
                            for n, g in enumerate(roh.get("grafiken", []), 1)]
                beim_anlernen = list(roh.get("bestaetigt_beim_anlernen") or {})
            except (FileNotFoundError, KeyError, TypeError, ValueError, AttributeError):
                grafiken = []
        else:
            zustand, vorschau_text = trockener_zustand(conn, dokument_id, kunde, seiten, trocken)
            beim_anlernen = zustand["beim_anlernen"]
            grafiken = [{"n": n, "titel": g["titel"], "seite": int(g["seite"]) + 1,
                         "bild": f"/dokumente/{dokument_id}/anlernen/grafik/{n}.png"}
                        for n, g in enumerate(zustand["grafiken"], 1)]
        funde = sorted(zustand["funde"], key=lambda f: (f.status != "offen", not f.hart))
        seitenzahl = len(seiten)
        # Only meaningful once a template decided what is taken; without one, nothing is listed.
        weggelassen, weggelassen_offen = (_weggelassen(seiten, zustand["aussen"], zustand["ausgeschlossen"])
                                          if zustand["vorlage"] else ([], False))
        # What goes to Claude, as rectangles on the original pages (removed rows shown separately).
        markiert = [{"seite": z.seite, "bbox": z.bbox, "entfernt": z.entfernt}
                    for z in zustand["zeilen"] if z.bbox is not None]
        funde_vorlage = [f for f in funde if pruefpunkte.gruppe(f) == pruefpunkte.GRUPPE_VORLAGE
                         and f.status != "bestaetigt"]
        funde_akzeptiert = [f for f in funde if pruefpunkte.gruppe(f) == pruefpunkte.GRUPPE_VORLAGE
                            and f.status == "bestaetigt"]
        funde_bericht = [f for f in funde if pruefpunkte.gruppe(f) == pruefpunkte.GRUPPE_BERICHT]
        return dict(dok=dok, kunde=kunde, funde=funde, zeilen=zustand["zeilen"],
                    funde_vorlage=funde_vorlage, funde_akzeptiert=funde_akzeptiert, funde_bericht=funde_bericht,
                    seitenzahl=seitenzahl, markiert=markiert,
                    weggelassen=weggelassen, weggelassen_offen=weggelassen_offen,
                    offen=any(f.status == "offen" for f in funde), vorschau=vorschau_text,
                    mehrdeutig=zustand["vorlage_mehrdeutig"], grafiken=grafiken, beim_anlernen=beim_anlernen)

    def ablauf_fuer(dok: db.Dokument, ort: str, pdf: dict | None = None, stand=None,
                    labor: str | None = None) -> dict:
        """The flow rail of one report, the same on every page of its flow (report page, check page, wizards)."""
        if pdf is None:
            try:
                pdf = pdfweg.zustand(pfade, dok.dokument_id)
            except (OSError, ValueError):
                pdf = {}
        stand = stand or stand_von(dok)
        datum = stand.probendatum
        try:
            datum = date.fromisoformat(datum).strftime("%d.%m.%Y") if datum else None
        except ValueError:
            datum = None
        vorlagen = None if ort.startswith("assistent") else schwaerz_vorlagen_namen(dok.dokument_id, pdf)
        return berichtsstand.ablauf(stand, ort, ohne_vorlage=bool(pdf.get("ohne_vorlage")), labor=labor,
                                    kuerzel=dok.kunden_id, probendatum=datum, vorlagen=vorlagen)

    def schwaerz_vorlagen_namen(dokument_id: str, pdf: dict) -> list[str] | None:
        """Names of the redaction templates for the rail: the one already used, else those that fit (read only, the
        report state stays untouched). None if it cannot be told."""
        if pdf.get("ohne_vorlage"):
            return None
        if isinstance(pdf.get("vorlage"), dict) and pdf["vorlage"].get("name"):
            return [pdf["vorlage"]["name"]]
        try:
            seiten = seiten_laden(v.dokument_ordner(pfade, dokument_id) / "seiten.json")
            return [k.name for k in sz.passende(sz.alle_laden(pfade.schwaerz_vorlagen), seiten)]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def dokument_seite(request: Request, conn, dokument_id: str, **extra) -> HTMLResponse:
        kontext = dokument_kontext(conn, dokument_id)
        try:
            pdf = pdfweg.zustand(pfade, dokument_id)
        except (OSError, ValueError):
            pdf = {"status": "unklar", "ausgabe": None}  # the PDF card shows it; removing stays locked via `stand`
        stand = stand_von(kontext["dok"])
        leiste = ablauf_fuer(kontext["dok"], "bericht", pdf=pdf, stand=stand)
        extra.setdefault("muster", kundenkreis.ist_muster_dokument(conn, dokument_id))
        return seite(request, "dokument.html", **kontext, pdf=pdf, stand=stand, ablauf=leiste,
                     abgleich=kunden_abgleich(dokument_id, kontext["kunde"]), **extra)

    def kunden_abgleich(dokument_id: str, kunde: db.Kunde) -> dict:
        try:
            seiten = seiten_laden(v.dokument_ordner(pfade, dokument_id) / "seiten.json")
        except (OSError, ValueError, KeyError, TypeError):
            seiten = []
        return kundenabgleich.zusammenfassung(seiten, kunde)

    NEU_GELESEN = ("Dieser Bericht wurde mit der verbesserten Texterkennung neu gelesen. Bitte sieh dir die "
                   "Pruefpunkte noch einmal an - fruehere Korrekturen gelten fuer die alte Lesung.")

    def auffrischen(conn, dokument_id: str) -> str | None:
        """Read a document again if an older app version read it; the hint for the page, or None."""
        dokument_oder_404(conn, dokument_id)
        return NEU_GELESEN if v.lesung_auffrischen(pfade, conn, dokument_id) else None

    @app.get("/dokumente/{dokument_id}", response_class=HTMLResponse)
    def dokument_ansicht(request: Request, dokument_id: str, stelle: str | None = None, seite: int | None = None,
                         conn=Depends(verbindung)):
        hinweis = auffrischen(conn, dokument_id)
        extra: dict = {"meldung": hinweis} if hinweis else {}
        # "stelle" (x0,y0,x1,y1 as page fractions) + "seite": the spot a check point card jumps to
        try:
            r = [float(t) for t in (stelle or "").split(",")]
        except ValueError:
            r = []
        if len(r) == 4 and seite is not None and 0 <= r[0] < r[2] <= 1 and 0 <= r[1] < r[3] <= 1:
            extra["stelle"] = {"seite": seite, "bbox": r}
        # A refused release: shown at the release button and above the check points, not only at the top.
        extra["freigabe_fehler"] = request.query_params.get("freigabe_fehler")
        # The PDF start found no / several fitting redaction templates: the report page offers the next step.
        aufgabe = request.query_params.get("pdf")
        if aufgabe in ("keine_vorlage", "mehrere"):
            extra["pdf_aufgabe"] = aufgabe
            if aufgabe == "mehrere":
                try:
                    extra["pdf_passende"] = sorted(x.name for x in pdfweg.passende_vorlagen(pfade, dokument_id))
                except (OSError, ValueError, KeyError):
                    extra["pdf_passende"] = []
        return dokument_seite(request, conn, dokument_id, **extra)

    def aktion(request: Request, conn, dokument_id: str, ausfuehren) -> HTMLResponse:
        dokument_oder_404(conn, dokument_id)
        try:
            ausfuehren()
        except (ValueError, v.FreigabeGesperrt) as e:
            return dokument_seite(request, conn, dokument_id, fehler=str(e))
        return dokument_seite(request, conn, dokument_id)

    @app.post("/dokumente/{dokument_id}/auswerten", response_class=HTMLResponse)
    def neu_auswerten(request: Request, dokument_id: str, conn=Depends(verbindung)):
        return aktion(request, conn, dokument_id, lambda: v.auswerten(pfade, conn, dokument_id))

    @app.post("/dokumente/{dokument_id}/funde/bestaetigen", response_class=HTMLResponse)
    def bestaetigen(request: Request, dokument_id: str, schluessel: str = Form(...), conn=Depends(verbindung)):
        return aktion(request, conn, dokument_id, lambda: v.fund_bestaetigen(pfade, conn, dokument_id, schluessel))

    @app.post("/dokumente/{dokument_id}/funde/akzeptieren")
    def akzeptieren(dokument_id: str, schluessel: str = Form(...), bestaetigt: str = Form(""),
                    conn=Depends(verbindung)):
        """Accept a hard check point for this report. Only with bestaetigt=1 (set by the confirmation window)."""
        dokument_oder_404(conn, dokument_id)
        url = f"/dokumente/{dokument_id}?weg=tabelle"
        try:
            v.fund_akzeptieren(pfade, conn, dokument_id, schluessel, bestaetigt=(bestaetigt == "1"))
        except ValueError as e:
            return RedirectResponse(f"{url}&fehler={quote(str(e))}", status_code=303)
        return RedirectResponse(f"{url}#pruefpunkte", status_code=303)

    @app.post("/dokumente/{dokument_id}/zellen", response_class=HTMLResponse)
    def korrigieren(request: Request, dokument_id: str, zeile: int = Form(...), rolle: str = Form(...),
                    text: str = Form(...), conn=Depends(verbindung)):
        return aktion(request, conn, dokument_id,
                      lambda: v.zelle_korrigieren(pfade, conn, dokument_id, zeile, rolle, text))

    @app.post("/dokumente/{dokument_id}/zeilen/{zeile}/entfernen", response_class=HTMLResponse)
    def entfernen(request: Request, dokument_id: str, zeile: int, conn=Depends(verbindung)):
        return aktion(request, conn, dokument_id, lambda: v.zeile_entfernen(pfade, conn, dokument_id, zeile))

    @app.post("/dokumente/{dokument_id}/zeilen/{zeile}/hinweis-entfernen", response_class=HTMLResponse)
    def hinweis_entfernen(request: Request, dokument_id: str, zeile: int, conn=Depends(verbindung)):
        return aktion(request, conn, dokument_id, lambda: v.kommentar_entfernen(pfade, conn, dokument_id, zeile))

    @app.post("/dokumente/{dokument_id}/zeilen/{zeile}/kein-messwert")
    def kein_messwert(dokument_id: str, zeile: int, conn=Depends(verbindung)):
        """The row is rating text, not a result: remember its name in the template and read the report again."""
        dokument_oder_404(conn, dokument_id)
        roh = v._roh_laden(pfade, dokument_id)
        if not 0 <= zeile < len(roh.get("zeilen", [])):
            raise HTTPException(404, "Zeile nicht gefunden")
        z = Zeile.from_dict(roh["zeilen"][zeile])
        name = z.zellen["parameter"].text.strip() if z.art == "ergebnis" and "parameter" in z.zellen else ""
        if not name or roh.get("vorlage") is None:
            raise HTTPException(400, "Diese Zeile hat keinen Namen, den die Vorlage sich merken kann.")
        vorlage = vorlage_mod.Vorlage.from_dict(roh["vorlage"])
        if name_schluessel(name) not in {name_schluessel(n) for n in vorlage.kein_messwert}:
            vorlage.kein_messwert.append(name)
        try:
            v.vorlage_anwenden(pfade, conn, dokument_id, vorlage.to_dict(), not vorlage.einmalig)
        except ValueError as e:
            return _weiter(f"/dokumente/{dokument_id}", fehler=str(e))
        return _weiter(f"/dokumente/{dokument_id}")

    @app.post("/dokumente/{dokument_id}/zeilen/{zeile}/ist-rot", response_class=HTMLResponse)
    def ist_rot(request: Request, dokument_id: str, zeile: int, conn=Depends(verbindung)):
        """Unclear colour answered with "Ist rot": the value goes to Claude marked "auffällig" (this report only)."""
        return aktion(request, conn, dokument_id,
                      lambda: tabelle_pruefseite.als_rot_markieren(pfade, conn, dokument_id, zeile))

    @app.post("/dokumente/{dokument_id}/probendatum", response_class=HTMLResponse)
    def probendatum_eintragen(request: Request, dokument_id: str, datum: str = Form(""), conn=Depends(verbindung)):
        """Sample date typed at its check point (TT.MM.JJJJ), when the template reads none in this report."""
        return aktion(request, conn, dokument_id,
                      lambda: tabelle_pruefseite.probendatum_eintragen(pfade, conn, dokument_id, datum))

    @app.post("/dokumente/{dokument_id}/freigeben", response_class=HTMLResponse)
    def freigeben(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dok = dokument_oder_404(conn, dokument_id)
        try:
            v.freigeben(pfade, conn, dokument_id)
        except (ValueError, v.FreigabeGesperrt) as e:
            # Open the table path and jump to the check point the final check created (or to the message).
            try:
                offen = any(f.status == "offen" for f in v.zustand_laden(pfade, dokument_id)["funde"])
            except (FileNotFoundError, KeyError, ValueError):
                offen = False
            anker = "pruefpunkte" if offen else "freigabe-fehler"
            return RedirectResponse(f"/dokumente/{dokument_id}?weg=tabelle&freigabe_fehler={quote(str(e))}#{anker}",
                                    status_code=303)
        # Done here: back to the customer, who shows the one-time message for this path (Spec goal 6).
        return RedirectResponse(f"/kunden/{dok.kunden_id}?freigegeben={dokument_id}&weg=tabelle", status_code=303)

    @app.post("/dokumente/{dokument_id}/freigabe-zurueckziehen", response_class=HTMLResponse)
    def freigabe_zurueckziehen(request: Request, dokument_id: str, weg: str = Form(""), conn=Depends(verbindung)):
        """Withdraw the release of one path. `weg` (pdf|tabelle) names it; without it the released path is taken
        (PDF first, as before). A named path that is not released withdraws nothing."""
        dok = dokument_oder_404(conn, dokument_id)
        wege = stand_von(dok).wege
        gewaehlt = weg if weg in wege else (None if weg else (wege[0] if wege else "tabelle"))
        ergebnis: dict = {}

        def ausfuehren():
            if gewaehlt is None:
                raise ValueError("Dieser Weg ist nicht freigegeben. Es wurde nichts zurückgezogen.")
            modul = pdfweg if gewaehlt == "pdf" else v
            ergebnis["gesehen"] = modul.freigabe_zurueckziehen(pfade, conn, dokument_id)

        antwort = aktion(request, conn, dokument_id, ausfuehren)
        if "gesehen" in ergebnis:
            text = "Freigabe zurückgezogen. Der Bericht ist wieder bearbeitbar."
            if ergebnis["gesehen"]:
                text += (" Claude hat diesen Bericht evtl. schon gesehen. Was du tust: Sag Claude in Cowork, dass die "
                         "alte Fassung nicht mehr gilt, und lösche eine schon geschriebene Auswertung dazu. Warum: "
                         "Sonst stützt sich die Auswertung auf Werte, die du inzwischen geändert hast.")
            return dokument_seite(request, conn, dokument_id, meldung=text)
        return antwort

    @app.post("/dokumente/{dokument_id}/entfernen")
    def bericht_entfernen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Remove a report that is not released (e.g. read in at the wrong customer). In the inbox only the app's own
        upload copy goes; the user's own PDFs stay."""
        dok = dokument_oder_404(conn, dokument_id)
        e = app.state.einstellungen
        kopie_dabei = waechter.eigene_kopie(e, db.kunde_laden(conn, dok.kunden_id), v.dokument_ordner(
            pfade, dokument_id) / waechter.KOPIE_VERMERK) is not None
        try:
            offen = dokument_entfernen.entfernen(pfade, conn, dokument_id, e)
        except dokument_entfernen.EntfernenGesperrt as e:
            antwort = dokument_seite(request, conn, dokument_id, fehler=str(e))
            antwort.status_code = 409
            return antwort
        except OSError:
            return _weiter(f"/dokumente/{dokument_id}", fehler="Der Bericht ist noch geöffnet, darum hat die App "
                           "nichts entfernt. Schließ ihn (z. B. das PDF im Explorer) und versuch es noch einmal.")
        app.state.assistent_zuletzt.pop(dokument_id, None)  # wizard memory of this report
        for alt in [k for k in app.state.grafik_cache if k[0] == dokument_id]:
            del app.state.grafik_cache[alt]
        url = f"/kunden/{dok.kunden_id}"
        if offen:  # file names only (ids and dates), never a folder path with the customer's name
            return _weiter(url, fehler="Bericht entfernt. Diese Dateien waren noch geöffnet und liegen noch im "
                           f"Tresor: {', '.join(offen)}. Lösch sie von Hand. Lies den Bericht jetzt beim "
                           "richtigen Kunden ein.")
        kopie_text = (f"Die Kopie, die die App beim Hineinziehen in den Kundenordner ({e.labor_eingang}) gelegt "
                      f"hatte, ist auch weg. ") if kopie_dabei else ""
        return _weiter(url, meldung=f"Bericht entfernt. {kopie_text}Lies ihn jetzt beim richtigen Kunden ein.")

    def seitenbild(dokument_id: str, n: int) -> Path:
        ordner = v.dokument_ordner(pfade, dokument_id)
        try:
            seiten = seiten_laden(ordner / "seiten.json")
        except FileNotFoundError:
            raise HTTPException(404, "Seite nicht gefunden")
        if not 0 <= n < len(seiten):
            raise HTTPException(404, "Seite nicht gefunden")
        return ordner / seiten[n].bild

    @app.get("/dokumente/{dokument_id}/seite/{n}.png")
    def seite_png(dokument_id: str, n: int, conn=Depends(verbindung)):
        dokument_oder_404(conn, dokument_id)
        return FileResponse(seitenbild(dokument_id, n), media_type="image/png")

    @app.get("/dokumente/{dokument_id}/grafik/{n}.png")
    def grafik_png(dokument_id: str, n: int, conn=Depends(verbindung)):
        """Graphic n exactly as it goes to Claude (crop, covers white), for the preview before the release."""
        dokument_oder_404(conn, dokument_id)
        try:
            bild = v.grafik_bild(pfade, dokument_id, n)
        except (FileNotFoundError, ValueError):
            bild = None
        if bild is None:
            raise HTTPException(404, "Grafik nicht gefunden")
        puffer = io.BytesIO()
        bild.save(puffer, "PNG")
        return Response(puffer.getvalue(), media_type="image/png")

    @app.get("/dokumente/{dokument_id}/kopf.png")
    def kopf_png(dokument_id: str, conn=Depends(verbindung)):
        """Top of page 1 with frames on the customer's name and birth date, for "Falscher Kunde?"."""
        dok = dokument_oder_404(conn, dokument_id)
        abgleich = kunden_abgleich(dokument_id, db.kunde_laden(conn, dok.kunden_id))
        if not abgleich["hat_seiten"]:
            raise HTTPException(404, "Seite nicht gefunden")
        gruen = (56, 84, 83)
        with Image.open(seitenbild(dokument_id, 0)) as bild:
            bild = bild.convert("RGB")
            b, h = bild.size
            zeichner = ImageDraw.Draw(bild)
            schrift = _etikett_schrift(max(12, h // 90))
            for t in abgleich["seite1"]:
                r = t.bbox
                zeichner.rectangle((int(r[0] * b) - 3, int(r[1] * h) - 3, int(r[2] * b) + 3, int(r[3] * h) + 3),
                                   outline=gruen, width=3)
                breite = int(zeichner.textlength(t.art, font=schrift)) + 8
                hoch = getattr(schrift, "size", 12) + 6
                links, oben = int(r[0] * b) - 3, int(r[1] * h) - 3 - hoch
                if oben < 0:
                    oben = int(r[3] * h) + 4
                zeichner.rectangle((links, oben, links + breite, oben + hoch), fill=gruen)
                zeichner.text((links + 4, oben + 3), t.art, fill=(255, 255, 255), font=schrift)
            puffer = io.BytesIO()
            bild.crop((0, 0, b, min(h, int(abgleich["unten"] * h)))).save(puffer, "PNG")
        return Response(puffer.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/dokumente/{dokument_id}/ausschnitt.png")
    def ausschnitt(dokument_id: str, seite: int, y0: float, y1: float, x0: float = 0.0, x1: float = 1.0,
                   mark: str | None = None, wert: str | None = None, vorwert: str | None = None,
                   conn=Depends(verbindung)):
        dokument_oder_404(conn, dokument_id)
        if not (0 <= y0 < y1 <= 1 and 0 <= x0 < x1 <= 1):
            raise HTTPException(400, "Ungueltiger Ausschnitt")

        def rahmen_lesen(text: str | None, was: str) -> list[float] | None:
            if text is None:
                return None
            try:
                r = [float(t) for t in text.split(",")]
            except ValueError:
                r = []
            if len(r) != 4 or not (0 <= r[0] < r[2] <= 1 and 0 <= r[1] < r[3] <= 1):
                raise HTTPException(400, f"Ungueltige {was}")
            return r

        rahmen = rahmen_lesen(mark, "Markierung")
        wert_rahmen = rahmen_lesen(wert, "Wert-Markierung")
        vorwert_rahmen = rahmen_lesen(vorwert, "Vorwert-Markierung")
        with Image.open(seitenbild(dokument_id, seite)) as bild:
            bild = bild.convert("RGB")
            b, h = bild.size
            zeichner = ImageDraw.Draw(bild)
            schrift = _etikett_schrift(max(12, h // 90))

            def etikett(r: list[float], text: str, farbe: tuple[int, int, int]) -> None:
                zeichner.rectangle((int(r[0] * b) - 2, int(r[1] * h) - 2, int(r[2] * b) + 2, int(r[3] * h) + 2),
                                   outline=farbe, width=3)
                breite = int(zeichner.textlength(text, font=schrift)) + 8
                hoch = getattr(schrift, "size", 12) + 6
                links = int(r[0] * b) - 2
                oben = int(r[1] * h) - 2 - hoch
                if oben < 0:
                    oben = int(r[3] * h) + 3
                zeichner.rectangle((links, oben, links + breite, oben + hoch), fill=farbe)
                zeichner.text((links + 4, oben + 3), text, fill=(255, 255, 255), font=schrift)

            # frames are drawn on the full page before cropping
            if vorwert_rahmen:
                etikett(vorwert_rahmen, "Vorwert (frühere Messung)", (120, 120, 120))
            if wert_rahmen:
                etikett(wert_rahmen, "Wert", (209, 89, 59))
            if rahmen and rahmen != wert_rahmen:
                zeichner.rectangle(
                    (int(rahmen[0] * b) - 2, int(rahmen[1] * h) - 2, int(rahmen[2] * b) + 2, int(rahmen[3] * h) + 2),
                    outline=(209, 89, 59), width=3)
            oben = max(0, int((y0 - 0.008) * h))
            unten = min(h, int((y1 + 0.008) * h))
            puffer = io.BytesIO()
            bild.crop((int(x0 * b), oben, max(int(x1 * b), int(x0 * b) + 1), unten)).save(puffer, "PNG")
        return Response(puffer.getvalue(), media_type="image/png")

    def protokoll_ziel():
        e = app.state.einstellungen
        return None if e is None else (
            lambda k: (lambda o: None if o is None else o / e.protokolle)(kundenarchiv.kundenordner(e, k)))

    @app.get("/echtdaten", response_class=HTMLResponse)
    def echtdaten_ansicht(request: Request, conn=Depends(verbindung)):
        return seite(request, "echtdaten.html", ergebnisse=None,
                     staende=rueckweg_uebersicht(pfade, conn, protokoll_ziel()))

    @app.post("/echtdaten", response_class=HTMLResponse)
    def echtdaten(request: Request, conn=Depends(verbindung)):
        ergebnisse = berichte_einsetzen(pfade, conn, protokoll_ziel())
        return seite(request, "echtdaten.html", ergebnisse=ergebnisse,
                     staende=rueckweg_uebersicht(pfade, conn, protokoll_ziel()))

    @app.post("/echtdaten/einfuegen")
    def auswertung_einfuegen(kunden_id: str = Form(""), text: str = Form(""), conn=Depends(verbindung)):
        """Evaluation pasted from a Claude chat (fallback without a mounted folder) -> berichte folder of the chosen
        customer; refused if it holds the person's name or birth date."""
        kunde = kunde_oder_404(conn, kunden_id)
        try:
            ziel = auswertung_speichern(pfade, kunde, text)
        except ValueError as e:
            return _weiter("/echtdaten", fehler=str(e))
        return _weiter("/echtdaten", meldung=f"Gespeichert als {ziel.name} bei {kunde.kunden_id}. Mit „Jetzt einsetzen“ "
                                             f"machst du daraus die Word-Datei.")

    @app.post("/echtdaten/ablegen", response_class=HTMLResponse)
    def echtdaten_ablegen(request: Request, kunden_id: str = Form(""), datei: str = Form(""),
                          conn=Depends(verbindung)):
        """'Anlegen und Word hineinlegen': create the missing protocols folder, copy the Word from Fertig into it."""
        kunde = kunde_oder_404(conn, kunden_id)
        ziel = protokoll_ziel()
        ordner = ziel(kunde) if ziel is not None else None
        if ordner is None:
            fehler = ("Der Kundenordner ist nicht zugeordnet. Ordne ihn auf der Kundenseite zu. Warum: Sonst weiß die "
                      "App nicht, wohin das Word gehört, und sie rät nie.")
        else:
            try:
                kopie = in_protokolle_ablegen(pfade, kunde, ordner, datei)
            except ValueError as grund:
                fehler = str(grund)
            except OSError:
                fehler = f"Den Ordner {ordner.name} konnte die App nicht anlegen. Das Word liegt weiter in Fertig."
            else:  # redirect: a reload must not copy the file again (no folder names in this URL)
                return _weiter("/echtdaten", meldung=f"Der Ordner {ordner.name} ist angelegt und {kopie.name} "
                                                     f"liegt darin.")
        return seite(request, "echtdaten.html", ergebnisse=None, fehler=fehler,
                     staende=rueckweg_uebersicht(pfade, conn, protokoll_ziel()))

    @app.get("/dokumente/{dokument_id}/editor", response_class=HTMLResponse)
    def editor(request: Request, dokument_id: str, conn=Depends(verbindung)):
        hinweis = auffrischen(conn, dokument_id)
        dok = dokument_oder_404(conn, dokument_id)
        return seite(request, "editor.html", dok=dok, kunde=db.kunde_laden(conn, dok.kunden_id),
                     ablauf=ablauf_fuer(dok, "assistent"), **({"meldung": hinweis} if hinweis else {}))

    @app.get("/api/dokumente/{dokument_id}/seiten")
    def api_seiten(dokument_id: str, conn=Depends(verbindung)):
        dokument_oder_404(conn, dokument_id)
        try:
            seiten = seiten_laden(v.dokument_ordner(pfade, dokument_id) / "seiten.json")
        except FileNotFoundError:
            raise HTTPException(404, "Seiten nicht gefunden")
        return {
            "seiten": seiten_json(dokument_id, seiten),
            "vorlage": v.zustand_laden(pfade, dokument_id)["vorlage"],
        }

    @app.post("/api/dokumente/{dokument_id}/vorlage")
    async def api_vorlage(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dokument_oder_404(conn, dokument_id)
        try:
            daten = await request.json()
            status = v.vorlage_anwenden(pfade, conn, dokument_id, daten["vorlage"], bool(daten.get("speichern")))
        except (ValueError, KeyError, TypeError) as e:
            return JSONResponse({"fehler": str(e)}, status_code=400)
        return {"status": status, "weiter": f"/dokumente/{dokument_id}"}

    @app.post("/api/dokumente/{dokument_id}/bereich-vorschlag")
    async def api_bereich_vorschlag(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dokument_oder_404(conn, dokument_id)
        try:
            daten = await request.json()
            seiten = seiten_laden(v.dokument_ordner(pfade, dokument_id) / "seiten.json")
            r = rahmen_mod.Rahmen(**{k: daten["rahmen"][k] for k in
                                     ("seite_von", "y_von", "seite_bis", "y_bis", "x0", "x1")})
            kopf, fuss = float(daten.get("seitenkopf_bis", 0.0)), float(daten.get("seitenfuss_ab", 1.0))
            if str(daten["typ"]) == "ausschluss":
                a, hinweise = rahmen_mod.ausschluss_vorschlag(seiten, r, kopf, fuss)
                return {"ausschluss": asdict(a), "hinweise": hinweise}
            bereich, hinweise = rahmen_mod.vorschlag(seiten, r, str(daten["typ"]), kopf, fuss)
        except (ValueError, KeyError, TypeError) as e:
            return JSONResponse({"fehler": str(e) if isinstance(e, ValueError) else "Ungueltige Anfrage."},
                                status_code=400)
        except FileNotFoundError:
            raise HTTPException(404, "Seiten nicht gefunden")
        return {"bereich": asdict(bereich), "hinweise": hinweise}

    @app.post("/api/dokumente/{dokument_id}/ganzer-bericht")
    async def api_ganzer_bericht(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dokument_oder_404(conn, dokument_id)
        try:
            daten = await request.json()
            seiten = seiten_laden(v.dokument_ordner(pfade, dokument_id) / "seiten.json")
            bereich = rahmen_mod.ganzer_bericht(seiten, float(daten.get("seitenkopf_bis", 0.0)),
                                                float(daten.get("seitenfuss_ab", 1.0)))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            return JSONResponse({"fehler": str(e) if isinstance(e, ValueError) else "Ungueltige Anfrage."},
                                status_code=400)
        except FileNotFoundError:
            raise HTTPException(404, "Seiten nicht gefunden")
        return {"bereich": asdict(bereich)}

    # --- Anlern-Wizard -------------------------------------------------------------------------------------------

    def seiten_json(dokument_id: str, seiten) -> list[dict]:
        return [{"nr": s.nr, "bild": f"/dokumente/{dokument_id}/seite/{s.nr}.png",
                 "boxen": [{"x0": b.x0, "y0": b.y0, "x1": b.x1, "y1": b.y1, "text": b.text,
                            "datum": ist_datum(b.text)} for b in s.boxes]}
                for s in seiten]

    verbotene_werte = pdfweg.verbotene_werte
    app.state.verbotene_werte = verbotene_werte

    def wizard_seiten(dokument_id: str):
        try:
            return seiten_laden(v.dokument_ordner(pfade, dokument_id) / "seiten.json")
        except FileNotFoundError:
            raise HTTPException(404, "Seiten nicht gefunden")

    def wizard_fehler(text: str, schritt: int = 1) -> JSONResponse:
        return JSONResponse({"fehler": [{"schritt": schritt, "text": text}]}, status_code=400)

    def passende_vorlage(dokument_id: str) -> vorlage_mod.Vorlage | None:
        daten = v.zustand_laden(pfade, dokument_id)["vorlage"]
        return vorlage_mod.Vorlage.from_dict(daten) if daten else None

    MAX_LISTE = 2000  # pages, strips, tables: far beyond any report, keeps a broken request small

    async def wizard_einteilung(request: Request) -> dict:
        daten = await request.json()
        e = daten["einteilung"]

        def zahl(x) -> bool:
            return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)

        def optional(name: str, typ) -> bool:
            return e.get(name) is None or isinstance(e[name], typ)

        ok = isinstance(e, dict) and optional("kopf", dict) and optional("felder", dict) \
            and optional("streifen", list) and optional("tabellen", list) and optional("erkennungsmerkmal", list) \
            and optional("texte", list)
        if ok:
            kopf, felder = e.get("kopf") or {}, e.get("felder") or {}
            ok = (all(len(e.get(n) or []) <= MAX_LISTE for n in ("streifen", "tabellen", "texte", "erkennungsmerkmal"))
                  and all(t is None or (isinstance(t, dict) and (t.get("spalten_trenner") is None
                                                                 or zahl(t["spalten_trenner"])))
                          for t in e.get("texte") or [])
                  and all(t is None or not isinstance(t, dict) or t.get("typ") != "bild" or (
                      (t.get("nur_seite") is None or (isinstance(t["nur_seite"], int)
                                                      and not isinstance(t["nur_seite"], bool)))
                      and isinstance(t.get("abdeckungen") or [], list)
                      and all(isinstance(r, list) and len(r) <= 4 and all(zahl(x) for x in r)
                              for r in t.get("abdeckungen") or []))
                          for t in e.get("tabellen") or [])
                  and isinstance(kopf.get("folge_ohne_kopf") or [], list)
                  and all(isinstance(s, dict) and isinstance(s.get("etikett"), str) and isinstance(s.get("seite"), int)
                          and not isinstance(s.get("seite"), bool) and 0 <= s["seite"] < MAX_LISTE
                          and zahl(s.get("y_von")) and zahl(s.get("y_bis")) for s in e.get("streifen") or [])
                  and all(t is None or (isinstance(t, dict) and isinstance(t.get("grenzen") or [], list)
                                        and isinstance(t.get("rollen") or [], list)
                                        and all(zahl(g) for g in t.get("grenzen") or []))
                          for t in e.get("tabellen") or [])
                  and all(p is None or p == {} or (isinstance(p, dict) and zahl(p.get("x")) and zahl(p.get("y")))
                          for p in felder.values()))
        if not ok:
            raise TypeError("einteilung")
        return daten

    def wizard_vorlage(conn, dok: db.Dokument, einteilung: dict, anwenden: bool | None = None):
        """Layout -> (template, hints) or a 400 response. `anwenden` None: write nothing (check only); True/False:
        apply the template to this report and save it (True) or keep it one-off (False)."""
        if dok.status == "freigegeben":
            return wizard_fehler("Der Bericht ist schon an Claude uebergeben und kann nicht mehr geaendert werden.", 5)
        seiten = wizard_seiten(dok.dokument_id)
        kunde = db.kunde_laden(conn, dok.kunden_id)
        try:
            vorlage, hinweise = assistent.vorlage_aus_einteilung(seiten, einteilung, verbotene_werte(kunde),
                                                                 basis=passende_vorlage(dok.dokument_id))
            if anwenden is not None:
                v.vorlage_anwenden(pfade, conn, dok.dokument_id, vorlage.to_dict(), anwenden)
                tabelle_pruefseite.beim_anlernen_bestaetigen(pfade, conn, dok.dokument_id, seiten, einteilung)
        except assistent.EinteilungUngueltig as e:
            return JSONResponse({"fehler": e.fehler}, status_code=400)
        except ValueError as e:
            return wizard_fehler(str(e), 5)
        except (TypeError, KeyError, AttributeError):
            return wizard_fehler("Die Einteilung konnte nicht gelesen werden.")
        return vorlage, hinweise

    @app.get("/dokumente/{dokument_id}/anlernen", response_class=HTMLResponse)
    def anlernen(request: Request, dokument_id: str, schritt: int = 1, conn=Depends(verbindung)):
        hinweis = auffrischen(conn, dokument_id)
        dok = dokument_oder_404(conn, dokument_id)
        return seite(request, "wizard.html", dok=dok, kunde=db.kunde_laden(conn, dok.kunden_id),
                     schritt=min(max(schritt, 1), 5), ablauf=ablauf_fuer(dok, "assistent"),
                     **({"meldung": hinweis} if hinweis else {}))

    @app.get("/api/dokumente/{dokument_id}/assistent")
    def api_assistent(dokument_id: str, conn=Depends(verbindung)):
        dok = dokument_oder_404(conn, dokument_id)
        seiten = wizard_seiten(dokument_id)
        verboten = verbotene_werte(db.kunde_laden(conn, dok.kunden_id))
        vorlage = passende_vorlage(dokument_id)
        if vorlage is not None:
            einteilung = assistent.einteilung_aus_vorlage(vorlage, seiten, verboten)
            feinarbeit = assistent.hat_feinarbeit(vorlage)
        else:
            einteilung = vorschlag.einteilung_vorschlag(seiten, verboten)
            feinarbeit = False
            # No table template yet: take header, footer and date fields from the one redaction template that fits.
            schwaerz = sz.passende(sz.alle_laden(pfade.schwaerz_vorlagen), seiten)
            if len(schwaerz) == 1:
                einteilung = schwaerz_assistent.tabellen_einteilung_ergaenzen(einteilung, schwaerz[0], seiten, verboten)
        return {"seiten": seiten_json(dokument_id, seiten), "einteilung": einteilung, "feinarbeit": feinarbeit,
                "aus_vorlage": vorlage is not None, "freigegeben": dok.status == "freigegeben",
                "muster": kundenkreis.ist_muster(conn, dok.kunden_id)}

    @app.post("/api/dokumente/{dokument_id}/assistent/spalten")
    async def api_assistent_spalten(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dokument_oder_404(conn, dokument_id)
        seiten = wizard_seiten(dokument_id)
        try:
            daten = await wizard_einteilung(request)
            tabellen = vorschlag.spalten_vorschlag(seiten, daten["einteilung"])
        except (ValueError, KeyError, TypeError, AttributeError):
            return wizard_fehler("Die Einteilung konnte nicht gelesen werden.", 3)
        return {"tabellen": tabellen}

    @app.post("/api/dokumente/{dokument_id}/assistent/tabellen-vorschau")
    async def api_assistent_tabellen_vorschau(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dok = dokument_oder_404(conn, dokument_id)
        seiten = wizard_seiten(dokument_id)
        try:
            daten = await wizard_einteilung(request)
            tabellen = assistent.tabellen_vorschau(seiten, daten["einteilung"],
                                                   verbotene_werte(db.kunde_laden(conn, dok.kunden_id)),
                                                   basis=passende_vorlage(dokument_id), tabelle=parameter.laden(pfade))
        except assistent.EinteilungUngueltig as e:
            return JSONResponse({"fehler": e.fehler}, status_code=400)
        except (ValueError, KeyError, TypeError, AttributeError):
            return wizard_fehler("Die Einteilung konnte nicht gelesen werden.", 3)
        return {"tabellen": tabellen, "spalten": list(markdown.SPALTEN)}

    @app.post("/api/dokumente/{dokument_id}/assistent/pruefen")
    async def api_assistent_pruefen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dok = dokument_oder_404(conn, dokument_id)
        try:
            daten = await wizard_einteilung(request)
        except (ValueError, KeyError, TypeError):
            return wizard_fehler("Die Einteilung konnte nicht gelesen werden.")
        ergebnis = wizard_vorlage(conn, dok, daten["einteilung"])
        if isinstance(ergebnis, JSONResponse):
            return ergebnis
        vorlage, hinweise = ergebnis
        try:
            funde = v.funde_trocken(pfade, conn, dokument_id, vorlage)
        except (ValueError, KeyError, TypeError, AttributeError):
            return wizard_fehler("Die Einteilung konnte nicht geprueft werden.")
        app.state.assistent_zuletzt[dokument_id] = vorlage.to_dict()  # memory only, for the preview fragment
        e = daten["einteilung"]
        app.state.assistent_felder[dokument_id] = {"felder": e.get("felder"), "felder_geprueft": e.get("felder_geprueft")}
        return {"hinweise": hinweise, "funde": [fund_json(f) for f in funde]}

    def fund_json(f) -> dict:
        return {**f.to_dict(), "schluessel": f.schluessel, "gruppe": pruefpunkte.gruppe(f),
                "satz": pruefpunkt_text.satz(f), "knoepfe": pruefpunkt_text.knoepfe(f)}

    @app.get("/dokumente/{dokument_id}/anlernen/vorschau", response_class=HTMLResponse)
    def anlernen_vorschau(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dokument_oder_404(conn, dokument_id)
        roh = app.state.assistent_zuletzt.get(dokument_id)
        trocken = vorlage_mod.Vorlage.from_dict(roh) if roh else None
        return seite(request, "_vergleich.html", fragment=True, kontext="assistent",
                     **dokument_kontext(conn, dokument_id, trocken))

    @app.get("/dokumente/{dokument_id}/anlernen/grafik/{n}.png")
    def anlernen_grafik_png(dokument_id: str, n: int, conn=Depends(verbindung)):
        """Graphic n of the layout last checked in the wizard (not stored), as it would go to Claude."""
        dokument_oder_404(conn, dokument_id)
        roh = app.state.assistent_zuletzt.get(dokument_id)
        if not roh:
            raise HTTPException(404, "Grafik nicht gefunden")
        cache = app.state.grafik_cache
        schluessel = (dokument_id, hashlib.sha256(json.dumps(roh, sort_keys=True).encode()).hexdigest(), n)
        if schluessel in cache:
            return Response(cache[schluessel], media_type="image/png")
        seiten = wizard_seiten(dokument_id)
        zustand = v._zustand_berechnen(vorlage_mod.Vorlage.from_dict(roh), seiten, [])
        if not 1 <= n <= len(zustand["grafiken"]):
            raise HTTPException(404, "Grafik nicht gefunden")
        teil = {**zustand, "grafiken": [zustand["grafiken"][n - 1]]}
        try:
            (_a, _n, bild, _abd), = v._grafik_bilder(v.dokument_ordner(pfade, dokument_id), seiten, teil)
        except (FileNotFoundError, ValueError):
            raise HTTPException(404, "Grafik nicht gefunden")
        puffer = io.BytesIO()
        bild.save(puffer, "PNG")
        for alt in [k for k in cache if k[0] == dokument_id and k[1] != schluessel[1]]:
            del cache[alt]  # another layout of this report: the old images are stale
        cache[schluessel] = puffer.getvalue()
        return Response(cache[schluessel], media_type="image/png")

    ENTSCHEIDUNGEN = ("umbenennen", "kopie", "ersetzen")

    @app.post("/api/dokumente/{dokument_id}/assistent/speichern")
    async def api_assistent_speichern(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dok = dokument_oder_404(conn, dokument_id)
        try:
            daten = await wizard_einteilung(request)
        except (ValueError, KeyError, TypeError):
            return wizard_fehler("Die Einteilung konnte nicht gelesen werden.")
        einmalig = bool(daten.get("einmalig"))
        entscheidung = daten.get("entscheidung")
        if entscheidung is not None and entscheidung not in ENTSCHEIDUNGEN:
            return wizard_fehler("Die Auswahl zum Speichern ist unbekannt.", 5)
        muster = kundenkreis.ist_muster(conn, dok.kunden_id)
        if muster and einmalig:  # a sample report never goes to Claude: a template for it alone is useless
            return wizard_fehler("Das ist ein Musterbericht. Er geht nie an Claude, darum gibt es hier keine Vorlage "
                                 "nur für diesen Bericht. Speichere die Vorlage für das Labor.", 5)
        weiter = {"weiter": f"/labore/anlernen/{dokument_id}" if muster else f"/dokumente/{dokument_id}"}

        def vergessen() -> None:  # the report page shows the stored state again, not the last wizard check
            app.state.assistent_zuletzt.pop(dokument_id, None)
            app.state.assistent_felder.pop(dokument_id, None)
            for alt in [k for k in app.state.grafik_cache if k[0] == dokument_id]:
                del app.state.grafik_cache[alt]

        if einmalig:
            ergebnis = wizard_vorlage(conn, dok, daten["einteilung"], anwenden=False)
            if not isinstance(ergebnis, JSONResponse):
                vergessen()
            return ergebnis if isinstance(ergebnis, JSONResponse) else weiter
        ergebnis = wizard_vorlage(conn, dok, daten["einteilung"])
        if isinstance(ergebnis, JSONResponse):
            return ergebnis
        vorlage, _ = ergebnis
        try:
            offen = [f for f in v.funde_trocken(pfade, conn, dokument_id, vorlage)
                     if f.status == "offen" and pruefpunkte.gruppe(f) == pruefpunkte.GRUPPE_VORLAGE]
        except (ValueError, KeyError, TypeError, AttributeError):
            return wizard_fehler("Die Einteilung konnte nicht geprueft werden.", 5)
        if offen:
            return wizard_fehler(f"Es gibt noch {len(offen)} offene Punkte, die bei jedem Bericht dieses Labors "
                                 f"wiederkommen. Kläre sie oder bestätige sie als passend, bevor du die Vorlage "
                                 f"speicherst.", 5)
        basis = passende_vorlage(dokument_id)
        basis_name = basis.name if basis is not None and not basis.einmalig else None
        fall = vorlagen_verwaltung.speichern_pruefen(pfade, "tabelle", vorlage.name, basis_name)
        richtig = {"umbenennen_oder_kopie": ("umbenennen", "kopie"), "ersetzen_oder_anderer_name": ("ersetzen",)}
        if fall in richtig and entscheidung not in richtig[fall]:
            return JSONResponse({"rueckfrage": fall, "name": vorlage.name, "basis": basis_name}, status_code=409)
        try:
            if entscheidung == "umbenennen" and fall == "umbenennen_oder_kopie":
                vorlagen_verwaltung.umbenennen(pfade, conn, "tabelle", basis_name, vorlage.name)
            elif entscheidung == "ersetzen" and fall == "ersetzen_oder_anderer_name":
                vorlagen_verwaltung.ersetzen(pfade, "tabelle", vorlage.to_dict())  # the old one goes to the trash
            v.vorlage_anwenden(pfade, conn, dokument_id, vorlage.to_dict(), True)
            tabelle_pruefseite.beim_anlernen_bestaetigen(pfade, conn, dokument_id, wizard_seiten(dokument_id),
                                                         daten["einteilung"])
        except ValueError as e:  # includes VerwaltungsFehler
            return wizard_fehler(str(e), 5)
        vergessen()
        return weiter

    @app.post("/api/dokumente/{dokument_id}/assistent/feld-pruefen")
    async def api_assistent_feld_pruefen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Step 4: check a tapped date at once (no date, birth date of another person, sample date = birth date).
        The customer's birth date and name come back only for the deviation window, to this local page."""
        dok = dokument_oder_404(conn, dokument_id)
        seiten = wizard_seiten(dokument_id)
        kunde = db.kunde_laden(conn, dok.kunden_id)
        try:
            daten = await request.json()
            punkt = daten["punkt"]
            if not (isinstance(punkt, dict) and isinstance(punkt.get("seite"), int)
                    and all(isinstance(punkt.get(k), (int, float)) and not isinstance(punkt.get(k), bool)
                            and math.isfinite(punkt[k]) for k in ("x", "y"))):
                raise TypeError("punkt")
            ergebnis = assistent.feld_pruefen(seiten, daten["rolle"], punkt, kunde.geburtsdatum)
        except (ValueError, KeyError, TypeError):
            return wizard_fehler("Die angetippte Stelle konnte nicht geprüft werden.", 4)
        ergebnis["kunden_id"] = kunde.kunden_id
        if any(p["art"] == "geburtsdatum_abweichend" for p in ergebnis["pruefungen"]):
            ergebnis["kunde"] = {"geburtsdatum": f"{kunde.geburtsdatum:%d.%m.%Y}",
                                 "name": f"{kunde.vorname} {kunde.nachname}".strip()}
        return ergebnis

    # --- Einstellungen, Beenden ----------------------------------------------------------------------------------

    einrichtung.routen_ordner(app, ordner_waehler)

    def einstellungen_formular(request: Request, werte: dict[str, str], fehler: list[str] | None = None,
                               neu_starten: bool = False) -> HTMLResponse:
        return seite(request, "einrichtung.html", modus="einstellungen", aktion="/einstellungen", werte=werte,
                     fehler_liste=fehler or [], neu_starten=neu_starten, namen_felder=einrichtung.NAMEN_FELDER)

    @app.post("/beenden", response_class=HTMLResponse)
    def app_beenden(request: Request):
        if beenden is not None:
            beenden()
        return HTMLResponse("<!doctype html><html lang=\"de\"><meta charset=\"utf-8\"><title>Beendet</title>"
                            "<p>Die Labor-App wurde beendet. Du kannst dieses Fenster schließen.</p></html>")

    @app.get("/einstellungen", response_class=HTMLResponse)
    def einstellungen_ansicht(request: Request):
        if app.state.einstellungen is None:
            return _weiter("/", fehler="Es gibt keine Einstellungsdatei (Entwicklungsmodus).")
        return einstellungen_formular(request, einrichtung.werte_aus(app.state.einstellungen))

    @app.post("/einstellungen", response_class=HTMLResponse)
    def einstellungen_speichern(request: Request, kundenarchiv: str = Form(""), labordaten: str = Form(""),
                                muster: str = Form(""), labor_eingang: str = Form(""), protokolle: str = Form(""),
                                verknuepfung: str = Form(""), autostart: str = Form(""),
                                desktop: str = Form("")):
        vorher = app.state.einstellungen
        if vorher is None:
            return _weiter("/", fehler="Es gibt keine Einstellungsdatei (Entwicklungsmodus).")
        werte = {"kundenarchiv": kundenarchiv, "labordaten": labordaten, "muster": muster,
                 "labor_eingang": labor_eingang, "protokolle": protokolle, "verknuepfung": verknuepfung,
                 "autostart": autostart, "desktop": desktop}
        # the labor data folder stays where it is: moving it would leave the database behind
        e, fehler = einrichtung.pruefen(werte, vorher, labordaten_fest=True)
        if e is not None:
            fehler = einrichtung.anlegen_und_speichern(e, einstellungs_datei())
        if fehler or e is None:
            werte["labordaten"] = str(vorher.labordaten)
            return einstellungen_formular(request, werte, fehler)
        app.state.einstellungen = e
        if neustart is not None:
            neustart()
        return einstellungen_formular(request, einrichtung.werte_aus(e), neu_starten=True)

    # --- Sicherung -----------------------------------------------------------------------------------------------

    def sicherung_seite(request: Request, **extra) -> HTMLResponse:
        e = app.state.einstellungen
        return seite(request, "sicherung.html", aktiv=e is not None, ziel=e.sicherung_ziel if e else None,
                     zuletzt=e.sicherung_zuletzt if e else None, **extra)

    @app.get("/sicherung", response_class=HTMLResponse)
    def sicherung_ansicht(request: Request):
        return sicherung_seite(request)

    @app.post("/sicherung/ziel")
    def sicherung_ziel_waehlen():
        e = app.state.einstellungen
        if e is None:
            return _weiter("/sicherung", fehler="Es gibt keine Einstellungsdatei (Entwicklungsmodus).")
        gewaehlt = ordner_waehler("Ordner für die Sicherung wählen", e.sicherung_ziel)
        if gewaehlt is None:
            return _weiter("/sicherung")
        if ist_cloud(gewaehlt):
            return _weiter("/sicherung", fehler=f"{gewaehlt} liegt in einem Cloud-Ordner. Die Sicherung enthält "
                                                f"Namen und Geburtsdaten und muss auf ein lokales Laufwerk, "
                                                f"am besten einen USB-Stick oder eine externe Festplatte.")
        e.sicherung_ziel = gewaehlt
        einstellungen_schreiben(e, einstellungs_datei())
        return _weiter("/sicherung", meldung="Sicherungsziel gespeichert.")

    @app.post("/sicherung/jetzt")
    def sicherung_jetzt():
        e = app.state.einstellungen
        if e is None or e.sicherung_ziel is None:
            return _weiter("/sicherung", fehler="Wähle zuerst einen Ordner für die Sicherung.")
        jetzt = datetime.now()
        try:
            ziel = sicherung.sichern(pfade, e.sicherung_ziel, jetzt)
        except (ValueError, sicherung.SicherungDefekt, OSError) as fehler:
            return _weiter("/sicherung", fehler=f"Die Sicherung ist fehlgeschlagen: {fehler}")
        e.sicherung_zuletzt = jetzt.isoformat(timespec="seconds")
        einstellungen_schreiben(e, einstellungs_datei())
        return _weiter("/sicherung", meldung=f"Gesichert: {ziel}")

    @app.post("/sicherung/wiederherstellen")
    def sicherung_wiederherstellen():
        gewaehlt = datei_waehler("Sicherung wählen", "*.zip")
        if gewaehlt is None:
            return _weiter("/sicherung")
        try:
            auto = sicherung.wiederherstellen(pfade, gewaehlt, datetime.now())
        except (sicherung.SicherungDefekt, OSError) as fehler:
            return _weiter("/sicherung", fehler=f"Nichts wurde verändert. {fehler}")
        return _weiter("/sicherung", meldung=f"Wiederhergestellt. Den vorherigen Stand hat die App vorher "
                                             f"gesichert: {auto}")

    pdfweg_web.routen(app, pdfweg_web.Hilfen(pfade=pfade, verbindung=verbindung, seite=seite, ablauf=ablauf_fuer,
                                             dokument_oder_404=dokument_oder_404, verbotene_werte=verbotene_werte,
                                             wizard_seiten=wizard_seiten, seiten_json=seiten_json))
    app.include_router(vorlagen_web.router)
    app.include_router(einheiten_web.router)
    app.include_router(archiv_web.router)
    app.include_router(muster_web.router)
    hilfe_web.routen_hilfe(app, vorlagen)
    return app
