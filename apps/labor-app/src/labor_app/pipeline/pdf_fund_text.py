"""Texts and actions of the check points of the PDF path (one place for title, "Was passiert", "Warum", buttons).

Every text is shown to the user: German, informal "Du", real umlauts, the button named exactly as it is labelled.
No text contains a value of the customer or of the report (no name, no date, no customer id); values the user has to
compare are filled in by the page from live data. Labels of the template (`anker`) may appear: they are checked
against the customer's data before a template is used (`pdfweg._beschriftungen_pruefen`).

The stage (`stufe`) only controls the display. Blocking stays bound to `status == "offen"` in `pdfweg`.
"""
from __future__ import annotations

STOPP = "stopp"
ENTSCHEIDEN = "entscheiden"
ERLEDIGT = "erledigt"
STUFEN = (STOPP, ENTSCHEIDEN, ERLEDIGT)

# Action kinds (`aktion["art"]`). The first seven are the shared interface of the plan; the last two have no
# other fitting kind: "seiten_durchsehen" (final check without a place: look at the pages again) and
# "nur_mit_beschriftung" (template box `kasten` only where its label is found, wizard step 2).
AKTIONEN = ("akzeptieren", "bestaetigen", "kasten_ziehen", "probendatum_eintippen", "code_antwort",
            "bericht_entfernen", "zu_schritt", "seiten_durchsehen", "nur_mit_beschriftung",
            "linie_ziehen", "ohne_vorlage")  # draw the line of this page "only here"; redact without a template

KUNDE = "deiner Kundin/deinem Kunden"
NUR_HIER = "Das gilt nur für diesen Bericht."


def aktion(art: str, text: str, pflichtfenster: bool = False, schritt: int | None = None,
           wert: str | None = None) -> dict:
    """One button. `wert`: the answer a "code_antwort" sends ("schwaerzen" | "kein_code"), otherwise None."""
    assert art in AKTIONEN, art
    return {"art": art, "text": text, "pflichtfenster": pflichtfenster, "schritt": schritt, "wert": wert}


def _texte(stufe: str, titel: str, was: str, warum: str, haupt: dict | None, *weitere: dict) -> dict:
    return {"stufe": stufe, "titel": titel, "was_passiert": was, "warum": warum, "aktion": haupt,
            "aktionen_weitere": list(weitere)}


def meldung(texte: dict) -> str:
    """Old single-line text (`fund["meldung"]`) for surfaces that only show one line."""
    return f"{texte['titel']} {texte['was_passiert']} Warum: {texte['warum']}"


# ---------------------------------------------------------------- customer data visible (hard)

_TREFFER_WAS = {"Vorname": "Ein Vorname", "Nachname": "Ein Nachname", "Geburtsdatum": "Das Geburtsdatum"}
_SCHLUSS_WAS = {"Name": "der Name", "Vorname": "ein Vorname", "Nachname": "ein Nachname",
                "Geburtsdatum": "das Geburtsdatum"}
KEIN_KUNDENDATUM = "Ist kein Kundendatum"


def schwaerz_treffer(seite: int, rolle: str | None, quelle: str | None) -> dict:
    was = _TREFFER_WAS.get(rolle or "", "Ein Kundendatum")
    wo = ("im gelesenen Text des Originals" if quelle == "lesung"
          else "in der Texterkennung des Ergebnisses")
    return _texte(
        STOPP, f"Seite {seite + 1}: {was} ist noch lesbar.",
        f"Die App hat es {wo} gefunden. Gibst du so frei, kann Claude das auf dem Bild lesen. „Kasten "
        f"darüberlegen“ macht die markierte Stelle schwarz, nur in diesem Bericht. Ist es kein Kundendatum, klick "
        f"„{KEIN_KUNDENDATUM}“. Steht das bei jedem Bericht dieses Labors dort, zieh den Kasten im "
        f"Schwärz-Assistenten in Schritt 2, damit er in die Vorlage kommt.",
        "Claude soll nie wissen, wessen Bericht das ist.",
        aktion("kasten_ziehen", "Kasten darüberlegen"),
        aktion("akzeptieren", KEIN_KUNDENDATUM, pflichtfenster=True),
        aktion("zu_schritt", "In Schritt 2 ziehen", schritt=2))


