"""Routes of the page "Einheiten & Grenzwerte" (/einheiten): parameter table, own units, and the memory of each template
(units and reference ranges). Helpers come from `app.state` (set in `create_app`): `pfade` and `seite`.

This page has no customer context, so `echtwerte_im_text` does not apply; every free text is checked for format
instead (no date form, at most 80 characters)."""
from __future__ import annotations

import re
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from labor_app import einheiten
from labor_app import parameter as param_mod
from labor_app.pipeline import vorlage as vorlage_mod
from labor_app.pipeline.boxes import norm
from labor_app.pipeline.tabelle import name_schluessel
from labor_app.pipeline.werte import DATUM, EINHEITEN

router = APIRouter()

MAX_LAENGE = 80
_DATUM = DATUM


def format_fehler(was: str, text: str) -> str | None:
    """German error text if `text` has a date form or is too long, else None."""
    if _DATUM.search(text):
        return (f"{was}: Hier darf kein Datum stehen (zum Beispiel 01.02.2024). Diese Seite gehört zu keinem "
                f"einzelnen Bericht, trag nur den allgemeinen Wert ein.")
    if len(text) > MAX_LAENGE:
        return f"{was}: Das ist zu lang (höchstens {MAX_LAENGE} Zeichen)."
    return None


def _pruefen(felder: dict[str, str]) -> list[str]:
    return [f for was, text in felder.items() if (f := format_fehler(was, text))]


def _zurueck(meldung: str | None = None, fehler: str | None = None) -> RedirectResponse:
    url = "/einheiten"
    if meldung:
        url += f"?meldung={quote(meldung)}"
    elif fehler:
        url += f"?fehler={quote(fehler)}"
    return RedirectResponse(url, status_code=303)


def _vorlagen(pfade) -> list[vorlage_mod.Vorlage]:
    return sorted((v for v in vorlage_mod.alle_laden(pfade.vorlagen) if not v.einmalig),
                  key=lambda v: (v.labor.lower(), v.name.lower()))


def _loeschmarken(pfade) -> set[str]:
    """Ids with a deletion marker in the own list (a broken file counts as none)."""
    try:
        return {x["id"] for x in param_mod._eigene_roh(pfade) if x.get("geloescht") is True}
    except (OSError, ValueError):
        return set()


def _eintraege_zu(pfade, id: str) -> int:
    """How many own entries or markers the own list holds for `id`."""
    try:
        return sum(1 for x in param_mod._eigene_roh(pfade) if x.get("id") == id)
    except (OSError, ValueError):
        return 0


def _zahl_text(x: float) -> str:
    return f"{x:g}".replace(".", ",")


def _zeile(e: param_mod.Eintrag, shipped_ids: set[str]) -> dict:
    return {"id": e.id, "namen": "\n".join(e.namen), "einheiten": " ".join(e.einheiten), "standard": e.standard,
            "faktoren": "\n".join(f"{u} = {_zahl_text(f)}" for u, f in e.faktoren.items()),
            "von": _zahl_text(e.plausibel[0]) if e.plausibel else "",
            "bis": _zahl_text(e.plausibel[1]) if e.plausibel else "",
            "quelle": e.quelle, "eigen": e.eigen, "zuruecksetzbar": e.eigen and e.id in shipped_ids,
            "titel": e.namen[0] if e.namen else e.id}


@router.get("/einheiten", response_class=HTMLResponse)
def einheiten_seite(request: Request, q: str = ""):
    pfade = request.app.state.pfade
    tabelle = param_mod.laden(pfade)
    shipped = param_mod.mitgeliefert()
    shipped_ids = {s.id for s in shipped}
    gesucht = norm(q)
    eintraege = [e for e in tabelle.eintraege if not gesucht or any(gesucht in norm(n) for n in e.namen)]
    sichtbar = {e.id for e in tabelle.eintraege}
    # Only entries with a deletion marker are "hidden"; one whose names all went to own entries is covered, and
    # resetting it would change nothing.
    marken = _loeschmarken(pfade)
    ausgeblendet = [{"id": s.id, "titel": s.namen[0] if s.namen else s.id} for s in shipped
                    if s.id not in sichtbar and s.id in marken]
    return request.app.state.seite(request, "einheiten.html", eingebaut=EINHEITEN,
                                   eigene=einheiten.eigene_laden(pfade), vorlagen=_vorlagen(pfade), q=q,
                                   zeilen=[_zeile(e, shipped_ids) for e in eintraege], gesamt=len(tabelle.eintraege),
                                   ausgeblendet=ausgeblendet)


