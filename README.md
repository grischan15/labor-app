# Labor-App

<p>
  <a href="https://claude.ai/artifact/AZJX2mz1ZEbePNEvxSuCLz"><img alt="Bauplan lesen" src="https://img.shields.io/badge/Bauplan_lesen-%E2%86%92-D1593B?style=for-the-badge"></a>
  <a href="INSTALLATION.md"><img alt="Installation" src="https://img.shields.io/badge/Installation-8_Schritte-385453?style=for-the-badge"></a>
  <a href="https://github.com/grischan15/labor-app"><img alt="Code auf GitHub" src="https://img.shields.io/badge/Code_auf_GitHub-grischan15%2Flabor--app-1A2C46?style=for-the-badge&logo=github&logoColor=F4F0E1"></a>
</p>

```bash
git clone https://github.com/grischan15/labor-app.git
```

Eine lokale Windows-App für die Ernährungsberatung. Sie nimmt Namen und andere persönliche Angaben aus
Laborberichten heraus, damit du die Werte mit Claude auswerten kannst. Danach setzt sie die echten Namen wieder ein,
ohne Sprachmodell.

Claude sieht nur ein Kürzel wie `2026-10-EMU`. Wer dahinter steht, weiß nur dein Rechner.

> **Das Bild dazu:** Die App ist die Poststelle in deinem Haus. Ein Laborbericht kommt an. Die Poststelle deckt den
> Namen ab, klebt eine Nummer drauf und legt die Liste „Nummer → Name“ in den Tresor. Nur die Kopie mit der Nummer geht
> an den Experten im Nebenraum (Claude). Seine Antwort trägt dieselbe Nummer. Die Poststelle schlägt im Tresor nach und
> schreibt den Namen wieder drauf. Der Experte hat den Tresor nie gesehen.

---

## Inhalt

