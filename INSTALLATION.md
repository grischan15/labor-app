# Installation

Schritt für Schritt, von null bis zum ersten Bericht. Plane etwa 30 Minuten ein.

Jeder Schritt hat dieselbe Form: **Was** du tust, **Wie** genau, **Warum** es nötig ist, und woran du merkst, dass es
**geklappt** hat. Alle Befehle sind für PowerShell.

---

## Übersicht

```
1. Python 3.12 installieren
2. uv installieren
3. Code herunterladen
4. Bausteine laden
5. Tests laufen lassen
6. App starten
7. Ersten (erfundenen) Bericht durchspielen
8. Eigenes Windows-Programm bauen
```

---

## 1. Python 3.12 installieren

**Was:** Python in Version 3.12. Andere Versionen nimmt die App nicht.

**Wie:** Installer von [python.org](https://www.python.org/downloads/), Haken „Add python.exe to PATH“ setzen.

**Warum:** Die App ist in Python geschrieben.

**Geklappt, wenn:**

```powershell
py -3.12 --version   # Python 3.12.x
```

---

## 2. uv installieren

**Was:** uv, das die Bausteine der App verwaltet.

**Wie:** Nach der [offiziellen Anleitung](https://docs.astral.sh/uv/getting-started/installation/), zum Beispiel:

```powershell
py -3.12 -m pip install uv
```

**Warum:** uv sorgt dafür, dass du genau die Versionen bekommst, mit denen die App getestet ist (`uv.lock`).

**Geklappt, wenn:** in einem neuen Fenster

```powershell
uv --version
```

> Kommt „nicht gefunden“, liegt `uv.exe` außerhalb des Suchpfads. `py -3.12 -m uv --version` funktioniert dann trotzdem.
> Ersetze in den folgenden Schritten `uv` durch `py -3.12 -m uv`.

---

## 3. Code herunterladen

**Was:** Den Code auf deinen Rechner holen.

**Wie:**

```powershell
git clone https://github.com/grischan15/labor-app.git
cd labor-app
```

Ohne git: auf der Repo-Seite „Code“ → „Download ZIP“, entpacken, PowerShell im Ordner öffnen.

**Warum:** Nimm einen normalen lokalen Ordner, **nicht** OneDrive, Dropbox oder Google Drive. Sync-Programme sperren Dateien
und laden sie in die Cloud. Für Gesundheitsdaten ist das der falsche Ort.

---

## 4. Bausteine laden

**Was:** Die Pakete, aus denen die App besteht.

**Wie:**

```powershell
cd apps\labor-app
uv sync
```

**Warum:** Auch die Texterkennung kommt als Paket. Danach arbeitet sie ohne Internet.

**Geklappt, wenn:** der Befehl ohne Fehler endet und ein Ordner `.venv` da ist.

---

## 5. Tests laufen lassen

**Was:** Prüfen, ob auf deinem Rechner alles funktioniert.

**Wie:**

```powershell
uv run pytest -m "not langsam"
```

**Warum:** Die Tests zeigen auch, dass aus den erfundenen Berichten nichts Persönliches durchrutscht.

**Geklappt, wenn:** am Ende nur `passed` (und `deselected`) steht, kein `failed`. Das dauert einige Minuten.

---

## 6. App starten

**Was:** Den lokalen Server starten.

**Wie:** Doppelklick auf `apps\labor-app\LABOR_APP.bat` oder:

```powershell
uv run labor-app
```

**Warum:** Aus dem Quellcode gestartet nutzt die App den Übungsordner `.sandbox`. So kann beim Ausprobieren nichts
passieren.

> **Hast du das gebaute Programm (Schritt 8) schon eingerichtet?** Dann nimmt `uv run labor-app` dessen Ordner mit den echten
> Daten. Zum Üben startest du über `LABOR_APP.bat`, das nutzt immer die `.sandbox`.

**Geklappt, wenn:** sich der Browser mit `http://127.0.0.1:5188` öffnet und „Kunden“ zeigt. Beenden mit „App beenden“ oben
rechts oder `Strg+C`.

---

## 7. Ersten Bericht durchspielen

**Was:** Einen erfundenen Bericht von Anfang bis Ende.

**Wie:**

1. Einmal die Übungs-Vorlagen bereitlegen, die App muss dafür schon einmal gelaufen sein:

   ```powershell
   Copy-Item ..\..\50_testdaten\synthetisch\vorlagen\*.json .sandbox\_tresor\vorlagen\
   ```

2. In der App unter „Kunden“ anlegen: Erika Musterfrau, 12.08.1981, weiblich.
3. Auf der Kundenseite `50_testdaten\synthetisch\labor_a_basis.pdf` hineinziehen und „Einlesen“.
4. „Tabelle prüfen“, jeden Prüfpunkt klären, freigeben.
5. Nachsehen: In `.sandbox\Claude_Arbeit\<Kürzel>\anonym\` liegt der Bericht ohne Namen.

**Warum:** So siehst du, was Claude bekommt, bevor ein echter Bericht im Spiel ist.

**Geklappt, wenn:** in der Datei das Kürzel steht, aber weder „Musterfrau“ noch „12.08.1981“.

Ein Labor, das die App noch nicht kennt, lernst du an: [docs/labor-anlernen.md](docs/labor-anlernen.md).

---

## 8. Eigenes Windows-Programm bauen

**Was:** Ein Programm zum Doppelklicken. Für die Arbeit mit echten Berichten ist das der richtige Weg.

**Wie:**

```powershell
powershell -ExecutionPolicy Bypass -File packaging\bauen.ps1 -Ziel C:\Temp\labor_build
```

Kopiere danach den Ordner `C:\Temp\labor_build\Labor-App` an einen festen Platz, zum Beispiel nach
`C:\Programme_eigen\Labor-App`, und starte `Labor-App.exe`. Eigenen Namen und eigenes Logo legst du vorher als `marke.json`
daneben, siehe [README](README.md#eigener-name-eigenes-logo).

**Warum:** Das gebaute Programm öffnet beim ersten Start die **Einrichtung**. Dort wählst du deinen Kundenordner und den Ort
für die Labordaten. Die App prüft, dass die Labordaten nicht in einer Cloud und nicht im Kundenordner liegen.

**Geklappt, wenn:** `Labor-App.exe` die Einrichtung im Browser öffnet. Meldet Windows „Der Computer wurde durch Windows
geschützt“, liegt das daran, dass dein Programm nicht signiert ist: „Weitere Informationen“ → „Trotzdem ausführen“. Tu das
nur bei einem Programm, das du selbst gebaut hast.

---

## Wenn etwas nicht klappt

| Meldung | Ursache | Lösung |
|---|---|---|
| `uv` nicht gefunden | nicht im Suchpfad | Neues Fenster öffnen, sonst `py -3.12 -m uv` verwenden. |
| `requires-python` / falsche Version | anderes Python | Schritt 1, Version 3.12. |
| „Port 5188 ist belegt“ | Ein anderes Programm nutzt den Port | Das Programm beenden. Läuft die App schon, öffnet ein zweiter Start nur den Browser. |
| „Labor unbekannt – bitte anlernen“ | keine Vorlage | Labor anlernen oder Schritt 7.1. |
| Warnung „Cloud-Sync-Ordner“ | Der Tresor liegt in OneDrive o. Ä. | Nicht weiterarbeiten, Labordaten auf ein lokales Laufwerk legen. |
| Einlesen dauert | Gescannter Bericht | Normal, etwa 10 Sekunden pro Seite. |

## Datenordner selbst festlegen (Quellcode-Start)

```powershell
$env:LABOR_BASIS = "C:\LaborTest"
uv run labor-app
```

`LABOR_BASIS` bestimmt den Ordner für `Claude_Arbeit`, `Fertig` und `_tresor`.

## Deinstallieren

In der App unter „Einstellungen“ die Haken für Autostart und Desktop-Verknüpfung entfernen. Dann den Programmordner,
`%APPDATA%\Labor-App` und `%LOCALAPPDATA%\Labor-App` löschen. Deine Labordaten liegen dort, wo du sie bei der Einrichtung
hingelegt hast. Lösche sie erst, wenn du sie nicht mehr brauchst: Ohne Tresor lässt sich kein Kürzel mehr zuordnen.
