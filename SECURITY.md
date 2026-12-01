# Sicherheit und Datenschutz

## Wie die App dich schützt

| Schutz | Wie | Im Bild |
|---|---|---|
| Nur lokal | Der Server lauscht auf `127.0.0.1`, prüft den Host und die Herkunft jeder Anfrage. | Die Poststelle hat keine Tür zur Straße. |
| Zwei Ordner | Claude bekommt nur `Claude_Arbeit`. Auch der Pfad enthält keinen Namen. | Der Experte sitzt im Nebenraum. |
| Positivliste (Tabelle) | Nur was die Vorlage ausdrücklich übernimmt, geht mit. Alles andere fällt weg. | Es geht nur durch, was auf der Liste steht. |
| Negativliste (geschwärztes PDF) | Persönliches wird im Bild schwarz. Du bestätigst jede Seite. | Abgedeckt und von dir gegengelesen. |
| Prüfpunkte | Alles Unsichere sperrt die Freigabe. | Der Brief bleibt liegen, bis du entschieden hast. |
| Letzte Kontrolle | Vor dem Schreiben sucht die App nach Name und Geburtsdatum. Findet sie etwas, schreibt sie nichts. | Blick durch den Umschlag. |
| Rückweg ohne KI | Platzhalter werden nachgeschlagen. Unbekanntes führt zum Abbruch. | Die Poststelle rät nie. |

## Was die App nicht verhindert

- **Pseudonym ist nicht anonym.** Laborwerte mit Alter, Geschlecht und Datum können weiter auf eine Person hinweisen. Für
  solche Daten gelten die Datenschutzregeln, auch beim KI-Dienst. Rechtsgrundlage, Einwilligung und Vertrag mit dem Anbieter
  sind deine Sache.
- **Bewusstes Akzeptieren.** Ein Treffer mit Name oder Geburtsdatum lässt sich nach einer Rückfrage akzeptieren, weil es
  Fehlalarme gibt. Dann geht die Stelle so an Claude. Das steht im Protokoll des Berichts.
- **Fehler beim Lesen.** Texterkennung verliest sich. Ein zerstückelter oder handschriftlicher Name kann ihr entgehen.
- **Was du Claude selbst sagst.** Schreibst du einen Namen in den Chat oder ziehst ein Original hinein, hilft die App nicht.
- **Wer an deinen Rechner kommt.** Tresor und Sicherung sind nicht verschlüsselt. Nutze eine Festplattenverschlüsselung
  (BitLocker) und ein Windows-Kennwort.
- **Schadsoftware.** Programme auf deinem Rechner können lesen, was du lesen kannst.

## Regeln, die du nicht brechen solltest

1. **Tresor nie in eine Cloud.** Weder OneDrive noch Dropbox noch Google Drive.
2. **Claude nur `Claude_Arbeit` zeigen.** Nie den Labordaten-Ordner als Ganzes, nie das Kundenarchiv, nie die Verknüpfung im
   Kundenordner: Ihr Pfad enthält den Namen.
3. **Host nicht ändern.** `HOST` in `config.py` bleibt `127.0.0.1`.
4. **Leak-Tests nie abschwächen.** Werden sie nach einer Änderung rot, ist die Änderung falsch.
5. **Keine echten Berichte ins Repo.** Nicht in Tests, nicht in Issues, nicht in Screenshots. Auch Vorlagen prüfen: Sie
   entstehen aus echten Berichten.

## Eine Schwachstelle melden

Bitte nicht als öffentliches Issue und **nie mit echten Berichten**. Nutze auf GitHub „Security“ → „Report a vulnerability“.
Ein Beispiel mit erfundenen Daten reicht.
