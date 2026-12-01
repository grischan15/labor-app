"""Erzeugt synthetische Laborberichte (Text-PDF + simulierter Scan) mit Wahrheitsdatei und Vorlagen.

Aufruf (in apps/labor-app):
  uv run python scripts/synth_berichte.py          # nur labor_c / labor_d / labor_e (+ wahrheit.json ergaenzen)
  uv run python scripts/synth_berichte.py alle     # zusaetzlich labor_a / labor_b neu erzeugen
  uv run python scripts/synth_berichte.py nur_e    # nur labor_e
  uv run python scripts/synth_berichte.py nur_f    # nur labor_f / labor_f_verschoben / labor_f_scan
(reportlab bettet Zeitstempel ein: "alle" aendert daher die bereits committeten PDFs.)
Alle Personen, Adressen und Nummern sind frei erfunden.
"""
import json
import random
import sys
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas

ZIEL = Path(__file__).resolve().parents[3] / "50_testdaten" / "synthetisch"
B, H = A4  # 595.27 x 841.89 pt

ERIKA = {"vorname": "Erika", "nachname": "Musterfrau", "geburtsdatum": "1981-08-12", "geschlecht": "w"}
MAX = {"vorname": "Max", "nachname": "Testmann", "geburtsdatum": "1975-02-03", "geschlecht": "m"}

# (parameter, wert, einheit, referenz, flag)
BASIS = [
    ("Haemoglobin", "13.1", "g/dl", "12.0 - 16.0", ""),
    ("Leukozyten", "11.2", "G/l", "4.0 - 10.0", "H"),
    ("Ferritin", "18", "µg/l", "30 - 300", "L"),
    ("Glucose", "92", "mg/dl", "70 - 100", ""),
    ("TSH", "2.10", "mU/l", "0.27 - 4.20", ""),
]
GROSS_EXTRA = [
    ("Cholesterin", "232", "mg/dl", "< 200", "H"),
    ("HDL-Cholesterin", "58", "mg/dl", "> 40", ""),
    ("Vitamin B12", "412", "pg/ml", "197 - 771", ""),
    ("Folsaeure", "9.8", "ng/ml", "> 3.9", ""),
    ("Kreatinin", "0.91", "mg/dl", "0.50 - 1.10", ""),
    ("Natrium", "139", "mmol/l", "136 - 145", ""),
    ("Kalium", "4.4", "mmol/l", "3.5 - 5.1", ""),
    ("Vitamin D (25-OH)", "21", "ng/ml", "30 - 100", "L"),
]
# (parameter, methode, flag, wert, einheit, referenz, vorwert)
B_ZEILEN = [
    ("Leukozyten", "DZ", "", "8.0", "Tsnd/µl", "3.8 - 10.8", "9.2/25.04.24"),
    ("Erythrozyten", "IMP", "", "4.87", "Mio./µl", "4.4 - 5.6", "5.19/25.04.24"),
    ("MCHC", "BER", "+", "35.5", "g/dl", "32 - 35", "34.5/25.04.24"),
    ("Lymphozyten", "DZ", "-", "17.2", "%", "19 - 46", "25.9/25.04.24"),
    ("Glucose", "PHOT", "+", "112", "mg/dl", "74 - 100", "114/25.04.24"),
    ("Natrium", "ISE", "", "142", "mmol/l", "136 - 147", "139/25.04.24"),
]
KOMMENTAR_A = "Hinweis: Ferritin unter Referenz, Kontrolle in 8 Wochen empfohlen."
KOMMENTAR_A_DATUM = "Wiederholung am 01.06.2025 empfohlen."
KOMMENTAR_B = "Serum leicht haemolytisch. Analyse moeglicherweise beeinflusst."
BEURTEILUNG_A = ["Eisenspeicher erniedrigt bei normalem Haemoglobin.",
                 "Vitamin D unter dem Zielbereich, Supplementierung erwaegen."]

A_X = {"parameter": 50, "wert": 230, "einheit": 310, "referenz": 380, "vorwert": 490}
A_GRENZEN = [("parameter", 40, 222), ("wert", 222, 302), ("einheit", 302, 372),
             ("referenz", 372, 482), ("vorwert", 482, 560)]
B_X = {"parameter": 50, "methode": 235, "flag": 285, "wert": 300, "referenz": 390, "vorwert": 490}
B_GRENZEN = [("parameter", 40, 228), ("ignorieren", 228, 280), ("flag", 280, 296),
             ("wert", 296, 382), ("referenz", 382, 482), ("vorwert", 482, 560)]


def _kopf_a(c, kunde, profil):
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, H - 50, "Laborgemeinschaft Nordstadt")
    c.setFont("Helvetica", 9)
    c.drawString(50, H - 64, "Am Fiktivpark 3, 12345 Beispielstadt, Telefon 0123-456789")
    c.drawString(400, H - 50, profil)
    c.setFont("Helvetica", 10)
    gd = kunde["geburtsdatum"].split("-")
    for x, y, t in ((50, 95, "Patient:"), (130, 95, f"{kunde['nachname'].upper()}, {kunde['vorname']}"),
                    (50, 110, "Geb.-Datum:"), (130, 110, f"{gd[2]}.{gd[1]}.{gd[0]}"),
                    (50, 125, "Anschrift:"), (130, 125, "Fiktivweg 7, 54321 Musterdorf"),
                    (330, 95, "Entnahme:"), (410, 95, "14.03.2025 08:15"),
                    (330, 110, "Auftrag Nr.:"), (410, 110, "A-77881234"),
                    (330, 125, "Vers.-Nr.:"), (410, 125, "Z987654321")):
        c.drawString(x, H - y, t)
    c.drawString(50, H - 140, "Einsender: Praxis Dr. med. Paula Probe, Testallee 1, 11111 Irgendwo")
    c.setFont("Helvetica-Bold", 10)
    for rolle, titel in (("parameter", "Untersuchung"), ("wert", "Ergebnis"), ("einheit", "Einheit"),
                         ("referenz", "Referenzbereich"), ("vorwert", "Vorwert")):
        c.drawString(A_X[rolle], H - 170, titel)
    c.line(40, H - 175, 560, H - 175)


def _fuss_a(c, seite, seiten):
    c.setFont("Helvetica", 8)
    c.line(40, 70, 560, 70)
    c.drawString(50, 58, "Laborgemeinschaft Nordstadt GmbH - Geschaeftsfuehrung Dr. Hans Fiktiv")
    c.drawString(480, 58, f"Seite {seite} / {seiten}")


def _kommentar(c, y, text):
    c.setFont("Helvetica-Oblique", 9)
    c.drawString(A_X["parameter"] + 10, y, text)
    c.setFont("Helvetica", 10)
    return y - 18


