// PDF check page: the blacked-out pages with their check points beside them (cards from fund_karten.js), risk badge
// and risk window before release. The server decides everything (stage, texts, actions, risk, release); this file
// only shows it and sends the user's answers. Blocking stays with status == "offen" on the server (fail closed).
// All data goes in via textContent only, never parsed as HTML.
// Pure helpers are also executed by the Node tests (tests/test_pdf_pruefung_js.py).
// <pdf-helfer>
const ORT = "pruefseite";  // where a confirmation on this page was given ("wo" of every answer)
// Release is only offered when the server says "bereit" and every page was looked at.
function freigabeMoeglich(zustand) {
  const seiten = (zustand && zustand.seiten) || [];
  return !!zustand && zustand.status === "bereit" && seiten.length > 0 && seiten.every((s) => s.angesehen === true);
}
// A check point without status counts as open (fail closed).
function fundOffen(fund) {
  const s = fund && fund.status;
  return s === undefined || s === null || s === "offen";
}
// Check points that still need a decision (anything not explicitly resolved).
function offeneFunde(zustand) {
  return ((zustand && zustand.funde) || []).filter(fundOffen);
}
// Level of a check point like fund_karten.js: done when resolved, else the server's stage (hard = stop without one).
function stufeVonFund(fund) {
  if (!fundOffen(fund)) return "erledigt";
  if (fund && (fund.stufe === "stopp" || fund.stufe === "entscheiden")) return fund.stufe;
  return fund && fund.hart ? "stopp" : "entscheiden";
}
// A place on a page: page number and a box of four numbers.
function hatOrt(fund) {
  return !!fund && Number.isInteger(fund.seite) && Array.isArray(fund.bbox) && fund.bbox.length === 4
    && fund.bbox.every((v) => typeof v === "number" && Number.isFinite(v));
}
// Birth date differs from the customer's (with or without the name): the page's own window with a tick box.
function zuordnungStopp(fund) {
  return !!fund && fund.art === "zuordnung" && (fund.regel === "abweichung" || fund.regel === "kein_beleg");
}
// Check points beside their page; those without a (valid) page in the block "Zum ganzen Bericht". Never dropped.
function fundeNachSeite(funde, anzahl) {
  const out = { ganz: [], seiten: Array.from({ length: Math.max(0, anzahl || 0) }, () => []) };
  (funde || []).forEach((f) => {
    const s = f && f.seite;
    if (Number.isInteger(s) && s >= 0 && s < out.seiten.length) out.seiten[s].push(f);
    else out.ganz.push(f);
  });
  return out;
}
// Buttons of a check point when the server sends none (older state): a hard point never closes with one click.
function standardAktionen(fund) {
  if (fund && fund.art === "code_verdacht") {
    return [{ art: "code_antwort", text: "Schwärzen", wert: "schwaerzen" },
      { art: "code_antwort", text: "Kein Code", wert: "kein_code" }];
  }
  if (fund && fund.hart) {
    return [...(hatOrt(fund) ? [{ art: "kasten_ziehen", text: "Kasten darüberlegen" }] : []),
      { art: "akzeptieren", text: "Ist kein Kundendatum", pflichtfenster: true }];
  }
  return [{ art: "bestaetigen", text: "Geprüft – passt so" }];
}
// What this page offers for a check point: the server's actions, adapted to the check page.
// - "Ist kein Kundendatum" always behind the confirm window; "Kein Code" on a locked area too.
// - wizard steps ("zu_schritt", "nur_mit_beschriftung") become a link to the redaction wizard.
// - "Kasten darüberlegen" without a place becomes "look at the pages again".
// - the assignment stop, "Bericht entfernen" and "ohne Vorlage" open their own windows (no second generic one).
// - "Kasten nur hier ziehen" of a box whose label is nowhere: draw the box on the page, answer "Nur hier".
// - "ohne Vorlage" is left out when the report already runs without a template (kontext.ohneVorlage).
function aktionenFuerPruefseite(fund, kontext = {}) {
  let liste = [fund && fund.aktion, ...((fund && fund.aktionen_weitere) || [])].filter((a) => a && a.art && a.text);
  if (!liste.length) liste = standardAktionen(fund);
  const out = [];
  liste.forEach((a) => {
    let neu = { ...a };
    if (a.art === "ohne_vorlage" && kontext.ohneVorlage) return;
    if (a.art === "akzeptieren") neu.pflichtfenster = true;
    else if (a.art === "code_antwort" && a.wert === "kein_code" && kontext.gesperrt) neu.pflichtfenster = true;
    else if (a.art === "bericht_entfernen" || a.art === "ohne_vorlage" || a.art === "linie_ziehen") {
      neu.pflichtfenster = false;
    } else if (a.art === "bestaetigen" && zuordnungStopp(fund)) neu.pflichtfenster = false;
    else if (a.art === "kasten_ziehen" && !hatOrt(fund) && fund && fund.art === "beschriftung_nirgends") {
      neu = { art: "kasten_nur_hier", text: a.text, pflichtfenster: false };
    } else if (a.art === "kasten_ziehen" && !hatOrt(fund)) {
      neu = { art: "seiten_durchsehen", text: "Seiten noch einmal durchsehen", pflichtfenster: false };
    } else if (a.art === "zu_schritt") neu = { art: "assistent", text: "Schwärzen anpassen", pflichtfenster: false };
    else if (a.art === "nur_mit_beschriftung") {
      neu = { art: "assistent", text: "Im Schwärz-Assistenten ändern", pflichtfenster: false };
    }
    if (!out.some((b) => b.art === neu.art && b.text === neu.text)) out.push(neu);
  });
  return out;
}
// What a card button does here. Types: post (path below /api/dokumente/{id}/pdf + body), seite (jump to a page to
// draw a box), seiten (look at the pages again), zuordnung (open the assignment window first), entfernen (remove the
// report), assistent (open the redaction wizard), unbekannt. Every answer carries wo: "pruefseite".
function aktionsAnfrage(fund, aktion, extra = {}) {
  const a = aktion || {}, f = fund || {}, x = extra || {};
  switch (a.art) {
    case "akzeptieren":
      // only after the confirm window; without it the server refuses (fail closed)
      return { typ: "post", pfad: "/ausnahme", body: { schluessel: f.schluessel, bestaetigt: !!a.pflichtfenster, wo: ORT } };
    case "bestaetigen": {
      const stopp = zuordnungStopp(f);
      if (stopp && x.bestaetigt !== true) return { typ: "zuordnung", regel: f.regel };
      const body = { schluessel: f.schluessel, wo: ORT };
      if (a.pflichtfenster || x.bestaetigt === true) body.bestaetigt = true;
      if (stopp) body.grund = f.regel === "kein_beleg" ? "kein_beleg" : "labor_vertippt";
      return { typ: "post", pfad: "/bestaetigen", body };
    }
    case "kasten_ziehen":
      if (hatOrt(f)) {
        const [x0, y0, x1, y1] = f.bbox;
        return { typ: "post", pfad: "/kasten", body: { kasten: { seite: f.seite,
          x0: Math.min(x0, x1), y0: Math.min(y0, y1), x1: Math.max(x0, x1), y1: Math.max(y0, y1) } } };
      }
      return Number.isInteger(f.seite) ? { typ: "seite", seite: f.seite } : { typ: "seiten" };
    case "probendatum_eintippen":
      return typeof x.wert === "string" && x.wert.trim()
        ? { typ: "post", pfad: "/probendatum", body: { datum: x.wert.trim(), wo: ORT } } : { typ: "unbekannt" };
    case "code_antwort":
      if ((a.wert !== "schwaerzen" && a.wert !== "kein_code") || typeof f.flaeche !== "string") return { typ: "unbekannt" };
      return { typ: "post", pfad: "/code", body: { schluessel: f.flaeche, antwort: a.wert, wo: ORT,
        ...(a.pflichtfenster ? { bestaetigt: true } : {}) } };
    case "bericht_entfernen": return { typ: "entfernen" };
    case "assistent": case "zu_schritt": case "nur_mit_beschriftung": return { typ: "assistent" };
    case "seiten_durchsehen": return { typ: "seiten" };
    case "linie_ziehen": return Number.isInteger(f.seite) ? { typ: "linie", seite: f.seite } : { typ: "seiten" };
    case "ohne_vorlage": return { typ: "ohne_vorlage" };
    case "kasten_nur_hier": return { typ: "kasten_hier" };
    default: return { typ: "unbekannt" };
  }
}
// Texts of the assignment window (birth date differs). Customer id and name come from the page, never the server.
function zuordnungTexte(regel, kundeId, name) {
  const wer = kundeId || "deiner Kundin/deinem Kunden", person = name || "deiner Kundin/deinem Kunden";
  if (regel === "kein_beleg") {
    return {
      titel: `Weder Name noch Geburtsdatum im Bericht passen zu ${wer}.`,
      absaetze: ["Die App hat keinen einzigen Beleg, dass der Bericht dieser Person gehört.",
        "Was passiert: Bestätigst du, gibt die App den Bericht frei, als gehöre er zu " + wer + ". Im Verlauf steht, "
          + "dass du es bestätigt hast. Es zählt für den Risikowert: hoch. Das gilt nur für diesen Bericht.",
        "Warum: Die App sucht und schwärzt nur Name und Geburtsdatum des gewählten Kunden. Gehört der Bericht einem "
          + "anderen Menschen, bliebe dessen Name für Claude lesbar, und die Auswertung landet in der falschen Akte."],
      haken: `Ich habe am Original geprüft, dass der Bericht zu ${person} gehört.`,
      ja: "Richtiger Kunde – so bestätigen",
      entfernen: "Falscher Kunde – Bericht hier entfernen",
      kundenseite: null,
    };
  }
  return {
    titel: "Der Kunde stimmt – das Datum ist falsch?",
    absaetze: ["Dafür gibt es zwei Ursachen. Wähl die, die zutrifft.",
      "Beim Kunden steht das falsche Geburtsdatum: Korrigier es auf der Kundenseite. Danach prüft die App diesen "
        + "Bericht neu.",
      "Das Labor hat sich vertippt: Setz den Haken und bestätige. Was passiert: Die App merkt sich das für diesen "
        + "Bericht und fragt am Ende nicht noch einmal. Im Verlauf steht, dass du es bestätigt hast. Es zählt für den "
        + "Risikowert.",
      "Warum: Nur du kannst am Original sehen, wessen Bericht das ist."],
    haken: `Ich habe den Namen im Original mit ${person} verglichen.`,
    ja: "Richtiger Kunde – so bestätigen",
    entfernen: null,
    kundenseite: "Beim Kunden steht das falsche Geburtsdatum",
  };
}
// First page not looked at yet (0-based), else the first page; null without pages.
function ersteUngeseheneSeite(zustand) {
  const seiten = (zustand && zustand.seiten) || [];
  const s = seiten.find((x) => x.angesehen !== true) || seiten[0];
  return s && Number.isInteger(s.nr) ? s.nr : null;
}
// A release answered with 409 and risk "hoch": the risk value for the risk window, else null.
function risikoNachfrage(fehler) {
  const r = fehler && fehler.status === 409 ? fehler.risiko : null;
  return r && r.stufe === "hoch" ? r : null;
}
// Body of the release: the risk confirmation only after "Trotzdem freigeben" in the risk window.
function freigabeBody(bestaetigtRisiko) {
  return bestaetigtRisiko === true ? { bestaetigt_risiko: true } : {};
}
// List under the release button at risk "mittel" (and "hoch"): what was confirmed on the user's own check.
function freigabeListe(risiko) {
  const stufe = risiko && risiko.stufe, posten = (risiko && risiko.posten) || [];
  if ((stufe !== "mittel" && stufe !== "hoch") || !posten.length) return null;
  return { titel: posten.length === 1 ? "Du gibst frei mit 1 bestätigten Punkt:"
    : `Du gibst frei mit ${posten.length} bestätigten Punkten:`,
  punkte: posten.map((p) => p.titel || "Bestätigter Punkt") };
}
// While the birth date differs and is not settled, the pages stay folded: first clarify whose report it is.
function seitenZuklappen(zustand) {
  return !!zustand && zustand.status !== "freigegeben" && offeneFunde(zustand).some(zuordnungStopp);
}
// Coming from the wizard with nothing open: say so instead of asking again.
function anlernenFertig(zustand, vonAssistent) {
  if (!zustand || zustand.status === "freigegeben" || offeneFunde(zustand).length) return false;
  return vonAssistent === true || (zustand.funde || []).some((f) => f && f.herkunft === "anlernen");
}
// Texts of the confirmation window: accepting a hard check point, switching off a locked area ("flaeche"), or a
// line "nur hier" that uncovers name or birth date ("rand").
function bestaetigungsTexte(fall) {
  const flaeche = fall === "flaeche";
  const erkannt = "Die App hat hier Name oder Geburtsdatum deiner Kundin/deines Kunden erkannt.";
  if (fall === "rand") {
    return {
      titel: "Linie wirklich hierhin legen?",
      text: `${erkannt} Mit der neuen Linie ist diese Stelle nicht mehr schwarz und für Claude lesbar.`,
      warum: "Mach das nur, wenn dort kein Kundendatum steht – z. B. ein falsch erkannter Name oder ein anderes Datum.",
      gilt: "Das gilt nur für diese Seite in diesem Bericht. Die Vorlage ändert sich nicht. Es zählt für den Risikowert.",
      ja: "Ja, Linie hierhin",
      nein: "Abbrechen",
    };
  }
  return {
    titel: flaeche ? "Fläche wirklich ausschalten?" : "Wirklich so an Claude geben?",
    text: flaeche ? `${erkannt} Schaltest du die Fläche aus, bleibt diese Stelle sichtbar.`
      : `${erkannt} Bestätigst du, geht diese Stelle so an Claude.`,
    warum: "Mach das nur, wenn es kein Kundendatum ist – z. B. ein falsch erkannter Name, ein anderes Datum oder ein anderer Mensch.",
    gilt: "Das gilt nur für diesen Bericht und nur, solange die Stelle gleich bleibt. Die Vorlage ändert sich nicht.",
    ja: flaeche ? "Ja, ausschalten" : "Ja, so an Claude geben",
    nein: "Abbrechen",
  };
}
// Changes to what gets blacked out on one page (box "nur hier", line "nur hier"): say which page to look at again.
// A box taken into the template has its own message (uebernahmeText).
function aendertInhalt(pfad) {
  return pfad === "/kasten" || pfad === "/rand" || /^\/kasten\/\d+\/entfernen$/.test(pfad);
}
// Page label of an extra box: the contract field is nur_seite (0-based).
function kastenSeite(kasten) {
  return Number.isInteger(kasten && kasten.nur_seite) ? kasten.nur_seite + 1 : null;
}
// Which page a change repaints (0-based), like the server: a new or removed box only its own page,
// a box without page all pages (null).
function neuGezeichnet(pfad, body, extra) {
  if (pfad === "/rand") return Number.isInteger(body && body.seite) ? body.seite : null;
  if (pfad === "/kasten") {
    const s = body && body.kasten && body.kasten.seite;
    return Number.isInteger(s) ? s : null;
  }
  if (pfad === "/flaeche" || pfad === "/code") {
    const s = parseInt(String(body && body.schluessel).split("|")[0], 10);
    return Number.isInteger(s) ? s : null;
  }
  const m = /^\/kasten\/(\d+)\/entfernen$/.exec(pfad || "");
  if (m) {
    const k = (extra || [])[Number(m[1])];
    return Number.isInteger(k && k.nur_seite) ? k.nur_seite : null;
  }
  return null;
}
// Note after a change, so it is clear which page has to be looked at again.
function hinweisNeuGezeichnet(seite, anzahl) {
  if (Number.isInteger(seite) && anzahl > 1) return `Nur Seite ${seite + 1} wurde neu gezeichnet. Sieh sie dir noch einmal an.`;
  return anzahl === 1 ? "Die Seite wurde neu gezeichnet. Sieh sie dir noch einmal an."
    : "Alle Seiten wurden neu gezeichnet. Sieh sie dir noch einmal an.";
}
// CSS classes of one clickable area: black ("ist-an") or switched off, plus locked (name / birth date) and
// suspected code. A locked area switched off after confirmation shows as off like any other.
function flaecheKlasse(f) {
  const k = ["pdf-flaeche"];
  if (f.gesperrt) k.push("ist-gesperrt");
  k.push(f.an ? "ist-an" : "ist-aus");
  if (f.verdacht) k.push("ist-verdacht");
  return k.join(" ");
}
// Help windows show unless the user ticked "hide permanently" (stored value "aus").
function hinweisAnzeigen(gespeichert) {
  return gespeichert !== "aus";
}
// Status bar: "1 Stopp · 2 Entscheidungen · Seiten angesehen 2 von 3".
function standText(zustand) {
  const offen = offeneFunde(zustand), seiten = (zustand && zustand.seiten) || [];
  const stopp = offen.filter((f) => stufeVonFund(f) === "stopp").length;
  const ent = offen.length - stopp;
  const teile = [];
  if (stopp) teile.push(`${stopp} Stopp`);
  if (ent) teile.push(ent === 1 ? "1 Entscheidung" : `${ent} Entscheidungen`);
  teile.push(`Seiten angesehen ${seiten.filter((s) => s.angesehen === true).length} von ${seiten.length}`);
  return teile.join(" · ");
}
// What still blocks the release, in plain words (shown at the top and next to the release button).
function wasFehlt(zustand) {
  if (!zustand || zustand.status === "freigegeben") return [];
  const seiten = zustand.seiten || [];
  const offen = seiten.filter((s) => s.angesehen !== true).map((s) => s.nr + 1);
  const punkte = offeneFunde(zustand).length;
  const fehlt = [];
  if (offen.length) fehlt.push(offen.length === 1 ? `Seite ${offen[0]} ansehen`
    : `${offen.length} Seiten ansehen (${offen.slice(0, 6).join(", ")}${offen.length > 6 ? " …" : ""})`);
  if (punkte) fehlt.push(punkte === 1 ? "1 Punkt klären" : `${punkte} Punkte klären`);
  if (!fehlt.length && zustand.status !== "bereit") fehlt.push("Die App prüft noch – lade die Seite neu");
  return fehlt;
}
// What the page offers. A released report is only there to look at (pages and frozen risk stay); a sample report
// never goes to Claude, so it has no release and nothing "for this report only" (own boxes, switching areas).
// Without a state nothing is offered (fail closed).
// Steps "Prüfen" and "Freigeben" of the flow rail for the current state, so the rail follows the page without a reload
// (null: released or unknown, the server's rail stays).
function leistenSchritte(zustand) {
  if (!zustand || zustand.status === "freigegeben") return null;
  return wasFehlt(zustand).length ? { pruefen: "aktiv", freigeben: "offen" } : { pruefen: "erledigt", freigeben: "aktiv" };
}
function sichtbar(zustand) {
  const offen = !!zustand && zustand.status !== "freigegeben";
  const muster = !zustand || zustand.muster === true;
  return { freigeben: offen && !muster, eigeneKaesten: offen && !muster, bearbeiten: offen && !muster,
    nurBericht: !muster, risiko: true };
}
// The done line of a released report, the way back to the customer and the withdraw hint below it.
function fertigTexte(zustand) {
  if (!zustand || zustand.status !== "freigegeben") return null;
  const am = typeof zustand.freigegeben_am === "string" && zustand.freigegeben_am ? ` am ${zustand.freigegeben_am}` : "";
  const kid = typeof zustand.kunden_id === "string" && zustand.kunden_id ? zustand.kunden_id : null;
  return { titel: `Freigegeben${am} – hier ist nichts mehr zu tun.`, zurueck: "Zurück zum Kunden",
    zurueckHref: kid ? `/kunden/${encodeURIComponent(kid)}` : null,
    zurueckziehen: "Falls etwas falsch war: Freigabe zurückziehen." };
}
// Note on a sample report instead of the release.
function musterTexte(zustand) {
  if (!zustand || zustand.muster !== true) return null;
  return { titel: "Das ist ein Musterbericht zum Anlernen.",
    text: "Was passiert: Er geht nie an Claude. Darum gibt es hier kein Freigeben und keine eigenen Kästen. "
      + "Warum: Musterberichte sind nur zum Üben da. Die Vorlage hast du im Assistenten gespeichert.",
    link: "Zur Seite „Labor anlernen“" };
}
// Own boxes beside their page (index lists per page); boxes without a valid page go to "ohne" (short list only).
function eigeneKaestenNachSeite(extra, anzahl) {
  const out = { seiten: Array.from({ length: Math.max(0, anzahl || 0) }, () => []), ohne: [] };
  (extra || []).forEach((k, i) => {
    const s = k && k.nur_seite;
    if (Number.isInteger(s) && s >= 0 && s < out.seiten.length) out.seiten[s].push(i);
    else out.ohne.push(i);
  });
  return out;
}
// One line of the short list at the bottom.
function kurzlisteText(kasten, i) {
  const nr = kastenSeite(kasten);
  return nr ? `Kasten ${i + 1} · Seite ${nr}` : `Kasten ${i + 1} · alle Seiten`;
}
// Context of the box questions (kasten_fragen.js) for a box drawn on page `seite` (0-based). Without a template
// there is no question: every box applies to this report only.
function kastenKontext(zustand, seite) {
  return { seite, muster: !!zustand && zustand.muster === true, ohneVorlage: !!zustand && zustand.ohne_vorlage === true,
    labor: null };
}
// Request for a box after its questions: "nur hier" -> /kasten (this report), otherwise the template at once
// (/kasten/vorlage, or /kasten/<index>/vorlage to change template box `index`). Without a valid answer: null.
function kastenAnfrage(kasten, index) {
  const k = kasten || {};
  const lage = { seite: k.seite, x0: k.x0, y0: k.y0, x1: k.x1, y1: k.y1 };
  if (k.nur_hier === true) return { pfad: "/kasten", body: { kasten: lage } };
  if (!["erste", "alle", "folge"].includes(k.seiten)) return null;
  const neu = { ...lage, seiten: k.seiten };
  if (k.optional === true) neu.optional = true;
  if (k.anker_punkt && typeof k.anker_punkt === "object") neu.anker_punkt = k.anker_punkt;
  const pfad = Number.isInteger(index) ? `/kasten/${index}/vorlage` : "/kasten/vorlage";
  return { pfad, body: { kasten: neu } };
}
// Message after a box went into the template: which pages changed and have to be looked at again.
function uebernahmeText(uebernahme) {
  const u = uebernahme || null;
  const vorne = u && u.umgestellt === true
    ? "Die Vorlage wurde inzwischen geändert. Die App hat diesen Bericht zuerst auf den neuen Stand umgestellt. " : "";
  const basis = "Die Vorlage hat den Kasten übernommen.";
  if (!u || !Array.isArray(u.neu_ansehen)) return `${vorne}${basis} Sieh dir die Seiten noch einmal an.`;
  const nr = u.neu_ansehen.filter(Number.isInteger).map((n) => n + 1);
  if (!nr.length) return `${vorne}${basis} Keine Seite hat sich verändert.`;
  const liste = nr.length === 1 ? String(nr[0]) : `${nr.slice(0, -1).join(", ")} und ${nr[nr.length - 1]}`;
  return `${vorne}${basis} Seite ${liste} neu ansehen.`;
}
// Report boxes applying on a page: those of that page and those without a page.
function berichtKaestenAufSeite(zustand, nr) {
  return ((zustand && zustand.extra) || []).filter((k) => !Number.isInteger(k && k.nur_seite) || k.nur_seite === nr).length;
}
// Is this area a box of the template? Areas "<seite>|kasten|<i>" are numbered template boxes first, report boxes
// last (pipeline/schwaerzung.py). Without a template every box is a report box.
function vorlagenKasten(flaeche, seite, zustand) {
  if (!flaeche || flaeche.art !== "kasten" || !zustand || zustand.ohne_vorlage === true) return false;
  const i = parseInt(String(flaeche.schluessel).split("|")[2], 10);
  if (!Number.isInteger(i)) return false;
  const alle = ((seite && seite.flaechen) || []).filter((f) => f && f.art === "kasten").length;
  return i < alle - berichtKaestenAufSeite(zustand, seite && seite.nr);
}
// Card of a template box tapped on the page.
function vorlagenKastenTexte() {
  return { titel: "Kasten aus der Vorlage",
    was: "Was passiert: „Nur hier frei lassen“ macht diese Stelle nur in diesem Bericht lesbar, die Vorlage bleibt. "
      + "„Ändern“ stellt die Fragen zum Kasten neu und ändert die Vorlage für künftige Berichte.",
    warum: "Warum: Manchmal deckt ein Kasten der Vorlage hier einen Messwert ab, den Claude braucht.",
    knoepfe: [["frei", "Nur hier frei lassen"], ["aendern", "Ändern"]], zu: "Schließen" };
}
// Header and footer line of a page from its areas: header bottom (0 = none), footer top (1 = none).
function linienVonSeite(seite) {
  const f = (seite && seite.flaechen) || [];
  const kopf = f.find((x) => x && x.art === "kopf"), fuss = f.find((x) => x && x.art === "fuss");
  return { kopf: kopf && Array.isArray(kopf.rechteck) ? kopf.rechteck[3] : 0,
    fuss: fuss && Array.isArray(fuss.rechteck) ? fuss.rechteck[1] : 1 };
}
// Body of POST /rand for one moved line; the other line of the page keeps its own value "nur hier" (null = template).
function randBody(zustand, seite, art, wert) {
  const hier = ((zustand && zustand.rand_hier) || {})[String(seite)] || {};
  const zahl = (v) => (typeof v === "number" && Number.isFinite(v) ? Math.max(0, Math.min(1, v)) : null);
  const body = { seite, kopf: zahl(hier.kopf), fuss: zahl(hier.fuss) };
  body[art === "fuss" ? "fuss" : "kopf"] = zahl(wert);
  return body;
}
// The server refused a line because it would uncover name or birth date (pdfweg.GESPERRT): ask, then send again.
function randGesperrt(fehler) {
  return !!fehler && Array.isArray(fehler.items) && fehler.items.some((t) =>
    String(typeof t === "string" ? t : t && t.text).startsWith("Hier steht Name oder Geburtsdatum"));
}
// Which switch the page offers: "ohne" (redact this report without a template), "mit" (back to the template) or none
// (released, sample report, no state).
function vorlageWechsel(zustand) {
  if (!zustand || zustand.status === "freigegeben" || zustand.muster === true) return null;
  return zustand.ohne_vorlage === true ? "mit" : "ohne";
}
// Button and mandatory window of the switch: Was passiert / Warum, closes only with a named choice.
function vorlageWechselTexte(art) {
  if (art === "mit") {
    return { knopf: "Doch mit Vorlage schwärzen", titel: "Diesen Bericht doch mit Vorlage schwärzen?",
      absaetze: ["Was passiert: Deine Linien und Kästen nur für diesen Bericht, deine Bestätigungen und die "
        + "angesehenen Seiten werden verworfen. Danach sucht die App die passende Vorlage.",
      "Warum: Mit Vorlage schwärzt die App jeden Bericht dieses Labors gleich. Passt keine oder mehrere, kommst du auf "
        + "die Berichtsseite und wählst dort."],
      ja: "Mit Vorlage schwärzen", nein: "Abbrechen" };
  }
  return { knopf: "Diesen Bericht doch ohne Vorlage schwärzen", titel: "Diesen Bericht ohne Vorlage schwärzen?",
    absaetze: ["Was passiert: Was die Vorlage jetzt schwarz macht, bleibt als Startpunkt nur für diesen Bericht. Du "
      + "änderst Linien und Kästen hier auf der Prüfseite. Die Vorlage ändert sich nicht.",
    "Warum: Hängt an diesem Bericht eine Seite, die nicht zum Labor passt, schwärzt die Vorlage dort nicht sicher. "
      + "Ohne Vorlage entscheidest du für jede Seite selbst."],
    ja: "Ohne Vorlage schwärzen", nein: "Abbrechen" };
}
// Note when the report was read again since the preview (server: neu_gelesen).
function neuGelesenText(zustand) {
  if (!zustand || zustand.neu_gelesen !== true || zustand.status === "freigegeben") return null;
  return "Der Bericht wurde neu gelesen. Prüfe deine eigenen Kästen und Linien. Alle Seiten musst du neu ansehen.";
}
// Routes that send the whole check page state; the others send the plain state without the mode keys, which then
// stay as they were.
const VOLLER_ZUSTAND = ["", "/rand", "/ohne-vorlage", "/mit-vorlage", "/vorlage-waehlen"];
function zustandZusammen(alt, neu, pfad) {
  if (!neu || VOLLER_ZUSTAND.includes(pfad) || !alt) return neu;
  const out = { ...neu };
  ["ohne_vorlage", "rand_hier", "passende_vorlagen"].forEach((k) => {
    if (!(k in out) && k in alt) out[k] = alt[k];
  });
  return out;
}
// </pdf-helfer>

