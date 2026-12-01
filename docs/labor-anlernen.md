# Ein neues Labor anlernen

> Jedes Labor baut seine Berichte anders auf. Einmal zeigst du der App, wo die Werte stehen und wo das Persönliche. Danach
> erkennt sie jeden Bericht dieses Labors.

## Tabelle oder geschwärztes PDF?

| | Tabelle | Geschwärztes PDF |
|---|---|---|
| Claude bekommt | Werte als Text | Seiten als Bild |
| Gut für | Blutbild, Hormone, Vergleiche, Verlauf | Grafiken, Farbbalken, Erklärseiten |
| Prinzip | Positivliste: nur Markiertes geht mit | Negativliste: alles bleibt, außer Schwarzem |
| Dein Aufwand | Prüfpunkte klären | jede Seite ansehen |

Du kannst für denselben Bericht beide Wege nutzen. Jeder hat seine eigene Vorlage.

## Tabelle anlernen: fünf Schritte

1. **Seiten einteilen.** Für jede Seite sagst du, was darauf steht. Die App hat vorsortiert.
2. **Patientendaten wegschneiden.** Du ziehst Linien für Briefkopf, Kopf- und Fußzeile. Alles außerhalb geht nie an Claude.
3. **Tabellen bestätigen.** Du prüfst die Spalten und was jede bedeutet.
4. **Datum antippen.** Probendatum, Geburtsdatum, Befunddatum. Das Geburtsdatum geht nie an Claude. Die App vergleicht es nur
   mit dem Kunden, damit kein Bericht bei der falschen Person landet.
5. **Prüfen und speichern.** Du siehst, was mitgeht und was nicht. „Als Vorlage speichern“ gilt für alle künftigen Berichte,
   „Nur für diesen Bericht“ ändert keine Vorlage.

## Schwärzen anlernen: fünf Schritte

1. **Seiten einteilen.**
2. **Was muss weg.** Je Seite eine Kopf- und Fußlinie, dazu Kästen um alles Persönliche. Zu jedem Kasten fragt die App
   höchstens zweimal: nur hier oder für jeden Bericht, und ob er auch auf anderen Seiten gilt.
3. **Daten antippen.** Name, Geburtsdatum, Probendatum.
4. **Benennen.** Labor, Vorlagenname und ein Erkennungsmerkmal ohne Patientendaten.
5. **Ergebnis.** Jede Seite so ansehen, wie Claude sie bekommt, dann speichern.

Erkennt die App später einen Kopf nicht wieder, schwärzt sie den größten angelernten Rand und meldet einen Prüfpunkt. Sie
schwärzt nie weniger.

## Ohne Kunde anlernen

Hast du nur einen Musterbericht: Menü „Labore“ → „Labor anlernen (ohne Kunde)“. Der Bericht gehört dann einer internen
Musterperson, geht nie an Claude und wird am Ende gelöscht.

## Vorlagen weitergeben

Vorlagen sind JSON-Dateien im Tresor (`_tresor\vorlagen`, `_tresor\schwaerz_vorlagen`). Sie entstehen aus echten Berichten.
**Lies sie vollständig durch, bevor du eine weitergibst:** Erkennungsmerkmale und Beschriftungen sind Text aus dem Bericht.