def labor_a(datei, kunde, profil, zeilen, seitenumbruch_nach=None, beurteilung=None):
    c = canvas.Canvas(str(datei), pagesize=A4)
    seiten = 2 if seitenumbruch_nach else 1
    seite = 1
    _kopf_a(c, kunde, profil)
    y = H - 195
    c.setFont("Helvetica", 10)
    for i, (p, w, e, r, f) in enumerate(zeilen):
        if seitenumbruch_nach is not None and i == seitenumbruch_nach:
            _fuss_a(c, seite, seiten)
            c.showPage()
            seite += 1
            _kopf_a(c, kunde, profil)
            y = H - 195
            c.setFont("Helvetica", 10)
        c.drawString(A_X["parameter"], y, p)
        c.drawString(A_X["wert"], y, f"{f} {w}" if f else w)
        c.drawString(A_X["einheit"], y, e)
        c.drawString(A_X["referenz"], y, r)
        y -= 18
        if p == "Ferritin":
            y = _kommentar(c, y, KOMMENTAR_A)
        if p == "Vitamin D (25-OH)":
            y = _kommentar(c, y, KOMMENTAR_A_DATUM)
    if beurteilung:
        c.setFont("Helvetica-Bold", 11)
        c.drawString(50, y - 10, "Beurteilung")
        c.setFont("Helvetica", 10)
        for zeile in beurteilung:
            y -= 16
            c.drawString(50, y - 10, zeile)
        y -= 16
    c.setFont("Helvetica", 9)
    c.drawString(50, y - 20, "Befund freigegeben von Dr. med. Ute Erfunden, Fachaerztin fuer Laboratoriumsmedizin")
    _fuss_a(c, seite, seiten)
    c.save()


def labor_b(datei, kunde):
    c = canvas.Canvas(str(datei), pagesize=A4)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(330, H - 50, "Praxislabor Suedhang")
    c.setFont("Helvetica", 9)
    c.drawString(50, H - 90, "Praxis Dr. med. Karl Ausgedacht")
    c.drawString(50, H - 102, "Erfundene Strasse 9, 22222 Nirgendwo")
    c.setFont("Helvetica", 10)
    for i, (label, wert) in enumerate((
        ("Patient:", f"{kunde['vorname'].upper()} {kunde['nachname'].upper()}"),
        ("Geburtsdatum:", ".".join(reversed(kunde["geburtsdatum"].split("-")))),
        ("Geschlecht:", "maennlich" if kunde["geschlecht"] == "m" else "weiblich"),
        ("Labornummer", "076000111"),
        ("Probenahme:", "20.10.2025"),
    )):
        c.drawString(330, H - 90 - 14 * i, label)
        c.drawString(420, H - 90 - 14 * i, wert)
    c.drawString(50, H - 190, "LANR: 123456789")
    for rolle, titel in (("methode", "Methode"), ("wert", "Ergebnis"), ("referenz", "Referenzbereich"),
                         ("vorwert", "Vorwert")):
        c.drawString(B_X[rolle], H - 190, titel)
    c.line(40, H - 196, 560, H - 196)
    y = H - 215
    for p, m, f, w, e, r, v in B_ZEILEN:
        c.setFont("Helvetica", 10)
        c.drawString(B_X["parameter"], y, p)
        c.setFont("Helvetica-Oblique", 9)
        c.drawString(B_X["methode"], y, m)
        c.setFont("Helvetica", 10)
        if f:
            c.drawString(B_X["flag"], y, f)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(B_X["wert"], y, w)
        c.setFont("Helvetica", 10)
        c.drawString(B_X["wert"] + c.stringWidth(w, "Helvetica-Bold", 10) + 4, y, e)
        c.drawString(B_X["referenz"], y, r)
        c.drawString(B_X["vorwert"], y, v)
        y -= 18
        if p == "Natrium":
            c.setFont("Courier", 9)
            c.drawString(B_X["parameter"] + 15, y, KOMMENTAR_B)
            y -= 18
    c.setFont("Helvetica", 9)
    c.drawString(50, 90, "* wird als Fremdleistung berichtet")
    c.drawString(50, 76, "Praxislabor Suedhang MVZ GmbH - Aerztliche Leitung Prof. Dr. Erna Beispiel")
    c.save()


def scan_simulieren(quelle: Path, ziel: Path, seed: int) -> None:
    rnd = random.Random(seed)
    rng = np.random.default_rng(seed)
    pdf = pdfium.PdfDocument(str(quelle))
    bilder = []
    for seite in pdf:
        img = seite.render(scale=200 / 72).to_pil().convert("L")
        img = img.rotate(rnd.uniform(-0.8, 0.8), expand=False, fillcolor=255)
        arr = np.asarray(img).astype(np.int16)
        arr = arr + rng.normal(0, 12, arr.shape).astype(np.int16)
        arr = np.clip(arr * 0.92 + 10, 0, 255).astype(np.uint8)
        bilder.append(Image.fromarray(arr).convert("RGB"))
    pdf.close()
    bilder[0].save(ziel, "PDF", save_all=True, append_images=bilder[1:], resolution=200.0)


def _grenzen(grenzen):
    return [{"rolle": r, "x0": round(a / B, 4), "x1": round(b / B, 4)} for r, a, b in grenzen]


# ---------------------------------------------------------------- labor_c / labor_d
LENA = {"vorname": "Lena", "nachname": "Hartberg", "geburtsdatum": "1990-05-27", "geschlecht": "w"}
PAULA = {"vorname": "Paula", "nachname": "Wendland", "geburtsdatum": "1968-11-04", "geschlecht": "w"}

C_X = {"parameter": 40, "wert": 300, "flag": 346, "einheit": 370, "referenz": 440}
C_GRENZEN = [("parameter", 30, 292), ("wert", 292, 342), ("flag", 342, 366), ("einheit", 366, 432),
             ("referenz", 432, 560)]
C_ZEICHEN = 5.4  # Courier 9 pt: character width
C_GRUPPEN = [
    ("Eisenstoffwechsel", [
        {"name": "Ferritin", "marke": "°", "methode": "CLIA", "wert": "18", "flag": "L", "einheit": "µg/l",
         "ref": ("22.9 -", "53.3"),
         "kommentar": ["Speichereisen erniedrigt.",
                       "Kontrolle in 8 Wochen empfohlen, ggf. Eisenzufuhr und Ursachen pruefen."]},
        {"name": "Transferrinsaettigung", "marke": "°°", "methode": "Photometrie", "wert": "31",
         "flag": "", "einheit": "%", "ref": ("20 - 45",), "kommentar": ["Im Normbereich."]},
    ]),
    ("Vitamine", [
        {"name": "25-OH-Vitamin D", "marke": "°", "methode": "CLIA", "wert": "21", "flag": "L",
         "einheit": "ng/ml", "ref": ("30 - 100",),
         "kommentar": ["Unterhalb des Zielbereichs.", "Saisonale Schwankung moeglich (Herbstprobe).",
                       "Siehe Beurteilung der behandelnden Praxis."]},
        {"name": "Holotranscobalamin", "marke": "°°", "methode": "ECLIA", "wert": "-folgt-", "flag": "",
         "einheit": "pmol/l", "ref": (">", "2.5"), "kommentar": ["Ergebnis wird nachgereicht."]},
    ]),
    ("Schilddruese", [
        {"name": "TSH", "marke": "°", "methode": "CLIA", "wert": "2.10", "flag": "", "einheit": "mU/l",
         "ref": ("0.27 - 4.20",),
         "kommentar": ["Euthyreote Stoffwechsellage.", "Kein Hinweis auf eine Funktionsstoerung."]},
        {"name": "fT4", "marke": "°°", "methode": "CLIA", "wert": "1.2", "flag": "", "einheit": "ng/dl",
         "ref": ("0.93 - 1.70",), "kommentar": ["Unauffaellig."]},
    ]),
]