def schlusspruefung(rolle: str | None) -> dict:
    was = _SCHLUSS_WAS.get(rolle or "", "ein Kundendatum")
    return _texte(
        STOPP, f"Bei der letzten Kontrolle vor dem Schreiben hat die App noch {was} {KUNDE} gefunden.",
        f"Nichts wurde geschrieben. Die App kann die Stelle nicht zeigen. Klick „Seiten noch einmal durchsehen“, "
        f"such die Stelle auf den Seiten und zieh einen Kasten darüber. Ist es kein Kundendatum, klick "
        f"„{KEIN_KUNDENDATUM}“. {NUR_HIER}",
        "Sonst ginge es lesbar an Claude.",
        aktion("seiten_durchsehen", "Seiten noch einmal durchsehen"),
        aktion("akzeptieren", KEIN_KUNDENDATUM, pflichtfenster=True))


# ---------------------------------------------------------------- page and box

def lesbarkeit(seite: int) -> dict:
    return _texte(
        ENTSCHEIDEN, f"Seite {seite + 1} ist kaum lesbar.",
        "Die App findet hier zu wenig Text und kann Namen nicht sicher ausschließen. Auf dieser Seite bleibt deshalb "
        "alles Schwarze fest. Siehst du Name, Geburtsdatum oder eine Nummer, zieh einen Kasten darüber. Sonst klick "
        f"„Seite geprüft – nichts Persönliches zu sehen“. {NUR_HIER}",
        "Was du nicht schwärzt, kann Claude lesen.",
        aktion("bestaetigen", "Seite geprüft – nichts Persönliches zu sehen"))


def beschriftung_fehlt(seite: int, anker: str | None, kasten: int | None, freigabe: bool,
                       hinweis_text: str) -> dict:
    """`kasten`: index of the template box (0-based) or None (released spot, or an older hint)."""
    if anker is None:
        titel = hinweis_text  # older hint without a readable label: keep its text
    elif freigabe:
        titel = (f"Seite {seite + 1}: Die Beschriftung „{anker}“ steht hier nicht. Die freigegebene Stelle bleibt "
                 f"an der angelernten Stelle.")
    else:
        nr = f" {kasten + 1}" if kasten is not None else ""
        titel = (f"Seite {seite + 1}: Die Beschriftung „{anker}“ steht hier nicht. Kasten{nr} bleibt an der "
                 f"angelernten Stelle.")
    weitere = ([aktion("nur_mit_beschriftung", "Nur dort schwärzen, wo die Beschriftung steht", schritt=2)]
               if kasten is not None else [])
    return _texte(
        ENTSCHEIDEN, titel,
        "Liegt der Kasten dort über einem Messwert, fehlt er Claude. Liegt er richtig, klick „Kasten sitzt richtig“. "
        f"{NUR_HIER} Steht die Zeile nur auf manchen Seiten, klick „Nur dort schwärzen, wo die Beschriftung steht“. "
        "Das ändert die Vorlage.",
        "Ohne Beschriftung kann die App den Kasten nicht mitschieben.",
        aktion("bestaetigen", "Kasten sitzt richtig"), *weitere)


CODE_MELDUNG = ("Hier hat die App vielleicht einen Strich- oder QR-Code erkannt. Ist dort ein Code, klick „Schwärzen“: "
                "Die Stelle wird schwarz. Ist dort keiner, klick „Kein Code“: Die Stelle bleibt für Claude lesbar. "
                "Warum: Ein Code enthält oft die Auftrags- oder Patientennummer, und Claude kann ihn lesen, auch wenn "
                "du es nicht kannst. Deine Antwort gilt nur für diesen Bericht.")


def code_verdacht(seite: int, gesperrt: bool) -> dict:
    return _texte(
        STOPP, f"Seite {seite + 1}: Ist an der markierten Stelle ein Strich- oder QR-Code?",
        "„Schwärzen“ macht die Stelle schwarz. „Kein Code“ lässt sie für Claude lesbar. Deine Antwort gilt nur für "
        "diesen Bericht.",
        "Ein Code enthält oft die Auftrags- oder Patientennummer. Claude kann ihn lesen, auch wenn du es nicht kannst.",
        aktion("code_antwort", "Schwärzen", wert="schwaerzen"),
        aktion("code_antwort", "Kein Code", pflichtfenster=gesperrt, wert="kein_code"))


# ---------------------------------------------------------------- whose report is it

FALSCHER_KUNDE = "Falscher Kunde"
ENTFERNEN = "Falscher Kunde – Bericht hier entfernen"
_WARUM_KUNDE = ("Die App sucht und schwärzt nur Name und Geburtsdatum des gewählten Kunden. Ein fremder Name bliebe "
                "für Claude lesbar.")


