// Shared finding cards for wizard step 5 "Ergebnis" (schwaerz.js) and the PDF check page (pdf_pruefung.js).
// The server decides everything (stufe, texts, actions, risk); this file only shows it. Blocking stays with
// status == "offen" on the server: nothing here downgrades or closes a finding by itself.
// All data goes in via textContent only, never parsed as HTML. Global: window.FundKarten.
(function () {
  "use strict";

  // Pure helpers, also executed by the Node tests (tests/test_fund_karten_js.py). They live inside the
  // function scope so they never clash with the global helpers of other scripts on the same page.
  // <fund-karten-helfer>
  const STUFEN = ["stopp", "entscheiden", "erledigt"];
  const STUFE_WORT = { stopp: "Stopp", entscheiden: "Bitte entscheiden", erledigt: "Erledigt" };
  const RISIKO_STUFEN = ["kein", "niedrig", "mittel", "hoch"];
  // A finding without status counts as open (fail closed, like offeneFunde on the check page).
  function istOffen(fund) {
    const s = fund && fund.status;
    return s === undefined || s === null || s === "offen";
  }
  // Level of a finding. The server sends "stufe"; without it hard findings stop, soft ones ask. An open finding
  // is never shown as done, even if the server says so; a resolved one is always done.
  function stufeVon(fund) {
    if (!istOffen(fund)) return "erledigt";
    if (fund && (fund.stufe === "stopp" || fund.stufe === "entscheiden")) return fund.stufe;
    return fund && fund.hart ? "stopp" : "entscheiden";
  }
  function seitenRang(fund) {
    return Number.isInteger(fund && fund.seite) ? fund.seite : -1;  // findings without a page come first
  }
  // Stop before decide before done; then by page; otherwise the server order stays.
  function sortiert(funde) {
    return (funde || []).map((f, i) => [f, i]).sort((a, b) =>
      (STUFEN.indexOf(stufeVon(a[0])) - STUFEN.indexOf(stufeVon(b[0])))
      || (seitenRang(a[0]) - seitenRang(b[0])) || (a[1] - b[1])).map((p) => p[0]);
  }
  function zaehlen(funde) {
    const n = { stopp: 0, entscheiden: 0, erledigt: 0, offen: 0 };
    (funde || []).forEach((f) => { n[stufeVon(f)] += 1; if (istOffen(f)) n.offen += 1; });
    return n;
  }
  // HTML id of a card: "fund-" plus the key with every character outside [A-Za-z0-9-] written as _<hex>_,
  // so different keys never get the same id.
  function ankerId(schluessel) {
    return "fund-" + Array.from(String(schluessel === undefined || schluessel === null ? "" : schluessel))
      .map((c) => (/^[A-Za-z0-9-]$/.test(c) ? c : `_${c.codePointAt(0).toString(16)}_`)).join("");
  }
  function nummerZeichen(n) {
    return Number.isInteger(n) && n >= 1 && n <= 20 ? String.fromCodePoint(0x245f + n) : `(${n})`;
  }
  function titelVon(fund) {
    if (fund && fund.titel) return fund.titel;
    const text = (fund && fund.meldung) || "Unbekannter Punkt";
    return Number.isInteger(fund && fund.seite) ? `Seite ${fund.seite + 1}: ${text}` : text;
  }
  function herkunftText(herkunft) {
    if (herkunft === "anlernen") return "beim Anlernen bestätigt";
    if (herkunft === "pruefseite") return "auf der Prüfseite bestätigt";
    return "";
  }
  // Done findings split into fixed (weight 0) and confirmed on the user's own check (weight > 0, counts for risk).
  function erledigtGruppen(funde) {
    const fertig = sortiert(funde).filter((f) => !istOffen(f));
    return { behoben: fertig.filter((f) => !(f.gewicht > 0)), bestaetigt: fertig.filter((f) => f.gewicht > 0) };
  }
  // Open findings in display order with their number (1, 2, ...): the same number is on the card and the page frame.
  function nummern(funde) {
    const out = {};
    sortiert(funde).filter(istOffen).forEach((f, i) => { out[f.schluessel] = i + 1; });
    return out;
  }
  function ueberschrift(funde) {
    const n = zaehlen(funde).offen;
    if (!n) return "Alles gut – nichts ist offen.";
    return n === 1 ? "1 Ding ist noch zu tun." : `${n} Dinge sind noch zu tun.`;
  }
  // Thresholds of design 6.2: a single item of weight 8 is always "hoch".
  function risikoStufe(summe, maxGewicht) {
    if (summe >= 8 || maxGewicht >= 8) return "hoch";
    if (summe >= 4) return "mittel";
    return summe >= 1 ? "niedrig" : "kein";
  }
  // Risk level after confirming one more item of this weight (without risk: the weight alone).
  function stufeNachBestaetigung(risiko, gewicht) {
    const posten = (risiko && risiko.posten) || [];
    const summe = ((risiko && risiko.summe) || 0) + (gewicht || 0);
    const max = Math.max(gewicht || 0, ...posten.map((p) => p.gewicht || 0));
    const neu = risikoStufe(summe, max), alt = (risiko && risiko.stufe) || "kein";
    return RISIKO_STUFEN.indexOf(alt) > RISIKO_STUFEN.indexOf(neu) ? alt : neu;
  }
  function plaketteText(risiko) {
    const stufe = risiko && risiko.stufe;
    if (!stufe || stufe === "kein" || !RISIKO_STUFEN.includes(stufe)) return null;
    const n = ((risiko && risiko.posten) || []).length;
    return `Risiko: ${stufe} · ${n === 1 ? "1 Punkt" : `${n} Punkte`} bestätigt`;
  }
  function schwersterPosten(risiko) {
    const posten = (risiko && risiko.posten) || [];
    return posten.reduce((a, p) => (!a || (p.gewicht || 0) > (a.gewicht || 0) ? p : a), null);
  }
  // Page fractions from bbox ([x0, y0, x1, y1] or {x0, y0, x1, y1}), clamped to 0..1; null without a valid place.
  function bboxVon(fund) {
    const b = fund && fund.bbox;
    const r = Array.isArray(b) ? b : b && typeof b === "object" ? [b.x0, b.y0, b.x1, b.y1] : null;
    if (!r || r.length !== 4 || !r.every((v) => typeof v === "number" && Number.isFinite(v))) return null;
    const c = (v) => Math.max(0, Math.min(1, v));
    const [x0, x1] = [c(Math.min(r[0], r[2])), c(Math.max(r[0], r[2]))];
    const [y0, y1] = [c(Math.min(r[1], r[3])), c(Math.max(r[1], r[3]))];
    return x1 > x0 && y1 > y0 ? { x0, y0, x1, y1 } : null;
  }
  // Sample date typed in by hand, as printed in the original: TT.MM.JJJJ and a real calendar day.
  function datumGueltig(text) {
    const m = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(String(text || "").trim());
    if (!m) return false;
    const [t, mo, j] = [Number(m[1]), Number(m[2]), Number(m[3])];
    const d = new Date(Date.UTC(j, mo - 1, t));
    return j >= 1900 && d.getUTCFullYear() === j && d.getUTCMonth() === mo - 1 && d.getUTCDate() === t;
  }
  // Actions of a card: the main one first, then the others (missing ones left out).
  function aktionenVon(fund) {
    return [fund && fund.aktion, ...((fund && fund.aktionen_weitere) || [])].filter((a) => a && a.text);
  }
  // Texts of the confirm window of an action: [bold lead | null, text] per paragraph. "ohne_vorlage" explains the
  // switch itself; every other action shows its check point (title, Was passiert, Warum).
  function fensterTexte(fund, aktion) {
    const a = aktion || {}, f = fund || {};
    if (a.art === "ohne_vorlage") {
      return { titel: "Diesen Bericht ohne Vorlage schwärzen?", absaetze: [
        ["Was passiert:", "Was die Vorlage jetzt schwarz macht, bleibt als Startpunkt nur für diesen Bericht. Linien "
          + "und Kästen änderst du danach selbst. Die Vorlage ändert sich nicht."],
        ["Warum:", "Gehört eine Seite zu einem ganz anderen Bericht, passt die Vorlage dort nicht. Ohne Vorlage "
          + "entscheidest du für jede Seite selbst."]] };
    }
    const titel = a.art === "akzeptieren" && f.hart ? "Wirklich so an Claude geben?" : `Wirklich: „${a.text}“?`;
    return { titel, absaetze: [[null, titelVon(f)], ["Was passiert:", f.was_passiert], ["Warum:", f.warum]] };
  }
  // </fund-karten-helfer>

  if (typeof document === "undefined") return;

  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined && text !== null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  let zaehler = 0;
  const neueId = (vorsilbe) => `${vorsilbe}-${++zaehler}`;
  const knopf = (text, cls) => {
    const b = el("button", text, cls);
    b.type = "button";
    return b;
  };

  function zurKarte(schluessel) {
    const karte = document.getElementById(ankerId(schluessel));
    if (!karte) return false;
    if (karte.tagName === "DETAILS") karte.open = true;
    karte.scrollIntoView({ block: "center" });
    if (typeof karte.focus === "function") karte.focus({ preventScroll: true });
    return true;
  }

  // Mandatory window: closes only through one of its named choices (no Escape). Resolves with the value of
  // the chosen button; if the browser closes it anyway, with the safe value.
  function pflichtfenster(titel, absaetze, wahl, sicher) {
    return new Promise((resolve) => {
      const d = el("dialog", undefined, "wz-dialog fk-fenster");
      d.setAttribute("closedby", "none");
      const kopf = el("p", titel, "wz-dialog-titel");
      kopf.id = neueId("fk-fenster");
      d.setAttribute("aria-labelledby", kopf.id);
      d.append(kopf);
      absaetze.forEach((a) => { if (a) d.append(a); });
      let fertig = false;
      const ende = (wert) => {
        if (fertig) return;
        fertig = true;
        if (d.open) d.close();
        d.remove();
        resolve(wert);
      };
      const reihe = el("div", undefined, "fk-fenster-knoepfe");
      wahl.forEach(([wert, text, cls]) => {
        const b = knopf(text, cls);
        b.addEventListener("click", () => ende(wert));
        reihe.append(b);
      });
      d.append(reihe);
      d.addEventListener("cancel", (event) => event.preventDefault());
      d.addEventListener("close", () => ende(sicher));
      document.body.append(d);
      d.showModal();
    });
  }
  const absatz = (fett, text) => {
    if (!text) return null;
    const p = el("p", undefined, "fk-text");
    if (fett) p.append(el("strong", fett + " "));
    p.append(document.createTextNode(text));
    return p;
  };

  function zusammenfassung(funde, risiko) {
    const alle = sortiert(funde);
    const nr = nummern(alle);
    const n = zaehlen(alle);
    const box = el("section", undefined, "fk-zusammenfassung");
    box.setAttribute("aria-label", "Zusammenfassung");
    box.append(el("h2", ueberschrift(alle), n.offen ? "fk-kopf" : "fk-kopf fk-alles-gut"));
    [["stopp", "Stopp"], ["entscheiden", "Bitte entscheiden"]].forEach(([stufe, wort]) => {
      const liste = alle.filter((f) => stufeVon(f) === stufe);
      if (!liste.length) return;
      const gruppe = el("div", undefined, `fk-gruppe fk-gruppe-${stufe}`);
      gruppe.append(el("p", `${wort} (${liste.length})`, "fk-gruppe-titel"));
      const ul = el("ul", undefined, "fk-zeilen");
      liste.forEach((f) => {
        const li = el("li", undefined, "fk-zeile");
        li.append(el("span", nummerZeichen(nr[f.schluessel]), "fk-nr"), el("span", titelVon(f), "fk-zeile-text"));
        const a = el("a", "Zur Stelle", "fk-sprung");
        a.href = "#" + ankerId(f.schluessel);
        a.addEventListener("click", (event) => { if (zurKarte(f.schluessel)) event.preventDefault(); });
        li.append(a);
        ul.append(li);
      });
      gruppe.append(ul);
      box.append(gruppe);
    });
    const { behoben, bestaetigt } = erledigtGruppen(alle);
    if (behoben.length || bestaetigt.length) {
      const d = el("details", undefined, "fk-erledigt");
      d.append(el("summary", `Erledigt / bestätigt (${behoben.length + bestaetigt.length})`));
      const teil = (titel, liste) => {
        if (!liste.length) return;
        d.append(el("p", titel, "fk-untergruppe"));
        const ul = el("ul", undefined, "fk-zeilen");
        liste.forEach((f) => {
          const h = herkunftText(f.herkunft);
          ul.append(el("li", `✓ ${titelVon(f)}${h ? ` – ${h}` : ""}`, "fk-zeile"));
        });
        d.append(ul);
      };
      teil("Behoben", behoben);
      const pt = plaketteText(risiko);
      teil(`Auf deine Prüfung bestätigt (${bestaetigt.length})${pt ? ` · ${pt.split(" · ")[0]}` : ""}`, bestaetigt);
      if (bestaetigt.length) d.append(el("p", "Diese Bestätigungen gelten nur für diesen Bericht.", "klein"));
      box.append(d);
    }
    return box;
  }

  // One card. opts: onAktion(fund, aktion, extra) - may return a promise; nummer (shown as ①);
  // risiko (current value, to name the level a confirmation leads to).
  function karte(fund, opts = {}) {
    const stufe = stufeVon(fund);
    const offen = istOffen(fund);
    const onAktion = typeof opts.onAktion === "function" ? opts.onAktion : () => {};
    if (!offen) {
      const d = el("details", undefined, "fk-karte fk-erledigt-karte");
      d.id = ankerId(fund.schluessel);
      d.tabIndex = -1;
      const h = herkunftText(fund.herkunft);
      d.append(el("summary", `✓ ${titelVon(fund)}${h ? ` – ${h}` : ""}`));
      [absatz("Was passiert:", fund.was_passiert), absatz("Warum:", fund.warum)].forEach((p) => { if (p) d.append(p); });
      if (fund.gewicht > 0) d.append(el("p", "Zählt für den Risikowert.", "klein"));
      return d;
    }
    const k = el("article", undefined, `fk-karte fk-${stufe}`);
    k.id = ankerId(fund.schluessel);
    k.tabIndex = -1;
    const kopf = el("div", undefined, "fk-karte-kopf");
    kopf.append(el("span", STUFE_WORT[stufe], "fk-etikett"));
    if (Number.isInteger(opts.nummer)) kopf.append(el("span", nummerZeichen(opts.nummer), "fk-nr"));
    k.append(kopf, el("h3", titelVon(fund), "fk-titel"));
    [absatz("Was passiert:", fund.was_passiert), absatz("Warum:", fund.warum)].forEach((p) => { if (p) k.append(p); });
    const risikoWort = fund.gewicht > 0 ? stufeNachBestaetigung(opts.risiko, fund.gewicht) : null;
    const aktionen = aktionenVon(fund);
    const fehler = el("p", undefined, "fk-fehler");
    fehler.setAttribute("role", "alert");
    fehler.hidden = true;
    const reihe = el("div", undefined, "fk-aktionen");
    const knoepfe = [];
    const ausfuehren = async (aktion, extra) => {
      if (aktion.pflichtfenster) {
        const t = fensterTexte(fund, aktion);
        const zaehlt = risikoWort && aktion.art !== "ohne_vorlage";
        const ja = await pflichtfenster(t.titel, [
          ...t.absaetze.map(([fett, text]) => absatz(fett || undefined, text)),
          zaehlt ? el("p", `Zählt für den Risikowert: ${risikoWort}.`, "fk-risiko-hinweis") : null,
        ], [[true, aktion.text, ""], [false, "Abbrechen", "zweitrangig"]], false);
        if (!ja) return;
      }
      knoepfe.forEach((b) => { b.disabled = true; });
      try {
        await onAktion(fund, aktion, extra);
      } finally {
        knoepfe.forEach((b) => { b.disabled = false; });
      }
    };
    aktionen.forEach((aktion, i) => {
      const cls = i === 0 ? "fk-haupt" : "zweitrangig";
      if (aktion.art === "probendatum_eintippen") {
        const feld = el("label", "Probendatum", "fk-datum");
        const input = el("input");
        input.type = "text";
        input.inputMode = "numeric";
        input.placeholder = "TT.MM.JJJJ";
        input.autocomplete = "off";
        feld.append(input);
        const b = knopf(aktion.text, cls);
        b.addEventListener("click", () => {
          if (!datumGueltig(input.value)) {
            fehler.textContent = "Bitte das Datum so eintragen: TT.MM.JJJJ, z. B. 03.11.2026.";
            fehler.hidden = false;
            return;
          }
          fehler.hidden = true;
          ausfuehren(aktion, { wert: input.value.trim() });
        });
        knoepfe.push(b);
        reihe.append(feld, b);
        return;
      }
      const b = knopf(aktion.text, cls);
      b.addEventListener("click", () => ausfuehren(aktion));
      knoepfe.push(b);
      reihe.append(b);
    });
    if (!aktionen.length) {
      reihe.append(el("p", "Für diesen Punkt fehlt ein Knopf. Lade die Seite neu. Bleibt es so, ist das ein Fehler der App.", "fk-fehler"));
    }
    k.append(reihe, fehler);
    if (risikoWort && aktionen.some((a) => a.art === "akzeptieren" || a.art === "bestaetigen")) {
      k.append(el("p", `Bestätigst du, zählt das für den Risikowert: ${risikoWort}.`, "fk-risiko-hinweis"));
    }
    return k;
  }

  // Numbered frame (never filled) over the place of a finding, for a .sw-seite / .wz-seite container.
  // Returns null when the finding has no place on the page.
  function markierung(fund, nummer) {
    const b = bboxVon(fund);
    if (!b) return null;
    const stufe = stufeVon(fund);
    const m = el("div", undefined, `fk-marke fk-marke-${stufe}`);
    Object.assign(m.style, { left: `${b.x0 * 100}%`, top: `${b.y0 * 100}%`,
      width: `${(b.x1 - b.x0) * 100}%`, height: `${(b.y1 - b.y0) * 100}%` });
    const nr = knopf(Number.isInteger(nummer) ? nummerZeichen(nummer) : "✓", "fk-marke-nr");
    nr.setAttribute("aria-label", `Zur Erklärung: ${titelVon(fund)}`);
    nr.addEventListener("click", () => zurKarte(fund.schluessel));
    m.append(nr);
    return m;
  }

  // Badge "Risiko: mittel · 2 Punkte bestätigt"; tapping it opens the list of confirmed items. None for "kein".
  function risikoPlakette(risiko) {
    const text = plaketteText(risiko);
    if (!text) return null;
    const box = el("span", undefined, `fk-plakette fk-risiko-${risiko.stufe}`);
    const b = knopf(text, "fk-plakette-knopf");
    const liste = el("ul", undefined, "fk-posten");
    liste.hidden = true;
    liste.id = neueId("fk-posten");
    b.setAttribute("aria-expanded", "false");
    b.setAttribute("aria-controls", liste.id);
    (risiko.posten || []).forEach((p) => {
      const h = herkunftText(p.wo);
      liste.append(el("li", `${p.titel || "Bestätigter Punkt"}${h ? ` – ${h}` : ""}`));
    });
    b.addEventListener("click", () => {
      liste.hidden = !liste.hidden;
      b.setAttribute("aria-expanded", String(!liste.hidden));
    });
    box.append(b, liste);
    return box;
  }

  // Mandatory window before release with risk "hoch" (design 6.2). true = release anyway, false = look again
  // (jumps to the heaviest item). Any other level resolves true at once.
  async function risikoFenster(risiko) {
    if (!risiko || risiko.stufe !== "hoch") return true;
    const liste = el("ul", undefined, "fk-posten");
    (risiko.posten || []).forEach((p) => liste.append(el("li", p.titel || "Bestätigter Punkt")));
    const ja = await pflichtfenster("Du gibst frei mit Risiko hoch.", [
      el("p", "Das hast du auf deine eigene Prüfung bestätigt:", "fk-text"),
      liste,
      absatz("Was passiert:", "Die App legt das PDF so in den Ordner, den Claude sieht. Im Verlauf des Berichts "
        + "steht, welche Punkte du bestätigt hast. Claude erfährt davon nichts."),
      absatz("Warum die Rückfrage:", "An diesen Stellen konnte die App nichts prüfen. Stimmt eine Bestätigung nicht, "
        + "liest Claude persönliche Daten, oder die Auswertung landet in der falschen Akte."),
    ], [[false, "Noch einmal ansehen", ""], [true, "Trotzdem freigeben", "zweitrangig"]], false);
    if (!ja) {
      const p = schwersterPosten(risiko);
      if (p) zurKarte(p.schluessel);
    }
    return ja;
  }

  window.FundKarten = {
    zusammenfassung, karte, markierung, risikoPlakette, risikoFenster,
    stufeVon, sortiert, zaehlen, ankerId, istOffen, nummern, titelVon, herkunftText, erledigtGruppen,
    risikoStufe, stufeNachBestaetigung, plaketteText, bboxVon, datumGueltig, zurKarte,
  };
})();