- [Was die App kann](#was-die-app-kann)
- [Schnellstart](#schnellstart)
- [So läuft ein Bericht](#so-läuft-ein-bericht)
- [Datenschutz in drei Sätzen](#datenschutz-in-drei-sätzen)
- [Eigener Name, eigenes Logo](#eigener-name-eigenes-logo)
- [Projektstruktur](#projektstruktur)
- [Entwicklung](#entwicklung)
- [Grenzen](#grenzen)
- [Lizenz](#lizenz)

**Ausführliche Erklärung mit allen Abläufen (Was, Wie, Warum, Alltagsbild):** [Labor-App Bauplan](https://claude.ai/artifact/AZJX2mz1ZEbePNEvxSuCLz)

Die Schritt-für-Schritt-Installation steht in **[INSTALLATION.md](INSTALLATION.md)**, das Anlernen eines neuen Labors in
**[docs/labor-anlernen.md](docs/labor-anlernen.md)**.

---

## Was die App kann

| Funktion | Kurz |
|---|---|
| Berichte lesen | PDFs mit Text und gescannte PDFs (Texterkennung läuft lokal). |
| Weg 1: Tabelle | Claude bekommt die Werte als Text. Nur was die Vorlage ausdrücklich übernimmt, geht mit. |
| Weg 2: geschwärztes PDF | Claude bekommt die Seiten als Bild, Persönliches ist schwarz. Grafiken bleiben sichtbar. |
| Labor anlernen | Du zeigst der App einmal, wo was steht. Danach erkennt sie jeden Bericht dieses Labors. |
| Prüfpunkte | Alles Unsichere hält die Freigabe an, bis du entschieden hast. |
| Echte Namen zurück | Aus Claudes Auswertung mit Platzhaltern wird ein Word-Dokument mit Namen. |
| Einheiten | Rechnet Werte in Standard-Einheiten um, damit du Labore vergleichen kannst. |
| Sicherung | Sichert den Tresor auf ein Ziel deiner Wahl und stellt ihn wieder her. |

---

## Schnellstart

Voraussetzungen: Windows 10 oder 11, Python 3.12, [uv](https://docs.astral.sh/uv/). Details in
[INSTALLATION.md](INSTALLATION.md).

```powershell
git clone https://github.com/grischan15/labor-app.git
cd labor-app\apps\labor-app
uv sync
uv run labor-app
```

Die App öffnet sich unter `http://127.0.0.1:5188`. Aus dem Quellcode gestartet arbeitet sie in einem Übungsordner
(`apps\labor-app\.sandbox`). Erfundene Laborberichte zum Ausprobieren liegen in `50_testdaten\synthetisch`.

**Nimm zum Ausprobieren nur die erfundenen Berichte.** Echte erst, wenn du [SECURITY.md](SECURITY.md) gelesen hast.

---

## So läuft ein Bericht

```
PDF vom Labor → App liest → du prüfst und gibst frei → Claude wertet aus → App setzt Namen ein → Word
     (Name)      (Tresor)         (Kürzel)                (Kürzel)            (Tresor)        (Name)
```

| Schritt | Was passiert | Wo |
|---|---|---|
| 1. Kunde anlegen | Name und Geburtsdatum kommen in die Datenbank, die Person bekommt ein Kürzel. | Tresor |
| 2. Bericht einlesen | Das Original bleibt im Tresor. | Tresor |
| 3. Prüfen und freigeben | Du klärst die Prüfpunkte und siehst vorher, was Claude bekommt. | App |
| 4. Auswerten | Claude liest `anonym\` und schreibt nach `berichte\`, mit Platzhaltern statt Namen. | `Claude_Arbeit\<Kürzel>` |
| 5. Word | Die App ersetzt die Platzhalter durch Nachschlagen. Kennt sie einen nicht, bricht sie ab. | Kundenordner |

---

## Datenschutz in drei Sätzen

1. Die App läuft nur auf `127.0.0.1` und schickt selbst nichts ins Internet.
2. Offene Prüfpunkte sperren die Freigabe, und kurz vor dem Schreiben sucht die App noch einmal nach Name und
   Geburtsdatum.
3. Die Verbindung „Kürzel → Person“ liegt nur im Tresor auf deinem Rechner.

Das ist **Pseudonymisierung**, kein Versprechen von Anonymität. Was das heißt und was die App nicht verhindert, steht in
**[SECURITY.md](SECURITY.md)**.

---

## Eigener Name, eigenes Logo

Ohne Zutun heißt die App „Labor-App“. Legst du eine `marke.json` neben das Programm (aus dem Quellcode:
`apps\labor-app\marke.json`), nimmt sie deine Angaben:

```json
{
  "app_name": "Meine-Labor-App",
  "kontakt": "Alex",
  "fuss_name": "Praxis Beispiel",
  "logo_hell": "logo.svg",
  "logo_dunkel": "logo-dunkel.svg",
  "logo_text": "Praxis Beispiel"
}
```

Alle Felder sind freiwillig. Logos (`.svg` oder `.png`) liegen im selben Ordner. Eine fehlerhafte Datei hält die App nicht
auf, sie nimmt dann den Standard.

---

## Projektstruktur

```
apps/labor-app/
  src/labor_app/
    __main__.py       Einstieg: Port prüfen, Server starten
    config.py         Host, Port, Ordner
    marke.py          Name, Kontakt, Logo aus marke.json
    db.py             SQLite: Kunden, Dokumente
    rueckweg.py       Platzhalter -> Word mit echten Namen
    sicherung.py      Sichern und Wiederherstellen
    pipeline/         Lesen, Prüfen, Schwärzen, Leck-Suche
    vorlagen_text/    Regeln für Claude, Parameter und Einheiten
    web/              Seiten (FastAPI, Jinja2, Vanilla-JS)
  tests/              pytest, dazu Leak-Tests
  packaging/          Windows-Programm bauen (PyInstaller)
50_testdaten/synthetisch/   erfundene Berichte und Vorlagen
docs/labor-anlernen.md      ein neues Labor anlernen
```

---

## Entwicklung

```powershell
cd apps\labor-app
uv run pytest -m "not langsam"   # schnelle Tests, einige Minuten
uv run pytest                    # alles, mit Texterkennung, rund 25 Minuten
uv run pytest tests/test_leak.py tests/test_leak_pdf.py tests/test_leck_gleich.py   # die Leak-Tests
```

Die Leak-Tests prüfen, dass aus keinem Testbericht etwas Persönliches durchrutscht. Sie müssen immer grün sein. Arbeitest
du mit Claude Code weiter, liest es die Regeln aus [CLAUDE.md](CLAUDE.md).

---

## Grenzen

- **Nur Windows.** Verknüpfungen, Ordnerdialoge und der Programmbau sind für Windows gebaut.
- **Ein Rechner, eine Person.** Keine Anmeldung, keine Mehrbenutzer-Verwaltung.
- **Keine fertigen Labor-Vorlagen.** Dabei sind nur Vorlagen für die erfundenen Berichte. Deine Labore lernst du selbst an.
- **Pseudonymisierung.** Laborwerte können auch ohne Namen Gesundheitsdaten einer bestimmten Person sein. Ob und wie du sie
  mit einem KI-Dienst verarbeiten darfst, klärst du für dich. Das hier ist keine Rechtsberatung.
- **Kein Medizinprodukt.** Die App stellt keine Diagnosen und ersetzt keine ärztliche Beurteilung.
- **Keine Garantie.** Die Texterkennung kann sich irren. Der letzte Blick vor der Freigabe ist deiner.

---

## Lizenz

[MIT](LICENSE). Die Bausteine, die `uv sync` dazulädt, haben eigene Lizenzen.
