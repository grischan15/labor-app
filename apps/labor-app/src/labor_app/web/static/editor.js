// Vorlagen-Editor: Klicks auf Seitenbild/Textboxen -> Vorlage (Positivliste) fuer ein Labor.
(function () {
  "use strict";
  const wurzel = document.getElementById("editor");
  if (!wurzel) return;
  const dokId = wurzel.dataset.dokument;
  const $ = (id) => document.getElementById(id);
  const ROLLEN = [["parameter", "Parameter"], ["wert", "Wert"], ["einheit", "Einheit"], ["referenz", "Referenz"],
    ["flag", "Markierung (+/-)"], ["vorwert", "Vorwert"], ["hinweis", "Hinweis (Text)"], ["ignorieren", "ignorieren"]];
  const VORBELEGUNG = ["parameter", "wert", "einheit", "referenz", "vorwert"];
  const HINWEISE = {
    rahmen: "Ziehe mit gedrückter Maustaste ein Viereck um den Bereich – auch über mehrere Seiten. Die App erkennt Start, Ende und Spalten.",
    signatur: "Klicke auf einen Text, der nur bei diesem Labor vorkommt.",
    kopf: "Klicke auf die Höhe, bis zu der der Seitenkopf reicht, oder ziehe die Kopflinie.",
    fuss: "Klicke auf die Höhe, ab der der Seitenfuß beginnt, oder ziehe die Fußlinie.",
    start: "Klicke auf die Überschrift, mit der der Bereich beginnt.",
    ende: "Klicke auf den ersten Text nach dem Bereich. Mehrere möglich.",
    spalten: "Klicke auf die Spaltengrenzen: ganz links, zwischen den Spalten, ganz rechts. Grenzen lassen sich ziehen; mit × oben an einer inneren Linie löschst du sie.",
    ausschluss: "Ziehe ein Viereck um die Stelle, die nicht an Claude gehen soll, z. B. den Patientenblock. Die App merkt sich Anfang und Ende der Stelle.",
    probendatum: "Klicke auf das Probendatum (das Datum selbst). Die App merkt sich die Beschriftung davor.",
    geburtsdatum: "Klicke auf das Geburtsdatum (das Datum selbst). Die App merkt sich die Beschriftung davor.",
    befunddatum: "Klicke auf das Befunddatum (das Datum selbst). Die App merkt sich die Beschriftung davor.",
  };

  // Words that mark a lab letterhead; used to suggest lab and template name from page 1.
  const LABOR_WORTE = /\b(labor\w*|laborato\w*|mvz|amedes|synlab|bioscientia|limbach|sonic|medizinische[sn]? versorgung|diagnostik\w*|institut\w*)\b/i;

  // Info pop-ups: title + paragraphs per function.
  const INFOS = {
    rahmen: ["Rahmen ziehen", [
      "Ziehe ein Viereck um alles, was zu diesem Bereich gehört – bei Tabellen von der Spaltenüberschrift bis unter die letzte Zeile, auch über mehrere Seiten.",
      "Die App merkt sich keine Pixel, sondern den Text am Anfang (grün) und den ersten Text darunter (rot). So passt die Vorlage auch, wenn der nächste Bericht länger oder kürzer ist.",
      "Links und rechts gilt der Rahmen fest: Was daneben steht (z. B. ein Arztname), geht nicht an Claude."]],
    signatur: ["Erkennungsmerkmal", [
      "Daran erkennt die App beim nächsten Bericht automatisch, dass er von diesem Labor stammt, und nimmt die passende Vorlage.",
      "Gut geeignet: Laborname, Name des Profils (z. B. „Großes Profil“). Ungeeignet: Namen oder Nummern von Personen – die ändern sich bei jedem Bericht.",
      "Im Bericht blau markiert. Mehrere Merkmale möglich; mit × entfernen."]],
    kopffuss: ["Kopf und Fuß jeder Seite", [
      "Auf Folgeseiten wiederholen Labore oft Patientenname, Geburtsdatum oder Auftragsnummer im Seitenkopf oder -fuß.",
      "Alles oberhalb der Kopflinie und unterhalb der Fußlinie wird auf jeder Seite ignoriert – es kann also nie an Claude gehen. Der ignorierte Teil ist im Bericht grau."]],
    kopf: ["Kopflinie setzen", [
      "Klicke im Bericht auf die Höhe, bis zu der der Seitenkopf reicht – meist direkt unter dem Patientenblock.",
      "Oder ziehe die rote Linie „Kopf“ mit der Maus. Solange der Knopf rot ist, ist dieser Modus aktiv; nochmal klicken beendet ihn."]],
    fuss: ["Fußlinie setzen", [
      "Klicke im Bericht auf die Höhe, ab der der Seitenfuß beginnt – z. B. über Seitenzahl, Adresse oder Unterschrift.",
      "Oder ziehe die rote Linie „Fuß“ mit der Maus."]],
    bereiche: ["Bereiche für Claude", [
      "Nur was in einem Bereich liegt, geht an Claude. Alles andere fällt weg (Positivliste) – auch, was die App nicht kennt.",
      "Tabelle = Werte mit Spalten (Parameter, Wert, Einheit, Referenz). Textabschnitt = Fließtext, z. B. eine Beurteilung.",
      "Jeder Bereich braucht einen Start, ein Ende und – bei Tabellen – Spaltengrenzen. Ein Bericht kann mehrere Bereiche haben."]],
    titel: ["Titel des Bereichs", [
      "Überschrift, unter der dieser Bereich in Claudes Datei steht, z. B. „Ergebnisse“ oder „Hormone“.",
      "Frei wählbar, muss nicht im Bericht vorkommen."]],
    start: ["Start wählen", [
      "Klicke im Bericht auf die Überschrift, mit der der Bereich beginnt – bei Tabellen meist die Spaltenüberschrift wie „Untersuchung“. Sie wird grün markiert.",
      "Alles darunter gehört zum Bereich, auch über Seitenwechsel hinweg. Die Überschriftzeile selbst geht nicht an Claude.",
      "Der erkannte Text steht im Feld „Start-Text“ darunter und kann dort korrigiert werden."]],
    ende: ["Ende wählen", [
      "Klicke auf den ersten Text, der nicht mehr dazugehört, z. B. „Befund erstellt von“ oder „Validiert durch“. Er wird rot markiert; der Bereich hört direkt davor auf.",
      "Mehrere Enden sind möglich – es zählt das erste, das im Bericht vorkommt. Falsches Ende mit × entfernen.",
      "Findet die App kein Ende, nimmt sie alles bis zum Dokumentende und meldet einen Prüfpunkt."]],
    spalten: ["Spaltengrenzen setzen", [
      "Klicke im Bericht auf die Grenzen der Tabelle: ganz links, zwischen je zwei Spalten, ganz rechts. Es entstehen blaue Linien, die du seitlich ziehen kannst. Zwei Linien dicht nebeneinander werden zu einer.",
      "Danach erscheint für jede Spalte eine Auswahl, was darin steht (Parameter, Wert, Einheit …).",
      "Steht die Tabelle in einem anderen Bericht etwas versetzt, wandern die Spalten mit dem Start-Text mit."]],
    rollen: ["Was steht in welcher Spalte?", [
      "Parameter, Wert, Einheit, Referenz, Markierung (+/–, H/L), Vorwert und Hinweis (Text) gehen an Claude. „Hinweis (Text)“ ist für Spalten mit kurzen Anmerkungen des Labors.",
      "Die Rolle jeder Spalte steht auch oben im Bericht auf der Spalte. Ein Klick darauf springt zur Auswahl.",
      "„ignorieren“: Die Spalte fällt weg, z. B. Grafiken oder Kommentare. Stehen darin Zahlen, meldet die App einen Prüfpunkt, damit nichts still verloren geht."]],
    ab_anfang: ["ab Berichtsanfang", [
      "Der Bereich beginnt gleich unter dem Seitenkopf der ersten Seite. Du brauchst dann keinen Start-Text.",
      "Praktisch, wenn die Tabelle ohne eigene Überschrift ganz vorn losgeht."]],
    bis_ende: ["bis zum Ende des Berichts", [
      "Der Bereich läuft bis zum Ende der letzten Seite (über dem Seitenfuß). Du brauchst dann keinen Ende-Text.",
      "Praktisch, wenn nach der Tabelle nichts mehr kommt, das ausgeschlossen werden muss."]],
    linie_weg: ["Einzelne Spaltenlinie löschen", [
      "Das × oben an einer inneren blauen Linie entfernt genau diese Linie. Die beiden Spalten daneben werden eine.",
      "Die äußeren Linien (ganz links und ganz rechts) bleiben stehen. Willst du alles neu setzen, nimm „Grenzen löschen“."]],
    grenzen_loeschen: ["Grenzen löschen", ["Entfernt alle blauen Spaltengrenzen dieses Bereichs, damit du sie neu setzen kannst. Start, Ende und Titel bleiben."]],
    entfernen: ["Bereich entfernen", ["Löscht diesen Bereich komplett. Was darin lag, geht dann nicht mehr an Claude."]],
    neu_tabelle: ["+ Tabelle", ["Fügt einen weiteren Tabellen-Bereich hinzu – z. B. wenn nach dem Blutbild eine zweite Tabelle mit anderen Spalten kommt.", "Danach direkt den Rahmen ziehen."]],
    neu_text: ["+ Textabschnitt", [
      "Fügt einen Bereich für Fließtext hinzu, z. B. eine ärztliche Beurteilung. Er wird als Text ohne Spalten übernommen.",
      "Danach direkt den Rahmen ziehen.",
      "Auch hier prüft die App vor der Freigabe auf Name und Geburtsdatum der Person."]],
    ganzer_bericht: ["Ganzen Bericht übernehmen", [
      "Für Berichte mit viel Text: Der ganze Bericht wird als ein Textabschnitt übernommen, von der ersten bis zur letzten Seite (ohne Seitenkopf und -fuß).",
      "Danach streichst du alles durch, was nicht an Claude gehen soll, z. B. den Patientenblock, mit „Stelle ausschließen“."]],
    ausschluss: ["Stelle ausschließen", [
      "Ziehe ein Viereck um eine Stelle, die nicht an Claude gehen soll, z. B. Name und Anschrift der Person. Sie wird im Bericht grau schraffiert.",
      "Die App merkt sich den Text am Anfang und den ersten Text danach. So passt die Vorlage auch bei einem anderen Bericht dieses Labors.",
      "Mit dem Haken „nur auf dieser Seite“ gilt die Stelle nur auf der Seite, auf der sie gefunden wurde. Mit × nimmst du sie wieder weg."]],
    datum: ["Datum", [
      "Probendatum: geht an Claude, damit Verläufe und das Alter bei Probenahme stimmen.",
      "Geburtsdatum: nur Kontrolle. Passt es nicht zur Person, bei der du den Bericht hochgeladen hast, gibt es keine Freigabe. Es geht nie an Claude.",
      "Klicke jeweils auf das Datum selbst; die App merkt sich die Beschriftung davor und findet so das Datum in jedem neuen Bericht dieses Labors."]],
    fussnoten: ["Fußnoten-Zeichen", ["Manche Labore hängen Hinweiszeichen an den Parameternamen, z. B. „Glucose¹“. Mit Haken entfernt die App diese Zeichen, damit Claude saubere Namen bekommt."]],
    speichern: ["Als Vorlage speichern", ["Speichert die Einstellungen für dieses Labor. Kommt der nächste Bericht dieses Labors, wird er automatisch erkannt und ausgewertet."]],
    einmalig: ["Nur für dieses Dokument", ["Wertet nur diesen Bericht mit den Einstellungen aus, ohne eine Vorlage zu speichern – z. B. für einen einmaligen Sonderbericht."]],
  };
  let infoNr = 0;

  // "i" button that opens a pop-up (native popover: closes on Esc or click outside).
  function info(schluessel) {
    const [titel, absaetze] = INFOS[schluessel];
    const id = "info-" + (++infoNr);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "info";
    b.textContent = "i";
    b.setAttribute("aria-label", "Erklärung: " + titel);
    b.setAttribute("popovertarget", id);
    const pop = document.createElement("div");
    pop.id = id;
    pop.className = "info-pop";
    pop.setAttribute("popover", "auto");
    pop.append(Object.assign(document.createElement("h3"), { textContent: titel }));
    absaetze.forEach((t) => pop.append(Object.assign(document.createElement("p"), { textContent: t })));
    const zu = Object.assign(document.createElement("button"), { type: "button", textContent: "Verstanden" });
    zu.setAttribute("popovertarget", id);
    zu.setAttribute("popovertargetaction", "hide");
    pop.append(zu);
    const huelle = document.createElement("span");
    huelle.className = "info-huelle";
    huelle.append(b, pop);
    return huelle;
  }

  function zeile(element, schluessel) {
    const z = document.createElement("div");
    z.className = "zeile";
    z.append(element, info(schluessel));
    return z;
  }

  let seiten = [];
  const vonHand = { labor: false, vorlagenname: false };
  let modus = null;
  let aktiv = 0;
  const v = { signatur: [], seitenkopf_bis: 0, seitenfuss_ab: 1, bereiche: [], ausschluesse: [], kopfzonen: undefined };

  const runden = (x) => Math.round(x * 10000) / 10000;
  // <anker-vergleich>
  // Same comparison form as the server (boxes.norm) and the same word-boundary rule (boxes.beginnt_mit, exact part).
  const klein = (t) => t.normalize("NFKC").toLowerCase()
    .replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss")
    .normalize("NFKD").replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9]+/g, " ").trim();
  const beginnt = (text, anker) => {
    const t = klein(text || ""), a = klein(anker || "");
    return a !== "" && t.startsWith(a) && (t.length === a.length || t[a.length] === " ");
  };
  // </anker-vergleich>
  // <bereich-seiten>
  // Pure (needs beginnt from above): where an area starts and ends: {start:{s,y}, ende:{s,y,anker}|null}, or null when no start is found.
  // ab_anfang starts under the header of page 1; bis_ende ignores end texts.
  const bereichGrenzen = (b, seiten, kopf) => {
    if (!b.start_anker && !b.ab_anfang) return null;
    const x0 = b.x0 ?? 0, x1 = b.x1 ?? 1;
    const innen = (bx) => (bx.x0 + bx.x1) / 2 >= x0 && (bx.x0 + bx.x1) / 2 <= x1;
    let start = b.ab_anfang ? { s: 0, y: kopf } : null, ende = null;
    for (let s = 0; s < seiten.length && !ende; s++) {
      for (const bx of [...seiten[s].boxen].sort((p, c) => p.y0 - c.y0 || p.x0 - c.x0)) {
        if (!innen(bx)) continue;
        if (!start) { if (beginnt(bx.text, b.start_anker)) start = { s, y: bx.y0 }; }
        else if (b.bis_ende) continue;
        else if (s === start.s && bx.y0 < start.y) continue;
        else {
          const treffer = (b.ende_anker || []).find((a) => beginnt(bx.text, a));
          if (treffer !== undefined) { ende = { s, y: bx.y0, anker: treffer }; break; }
        }
      }
    }
    return start ? { start, ende } : null;
  };
  // Pure: first and last page (0-based) an area covers, or null when its start is not found.
  const bereichSeiten = (b, seiten, kopf, fuss) => {
    const f = bereichGrenzen(b, seiten, kopf);
    if (!f) return null;
    return { von: f.start.s, bis: f.ende ? f.ende.s : Math.max(f.start.s, seiten.length - 1) };
  };
  // </bereich-seiten>
  // <zeiger-position>
  // Pure: pointer position -> {seite, x, y} (fractions, clamped). rects = page rectangles in document order.
  // Outside every page the nearest page wins; x and y are clamped to 0..1.
  const zeigerPosition = (cx, cy, rects) => {
    let best = 0, bestAbstand = Infinity;
    rects.forEach((r, i) => {
      const abstand = cy < r.top ? r.top - cy : cy > r.bottom ? cy - r.bottom : 0;
      if (abstand < bestAbstand) { bestAbstand = abstand; best = i; }
    });
    const r = rects[best];
    const klemme = (w) => Math.min(1, Math.max(0, w));
    return { seite: best, x: klemme((cx - r.left) / (r.right - r.left)), y: klemme((cy - r.top) / (r.bottom - r.top)) };
  };
  // </zeiger-position>
  // <grenze-loeschen>
  // Pure: delete the inner boundary k (index into the SORTED boundaries) and merge columns k-1 and k.
  // The merged column keeps the left role unless that is "ignorieren", then the right one. Outer boundaries stay.
  const grenzeLoeschen = (grenzen, rollen, k) => {
    const g = [...grenzen].sort((x, y) => x - y);
    if (!Number.isInteger(k) || k <= 0 || k >= g.length - 1) return { grenzen, rollen };
    const r = [...rollen];
    const links = r[k - 1], rechts = r[k];
    const neu = links === "ignorieren" && rechts !== undefined ? rechts : links;
    r.splice(k - 1, 2, ...(neu === undefined ? [] : [neu]));
    g.splice(k, 1);
    return { grenzen: g, rollen: r };
  };
  // </grenze-loeschen>
  // <grenzen-dedupe>
  // Pure: sort the boundaries and collapse any two closer than abstand into their midpoint.
  // The squeezed column between them is dropped together with its role; the neighbours keep theirs.
  const grenzenDedupe = (grenzen, rollen, abstand = 0.005) => {
    const g = [...grenzen].sort((x, y) => x - y);
    const r = [...rollen];
    let i = 0;
    while (i < g.length - 1) {
      if (g[i + 1] - g[i] < abstand) {
        g.splice(i, 2, Math.round(((g[i] + g[i + 1]) / 2) * 10000) / 10000);
        if (i < r.length) r.splice(i, 1);
      } else i++;
    }
    return { grenzen: g, rollen: r };
  };
  // </grenzen-dedupe>
  // <grenze-einfuegen>
  // Pure: insert a column line at x. It splits one column: the left part keeps the role, the new right part (or the
  // new first column when x lies left of all lines) gets "ignorieren", so every role right of x stays with its
  // column. Right of all lines the last column keeps its role and the new one is "ignorieren". While the columns are
  // still being built (no roles yet, or fewer roles than columns up to x) no role is invented. A click closer than
  // abstand to an existing line changes nothing (the dedupe would otherwise drop the role left of it).
  const grenzeEinfuegen = (grenzen, rollen, x, abstand = 0.005) => {
    const g = [...grenzen].sort((a, b) => a - b);
    const r = [...rollen];
    if (g.some((w) => Math.abs(w - x) < abstand)) return { grenzen: g, rollen: r };
    const p = g.filter((w) => w < x).length;
    const neueSpalte = p === g.length ? p - 1 : p;
    g.splice(p, 0, x);
    if (r.length > 0 && neueSpalte >= 0 && neueSpalte <= r.length) r.splice(neueSpalte, 0, "ignorieren");
    return { grenzen: g, rollen: r };
  };
  // </grenze-einfuegen>
  // <durchreichen>
  // Pure: fields the editor has no control for (written by the wizard) pass through load and save unchanged.
  // Without a stored value nothing is added, so templates without these keys stay exactly as they were.
  const bereichDurchreichen = (quelle, ziel) =>
    quelle.nach_vorherigem === undefined ? ziel : { ...ziel, nach_vorherigem: !!quelle.nach_vorherigem };
  const vorlageDurchreichen = (kopfzonen, ziel) => kopfzonen === undefined ? ziel : { ...ziel, kopfzonen };
  // </durchreichen>
  const kurz = (text) => {
    const vor = text.includes(":") ? text.split(":")[0] : text;
    return vor.trim().split(/\s+/).slice(0, 3).join(" ");
  };
  function neuerBereich(typ) {
    return { typ, titel: typ === "tabelle" ? "Ergebnisse" : "Text", start_anker: "", start_anker_x: 0,
      ende_anker: [], grenzen: [], rollen: [], x0: 0, x1: 1, hinweise: [], bis_ende: false, ab_anfang: false };
  }

  function knopf(text, beiKlick, klasse) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    if (klasse) b.className = klasse;
    b.addEventListener("click", beiKlick);
    return b;
  }

  // Button for a click mode inside an area card; lit up while that mode runs for that area.
  function modusKnopf(text, neu, i) {
    const an = modus === neu && aktiv === i;
    const b = knopf(text, () => modusSetzen(an ? null : neu, i));
    b.classList.toggle("gewaehlt", an);
    b.setAttribute("aria-pressed", an ? "true" : "false");
    return b;
  }

  function haken(text, an, beiAenderung) {
    const lab = document.createElement("label");
    lab.className = "haken";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = !!an;
    cb.addEventListener("change", () => beiAenderung(cb.checked));
    lab.append(cb, " " + text);
    return lab;
  }

  function chips(liste, beiEntfernen) {
    const ul = document.createElement("ul");
    ul.className = "chips";
    liste.forEach((t, i) => {
      const li = document.createElement("li");
      li.textContent = t + " ";
      li.appendChild(knopf("×", () => beiEntfernen(i), "chip-weg"));
      ul.appendChild(li);
    });
    return ul;
  }

  function modusSetzen(neu, bereichIdx) {
    modus = neu;
    if (bereichIdx !== undefined) aktiv = bereichIdx;
    const h = $("modus-hinweis");
    h.hidden = !modus;
    h.textContent = modus ? HINWEISE[modus] : "";
    document.querySelectorAll("[data-modus]").forEach((b) => {
      b.classList.toggle("gewaehlt", b.dataset.modus === modus);
      b.setAttribute("aria-pressed", b.dataset.modus === modus ? "true" : "false");
    });
    // While drawing a frame, touch drags draw instead of scrolling the page.
    $("seiten").classList.toggle("rahmen-modus", modus === "rahmen" || modus === "ausschluss");
    alles();
  }

  function steuerung() {
    const sig = $("signatur");
    sig.replaceWith(Object.assign(chips(v.signatur, (i) => { v.signatur.splice(i, 1); alles(); }), { id: "signatur" }));
    const box = $("bereiche");
    box.innerHTML = "";
    v.bereiche.forEach((b, i) => {
      const karte = document.createElement("div");
      karte.className = "bereich" + (i === aktiv ? " aktiv" : "");
      const titel = document.createElement("input");
      titel.value = b.titel;
      titel.addEventListener("input", () => { b.titel = titel.value; b.titelVonHand = true; });
      const titelLab = Object.assign(document.createElement("label"), { textContent: "Titel für Claude " });
      titelLab.append(titel);
      karte.append(Object.assign(document.createElement("p"), { className: "bereich-typ",
        textContent: `Bereich ${i + 1}: ${b.typ === "tabelle" ? "Tabelle" : "Textabschnitt"}` }), zeile(titelLab, "titel"));
      (b.hinweise || []).forEach((h) => karte.append(Object.assign(document.createElement("p"), { className: "warn-text", textContent: h })));
      karte.append(zeile(modusKnopf("Rahmen ziehen", "rahmen", i), "rahmen"));
      if (!b.ab_anfang) {
        karte.append(zeile(modusKnopf("Start wählen", "start", i), "start"));
        const start = document.createElement("input");
        start.value = b.start_anker;
        start.placeholder = "wird per Klick im Bericht eingetragen";
        start.addEventListener("input", () => { b.start_anker = start.value; markierungen(); });
        const startLab = Object.assign(document.createElement("label"), { textContent: "Start-Text " });
        startLab.append(start);
        karte.append(startLab);
      }
      karte.append(zeile(haken("ab Berichtsanfang", b.ab_anfang, (an) => {
        b.ab_anfang = an;
        // The start field is hidden now: a running start click mode must not change it any more.
        if (an && aktiv === i && modus === "start") modusSetzen(null); else alles();
      }), "ab_anfang"));
      if (!b.bis_ende) {
        karte.append(zeile(modusKnopf("Ende wählen", "ende", i), "ende"));
        karte.append(chips(b.ende_anker, (k) => { b.ende_anker.splice(k, 1); alles(); }));
      }
      karte.append(zeile(haken("bis zum Ende des Berichts", b.bis_ende, (an) => {
        b.bis_ende = an;
        // The end texts are hidden now: a running end click mode must not change them any more.
        if (an && aktiv === i && modus === "ende") modusSetzen(null); else alles();
      }), "bis_ende"));
      const status = Object.assign(document.createElement("p"), { className: "klein bereich-status" });
      status.dataset.status = String(i);
      const seitenZeile = Object.assign(document.createElement("p"), { className: "klein bereich-status" });
      seitenZeile.dataset.seitenzeile = String(i);
      karte.append(status, seitenZeile);
      if (b.typ === "tabelle") {
        karte.append(zeile(modusKnopf("Spaltengrenzen setzen", "spalten", i), "spalten"));
        const g = [...b.grenzen].sort((x, y) => x - y);
        if (g.length > 1) {
          const kopf = document.createElement("div");
          kopf.className = "titelzeile";
          kopf.append(Object.assign(document.createElement("p"), { className: "klein", textContent: "Was steht in welcher Spalte?" }), info("rollen"), info("linie_weg"));
          karte.append(kopf);
        }
        for (let k = 0; k < g.length - 1; k++) {
          const sel = document.createElement("select");
          sel.id = `rolle-${i}-${k}`;
          sel.setAttribute("aria-label", `Rolle Spalte ${k + 1}`);
          ROLLEN.forEach(([wert, text]) => sel.append(new Option(text, wert)));
          sel.value = b.rollen[k] || VORBELEGUNG[k] || "ignorieren";
          b.rollen[k] = sel.value;
          sel.addEventListener("change", () => { b.rollen[k] = sel.value; });
          const lab = document.createElement("label");
          lab.textContent = `Spalte ${k + 1} `;
          lab.append(sel);
          karte.append(lab);
        }
        karte.append(zeile(knopf("Grenzen löschen", () => { b.grenzen = []; b.rollen = []; alles(); }, "zweitrangig"), "grenzen_loeschen"));
      }
      karte.append(zeile(knopf("Bereich entfernen", () => { v.bereiche.splice(i, 1); aktiv = 0; alles(); }, "zweitrangig"), "entfernen"));
      box.append(karte);
    });
    ausschlussListe();
  }

  // One card per exclusion: title, "only on this page" checkbox, remove button.
  function ausschlussListe() {
    const liste = $("ausschluesse");
    liste.innerHTML = "";
    v.ausschluesse.forEach((a, i) => {
      const karte = document.createElement("div");
      karte.className = "bereich ausschluss";
      const titel = document.createElement("input");
      titel.value = a.titel;
      titel.addEventListener("input", () => { a.titel = titel.value; });
      const titelLab = Object.assign(document.createElement("label"), { textContent: `Ausgeschlossene Stelle ${i + 1} ` });
      titelLab.append(titel);
      karte.append(titelLab);
      (a.hinweise || []).forEach((h) => karte.append(Object.assign(document.createElement("p"), { className: "warn-text", textContent: h })));
      karte.append(haken("nur auf dieser Seite", a.nur_seite !== null && a.nur_seite !== undefined, (an) => {
        a.nur_seite = an ? ausschlussSeite(a) : null;
        alles();
      }));
      const weg = knopf("×", () => { v.ausschluesse.splice(i, 1); alles(); }, "zweitrangig");
      weg.setAttribute("aria-label", `Ausgeschlossene Stelle ${i + 1} entfernen`);
      weg.title = "Stelle wieder einbeziehen";
      karte.append(weg);
      liste.append(karte);
    });
  }

  const ausschlussAlsBereich = (a) => ({ start_anker: a.start_anker,
    ende_anker: Array.isArray(a.ende_anker) ? a.ende_anker : (a.ende_anker ? [a.ende_anker] : []),
    x0: a.x0, x1: a.x1, bis_ende: false, ab_anfang: false });

  // Page (0-based) an exclusion belongs to when it is limited to one page.
  function ausschlussSeite(a) {
    if (a.nur_seite !== null && a.nur_seite !== undefined) return a.nur_seite;
    if (a.gefunden !== undefined) return a.gefunden;
    const f = bereichGrenzen(ausschlussAlsBereich(a), seiten, v.seitenkopf_bis);
    return f ? f.start.s : 0;
  }

  // Draggable line. ziel: "kopf" | "fuss" | index into the active area's grenzen.
  function linie(art, wert, ziel, beschriftung) {
    const d = document.createElement("div");
    d.className = "linie " + art;
    d.dataset.ziel = ziel;
    if (art === "waagrecht") d.style.top = wert * 100 + "%";
    else d.style.left = wert * 100 + "%";
    if (ziel === "kopf" || ziel === "fuss") d.classList.toggle("gewaehlt", modus === ziel);
    if (beschriftung) d.append(Object.assign(document.createElement("span"), { textContent: beschriftung }));
    d.addEventListener("click", (e) => e.stopPropagation()); // a drag must not count as a click on the page
    d.addEventListener("pointerdown", (e) => ziehenStart(e, d));
    return d;
  }

  // Delete handle on an inner column line; sk = index into the sorted boundaries.
  function weg(sk) {
    const b = v.bereiche[aktiv];
    const k = knopf("×", () => {
      ({ grenzen: b.grenzen, rollen: b.rollen } = grenzeLoeschen(b.grenzen, b.rollen, sk));
      alles();
    }, "linie-weg");
    k.setAttribute("aria-label", "Spaltenlinie löschen");
    k.title = "Spaltenlinie löschen";
    k.addEventListener("pointerdown", (e) => e.stopPropagation());
    return k;
  }

  function ziehenStart(e, griff) {
    e.preventDefault();
    e.stopPropagation();
    const ebene = griff.parentElement;
    const ziel = griff.dataset.ziel;
    const waagrecht = griff.classList.contains("waagrecht");
    const b = v.bereiche[aktiv];
    griff.setPointerCapture(e.pointerId);
    griff.classList.add("zieht");
    const bewegen = (ev) => {
      const r = ebene.getBoundingClientRect();
      let w = waagrecht ? (ev.clientY - r.top) / r.height : (ev.clientX - r.left) / r.width;
      w = Math.min(1, Math.max(0, w));
      if (ziel === "kopf") v.seitenkopf_bis = w = runden(Math.min(w, v.seitenfuss_ab - 0.01));
      else if (ziel === "fuss") v.seitenfuss_ab = w = runden(Math.max(w, v.seitenkopf_bis + 0.01));
      else if (b) b.grenzen[Number(ziel)] = w = runden(w);
      // Move the same line on every page without re-rendering (keeps the pointer capture).
      document.querySelectorAll(`.linie[data-ziel="${ziel}"]`).forEach((l) => {
        if (waagrecht) l.style.top = w * 100 + "%"; else l.style.left = w * 100 + "%";
      });
      schattenSetzen();
    };
    const ende = () => {
      griff.removeEventListener("pointermove", bewegen);
      griff.removeEventListener("pointerup", ende);
      griff.removeEventListener("pointercancel", ende);
      if (b && ziel !== "kopf" && ziel !== "fuss") ({ grenzen: b.grenzen, rollen: b.rollen } = grenzenDedupe(b.grenzen, b.rollen));
      alles();
    };
    griff.addEventListener("pointermove", bewegen);
    griff.addEventListener("pointerup", ende);
    griff.addEventListener("pointercancel", ende);
  }

  // Grey out what the header and footer lines cut away.
  function schattenSetzen() {
    document.querySelectorAll(".schatten.oben").forEach((el) => { el.style.height = v.seitenkopf_bis * 100 + "%"; });
    document.querySelectorAll(".schatten.unten").forEach((el) => { el.style.top = v.seitenfuss_ab * 100 + "%"; });
  }

  function markierungen() {
    const b = v.bereiche[aktiv];
    document.querySelectorAll(".seite").forEach((seitenEl) => {
      const ebene = seitenEl.querySelector(".ebene");
      ebene.querySelectorAll(".linie, .schatten, .bereich-flaeche, .ausschluss-flaeche, .spalten-etikett").forEach((l) => l.remove());
      ebene.append(Object.assign(document.createElement("div"), { className: "schatten oben" }),
        Object.assign(document.createElement("div"), { className: "schatten unten" }),
        linie("waagrecht", v.seitenkopf_bis, "kopf", "Kopf"), linie("waagrecht", v.seitenfuss_ab, "fuss", "Fuß"));
      if (b && b.typ === "tabelle") {
        const sortiert = [...b.grenzen].sort((p, q) => p - q);
        b.grenzen.forEach((x, k) => {
          const l = linie("senkrecht", x, String(k));
          const sk = sortiert.indexOf(x);
          if (sk > 0 && sk < sortiert.length - 1) l.append(weg(sk));
          ebene.append(l);
        });
      }
      ebene.querySelectorAll(".box").forEach((el) => {
        const t = el.title;
        el.classList.toggle("sig", v.signatur.includes(t));
        el.classList.toggle("start", v.bereiche.some((x) => beginnt(t, x.start_anker)));
        el.classList.toggle("ende", v.bereiche.some((x) => x.ende_anker.some((e) => beginnt(t, e))));
        el.classList.remove("feld", "feld-beschriftung");
        delete el.dataset.feld;
      });
    });
    bereichFlaechen();
    ausschlussFlaechen();
    spaltenEtiketten();
    statusSetzen();
    feldMarken();
    schattenSetzen();
    seitenNavAktualisieren();
  }

  // Role label per column at the top of the active table area, on every page that shows the area.
  function spaltenEtiketten() {
    const b = v.bereiche[aktiv];
    if (!b || b.typ !== "tabelle") return;
    const f = bereichGrenzenFinden(b);
    if (!f) return;
    const g = [...b.grenzen].sort((x, y) => x - y);
    const ebenen = [...document.querySelectorAll(".seite")].map((el) => el.querySelector(".ebene"));
    const letzte = f.ende ? f.ende.s : seiten.length - 1;
    for (let s = f.start.s; s <= letzte; s++) {
      const oben = s === f.start.s ? f.start.y : v.seitenkopf_bis;
      for (let k = 0; k < g.length - 1; k++) {
        const rolle = b.rollen[k] || "ignorieren";
        const text = (ROLLEN.find(([w]) => w === rolle) || [0, rolle])[1];
        const e = knopf(text, () => { const sel = $(`rolle-${aktiv}-${k}`); if (sel) sel.focus(); }, "spalten-etikett");
        e.title = `Spalte ${k + 1}: ${text}`;
        e.setAttribute("aria-label", `Spalte ${k + 1}: ${text}. Zur Auswahl springen`);
        // Strip sits just above the area, clamped inside the page. While a click mode runs it lets clicks through to the report.
        e.classList.toggle("durch", !!modus);
        Object.assign(e.style, { left: g[k] * 100 + "%", width: (g[k + 1] - g[k]) * 100 + "%",
          top: `max(0px, calc(${oben * 100}% - 48px))` });
        e.addEventListener("pointerdown", (ev) => ev.stopPropagation());
        e.addEventListener("click", (ev) => ev.stopPropagation());
        ebenen[s].append(e);
      }
    }
  }

  // Status line per area card: where the app finds start and end in this report.
  function statusSetzen() {
    document.querySelectorAll("[data-status]").forEach((p) => {
      const b = v.bereiche[Number(p.dataset.status)];
      if (!b) return;
      const f = bereichGrenzenFinden(b);
      const start = b.ab_anfang ? "Start: Berichtsanfang"
        : f ? `Start: „${b.start_anker}“ (Seite ${f.start.s + 1})`
        : b.start_anker ? `Start: „${b.start_anker}“ (nicht gefunden)` : "Start: noch nicht gewählt";
      const ende = b.bis_ende ? "Ende: Berichtsende"
        : f && f.ende ? `Ende: „${f.ende.anker}“ (Seite ${f.ende.s + 1})`
        : b.ende_anker.length ? "Ende: nicht gefunden – bis Berichtsende" : "Ende: noch nicht gewählt";
      p.textContent = `${start} · ${ende}`;
    });
    document.querySelectorAll("[data-seitenzeile]").forEach((p) => {
      const b = v.bereiche[Number(p.dataset.seitenzeile)];
      const r = b && bereichSeiten(b, seiten, v.seitenkopf_bis, v.seitenfuss_ab);
      if (!r) { p.textContent = ""; return; }
      const offen = b.bis_ende || !bereichGrenzenFinden(b).ende;
      p.textContent = r.von === r.bis && !offen ? `Seite ${r.von + 1}`
        : `Seiten ${r.von + 1}–${r.bis + 1}${offen ? " (bis Ende)" : ""}`;
    });
  }

  const bereichGrenzenFinden = (b) => bereichGrenzen(b, seiten, v.seitenkopf_bis);

  // Translucent surface per area: from its start box to the first end box after it (else document end), page by page.
  function bereichFlaechen() {
    const ebenen = [...document.querySelectorAll(".seite")].map((el) => el.querySelector(".ebene"));
    v.bereiche.forEach((b, i) => {
      const x0 = b.x0 ?? 0, x1 = b.x1 ?? 1;
      const f = bereichGrenzenFinden(b);
      if (!f) return;
      const { start, ende } = f;
      const letzte = ende ? ende.s : seiten.length - 1;
      for (let s = start.s; s <= letzte; s++) {
        const oben = s === start.s ? start.y : v.seitenkopf_bis;
        const unten = ende && s === ende.s ? ende.y : v.seitenfuss_ab;
        if (unten <= oben) continue;
        const fl = document.createElement("div");
        fl.className = "bereich-flaeche" + (i === aktiv ? " aktiv" : "");
        Object.assign(fl.style, { left: x0 * 100 + "%", width: (x1 - x0) * 100 + "%", top: oben * 100 + "%", height: (unten - oben) * 100 + "%" });
        if (s === start.s) fl.append(Object.assign(document.createElement("span"),
          { textContent: `Bereich ${i + 1}: ${b.typ === "tabelle" ? "Tabelle" : "Text"}` }));
        ebenen[s].append(fl);
      }
    });
  }

  // Grey hatched surface per exclusion; on one page only when nur_seite is set.
  function ausschlussFlaechen() {
    const ebenen = [...document.querySelectorAll(".seite")].map((el) => el.querySelector(".ebene"));
    v.ausschluesse.forEach((a, i) => {
      const einzeln = a.nur_seite !== null && a.nur_seite !== undefined;
      if (einzeln && !seiten[a.nur_seite]) return;
      const f = einzeln
        ? bereichGrenzen(ausschlussAlsBereich(a), [seiten[a.nur_seite]], v.seitenkopf_bis)
        : bereichGrenzen(ausschlussAlsBereich(a), seiten, v.seitenkopf_bis);
      if (!f) return;
      const versatz = einzeln ? a.nur_seite : 0;
      const startS = f.start.s + versatz;
      const endeS = f.ende ? f.ende.s + versatz : (einzeln ? a.nur_seite : seiten.length - 1);
      for (let s = startS; s <= endeS; s++) {
        const oben = s === startS ? f.start.y : v.seitenkopf_bis;
        const unten = f.ende && s === endeS ? f.ende.y : v.seitenfuss_ab;
        if (unten <= oben) continue;
        const fl = document.createElement("div");
        fl.className = "ausschluss-flaeche";
        Object.assign(fl.style, { left: a.x0 * 100 + "%", width: (a.x1 - a.x0) * 100 + "%", top: oben * 100 + "%", height: (unten - oben) * 100 + "%" });
        if (s === startS) fl.append(Object.assign(document.createElement("span"), { textContent: `Ausgeschlossen: ${a.titel || i + 1}` }));
        ebenen[s].append(fl);
      }
    });
  }

  // Page navigation: one 48px button per page, green dot when a section covers the page, "Grafik" when the page has no text.
  let seitenBeobachter = null;
  const sichtbar = new Map();
  function seitenNavBauen() {
    const nav = $("seiten-nav");
    nav.innerHTML = "";
    seiten.forEach((seite, i) => {
      const k = document.createElement("button");
      k.type = "button";
      k.className = "seiten-knopf";
      k.dataset.seite = String(i);
      k.append(Object.assign(document.createElement("span"), { className: "nr", textContent: String(i + 1) }));
      if (seite.boxen.length === 0) k.append(Object.assign(document.createElement("span"), { className: "grafik", textContent: "Grafik" }));
      k.addEventListener("click", () => {
        const weich = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        document.querySelectorAll(".seite")[i].scrollIntoView({ behavior: weich ? "smooth" : "auto", block: "start" });
      });
      nav.append(k);
    });
    if (seitenBeobachter) seitenBeobachter.disconnect();
    sichtbar.clear();
    if (typeof IntersectionObserver === "undefined") return;
    seitenBeobachter = new IntersectionObserver((eintraege) => {
      eintraege.forEach((e) => sichtbar.set(Number(e.target.dataset.seite), e.intersectionRatio));
      let beste = -1, wert = 0;
      sichtbar.forEach((r, i) => { if (r > wert) { wert = r; beste = i; } });
      nav.querySelectorAll(".seiten-knopf").forEach((k) => {
        const an = Number(k.dataset.seite) === beste;
        k.classList.toggle("sichtbar", an);
        if (an) k.setAttribute("aria-current", "true"); else k.removeAttribute("aria-current");
      });
    }, { threshold: [0, 0.1, 0.25, 0.5, 0.75, 1] });
    document.querySelectorAll(".seite").forEach((el, i) => { el.dataset.seite = String(i); seitenBeobachter.observe(el); });
  }

  function seitenNavAktualisieren() {
    const bereiche = v.bereiche.map((b) => bereichSeiten(b, seiten, v.seitenkopf_bis, v.seitenfuss_ab)).filter(Boolean);
    document.querySelectorAll("#seiten-nav .seiten-knopf").forEach((k) => {
      const i = Number(k.dataset.seite);
      const gedeckt = bereiche.some((r) => r.von <= i && i <= r.bis);
      const grafik = seiten[i].boxen.length === 0;
      k.classList.toggle("gedeckt", gedeckt);
      k.setAttribute("aria-label", `Seite ${i + 1}${grafik ? ", Grafik ohne Text" : ""}${gedeckt ? ", von einem Bereich abgedeckt" : ""}`);
    });
  }

  // Same lookup as the server (vorlage.feld_finden): first label box, value in the same box or right next to it.
  function feldFinden(anker) {
    for (const seite of seiten) {
      const sortiert = [...seite.boxen].sort((a, c) => a.y0 - c.y0 || a.x0 - c.x0);
      for (const box of sortiert) {
        if (!beginnt(box.text, anker)) continue;
        let rest = "";
        if (box.text.includes(":")) {
          const [vor, ...nach] = box.text.split(":");
          if (beginnt(vor, anker)) rest = nach.join(":").trim();
        } else {
          const r = box.text.slice(anker.length).replace(/^[ .:-]+|[ .:-]+$/g, "");
          if (/\d/.test(r)) rest = r;
        }
        if (rest) return { beschriftung: box, wert: box, text: rest };
        const h = box.y1 - box.y0;
        const nachbarn = seite.boxen.filter((o) => o !== box && o.x0 >= box.x1 - 0.005 &&
          Math.abs((o.y0 + o.y1) / 2 - (box.y0 + box.y1) / 2) < h * 0.6);
        nachbarn.sort((a, c) => a.x0 - c.x0);
        if (nachbarn.length) return { beschriftung: box, wert: nachbarn[0], text: nachbarn[0].text };
      }
    }
    return null;
  }

  function feldMarken() {
    [["probendatum", "Probendatum"], ["geburtsdatum", "Geburtsdatum"], ["befunddatum", "Befunddatum"]].forEach(([rolle, name]) => {
      const anker = $("anker-" + rolle).value.trim();
      const treffer = anker ? feldFinden(anker) : null;
      const info = $("gelesen-" + rolle);
      const istDatum = !!(treffer && treffer.wert && treffer.wert.datum);
      info.textContent = !anker ? "" : !treffer ? "Nicht gefunden – bitte das Datum im Bericht anklicken."
        : istDatum ? `Gelesen: ${treffer.text}` : `Gelesen: „${treffer.text}“ – das ist kein Datum. Bitte das Datum im Bericht anklicken.`;
      info.classList.toggle("warn-text", !!anker && !istDatum);
      if (!treffer) return;
      if (treffer.beschriftung !== treffer.wert) treffer.beschriftung.el.classList.add("feld-beschriftung");
      treffer.wert.el.classList.add("feld");
      treffer.wert.el.dataset.feld = name;
    });
  }

  function alles() {
    steuerung();
    markierungen();
  }

  function ankerFuer(seite, box) {
    if (box.text.includes(":")) {
      const vor = box.text.split(":")[0].trim();
      // Only a real label ("Entnahme: 14.03.2025"): letters, no digits - not the date/time itself ("14.03.2025 08:15").
      if (/[a-zäöüß]/i.test(vor) && !/\d/.test(vor) && /\d/.test(box.text.split(":").slice(1).join(":"))) return vor;
    }
    const h = box.y1 - box.y0;
    const links = seite.boxen.filter((o) => o !== box && o.x1 <= box.x0 + 0.005 &&
      Math.abs((o.y0 + o.y1) / 2 - (box.y0 + box.y1) / 2) < h * 0.6);
    links.sort((a, c) => c.x1 - a.x1);
    return links.length ? kurz(links[0].text) : "";
  }

  // Lab name guess: a letterhead word on the upper part of page 1, else the tallest text there. No digits (no addresses, no IDs).
  function laborVorschlag() {
    const s = seiten[0];
    if (!s) return "";
    const oben = s.boxen.filter((b) => b.y0 < 0.25 && !/\d/.test(b.text) && b.text.trim().length >= 3);
    const treffer = oben.filter((b) => LABOR_WORTE.test(b.text)).sort((a, c) => a.y0 - c.y0);
    if (treffer.length) return treffer[0].text.trim();
    const hoch = [...oben].sort((a, c) => (c.y1 - c.y0) - (a.y1 - a.y0));
    return hoch.length ? hoch[0].text.trim() : "";
  }

  // Fill lab and template name unless the user has typed into them.
  function namenVorschlagen(labor) {
    if (!labor) return;
    if (!vonHand.labor) $("labor").value = labor;
    if (!vonHand.vorlagenname) $("vorlagenname").value = `${$("labor").value.trim()} Standard`;
  }

  function boxKlick(seite, box) {
    const b = v.bereiche[aktiv];
    if (modus === "signatur" && !v.signatur.includes(box.text)) {
      v.signatur.push(box.text);
      if (v.signatur.length === 1) namenVorschlagen(box.text.trim());
    }
    else if (modus === "start" && b) { b.start_anker = kurz(box.text); b.start_anker_x = runden(box.x0); }
    else if (modus === "ende" && b) { const k = kurz(box.text); if (!b.ende_anker.includes(k)) b.ende_anker.push(k); }
    else if (["probendatum", "geburtsdatum", "befunddatum"].includes(modus)) $("anker-" + modus).value = ankerFuer(seite, box);
    else return false;
    alles();
    return true;
  }

  function flaecheKlick(x, y) {
    const b = v.bereiche[aktiv];
    if (modus === "kopf") v.seitenkopf_bis = runden(Math.min(y, v.seitenfuss_ab - 0.01));
    else if (modus === "fuss") v.seitenfuss_ab = runden(Math.max(y, v.seitenkopf_bis + 0.01));
    else if (modus === "spalten" && b) {
      ({ grenzen: b.grenzen, rollen: b.rollen } = grenzeEinfuegen(b.grenzen, b.rollen, runden(x)));
      ({ grenzen: b.grenzen, rollen: b.rollen } = grenzenDedupe(b.grenzen, b.rollen));
    }
    else return;
    alles();
  }

  function seitenZeichnen() {
    const ziel = $("seiten");
    ziel.innerHTML = "";
    seiten.forEach((seite) => {
      const el = document.createElement("div");
      el.className = "seite";
      const img = document.createElement("img");
      img.src = seite.bild;
      img.alt = `Seite ${seite.nr + 1}`;
      const ebene = document.createElement("div");
      ebene.className = "ebene";
      seite.boxen.forEach((box) => {
        const d = document.createElement("div");
        d.className = "box";
        d.title = box.text;
        box.el = d;
        Object.assign(d.style, { left: box.x0 * 100 + "%", top: box.y0 * 100 + "%",
          width: (box.x1 - box.x0) * 100 + "%", height: (box.y1 - box.y0) * 100 + "%" });
        d.addEventListener("click", (e) => {
          if (["kopf", "fuss", "spalten", "rahmen", "ausschluss"].includes(modus)) return; // Klick laeuft zur Flaeche durch
          if (boxKlick(seite, box)) e.stopPropagation();
        });
        ebene.append(d);
      });
      ebene.addEventListener("click", (e) => {
        const r = ebene.getBoundingClientRect();
        flaecheKlick((e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height);
      });
      ebene.addEventListener("pointerdown", (e) => rahmenStart(e));
      el.append(img, ebene);
      ziel.append(el);
    });
    seitenNavBauen();
  }

  // Draw a frame across one or more pages; on release ask the server for an area proposal.
  function rahmenStart(e) {
    if (!(modus === "ausschluss" || (modus === "rahmen" && v.bereiche[aktiv])) || (e.button !== undefined && e.button !== 0)) return;
    e.preventDefault();
    const huelle = $("seiten");
    const rects = () => [...document.querySelectorAll(".seite")].map((el) => el.getBoundingClientRect());
    const von = zeigerPosition(e.clientX, e.clientY, rects());
    let bis = von;
    huelle.setPointerCapture(e.pointerId);
    const geordnet = () => {
      const vorn = von.seite < bis.seite || (von.seite === bis.seite && von.y <= bis.y);
      const [a, c] = vorn ? [von, bis] : [bis, von];
      return { a, c, x0: Math.min(von.x, bis.x), x1: Math.max(von.x, bis.x) };
    };
    const zeichnen = () => {
      document.querySelectorAll(".rahmen-zieh").forEach((d) => d.remove());
      const { a, c, x0, x1 } = geordnet();
      const ebenen = document.querySelectorAll(".seite .ebene");
      for (let s = a.seite; s <= c.seite; s++) {
        const oben = s === a.seite ? a.y : 0, unten = s === c.seite ? c.y : 1;
        const d = document.createElement("div");
        d.className = "rahmen-zieh";
        Object.assign(d.style, { left: x0 * 100 + "%", width: (x1 - x0) * 100 + "%", top: oben * 100 + "%", height: (unten - oben) * 100 + "%" });
        ebenen[s].append(d);
      }
    };
    const bewegen = (ev) => { bis = zeigerPosition(ev.clientX, ev.clientY, rects()); zeichnen(); };
    const aufraeumen = () => {
      huelle.removeEventListener("pointermove", bewegen);
      huelle.removeEventListener("pointerup", los);
      huelle.removeEventListener("pointercancel", aufraeumen);
      document.querySelectorAll(".rahmen-zieh").forEach((d) => d.remove());
    };
    const los = (ev) => {
      bis = zeigerPosition(ev.clientX, ev.clientY, rects());
      const { a, c, x0, x1 } = geordnet();
      aufraeumen();
      const hoch = (c.seite - a.seite) + (c.y - a.y);
      if (x1 - x0 < 0.01 || hoch < 0.01) return; // tiny drag: ignore
      rahmenAnfrage({ seite_von: a.seite, y_von: runden(a.y), seite_bis: c.seite, y_bis: runden(c.y), x0: runden(x0), x1: runden(x1) });
    };
    huelle.addEventListener("pointermove", bewegen);
    huelle.addEventListener("pointerup", los);
    huelle.addEventListener("pointercancel", aufraeumen);
  }

  async function rahmenAnfrage(rahmen) {
    const ausschliessen = modus === "ausschluss";
    const b = v.bereiche[aktiv];
    if (!b && !ausschliessen) return;
    const fehler = $("editor-fehler");
    fehler.hidden = true;
    try {
      const r = await fetch(`/api/dokumente/${dokId}/bereich-vorschlag`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ typ: ausschliessen ? "ausschluss" : b.typ, rahmen, seitenkopf_bis: v.seitenkopf_bis, seitenfuss_ab: v.seitenfuss_ab }),
      });
      const daten = await r.json();
      if (!r.ok) { fehler.textContent = daten.fehler || "Vorschlag fehlgeschlagen."; fehler.hidden = false; return; }
      if (ausschliessen) {
        const a = daten.ausschluss;
        v.ausschluesse.push({ titel: a.titel || "", start_anker: a.start_anker, ende_anker: a.ende_anker, start_anker_x: a.start_anker_x,
          x0: a.x0, x1: a.x1, nur_seite: a.nur_seite ?? null, gefunden: a.nur_seite ?? rahmen.seite_von, hinweise: daten.hinweise || [] });
        modusSetzen(null);
        return;
      }
      const n = daten.bereich, sp = n.spalten || [];
      b.start_anker = n.start_anker;
      b.start_anker_x = n.start_anker_x;
      b.ende_anker = [...n.ende_anker];
      b.x0 = n.x0 ?? 0;
      b.x1 = n.x1 ?? 1;
      b.grenzen = sp.length ? [sp[0].x0, ...sp.map((s) => s.x1)] : [];
      b.rollen = sp.map((s) => s.rolle);
      b.hinweise = daten.hinweise || [];
      b.ab_anfang = false;
      b.bis_ende = false;
      if (!b.titelVonHand && n.titel) b.titel = n.titel;
      modusSetzen(null);
    } catch (err) {
      fehler.textContent = "Vorschlag fehlgeschlagen.";
      fehler.hidden = false;
    }
  }

  function ausVorlage(vorlage) {
    $("labor").value = vorlage.labor || "";
    $("vorlagenname").value = vorlage.einmalig ? "" : vorlage.name || "";
    v.signatur = [...(vorlage.signatur || [])];
    v.seitenkopf_bis = vorlage.seitenkopf_bis || 0;
    v.seitenfuss_ab = vorlage.seitenfuss_ab ?? 1;
    v.kopfzonen = vorlage.kopfzonen;
    v.bereiche = (vorlage.bereiche || []).map((b) => ({
      nach_vorherigem: b.nach_vorherigem,
      typ: b.typ, titel: b.titel, start_anker: b.start_anker, start_anker_x: b.start_anker_x,
      ende_anker: [...b.ende_anker], x0: b.x0 ?? 0, x1: b.x1 ?? 1, hinweise: [],
      bis_ende: b.bis_ende ?? false, ab_anfang: b.ab_anfang ?? false,
      grenzen: b.spalten && b.spalten.length ? [b.spalten[0].x0, ...b.spalten.map((s) => s.x1)] : [],
      rollen: (b.spalten || []).map((s) => s.rolle),
      // A saved title counts as chosen by hand: redrawing the frame must not overwrite it.
      titelVonHand: !!(b.titel && b.titel.trim()),
    }));
    v.ausschluesse = (vorlage.ausschluesse || []).map((a) => ({
      titel: a.titel || "", start_anker: a.start_anker, ende_anker: a.ende_anker ?? [], start_anker_x: a.start_anker_x ?? 0,
      x0: a.x0 ?? 0, x1: a.x1 ?? 1, nur_seite: a.nur_seite ?? null, hinweise: [],
    }));
    (vorlage.felder || []).forEach((f) => { const i = $("anker-" + f.rolle); if (i) i.value = f.anker; });
    $("fussnoten").checked = !!vorlage.fussnoten_marker;
  }

  function vorlageBauen(speichern) {
    const felder = ["probendatum", "geburtsdatum", "befunddatum"]
      .map((rolle) => ({ rolle, anker: $("anker-" + rolle).value.trim() }))
      .filter((f) => f.anker);
    return vorlageDurchreichen(v.kopfzonen, {
      name: $("vorlagenname").value.trim() || (speichern ? "" : "Einzeldokument"),
      labor: $("labor").value.trim(),
      signatur: v.signatur,
      seitenkopf_bis: v.seitenkopf_bis,
      seitenfuss_ab: v.seitenfuss_ab,
      bereiche: v.bereiche.map((b) => {
        const g = [...b.grenzen].sort((x, y) => x - y);
        const spalten = [];
        if (b.typ === "tabelle") for (let k = 0; k < g.length - 1; k++)
          spalten.push({ rolle: b.rollen[k] || "ignorieren", x0: g[k], x1: g[k + 1] });
        return bereichDurchreichen(b, { typ: b.typ, titel: b.titel.trim(), start_anker: b.start_anker.trim(),
          start_anker_x: b.start_anker_x, ende_anker: b.ende_anker, spalten, x0: b.x0 ?? 0, x1: b.x1 ?? 1,
          bis_ende: !!b.bis_ende, ab_anfang: !!b.ab_anfang });
      }),
      ausschluesse: v.ausschluesse.map((a) => ({ titel: (a.titel || "").trim(), start_anker: a.start_anker, ende_anker: a.ende_anker,
        start_anker_x: a.start_anker_x, x0: a.x0, x1: a.x1, nur_seite: a.nur_seite ?? null })),
      felder,
      fussnoten_marker: $("fussnoten").checked,
      einmalig: !speichern,
    });
  }

  async function absenden(speichern) {
    const fehler = $("editor-fehler");
    fehler.hidden = true;
    const r = await fetch(`/api/dokumente/${dokId}/vorlage`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ vorlage: vorlageBauen(speichern), speichern }),
    });
    const daten = await r.json();
    if (r.ok) { window.location.href = daten.weiter; return; }
    fehler.textContent = daten.fehler || "Speichern fehlgeschlagen.";
    fehler.hidden = false;
  }

  document.querySelectorAll("[data-info]").forEach((el) => el.replaceWith(info(el.dataset.info)));
  document.querySelectorAll("[data-modus]").forEach((b) =>
    b.addEventListener("click", () => modusSetzen(modus === b.dataset.modus ? null : b.dataset.modus)));
  const bereichHinzu = (typ) => { v.bereiche.push(neuerBereich(typ)); modusSetzen("rahmen", v.bereiche.length - 1); };
  $("neu-tabelle").addEventListener("click", () => bereichHinzu("tabelle"));
  $("neu-text").addEventListener("click", () => bereichHinzu("text"));
  $("ganzer-bericht").addEventListener("click", async () => {
    const fehler = $("editor-fehler");
    fehler.hidden = true;
    try {
      const r = await fetch(`/api/dokumente/${dokId}/ganzer-bericht`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ seitenkopf_bis: v.seitenkopf_bis, seitenfuss_ab: v.seitenfuss_ab }),
      });
      const daten = await r.json();
      if (!r.ok) { fehler.textContent = daten.fehler || "Der Bericht konnte nicht übernommen werden."; fehler.hidden = false; return; }
      const n = daten.bereich;
      v.bereiche.push({ ...neuerBereich("text"), titel: n.titel || "Bericht", start_anker: n.start_anker || "", start_anker_x: n.start_anker_x ?? 0,
        ende_anker: [...(n.ende_anker || [])], x0: n.x0 ?? 0, x1: n.x1 ?? 1, bis_ende: n.bis_ende !== false, ab_anfang: n.ab_anfang !== false });
      aktiv = v.bereiche.length - 1;
      modusSetzen(null);
    } catch (err) {
      fehler.textContent = "Der Bericht konnte nicht übernommen werden.";
      fehler.hidden = false;
    }
  });
  ["anker-probendatum", "anker-geburtsdatum", "anker-befunddatum"].forEach((id) => $(id).addEventListener("input", markierungen));
  $("labor").addEventListener("input", () => {
    vonHand.labor = $("labor").value.trim() !== "";
    if (!vonHand.vorlagenname && vonHand.labor) $("vorlagenname").value = `${$("labor").value.trim()} Standard`;
  });
  $("vorlagenname").addEventListener("input", () => { vonHand.vorlagenname = $("vorlagenname").value.trim() !== ""; });
  $("speichern").addEventListener("click", () => absenden(true));
  $("einmalig").addEventListener("click", () => absenden(false));

  fetch(`/api/dokumente/${dokId}/seiten`).then((r) => r.json()).then((daten) => {
    seiten = daten.seiten;
    if (daten.vorlage) ausVorlage(daten.vorlage);
    else {
      v.bereiche.push(neuerBereich("tabelle"));
      const labor = laborVorschlag();
      if (labor) { v.signatur.push(labor); namenVorschlagen(labor); }
    }
    seitenZeichnen();
    alles();
  });
})();
