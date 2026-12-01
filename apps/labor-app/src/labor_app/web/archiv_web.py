"""Routes for customer folders that already exist in the customer archive: the five-step setup assistant,
hiding a folder ("Ist kein Kunde") and creating single missing folders after a click.

State of the assistant lives only in (hidden) form fields; nothing is written before "Einrichten" in step 5.
Folder names are plain names of real people: URLs carry only `archiv.token(name)`, never the name.
Helpers come from `app.state` (set in `create_app`): `pfade`, `einstellungen`, `seite`, `verknuepfung_schreiber`."""
from __future__ import annotations

from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from labor_app import archiv, db, kunden

router = APIRouter()

SCHRITTE = 5
TITEL = {1: "Name", 2: "Geburtsdatum und Geschlecht", 3: "Kürzel", 4: "Ordner prüfen", 5: "Zusammenfassung"}
GESCHLECHT_TEXT = {"w": "weiblich", "m": "männlich", "d": "divers"}
FELDER = ("vorname", "nachname", "geburtsdatum", "geschlecht", "buchstaben", "ordner_anlegen")

# One mandatory window per step: (what you do, why)
HINWEISE = {
    1: ("Prüfe Vorname und Nachname. Die App hat sie aus dem Ordnernamen geraten. Stehen sie verkehrt herum, "
        "klickst du „Vertauschen“.",
        "Mit dem Namen sucht die App vor jeder Übergabe an Claude den ganzen Text ab. Ein falsch geschriebener Name "
        "wird nicht gefunden und könnte bei Claude landen."),
    2: ("Trag das Geburtsdatum ein und wähle das Geschlecht.",
        "Das Geburtsdatum vergleicht die App mit jedem Bericht, damit kein Bericht beim falschen Kunden landet. "
        "Es geht nie an Claude. Das Geschlecht braucht Claude für die passenden Referenzwerte."),
    3: ("Prüfe die drei Buchstaben des Kürzels. Du kannst sie ändern. Jahr und Monat setzt die App selbst davor.",
        "Claude sieht nur das Kürzel, nie den Namen. Darum darf es kein Teil des Namens sein. Gibt es das Kürzel "
        "schon, hängt die App eine Zahl an. Die fertige ID siehst du hier, bevor etwas gespeichert wird."),
    4: ("Die App vergleicht den Kundenordner mit deinem Muster-Ordner. Fehlen Ordner, entscheidest du, ob die App "
        "sie leer anlegt.",
        "Im Eingang sucht die App neue Berichte, in den Protokollen legt sie das Word ab. Die App legt nur leere "
        "Ordner an. Was schon im Kundenordner liegt, bleibt unverändert."),
    5: ("Prüfe alles noch einmal. Erst mit „Einrichten“ legt die App den Kunden an.",
        "Bis hierhin hat die App nichts gespeichert. Brichst du ab oder gehst zurück, bleibt alles, wie es war."),
}


def verbindung(request: Request):
    conn = db.verbinden(request.app.state.pfade.db)
    try:
        yield conn
    finally:
        conn.close()


def _weg(request: Request, nach_post: bool = False) -> HTMLResponse:
    """Unknown, expired or meanwhile taken folder: a 404 page, nothing is created."""
    antwort = request.app.state.seite(request, "archiv_einrichten.html", weg=True, nach_post=nach_post)
    antwort.status_code = 404
    return antwort


