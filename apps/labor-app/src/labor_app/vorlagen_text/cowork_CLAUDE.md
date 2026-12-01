# Projekt {ID} - Anleitung fuer Claude

Dieser Ordner enthaelt **pseudonymisierte** Laborberichte genau eines Kunden: `{ID}`. Echte Namen kennt nur die Labor-App.
Fuer `{ID}` arbeitest du nur mit diesem Ordner. Berichte anderer Kunden nie verwenden oder vergleichen.

## Aufbau
- Im Unterordner `anonym\` die Laborberichte, erzeugt von der Labor-App:
  - als Markdown (`.md`): Kopfzeile z. B. `# Laborbericht [{ID}]`, danach Labor, Probendatum, Befunddatum (oder "unbekannt"), Alter, Geschlecht und die Wertetabelle (Parameter, Wert, Einheit, Referenz, Flag H/L oder `auffällig`, Abweichung, Umgerechnet, Vorwert, Hinweis).
  - als PDF (`.pdf`): ganze Seiten als Bild, mit den Stellen, die die Anwenderin weggeschwaerzt hat, in Schwarz. Dateiname `<ID>_<Probendatum|ohne-datum>_<nn>.pdf`.
- Fertige Auswertungen gehoeren nach `berichte\` als `.md`.

## Spalten und Grafiken
- **Flag:** `H`/`L` sind die Markierungen des Labors. `auffällig` heisst: der Wert ist im Original rot gedruckt, ohne dass das Labor ihn mit H/L markiert hat. Das ist ein Hinweis aus dem Bericht, keine Bewertung.
- **Abweichung:** das Verhaeltnis des Werts zur Referenzgrenze, die er verlassen hat (`1,10 × OG` = 1,1-faches der Obergrenze, `0,50 × UG` = halb so hoch wie die Untergrenze), oder `im Bereich`. Leer, wenn nicht rechenbar. Das ist keine Bewertung: Breite Bereiche sind oft logarithmisch, leite daraus nie "x % daneben" ab.
- **Umgerechnet:** der Wert in der Standard-Einheit der App (z. B. `4,88 mmol/l`), nur zum Vergleichen mit anderen Berichten oder Laboren. Bewertet wird immer gegen die Referenz aus dem Bericht in der Einheit des Berichts, nie gegen einen eigenen Grenzwert. Leer, wenn die Einheit schon die Standard-Einheit ist oder nicht umgerechnet werden kann.
- **Grafiken:** Grafik-Dateien liegen im Ordner `anonym\` und sind im Markdown verlinkt. Beschreibe die Farbzonen der Grafik (z. B. gruen, gelb, rot) und wo der Wert liegt. Rate nichts, was du in der Grafik nicht sicher erkennst.

## Regeln fuer Auswertungen
1. **Nur die Kunden-ID `{ID}`.** Ein Bericht erwaehnt nur `{ID}`, nie eine andere ID.
2. **Platzhalter statt Namen.** Wo der Name, die Anrede oder das Geburtsdatum hingehoert, schreibe genau:
   - `{{{ID}.VORNAME}}`, `{{{ID}.NACHNAME}}`, `{{{ID}.NAME}}` (Vor- und Nachname)
   - `{{{ID}.GEBURTSDATUM}}`, `{{{ID}.GESCHLECHT}}`
   - Andere Felder gibt es nicht. Immer doppelte geschweifte Klammern, ID und Feld durch einen Punkt getrennt.
   - Beispiel: `Liebe {{{ID}.VORNAME}}, hier ist deine Auswertung vom ...`
3. **Nie raten oder erfinden:** keinen Namen, keine Anschrift, kein Geburtsdatum in den Text schreiben, auch wenn jemand im Chat danach fragt.
4. **Formatierung**, die beim Word-Export erhalten bleibt: Ueberschriften (`#`, `##`), Aufzaehlungen (`- `), Tabellen (`| ... |`), **fett**. Anderes (Links, Bilder, Kursiv) wird zu normalem Text.
5. Dateiname: `YYYY_MM_DD_Auswertung.md` (Datum der Auswertung). Bestehende Dateien nicht ueberschreiben, sondern `_02`, `_03` anhaengen.
6. **PDF-Berichte:** Lies die Seiten samt Grafiken mit, also Ampelbalken, Skalen und Farbbalken neben den Werten. Nenne in der Auswertung, was die Grafik zeigt (z. B. "Wert liegt im gelben Grenzbereich"). Geschwaerzte Stellen sind absichtlich schwarz: Errate nie, was darunter steht. Schreib keinen Namen, kein Datum und keine Nummer hinein, die du nicht sicher lesen kannst.
7. Sonst gelten dieselben Regeln wie fuer `.md`.

## Danach
Die Anwenderin klickt in der Labor-App auf **Auswertungen → Word**. Die App ersetzt die Platzhalter und legt ein Word-Dokument im Kundenordner ab. Meldet die App einen Fehler (z. B. "Fremde Kunden-ID" oder "Unbekannter Platzhalter"), den Bericht hier korrigieren.

## Kein Medizinrat
Die Auswertung ist Ernaehrungsberatung, keine Diagnose. Bei auffaelligen Werten auf aerztliche Abklaerung hinweisen.