def name_fehlt(beides_fehlt: bool) -> dict:
    """Name nowhere in the report and no birth date to compare (template without birth date field).
    `beides_fehlt`: the template says the lab prints no name either (`ohne_name`): the question comes every time."""
    if beides_fehlt:
        return _texte(
            ENTSCHEIDEN, "Dieses Labor druckt weder Namen noch Geburtsdatum.",
            f"Die App kann bei diesem Labor nicht prüfen, ob der Kunde stimmt. Sie fragt dich deshalb bei jedem "
            f"Bericht. Sieh im Original nach, wessen Bericht das ist. Stimmt der Kunde, klick „Richtiger Kunde – ich "
            f"habe verglichen“. Ist es der falsche, klick „{FALSCHER_KUNDE}“. {NUR_HIER}",
            "Die Schwärzung sucht nur nach den Daten des gewählten Kunden. Beim falschen Kunden bliebe ein fremder "
            "Name lesbar.",
            aktion("bestaetigen", "Richtiger Kunde – ich habe verglichen"),
            aktion("bericht_entfernen", FALSCHER_KUNDE, pflichtfenster=True))
    return _texte(
        ENTSCHEIDEN, "Der Name deiner Kundin/deines Kunden steht nirgends in diesem Bericht.",
        f"Die App kann über den Namen nicht prüfen, ob der Bericht zu {KUNDE} gehört. Ist es der falsche Kunde, klick "
        f"„{FALSCHER_KUNDE}“. Stimmt der Kunde, klick „Richtiger Kunde – Name steht nicht drin“. {NUR_HIER}",
        _WARUM_KUNDE,
        aktion("bestaetigen", "Richtiger Kunde – Name steht nicht drin"),
        aktion("bericht_entfernen", FALSCHER_KUNDE, pflichtfenster=True))


def zugeordnet(ohne_name: bool) -> dict:
    """Name missing, birth date matches: settled without a click (decision 1)."""
    titel = ("Dieses Labor druckt keinen Namen. Zugeordnet über das Geburtsdatum." if ohne_name
             else "Zugeordnet über das Geburtsdatum.")
    return _texte(
        ERLEDIGT, titel,
        f"Der Name steht nicht im Bericht, das Geburtsdatum passt zu {KUNDE}. Du musst nichts tun.",
        "Ein passendes Geburtsdatum belegt, dass der Bericht zur richtigen Person gehört. Die Namenssuche läuft "
        "trotzdem weiter.",
        None)


def zuordnung(regel: str, name_ok: bool) -> dict:
    """`regel`: "abweichung" (birth date differs, name found), "kein_beleg" (birth date differs and name missing),
    "unlesbar" (birth date not readable), "kein_geburtsdatum" (expected, not found)."""
    if regel in ("abweichung", "kein_beleg"):
        titel = ("Stopp: Das Geburtsdatum im Bericht passt nicht zu " + KUNDE + "." if regel == "abweichung"
                 else "Stopp: Weder Name noch Geburtsdatum im Bericht passen zu " + KUNDE + ".")
        beleg = ("" if regel == "abweichung"
                 else "Die App hat keinen einzigen Beleg, dass der Bericht dieser Person gehört. ")
        bestaetigen = ("Der Kunde stimmt – das Datum ist falsch …" if regel == "abweichung"
                       else "Ich habe am Original geprüft – richtiger Kunde")
        return _texte(
            STOPP, titel,
            f"{beleg}Die App gibt nichts frei und speichert keine Vorlage, bis das geklärt ist. Gehört der Bericht "
            f"einem anderen Menschen, klick „{ENTFERNEN}“ und lies ihn beim richtigen Kunden ein. Hat sich das Labor "
            f"vertippt, bestätige das im Fenster. {NUR_HIER}",
            "Die App sucht und schwärzt nur Name und Geburtsdatum des gewählten Kunden. Gehört der Bericht einem "
            "anderen Menschen, bliebe dessen Name für Claude lesbar, und die Auswertung landet in der falschen Akte.",
            aktion("bericht_entfernen", ENTFERNEN, pflichtfenster=True),
            aktion("bestaetigen", bestaetigen, pflichtfenster=True))
    titel = ("Das Geburtsdatum im Bericht ist nicht lesbar." if regel == "unlesbar"
             else "Im Bericht steht kein Geburtsdatum, das die App erkennt.")
    name = "Der Name passt." if name_ok else "Der Name steht auch nicht drin."
    return _texte(
        ENTSCHEIDEN, titel,
        f"Die App kann über das Datum nicht prüfen, ob der Bericht zu {KUNDE} gehört. {name} Vergleich das "
        f"Geburtsdatum im Original mit dem beim Kunden. Stimmt es, klick „Richtiger Kunde – ich habe verglichen“. Ist "
        f"es der falsche Kunde, klick „{FALSCHER_KUNDE}“. {NUR_HIER}",
        _WARUM_KUNDE,
        aktion("bestaetigen", "Richtiger Kunde – ich habe verglichen"),
        aktion("bericht_entfernen", FALSCHER_KUNDE, pflichtfenster=True),
        aktion("zu_schritt", "Datum antippen (Schritt 3)", schritt=3))


