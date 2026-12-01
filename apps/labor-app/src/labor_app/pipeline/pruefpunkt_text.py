"""Plain-language sentence and buttons of a check point (shared by the wizard and the report page).

Texts are shown to the user: German, informal "Du", with umlauts. They never contain values from the report; the
technical message of the finding stays as a separate "Details" line.
"""
from __future__ import annotations

from labor_app.pipeline import pruefpunkte as pp
import re

from labor_app.pipeline.funde import (BEFUNDDATUM, BEREICH, ECHTWERT, EINHEIT, FARBE, FLAG, FORMAT, GRAFIK,
                                      OCR_UNSICHER, PLAUSIBEL, PROBENDATUM, REFERENZ, SCHLUSSPRUEFUNG, VOLLSTAENDIGKEIT,
                                      ZEICHEN, ZUORDNUNG, Fund)

GRUPPEN_TITEL = {
    pp.GRUPPE_VORLAGE: "In der Vorlage klären",
    pp.GRUPPE_BERICHT: "Prüfst du nach dem Speichern",
}
GRUPPEN_WARUM = {
    pp.GRUPPE_VORLAGE: "Diese Punkte kommen bei jedem Bericht dieses Labors wieder. Kläre sie einmal in der Vorlage "
                       "oder bestätige sie bewusst, dann stören sie bei den nächsten Berichten nicht mehr.",
    pp.GRUPPE_BERICHT: "Diese Punkte betreffen nur die Werte dieses einen Berichts. Die Vorlage ändert sich dadurch "
                       "nicht, du prüfst sie auf der Seite des Berichts.",
}

GENERISCH = "Hier gibt es etwas, das du dir im Bericht ansehen solltest."

# Rule key without the table index -> sentence.
_SAETZE = {
    "bereich|start_fehlt": "Der Start-Text dieses Bereichs kommt im Bericht nicht vor, deshalb weiß die App nicht, "
                           "wo der Bereich beginnt.",
    "bereich|start_mehrdeutig": "Der Start-Text dieses Bereichs steht mehrmals im Bericht, die App hat den ersten "
                                "genommen. Prüfe, ob das der richtige ist.",
    "bereich|ende_fehlt": "Der Ende-Text dieses Bereichs kommt im Bericht nicht vor, deshalb nimmt die App alles bis "
                          "zum Ende. Prüfe, ob zu viel dabei ist.",
    "bereich|ende_in_zeile": "Der Ende-Text steht in einer Zeile mit einem Wert, deshalb ist unklar, ob diese Zeile "
                             "noch dazugehört.",
    "bereich|werte_nach_ende": "Nach dem Ende-Text stehen noch Werte, die die App nicht mitnimmt. Prüfe, ob sie "
                               "dazugehören.",
    "bereich|briefkopf_fehlt": "Der Kopf mit den persönlichen Angaben wurde auf der ersten Seite nicht gefunden. "
                               "Stelle ihn im Schritt 2 ein, damit nichts Persönliches stehen bleibt.",
    "bereich|ausschluss_fehlt": "Die Stelle, die du ausschließen wolltest, wurde in diesem Bericht nicht gefunden. "
                                "Prüfe den Start-Text des Ausschlusses.",
    "bereich|ausschluss_mehrdeutig": "Der Start-Text des Ausschlusses steht mehrmals im Bericht, die App hat den "
                                     "ersten genommen. Prüfe, ob das stimmt.",
    "struktur|text_ausserhalb": "Hier steht Text außerhalb der Spalten, den die App nicht übernimmt. Prüfe, ob er zu "
                                "den Werten gehört.",
    "struktur|ignorierte_spalte": "Hier steht eine Zahl in einer Spalte, die du ausgeblendet hast. Prüfe, ob die "
                                  "Spalte wirklich wegfallen soll.",
    "struktur|ausserhalb_bereich": "Hier steht ein möglicher Messwert, der in keinem Bereich liegt. Gehört er zu den "
                                   "Ergebnissen, erweitere den Bereich.",
    "einheit|sammel": "In dieser Tabelle fehlt fast überall die Einheit. Steht sie im Wert, bestätige das, sonst lege "
                      "die Einheiten-Spalte fest.",
    "einheit|ungewoehnlich": "Diese Einheit ist für diesen Parameter ungewöhnlich. Vergleiche sie mit dem Original. "
                             "Druckt dein Labor sie immer so, bestätige das für die Vorlage.",
    "datum|probendatum": "Das Probendatum wurde nicht gefunden. Tippe im Bericht auf das Datum der Probenentnahme.",
    "datum|befunddatum": "Das Befunddatum wurde nicht gefunden. Tippe im Bericht darauf oder bestätige, dass es "
                         "fehlen darf.",
    "zuordnung|kein_geburtsdatum": "Im Bericht wurde kein Geburtsdatum erkannt. Tippe im Bericht darauf, damit die "
                                   "App prüfen kann, ob der richtige Kunde gewählt ist.",
    "grafik|format": "In dieser Grafik steht etwas, das wie ein Datum oder eine Nummer aussieht. Ist es eine "
                     "persönliche Angabe, deck die Stelle im Schritt 3 ab, sonst klicke „Passt so“.",
    "grafik|zu_viele": "Die Vorlage liefert aus diesem Bericht sehr viele Grafiken. Prüfe im Schritt 3, ob die "
                       "Grafik-Bereiche zu viel erfassen.",
}