(function () {
  "use strict";
  const root = document.getElementById("pdf");
  if (!root) return;
  const id = root.dataset.dokument, api = `/api/dokumente/${id}/pdf`;
  const kundeId = root.dataset.kunde || "", kundeName = root.dataset.kundeName || "";
  const vonAssistent = /\/schwaerzen(\?|#|$)/.test(document.referrer || "");
  const HINT_KEY = "labor-app.schwaerz.hinweise";
  const FK = () => window.FundKarten || null;
  let z = null, busy = false, freigabeFehler = null;
  // entwurf: a drawn box waiting for its questions ({kasten, index, warteAufAntippen}); vorlageOffen: key of the
  // template box whose card is open. Both live only in the page until an answer goes to the server.
  let entwurf = null, vorlageOffen = null;
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined && text !== null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const clamp = (v) => Math.max(0, Math.min(1, v));
  const button = (text, action, cls = "wz-knopf") => {
    const b = el("button", text, cls);
    b.type = "button";
    b.style.minHeight = "48px";
    b.addEventListener("click", () => run(action));
    return b;
  };
  // Main column (status, pages, release) and, beside it, the tool box "Bearbeiten" that scrolls along (sticky):
  // how to draw a box, switch an area, move a line, and the own boxes of this report.
  const box = el("div", undefined, "pdf-haupt");
  const werkzeug = el("aside", undefined, "pdf-werkzeug");
  werkzeug.id = "pdf-werkzeug";
  werkzeug.setAttribute("aria-label", "Bearbeiten – nur dieser Bericht");
  werkzeug.hidden = true;
  const arbeit = el("div", undefined, "pdf-arbeit");
  arbeit.append(box, werkzeug);
  const messageBox = el("div");
  messageBox.setAttribute("role", "status");
  root.replaceChildren(messageBox, arbeit);

  function message(items, ok) {
    messageBox.replaceChildren(...items.map((t) => el("p", typeof t === "string" ? t : t.text, ok ? "klein" : "wz-fehler")));
  }
  // Repainting can take a while. While the server works, the working layer (arbeitet.js) greys out the page and shows
  // the running time; otherwise clicks seem to do nothing.
  async function request(path, body, leise = false) {
    const fertig = !leise && window.arbeitetZeigen ? window.arbeitetZeigen() : () => {};
    let response;
    try {
      response = await fetch(api + path, body === undefined ? {} : {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
    } finally {
      fertig();
    }
    const result = await response.json();
    if (!response.ok) {
      const err = new Error("Request failed");
      err.items = Array.isArray(result.fehler) ? result.fehler : [result.fehler || "Das hat nicht geklappt."];
      err.status = response.status;
      if (result.zustand) err.zustand = result.zustand;  // blocked release: the state with the new check point
      if (result.risiko) err.risiko = result.risiko;  // release at risk "hoch": the risk window needs it
      throw err;
    }
    return result;
  }
  async function run(action) {
    if (busy) return;
    busy = true;
    root.setAttribute("aria-busy", "true");
    try { await action(); }
    catch (err) {
      message(err.items || ["Das hat nicht geklappt. Bitte versuche es erneut."]);
      messageBox.scrollIntoView({ block: "center" });  // the message sits at the top, far from the clicked button
    }
    finally { busy = false; root.setAttribute("aria-busy", "false"); }
  }
  // Every change returns the whole state; only the repainted pages lose their "angesehen" mark. The page is
  // rebuilt in place: the scroll position stays, so the user is still at the spot they just changed.
  async function post(path, body, leise = false) {
    const seite = neuGezeichnet(path, body, z && z.extra);
    const neu = await request(path, body === undefined ? {} : body, leise);
    z = zustandZusammen(z, neu, path);
    freigabeFehler = null;
    const inhalt = aendertInhalt(path);
    const x = window.scrollX, y = window.scrollY;
    render();
    window.scrollTo(x, y);
    message(inhalt ? [hinweisNeuGezeichnet(seite, (z.seiten || []).length)] : [], true);
  }
  // Rebuild in place without a request (a card opened or closed): the scroll position stays.
  function neuZeichnen() {
    const x = window.scrollX, y = window.scrollY;
    render();
    window.scrollTo(x, y);
  }
  // Mandatory window: closes only through one of its named choices (Escape is blocked). Buttons marked as needing the
  // tick box stay disabled until it is set. Resolves with the chosen value (false if the browser closes it anyway).
  function pflichtDialog({ titel, absaetze = [], haken = null, link = null, knoepfe }) {
    return new Promise((resolve) => {
      const d = el("dialog", undefined, "wz-dialog pflichtfenster");
      d.setAttribute("closedby", "none");
      const kopf = el("p", titel, "wz-dialog-titel");
      kopf.id = "pdf-pflicht-titel"; d.setAttribute("aria-labelledby", kopf.id); d.append(kopf);
      absaetze.forEach((t) => d.append(el("p", t)));
      if (link) {
        const a = el("a", link.text, "wz-knopf"); a.href = link.href;
        a.style.cssText = "display:inline-flex;align-items:center;min-height:48px;margin:0.25rem 0;";
        d.append(a);
      }
      let cb = null;
      if (haken) {
        const label = el("label"); cb = el("input"); cb.type = "checkbox";
        cb.style.minWidth = "24px"; cb.style.minHeight = "24px";
        label.style.cssText = "display:flex;align-items:center;gap:8px;min-height:48px;cursor:pointer";
        label.append(cb, document.createTextNode(haken));
        d.append(label);
      }
      let fertig = false;
      const ende = (wert) => { if (fertig) return; fertig = true; if (d.open) d.close(); d.remove(); resolve(wert); };
      const reihe = el("div", undefined, "fk-fenster-knoepfe"), gebunden = [];
      knoepfe.forEach(([wert, text, cls, brauchtHaken]) => {
        const b = el("button", text, cls || ""); b.type = "button"; b.style.minHeight = "48px";
        if (brauchtHaken && cb) { b.disabled = true; gebunden.push(b); }
        b.addEventListener("click", () => ende(wert));
        reihe.append(b);
      });
      if (cb) cb.addEventListener("change", () => gebunden.forEach((b) => { b.disabled = !cb.checked; }));
      d.append(reihe);
      d.addEventListener("cancel", (event) => event.preventDefault());
      d.addEventListener("close", () => ende(false));
      root.append(d); d.showModal();
    });
  }
  // Confirmation window for switching off a locked area / "Kein Code" on it. Only "Ja" returns true.
  async function bestaetigen(fall) {
    const t = bestaetigungsTexte(fall);
    return (await pflichtDialog({ titel: t.titel, absaetze: [t.text, `Warum: ${t.warum}`, t.gilt],
      knoepfe: [[true, t.ja, "zweitrangig"], [false, t.nein, ""]] })) === true;
  }
  // Birth date differs: two honest causes (customer data wrong / lab typo) or, without any match, the remove path first.
  async function zuordnungFenster(regel) {
    const t = zuordnungTexte(regel, kundeId, kundeName);
    const knoepfe = t.entfernen
      ? [["entfernen", t.entfernen, ""], [true, t.ja, "zweitrangig", true], [false, "Abbrechen", "zweitrangig"]]
      : [[true, t.ja, "", true], [false, "Abbrechen", "zweitrangig"]];
    const link = t.kundenseite && kundeId ? { text: t.kundenseite, href: `/kunden/${encodeURIComponent(kundeId)}` } : null;
    return pflichtDialog({ titel: t.titel, absaetze: t.absaetze, haken: t.haken, link, knoepfe });
  }
  // "Bericht entfernen": the shared window of the report page (T3 partial), else an own mandatory window.
  async function berichtEntfernen() {
    if (z && z.status === "freigegeben") { message(["Zieh zuerst die Freigabe zurück."]); return; }
    const adresse = `/dokumente/${id}/entfernen`;
    const fenster = document.getElementById("bericht-entfernen"), formular = document.getElementById("bericht-entfernen-formular");
    if (fenster && formular && typeof fenster.showModal === "function") {
      formular.setAttribute("action", adresse); fenster.showModal();
      document.getElementById("bericht-entfernen-abbrechen")?.focus();  // the safe choice has the focus
      return;
    }
    const ok = await pflichtDialog({ titel: "Bericht hier entfernen?", absaetze: [
      "Was passiert: Die App löscht ihre Kopie des PDFs, die Vorschaubilder und alles, was du an diesem Bericht "
        + "geprüft hast. Deine PDF-Datei im Kundenordner bleibt, wie sie ist. An Claude ist nichts gegangen.",
      "Warum: Die App schwärzt nur Name und Geburtsdatum der Person, bei der der Bericht liegt. Lies das PDF danach "
        + "beim richtigen Kunden ein."], knoepfe: [[true, "Bericht entfernen", "zweitrangig"], [false, "Abbrechen", ""]] });
    if (ok !== true) return;
    const form = el("form"); form.method = "post"; form.action = adresse; root.append(form); form.submit();
  }
  function zurSeite(seite) {
    const karte = Number.isInteger(seite) ? document.getElementById(`pdf-seite-${seite + 1}`) : null;
    if (!karte) return false;
    const huelle = document.getElementById("pdf-seiten");
    if (huelle && huelle.tagName === "DETAILS") huelle.open = true;
    karte.scrollIntoView({ block: "start" });
    return true;
  }
  // One card button: the answer goes to the server; the server sends the whole new state back.
  async function kartenAktion(fund, aktion, extra) {
    let r = aktionsAnfrage(fund, aktion, extra);
    if (r.typ === "zuordnung") {
      const wahl = await zuordnungFenster(r.regel);
      if (wahl === "entfernen") { await berichtEntfernen(); return; }
      if (wahl !== true) return;
      r = aktionsAnfrage(fund, aktion, { ...(extra || {}), bestaetigt: true });
    }
    if (r.typ === "post") { await post(r.pfad, r.body); return; }
    if (r.typ === "seite") {
      zurSeite(r.seite);
      message([`Zieh auf Seite ${r.seite + 1} einen Kasten über die Stelle, die schwarz sein soll.`], true);
      return;
    }
    if (r.typ === "seiten") {
      const s = ersteUngeseheneSeite(z);
      zurSeite(s);
      message(["Sieh dir die Seiten noch einmal genau an und zieh einen Kasten über die Stelle, die die App gefunden hat."], true);
      return;
    }
    if (r.typ === "linie") {
      zurSeite(r.seite);
      message([`Zieh auf Seite ${r.seite + 1} die Kopf- oder Fußlinie an ihrem Griff dorthin, wo Persönliches `
        + "endet. Die Linie gilt nur für diese Seite in diesem Bericht."], true);
      return;
    }
    if (r.typ === "kasten_hier") {
      zurSeite(ersteUngeseheneSeite(z));
      message(["Zieh auf der Seite einen Kasten über die Stelle, die weg muss, und wähl dann „Nur hier, in diesem "
        + "Bericht“."], true);
      return;
    }
    if (r.typ === "ohne_vorlage") { await vorlageWechseln("ohne"); return; }
    if (r.typ === "entfernen") { await berichtEntfernen(); return; }
    if (r.typ === "assistent") { window.location.href = `/dokumente/${id}/schwaerzen`; return; }
    message(["Diesen Knopf gibt es auf der Prüfseite nicht. Lade die Seite neu. Bleibt es so, ist das ein Fehler der App."]);
  }
  const flaecheVon = (schluessel) => (z.seiten || []).flatMap((s) => s.flaechen || []).find((f) => f.schluessel === schluessel);
  // The finding as this page shows it: actions adapted (see aktionenFuerPruefseite).
  function anzeigeFund(f) {
    const aktionen = aktionenFuerPruefseite(f, { gesperrt: !!(f.flaeche && flaecheVon(f.flaeche)?.gesperrt),
      ohneVorlage: z.ohne_vorlage === true });
    return { ...f, aktion: aktionen[0] || null, aktionen_weitere: aktionen.slice(1) };
  }
  // Crop of the original picture around the finding, built from the bounding box.
  function cutout(s, f) {
    const wrap = el("div"), img = el("img");
    wrap.style.cssText = "position:relative;overflow:hidden;width:100%;max-width:24rem;margin:0.5rem 0;";
    const [x0, y0, x1, y1] = f.bbox, w = Math.max(x1 - x0, .01), h = Math.max(y1 - y0, .01);
    img.alt = "Ausschnitt aus dem Original an der markierten Stelle";
    img.style.cssText = `position:absolute;width:${100 / w}%;left:${-x0 / w * 100}%;top:${-y0 / h * 100}%;`
      + `height:${100 / h}%;max-width:none;`;
    img.addEventListener("load", () => {
      wrap.style.aspectRatio = `${w * img.naturalWidth} / ${h * img.naturalHeight}`;
    });
    img.src = s.original;
    wrap.append(img);
    return wrap;
  }
  function karteFuer(f, nummer) {
    if (!FK()) {
      return el("p", (f.titel || f.meldung || "Unbekannter Punkt") + " – Lade die Seite neu, um das zu klären.", "wz-fehler");
    }
    const k = FK().karte(anzeigeFund(f), { nummer, risiko: z.risiko,
      onAktion: (fund, aktion, extra) => run(() => kartenAktion(f, aktion, extra)) });
    // The crop of the original stays in the card: on the blacked-out picture the place cannot be seen.
    const s = hatOrt(f) && fundOffen(f) ? (z.seiten || []).find((x) => x.nr === f.seite) : null;
    const titel = s && k.querySelector ? k.querySelector(".fk-titel") : null;
    if (titel) titel.after(cutout(s, f));
    return k;
  }
  // Drag a rectangle over the page picture; on release the box questions open beside the page (nothing is sent
  // before an answer). While a box waits for its label, a short tap on a page names the text line instead.
  function drawable(frame, seite) {
    let start = null;
    const rect = el("div");
    rect.style.cssText = "position:absolute;border:2px dashed currentColor;pointer-events:none;display:none;";
    frame.append(rect);
    const at = (event) => {
      const r = frame.getBoundingClientRect();
      return [clamp((event.clientX - r.left) / r.width), clamp((event.clientY - r.top) / r.height)];
    };
    const show = (a, b) => {
      rect.style.display = "block";
      rect.style.left = `${Math.min(a[0], b[0]) * 100}%`; rect.style.top = `${Math.min(a[1], b[1]) * 100}%`;
      rect.style.width = `${Math.abs(a[0] - b[0]) * 100}%`; rect.style.height = `${Math.abs(a[1] - b[1]) * 100}%`;
    };
    frame.addEventListener("pointerdown", (event) => {
      if (busy) return;
      start = at(event);
      frame.setPointerCapture?.(event.pointerId);
    });
    frame.addEventListener("pointermove", (event) => { if (start) show(start, at(event)); });
    frame.addEventListener("pointerup", (event) => {
      if (!start) return;
      const a = start, b = at(event);
      start = null; rect.style.display = "none";
      if (Math.abs(a[0] - b[0]) < .01 && Math.abs(a[1] - b[1]) < .01 && entwurf && entwurf.warteAufAntippen) {
        antippen(seite, b);
        return;
      }
      if (Math.abs(a[0] - b[0]) < .01 || Math.abs(a[1] - b[1]) < .01) return;
      neuerKasten({ seite, x0: Math.min(a[0], b[0]), y0: Math.min(a[1], b[1]),
        x1: Math.max(a[0], b[0]), y1: Math.max(a[1], b[1]) });
    });
  }
  // A drawn box: without a template (or if the question module did not load) it applies to this report only, which
  // is always more black. Otherwise its card asks first.
  function neuerKasten(kasten) {
    if (busy) return;
    const KF = window.KastenFragen;
    if (!KF || KF.ersteFrage(kastenKontext(z, kasten.seite)) === null) {
      run(() => kastenSenden({ ...kasten, nur_hier: true }, null));
      return;
    }
    entwurf = { kasten, index: null, warteAufAntippen: false };
    vorlageOffen = null;
    neuZeichnen();
    document.getElementById("pdf-kasten-entwurf")?.scrollIntoView({ block: "nearest" });
  }
  // The tapped text line becomes the label of the waiting box (the server checks it is no patient data).
  function antippen(seite, punkt) {
    const e = entwurf;
    if (!e) return;
    run(() => kastenSenden({ ...e.kasten, anker_punkt: { seite, x: punkt[0], y: punkt[1] } }, e.index));
  }
  // Answer of the questions to the server: "nur hier" as a report box, otherwise into the template at once.
  async function kastenSenden(kasten, index) {
    const r = kastenAnfrage(kasten, index);
    if (!r) { message(["Sag zuerst, wofür der Kasten gilt."]); return; }
    entwurf = null;
    if (r.pfad === "/kasten") { await post(r.pfad, r.body); return; }
    try {
      await post(r.pfad, r.body);
    } catch (err) {
      // The template stays as it was; the server kept the box for this report only. Show that state at once.
      if (err.zustand) { z = zustandZusammen(z, err.zustand, "/kasten"); neuZeichnen(); }
      throw err;
    }
    message([uebernahmeText(z.uebernahme)], true);
  }
  // Card of a drawn box (or of a template box being changed): the questions of kasten_fragen.js, one at a time.
  function entwurfKarte() {
    const k = entwurf.kasten;
    const karte = el("section", undefined, "wz-karte pdf-kasten-karte");
    karte.id = "pdf-kasten-entwurf";
    karte.append(el("p", entwurf.index !== null ? "Kasten der Vorlage ändern" : "Neuer Kasten", "pdf-eigene-titel"));
    if (entwurf.warteAufAntippen) {
      karte.append(el("p", "Tippe auf der Seite den Anfang einer Textzeile an, die in anderen Berichten neben diesem "
        + "Kasten steht (ohne Zahlen). Was passiert: Die App schwärzt den Kasten nur auf Seiten, auf denen diese Zeile "
        + "steht. Warum: So trifft der Kasten auf Folgeseiten nicht die Messwerte.", "klein"));
    } else {
      const fragen = el("div");
      karte.append(fragen);
      const kontext = { ...kastenKontext(z, k.seite), ...(entwurf.index !== null ? { muster: true } : {}) };
      window.KastenFragen.karte(fragen, k, kontext, (fertig) => {
        if (fertig.warteAufAntippen) {
          entwurf = { ...entwurf, kasten: fertig, warteAufAntippen: true };
          neuZeichnen();
          message(["Tippe jetzt auf der Seite die Textzeile an, an der die App die Seiten erkennt."], true);
          return;
        }
        run(() => kastenSenden(fertig, entwurf ? entwurf.index : null));
      });
    }
    karte.append(button(entwurf.index !== null ? "Abbrechen" : "Kasten verwerfen", async () => {
      entwurf = null; neuZeichnen();
    }, "wz-knopf zweitrangig"));
    return karte;
  }
  // Card of a tapped template box: "Nur hier frei lassen" (this report only, with the confirm window on name or
  // birth date) or "Ändern" (questions anew; without the box's template index the redaction wizard does it).
  function vorlagenKarte(s, f) {
    const t = vorlagenKastenTexte();
    const karte = el("section", undefined, "wz-karte pdf-kasten-karte");
    karte.append(el("p", `${t.titel} · Seite ${s.nr + 1}`, "pdf-eigene-titel"), el("p", t.was, "klein"),
      el("p", t.warum, "klein"));
    const row = el("div", undefined, "wz-aktionen");
    t.knoepfe.forEach(([wert, text]) => row.append(button(text, async () => {
      vorlageOffen = null;
      if (wert === "frei") {
        if (!f.gesperrt) { await post("/flaeche", { schluessel: f.schluessel, wo: ORT }); return; }
        if (await bestaetigen("flaeche")) await post("/flaeche", { schluessel: f.schluessel, bestaetigt: true, wo: ORT });
        else neuZeichnen();
        return;
      }
      if (Number.isInteger(f.vorlage_index)) {
        const [x0, y0, x1, y1] = f.rechteck;
        entwurf = { kasten: { seite: s.nr, x0, y0, x1, y1 }, index: f.vorlage_index, warteAufAntippen: false };
        neuZeichnen();
        return;
      }
      window.location.href = `/dokumente/${id}/schwaerzen`;
    }, wert === "frei" ? "wz-knopf" : "wz-knopf zweitrangig")));
    row.append(button(t.zu, async () => { vorlageOffen = null; neuZeichnen(); }, "wz-knopf zweitrangig"));
    karte.append(row);
    return karte;
  }
  // Header and footer line of each page, draggable "nur hier" (only this report, only this page). Arrow keys move
  // the line, Enter saves. A line that uncovers name or birth date needs the confirm window (server: GESPERRT).
  function linien(frame, s, nr) {
    const lage = linienVonSeite(s);
    [["kopf", lage.kopf, "Kopflinie"], ["fuss", lage.fuss, "Fußlinie"]].forEach(([art, wert, name]) => {
      const griff = el("button", undefined, `pdf-linie pdf-linie-${art}`);
      griff.type = "button";
      griff.append(el("span", `${name} · nur hier`, "pdf-linie-wort"));
      griff.setAttribute("aria-label", `${name} von Seite ${nr + 1} verschieben (Pfeiltasten, Enter speichert)`);
      let ziehen = false, jetzt = wert;
      const zeigen = (v) => { jetzt = clamp(v); griff.style.top = `${jetzt * 100}%`; };
      zeigen(wert);
      const yVon = (event) => { const r = frame.getBoundingClientRect(); return (event.clientY - r.top) / r.height; };
      const fertig = () => { if (Math.abs(jetzt - wert) >= 0.005) run(() => linieSetzen(nr, art, jetzt)); };
      griff.addEventListener("pointerdown", (event) => {
        event.stopPropagation();  // no box drawing from the line
        if (busy) return;
        ziehen = true;
        griff.setPointerCapture?.(event.pointerId);
      });
      griff.addEventListener("pointermove", (event) => { if (ziehen) zeigen(yVon(event)); });
      griff.addEventListener("pointerup", (event) => {
        event.stopPropagation();
        if (!ziehen) return;
        ziehen = false;
        fertig();
      });
      griff.addEventListener("keydown", (event) => {
        if (event.key === "ArrowUp" || event.key === "ArrowDown") {
          event.preventDefault();
          zeigen(jetzt + (event.key === "ArrowUp" ? -0.01 : 0.01));
        } else if (event.key === "Enter") { event.preventDefault(); fertig(); }
      });
      frame.append(griff);
    });
  }
  async function linieSetzen(seite, art, wert) {
    const body = randBody(z, seite, art, wert);
    try {
      await post("/rand", body);
    } catch (err) {
      if (!randGesperrt(err)) throw err;
      if (await bestaetigen("rand")) await post("/rand", { ...body, bestaetigt: true });
      else neuZeichnen();  // the line goes back to where it was
    }
  }
  // Clickable black areas over the page picture; a click switches the area off / on for this report only.
  // A black template box opens its card first ("Nur hier frei lassen" | "Ändern"); report boxes carry "nur hier".
  function overlay(frame, s) {
    (s.flaechen || []).forEach((f) => {
      const [x0, y0, x1, y1] = f.rechteck;
      const ausVorlage = vorlagenKasten(f, s, z);
      const b = el("button", f.gesperrt ? "🔒" : f.an ? "" : "aus", flaecheKlasse(f));
      b.type = "button";
      b.dataset.schluessel = f.schluessel;
      b.setAttribute("aria-pressed", f.an ? "true" : "false");
      const name = { kopf: "Kopfbereich", fuss: "Fußbereich", kasten: ausVorlage ? "Kasten aus der Vorlage"
        : "Kasten nur hier", code: "Code" }[f.art] || "Fläche";
      b.setAttribute("aria-label", `${name} auf Seite ${s.nr + 1}${f.verdacht ? " (fraglicher Code)" : ""}`);
      b.style.cssText = `left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%;`;
      if (f.art === "kasten" && !ausVorlage) b.append(el("span", "nur hier", "pdf-nur-hier"));
      if (f.gesperrt) b.title = f.an ? "Hier steht Name oder Geburtsdatum. Ausschalten nur nach Rückfrage."
        : "Hier steht Name oder Geburtsdatum. Du hast die Fläche ausgeschaltet – tippen setzt sie wieder.";
      b.addEventListener("click", () => run(async () => {
        if (ausVorlage && f.an) {
          vorlageOffen = vorlageOffen === f.schluessel ? null : f.schluessel;
          entwurf = null;
          neuZeichnen();
          return;
        }
        if (f.gesperrt && f.an) {
          if (await bestaetigen("flaeche")) await post("/flaeche", { schluessel: f.schluessel, bestaetigt: true, wo: ORT });
        } else await post("/flaeche", { schluessel: f.schluessel, wo: ORT });
      }));
      b.addEventListener("pointerdown", (event) => event.stopPropagation());  // no box drawing from a click
      frame.append(b);
    });
  }
  // An X at the top right corner of each own box on this page removes the box (drawn by mistake? one tap).
  function entfernenKreuze(frame, seite) {
    (z.extra || []).forEach((k, i) => {
      if (k.nur_seite !== seite) return;
      const x = el("button", "✕", "kasten-x"); x.type = "button";
      x.setAttribute("aria-label", `Eigenen Kasten ${i + 1} entfernen`); x.title = "Kasten entfernen";
      x.style.left = `${k.x1 * 100}%`; x.style.top = `${k.y0 * 100}%`;
      x.addEventListener("pointerdown", (event) => event.stopPropagation());  // no box drawing from a click
      x.addEventListener("click", () => run(() => post(`/kasten/${i}/entfernen`, {})));
      frame.append(x);
    });
  }
  // Numbered frames (border only, never a fill) over the open check points of this page. They let clicks through to
  // the black areas; only the number at the corner is a button (jumps to its card).
  function markierungen(frame, liste, nr) {
    if (!FK()) return;
    liste.filter(fundOffen).forEach((f) => {
      const m = FK().markierung(f, nr[f.schluessel]);
      if (!m) return;
      m.addEventListener("pointerdown", (event) => event.stopPropagation());  // the number: no box drawing
      frame.append(m);
    });
  }
  function ganzerBericht(liste, nr) {
    if (!liste.length) return;
    const block = el("section", undefined, "pdf-ganzer-bericht");
    block.append(el("h2", "Zum ganzen Bericht"));
    const sortiert = FK() ? FK().sortiert(liste) : liste;
    sortiert.forEach((f) => block.append(karteFuer(f, fundOffen(f) ? nr[f.schluessel] : undefined)));
    box.append(block);
  }
  // Own boxes of this page beside it (goal 3): each with "Entfernen".
  function eigeneBeiSeite(spalte, indizes) {
    if (!indizes.length) return;
    const block = el("div", undefined, "pdf-eigene-kaesten");
    block.append(el("p", "Eigene Kästen auf dieser Seite", "pdf-eigene-titel"));
    indizes.forEach((i) => {
      const row = el("div", undefined, "wz-aktionen");
      row.id = `pdf-kasten-${i + 1}`;
      row.append(el("span", `Kasten ${i + 1}`), button("Entfernen", () => post(`/kasten/${i}/entfernen`, {})));
      block.append(row);
    });
    spalte.append(block);
  }
  function pages(proSeite, nr) {
    const darf = sichtbar(z), frei = darf.bearbeiten;
    const eigene = eigeneKaestenNachSeite(z.extra, (z.seiten || []).length);
    let huelle;
    if (seitenZuklappen(z)) {
      huelle = el("details", undefined, "pdf-seiten-zu");
      huelle.append(el("summary", "Erst klären, wessen Bericht das ist. Seiten trotzdem zeigen"));
    } else huelle = el("section");
    huelle.id = "pdf-seiten";
    box.append(huelle);
    huelle.append(el("h2", "Seiten ansehen"));
    huelle.append(el("p", darf.eigeneKaesten || frei
      ? "Sieh dir jede Seite genau an, erst dann kannst du freigeben. Was du an einer Seite ändern kannst, steht "
        + "rechts in der Box „Bearbeiten“."
      : "Sieh dir jede Seite genau an.", "klein"));
    z.seiten.forEach((s, i) => {
      const nrSeite = typeof s.nr === "number" ? s.nr : i;
      const card = el("article", undefined, "wz-karte pdf-seite-karte"); huelle.append(card);
      card.id = `pdf-seite-${nrSeite + 1}`;
      card.append(el("h3", `Seite ${s.nr + 1}`));
      const raster = el("div", undefined, "pdf-seite-raster seiten-zeile"); card.append(raster);
      const frame = el("div", undefined, "wz-seite seiten-zeile__seite");
      frame.style.position = "relative"; frame.style.touchAction = "none";
      const img = el("img"); img.src = s.bild; img.alt = `Seite ${s.nr + 1}, so geht sie an Claude`; img.draggable = false;
      img.style.maxWidth = "100%";
      frame.append(img);
      const spalte = el("div", undefined, "pdf-seite-karten seiten-zeile__spalte");
      raster.append(frame, spalte);
      const hier = FK() ? FK().sortiert(proSeite[nrSeite] || []) : (proSeite[nrSeite] || []);
      if (frei) overlay(frame, s);
      if (darf.eigeneKaesten) entfernenKreuze(frame, nrSeite);
      // suspected code: black in the result until answered; the original shows through (see-through), so what
      // lies under the spot (e.g. values) can be checked before answering
      hier.filter((f) => fundOffen(f) && f.art === "code_verdacht" && Array.isArray(f.bbox)).forEach((f) => {
        const [x0, y0, x1, y1] = f.bbox, w = x1 - x0, h = y1 - y0;
        if (!(w > 0 && h > 0)) return;
        const fenster = el("div", undefined, "pdf-original-fenster");
        Object.assign(fenster.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` });
        const orig = el("img"); orig.src = `/dokumente/${id}/seite/${nrSeite}.png`; orig.alt = ""; orig.draggable = false;
        Object.assign(orig.style, { width: `${100 / w}%`, left: `${(-x0 / w) * 100}%`, top: `${(-y0 / h) * 100}%` });
        fenster.append(orig, el("span", "Original darunter"));
        frame.append(fenster);
      });
      markierungen(frame, hier, nr);
      if (darf.eigeneKaesten) drawable(frame, nrSeite);
      if (frei) linien(frame, s, nrSeite);
      if (darf.eigeneKaesten && entwurf && entwurf.kasten.seite === nrSeite) {
        const k = entwurf.kasten, vorschau = el("div", undefined, "pdf-kasten-vorschau");
        vorschau.style.cssText = `left:${k.x0 * 100}%;top:${k.y0 * 100}%;width:${(k.x1 - k.x0) * 100}%;`
          + `height:${(k.y1 - k.y0) * 100}%;`;
        frame.append(vorschau);
        spalte.append(entwurfKarte());
      }
      const offenHier = frei && vorlageOffen ? (s.flaechen || []).find((f) => f.schluessel === vorlageOffen) : null;
      if (offenHier) spalte.append(vorlagenKarte(s, offenHier));
      hier.filter(fundOffen).forEach((f) => spalte.append(karteFuer(f, nr[f.schluessel])));
      if (darf.eigeneKaesten) eigeneBeiSeite(spalte, eigene.seiten[nrSeite] || []);
      if (s.angesehen) spalte.append(el("p", `Seite ${s.nr + 1} angesehen ✓`, "pdf-angesehen-ok"));
      else {
        spalte.append(button("Seite angesehen", () => post("/angesehen", { seite: nrSeite }), "wz-knopf pdf-angesehen"));
        beobachten(frame, nrSeite);
      }
      hier.filter((f) => !fundOffen(f)).forEach((f) => spalte.append(karteFuer(f)));
    });
  }
  // A page counts as seen once at least half of its picture was on screen for a moment: scrolling through is enough.
  // Folded pages are never on screen, so they never count.
  let beobachter = null;
  const timers = new Map();
  function beobachten(frame, nr) {
    if (!("IntersectionObserver" in window) || z.status === "freigegeben") return;
    if (!beobachter) beobachter = new IntersectionObserver((eintraege) => {
      eintraege.forEach((e) => {
        const seite = Number(e.target.dataset.seite);
        if (e.isIntersecting && e.intersectionRatio >= 0.5) {
          if (!timers.has(seite)) timers.set(seite, setTimeout(() => automatisch(seite), 1200));
        } else { clearTimeout(timers.get(seite)); timers.delete(seite); }
      });
    }, { threshold: [0, 0.5] });
    frame.dataset.seite = String(nr);
    beobachter.observe(frame);
  }
  function automatisch(seite) {
    timers.delete(seite);
    const s = z && z.seiten.find((x) => x.nr === seite);
    if (!s || s.angesehen) return;
    if (busy) { timers.set(seite, setTimeout(() => automatisch(seite), 800)); return; }
    run(async () => {
      // Quiet and in place: rebuilding the whole page while scrolling would make it jump.
      z = zustandZusammen(z, await request("/angesehen", { seite }, true), "/angesehen");
      const card = document.getElementById(`pdf-seite-${seite + 1}`);
      const knopf = card && card.querySelector(".pdf-angesehen");
      if (knopf && z.seiten.find((x) => x.nr === seite)?.angesehen) {
        knopf.replaceWith(el("p", `Seite ${seite + 1} angesehen ✓`, "pdf-angesehen-ok"));
      }
      box.querySelector(".pdf-stand")?.replaceWith(stand());
      box.querySelector(".pdf-aktionen")?.replaceWith(actions());
    });
  }
  function stand() {
    const fehlt = wasFehlt(z);
    const leiste = el("div", undefined, "pdf-stand");
    leiste.setAttribute("role", "status");
    leiste.append(el("strong", z.status === "freigegeben" ? "Freigegeben" : fehlt.length ? "Noch nicht freigebbar" : "Bereit zur Freigabe"));
    leiste.append(el("span", standText(z)));
    const plakette = FK() ? FK().risikoPlakette(z.risiko) : null;
    if (plakette) leiste.append(plakette);
    const offen = FK() ? FK().sortiert(offeneFunde(z)) : offeneFunde(z);
    const naechste = (z.seiten || []).find((s) => !s.angesehen);
    if (offen.length && FK()) {
      const a = el("a", "Zum nächsten Punkt"); a.href = "#" + FK().ankerId(offen[0].schluessel);
      a.addEventListener("click", (event) => { if (FK().zurKarte(offen[0].schluessel)) event.preventDefault(); });
      leiste.append(a);
    } else if (naechste && !seitenZuklappen(z)) {
      const a = el("a", `Zur Seite ${naechste.nr + 1}`); a.href = `#pdf-seite-${naechste.nr + 1}`; leiste.append(a);
    } else if (!fehlt.length && sichtbar(z).freigeben) {
      const a = el("a", "Zum Freigeben"); a.href = "#pdf-freigeben"; leiste.append(a);
    }
    return leiste;
  }
  // Tool box "Bearbeiten" right beside the pages, scrolling along: what the user can do to this report and the own
  // boxes. Each own box also stands beside its page with "Entfernen"; here it jumps there. A box without a page has
  // no page to stand beside: it keeps its "Entfernen" here.
  function extras() {
    werkzeug.replaceChildren();
    const darf = sichtbar(z), frei = darf.bearbeiten;
    werkzeug.hidden = !(darf.eigeneKaesten || frei);
    if (werkzeug.hidden) return;
    const ohne = z.ohne_vorlage === true;
    werkzeug.append(el("h2", "Bearbeiten"));
    werkzeug.append(el("p", ohne ? "Ohne Vorlage gilt alles hier nur für diesen Bericht."
      : "Was du hier tust, gilt nur für diesen Bericht. Einzige Ausnahme: Ein Kasten, für den du „Für jeden Bericht“ "
        + "wählst, geht sofort in die Vorlage.", "pdf-werkzeug__satz"));
    const bild = pruefLegende();
    if (bild) werkzeug.append(bild);
    const teil = (titel, ...absaetze) => {
      const t = el("section", undefined, "pdf-werkzeug__teil");
      t.append(el("h3", titel));
      absaetze.forEach((a) => t.append(el("p", a, "klein")));
      werkzeug.append(t);
      return t;
    };
    if (darf.eigeneKaesten) teil("Kasten ziehen",
      "Zieh auf der Seite mit der Maus oder dem Finger einen Kasten über die Stelle, die schwarz sein soll.",
      ohne ? "Was passiert: Der Kasten gilt nur für diesen Bericht und erscheint unten in dieser Box."
        : "Nach dem Ziehen fragt die App, wofür der Kasten gilt. „Nur hier, in diesem Bericht“ legt ihn unten in dieser "
          + "Box ab. „Für jeden Bericht“ schreibt ihn sofort in die Vorlage.");
    if (frei) teil("Schwarze Fläche antippen",
      "Tippe auf eine schwarze Fläche, um sie für diesen Bericht auszuschalten. "
        + "Was passiert: Die Stelle ist dann im PDF für Claude lesbar. Nochmal tippen macht sie wieder schwarz. ",
      "Warum: Manchmal deckt die Vorlage einen Messwert ab, den Claude braucht. Flächen mit Name oder Geburtsdatum (🔒) "
        + "gehen nur nach einer Rückfrage aus.");
    if (frei) teil("Kopf- und Fußlinie verschieben",
      "Zieh die Linie auf einer Seite an ihrem Griff. Was passiert: Alles über der Kopflinie und unter der Fußlinie "
        + "wird schwarz, nur auf dieser Seite und nur in diesem Bericht.",
      "Warum: Manchmal ist der Kopf auf einer Seite größer als angelernt.");
    if (!sichtbar(z).eigeneKaesten) return;
    const extra = z.extra || [];
    const liste = teil("Eigene Kästen (nur hier)");
    if (!extra.length) { liste.append(el("p", "Noch keine eigenen Kästen.", "klein")); return; }
    const ul = el("ul", undefined, "pdf-kurzliste"); liste.append(ul);
    extra.forEach((k, i) => {
      const li = el("li", undefined, "wz-aktionen"); ul.append(li);
      li.append(el("span", kurzlisteText(k, i)));
      if (Number.isInteger(k && k.nur_seite) && document.getElementById(`pdf-seite-${k.nur_seite + 1}`)) {
        const a = el("a", `Zur Seite ${k.nur_seite + 1}`); a.href = `#pdf-kasten-${i + 1}`;
        a.style.cssText = "display:inline-flex;align-items:center;min-height:48px;";
        a.addEventListener("click", (event) => { if (zurSeite(k.nur_seite)) event.preventDefault(); });
        li.append(a);
      }
      li.append(button("Entfernen", () => post(`/kasten/${i}/entfernen`, {})));
    });
  }
  // Released: the done line, the way back to the customer and, right below, the withdraw form of the template.
  const zurueckziehenBlock = document.getElementById("pdf-zurueckziehen");
  function fertigBlock() {
    const t = fertigTexte(z);
    if (!t) return;
    const block = el("section", undefined, "pdf-fertig-block");
    block.append(el("p", t.titel, "pdf-fertig"));
    if (t.zurueckHref) {
      const a = el("a", t.zurueck, "wz-knopf"); a.href = t.zurueckHref;
      a.style.cssText = "display:inline-flex;align-items:center;min-height:48px;margin:0.5rem 0;";
      block.append(a);
    }
    if (zurueckziehenBlock) block.append(zurueckziehenBlock);
    else block.append(el("p", t.zurueckziehen, "klein"));
    box.append(block);
  }
  // Sample report: no release, a way to the training page instead.
  function musterBlock() {
    const t = musterTexte(z);
    if (!t) return;
    const block = el("section", undefined, "pdf-muster-block");
    block.append(el("p", t.titel, "pdf-fertig"), el("p", t.text, "klein"));
    const a = el("a", t.link, "wz-knopf"); a.href = `/labore/anlernen/${encodeURIComponent(id)}`;
    a.style.cssText = "display:inline-flex;align-items:center;min-height:48px;margin:0.5rem 0;";
    block.append(a);
    box.append(block);
  }
  // "Diesen Bericht doch ohne Vorlage schwärzen" / "Doch mit Vorlage schwärzen" (never for a sample report).
  function vorlageBlock() {
    const art = vorlageWechsel(z);
    if (!art) return;
    const t = vorlageWechselTexte(art);
    const block = el("section", undefined, "pdf-vorlage-wechsel");
    block.append(el("h2", art === "mit" ? "Dieser Bericht läuft ohne Vorlage" : "Passt die Vorlage nicht?"));
    t.absaetze.forEach((a) => block.append(el("p", a, "klein")));
    block.append(button(t.knopf, () => vorlageWechseln(art), "wz-knopf zweitrangig"));
    box.append(block);
  }
  // Mandatory window first; only the named choice switches. Back with a template: no or several fitting templates
  // are chosen on the report page.
  async function vorlageWechseln(art) {
    const t = vorlageWechselTexte(art);
    const ok = await pflichtDialog({ titel: t.titel, absaetze: t.absaetze,
      knoepfe: [[true, t.ja, "zweitrangig"], [false, t.nein, ""]] });
    if (ok !== true) return;
    entwurf = null; vorlageOffen = null;
    if (art === "ohne") {
      await post("/ohne-vorlage", { uebernehmen: true });
      message(["Dieser Bericht läuft jetzt ohne Vorlage. Sieh dir jede Seite noch einmal an."], true);
      return;
    }
    await post("/mit-vorlage", {});
    if (z.status === "vorlage_fehlt" || z.status === "vorlage_mehrdeutig") {
      window.location.href = `/dokumente/${id}?pdf=${z.status === "vorlage_fehlt" ? "keine_vorlage" : "mehrere"}`;
    }
  }
  // Release. The server decides: open points or unseen pages refuse (409 with the state), risk "hoch" without the
  // risk confirmation refuses with the risk value (409): then the risk window, and only "Trotzdem freigeben" sends
  // the release again with bestaetigt_risiko.
  async function freigeben(bestaetigtRisiko) {
    let result;
    try {
      result = await request("/freigeben", freigabeBody(bestaetigtRisiko));
    } catch (err) {
      const risiko = risikoNachfrage(err);
      if (risiko && !bestaetigtRisiko) {
        if (err.zustand) z = zustandZusammen(z, err.zustand, "/freigeben");
        freigabeFehler = null;
        render();
        if (!FK()) { message(["Das Fenster zum Risiko konnte nicht laden. Lade die Seite neu."]); return; }
        if (await FK().risikoFenster(risiko)) await freigeben(true);
        return;
      }
      // Shown right below the release button, never only at the top. A blocked release brings the state with the
      // new check point of the final check: show it and scroll to the summary.
      freigabeFehler = (err.items || ["Das hat nicht geklappt. Bitte versuche es erneut."])
        .map((t) => (typeof t === "string" ? t : t.text)).join(" ");
      if (err.zustand) z = zustandZusammen(z, err.zustand, "/freigeben");
      render();
      message([], true);
      document.getElementById(err.zustand ? "pdf-funde" : "pdf-freigeben")?.scrollIntoView({ block: "start" });
      return;
    }
    freigabeFehler = null;
    // Done: back to the customer, who shows the green message once (Spec goal 6).
    if (typeof result.weiter === "string" && result.weiter.startsWith("/kunden/")) {
      window.location.href = result.weiter;
      return;
    }
    z = await request("");
    render();
    message([`Freigegeben: ${result.datei}`], true);
  }
  // Every box already decided through its questions: no save window before the release (spec Z5).
  async function release() {
    await freigeben(false);
  }
  function actions() {
    const c = el("div", undefined, "pdf-aktionen");
    if (!sichtbar(z).freigeben) {
      // released (done line at the top) or sample report: no release button here
      if (z.status === "freigegeben" && z.ausgabe) c.append(el("p", `Datei für Claude: ${z.ausgabe}`, "klein"));
      return c;
    }
    const row = el("div", undefined, "wz-aktionen"); c.append(row);
    row.id = "pdf-freigeben";
    const hoch = z.risiko && z.risiko.stufe === "hoch";
    const b = button("Freigeben", release, hoch ? "wz-knopf pdf-freigeben-hoch" : "wz-knopf");
    b.disabled = z.status === "freigegeben" || !freigabeMoeglich(z) || offeneFunde(z).length > 0;
    row.append(b);
    const plakette = FK() ? FK().risikoPlakette(z.risiko) : null;
    if (plakette) row.append(plakette);
    const fehlt = wasFehlt(z);
    if (b.disabled && fehlt.length) row.append(el("p", `Freigeben geht erst, wenn das erledigt ist: ${fehlt.join(" · ")}.`, "klein"));
    if (z.status !== "freigegeben") {
      c.append(el("p", "Was passiert: Die App legt die Seiten genau so, wie du sie oben siehst, als PDF in den Ordner, "
        + "den Claude sieht. Danach ist der Bericht gesperrt. Warum: Was dort nicht schwarz ist, kann Claude lesen.", "klein"));
      const liste = freigabeListe(z.risiko);
      if (liste) {
        c.append(el("p", liste.titel, "pdf-freigabe-liste-titel"));
        const ul = el("ul", undefined, "fk-posten");
        liste.punkte.forEach((t) => ul.append(el("li", t)));
        c.append(ul);
      }
    }
    if (freigabeFehler) {
      const p = el("p", freigabeFehler, "wz-fehler pdf-freigabe-fehler");
      p.setAttribute("role", "alert");
      c.append(p);
    }
    return c;
  }
  function render() {
    box.replaceChildren();
    werkzeug.replaceChildren(); werkzeug.hidden = true;
    if (z.status === "vorlage_fehlt" || z.status === "vorlage_mehrdeutig") {
      box.append(el("p", z.status === "vorlage_fehlt" ? "Für diesen Bericht gibt es noch keine Vorlage."
        : "Mehrere Vorlagen passen. Bitte wähle im Assistenten genau eine.", "wz-fehler"));
      return;
    }
    if (beobachter) { beobachter.disconnect(); beobachter = null; }
    timers.forEach((t) => clearTimeout(t)); timers.clear();
    const funde = z.funde || [];
    const nr = FK() ? FK().nummern(funde) : {};
    const verteilt = fundeNachSeite(funde, (z.seiten || []).length);
    fertigBlock();
    musterBlock();
    box.append(stand());
    const neuGelesen = neuGelesenText(z);
    if (neuGelesen) {
      const p = el("p", neuGelesen, "pdf-neu-gelesen");
      p.setAttribute("role", "status");
      box.append(p);
    }
    if (!FK()) box.append(el("p", "Ein Teil der Prüfseite konnte nicht laden. Lade die Seite neu.", "wz-fehler"));
    if (anlernenFertig(z, vonAssistent) && sichtbar(z).freigeben) {
      const p = el("p", "Du hast diesen Bericht gerade beim Anlernen geprüft. Es ist nichts mehr offen. ", "pdf-fertig");
      const a = el("a", "Zum Freigeben"); a.href = "#pdf-freigeben"; p.append(a);
      box.append(p);
    }
    if (FK()) {
      const zus = FK().zusammenfassung(funde, z.risiko);
      zus.id = "pdf-funde";
      box.append(zus);
      if (offeneFunde(z).length) box.append(el("p", "Jeder Knopf sagt, was du bestätigst. Deine Antworten auf dieser "
        + "Seite gelten nur für diesen Bericht, die Vorlage ändert sich dadurch nicht.", "klein"));
    }
    ganzerBericht(verteilt.ganz, nr);
    pages(verteilt.seiten, nr);
    extras();
    vorlageBlock();
    box.append(actions());
    leisteNachziehen();
  }
  // The rail beside the page (server-rendered) moves on with the state: all pages seen and nothing open -> "Freigeben".
  function leisteNachziehen() {
    const t = leistenSchritte(z);
    const li = document.querySelectorAll(".ablauf__bahn--bericht .ablauf__schritt");
    if (!t || li.length < 3) return;
    [[li[1], t.pruefen], [li[2], t.freigeben]].forEach(([n, zustand]) => {
      n.className = `ablauf__schritt ablauf__schritt--${zustand}`;
      if (zustand === "aktiv") n.setAttribute("aria-current", "step"); else n.removeAttribute("aria-current");
      const marke = n.querySelector(".ablauf__marke");
      if (marke) marke.textContent = zustand === "erledigt" ? "✓" : zustand === "aktiv" ? "●" : "○";
      const wort = n.querySelector(".ablauf__zustand");
      if (wort) wort.textContent = zustand === "erledigt" ? "erledigt" : zustand === "aktiv" ? "jetzt" : "noch offen";
    });
  }
  // Picture legend (legende.js): what on this page stays in this report and what goes into the template, with the
  // elements the user sees on the pages. Empty when the legend did not load or nothing can be edited.
  function pruefLegende() {
    const LG = window.Legende || null, darf = sichtbar(z);
    if (!LG || !z || !(darf.eigeneKaesten || darf.bearbeiten)) return null;
    const w = el("div", undefined, "legende-bild");
    const hier = [];
    if (darf.bearbeiten) hier.push(["linie", "Kopf- und Fußlinie je Seite verschieben", "nur hier"],
      ["flaeche", "schwarze Fläche antippen: lesbar, nochmal: wieder schwarz"]);
    if (darf.eigeneKaesten) hier.push(["hier", z.ohne_vorlage === true ? "gezogener Kasten"
      : "gezogener Kasten mit „Nur hier, in diesem Bericht“"]);
    w.append(LG.bahn("bericht", "Nur dieser Bericht", hier));
    if (darf.eigeneKaesten && z.ohne_vorlage !== true) {
      w.append(LG.bahn("vorlage", "Vorlage – jeder künftige Bericht",
        [["kasten", "gezogener Kasten mit „Für jeden Bericht“: geht sofort in die Vorlage"]]));
    }
    return w;
  }
  // Mandatory help window: "Was du tust / Warum"; closes only with "Verstanden".
  function hint(what, why, force) {
    let stored = null;
    try { stored = localStorage.getItem(HINT_KEY); } catch (e) { /* storage unavailable: show the hint */ }
    if (!force && !hinweisAnzeigen(stored)) return;
    const d = el("dialog", undefined, "wz-dialog");
    d.setAttribute("aria-labelledby", "pdf-hinweis-titel");
    const title = el("p", "Was du tust", "wz-dialog-titel"); title.id = "pdf-hinweis-titel";
    const whyTitle = el("p", "Warum", "wz-dialog-titel");
    const label = el("label", "Hinweise dauerhaft ausblenden "), cb = el("input");
    cb.type = "checkbox"; cb.checked = !hinweisAnzeigen(stored);
    cb.style.minWidth = "24px"; cb.style.minHeight = "24px";
    label.style.cssText = "display:flex;align-items:center;gap:8px;min-height:48px;cursor:pointer";
    label.append(cb);
    const folge = el("p", "Dann öffnen sich die Fenster „Was du tust / Warum“ nicht mehr von selbst. Zurückholen: "
      + "Hilfe → Hinweise.", "klein");
    const ok = el("button", "Verstanden"); ok.type = "button"; ok.style.minHeight = "48px";
    ok.addEventListener("click", () => {
      try { localStorage.setItem(HINT_KEY, cb.checked ? "aus" : "an"); } catch (e) { /* ignore */ }
      d.close(); d.remove();
    });
    d.addEventListener("cancel", (event) => event.preventDefault());
    const bild = pruefLegende();
    d.append(title, el("p", what), ...(bild ? [bild] : []), whyTitle, el("p", why), label, folge, ok);
    root.append(d); d.showModal();
  }
  const HINT_WAS = "Sieh dir jede Seite genau an. Was noch zu tun ist, steht als Karte neben der Seite, die Stelle ist "
    + "auf dem Bild nummeriert. Zieh bei Bedarf Kästen über Stellen, die schwarz sein sollen; danach fragt die App, "
    + "wofür der Kasten gilt. Kopf- und Fußlinie verschiebst du je Seite an ihrem Griff.";
  const HINT_WARUM = "Nur diese Bilder gehen an Claude. Was du nicht schwärzt, ist dort lesbar.";
  const help = button("Hinweise anzeigen", async () => hint(HINT_WAS, HINT_WARUM, true));
  root.insertBefore(help, arbeit);
  run(async () => { z = await request(""); render(); hint(HINT_WAS, HINT_WARUM); });
})();