# ---------------------------------------------------------------- dates

def probendatum() -> dict:
    return _texte(
        ENTSCHEIDEN, "Das Probendatum fehlt oder ist nicht lesbar.",
        "Ohne Datum kann der Bericht nicht an Claude. Trag es hier ein (TT.MM.JJJJ), so wie es im Original steht, "
        f"und klick „Übernehmen“. {NUR_HIER}",
        "Claude ordnet die Werte nach dem Datum der Probe.",
        aktion("probendatum_eintippen", "Übernehmen"),
        aktion("zu_schritt", "Datum in Schritt 3 antippen", schritt=3))


def befunddatum() -> dict:
    return _texte(
        ENTSCHEIDEN, "Das Befunddatum fehlt oder ist nicht lesbar.",
        "Zum Schwärzen braucht die App es nicht. „Ohne Befunddatum weiter“ lässt es weg. Steht es doch im Bericht, "
        f"tippe es im Schwärz-Assistenten in Schritt 3 neu an. {NUR_HIER}",
        "Die Vorlage erwartet an dieser Stelle ein Datum. Fehlt es, liest sie vielleicht an der falschen Stelle.",
        aktion("bestaetigen", "Ohne Befunddatum weiter"),
        aktion("zu_schritt", "Datum antippen (Schritt 3)", schritt=3))


# ---------------------------------------------------------------- header/footer and boxes found nowhere

OHNE_VORLAGE = "Diesen Bericht ohne Vorlage schwärzen"


def rand_nicht_erkannt(seite: int, kopf: bool, fuss: bool, ausweg: bool) -> dict:
    """No learned header (`kopf`) and/or footer (`fuss`) kind recognised on page `seite`. `ausweg`: offer
    "redact this report without a template" (not in that mode already)."""
    teil = "Kopf und Fuss" if kopf and fuss else ("Fuss" if fuss else "Kopf")
    weitere = [aktion("linie_ziehen", "Linie nur hier ziehen")]
    if ausweg:
        weitere.append(aktion("ohne_vorlage", OHNE_VORLAGE, pflichtfenster=True))
    return _texte(
        ENTSCHEIDEN, f"Seite {seite + 1}: {teil} nicht erkannt.",
        f"Die App hat auf dieser Seite keinen angelernten {teil} wiedergefunden. Sie schwärzt deshalb den größten "
        f"angelernten Rand. Sieh dir die Seite an: Ist alles Persönliche schwarz, klick „{teil} hier geprüft“. Liegt "
        f"die Linie falsch, klick „Linie nur hier ziehen“. Gehört die Seite zu einem ganz anderen Bericht, klick "
        f"„{OHNE_VORLAGE}“. {NUR_HIER}",
        "Ohne erkannten Rand weiß die App nicht sicher, wo auf dieser Seite Name und Geburtsdatum stehen.",
        aktion("bestaetigen", f"{teil} hier geprüft"), *weitere)


def beschriftung_nirgends(anker: str, kasten: int) -> dict:
    """Template box `kasten` (0-based) applies only where label `anker` is, and the label is on no page."""
    return _texte(
        ENTSCHEIDEN, f"Kasten {kasten + 1} „{anker}“: Beschriftung in diesem Bericht nicht gefunden.",
        f"Der Kasten wird deshalb auf keiner Seite geschwärzt. Sieh nach, ob dort trotzdem etwas weg muss. Wenn ja, "
        f"klick „Kasten nur hier ziehen“. Muss nichts weg, klick „Geprüft – hier muss nichts weg“. {NUR_HIER}",
        "Der Kasten schwärzt nur Seiten, auf denen seine Beschriftung steht. Fehlt sie überall, bliebe sonst still "
        "etwas lesbar.",
        aktion("bestaetigen", "Geprüft – hier muss nichts weg"),
        aktion("kasten_ziehen", "Kasten nur hier ziehen"))