def labor_c(datei, kunde):
    c = canvas.Canvas(str(datei), pagesize=A4, invariant=1)
    c.setFont("Courier-Bold", 12)
    c.drawString(40, H - 50, "Institut fuer Fiktivdiagnostik Beispielstadt")
    c.setFont("Courier", 9)
    c.drawString(40, H - 64, "Zum Testweg 2, 99999 Beispielstadt")
    gd = kunde["geburtsdatum"].split("-")
    for x, y, t in ((40, 95, "Patient:"), (120, 95, f"{kunde['nachname'].upper()}, {kunde['vorname']}"),
                    (40, 107, "Geb.-Datum:"), (120, 107, f"{gd[2]}.{gd[1]}.{gd[0]}"),
                    (40, 119, "Anschrift:"), (120, 119, "Beispielgasse 4, 65432 Fiktivhausen"),
                    (330, 95, "Entnahme:"), (410, 95, "13.10.2026"),
                    (330, 107, "Auftrag Nr.:"), (410, 107, "K-2026-55123")):
        c.drawString(x, H - y, t)
    for rolle, titel in (("parameter", "Untersuchung"), ("wert", "Ergebnis"), ("einheit", "Einheit"),
                         ("referenz", "Referenzbereich*")):
        c.drawString(C_X[rolle], H - 170, titel)
    c.line(40, H - 175, 560, H - 175)
    y = H - 195
    for gruppe, rows in C_GRUPPEN:
        c.setFont("Courier-Bold", 9)
        c.drawString(40, y, gruppe)
        y -= 16
        for r in rows:
            c.setFont("Courier", 9)
            name = r["name"] + r["marke"]
            c.drawString(C_X["parameter"], y, name)
            c.drawString(C_X["parameter"] + len(name) * C_ZEICHEN + 42, y, f"({r['methode']})")
            c.drawString(C_X["wert"], y, r["wert"])
            if r["flag"]:
                c.drawString(C_X["flag"], y, r["flag"])
            c.drawString(C_X["einheit"], y, r["einheit"])
            x = C_X["referenz"]
            for teil in r["ref"]:
                c.drawString(x, y, teil)
                x += c.stringWidth(teil, "Courier", 9) + 6
            y -= 12
            c.setFont("Courier-Oblique", 9)
            for zeile in r["kommentar"]:
                c.drawString(C_X["parameter"] + 28, y, zeile)
                y -= 11
            y -= 7
        y -= 6
    c.setFont("Courier", 9)
    c.drawString(40, y - 14, "Dieser Befund wurde freigegeben von Fr. Erika Erfunden")
    c.drawString(40, y - 34, "Fiktivstadt, den 13.10.26")
    c.drawString(250, y - 34, "10:17")
    c.setFont("Courier", 8)
    c.line(40, 70, 560, 70)
    c.drawString(40, 60, "* Referenzbereiche gelten fuer Erwachsene.")
    c.drawString(40, 50, "° akkreditiertes Verfahren   °° Fremdleistung im Unterauftrag")
    c.drawString(40, 40, "Institut fuer Fiktivdiagnostik Beispielstadt GmbH")
    c.save()


D_GRUPPEN = [  # pages 3-5: two groups with 5 results each
    ("Mikrobiom-Vielfalt", [("Shannon-Index", "3.4", "Index", "3.0 - 4.5"), ("Simpson-Index", "0.88", "Index", "0.85 - 0.95"),
                            ("Artenreichtum", "212", "Taxa", "180 - 320"), ("Firmicutes", "52", "%", "40 - 60"),
                            ("Bacteroidetes", "38", "%", "30 - 50")]),
    ("Leitkeime", [("Faecalibacterium prausnitzii", "11.2", "%", "8 - 15"), ("Akkermansia muciniphila", "0.4", "%", "1 - 5"),
                   ("Bifidobacterium", "4.1", "%", "2 - 8"), ("Lactobacillus", "0.9", "%", "0.5 - 3"),
                   ("Escherichia coli", "7.5", "log KbE/g", "6 - 9")]),
    ("Entzuendungsmarker", [("Calprotectin", "38", "mg/kg", "0 - 50"), ("Lactoferrin", "2.1", "µg/g", "0 - 7"),
                            ("Alpha-1-Antitrypsin", "0.4", "mg/g", "0 - 0.6"), ("Eosinophiles Protein X", "0.9", "µg/g", "0 - 2.3"),
                            ("Zonulin", "62", "ng/ml", "0 - 107")]),
    ("Verdauungsfunktion", [("Pankreas-Elastase", "412", "µg/g", "200 - 800"), ("Chymotrypsin", "9.8", "U/g", "6 - 20"),
                            ("Gallensaeuren", "1.8", "µmol/g", "0.5 - 3.0"), ("Fett gesamt", "4.2", "g/100g", "0 - 6"),
                            ("Stuhl-pH", "6.4", "pH", "5.8 - 7.0")]),
    ("Kurzkettige Fettsaeuren", [("Butyrat", "14.6", "mmol/kg", "11 - 24"), ("Propionat", "17.2", "mmol/kg", "10 - 26"),
                                 ("Acetat", "41.0", "mmol/kg", "35 - 70"), ("Valeriansaeure", "1.9", "mmol/kg", "0.5 - 3"),
                                 ("Gesamt-SCFA", "74.7", "mmol/kg", "60 - 110")]),
    ("Pilze und Parasiten", [("Candida albicans", "1.2", "log KbE/g", "0 - 3"), ("Candida glabrata", "0.0", "log KbE/g", "0 - 2"),
                             ("Blastocystis", "0", "Kopien", "0 - 0"), ("Giardia lamblia", "0", "Kopien", "0 - 0"),
                             ("Dientamoeba fragilis", "0", "Kopien", "0 - 0")]),
]
D_X = {"parameter": 50, "wert": 250, "einheit": 330, "referenz": 420}
D_GRENZEN = [("parameter", 40, 240), ("wert", 240, 320), ("einheit", 320, 410), ("referenz", 410, 560)]
# headings of the prose pages 2 and 6-14 (page 6 = end anchor of the table)
D_PROSA_TITEL = {2: "Hintergrund zur Analyse", 6: "Einordnung der Ergebnisse", 7: "Vielfalt und Stabilitaet",
                 8: "Leitkeime im Detail", 9: "Kurzkettige Fettsaeuren", 10: "Entzuendung und Barriere",
                 11: "Verdauungsleistung", 12: "Ernaehrung und Mikrobiom", 13: "Stress und Darm-Hirn-Achse",
                 14: "Verlaufskontrolle"}