def _teilen(text: str, trenner: str) -> list[str]:
    return [t.strip() for t in re.split(trenner, text) if t.strip()]


def _zahl(text: str) -> float:
    return float(text.strip().replace(",", "."))


@router.post("/einheiten/parameter")
def parameter_speichern(request: Request, id: str = Form(""), neu: str = Form(""), namen: str = Form(""),
                        einheiten_text: str = Form("", alias="einheiten"), standard: str = Form(""),
                        faktoren: str = Form(""), von: str = Form(""), bis: str = Form(""), quelle: str = Form("")):
    pfade = request.app.state.pfade
    namen_liste = _teilen(namen, r"[\n;]")
    einheiten_liste = _teilen(einheiten_text, r"[\s,;]+")
    standard = standard.strip()
    quelle = quelle.strip()
    id = id.strip()
    if neu and not id and namen_liste:
        id = re.sub(r"[^a-z0-9]+", "_", norm(namen_liste[0])).strip("_")
    fehler = _pruefen({**{f"Name '{n}'": n for n in namen_liste}, "Standard-Einheit": standard,
                       "Kennung": id, "Quelle": quelle,
                       **{f"Einheit '{u}'": u for u in einheiten_liste}})
    faktoren_map: dict[str, float] = {}
    for zeile in _teilen(faktoren, r"[\n;]"):
        einheit, _, wert = zeile.partition("=")
        try:
            faktoren_map[einheit.strip()] = _zahl(wert)
        except ValueError:
            fehler.append(f"Der Faktor '{zeile}' ist keine Zahl. Schreib ihn so: mmol/l = 0,0555.")
    plausibel = None
    if von.strip() or bis.strip():
        try:
            plausibel = (_zahl(von), _zahl(bis))
        except ValueError:
            fehler.append("Der Plausibilitätsbereich braucht zwei Zahlen: von und bis.")
    if fehler:
        return _zurueck(fehler=" ".join(fehler))
    if neu and any(e.id == id for e in param_mod.laden(pfade).eintraege):
        return _zurueck(fehler=f"Die Kennung '{id}' gibt es schon. Wähle eine andere oder ändere den bestehenden "
                               f"Parameter.")
    eintrag = param_mod.Eintrag(id=id, namen=tuple(namen_liste), einheiten=tuple(einheiten_liste), standard=standard,
                                faktoren=faktoren_map, plausibel=plausibel, quelle=quelle, eigen=True)
    try:
        param_mod.eintrag_speichern(pfade, eintrag)
    except param_mod.Ungueltig as e:
        return _zurueck(fehler=" ".join(e.fehler))
    except (ValueError, OSError) as e:
        return _zurueck(fehler=str(e))
    return _zurueck(meldung=f"Der Parameter „{namen_liste[0]}“ ist gespeichert.")


@router.post("/einheiten/parameter/aktion")
def parameter_aktion(request: Request, id: str = Form(""), aktion: str = Form("")):
    pfade = request.app.state.pfade
    try:
        if aktion == "loeschen":
            param_mod.eintrag_loeschen(pfade, id)
            return _zurueck(meldung="Der Parameter ist gelöscht. Unter „Ausgeblendete Parameter“ holst du ihn zurück.")
        if aktion == "zuruecksetzen":
            if not _eintraege_zu(pfade, id):
                return _zurueck(fehler="Hier gab es nichts zurückzusetzen: Dieser Parameter gilt schon so, wie er "
                                       "ausgeliefert wurde.")
            param_mod.zuruecksetzen(pfade, id)
            return _zurueck(meldung="Der Parameter gilt wieder so, wie er ausgeliefert wurde.")
    except (ValueError, OSError) as e:
        return _zurueck(fehler=str(e))
    return _zurueck(fehler="Diese Aktion gibt es nicht.")