def _datum(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _fehler(e, d: dict, ordner: archiv.ArchivOrdner, schritt: int) -> str | None:
    """German reason why step `schritt` is not complete, or None."""
    if schritt == 1:
        if not d["vorname"] or not d["nachname"]:
            return "Vorname und Nachname sind Pflicht."
    elif schritt == 2:
        geb = _datum(d["geburtsdatum"])
        if geb is None:
            return "Bitte gib ein gültiges Geburtsdatum ein."
        if geb > date.today():
            return "Das Geburtsdatum liegt in der Zukunft."
        if d["geschlecht"] not in GESCHLECHT_TEXT:
            return "Wähle das Geschlecht."
    elif schritt == 3:
        return db.kuerzel_fehler(d["vorname"], d["nachname"], d["buchstaben"])
    elif schritt == 4:
        if archiv.fehlende_ordner(e, ordner.name) and d["ordner_anlegen"] not in ("ja", "nein"):
            return "Wähle „Fehlende Ordner anlegen“ oder „Nicht anlegen“."
    return None


def _erster_fehler(e, d, ordner, bis: int) -> tuple[int, str] | None:
    for s in range(1, bis + 1):
        f = _fehler(e, d, ordner, s)
        if f:
            return s, f
    return None


def _schritt_seite(request: Request, conn, ordner: archiv.ArchivOrdner, d: dict, schritt: int,
                   fehler: str | None = None) -> HTMLResponse:
    e = request.app.state.einstellungen
    heute = date.today()
    if schritt >= 3 and not d["buchstaben"]:
        d["buchstaben"] = db.initialen(d["vorname"], d["nachname"])
    d["buchstaben"] = d["buchstaben"].upper()
    vorschau = None
    if d["vorname"] and d["nachname"] and db.kuerzel_fehler(d["vorname"], d["nachname"], d["buchstaben"]) is None:
        vorschau = db.neue_kunden_id(conn, d["vorname"], d["nachname"], heute, buchstaben=d["buchstaben"])
    fehlende = archiv.fehlende_ordner(e, ordner.name) if schritt >= 4 else []
    if schritt >= 4 and not fehlende:
        d["ordner_anlegen"] = ""
    warnungen = []
    if schritt == 5:
        kordner = e.kundenarchiv / ordner.name
        for name in (e.labor_eingang, e.protokolle):
            kommt = d["ordner_anlegen"] == "ja" and name in fehlende
            if not (kordner / name).is_dir() and not kommt:
                warnungen.append(f"Der Ordner {name} fehlt. Ohne ihn findet die App dort keine Berichte oder legt "
                                 f"kein Word ab. Du kannst ihn später auf der Kundenseite anlegen.")
    geb = _datum(d["geburtsdatum"])
    return request.app.state.seite(
        request, "archiv_einrichten.html", ordner=ordner, d=d, schritt=schritt, schritte=SCHRITTE,
        titel=TITEL[schritt], hinweis=HINWEISE[schritt], fehler=fehler, fehlende=fehlende, vorschau=vorschau,
        monat=f"{heute:%Y-%m}-", warnungen=warnungen, geburtsdatum_text=geb.strftime("%d.%m.%Y") if geb else "",
        geschlecht_text=GESCHLECHT_TEXT.get(d["geschlecht"], ""))


@router.get("/archiv/einrichten/{token}", response_class=HTMLResponse)
def einrichten_start(request: Request, token: str, conn=Depends(verbindung)):
    e = request.app.state.einstellungen
    ordner = archiv.finden(e, conn, token, auch_ausgeblendet=True) if e is not None else None
    if ordner is None:
        return _weg(request)
    d = dict.fromkeys(FELDER, "")
    d.update(vorname=ordner.vorname, nachname=ordner.nachname)
    return _schritt_seite(request, conn, ordner, d, 1)


@router.post("/archiv/einrichten/{token}", response_class=HTMLResponse)
def einrichten_schritt(request: Request, token: str, schritt: str = Form("1"), aktion: str = Form("weiter"),
                       vorname: str = Form(""), nachname: str = Form(""), geburtsdatum: str = Form(""),
                       geschlecht: str = Form(""), buchstaben: str = Form(""), ordner_anlegen: str = Form(""),
                       conn=Depends(verbindung)):
    e = request.app.state.einstellungen
    ordner = archiv.finden(e, conn, token, auch_ausgeblendet=True) if e is not None else None
    if ordner is None:
        return _weg(request, nach_post=True)
    try:
        n = min(max(int(schritt), 1), SCHRITTE)
    except ValueError:
        n = 1
    d = {"vorname": vorname.strip(), "nachname": nachname.strip(), "geburtsdatum": geburtsdatum.strip(),
         "geschlecht": geschlecht.strip(), "buchstaben": buchstaben.strip().upper(),
         "ordner_anlegen": ordner_anlegen.strip()}
    if aktion == "zurueck":
        return _schritt_seite(request, conn, ordner, d, max(n - 1, 1))
    if aktion == "einrichten":
        if n != SCHRITTE:
            return _schritt_seite(request, conn, ordner, d, n)
        offen = _erster_fehler(e, d, ordner, SCHRITTE - 1)
        if offen:
            return _schritt_seite(request, conn, ordner, d, offen[0], offen[1])
        return _einrichten(request, conn, ordner, d)
    offen = _erster_fehler(e, d, ordner, n)
    if offen:
        return _schritt_seite(request, conn, ordner, d, offen[0], offen[1])
    return _schritt_seite(request, conn, ordner, d, min(n + 1, SCHRITTE))


def _einrichten(request: Request, conn, ordner: archiv.ArchivOrdner, d: dict) -> HTMLResponse:
    app = request.app
    e, pfade = app.state.einstellungen, app.state.pfade
    try:
        kunde, warnungen = kunden.kunde_einrichten(
            pfade, conn, e, ordner.token, d["vorname"], d["nachname"], date.fromisoformat(d["geburtsdatum"]),
            d["geschlecht"], d["buchstaben"], d["ordner_anlegen"] == "ja", app.state.verknuepfung_schreiber)
    except ValueError as fehler:
        if "gibt es nicht mehr" in str(fehler):
            return _weg(request, nach_post=True)
        return _schritt_seite(request, conn, ordner, d, SCHRITTE, str(fehler))
    except OSError:
        return _schritt_seite(request, conn, ordner, d, SCHRITTE,
                              "Der Kunde konnte nicht eingerichtet werden, weil ein Ordner nicht erstellt werden "
                              "konnte. Es wurde kein Kunde angelegt. Prüfe, ob der Speicherort der App beschreibbar "
                              "ist, und versuche es erneut.")
    return app.state.seite(request, "archiv_einrichten.html", fertig=True, kunde=kunde, warnungen=warnungen)


def _zur_liste(meldung: str | None = None, fehler: str | None = None) -> RedirectResponse:
    url = "/"
    if meldung:
        url += f"?meldung={quote(meldung)}"
    elif fehler:
        url += f"?fehler={quote(fehler)}"
    return RedirectResponse(url, status_code=303)


@router.post("/archiv/ausblenden/{token}")
def ausblenden(request: Request, token: str, conn=Depends(verbindung)):
    e = request.app.state.einstellungen
    ordner = archiv.finden(e, conn, token) if e is not None else None
    if ordner is None:
        return _weg(request, nach_post=True)
    db.ausgeblendet_merken(conn, ordner.name)
    return _zur_liste(meldung="Der Ordner ist ausgeblendet. Du findest ihn unten unter „Ausgeblendet“.")


@router.post("/archiv/einblenden/{token}")
def einblenden(request: Request, token: str, conn=Depends(verbindung)):
    e = request.app.state.einstellungen
    ordner = next((o for o in archiv.ausgeblendet_liste(e, conn) if o.token == token), None) \
        if e is not None else None
    if ordner is None:
        return _weg(request, nach_post=True)
    db.ausgeblendet_entfernen(conn, ordner.name)
    return _zur_liste(meldung="Der Ordner ist wieder in der Liste „Im Kundenarchiv, noch nicht eingerichtet“.")


@router.post("/kunden/{kid}/fehlende-ordner")
def fehlenden_ordner_anlegen(request: Request, kid: str, ordner: str = Form(""), conn=Depends(verbindung)):
    """Create one missing folder (lab inbox or protocols) in the assigned customer folder, empty, after a click."""
    kunde = db.kunde_laden(conn, kid) if db.ID_REGEX.fullmatch(kid) else None
    if kunde is None:
        raise HTTPException(404, "Kunde nicht gefunden")
    e = request.app.state.einstellungen
    url = f"/kunden/{kid}"

    def weiter(meldung: str | None = None, fehler: str | None = None) -> RedirectResponse:
        # never put the customer folder name into the URL; the inbox/protocols names come from the settings
        return RedirectResponse(url + (f"?meldung={quote(meldung)}" if meldung else f"?fehler={quote(fehler)}"),
                                status_code=303)

    if e is None or kunde.kundenordner is None:
        return weiter(fehler="Dieser Kunde hat noch keinen Kundenordner.")
    if ordner not in archiv.benoetigte_fehlen(e, kunde):
        return weiter(fehler="Dieser Ordner fehlt nicht (mehr). Es wurde nichts angelegt.")
    kordner = e.kundenarchiv / kunde.kundenordner
    if not kordner.is_dir():
        return weiter(fehler="Den Kundenordner gibt es nicht (mehr). Prüfe die Zuordnung. Es wurde nichts angelegt.")
    if ordner in archiv.fehlende_ordner(e, kunde.kundenordner):
        ok = not archiv.ordner_anlegen(e, kunde.kundenordner, [ordner])
    else:  # not in the template folder: create just this one empty folder
        try:
            (kordner / ordner).mkdir(exist_ok=False)
            ok = True
        except OSError:
            ok = False
    if not ok:
        return weiter(fehler=f"Den Ordner {ordner} konnte die App nicht anlegen. Lege ihn bitte selbst an.")
    return weiter(meldung=f"Der Ordner {ordner} ist angelegt.")
