"""Routes of the PDF path (redaction wizard, check page, release). Wired into the app by `routen(app, hilfen)`.

All state lives in `pipeline.pdfweg`; this module only translates HTTP <-> those functions. Errors become 400 with a
list of messages the pages show as they are (no technical text, never a patient value); a blocked release is 409
with the message and the whole state.
"""
from __future__ import annotations

import inspect
import math
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Callable
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from labor_app import berichtsstand, db, kundenkreis, vorlagen_verwaltung
from labor_app.config import Pfade
from labor_app.pipeline import kundenabgleich
from labor_app.pipeline import pdfweg, risiko
from labor_app.pipeline import schwaerz_assistent as sa
from labor_app.pipeline import schwaerzung as sz
from labor_app.pipeline import verarbeiten as v
from labor_app.pipeline import vorlage as vorlage_mod
from labor_app.pipeline.assistent import EinteilungUngueltig

PDF_STATUS_TEXT = {
    "vorlage_fehlt": "Noch nicht vorbereitet",
    "vorlage_mehrdeutig": "Mehrere Schwärz-Vorlagen passen",
    "pruefen": "Bitte prüfen",
    "bereit": "Bereit zur Freigabe",
    "freigegeben": "An Claude übergeben",
}
FEHLER_PDF = (ValueError, v.FreigabeGesperrt, FileNotFoundError)
ENTSCHEIDUNGEN = ("umbenennen", "kopie", "ersetzen")
FUND_SCHLUESSEL = ("schluessel", "art", "meldung", "seite", "bbox", "hart", "status", "ausnahme_moeglich",
                  "flaeche", "rolle", "regel", "kasten", "stufe", "titel", "was_passiert", "warum", "aktion",
                  "aktionen_weitere", "herkunft", "gewicht")


@dataclass
class Hilfen:
    """What the routes need from the app (defined in `create_app`)."""
    pfade: Pfade
    verbindung: Callable
    seite: Callable
    dokument_oder_404: Callable
    verbotene_werte: Callable
    wizard_seiten: Callable
    seiten_json: Callable
    ablauf: Callable  # flow rail of one report: (dok, ort) -> dict


def fehler_antwort(*texte: str) -> JSONResponse:
    return JSONResponse({"fehler": [{"text": t} for t in texte]}, status_code=400)


def _freigegeben_am(z: dict) -> str | None:
    """Day of the release as "TT.MM.JJJJ" (from the frozen risk value), None before it or when unreadable."""
    wert = z["risiko"] if z["status"] == "freigegeben" else None
    eingefroren = wert.get("eingefroren") if isinstance(wert, dict) else None
    if not isinstance(eingefroren, str):
        return None
    try:
        return datetime.fromisoformat(eingefroren).strftime("%d.%m.%Y")
    except ValueError:
        return None


def pdf_zustand(pfade: Pfade, dokument_id: str) -> dict:
    """`PdfZustand` of the contract: what the check page shows. `muster`: a sample report (never released, no boxes
    for this report only); `kunden_id` for the way back to the customer."""
    z = pdfweg.zustand(pfade, dokument_id)
    vorlage = z["vorlage"]
    kurz = (z["bilder_hash"] or "")[:8]
    flaechen = pdfweg.flaechen(pfade, dokument_id)
    conn = db.verbinden(pfade.db)
    try:
        dok = db.dokument_laden(conn, dokument_id)
        muster = kundenkreis.ist_muster_dokument(conn, dokument_id)
    finally:
        conn.close()
    return {
        "status": z["status"],
        "seiten": [{"nr": n, "bild": f"/dokumente/{dokument_id}/geschwaerzt/{n + 1}.png?h={kurz}",
                    "original": f"/dokumente/{dokument_id}/seite/{n}.png", "angesehen": n in z["angesehen"],
                    "flaechen": flaechen[n]}
                   for n in range(z["seiten"])],
        "funde": [{k: f.get(k) for k in FUND_SCHLUESSEL} for f in z["funde"]],
        "extra": z["extra"],
        "geaendert": bool(z["extra"]),
        "vorlage": vorlage["name"] if vorlage else None,
        "ausgabe": z["ausgabe"],
        "risiko": risiko_antwort(z["risiko"]),
        "kunden_id": dok.kunden_id if dok is not None else None,
        "freigegeben_am": _freigegeben_am(z),
        "muster": muster,
    }


def risiko_antwort(wert: dict | None) -> dict:
    """Risk value for the pages: stage, sum, items (kind, title, weight, page, key, place) and, after the release,
    when it was frozen. Old states without a value show "kein"."""
    wert = wert or risiko.leer()
    posten = [{k: p.get(k) for k in ("art", "titel", "gewicht", "seite", "schluessel", "wo")}
              for p in wert["posten"]]
    return {"stufe": wert["stufe"], "summe": wert["summe"], "posten": posten,
            "eingefroren": wert.get("eingefroren")}