D_SAETZE = [
    "Die Zusammensetzung der Darmflora aendert sich im Verlauf von Wochen und Monaten und haengt stark von der Ernaehrung ab.",
    "In der vorliegenden Probe lag der Anteil dieser Gruppe bei {a} Prozent, der Zielbereich reicht von {b} bis {c} Prozent.",
    "Eine einzelne Messung bildet nur einen Moment ab und sollte nie allein zur Bewertung herangezogen werden.",
    "Nach etwa {a} Wochen veraendern sich viele Leitkeime messbar, wenn die Ballaststoffzufuhr auf mindestens {c} Gramm pro Tag steigt.",
    "Die Ergebnisse sind als Orientierung gedacht und ersetzen keine aerztliche Diagnose.",
    "Auffaellig war ein Wert von {a}.{b} im Vergleich zu einem Richtwert von {c}.0 in der Referenzgruppe.",
    "Gaerungsprodukte entstehen vor allem im Dickdarm und liefern Energie fuer die Zellen der Darmschleimhaut.",
    "Bei {a} von {c} untersuchten Markern lag das Ergebnis innerhalb des angegebenen Bereichs.",
    "Faerbung, Konsistenz und Geruch der Probe wurden bei der Aufbereitung dokumentiert und nicht beanstandet.",
    "Schwankungen von bis zu {a}{b} Prozent zwischen zwei Messungen sind methodisch bedingt und nicht ungewoehnlich.",
    "Ein regelmaessiger Rhythmus aus Essen, Bewegung und Schlaf unterstuetzt die Stabilitaet der Mikrobiota.",
    "Die Probe wurde innerhalb von {c} Stunden nach der Entnahme im Labor aufbereitet und gekuehlt gelagert.",
    "Antibiotika koennen die Vielfalt fuer {a} bis {c} Monate deutlich verringern, bevor sie sich wieder erholt.",
    "Fermentierte Lebensmittel wie Sauerkraut oder Joghurt bringen lebende Kulturen mit, die aber selten dauerhaft ansiedeln.",
    "Der Messbereich des Verfahrens liegt zwischen {a} und {c}00 Kopien pro Gramm Stuhl.",
    "Stress wirkt ueber Nervenbahnen und Botenstoffe auf die Darmbewegung und die Zusammensetzung der Flora.",
    "Zur Kontrolle empfiehlt sich eine zweite Analyse nach {c} bis {a}{b} Wochen unter gleichen Bedingungen.",
    "Pflanzliche Vielfalt, also moeglichst viele verschiedene Gemuese, Huelsenfruechte und Vollkornprodukte, faerbt die Bilanz positiv.",
    "Die Referenzbereiche stammen aus einer Vergleichsgruppe gesunder Erwachsener im Alter von {a}{b} bis {c}0 Jahren.",
    "Einzelne Keime sind weder gut noch schlecht, entscheidend ist das Zusammenspiel der gesamten Gemeinschaft.",
    "Eine auffaellige Abweichung bedeutet nicht zwingend eine Erkrankung, sondern ist ein Anlass zum Nachfragen.",
    "Bitte besprich die Ergebnisse mit deiner Beraterin, bevor du Nahrungsergaenzungsmittel veraenderst.",
    "Das Verhaeltnis der beiden grossen Gruppen lag bei {a}.{b} zu 1 und damit nahe am Mittelwert von {c}.0.",
    "Wasser, Bewegung und ausreichend Schlaf sind einfache Hebel, die sich ueber {c} Wochen hinweg bemerkbar machen.",
]
D_KERN = [  # short key sentences, each drawn on its own single line
    "Der Shannon-Index liegt bei {a}.{b} und damit im mittleren Bereich.",
    "Die Probe wurde {c} Stunden nach der Entnahme aufbereitet.",
    "Bei {a} von {c} Markern liegt das Ergebnis im Referenzbereich.",
    "Butyrat bildende Bakterien machen {a}.{b} Prozent der Flora aus.",
    "Eine Kontrolle nach {c} Wochen ist sinnvoll.",
    "Der Messbereich reicht von {a} bis {c}00 Kopien pro Gramm.",
    "Die Verdauungsleistung war in {a} von {c} Tests unauffaellig.",
    "Die Referenzgruppe umfasst {a}{b}0 gesunde Erwachsene.",
    "Der naechste Termin liegt in {c} Wochen.",
    "Weitere Hinweise folgen im Gespraech nach {a} Tagen.",
]
INTRO_D = [
    ["Dieser Bericht fasst die Ergebnisse deiner Stuhluntersuchung zusammen.",
     "Er beschreibt die Zusammensetzung der Darmflora und einige Marker der Verdauung."],
    ["Die Auswertung erfolgte mit einem molekularbiologischen Verfahren an einer einzelnen Probe.",
     "Alle Angaben beziehen sich auf den Zeitpunkt der Entnahme."],
    ["Die folgenden Seiten enthalten Messwerte, Erlaeuterungen und Hinweise zur Einordnung.",
     "Sie sind als Grundlage fuer ein Gespraech gedacht und nicht als Diagnose."],
]


def _d_fuss(c, seite, kunde):
    c.setFont("Helvetica", 8)
    c.line(40, 45, 560, 45)
    c.drawString(50, 32, f"Seite {seite} von 15 · {kunde['vorname']} {kunde['nachname']}")


def _d_absaetze(seite, anzahl=6):
    """Deterministic prose: list of paragraphs, each a list of whole sentences."""
    absaetze, n = [], len(D_SAETZE)
    for k in range(anzahl):
        saetze = []
        for j in range(4):
            i = k * 4 + j
            saetze.append(D_SAETZE[(seite * 5 + i * 3) % n].format(
                a=(seite + i) % 7 + 2, b=(seite * 2 + i) % 9 + 1, c=(seite + i * 2) % 8 + 4))
        absaetze.append(saetze)
    return absaetze


def _d_absatz_zeichnen(c, y, saetze):
    for zeile in simpleSplit(" ".join(saetze), "Helvetica", 10, 495):
        c.drawString(50, y, zeile)
        y -= 14
    return y - 10


def labor_d(datei, kunde):
    """15 pages: p1 cover, p2 prose, p3-5 tables without header words, p6-14 prose, p15 graphic only."""
    c = canvas.Canvas(str(datei), pagesize=A4, invariant=1)
    gd = ".".join(reversed(kunde["geburtsdatum"].split("-")))
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, H - 45, "Beispiellabor Darmanalytik")
    c.setFont("Helvetica", 10)
    for i, (label, wert) in enumerate((("Name:", f"{kunde['vorname']} {kunde['nachname']}"), ("Geb.:", gd),
                                       ("Anschrift:", "Probeweg 12"), ("", "10101 Musterhausen"),
                                       ("Probenahme:", "02.10.2026"), ("Auftrag:", "D-2026-40817"))):
        if label:
            c.drawString(50, H - 85 - 14 * i, label)
        c.drawString(125, H - 85 - 14 * i, wert)
    y = H - 205
    for saetze in INTRO_D:
        y = _d_absatz_zeichnen(c, y, saetze)
    _d_fuss(c, 1, kunde)
    c.showPage()
    prosa = {}
    for seite in range(2, 15):
        if 3 <= seite <= 5:
            idx = (seite - 3) * 2
            y = H - 80
            for gruppe, rows in D_GRUPPEN[idx:idx + 2]:
                c.setFont("Helvetica-Bold", 11)
                c.drawString(50, y, gruppe)
                y -= 22
                c.setFont("Helvetica", 10)
                for p, w, e, r in rows:
                    for rolle, t in (("parameter", p), ("wert", w), ("einheit", e), ("referenz", r)):
                        c.drawString(D_X[rolle], y, t)
                    y -= 22
                y -= 20
        else:
            c.setFont("Helvetica-Bold", 13)
            c.drawString(50, H - 70, D_PROSA_TITEL[seite])
            c.setFont("Helvetica", 10)
            kern = D_KERN[seite % len(D_KERN)].format(a=seite % 7 + 2, b=seite % 9 + 1, c=seite % 8 + 4)
            c.drawString(50, H - 100, kern)
            prosa[seite] = [[kern]] + _d_absaetze(seite)
            y = H - 124
            for saetze in prosa[seite][1:]:
                y = _d_absatz_zeichnen(c, y, saetze)
        _d_fuss(c, seite, kunde)
        c.showPage()
    # page 15: graphic only (axes and bars), no text and no footer
    c.setLineWidth(1)
    c.line(80, 200, 80, 650)
    c.line(80, 200, 520, 200)
    for i, hoehe in enumerate((120, 210, 90, 300, 160, 250)):
        c.rect(110 + i * 65, 200, 40, hoehe, stroke=1, fill=0)
    c.save()
    return prosa