# Without a rule key (value check points and older states): by kind.
_SAETZE_ART = {
    OCR_UNSICHER: "Die Texterkennung war bei diesem Feld unsicher. Vergleiche es mit dem Original.",
    ZEICHEN: "Dieser Wert ist keine lesbare Zahl. Vergleiche ihn mit dem Original.",
    EINHEIT: "Bei dieser Zeile fehlt die Einheit oder die App kennt sie nicht.",
    FLAG: "Wert und Markierung passen hier nicht zusammen. Vergleiche beides mit dem Original.",
    PLAUSIBEL: "Dieser Wert liegt weit außerhalb dessen, was bei diesem Parameter vorkommt. Vergleiche ihn mit dem "
               "Original, vielleicht wurde er falsch gelesen.",
    REFERENZ: "Der Referenzbereich ist anders als bisher bei diesem Labor. Vergleiche ihn mit dem Original.",
    FORMAT: "Hier steht vielleicht eine Angabe zur Person, z. B. eine Auftragsnummer oder ein Datum. Ist es eine, "
            "klick „Zeile weglassen“ oder korrigiere den Text. Sonst „Passt so“: Dann geht die Stelle so an Claude. "
            "Warum: Schon eine Nummer kann eine Person beim Labor eindeutig machen.",
    ECHTWERT: "Hier steht ein Name oder Datum aus den Kundendaten. Ändere den Text oder lass die Zeile weg. Ist es "
              "kein Kundendatum, akzeptiere es.",
    VOLLSTAENDIGKEIT: "In dieser Zeile fehlt ein Wert oder ein Parameter. Vergleiche sie mit dem Original.",
    ZUORDNUNG: "Das Geburtsdatum im Bericht passt nicht zum gewählten Kunden. Ist es der falsche Kunde, klick nicht "
               "„Passt so“: Entferne den Bericht hier und lies ihn beim richtigen Kunden ein. Warum: Die App sucht vor "
               "der Übergabe nur nach Name und Geburtsdatum des gewählten Kunden. Beim falschen Kunden bliebe der "
               "echte Name stehen und ginge an Claude. „Passt so“ nur, wenn das Datum falsch gelesen ist.",
    BEREICH: "Mit diesem Bereich der Vorlage stimmt etwas nicht. Prüfe die Grenzen im Schritt 3.",
    FARBE: "Die Farbe dieses Werts ist nicht eindeutig. Ist er rot markiert?",
    GRAFIK: "In dieser Grafik steht ein Name oder Datum aus den Kundendaten. So darf sie nicht an Claude: deck die "
            "Stelle im Schritt 3 ab oder nimm den Grafik-Bereich heraus. Ist es kein Kundendatum, akzeptiere es.",
    SCHLUSSPRUEFUNG: "Bei der letzten Kontrolle vor dem Schreiben hat die App noch Name oder Geburtsdatum deiner "
                     "Kundin/deines Kunden gefunden. Nichts wurde geschrieben. Was du tust: Such die Stelle unten in "
                     "„Das bekommt Claude“. Ist es ein Kundendatum, nimm sie über „Vorlage bearbeiten“ heraus. Ist es "
                     "keins, klick „Akzeptieren“. Warum: Sonst ginge der Name an Claude.",
    PROBENDATUM: _SAETZE["datum|probendatum"],
    BEFUNDDATUM: _SAETZE["datum|befunddatum"],
}


def _ohne_tabelle(regel: str) -> str:
    return regel.rsplit("|t", 1)[0] if pp._tabelle_von(regel) is not None else regel


def _schluessel(f: Fund) -> str | None:
    """Rule key without table index; older states without `regel` fall back to the kind."""
    if f.regel and f.regel.startswith("grafik|"):
        return re.sub(r"\|b\d+$", "", f.regel)  # without the section index
    if f.regel and f.regel.startswith(pp.EINHEIT_UNGEWOEHNLICH + "|"):
        return pp.EINHEIT_UNGEWOEHNLICH  # without the parameter id
    if f.regel and f.regel.startswith(pp.NAME_UNVOLLSTAENDIG + "|"):
        return pp.NAME_UNVOLLSTAENDIG  # without the name key
    if f.regel:
        return _ohne_tabelle(f.regel)
    if f.art == PROBENDATUM:
        return "datum|probendatum"
    if f.art == BEFUNDDATUM:
        return "datum|befunddatum"
    if f.art == ZUORDNUNG and "kein Geburtsdatum" in f.meldung:
        return "zuordnung|kein_geburtsdatum"
    return None


def satz(f: Fund) -> str:
    """One sentence: what is going on."""
    k = _schluessel(f)
    if k == pp.NAME_UNVOLLSTAENDIG:
        if f.vorschlag:
            return f"Der Name ist vielleicht abgeschnitten. Meintest du „{f.vorschlag}“?"
        return "Der Name ist vielleicht abgeschnitten. Vergleiche ihn mit dem Original."
    if k in _SAETZE:
        return _SAETZE[k]
    return _SAETZE_ART.get(f.art, GENERISCH)