@router.post("/einheiten/eigene")
def eigene_aendern(request: Request, aktion: str = Form(""), einheit: str = Form("")):
    pfade = request.app.state.pfade
    einheit = einheit.strip().replace("μ", "µ")
    eigene = einheiten.eigene_laden(pfade)
    if aktion == "entfernen":
        if einheit not in eigene:
            return _zurueck(fehler="Diese Einheit gibt es in deiner Liste nicht.")
        einheiten.eigene_speichern(pfade, [e for e in eigene if e != einheit])
        return _zurueck(meldung=f"Die Einheit „{einheit}“ ist aus deiner Liste entfernt.")
    if aktion != "hinzufuegen" or not einheit or len(einheit) > 30:
        return _zurueck(fehler="Trage eine Einheit ein (höchstens 30 Zeichen).")
    if f := format_fehler("Einheit", einheit):
        return _zurueck(fehler=f)
    if einheit in EINHEITEN:
        return _zurueck(fehler=f"Die Einheit „{einheit}“ kennt die App schon.")
    if einheit in eigene:
        return _zurueck(fehler=f"Die Einheit „{einheit}“ steht schon in deiner Liste.")
    einheiten.eigene_speichern(pfade, [*eigene, einheit])
    return _zurueck(meldung=f"Die Einheit „{einheit}“ kennt die App jetzt.")


@router.post("/einheiten/vorlage")
def vorlage_aendern(request: Request, vorlage: str = Form(""), parameter: str = Form(""), aktion: str = Form(""),
                    ohne: str = Form(""), text: str = Form("")):
    pfade = request.app.state.pfade
    parameter = parameter.strip()
    text = text.strip()
    treffer = next((v for v in _vorlagen(pfade) if v.name == vorlage), None)
    if treffer is None:
        return _zurueck(fehler="Diese Vorlage gibt es nicht (mehr).")
    if not parameter:
        return _zurueck(fehler="Trage einen Parameter ein.")
    if aktion in ("haken", "referenz") and (f := _pruefen({"Parameter": parameter, "Referenzbereich": text})):
        return _zurueck(fehler=" ".join(f))
    if aktion == "entfernen":
        treffer.einheiten.pop(parameter, None)
    elif aktion == "kein_messwert_entfernen":
        schluessel = name_schluessel(parameter)
        if not any(name_schluessel(n) == schluessel for n in treffer.kein_messwert):
            return _zurueck(fehler="Diesen Namen gibt es in der Liste nicht.")
        treffer.kein_messwert = [n for n in treffer.kein_messwert if name_schluessel(n) != schluessel]
    elif aktion == "referenz_vergessen":
        treffer.referenzen.pop(parameter, None)
    elif aktion == "referenz":
        if not text:
            return _zurueck(fehler="Trage den Referenzbereich ein, so wie das Labor ihn druckt.")
        treffer.referenzen[parameter] = text
    elif aktion == "haken":
        # Ticking "no unit" and a remembered unit exclude each other: the newest decision wins.
        if ohne:
            treffer.einheiten.pop(parameter, None)
            if parameter not in treffer.ohne_einheit:
                treffer.ohne_einheit.append(parameter)
        elif parameter in treffer.ohne_einheit:
            treffer.ohne_einheit.remove(parameter)
    else:
        return _zurueck(fehler="Diese Aktion gibt es nicht.")
    try:
        vorlage_mod.speichern(treffer, pfade.vorlagen)
    except (ValueError, OSError) as e:
        return _zurueck(fehler=f"Die Vorlage konnte nicht gespeichert werden: {e}")
    return _zurueck(meldung=f"Gespeichert für „{treffer.name}“.")