async def _json(request: Request) -> dict:
    try:
        daten = await request.json()
    except ValueError:
        raise ValueError("Die Anfrage konnte nicht gelesen werden.") from None
    if not isinstance(daten, dict):
        raise ValueError("Die Anfrage konnte nicht gelesen werden.")
    return daten


def routen(app: FastAPI, h: Hilfen) -> None:
    pfade, verbindung = h.pfade, h.verbindung

    def seiten_und_verboten(conn, dok: db.Dokument):
        return h.wizard_seiten(dok.dokument_id), h.verbotene_werte(db.kunde_laden(conn, dok.kunden_id))

    def schwaerz_vorlage_fuer(seiten) -> sz.SchwaerzVorlage | None:
        passend = sz.passende(sz.alle_laden(pfade.schwaerz_vorlagen), seiten)
        return passend[0] if len(passend) == 1 else None

    def ohne_vorlage(dokument_id: str) -> bool:
        """Mode "Ohne Vorlage" of the wizard comes from the report's state only (set by the report or check page)."""
        try:
            return pdfweg.zustand(pfade, dokument_id).get("ohne_vorlage") is True
        except FEHLER_PDF:
            return False

    @app.get("/dokumente/{dokument_id}/schwaerzen", response_class=HTMLResponse)
    def schwaerzen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dok = h.dokument_oder_404(conn, dokument_id)
        kunde = db.kunde_laden(conn, dok.kunden_id)
        ohne = ohne_vorlage(dokument_id)
        stand = berichtsstand.stand(pfade, dok)
        labor = None
        if not ohne:
            try:
                basis = schwaerz_vorlage_fuer(h.wizard_seiten(dokument_id))
            except FEHLER_PDF:
                basis = None
            labor = (basis.labor.strip() or None) if basis is not None else None
        ablauf = berichtsstand.ablauf(stand, "assistent_ohne" if ohne else "assistent", ohne_vorlage=ohne,
                                      labor=labor, kuerzel=dok.kunden_id or "", probendatum=stand.probendatum)
        return h.seite(request, "schwaerz.html", dok=dok, kunde=kunde, modus="ohne" if ohne else "vorlage",
                       ablauf=ablauf)

    def einzel_einteilung(dokument_id: str, seiten, verboten) -> dict:
        """Mode "Ohne Vorlage": the report's own values as a wizard layout. Lines per page from `kopf_seiten` /
        `fuss_seiten` (pages without a value: the suggestion), every box of this report (`extra`) - all of them,
        because `pdfweg.einzel_einlernen` replaces the report boxes with what the wizard sends back -, released spots
        and the tapped points (`felder_punkte`)."""
        z = pdfweg.zustand(pfade, dokument_id)
        daten = v.zustand_laden(pfade, dokument_id)["vorlage"]
        tabelle = vorlage_mod.Vorlage.from_dict(daten) if daten else None
        e = sa.einteilung_vorschlag(seiten, verboten, tabelle)
        def aussen(wert: float, auf: bool) -> float:
            """Rounded outwards to the wizard's precision: the server's rounding then changes nothing, a box or a
            header / footer never comes back smaller."""
            stellen = 10 ** sa.RUNDEN
            w = (math.ceil(wert * stellen - 1e-9) if auf else math.floor(wert * stellen + 1e-9)) / stellen
            return min(1.0, max(0.0, w))

        hier = pdfweg._rand_hier(z)
        for art in ("kopf", "fuss"):  # header: bottom rounded down the page, footer: top rounded up the page
            e[f"{art}_seiten"] = [aussen(hier[n][art], art == "kopf") if n in hier and hier[n][art] is not None else w
                                  for n, w in enumerate(e[f"{art}_seiten"])]

        def als_dict(k: dict) -> dict:
            seite = k.get("nur_seite")
            return {"seite": seite, "x0": aussen(k["x0"], False), "y0": aussen(k["y0"], False),
                    "x1": aussen(k["x1"], True), "y1": aussen(k["y1"], True),
                    "seiten": "erste" if seite == 0 else "folge", "nur_hier": True}

        kaesten = []
        for k in z["extra"]:
            if isinstance(k.get("nur_seite"), int):
                kaesten.append(als_dict(k))
                continue
            # an older report box without a page applies by its page rule: one box "nur hier" per page it covers,
            # so it is not lost when `einzel_einlernen` replaces the report boxes with the wizard's
            try:
                regel = sz._kasten_aus_dict(k, "Kasten")[0]
            except (ValueError, KeyError, TypeError):
                continue
            kaesten += [als_dict({**k, "nur_seite": n}) for n in range(len(seiten)) if regel.gilt_fuer(n, len(seiten))]
        e["kaesten"] = kaesten
        frei = sz.SchwaerzVorlage.from_dict(z["vorlage"]).freigaben if z["vorlage"] else []
        e["freigaben"] = [{x: y for x, y in als_dict(asdict(k)).items() if x != "nur_hier"}
                          for k in frei if isinstance(k.nur_seite, int)]
        felder = dict(e.get("felder") or {})
        for rolle, punkt in (z.get("felder_punkte") or {}).items():
            if isinstance(punkt, dict) or punkt is False:
                felder[rolle] = punkt
        e["felder"] = felder
        for alt in ("kopf", "fuss", "labor", "name", "erkennungsmerkmal"):
            e.pop(alt, None)  # no template: the lines per page only, never a name, lab or marker
        return e

    @app.get("/api/dokumente/{dokument_id}/schwaerz-assistent")
    def api_schwaerz_assistent(dokument_id: str, conn=Depends(verbindung)):
        dok = h.dokument_oder_404(conn, dokument_id)
        seiten, verboten = seiten_und_verboten(conn, dok)
        ohne = ohne_vorlage(dokument_id)
        vorlage = None if ohne else schwaerz_vorlage_fuer(seiten)
        if ohne:
            einteilung, quelle = einzel_einteilung(dokument_id, seiten, verboten), "ohne_vorlage"
        elif vorlage is not None:
            einteilung, quelle = sa.einteilung_aus_vorlage(vorlage, seiten, verboten), "schwaerz"
            # the report's own lines (set while teaching or on the check page) are what step 1 shows for its pages
            for n, w in pdfweg._rand_hier(pdfweg.zustand(pfade, dokument_id)).items():
                for art in ("kopf", "fuss"):
                    if w[art] is not None and 0 <= n < len(einteilung.get(f"{art}_seiten") or []):
                        einteilung[f"{art}_seiten"][n] = w[art]
        else:
            daten = v.zustand_laden(pfade, dokument_id)["vorlage"]
            tabelle = vorlage_mod.Vorlage.from_dict(daten) if daten else None
            einteilung, quelle = sa.einteilung_vorschlag(seiten, verboten, tabelle), "tabelle" if tabelle else "vorschlag"
        # the wizard sets lines per page only (`kopf_seiten`/`fuss_seiten`); the old keys would be read as well
        for alt in ("kopf", "fuss"):
            einteilung.pop(alt, None)
        muster = kundenkreis.ist_muster_dokument(conn, dokument_id)
        # where the customer's name and birth date stand in the read text (step 2 marks those still readable); never
        # for a sample report, whose "customer" is a placeholder person
        treffer = [] if muster else [{"seite": t.seite, "bbox": [round(x, 4) for x in t.bbox], "art": t.art}
                                     for t in kundenabgleich.treffer(seiten, db.kunde_laden(conn, dok.kunden_id))]
        return {"seiten": h.seiten_json(dokument_id, seiten), "einteilung": einteilung, "quelle": quelle,
                "freigegeben": pdfweg.zustand(pfade, dokument_id)["status"] == "freigegeben",
                "muster": muster, "ohne_vorlage": ohne, "treffer": treffer}

    async def einteilung_lesen(request: Request) -> dict:
        e = (await _json(request)).get("einteilung")
        if not isinstance(e, dict):
            raise TypeError("einteilung")
        return e

    def wizard_vorlage(conn, dok: db.Dokument, e: dict):
        """-> (template, hints, report boxes "only here" in their stored form; they never reach the template)."""
        seiten, verboten = seiten_und_verboten(conn, dok)
        return sa.vorlage_aus_einteilung(seiten, e, verboten, basis=schwaerz_vorlage_fuer(seiten),
                                         mit_bericht_kaesten=True)

    def wizard_fehler(fehler: Exception) -> JSONResponse:
        if isinstance(fehler, EinteilungUngueltig):
            return JSONResponse({"fehler": fehler.fehler}, status_code=400)
        if isinstance(fehler, FEHLER_PDF):  # the PDF itself (preview, saving): step 5 "Ergebnis"
            return JSONResponse({"fehler": [{"schritt": 5, "text": str(fehler)}]}, status_code=400)
        return JSONResponse({"fehler": [{"schritt": 1, "text": "Die Einteilung konnte nicht gelesen werden."}]},
                            status_code=400)

    WIZARD_FEHLER = (EinteilungUngueltig, TypeError, KeyError, AttributeError, *FEHLER_PDF)

    def einlernen(conn, dokument_id: str, vorlage: sz.SchwaerzVorlage, speichern: bool, e: dict,
                  extra: list[dict]) -> None:
        """`pdfweg.vorlage_einlernen` with what was confirmed while tapping (`felder_geprueft`, validated here)
        and the report boxes "only here" (`extra`: painted in the preview, kept in the report when saving).
        `felder_geprueft` is passed only if `vorlage_einlernen` takes it; otherwise dropped, so the findings stay
        open (fail closed)."""
        geprueft = sa.felder_geprueft_lesen(e)
        mehr = {"felder_geprueft": geprueft} if "felder_geprueft" in inspect.signature(
            pdfweg.vorlage_einlernen).parameters else {}
        if not speichern:  # this report is redacted exactly with the lines of step 1
            mehr["linien"] = sa.rand_hier_aus_einteilung(h.wizard_seiten(dokument_id), e, vorlage)
        pdfweg.vorlage_einlernen(pfade, conn, dokument_id, vorlage.to_dict(), speichern, sa.einteilung_hash(e),
                                 extra=extra, **mehr)

    @app.post("/api/dokumente/{dokument_id}/schwaerz-assistent/vorschau")
    async def api_schwaerz_vorschau(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dok = h.dokument_oder_404(conn, dokument_id)
        try:
            e = await einteilung_lesen(request)
            vorlage, hinweise, extra = wizard_vorlage(conn, dok, e)
            einlernen(conn, dokument_id, vorlage, False, e, extra)
        except WIZARD_FEHLER as fehler:
            return wizard_fehler(fehler)
        return {**pdf_zustand(pfade, dokument_id), "hinweise": hinweise}

    @app.post("/api/dokumente/{dokument_id}/schwaerz-assistent/beschriftung")
    async def api_schwaerz_beschriftung(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Label a box just drawn in the wizard hangs on (null: none). With `anker_punkt` (the user tapped a line as
        the label) that line is the label, or 400 with the reason (a digit, patient data, no line there)."""
        dok = h.dokument_oder_404(conn, dokument_id)
        try:
            kasten = (await _json(request)).get("kasten")
            if not isinstance(kasten, dict):
                raise TypeError("kasten")
        except (TypeError, ValueError):
            return JSONResponse({"fehler": [{"text": "Der Kasten konnte nicht gelesen werden."}]}, status_code=400)
        seiten, verboten = seiten_und_verboten(conn, dok)
        if kasten.get("anker_punkt") is not None:
            try:
                return {"beschriftung": sa.kasten_lesen(seiten, kasten, verboten).anker or None}
            except EinteilungUngueltig as fehler:
                return JSONResponse({"fehler": fehler.fehler}, status_code=400)
        return {"beschriftung": sa.beschriftung(seiten, kasten, verboten)}

    @app.post("/api/dokumente/{dokument_id}/schwaerz-assistent/flaechen")
    async def api_schwaerz_flaechen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Black areas per page of the layout, from the server's redaction rule (the wizard preview only draws them).
        Nothing is stored."""
        dok = h.dokument_oder_404(conn, dokument_id)
        try:
            e = await einteilung_lesen(request)
            seiten, verboten = seiten_und_verboten(conn, dok)
            flaechen = sa.vorschau_flaechen(seiten, e, verboten)
        except WIZARD_FEHLER as fehler:
            return wizard_fehler(fehler)
        return {"seiten": flaechen}

    @app.post("/api/dokumente/{dokument_id}/schwaerz-assistent/angaben-pruefen")
    async def api_schwaerz_angaben_pruefen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Step 4 "Benennen": lab, template name and marker checked on the server (empty, too short, patient data,
        name held by another lab's template). `{"einteilung"} -> {"fehler": [{"feld", "text"}]}`; nothing is stored."""
        dok = h.dokument_oder_404(conn, dokument_id)
        try:
            e = await einteilung_lesen(request)
            seiten, verboten = seiten_und_verboten(conn, dok)
            basis = schwaerz_vorlage_fuer(seiten)
            fehler = sa.angaben_pruefen(pfade, e, basis.name if basis is not None else None, verboten)
        except WIZARD_FEHLER as fehler:
            return wizard_fehler(fehler)
        return {"fehler": fehler}

    @app.post("/api/dokumente/{dokument_id}/schwaerz-assistent/speichern")
    async def api_schwaerz_speichern(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dok = h.dokument_oder_404(conn, dokument_id)
        try:
            daten = await _json(request)
            e = daten.get("einteilung")
            if not isinstance(e, dict):
                raise TypeError("einteilung")
            entscheidung = daten.get("entscheidung")
            if entscheidung is not None and entscheidung not in ENTSCHEIDUNGEN:
                raise ValueError("Die Auswahl zum Speichern ist unbekannt.")
            vorlage, _, extra = wizard_vorlage(conn, dok, e)
            basis = schwaerz_vorlage_fuer(h.wizard_seiten(dok.dokument_id))
            basis_name = basis.name if basis is not None else None
            fall = vorlagen_verwaltung.speichern_pruefen(pfade, "schwaerz", vorlage.name, basis_name)
            richtig = {"umbenennen_oder_kopie": ("umbenennen", "kopie"), "ersetzen_oder_anderer_name": ("ersetzen",)}
            if fall in richtig and entscheidung not in richtig[fall]:
                return JSONResponse({"rueckfrage": fall, "name": vorlage.name, "basis": basis_name}, status_code=409)
            if entscheidung == "umbenennen" and fall == "umbenennen_oder_kopie":
                vorlagen_verwaltung.umbenennen(pfade, conn, "schwaerz", basis_name, vorlage.name)
            einlernen(conn, dokument_id, vorlage, True, e, extra)
        except WIZARD_FEHLER as fehler:
            return wizard_fehler(fehler)
        if kundenkreis.ist_muster_dokument(conn, dokument_id):
            return {"weiter": f"/labore/anlernen/{dokument_id}"}  # a sample report never goes to the check page
        return {"weiter": f"/dokumente/{dokument_id}/pdf"}

    @app.post("/api/dokumente/{dokument_id}/schwaerz-assistent/einzel")
    async def api_schwaerz_einzel(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Mode "Ohne Vorlage", last "Weiter": the layout becomes values of this report only
        (`sa.einzel_aus_einteilung` -> `pdfweg.einzel_einlernen`), then the check page. Never writes a template."""
        dok = h.dokument_oder_404(conn, dokument_id)
        try:
            e = await einteilung_lesen(request)
            seiten, verboten = seiten_und_verboten(conn, dok)
            einzel = sa.einzel_aus_einteilung(seiten, e, verboten)
            pdfweg.einzel_einlernen(pfade, conn, dokument_id, einzel)
        except WIZARD_FEHLER as fehler:
            return wizard_fehler(fehler)
        return {"weiter": f"/dokumente/{dokument_id}/pdf"}

    @app.post("/api/dokumente/{dokument_id}/schwaerz-assistent/feld-pruefen")
    async def api_schwaerz_feld_pruefen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Step 3: checks of one tapped field (number as name, other name, other birth date, sample date = birth
        date, not under black). The answer carries the read text and, in a deviation, the customer's value - only
        for the window on 127.0.0.1; nothing of it is logged or stored."""
        dok = h.dokument_oder_404(conn, dokument_id)
        try:
            daten = await _json(request)
            rolle, punkt, e = daten.get("rolle"), daten.get("punkt"), daten.get("einteilung", {})
            if not isinstance(rolle, str) or not isinstance(e, dict) or not isinstance(punkt, dict):
                raise TypeError("feld")
            if not (isinstance(punkt.get("seite"), int) and not isinstance(punkt.get("seite"), bool)
                    and all(isinstance(punkt.get(n), (int, float)) and not isinstance(punkt.get(n), bool)
                            for n in ("x", "y"))):
                raise TypeError("punkt")
            seiten, verboten = seiten_und_verboten(conn, dok)
            return sa.feld_pruefen(seiten, e, rolle, punkt, db.kunde_laden(conn, dok.kunden_id), verboten)
        except EinteilungUngueltig as fehler:
            return JSONResponse({"fehler": fehler.fehler}, status_code=400)
        except (TypeError, ValueError, KeyError, AttributeError):
            return JSONResponse({"fehler": [{"schritt": 3, "text": "Die angetippte Stelle konnte nicht gelesen "
                                                                   "werden. Tippe noch einmal."}]}, status_code=400)

    @app.post("/dokumente/{dokument_id}/pdf/start")
    def pdf_start(dokument_id: str, conn=Depends(verbindung)):
        h.dokument_oder_404(conn, dokument_id)
        try:
            status = pdfweg.vorbereiten(pfade, conn, dokument_id)
        except FEHLER_PDF as e:
            return RedirectResponse(f"/dokumente/{dokument_id}?fehler={quote(str(e))}", status_code=303)
        if status == "vorlage_fehlt":  # the report page offers "create a template" and "without template"
            return RedirectResponse(f"/dokumente/{dokument_id}?pdf=keine_vorlage", status_code=303)
        if status == "vorlage_mehrdeutig":  # the report page offers the fitting templates and "ohne Vorlage"
            return RedirectResponse(f"/dokumente/{dokument_id}?pdf=mehrere", status_code=303)
        return RedirectResponse(f"/dokumente/{dokument_id}/pdf", status_code=303)

    @app.get("/dokumente/{dokument_id}/pdf", response_class=HTMLResponse)
    def pdf_pruefung(request: Request, dokument_id: str, conn=Depends(verbindung)):
        dok = h.dokument_oder_404(conn, dokument_id)
        if pdfweg.zustand(pfade, dokument_id)["vorlage"] is None:
            return RedirectResponse(f"/dokumente/{dokument_id}", status_code=303)
        return h.seite(request, "pdf_pruefung.html", dok=dok, kunde=db.kunde_laden(conn, dok.kunden_id),
                       muster=kundenkreis.ist_muster_dokument(conn, dokument_id), ablauf=h.ablauf(dok, "pruefseite"))

    @app.get("/dokumente/{dokument_id}/geschwaerzt/{n}.png")
    def geschwaerzt_png(dokument_id: str, n: int, conn=Depends(verbindung)):
        h.dokument_oder_404(conn, dokument_id)
        pfad = v.dokument_ordner(pfade, dokument_id) / f"geschwaerzt_{n}.png"
        if n < 1 or not pfad.is_file():
            raise HTTPException(404, "Bild nicht gefunden")
        return FileResponse(pfad, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/dokumente/{dokument_id}/pdf")
    def api_pdf(dokument_id: str, conn=Depends(verbindung)):
        h.dokument_oder_404(conn, dokument_id)
        try:
            pdfweg.auffrischen(pfade, conn, dokument_id)  # read again since the preview: paint anew, look again
        except FEHLER_PDF:
            pass  # the old preview no longer matches the reading: the release stays blocked (`_vorschau_aktuell`)
        return pruef_zustand(dokument_id)

    def pruef_zustand(dokument_id: str) -> dict:
        """`pdf_zustand` plus what the check page needs for lines "nur hier", "Ohne Vorlage" and the choice among
        several fitting templates (names only). Each extra key is only present when it carries something
        (absent = `False` / `{}` / `[]`), so the plain state keeps its known form."""
        z = pdfweg.zustand(pfade, dokument_id)
        mehr: dict = {}
        if z.get("ohne_vorlage"):
            mehr["ohne_vorlage"] = True
        rand_hier = {str(n): w for n, w in sorted(pdfweg._rand_hier(z).items())}
        if rand_hier:
            mehr["rand_hier"] = rand_hier
        if z["status"] == "vorlage_mehrdeutig" or z.get("vorlage_gewaehlt"):
            passend = sorted(x.name for x in pdfweg.passende_vorlagen(pfade, dokument_id))
            if passend:
                mehr["passende_vorlagen"] = passend
        return {**pdf_zustand(pfade, dokument_id), **mehr}

    def pruef_aktion(conn, dokument_id: str, ausfuehren: Callable[[], object]) -> JSONResponse | dict:
        h.dokument_oder_404(conn, dokument_id)
        try:
            ausfuehren()
        except (*FEHLER_PDF, TypeError, KeyError, AttributeError) as e:
            return fehler_antwort(str(e) if isinstance(e, FEHLER_PDF) else "Die Anfrage konnte nicht gelesen werden.")
        return pruef_zustand(dokument_id)

    async def pruef_aktion_json(request: Request, conn, dokument_id: str, ausfuehren: Callable[[dict], object]):
        try:
            daten = await _json(request)
        except ValueError as e:
            return fehler_antwort(str(e))
        return pruef_aktion(conn, dokument_id, lambda: ausfuehren(daten))

    def bool_lesen(d: dict, name: str) -> bool:
        wert = d.get(name, False)
        if not isinstance(wert, bool):
            raise TypeError(name)
        return wert

    @app.post("/api/dokumente/{dokument_id}/pdf/rand")
    async def api_rand(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Line of one page for this report only: `{"seite", "kopf": float|null, "fuss": float|null,
        "bestaetigt"?}`. Uncovering name or birth date needs `"bestaetigt": true` (confirm window)."""
        return await pruef_aktion_json(request, conn, dokument_id, lambda d: pdfweg.rand_setzen(
            pfade, conn, dokument_id, d["seite"], d.get("kopf"), d.get("fuss"), bestaetigt=bool_lesen(d, "bestaetigt")))

    @app.post("/api/dokumente/{dokument_id}/pdf/ohne-vorlage")
    async def api_ohne_vorlage(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Redact this report without a template: `{"uebernehmen": bool}` (take the current black areas along)."""
        return await pruef_aktion_json(request, conn, dokument_id, lambda d: pdfweg.ohne_vorlage_starten(
            pfade, conn, dokument_id, bool_lesen(d, "uebernehmen")))

    @app.post("/api/dokumente/{dokument_id}/pdf/mit-vorlage")
    def api_mit_vorlage(dokument_id: str, conn=Depends(verbindung)):
        """Back from "Ohne Vorlage": drops the report's own values, then the normal template search."""
        return pruef_aktion(conn, dokument_id, lambda: pdfweg.mit_vorlage_zurueck(pfade, conn, dokument_id))

    @app.post("/api/dokumente/{dokument_id}/pdf/vorlage-waehlen")
    async def api_vorlage_waehlen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Several templates fit: `{"name": str}` takes one of them."""
        return await pruef_aktion_json(request, conn, dokument_id, lambda d: pdfweg.vorlage_waehlen(
            pfade, conn, dokument_id, text_lesen(d["name"])))

    def aktion(conn, dokument_id: str, ausfuehren: Callable[[], object]) -> JSONResponse | dict:
        h.dokument_oder_404(conn, dokument_id)
        try:
            ausfuehren()
        except (*FEHLER_PDF, TypeError, KeyError, AttributeError) as e:
            return fehler_antwort(str(e) if isinstance(e, FEHLER_PDF) else "Die Anfrage konnte nicht gelesen werden.")
        return pdf_zustand(pfade, dokument_id)

    async def aktion_json(request: Request, conn, dokument_id: str, ausfuehren: Callable[[dict], object]):
        try:
            daten = await _json(request)
        except ValueError as e:
            return fehler_antwort(str(e))
        return aktion(conn, dokument_id, lambda: ausfuehren(daten))

    @app.post("/api/dokumente/{dokument_id}/pdf/kasten")
    async def api_kasten(request: Request, dokument_id: str, conn=Depends(verbindung)):
        return await aktion_json(request, conn, dokument_id,
                                 lambda d: pdfweg.kasten_hinzufuegen(pfade, conn, dokument_id, d["kasten"]))

    @app.post("/api/dokumente/{dokument_id}/pdf/kasten/{index}/entfernen")
    def api_kasten_entfernen(dokument_id: str, index: int, conn=Depends(verbindung)):
        return aktion(conn, dokument_id, lambda: pdfweg.kasten_entfernen(pfade, conn, dokument_id, index))

    def text_lesen(wert) -> str:
        if not isinstance(wert, str):
            raise TypeError("schluessel")
        return wert

    def bestaetigt_lesen(d: dict) -> bool:
        """Explicit confirmation from the confirm window; missing means not confirmed (the server then refuses)."""
        wert = d.get("bestaetigt", False)
        if not isinstance(wert, bool):
            raise TypeError("bestaetigt")
        return wert

    def wo_lesen(d: dict) -> str:
        """Where the confirmation was given: "pruefseite" (default) or "anlernen" (wizard step 4)."""
        return text_lesen(d.get("wo", "pruefseite"))

    def grund_lesen(d: dict) -> str | None:
        wert = d.get("grund")
        return None if wert is None else text_lesen(wert)

    @app.post("/api/dokumente/{dokument_id}/pdf/ausnahme")
    async def api_ausnahme(request: Request, dokument_id: str, conn=Depends(verbindung)):
        return await aktion_json(request, conn, dokument_id,
                                 lambda d: pdfweg.ausnahme_setzen(pfade, conn, dokument_id, text_lesen(d["schluessel"]),
                                                                  bestaetigt=bestaetigt_lesen(d), wo=wo_lesen(d)))

    @app.post("/api/dokumente/{dokument_id}/pdf/flaeche")
    async def api_flaeche(request: Request, dokument_id: str, conn=Depends(verbindung)):
        return await aktion_json(request, conn, dokument_id,
                                 lambda d: pdfweg.flaeche_schalten(pfade, conn, dokument_id, text_lesen(d["schluessel"]),
                                                                   bestaetigt=bestaetigt_lesen(d), wo=wo_lesen(d)))

    @app.post("/api/dokumente/{dokument_id}/pdf/code")
    async def api_code(request: Request, dokument_id: str, conn=Depends(verbindung)):
        return await aktion_json(request, conn, dokument_id,
                                 lambda d: pdfweg.code_antwort_setzen(pfade, conn, dokument_id, text_lesen(d["schluessel"]),
                                                                      text_lesen(d["antwort"]),
                                                                      bestaetigt=bestaetigt_lesen(d), wo=wo_lesen(d)))

    @app.post("/api/dokumente/{dokument_id}/pdf/bestaetigen")
    async def api_bestaetigen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Soft check point. A differing birth date also needs `"bestaetigt": true` (confirm window); optional
        `"grund"`: "labor_vertippt" | "kein_beleg" (logged), `"wo"`: "pruefseite" | "anlernen"."""
        return await aktion_json(request, conn, dokument_id,
                                 lambda d: pdfweg.fund_bestaetigen(pfade, conn, dokument_id, text_lesen(d["schluessel"]),
                                                                   bestaetigt=bestaetigt_lesen(d), wo=wo_lesen(d),
                                                                   grund=grund_lesen(d)))

    @app.post("/api/dokumente/{dokument_id}/pdf/probendatum")
    async def api_probendatum(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Sample date typed at the check point: `{"datum": "TT.MM.JJJJ"}`."""
        return await aktion_json(request, conn, dokument_id,
                                 lambda d: pdfweg.probendatum_eintragen(pfade, conn, dokument_id, text_lesen(d["datum"])))

    @app.post("/api/dokumente/{dokument_id}/pdf/angesehen")
    async def api_angesehen(request: Request, dokument_id: str, conn=Depends(verbindung)):
        return await aktion_json(request, conn, dokument_id,
                                 lambda d: pdfweg.seite_angesehen(pfade, conn, dokument_id, d["seite"]))

    async def vorlage_kasten(request: Request, conn, dokument_id: str, index: int | None):
        """Take a box of the check page into the template (`index` None) or change template box `index`.
        `{"kasten": {seite, x0..y1, seiten, optional?, anker_punkt?}}` -> state plus `uebernahme`. A failure is 400
        with the message and the whole state: the box then applies to this report only and shows up at once."""
        h.dokument_oder_404(conn, dokument_id)
        try:
            kasten = (await _json(request)).get("kasten")
            if not isinstance(kasten, dict):
                raise TypeError("kasten")
        except (TypeError, ValueError):
            return fehler_antwort("Der Kasten konnte nicht gelesen werden.")
        try:
            if index is None:
                ergebnis = pdfweg.vorlage_kasten_uebernehmen(pfade, conn, dokument_id, kasten)
            else:
                ergebnis = pdfweg.vorlage_kasten_aendern(pfade, conn, dokument_id, index, kasten)
        except (*FEHLER_PDF, TypeError, KeyError, AttributeError) as e:
            text = str(e) if isinstance(e, FEHLER_PDF) else "Die Anfrage konnte nicht gelesen werden."
            return JSONResponse({"fehler": [{"text": text}], "zustand": pdf_zustand(pfade, dokument_id)},
                                status_code=400)
        return {**pdf_zustand(pfade, dokument_id), "uebernahme": ergebnis}

    @app.post("/api/dokumente/{dokument_id}/pdf/kasten/vorlage")
    async def api_kasten_vorlage(request: Request, dokument_id: str, conn=Depends(verbindung)):
        return await vorlage_kasten(request, conn, dokument_id, None)

    @app.post("/api/dokumente/{dokument_id}/pdf/kasten/{index}/vorlage")
    async def api_kasten_vorlage_aendern(request: Request, dokument_id: str, index: int, conn=Depends(verbindung)):
        return await vorlage_kasten(request, conn, dokument_id, index)

    @app.post("/api/dokumente/{dokument_id}/pdf/freigeben")
    async def api_freigeben(request: Request, dokument_id: str, conn=Depends(verbindung)):
        """Optional body `{"bestaetigt_risiko": true}`: the user confirmed the risk window (needed at risk "hoch")."""
        dok = h.dokument_oder_404(conn, dokument_id)
        roh = await request.body()
        try:
            daten = await _json(request) if roh.strip() else {}
            wert = daten.get("bestaetigt_risiko", False)
            if not isinstance(wert, bool):
                raise ValueError("Die Anfrage konnte nicht gelesen werden.")
        except ValueError as e:
            return fehler_antwort(str(e))
        try:
            ziel = pdfweg.freigeben(pfade, conn, dokument_id, bestaetigt_risiko=wert)
        except pdfweg.RisikoBestaetigen as e:
            # 409 with the risk items: the page shows the risk window, then sends the release again.
            return JSONResponse({"fehler": str(e), "risiko": risiko_antwort(e.risiko),
                                 "zustand": pdf_zustand(pfade, dokument_id)}, status_code=409)
        except v.FreigabeGesperrt as e:
            # 409 with the whole state: a check point created by the final check shows up at once (spec B/F).
            return JSONResponse({"fehler": str(e), "zustand": pdf_zustand(pfade, dokument_id)}, status_code=409)
        except FEHLER_PDF as e:
            return fehler_antwort(str(e))
        # after the release the page goes back to the customer, who shows the done message once
        return {"datei": ziel.name,
                "weiter": f"/kunden/{quote(dok.kunden_id)}?freigegeben={dokument_id}&weg=pdf"}