# ---------------------------------------------------------------- labor_e
JONAS = {"vorname": "Jonas", "nachname": "Fiktivberg", "geburtsdatum": "1985-09-21", "geschlecht": "m"}
E_LABOR = "Fiktivlabor Ostufer"
E_X = {"parameter": 50, "wert": 230, "einheit": 310, "referenz": 380}
E_GRENZEN = [("parameter", 40, 222), ("wert", 222, 302), ("einheit", 302, 372), ("referenz", 372, 560)]
# (parameter, wert, einheit, referenz) per page (1-based); pages 3 and 5 hold no table
E_ZEILEN = {
    1: [("Haemoglobin", "14.2", "g/dl", "13.5 - 17.5"), ("Leukozyten", "6.1", "G/l", "4.0 - 10.0"),
        ("Thrombozyten", "245", "G/l", "150 - 400"), ("Ferritin", "96", "µg/l", "30 - 400"),
        ("Glucose", "88", "mg/dl", "70 - 100"), ("HbA1c", "5.3", "%", "4.0 - 6.0"),
        ("Kreatinin", "0.98", "mg/dl", "0.70 - 1.20"), ("Harnsaeure", "6.4", "mg/dl", "3.4 - 7.0")],
    2: [("Natrium", "141", "mmol/l", "136 - 145"), ("Kalium", "4.2", "mmol/l", "3.5 - 5.1"),
        ("Calcium", "2.38", "mmol/l", "2.15 - 2.55"), ("Magnesium", "0.84", "mmol/l", "0.70 - 1.05"),
        ("Zink", "82", "µg/dl", "70 - 120"), ("Selen", "98", "µg/l", "74 - 139")],
    4: [("TSH", "1.85", "mU/l", "0.27 - 4.20"), ("fT3", "3.4", "pg/ml", "2.0 - 4.4"),
        ("fT4", "1.25", "ng/dl", "0.93 - 1.70"), ("Vitamin B12", "520", "pg/ml", "197 - 771"),
        ("Vitamin D (25-OH)", "34", "ng/ml", "30 - 100")],
}
E_KOPF_ERSTE = (110, 0.18)  # top of the "Patient:" label on page 1 (pt from the top), header line (page fraction)
E_KOPF_FOLGE = (65, 0.095)  # same for the short header of pages 3 and 5
E_ABBILDUNG = "Abbildung 1: Verlauf ausgewaehlter Messwerte"
E_INTERPRETATION = [
    ["Die Blutbildwerte liegen im Referenzbereich, ein Hinweis auf eine Anaemie besteht nicht.",
     "Der Eisenspeicher ist ausreichend gefuellt."],
    ["Die Mineralstoffe sind ausgeglichen, Zink und Selen liegen im unteren Drittel des Bereichs.",
     "Eine Kontrolle in einigen Monaten ist sinnvoll."],
    ["Die Schilddruesenwerte sind unauffaellig.",
     "Vitamin D liegt knapp ueber der unteren Grenze des Zielbereichs."],
]
E_PRODUKTE = ["Die folgenden Hinweise stammen aus dem Produktkatalog des Labors.",
              "Sie sind keine Verordnung und ersetzen kein Gespraech."]


def _e_y0(top: float, groesse: float) -> float:
    """y0 (page fraction) of a Helvetica text line drawn with its baseline `top` pt below the page top."""
    return round((top - 0.793 * groesse) / H, 4)


def _e_kopf_erste(c, kunde):
    gd = ".".join(reversed(kunde["geburtsdatum"].split("-")))
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, H - 45, E_LABOR)
    c.setFont("Helvetica", 9)
    c.drawString(50, H - 60, "Ostuferweg 5, 33333 Erfundenstadt")
    c.drawString(50, H - 78, "Einsender: Praxis Dr. med. Rita Ausgedacht, Probestrasse 8, 44444 Nirgendwo")
    c.setFont("Helvetica", 10)
    top = E_KOPF_ERSTE[0]
    for x, y, t in ((50, top, "Patient:"), (130, top, f"{kunde['nachname'].upper()}, {kunde['vorname']}"),
                    (50, top + 14, "geb.:"), (130, top + 14, gd),
                    (50, top + 28, "Auftrag:"), (130, top + 28, "E-2026-31415"),
                    (330, top, "Entnahme:"), (410, top, "05.10.2026")):
        c.drawString(x, H - y, t)
    c.line(40, H - 150, 560, H - 150)


def _e_kopf_folge(c, kunde):
    gd = ".".join(reversed(kunde["geburtsdatum"].split("-")))
    c.setFont("Helvetica-Bold", 12)
    c.drawString(50, H - 45, E_LABOR)
    c.setFont("Helvetica", 10)
    top = E_KOPF_FOLGE[0]
    for x, t in ((50, "Patient:"), (130, f"{kunde['nachname'].upper()}, {kunde['vorname']}"), (330, "geb.:"),
                 (380, gd)):
        c.drawString(x, H - top, t)
    c.line(40, H - 75, 560, H - 75)


def _e_tabelle(c, top, zeilen):
    c.setFont("Helvetica-Bold", 10)
    for rolle, titel in (("parameter", "Untersuchung"), ("wert", "Ergebnis"), ("einheit", "Einheit"),
                         ("referenz", "Referenz")):
        c.drawString(E_X[rolle], H - top, titel)
    c.line(40, H - top - 5, 560, H - top - 5)
    c.setFont("Helvetica", 10)
    top += 22
    for p, w, e, r in zeilen:
        for rolle, t in (("parameter", p), ("wert", w), ("einheit", e), ("referenz", r)):
            c.drawString(E_X[rolle], H - top, t)
        top += 18
    return top


def _e_fuss(c, seite):
    c.setFont("Helvetica", 8)
    c.line(40, 70, 560, 70)
    c.drawString(50, 58, f"{E_LABOR} GmbH - Ostuferweg 5, 33333 Erfundenstadt")
    c.drawString(480, 58, f"Seite {seite} / 5")


def labor_e(datei, kunde):
    """5 pages: p1 big header + table, p2 table up to the top (no header), p3 short header + graphic only, p4 table
    up to the top + interpretation text, p5 short header + product text. Pages 1-2 and 4 share the table header."""
    c = canvas.Canvas(str(datei), pagesize=A4, invariant=1)
    _e_kopf_erste(c, kunde)
    _e_tabelle(c, 175, E_ZEILEN[1])
    _e_fuss(c, 1)
    c.showPage()
    _e_tabelle(c, 50, E_ZEILEN[2])
    _e_fuss(c, 2)
    c.showPage()
    _e_kopf_folge(c, kunde)
    c.setLineWidth(1)
    c.rect(80, H - 470, 430, 360, stroke=1, fill=0)
    for i, hoehe in enumerate((120, 210, 90, 300, 160)):
        c.rect(110 + i * 80, H - 470, 40, hoehe, stroke=1, fill=0)
    c.setFont("Helvetica-Oblique", 9)
    c.drawString(80, H - 490, E_ABBILDUNG)
    _e_fuss(c, 3)
    c.showPage()
    top = _e_tabelle(c, 50, E_ZEILEN[4]) + 20
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, H - top, "Befundinterpretation")
    c.setFont("Helvetica", 10)
    top += 26
    for absatz in E_INTERPRETATION:
        for zeile in absatz:
            c.drawString(50, H - top, zeile)
            top += 14
        top += 14
    _e_fuss(c, 4)
    c.showPage()
    _e_kopf_folge(c, kunde)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(50, H - 110, "Produktempfehlungen")
    c.setFont("Helvetica", 10)
    for i, zeile in enumerate(E_PRODUKTE):
        c.drawString(50, H - 136 - 14 * i, zeile)
    _e_fuss(c, 5)
    c.save()