def _knopf(aktion: str, text: str, schritt: int | None = None) -> dict:
    return {"aktion": aktion, "text": text, "schritt": schritt}


# Rule key -> (jump text, step, text of "accept in the template" or None)
_VORLAGEN_KNOEPFE = {
    "bereich|start_fehlt": ("Grenze im Schritt 3 anpassen", 3, "Passt so, gehört so"),
    "bereich|start_mehrdeutig": ("Grenze im Schritt 3 anpassen", 3, "Passt so, gehört so"),
    "bereich|ende_fehlt": ("Grenze im Schritt 3 anpassen", 3, "Passt so, gehört so"),
    "bereich|ende_in_zeile": ("Grenze im Schritt 3 anpassen", 3, "Passt so, gehört so"),
    "bereich|werte_nach_ende": ("Grenze im Schritt 3 anpassen", 3, "Passt so, gehört so"),
    "bereich|ausschluss_fehlt": ("Grenze im Schritt 3 anpassen", 3, "Passt so, gehört so"),
    "bereich|ausschluss_mehrdeutig": ("Grenze im Schritt 3 anpassen", 3, "Passt so, gehört so"),
    "bereich|briefkopf_fehlt": ("Kopf im Schritt 2 einstellen", 2, None),
    "struktur|text_ausserhalb": ("Spalten im Schritt 3 anpassen", 3, "Passt so, gehört nicht zu den Werten"),
    "struktur|ignorierte_spalte": ("Spalten im Schritt 3 anpassen", 3, "Passt so, gehört nicht zu den Werten"),
    "struktur|ausserhalb_bereich": ("Bereich im Schritt 3 erweitern", 3, "Passt so"),
    "einheit|sammel": ("Einheiten-Spalte im Schritt 3 festlegen", 3, "Passt so, Einheit steht im Wert"),
    "datum|probendatum": ("Datum im Schritt 4 antippen", 4, None),
    "datum|befunddatum": ("Datum im Schritt 4 antippen", 4, "Passt so"),
    "zuordnung|kein_geburtsdatum": ("Datum im Schritt 4 antippen", 4, None),
}


_KEIN_MESSWERT_ROLLEN = ("parameter", "wert", "einheit", "flag", "referenz")


def knoepfe(f: Fund) -> list[dict]:
    """Buttons in display order. `akzeptieren` (template) only if `akzeptierbar(f)`; `bestaetigen` (this report) for
    everything that is not hard; `akzeptieren_hart` (this report, only after confirmation) last for every hard one."""
    ergebnis = _knoepfe(f)
    if f.hart:
        ergebnis.append(_knopf("akzeptieren_hart", "Akzeptieren"))
    return ergebnis


def _knoepfe(f: Fund) -> list[dict]:
    if f.art == FARBE:
        return [_knopf("bestaetigen", "Passt so"), _knopf("korrigieren", "Korrigieren")]
    if f.art == SCHLUSSPRUEFUNG:
        return []
    if f.art == GRAFIK:
        # A hard point (customer value) is never confirmable with "Passt so"; a soft format hit can be accepted for the lab.
        k = _schluessel(f)
        sprung = ("Grafik-Bereiche im Schritt 3 prüfen" if k == "grafik|zu_viele"
                  else "Stelle im Schritt 3 abdecken")
        ergebnis = [_knopf("sprung", sprung, 3)]
        if pp.akzeptierbar(f):
            ergebnis.append(_knopf("akzeptieren", "Passt so, gehört so"))
        if not f.hart:
            ergebnis.append(_knopf("bestaetigen", "Passt so"))
        return ergebnis
    ergebnis: list[dict] = []
    k = _schluessel(f)
    if k in _VORLAGEN_KNOEPFE:
        text, schritt, akzeptiert = _VORLAGEN_KNOEPFE[k]
        ergebnis.append(_knopf("sprung", text, schritt))
        if akzeptiert and pp.akzeptierbar(f):
            ergebnis.append(_knopf("akzeptieren", akzeptiert))
    elif k in (pp.EINHEIT_UNGEWOEHNLICH, pp.NAME_UNVOLLSTAENDIG) and pp.akzeptierbar(f):
        ergebnis.append(_knopf("akzeptieren", "Passt so, gehört so bei diesem Labor"))
    if not f.hart:
        ergebnis.append(_knopf("bestaetigen", "Passt so"))
    if f.zeile is not None and f.rolle:
        ergebnis.append(_knopf("korrigieren", "Korrigieren"))
    if f.zeile is not None:
        ergebnis.append(_knopf("zeile_weg", "Zeile weglassen"))
        if not f.hart and f.rolle in _KEIN_MESSWERT_ROLLEN:
            ergebnis.append({"aktion": "kein_messwert", "text": "Ist kein Messwert"})
        ergebnis.append(_knopf("hinweis_weg", "Hinweis weglassen"))
    return ergebnis