def labor_e_schreiben() -> None:
    """labor_e.pdf, its entry in wahrheit.json and the hand-built template vorlagen/labor_e.json."""
    (ZIEL / "vorlagen").mkdir(parents=True, exist_ok=True)
    labor_e(ZIEL / "labor_e.pdf", JONAS)
    wahrheit_pfad = ZIEL / "wahrheit.json"
    wahrheit = json.loads(wahrheit_pfad.read_text(encoding="utf-8")) if wahrheit_pfad.exists() else {}
    wahrheit["labor_e"] = {
        "kunde": JONAS, "labor": E_LABOR, "vorlage": "Labor E", "probendatum": "2026-10-05",
        "zeilen": [{"parameter": p, "wert": w, "einheit": e, "referenz": r, "flag": ""}
                   for s in sorted(E_ZEILEN) for p, w, e, r in E_ZEILEN[s]],
        "textseiten": [absatz[0] for absatz in E_INTERPRETATION], "kopfseiten": [0, 2, 4], "grafikseite": 2,
        "pii": ["Jonas", "Fiktivberg", "FIKTIVBERG", "21.09.1985", "E-2026-31415", "Rita Ausgedacht",
                "Probestrasse 8", "44444 Nirgendwo"]}
    wahrheit_pfad.write_text(json.dumps(wahrheit, ensure_ascii=False, indent=2), encoding="utf-8")
    e_x = round(E_X["parameter"] / B, 4)
    tabelle_e = {"typ": "tabelle", "start_anker": "Untersuchung", "start_anker_x": e_x, "spalten": _grenzen(E_GRENZEN),
                 "x0": 0.0, "x1": 1.0, "bis_ende": False, "ab_anfang": False}
    vorlage = {
        "name": "Labor E", "labor": E_LABOR, "signatur": [E_LABOR], "seitenkopf_bis": 0.0, "seitenfuss_ab": 0.92,
        "kopfzonen": [{"anker": "Patient", "anker_y": _e_y0(E_KOPF_ERSTE[0], 10), "bis": E_KOPF_ERSTE[1],
                       "seiten": "erste"},
                      {"anker": "Patient", "anker_y": _e_y0(E_KOPF_FOLGE[0], 10), "bis": E_KOPF_FOLGE[1],
                       "seiten": "folge"}],
        "bereiche": [{**tabelle_e, "titel": "Ergebnisse", "ende_anker": ["Abbildung 1"], "nach_vorherigem": False},
                     {**tabelle_e, "titel": "Ergebnisse Teil 2", "ende_anker": ["Befundinterpretation"],
                      "nach_vorherigem": True},
                     {"typ": "text", "titel": "Befundinterpretation", "start_anker": "Befundinterpretation",
                      "start_anker_x": e_x, "spalten": [], "ende_anker": ["Produktempfehlungen"], "x0": 0.0, "x1": 1.0,
                      "bis_ende": False, "ab_anfang": False, "nach_vorherigem": False}],
        "ausschluesse": [],
        "felder": [{"rolle": "probendatum", "anker": "Entnahme"}, {"rolle": "geburtsdatum", "anker": "geb."}],
        "fussnoten_marker": False, "einmalig": False}
    (ZIEL / "vorlagen" / "labor_e.json").write_text(json.dumps(vorlage, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"labor_e geschrieben nach {ZIEL}")


# ---------------------------------------------------------------- labor_f (PDF path: graphics, QR code, traffic light)
GRETA = {"vorname": "Greta", "nachname": "Fiktivhain", "geburtsdatum": "1979-03-14", "geschlecht": "w"}
TILDA = {"vorname": "Tilda", "nachname": "Erdachtmoor", "geburtsdatum": "1992-07-02", "geschlecht": "w"}
F_LABOR = "Testlabor Ampelhausen"
F_ARZT = "Dr. Erfunden Arztmann"
F_GRAU = (0.88, 0.88, 0.88)
F_AMPEL = ((0.30, 0.69, 0.31), (0.98, 0.80, 0.18), (0.90, 0.22, 0.21))  # green, yellow, red
F_QR = (440, 80, 90)  # x (pt), top (pt from the page top), edge length (pt) of the QR code on page 1
# (parameter, wert, einheit, referenz, marker position 0..1 on the traffic light bar) per page (1-based)
F_ZEILEN = {
    1: [("Ferritin", "18", "µg/l", "30 - 300", 0.88), ("Vitamin D (25-OH)", "34", "ng/ml", "30 - 100", 0.45),
        ("TSH", "2.10", "mU/l", "0.27 - 4.20", 0.15)],
    2: [("Magnesium", "0.84", "mmol/l", "0.70 - 1.05", 0.2), ("Zink", "71", "µg/dl", "70 - 120", 0.5),
        ("Selen", "61", "µg/l", "74 - 139", 0.9)],
}
F_PERSONEN = {  # stem -> (person, probennummer, probendatum, shifted patient block)
    "labor_f": (GRETA, "F-2026-4711", "09.10.2026", False),
    "labor_f_verschoben": (TILDA, "F-2026-5822", "12.10.2026", True),
}


def _f_datum(iso: str) -> str:
    return ".".join(reversed(iso.split("-")))


def _f_qr_inhalt(kunde, probennummer) -> str:
    return f"{probennummer};{kunde['nachname'].upper()},{kunde['vorname']};{_f_datum(kunde['geburtsdatum'])}"


def _f_qr(c, inhalt):
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing

    x, top, kante = F_QR
    w = QrCodeWidget(inhalt, barBorder=0)  # no quiet zone: the drawn square is exactly the code (white page around it)
    x0, y0, x1, y1 = w.getBounds()
    d = Drawing(kante, kante, transform=[kante / (x1 - x0), 0, 0, kante / (y1 - y0), 0, 0])
    d.add(w)
    renderPDF.draw(d, c, x, H - top - kante)


def _f_ampel(c, top, marker):
    """Traffic light bar (green/yellow/red) with a black triangle marker above it."""
    x, breite, hoehe = 450, 90, 6
    for i, farbe in enumerate(F_AMPEL):
        c.setFillColorRGB(*farbe)
        c.rect(x + i * breite / 3, H - top, breite / 3, hoehe, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    mx = x + marker * breite
    pfad = c.beginPath()
    pfad.moveTo(mx - 3, H - top + hoehe + 6)
    pfad.lineTo(mx + 3, H - top + hoehe + 6)
    pfad.lineTo(mx, H - top + hoehe + 1)
    pfad.close()
    c.drawPath(pfad, stroke=0, fill=1)


def _f_tabelle(c, top, zeilen):
    c.setFont("Helvetica-Bold", 10)
    for x, titel in ((50, "Untersuchung"), (220, "Ergebnis"), (290, "Einheit"), (360, "Referenz"), (450, "Bewertung")):
        c.drawString(x, H - top, titel)
    c.line(40, H - top - 5, 560, H - top - 5)
    c.setFont("Helvetica", 10)
    top += 24
    for p, w, e, r, marker in zeilen:
        for x, t in ((50, p), (220, w), (290, e), (360, r)):
            c.drawString(x, H - top, t)
        _f_ampel(c, top, marker)
        top += 22
    return top


def _f_fuss(c, seite):
    c.setFont("Helvetica", 8)
    c.line(40, 70, 560, 70)
    c.drawString(50, 58, f"{F_LABOR} GmbH - Ampelweg 1, 55555 Erfundenheim")
    c.drawString(50, 47, "Laborleitung: Dr. Ina Ausgedacht - akkreditiertes Pruefverfahren")
    c.drawString(480, 58, f"Seite {seite} / 2")


def labor_f(datei, kunde, verschoben: bool = False, probennummer: str = "F-2026-4711",
            probendatum: str = "09.10.2026") -> None:
    """2 pages for the redaction path: p1 grey patient block, QR code with the name, traffic light bars, physician
    line, footer block; p2 header line with the name and more values with traffic lights. `verschoben` adds a
    "Proben ID:" row on top of the patient block, so all its rows move down by one line."""
    c = canvas.Canvas(str(datei), pagesize=A4, invariant=1)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, H - 45, F_LABOR)
    c.setFont("Helvetica", 9)
    c.drawString(50, H - 60, "Ampelweg 1, 55555 Erfundenheim")
    zeilen = [("Probennummer:", probennummer), ("Patient(in):", f"{kunde['vorname']} {kunde['nachname']}"),
              ("Geburtsdatum:", _f_datum(kunde["geburtsdatum"])), ("Probennahme:", probendatum)]
    if verschoben:
        zeilen.insert(0, ("Proben ID:", probennummer.replace("F-", "PID-")))
    c.setFillColorRGB(*F_GRAU)
    c.rect(40, H - 80 - 14 * len(zeilen) - 12, 340, 14 * len(zeilen) + 12, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica", 10)
    for i, (label, wert) in enumerate(zeilen):
        c.drawString(50, H - 95 - 14 * i, label)
        c.drawString(140, H - 95 - 14 * i, wert)
    _f_qr(c, _f_qr_inhalt(kunde, probennummer))
    top = _f_tabelle(c, 210, F_ZEILEN[1])
    c.setFont("Helvetica", 9)
    c.drawString(50, H - top - 20, f"Befundender Arzt: {F_ARZT}")
    _f_fuss(c, 1)
    c.showPage()
    c.setFont("Helvetica-Bold", 12)
    c.drawString(50, H - 45, F_LABOR)
    c.setFont("Helvetica", 10)
    c.drawString(50, H - 65, "Patient(in):")
    c.drawString(140, H - 65, f"{kunde['nachname'].upper()}, {kunde['vorname']}")
    c.line(40, H - 75, 560, H - 75)
    _f_tabelle(c, 110, F_ZEILEN[2])
    _f_fuss(c, 2)
    c.save()


def labor_f_schreiben() -> None:
    """labor_f.pdf, labor_f_verschoben.pdf, labor_f_scan.pdf and their entries in wahrheit.json."""
    wahrheit_pfad = ZIEL / "wahrheit.json"
    wahrheit = json.loads(wahrheit_pfad.read_text(encoding="utf-8")) if wahrheit_pfad.exists() else {}
    x, top, kante = F_QR
    for stamm, (kunde, probennummer, probendatum, verschoben) in F_PERSONEN.items():
        labor_f(ZIEL / f"{stamm}.pdf", kunde, verschoben, probennummer, probendatum)
        qr_inhalt = _f_qr_inhalt(kunde, probennummer)
        wahrheit[stamm] = {
            "kunde": kunde, "labor": F_LABOR, "probendatum": "-".join(reversed(probendatum.split("."))),
            "zeilen": [{"parameter": p, "wert": w, "einheit": e, "referenz": r, "flag": ""}
                       for s in sorted(F_ZEILEN) for p, w, e, r, _ in F_ZEILEN[s]],
            "qr": [round(x / B, 4), round(top / H, 4), round((x + kante) / B, 4), round((top + kante) / H, 4)],
            "pii": [f"{kunde['vorname']} {kunde['nachname']}", kunde["vorname"], kunde["nachname"],
                    kunde["nachname"].upper(), _f_datum(kunde["geburtsdatum"]), qr_inhalt],
            "arzt": F_ARZT.removeprefix("Dr. ")}
    scan_simulieren(ZIEL / "labor_f.pdf", ZIEL / "labor_f_scan.pdf", seed=6)
    wahrheit_pfad.write_text(json.dumps(wahrheit, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"labor_f geschrieben nach {ZIEL}")


def main_neu() -> None:
    (ZIEL / "vorlagen").mkdir(parents=True, exist_ok=True)
    labor_c(ZIEL / "labor_c.pdf", LENA)
    scan_simulieren(ZIEL / "labor_c.pdf", ZIEL / "labor_c_scan.pdf", seed=4)
    prosa = labor_d(ZIEL / "labor_d.pdf", PAULA)

    c_rows = [r for _, rows in C_GRUPPEN for r in rows]
    pii_c = ["Lena", "Hartberg", "HARTBERG", "27.05.1990", "Beispielgasse 4", "65432 Fiktivhausen", "K-2026-55123",
             "Erika Erfunden"]
    pii_d = ["Paula", "Wendland", "04.11.1968", "Probeweg 12", "10101 Musterhausen", "D-2026-40817"]
    d_rows = [(p, w, e, r) for _, rows in D_GRUPPEN for p, w, e, r in rows]
    # the single-line key sentence of each prose page, plus the first intro sentence
    textseiten = [INTRO_D[0][0]] + [prosa[s][0][0] for s in sorted(prosa)]
    wahrheit_pfad = ZIEL / "wahrheit.json"
    wahrheit = json.loads(wahrheit_pfad.read_text(encoding="utf-8")) if wahrheit_pfad.exists() else {}
    wahrheit["labor_c"] = {
        "kunde": LENA, "labor": "Institut fuer Fiktivdiagnostik Beispielstadt", "vorlage": "Labor C",
        "probendatum": "2026-10-13",
        "zeilen": [{"parameter": f"{r['name']} ({r['methode']})", "wert": r["wert"], "einheit": r["einheit"],
                    "referenz": " ".join(r["ref"]), "flag": r["flag"]} for r in c_rows],
        "kommentare": [{"parameter": f"{r['name']} ({r['methode']})", "hinweis": " ".join(r["kommentar"])} for r in c_rows],
        "gruppen": [g for g, _ in C_GRUPPEN], "pii": pii_c}
    wahrheit["labor_d"] = {
        "kunde": PAULA, "labor": "Beispiellabor Darmanalytik", "vorlage": "Labor D", "probendatum": "2026-10-02",
        "zeilen": [{"parameter": p, "wert": w, "einheit": e, "referenz": r, "flag": ""} for p, w, e, r in d_rows],
        "textseiten": textseiten, "grafikseite": 14, "pii": pii_d}
    wahrheit_pfad.write_text(json.dumps(wahrheit, ensure_ascii=False, indent=2), encoding="utf-8")

    vorlagen = {
        "labor_c": {"name": "Labor C", "labor": "Institut fuer Fiktivdiagnostik Beispielstadt",
                    "signatur": ["Institut fuer Fiktivdiagnostik"], "seitenkopf_bis": 0.17, "seitenfuss_ab": 0.9,
                    "bereiche": [{"typ": "tabelle", "titel": "Ergebnisse", "start_anker": "Untersuchung",
                                  "start_anker_x": round(C_X["parameter"] / B, 4), "spalten": _grenzen(C_GRENZEN),
                                  "ende_anker": ["Dieser Befund wurde"], "x0": 0.0, "x1": 1.0,
                                  "bis_ende": False, "ab_anfang": False}],
                    "ausschluesse": [],
                    "felder": [{"rolle": "probendatum", "anker": "Entnahme"},
                               {"rolle": "geburtsdatum", "anker": "Geb.-Datum"}],
                    "fussnoten_marker": True, "einmalig": False},
        "labor_d": {"name": "Labor D", "labor": "Beispiellabor Darmanalytik",
                    "signatur": ["Beispiellabor Darmanalytik"], "seitenkopf_bis": 0.0, "seitenfuss_ab": 0.94,
                    "bereiche": [{"typ": "tabelle", "titel": "Messwerte", "start_anker": D_GRUPPEN[0][0],
                                  "start_anker_x": round(D_X["parameter"] / B, 4), "spalten": _grenzen(D_GRENZEN),
                                  "ende_anker": [D_PROSA_TITEL[6]], "x0": 0.0, "x1": 1.0,
                                  "bis_ende": False, "ab_anfang": False},
                                 {"typ": "text", "titel": "Bericht", "start_anker": "", "start_anker_x": 0,
                                  "spalten": [], "ende_anker": [], "x0": 0, "x1": 1,
                                  "ab_anfang": True, "bis_ende": True}],
                    "ausschluesse": [{"titel": "Patientenblock", "start_anker": "Name",
                                      "ende_anker": [INTRO_D[0][0][:20]],
                                      "start_anker_x": round(50 / B, 4), "x0": 0.0, "x1": 1.0, "nur_seite": 0}],
                    "felder": [{"rolle": "probendatum", "anker": "Probenahme"},
                               {"rolle": "geburtsdatum", "anker": "Geb."}],
                    "fussnoten_marker": False, "einmalig": False},
    }
    for stamm, v in vorlagen.items():
        (ZIEL / "vorlagen" / f"{stamm}.json").write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"labor_c / labor_d geschrieben nach {ZIEL}")
    labor_e_schreiben()


def main() -> None:
    if "nur_e" in sys.argv[1:]:
        labor_e_schreiben()
        return
    if "nur_f" in sys.argv[1:]:
        labor_f_schreiben()
        return
    if "alle" in sys.argv[1:]:
        main_alt()
    main_neu()


def main_alt() -> None:
    (ZIEL / "vorlagen").mkdir(parents=True, exist_ok=True)
    pii_a = ["Erika", "Musterfrau", "MUSTERFRAU", "12.08.1981", "Fiktivweg 7", "54321 Musterdorf",
             "A-77881234", "Z987654321", "Paula Probe", "Ute Erfunden", "Hans Fiktiv"]
    pii_b = ["Max", "Testmann", "TESTMANN", "03.02.1975", "076000111", "Karl Ausgedacht",
             "Erfundene Strasse 9", "Erna Beispiel", "123456789"]

    def zeilen_dict(zs):
        return [{"parameter": p, "wert": w, "einheit": e, "referenz": r, "flag": f} for p, w, e, r, f in zs]

    labor_a(ZIEL / "labor_a_basis.pdf", ERIKA, "Basisprofil", BASIS)
    labor_a(ZIEL / "labor_a_gross.pdf", ERIKA, "Grosses Profil", BASIS + GROSS_EXTRA, seitenumbruch_nach=8,
            beurteilung=BEURTEILUNG_A)
    labor_b(ZIEL / "labor_b.pdf", MAX)
    flag_b = {"+": "H", "-": "L", "": ""}
    wahrheit = {
        "labor_a_basis": {"kunde": ERIKA, "labor": "Laborgemeinschaft Nordstadt", "vorlage": "Labor A Basis",
                          "probendatum": "2025-03-14", "zeilen": zeilen_dict(BASIS),
                          "kommentare": [KOMMENTAR_A], "beurteilung": [], "pii": pii_a},
        "labor_a_gross": {"kunde": ERIKA, "labor": "Laborgemeinschaft Nordstadt", "vorlage": "Labor A Gross",
                          "probendatum": "2025-03-14", "zeilen": zeilen_dict(BASIS + GROSS_EXTRA),
                          "kommentare": [KOMMENTAR_A, KOMMENTAR_A_DATUM], "beurteilung": BEURTEILUNG_A,
                          "pii": pii_a},
        "labor_b": {"kunde": MAX, "labor": "Praxislabor Suedhang", "vorlage": "Labor B",
                    "probendatum": "2025-10-20",
                    "zeilen": [{"parameter": p, "wert": w, "einheit": e, "referenz": r, "flag": flag_b[f]}
                               for p, m, f, w, e, r, v in B_ZEILEN],
                    "kommentare": [KOMMENTAR_B], "beurteilung": [], "pii": pii_b},
    }
    for i, stamm in enumerate(("labor_a_basis", "labor_a_gross", "labor_b")):
        scan_simulieren(ZIEL / f"{stamm}.pdf", ZIEL / f"{stamm}_scan.pdf", seed=i + 1)

    a_x = round(A_X["parameter"] / B, 4)
    tabelle_a = {"typ": "tabelle", "titel": "Ergebnisse", "start_anker": "Untersuchung", "start_anker_x": a_x,
                 "spalten": _grenzen(A_GRENZEN)}
    gemeinsam_a = {"labor": "Laborgemeinschaft Nordstadt", "seitenkopf_bis": 0.18, "seitenfuss_ab": 0.9,
                   "felder": [{"rolle": "probendatum", "anker": "Entnahme"},
                              {"rolle": "geburtsdatum", "anker": "Geb.-Datum"}],
                   "fussnoten_marker": False, "einmalig": False}
    vorlagen = {
        "labor_a_basis": {"name": "Labor A Basis", "signatur": ["Laborgemeinschaft Nordstadt", "Basisprofil"],
                          "bereiche": [{**tabelle_a, "ende_anker": ["Befund freigegeben"]}], **gemeinsam_a},
        "labor_a_gross": {"name": "Labor A Gross", "signatur": ["Laborgemeinschaft Nordstadt", "Grosses Profil"],
                          "bereiche": [{**tabelle_a, "ende_anker": ["Beurteilung"]},
                                       {"typ": "text", "titel": "Beurteilung", "start_anker": "Beurteilung",
                                        "start_anker_x": a_x, "ende_anker": ["Befund freigegeben"], "spalten": []}],
                          **gemeinsam_a},
        "labor_b": {"name": "Labor B", "labor": "Praxislabor Suedhang", "signatur": ["Praxislabor Suedhang"],
                    "seitenkopf_bis": 0.05, "seitenfuss_ab": 0.9,
                    "bereiche": [{"typ": "tabelle", "titel": "Ergebnisse", "start_anker": "LANR",
                                  "start_anker_x": round(50 / B, 4), "ende_anker": ["wird als Fremdleistung"],
                                  "spalten": _grenzen(B_GRENZEN)}],
                    "felder": [{"rolle": "probendatum", "anker": "Probenahme"},
                               {"rolle": "geburtsdatum", "anker": "Geburtsdatum"}],
                    "fussnoten_marker": False, "einmalig": False},
    }
    for stamm, v in vorlagen.items():
        (ZIEL / "vorlagen" / f"{stamm}.json").write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding="utf-8")
    (ZIEL / "wahrheit.json").write_text(json.dumps(wahrheit, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"geschrieben nach {ZIEL}")


if __name__ == "__main__":
    main()
