// Pure helpers are shared with the Node tests.
// <schwaerz-helfer>
const KASTEN_RAND = 0.004;      // margin around a tapped text box when the wizard lays a box over it
const RECHTER_RAND = 0.99;      // "bis zum rechten Rand": right edge of the box
const GEPRUEFT_FELD = { name_schreibweise: "name", geburtsdatum_abweichung: "geburtsdatum" };
const ERLEDIGT_STATUS = ["bestaetigt", "ausnahme", "erledigt"];
// Birth date differs from the customer's: saving and release wait for an explicit confirmation (server rule).
const ZUORDNUNG_STOPP = ["abweichung", "kein_beleg"];
// Which check point a confirmation while tapping settles on the server (pdfweg._anlernen_bestaetigen), and how the
// wizard names it in the done list.
const BEIM_ANTIPPEN = {
  name_schreibweise: { art: "name_fehlt", titel: "Name: anders geschrieben als beim Kunden" },
  geburtsdatum_abweichung: { art: "zuordnung", regeln: ZUORDNUNG_STOPP,
    titel: "Geburtsdatum: weicht ab – das Labor hat sich vertippt" },
};
const CODE_WAS = "Beantworte die Code-Frage nach dem Speichern auf der Prüfseite. Dort klickst du „Schwärzen“ oder "
  + "„Kein Code“. Bis dahin geht nichts an Claude. Das Speichern der Vorlage sperrt die Frage nicht.";
const CODE_WARUM = "Die Antwort gilt nur für diesen Bericht, nicht für die Vorlage. Hier im Assistenten zeichnet jede "
  + "Antwort die Vorschau neu, dann ginge das Speichern nicht.";
function kastenNormieren(k) {
  const clamp = (v) => Math.max(0, Math.min(1, v));
  if (![k.x0, k.y0, k.x1, k.y1].every(Number.isFinite)) throw new Error("Invalid rectangle");
  const result = { ...k, x0: clamp(Math.min(k.x0, k.x1)), y0: clamp(Math.min(k.y0, k.y1)),
    x1: clamp(Math.max(k.x0, k.x1)), y1: clamp(Math.max(k.y0, k.y1)) };
  if (result.x0 >= result.x1 || result.y0 >= result.y1) throw new Error("Empty rectangle");
  return result;
}
function kastenAusZug(start, ende, seite) {
  if (!Number.isInteger(seite) || seite < 0) return null;
  let k;
  try { k = kastenNormieren({ seite, x0: start.x, y0: start.y, x1: ende.x, y1: ende.y,
    seiten: seite === 0 ? "erste" : "folge" }); } catch { return null; }
  return k.x1 - k.x0 < .01 || k.y1 - k.y0 < .01 ? null : k;
}
// Box exactly over a tapped text box ([x0, y0, x1, y1] as page fractions) plus a small margin; bisRand stretches it
// to the right edge (a longer name in the next report would stick out otherwise). Pages as for a drawn box.
function kastenAusBox(bbox, seite, bisRand) {
  if (!Array.isArray(bbox) || bbox.length !== 4 || !Number.isInteger(seite) || seite < 0) return null;
  const [x0, y0, x1, y1] = bbox;
  try {
    return kastenNormieren({ seite, x0: x0 - KASTEN_RAND, y0: y0 - KASTEN_RAND,
      x1: bisRand ? Math.max(x1 + KASTEN_RAND, RECHTER_RAND) : x1 + KASTEN_RAND, y1: y1 + KASTEN_RAND,
      seiten: seite === 0 ? "erste" : "folge" });
  } catch { return null; }
}
// Button "bis zum rechten Rand verlaengern" in a box row: never makes a box narrower.
function bisZumRand(k) {
  return { ...k, x1: Math.max(k.x1, RECHTER_RAND) };
}
// Is the point under one of the black areas of a page? flaechen: the server's areas of that page
// (schwaerzung.flaechen_je_seite); only "schwarz: true" counts, a broken area never does (fail closed).
function punktInFlaechen(punkt, flaechen) {
  if (!punkt || ![punkt.x, punkt.y].every(Number.isFinite) || !Array.isArray(flaechen)) return false;
  return flaechen.some((f) => {
    const b = f && f.schwarz === true && Array.isArray(f.bbox) && f.bbox.length === 4 && f.bbox.every(Number.isFinite)
      ? f.bbox : null;
    return !!b && punkt.x >= b[0] && punkt.x <= b[2] && punkt.y >= b[1] && punkt.y <= b[3];
  });
}
// The tick "only where the label is" needs a label: beschriftung is its text (null: none, undefined: not known yet).
function kastenKannOptional(k) {
  return !!k && typeof k.beschriftung === "string" && k.beschriftung !== "";
}
// deckt(punkt) (optional): is a tapped name / birth date under black? Without black step 3 is not done (design 6.6).
// ohne (mode "Ohne Vorlage"): the sample date may be marked "not in the report" (false); the check page then asks
// for it. Step 1: a header and a footer line per page (`kopf_seiten`, `fuss_seiten`), the header above the footer.
function schritteFertig(einteilung, deckt, ohne = false) {
  const e = einteilung || {}, coordinate = (n) => Number.isFinite(n) && n >= 0 && n <= 1;
  const field = (p) => p && Number.isInteger(p.seite) && p.seite >= 0 && coordinate(p.x) && coordinate(p.y);
  const linien = (l) => Array.isArray(l) && l.length > 0 && l.every(coordinate);
  // name / birth date: tapped (and under black), or false = "this lab does not print it"
  const pflicht = (name) => e.felder?.[name] === false ||
    (!!field(e.felder?.[name]) && (typeof deckt !== "function" || !!deckt(e.felder[name])));
  return { 1: linien(e.kopf_seiten) && linien(e.fuss_seiten) && e.kopf_seiten.length === e.fuss_seiten.length &&
      e.kopf_seiten.every((k, i) => k < e.fuss_seiten[i]),
    2: Array.isArray(e.kaesten) && e.kaesten.every((k) =>
      [k.x0, k.y0, k.x1, k.y1].every(coordinate) && k.x0 < k.x1 && k.y0 < k.y1 &&
      (k.nur_hier === true || ["erste", "folge", "letzte", "alle"].includes(k.seiten))),
    3: pflicht("name") && pflicht("geburtsdatum") &&
      (!!field(e.felder?.probendatum) || (ohne && e.felder?.probendatum === false)) &&
      (e.felder?.befunddatum == null || !!field(e.felder.befunddatum)) };
}
// Step 3 text list: for date fields only boxes that contain a date (a few buttons instead of hundreds). The server
// marks them ("datum", werte.ist_datum); the browser has no date rule of its own.
function boxenFuerFeld(boxen, feld) {
  const alle = Array.isArray(boxen) ? boxen : [];
  return feld === "name" ? alle : alle.filter((b) => !!b && b.datum === true);
}
// felder_geprueft without the entries of one field: a new tap (or "not in the report") voids its confirmation.
function geprueftOhneFeld(liste, feld) {
  return (Array.isArray(liste) ? liste : []).filter((w) => GEPRUEFT_FELD[w] !== feld);
}
function geprueftMit(liste, werte) {
  return [...new Set([...(Array.isArray(liste) ? liste : []), ...werte])].filter((w) => w in GEPRUEFT_FELD);
}
// Checks of a tap still open: one the user already settled in this tap (e.g. "Dieselbe Person") is left out.
function offenePruefungen(pruefungen, geklaert) {
  return (pruefungen || []).filter((p) => !((p && p.aktionen) || []).some((a) => a && a.geprueft &&
    (geklaert || []).includes(a.geprueft)));
}
// What a button in the tap window does (server action names of feld-pruefen).
function tippAktion(a) {
  switch (a && a.art) {
    case "kasten_darueber": return { typ: "kasten", bisRand: false };
    case "kasten_bis_rand": return { typ: "kasten", bisRand: true };
    case "selbst_ziehen": return { typ: "schritt", schritt: Number.isInteger(a.schritt) ? a.schritt : 2 };
    case "dieselbe_person": return { typ: "geprueft", wert: a.geprueft || "name_schreibweise" };
    case "kunde_stimmt": return { typ: "kunde_stimmt", wert: a.geprueft || "geburtsdatum_abweichung" };
    case "falscher_kunde": case "bericht_entfernen": return { typ: "entfernen" };
    default: return { typ: "bleiben" };  // anderes_feld, anderes_datum, unknown: the field stays as it was
  }
}
function feldVonFund(fund) {
  const art = fund && fund.art;
  if (art === "probendatum" || art === "befunddatum") return art;
  if (art === "zuordnung") return "geburtsdatum";
  if (art === "name_fehlt") return "name";
  return null;
}
// Actions of a finding when the server sends none yet (older state): never closes a hard finding with one click.
function standardAktionen(fund) {
  const f = fund || {};
  if (f.art === "schwaerz_treffer" || f.art === "schlusspruefung" || f.hart) {
    return [{ art: "kasten_ziehen", text: "In Schritt 2 Kasten ziehen", schritt: 2 },
      ...(f.ausnahme_moeglich ? [{ art: "akzeptieren", text: "Ist kein Kundendatum", pflichtfenster: true }] : [])];
  }
  switch (f.art) {
    case "code_verdacht": return [];
    case "probendatum": return [{ art: "zu_schritt", schritt: 3, feld: "probendatum", text: "Datum in Schritt 3 antippen" }];
    case "befunddatum": return [{ art: "bestaetigen", text: "Ohne Befunddatum weiter" },
      { art: "zu_schritt", schritt: 3, feld: "befunddatum", text: "Datum in Schritt 3 antippen" }];
    case "name_fehlt": return [{ art: "bestaetigen", text: "Richtiger Kunde – Name steht nicht drin" },
      { art: "bericht_entfernen", text: "Falscher Kunde" }];
    case "zuordnung": return [{ art: "bestaetigen", text: "Richtiger Kunde – ich habe verglichen", pflichtfenster: true },
      { art: "bericht_entfernen", text: "Falscher Kunde – Bericht hier entfernen" }];
    case "lesbarkeit": return [{ art: "bestaetigen", text: "Seite geprüft – nichts Persönliches zu sehen" }];
    case "beschriftung_fehlt": return [{ art: "bestaetigen", text: "Kasten sitzt richtig" }];
    default: return [{ art: "bestaetigen", text: "Geprüft – passt so" }];
  }
}
// Index of the template box a "label missing" finding is about (server field, or the wizard hint with the same text).
function kastenZuFund(fund, hinweise) {
  if (Number.isInteger(fund && fund.kasten)) return fund.kasten;
  const h = (hinweise || []).find((x) => x && Number.isInteger(x.kasten) && x.text === (fund && fund.meldung));
  return h ? h.kasten : null;
}
// Was this done finding confirmed while tapping in step 3 (felder_geprueft), not with a button in step 4?
function beimAntippen(fund, geprueft) {
  return (Array.isArray(geprueft) ? geprueft : []).some((w) => {
    const m = BEIM_ANTIPPEN[w];
    return !!m && fund.art === m.art && (!m.regeln || m.regeln.includes(fund.regel));
  });
}
// One server action as the wizard offers it (null: not offered here).
function wizardAktion(f, a, kaesten) {
  if (!a || !a.art) return null;
  switch (a.art) {
    case "code_antwort": return null;  // answered on the check page after saving (see kartenFund)
    case "nur_mit_beschriftung": case "nur_beschriftung": {
      const nr = Number.isInteger(a.kasten) ? a.kasten : f.kasten, k = Number.isInteger(nr) ? (kaesten || [])[nr] : null;
      return kastenKannOptional(k) && !k.optional ? { ...a, art: "nur_mit_beschriftung", kasten: nr } : null;
    }
    // the removal window of the report page is the confirmation: no second window in front of it
    case "bericht_entfernen": return { ...a, pflichtfenster: false };
    case "bestaetigen":
      if (f.art === "zuordnung" && f.regel === "abweichung") {
        // the same window as when tapping: two honest causes, only the tick confirms the lab's typo
        return { ...a, pflichtfenster: false, fenster: "kunde_stimmt", grund: "labor_vertippt" };
      }
      if (f.art === "zuordnung" && f.regel === "kein_beleg") return { ...a, pflichtfenster: true, grund: "kein_beleg" };
      return a;
    case "zu_schritt": return a.schritt === 3 && !a.feld && feldVonFund(f) ? { ...a, feld: feldVonFund(f) } : a;
    default: return a;
  }
}
// A finding as the wizard shows it: the server's actions as far as they work here (fallback: standardAktionen).
// geprueft = felder_geprueft of the layout (done findings confirmed while tapping keep "beim Antippen bestätigt").
function kartenFund(fund, hinweise, kaesten, geprueft) {
  const f = { ...fund };
  if (ERLEDIGT_STATUS.includes(f.status)) {
    if (f.herkunft === "anlernen") {
      const m = beimAntippen(f, geprueft) && Object.values(BEIM_ANTIPPEN).find((x) => x.art === f.art);
      if (m) f.titel = m.titel;
      else { f.titel = `${f.titel || f.meldung || f.art} – hier bestätigt`; f.herkunft = null; }
    }
    return f;
  }
  let aktionen = (f.aktion ? [f.aktion, ...(f.aktionen_weitere || [])] : standardAktionen(f))
    .map((a) => wizardAktion(f, a, kaesten)).filter(Boolean);
  if (f.art === "code_verdacht") {
    // answering repaints the page and voids the wizard's preview proof: the check page asks after saving
    aktionen = [{ art: "zum_speichern", text: "Erst speichern, dann auf der Prüfseite beantworten" }];
    f.was_passiert = CODE_WAS;
    f.warum = f.warum ? `${f.warum} ${CODE_WARUM}` : CODE_WARUM;
  }
  if (f.art === "beschriftung_fehlt" && !aktionen.some((a) => a.art === "nur_mit_beschriftung")) {
    const nr = kastenZuFund(f, hinweise), k = Number.isInteger(nr) ? (kaesten || [])[nr] : null;
    if (kastenKannOptional(k) && !k.optional) {
      aktionen.push({ art: "nur_mit_beschriftung", kasten: nr, text: "Nur dort schwärzen, wo die Beschriftung steht" });
    }
  }
  f.aktion = aktionen[0] || null;
  f.aktionen_weitere = aktionen.slice(1);
  return f;
}
// Risk value as the wizard shows it: items confirmed with a button in step 4 say "hier bestätigt" (as the cards do).
function risikoAnzeige(risiko, funde) {
  if (!risiko || !Array.isArray(risiko.posten)) return risiko || null;
  const je = new Map((funde || []).map((f) => [f.schluessel, f]));
  return { ...risiko, posten: risiko.posten.map((p) => {
    const f = je.get(p.schluessel);
    return f && p.wo === "anlernen" && f.herkunft === null ? { ...p, titel: f.titel, wo: null } : p;
  }) };
}
function bboxListe(b) {
  const r = Array.isArray(b) ? b : b && typeof b === "object" ? [b.x0, b.y0, b.x1, b.y1] : null;
  return r && r.length === 4 && r.every(Number.isFinite) ? r : null;
}
// What a card button does in the wizard. extra: input of the card (typed sample date: {wert}).
function kartenAktion(fund, aktion, extra) {
  const a = aktion || {}, f = fund || {}, wo = "anlernen";
  switch (a.art) {
    case "kasten_ziehen": {
      // a box over the marked spot goes into the template (the wizard teaches every future report of this lab)
      const bbox = bboxListe(f.bbox);
      return bbox && Number.isInteger(f.seite) && !Number.isInteger(a.schritt)
        ? { typ: "kasten", seite: f.seite, bbox } : { typ: "schritt", schritt: Number.isInteger(a.schritt) ? a.schritt : 2 };
    }
    case "zu_schritt": return { typ: "schritt", schritt: Number.isInteger(a.schritt) ? a.schritt : 3,
      feld: a.feld || feldVonFund(f) };
    case "bestaetigen": return { typ: "post", pfad: "/pdf/bestaetigen", ...(a.fenster ? { fenster: a.fenster } : {}),
      body: { schluessel: f.schluessel, wo, ...(a.pflichtfenster || a.fenster ? { bestaetigt: true } : {}),
        ...(a.grund ? { grund: a.grund } : {}) } };
    // only after the card's mandatory window; without it the server refuses (fail closed)
    case "akzeptieren": return { typ: "post", pfad: "/pdf/ausnahme",
      body: { schluessel: f.schluessel, bestaetigt: !!a.pflichtfenster, wo } };
    case "probendatum_eintippen": return { typ: "post", pfad: "/pdf/probendatum",
      body: { datum: String((extra && extra.wert) || "") } };
    case "bericht_entfernen": return { typ: "entfernen" };
    case "nur_mit_beschriftung": case "nur_beschriftung": {
      const nr = Number.isInteger(a.kasten) ? a.kasten : f.kasten;
      return Number.isInteger(nr) ? { typ: "nur_beschriftung", kasten: nr } : { typ: "unbekannt" };
    }
    case "seiten_durchsehen": return { typ: "durchsehen" };
    case "zum_speichern": return { typ: "zum_speichern" };
    default: return { typ: "unbekannt" };
  }
}
// Findings that block saving the template. An open code question does not: it belongs to this report only and is
// answered on the check page after saving (the release stays blocked there). Unknown status = open (fail closed).
function speicherSperren(funde) {
  return (funde || []).filter((f) => !ERLEDIGT_STATUS.includes(f && f.status) && !(f && f.art === "code_verdacht"));
}
function speicherbar(z) {
  if (!z || !Array.isArray(z.seiten) || !z.seiten.length || speicherSperren(z.funde).length) return false;
  if (z.status === "bereit") return true;
  return z.status === "pruefen" && z.seiten.every((s) => s && s.angesehen === true) &&
    (z.funde || []).some((f) => f && f.art === "code_verdacht");
}
// Wizard hints of a preview: label missing on a page (with box index, not shown as a finding), a tapped field still
// visible (step 3), and the rest (for information only).
function hinweisGruppen(hinweise, funde) {
  const out = { kasten: [], feld: [], info: [] };
  (hinweise || []).forEach((h, index) => {
    const text = String((h && (h.text || h.meldung)) || h || "");
    if (Number.isInteger(h && h.kasten)) {
      // the wizard hint carries no page field, its text starts with "Seite N:" (same source as the server finding)
      const m = /^Seite (\d+):/.exec(text), seite = Number.isInteger(h.seite) ? h.seite : m ? Number(m[1]) - 1 : null;
      const gezeigt = (funde || []).some((f) => f && (f.meldung === text ||
        (Number.isInteger(f.kasten) && f.kasten === h.kasten && (seite == null || !Number.isInteger(f.seite)
          || seite === f.seite))));
      if (!gezeigt) out.kasten.push({ ...h, text, index });
    } else if (h && h.schritt === 3) {
      out.feld.push({ ...h, text, index, rolle: /geburtsdatum/i.test(text) ? "geburtsdatum" : "name" });
    } else {
      out.info.push(text);
    }
  });
  return out;
}
// Sentence under the save button: what is still missing (numbered open findings, pages not looked at). codeOffen:
// an open code question, which does not block saving but must be answered afterwards.
function speichernFehlt(offen, ungesehen, veraltet, codeOffen) {
  if (veraltet) return "Speichern geht, sobald die Vorschau zu deiner Einteilung passt: Tippe „Vorschau erneuern“.";
  const teile = [...(offen || []), ...(ungesehen || []).map((n) => `Seite ${n} ansehen`)];
  const satz = teile.length ? `Speichern geht, sobald erledigt ist: ${teile.join(" · ")}.` : "";
  const code = codeOffen ? "Beantworte die Code-Frage nach dem Speichern auf der Prüfseite." : "";
  return [satz, code].filter(Boolean).join(" ");
}
// Step 4 "Benennen": the three fields and how the wizard names them.
const BENENNEN_FELDER = [["labor", "Labor"], ["name", "Name der Vorlage"], ["erkennungsmerkmal", "Erkennungsmerkmal"]];
// Sentence under "Weiter" in step 4: which fields are still empty or have a server message (fehler: [{feld, text}]).
// A message without a known field (no answer, unreadable request) keeps "Weiter" locked as well (fail closed).
function benennenFehlt(einteilung, fehler) {
  const e = einteilung || {}, liste = Array.isArray(fehler) ? fehler : [];
  const leer = (feld) => (feld === "erkennungsmerkmal"
    ? !(Array.isArray(e.erkennungsmerkmal) && e.erkennungsmerkmal.some((m) => typeof m === "string" && m.trim()))
    : !(typeof e[feld] === "string" && e[feld].trim()));
  const fehlt = BENENNEN_FELDER.filter(([feld]) => leer(feld) || liste.some((f) => f && f.feld === feld))
    .map(([, name]) => name);
  if (liste.some((f) => !f || !BENENNEN_FELDER.some(([feld]) => feld === f.feld))) fehlt.push("die Prüfung der Angaben");
  return fehlt.length ? `Es fehlt noch: ${fehlt.join(", ")}` : "";
}
// Suggested template name once a lab is known (like the four standard templates): "<Labor> (PDF)".
function vorschlagName(labor) {
  const l = typeof labor === "string" ? labor.trim() : "";
  return l ? `${l} (PDF)` : "";
}
// Step 1: header and footer line per page. A layout with `kopf_seiten`/`fuss_seiten` of the right length keeps
// them; an old layout (kopf erste/folge/folge_ohne_kopf, fuss) is read as the server reads it.
function linienAusEinteilung(einteilung, anzahl) {
  const e = einteilung || {}, n = Number.isInteger(anzahl) && anzahl > 0 ? anzahl : 0;
  const zahl = (v, rest) => (Number.isFinite(v) && v >= 0 && v <= 1 ? v : rest);
  const passt = (l) => Array.isArray(l) && l.length === n && l.every((v) => Number.isFinite(v) && v >= 0 && v <= 1);
  const alt = e.kopf && typeof e.kopf === "object" ? e.kopf : {};
  const ohne = Array.isArray(alt.folge_ohne_kopf) ? alt.folge_ohne_kopf : [];
  return {
    kopf_seiten: passt(e.kopf_seiten) ? [...e.kopf_seiten] : Array.from({ length: n }, (_, i) =>
      (i === 0 ? zahl(alt.erste, 0) : ohne.includes(i) ? 0 : zahl(alt.folge, 0))),
    fuss_seiten: passt(e.fuss_seiten) ? [...e.fuss_seiten] : Array(n).fill(zahl(e.fuss, 1)),
  };
}
// A line drawn on page `index`: this page takes the value, and so does every later page whose line the user has not
// drawn yet (`gezogen`: pages drawn by hand). Prefilled values stay changeable.
function linieSetzen(liste, gezogen, index, wert) {
  const selbst = new Set(Array.isArray(gezogen) ? gezogen : []);
  return (Array.isArray(liste) ? liste : []).map((v, i) => (i === index || (i > index && !selbst.has(i)) ? wert : v));
}
// Mode "Ohne Vorlage": every box applies to this report only (no questions, never in a template). A sample date
// marked "not in the report" goes as null: the check page then asks for it (never silently left out).
function einzelEinteilung(einteilung) {
  const e = einteilung || {}, felder = { ...(e.felder || {}) };
  if (felder.probendatum === false) felder.probendatum = null;
  return { ...e, kaesten: (e.kaesten || []).map(({ beschriftung, ...k }) => ({ ...k, nur_hier: true })), felder };
}
// </schwaerz-helfer>

(function () {
  "use strict";
  const root = document.getElementById("schwaerz");
  if (!root) return;
  const $ = (id) => document.getElementById(id), content = $("sw-inhalt"), errors = $("sw-fehler");
  const api = `/api/dokumente/${root.dataset.dokument}`;
  const kunde = root.dataset.kunde || "dem gewählten Kunden";
  // Mode "Ohne Vorlage" (set by the server from the report's state): three steps, then the check page; no template.
  const ohne = root.dataset.modus === "ohne";
  const titles = ohne ? ["Seiten einteilen", "Was muss weg", "Daten antippen"]
    : ["Seiten einteilen", "Was muss weg", "Daten antippen", "Benennen", "Ergebnis"];
  const letzter = titles.length;
  // Pages whose header / footer line the user drew by hand (later pages take a drawn line until drawn themselves).
  const gezogen = { kopf: new Set(), fuss: new Set() };
  const fields = ["name", "geburtsdatum", "probendatum", "befunddatum"];
  const names = { name: "Name", geburtsdatum: "Geburtsdatum", probendatum: "Probendatum", befunddatum: "Befunddatum" };
  const AUFGABE = { name: "Tippe im Bild auf den Namen der Person. (Pflicht)",
    geburtsdatum: "Tippe im Bild auf das Geburtsdatum. (Pflicht)",
    probendatum: "Tippe im Bild auf das Probendatum. (Pflicht)",
    befunddatum: "Tippe im Bild auf das Befunddatum. (freiwillig)" };
  const WAS_PASSIERT = {
    name: `Was passiert: Die App prüft sofort, ob der Name unter Schwarz liegt und zu ${kunde} passt. Der Name wird nie gespeichert.`,
    geburtsdatum: `Was passiert: Die App prüft sofort, ob das Datum unter Schwarz liegt und zu ${kunde} passt. `
      + (ohne ? "Das Datum wird nie gespeichert." : "Die Vorlage merkt sich nur die Stelle, nie das Datum."),
    probendatum: ohne ? "Was passiert: An dieser Stelle liest die App das Probendatum dieses Berichts. Es geht an Claude."
      : "Was passiert: An dieser Stelle liest die App in jedem Bericht dieses Labors das Probendatum. Es geht an Claude.",
    befunddatum: ohne ? "Was passiert: An dieser Stelle liest die App das Befunddatum dieses Berichts. Es geht an Claude."
      : "Was passiert: An dieser Stelle liest die App in jedem Bericht dieses Labors das Befunddatum. Es geht an Claude.",
  };
  // Tips in mode "Ohne Vorlage": the three steps of this report only.
  const TIPPS_OHNE = [
    ["Zieh auf jeder Seite die Kopflinie an das Ende des Kopfs und die Fußlinie an den Anfang des Fußes. Ziehst du "
      + "auf einer Seite, übernehmen die folgenden Seiten die Linie, bis du dort selbst ziehst. Eine Linie an der Blattkante bedeutet: keiner.",
    "Alles über der Kopflinie und unter der Fußlinie wird schwarz. Die Linien gelten nur für diesen Bericht."],
    ["Ziehe Kästen um alles, was weg muss. Jeder Kasten gilt nur hier, genau an dieser Stelle. Rot gestrichelt: Name und "
      + "Geburtsdatum, die noch lesbar sind – „Alle schwärzen“ legt dort Kästen an.",
      "Dieser Bericht bekommt keine Vorlage, darum fragt die App nicht, wofür ein Kasten gilt. Denke auch an Adressen, Nummern und Codes."],
    ["Tippe Name, Geburtsdatum und Probendatum an. Steht etwas davon nicht im Bericht, nimm den Knopf in der Aufgabe oben. Das Befunddatum ist freiwillig. „Weiter“ führt dann auf die Prüfseite.",
      "Name und Geburtsdatum braucht die App, um vor der Freigabe zu prüfen, dass beides wirklich schwarz ist und der Bericht zum richtigen Kunden gehört."],
  ];
  const TIPPS = [
    ["Du lernst hier die Vorlage für dieses Labor an. Was du in diesem Assistenten einstellst, gilt für JEDEN künftigen "
      + "Bericht dieses Labors. Nur was du ausdrücklich „nur hier“ machst, gilt allein für diesen Bericht: ein Kasten mit "
      + "„Nur hier, in diesem Bericht“ und alles, was du mit „Kasten hier anlegen“ oder „Alle schwärzen“ schwärzt. "
      + "Rechts in der Box „Was gilt wofür“ siehst du jederzeit, was in die Vorlage geht und was nur hier gilt. "
      + "Jetzt: Zieh auf jeder Seite die Kopflinie an das Ende des Kopfs und die Fußlinie an den Anfang des Fußes. Ziehst du auf "
      + "einer Seite, übernehmen die folgenden Seiten die Linie, bis du dort selbst ziehst. Eine Linie an der Blattkante bedeutet: keiner.",
    "Alles über der Kopflinie und unter der Fußlinie wird schwarz. So bleiben persönliche Angaben im Kopf und Fuß "
      + "nicht sichtbar. Seiten mit gleicher Linie erkennt die App in künftigen Berichten an ihrem festen Text wieder; "
      + "findet sie keinen, schwärzt sie dort den größten Kopf und Fuß."],
    ["Ein Kasten, den du ziehst, ist für die Vorlage gedacht: Er gilt in jedem Bericht, außer du antwortest „Nur hier“. "
      + "Rot gestrichelt markiert die App Name und Geburtsdatum dieses Berichts; „Kasten hier anlegen“ und „Alle schwärzen“ "
      + "gelten nur für diesen Bericht. Ziehe Kästen um alles, was weg muss. Gleich danach fragt die App neben der Seite höchstens zwei Dinge: ob der Kasten nur in diesem Bericht oder in jedem Bericht dieses Labors gilt, und auf welchen Seiten. Steht etwas nur auf manchen Seiten (z. B. „Befund validiert durch“), antworte „Nur wo … steht“ oder tippe selbst einen festen Text als Erkennung an.",
      "Was nur in diesem Bericht steht, gehört nicht in die Vorlage. Berichte sind verschieden lang, darum merkt sich die App keine Seitenzahl. Alles außerhalb von Schwarz bleibt im Bericht, auch Grafiken. Denke auch an Adressen, Nummern und Codes."],
    ["Tippe Name, Geburtsdatum und Probendatum an. Die App prüft jedes Feld sofort und sagt dir, was nicht passt. Druckt das Labor etwas davon nicht, nimm den Knopf in der Aufgabe oben. Das Befunddatum ist freiwillig.",
      "Name und Geburtsdatum braucht die App, um vor jeder Freigabe zu prüfen, dass beides wirklich schwarz ist, und um den Bericht dem richtigen Kunden zuzuordnen."],
    ["Gib der Vorlage drei Angaben: das Labor, einen Namen und ein Erkennungsmerkmal. Die App prüft jede Angabe sofort und sagt dir direkt am Feld, was nicht passt. „Weiter“ geht, sobald alle drei stimmen.",
      "Mit diesen Angaben erkennt die App jeden künftigen Bericht dieses Labors und findet die Vorlage wieder. Erst wenn sie stimmen, rechnet die App das Ergebnis."],
    ["Oben steht, was noch zu tun ist. Sieh dir jede fertige Seite genau an und bestätige sie mit „Seite angesehen“. Dann speicherst du unten.",
      "Diese Bilder sind das Ergebnis. Deine Sichtprüfung hilft, persönliche Angaben zu finden, die die App übersehen hat."],
  ];
  // Step 4: what each field does and why (Was passiert / Warum), shown under the field.
  const BENENNEN_TEXT = {
    labor: ["Die App zeigt diesen Namen bei jedem Bericht dieses Labors, zum Beispiel auf der Kundenseite.",
      "So siehst du sofort, von welchem Labor ein Bericht kommt. Er steht in der Vorlage, darum keine persönlichen Daten."],
    name: ["Unter diesem Namen findest du die Vorlage unter „Labore“ wieder.",
      "Hat ein Labor mehrere Berichtsformen, hältst du die Vorlagen so auseinander. Den Namen darf keine Vorlage eines anderen Labors haben."],
    erkennungsmerkmal: ["An diesem Text erkennt die App künftige Berichte dieses Labors und nimmt dann diese Vorlage. Mehrere Texte trennst du mit |.",
      "Der Text muss in jedem Bericht dieses Labors stehen und darf keine Patientendaten enthalten, sonst passt die Vorlage nur zu einem Bericht. Nimm zum Beispiel den Laborname aus dem Briefkopf."],
  };
  const storageKey = "labor-app.schwaerz.hinweise";
  let data, e, step = 1, reached = 1, busy = false, fieldIndex = 0, fieldPage = 0;
  let nachherZeichnen = false;  // a result came in while busy: draw once the action is over
  let freeMode = false, preview = null, previewKey = null, imageGeneration = 0, ziel = null, angabenFehler = [];
  // Step 4: key of the values the server last checked (null: not checked), fields filled in by the app (suggestion),
  // debounce timer while typing, and the error / suggestion elements of the rendered fields.
  let angabenKey = null, angabenTimer = null, vorschauLaeuft = false;
  const vorschlaege = new Set(), angabenFelder = {};
  let kartenFehler = null;  // {schluessel, text}: the server refused an action of this card (shown under the card)
  const loaded = new Set(), seen = new Set(), tipsSeen = new Set(), gepruefteFelder = new Set();
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const button = (text, action, cls = "sw-knopf") => {
    const b = el("button", text, cls); b.type = "button";
    b.addEventListener("click", () => run(action)); return b;
  };
  const FK = () => window.FundKarten || null;
  const zeichen = (n) => (Number.isInteger(n) && n >= 1 && n <= 20 ? String.fromCodePoint(0x245f + n) : `(${n})`);
  const istOffen = (f) => (FK() ? FK().istOffen(f) : !f || f.status == null || f.status === "offen");
  function uiText(value) {
    return String(value).replace(/Anker/gi, "Beschriftung").replace(/Bereich/gi, "Abschnitt")
      .replace(/Signatur/gi, "Erkennungsmerkmal").replace(/Box/gi, "Kasten").replace(/Maske/gi, "Schwarz");
  }
  function messages(items = []) {
    errors.replaceChildren(...items.map((item) => el("p", uiText(item.text || item.meldung || item))));
    errors.hidden = !items.length;
  }
  function invalidate() {
    previewKey = null; preview = null; kartenFehler = null; loaded.clear(); seen.clear(); imageGeneration++;
  }
  function showTop() {
    root.scrollIntoView?.({ behavior: "auto", block: "start" });
    content.querySelector("h2")?.focus({ preventScroll: true });
  }
  async function run(action) {
    if (busy || data?.freigegeben) return;
    busy = true; content.inert = true; root.setAttribute("aria-busy", "true"); navigation();
    try { await action(); }
    catch (err) {
      const angaben = (err.items || []).filter((i) => i && i.schritt === 4 && i.feld);
      if (step === 5 && e && angaben.length) {
        // the server refused a name, lab or marker: back to step 4, the message stands at its field
        angabenFehler = angaben; angabenKey = angabenSchluessel();
        invalidate(); step = 4; render(); showTop();
      } else if (step === 5 && e) { invalidate(); render(); }
      messages(err.items || ["Das hat nicht geklappt. Bitte versuche es erneut."]);
    }
    finally {
      busy = false; content.inert = false; root.setAttribute("aria-busy", "false"); navigation();
      if (nachherZeichnen) { nachherZeichnen = false; if (step === 2) render(); }
    }
  }
  async function request(path, body) {
    // Slow steps (previews, checks) grey out the page and show the running time (arbeitet.js).
    const fertig = window.arbeitetZeigen ? window.arbeitetZeigen() : () => {};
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
      err.status = response.status;
      if (response.status === 409 && result.rueckfrage) err.rueckfrage = result;
      err.items = result.fehler || ["Bitte prüfe deine Eingaben."]; throw err;
    }
    return result;
  }
  function checkbox(text, value, change) {
    const label = el("label", undefined, "sw-haken"), input = el("input");
    input.type = "checkbox"; input.checked = value;
    input.addEventListener("change", () => { if (!busy) change(input.checked); });
    label.append(input, document.createTextNode(text)); return label;
  }
  // Window with named choices. tipps: shows the "hide tips" tick; pflicht: closes only through a choice (no Escape).
  function dialog(title, paragraphs, choices, { tipps = false, pflicht = false } = {}) {
    return new Promise((resolve) => {
      const d = el("dialog", undefined, "sw-dialog"), h = el("h2", title);
      h.id = "sw-dialog-titel"; d.setAttribute("aria-labelledby", h.id); d.append(h);
      paragraphs.forEach((text) => d.append(typeof text === "string" ? el("p", text) : text));
      if (tipps) d.append(checkbox("Hinweise dauerhaft ausblenden", $("sw-tipps-aus").checked, setTips));
      const close = (value) => { d.close(); d.remove(); resolve(value); };
      choices.forEach(([value, text, cls]) => {
        const b = el("button", text, cls); b.type = "button";
        b.addEventListener("click", () => close(value)); d.append(b);
      });
      d.addEventListener("cancel", (event) => { event.preventDefault(); if (!tipps && !pflicht) close(false); });
      root.append(d); d.showModal();
    });
  }
  function setTips(value) {
    $("sw-tipps-aus").checked = value;
    try { localStorage.setItem(storageKey, value ? "aus" : "an"); } catch { /* Storage may be disabled. */ }
  }
  // Picture legend with the app's own elements (same look as on the pages and the rail): orange lane = template,
  // green lane = this report; dashed line, box, red dashed hit, "nur hier" tag. Used in hints and in the box.
  const LG = () => window.Legende || null;
  function legendeBahn(art, titel, punkte) {
    if (LG()) return LG().bahn(art, titel, punkte);
    const b = el("section", undefined, `legende-bahn legende-bahn--${art}`);  // legend not loaded: text only
    b.append(el("h3", titel)); punkte.forEach(([, text]) => b.append(el("p", text, "klein")));
    return b;
  }
  const VORLAGE_PUNKTE = [["linie", "Kopf- und Fußlinie je Seite"], ["kasten", "gezogener Kasten mit „Für jeden Bericht“"],
    ["punkt", "wo Name, Geburtsdatum und Datum stehen"]];
  const BERICHT_PUNKTE = [["fund", "rot gestrichelt: „Kasten hier anlegen“ / „Alle schwärzen“"],
    ["hier", "gezogener Kasten mit „Nur hier, in diesem Bericht“"]];
  const BERICHT_PUNKTE_OHNE = [["linie", "Kopf- und Fußlinie je Seite"], ["hier", "jeder Kasten"],
    ["fund", "rot gestrichelt: „Alle schwärzen“"]];
  function legende() {
    const w = el("div", undefined, "legende-bild");
    if (ohne) w.append(legendeBahn("bericht", "Nur dieser Bericht", BERICHT_PUNKTE_OHNE));
    else w.append(legendeBahn("vorlage", "Vorlage – jeder künftige Bericht", VORLAGE_PUNKTE),
      legendeBahn("bericht", "Nur dieser Bericht", BERICHT_PUNKTE));
    return w;
  }
  async function tip(force = false) {
    if (!force && (tipsSeen.has(step) || $("sw-tipps-aus").checked)) return;
    tipsSeen.add(step);
    const text = (ohne ? TIPPS_OHNE : TIPPS)[step - 1];
    const bild = step <= 2 ? [legende()] : [];
    await dialog("Was du tust / Warum", ["Was du tust: " + text[0], ...bild, "Warum: " + text[1]], [[true, "Verstanden"]],
      { tipps: true, pflicht: true });
  }
  const aktuell = () => !!preview && previewKey === JSON.stringify(e);
  const deckt = (p) => !!p && covered(p, p.seite);
  // Box questions still open (wizard state only, never sent): box -> {antworten, verlauf, tippen}. A box with open
  // questions keeps step 2 from being done (fail closed: it is never silently a template box with default pages).
  const kastenFragen = new WeakMap();
  const KF = () => window.KastenFragen || null;
  const kastenOffen = (k) => kastenFragen.has(k);
  // fields the app filled in itself (suggestion / template) that the user has not confirmed or tapped yet
  const FELDER_ALLE = ["name", "geburtsdatum", "probendatum", "befunddatum"];
  const unbestaetigt = () => FELDER_ALLE.filter((f) => {
    const p = e?.felder?.[f];
    return !!p && typeof p === "object" && !gepruefteFelder.has(f);
  });
  const fertig = () => {
    const f = schritteFertig(e, deckt, ohne);
    if ((e?.kaesten || []).some(kastenOffen)) f[2] = false;
    if (unbestaetigt().length) f[3] = false;  // a suggestion is never taken silently: confirm or tap anew
    return f;
  };
  function canSave() {
    return aktuell() && !e.kaesten.some(kastenOffen) && preview.seiten.length === data.seiten.length && preview.seiten.length > 0 &&
      preview.seiten.every((_, i) => loaded.has(i) && seen.has(i)) && !!schritteFertig(e, deckt)[3] &&
      speicherbar(preview);
  }
  // Findings of the current preview as the wizard shows them.
  function kartenFunde() {
    return aktuell() ? (preview.funde || []).map((f) => kartenFund(f, preview.hinweise || [], e.kaesten,
      e.felder_geprueft)) : [];
  }
  const risiko = () => (aktuell() ? risikoAnzeige(preview.risiko, kartenFunde()) : null);
  function sortiert(funde) { return FK() ? FK().sortiert(funde) : funde; }
  function nummern(funde) { return FK() ? FK().nummern(funde) : {}; }
  // "Kästen fertig: 7 von 9" (answered boxes of all), or "" without boxes.
  function kaestenStand() {
    const n = e?.kaesten?.length || 0;
    return n ? `Kästen fertig: ${e.kaesten.filter((k) => !kastenOffen(k)).length} von ${n}` : "";
  }
  // Under a locked "Weiter": why, and a jump to the box whose questions are still open (never a silent dead end).
  function weiterGrund() {
    const p = $("sw-weiter-grund");
    if (!p) return;
    p.replaceChildren(); p.hidden = true; p.className = "sw-ziel-text";
    if (!busy && e && step === 2 && !$("sw-weiter").disabled && e.kaesten.length) {
      // step 2 with boxes and nothing open: say it is complete and what comes next
      p.className = "sw-weiter-ok";
      p.append(el("span", `Alle Fragen beantwortet ✓ – ${kaestenStand()}. `
        + "Zieh weitere Kästen oder tippe auf „Weiter“ – dann tippst du Name und Daten an."));
      p.hidden = false;
      return;
    }
    if (busy || !e || !$("sw-weiter").disabled) return;
    if (step === 3) {
      const offen3 = unbestaetigt();
      if (!offen3.length) return;
      p.append(el("span", "Weiter geht erst, wenn du jeden Vorschlag bestätigt oder selbst angetippt hast: "
        + offen3.map((f) => names[f] || f).join(", ") + "."));
      p.hidden = false;
      return;
    }
    if (step !== 2) return;
    const offen = e.kaesten.map((k, i) => (kastenOffen(k) ? i : -1)).filter((i) => i >= 0);
    if (!offen.length) return;
    p.append(el("span", `${kaestenStand()}. Weiter geht erst, wenn die Fragen zu ${offen.length === 1 ? "Kasten" : "den Kästen"} `
      + `${offen.map((i) => i + 1).join(", ")} beantwortet sind. Oder entferne den Kasten. `));
    const a = el("a", `Zu Kasten ${offen[0] + 1}`); a.href = `#sw-kasten-${offen[0] + 1}`;
    a.addEventListener("click", (event) => { event.preventDefault(); zumKasten(e.kaesten[offen[0]]); });
    p.append(a); p.hidden = false;
  }
  function navigation() {
    $("sw-zurueck").disabled = busy || !e || step === 1 || data?.freigegeben;
    // with a template step 5 saves with its own button; "Ohne Vorlage" goes on from step 3 to the check page
    $("sw-weiter").hidden = !ohne && step === 5;
    $("sw-weiter").textContent = ohne && step === letzter ? "Weiter zur Prüfseite" : "Weiter";
    // step 4: locked while a field is empty or has a server message; values not checked yet are checked on "Weiter"
    $("sw-weiter").disabled = busy || !e || data?.freigegeben ||
      (!ohne && step === 4 ? !!benennenFehlt(e, angabenAktuell() ? angabenFehler : []) : !fertig()[step]);
    weiterGrund();
    const save = $("sw-speichern"); if (save) save.disabled = busy || !canSave();
    const fehlt = $("sw-was-fehlt"); if (fehlt) fehlt.textContent = wasFehlt();
    const benennen = $("sw-benennen-fehlt");
    if (benennen) benennen.textContent = benennenFehlt(e, angabenAktuell() ? angabenFehler : []);
    content.querySelector(".sw-stand")?.replaceWith(stand());
    $("sw-schritte").replaceChildren(...titles.map((title, i) => {
      const b = button(`${i + 1} ${title}`, () => go(i + 1));
      b.disabled = busy || !e || i + 1 > reached || data?.freigegeben;
      if (step === i + 1) b.setAttribute("aria-current", "step"); return b;
    }));
  }
  // Task box. haftend: stays visible while the page images scroll (steps 2 with a target and 3).
  function heading(text, extra = [], haftend = false) {
    const task = el("div", undefined, haftend ? "sw-aufgabe sw-aufgabe-haftend" : "sw-aufgabe"), h = el("h2", text);
    h.tabIndex = -1;
    task.append(el("p", "Deine Aufgabe"), h, ...extra.filter(Boolean), button("Hinweis anzeigen", () => tip(true)));
    content.append(task);
  }
  function point(event, frame) {
    const r = frame.getBoundingClientRect(), clamp = (v) => Math.max(0, Math.min(1, v));
    return { x: clamp((event.clientX - r.left) / r.width), y: clamp((event.clientY - r.top) / r.height) };
  }
  function rectangle(frame, k, cls = "sw-kasten") {
    const n = el("div", undefined, cls);
    Object.assign(n.style, { left: `${k.x0 * 100}%`, top: `${k.y0 * 100}%`,
      width: `${(k.x1 - k.x0) * 100}%`, height: `${(k.y1 - k.y0) * 100}%` }); frame.append(n); return n;
  }
  // Page image with its overlays, appended to wo. art "linien" (step 1): header and footer from the lines being
  // set, released spots on the page they were drawn on. art "flaechen" (step 2): only the server's areas (black, or a
  // dashed outline where a box stays free), plus released spots. No art (step 3): the plain image.
  // kreuze: an X at the top right corner of each box removes it (step 1: released spots, step 2: boxes).
  function page(index, wo = content, art = null, kreuze = false) {
    const frame = el("div", undefined, "sw-seite"), img = el("img");
    img.src = data.seiten[index].bild; img.alt = `Original Seite ${index + 1}`; img.draggable = false;
    frame.append(img); wo.append(frame);
    if (art === "linien") {
      const top = kopfOben(index), unten = fussUnten(index);
      if (top) rectangle(frame, { x0: 0, y0: 0, x1: 1, y1: top }, "sw-schwarz");
      if (unten < 1) rectangle(frame, { x0: 0, y0: unten, x1: 1, y1: 1 }, "sw-schwarz");
      e.freigaben.forEach((k, i) => {
        if (seiteVon(k) !== index) return;
        rectangle(frame, k, "sw-frei");
        if (kreuze) kreuz(frame, k, i, e.freigaben, true);
      });
    } else if (art === "flaechen") {
      // stale areas stay visible until the answer is there; an X only when its box index is current
      const aktuell = flaechenAktuell();
      ((flaechen && flaechen[index]) || []).forEach((f) => {
        const b = bboxListe(f && f.bbox);
        if (!b) return;
        const lage = { x0: b[0], y0: b[1], x1: b[2], y1: b[3] };
        if (f.schwarz === true) {
          const nurHier = ohne || f.nur_hier === true || (Number.isInteger(f.kasten) && !!e.kaesten[f.kasten]?.nur_hier);
          rectangle(frame, lage, f.art === "kasten" ? `sw-kasten sw-kasten--${nurHier ? "bericht" : "vorlage"}` : "sw-schwarz");
          // every box carries its number and what it is for, in the rail's lane colours, so it matches its card
          // beside the page: "7 · nur hier" (this report, green) or "7 · Vorlage" (every report, orange)
          if (f.art === "kasten") {
            const nr = Number.isInteger(f.kasten) ? `${f.kasten + 1} · ` : "";
            const nur = ohne || f.nur_hier === true || (Number.isInteger(f.kasten) && !!e.kaesten[f.kasten]?.nur_hier);
            const schild = el("span", `${nr}${nur ? "nur hier" : "Vorlage"}`);
            rectangle(frame, lage, `sw-kasten-hier sw-kasten-hier--${nur ? "bericht" : "vorlage"}`).append(schild);
            // the small ✕ sits in the tag ("7 · nur hier ✕"); the card beside the page keeps the big "Entfernen"
            if (kreuze && aktuell && Number.isInteger(f.kasten) && e.kaesten[f.kasten]) {
              schild.append(kreuzKnopf(f.kasten, e.kaesten, false, index, "kasten-x-klein"));
            }
          }
        } else if (f.art === "kasten") {
          const schild = el("span", `Hier steht „${f.beschriftung || "die Beschriftung"}“ nicht – bleibt frei`,
            "sw-umriss__etikett");
          rectangle(frame, lage, "sw-umriss").append(schild);
          if (kreuze && aktuell && Number.isInteger(f.kasten) && e.kaesten[f.kasten]) {
            schild.append(kreuzKnopf(f.kasten, e.kaesten, false, index, "kasten-x-klein"));
          }
        }
      });
      e.freigaben.forEach((k) => { if (seiteVon(k) === index) rectangle(frame, k, "sw-frei"); });
    }
    return frame;
  }
  // X on a box. seite: page the X stands on. On the page the box was drawn on it removes the box; on another page
  // the wizard asks (spec Z3): remove it from every page, or change the questions - never free on one page only.
  function kreuz(frame, k, i, liste, frei, seite) {
    const x = kreuzKnopf(i, liste, frei, seite, "kasten-x");
    x.style.left = `${k.x1 * 100}%`; x.style.top = `${k.y0 * 100}%`;
    frame.append(x);
  }
  // The remove button of a box or released spot: "kasten-x" placed on the page, "kasten-x-klein" inside a tag.
  function kreuzKnopf(i, liste, frei, seite, cls) {
    const name = frei ? `Freigegebene Stelle ${i + 1}` : `Kasten ${i + 1}`;
    const x = el("button", "✕", cls); x.type = "button";
    x.setAttribute("aria-label", `${name} entfernen`); x.title = `${name} entfernen`;
    x.addEventListener("click", (event) => {
      event.stopPropagation();
      if (busy) return;
      if (!frei && Number.isInteger(seite) && seite !== seiteVon(liste[i])) { run(() => fremdEntfernen(i, seite)); return; }
      kastenFragen.delete(liste[i]); liste.splice(i, 1); invalidate(); render();
    });
    return x;
  }
  async function fremdEntfernen(i, seite) {
    const k = e.kaesten[i];
    if (!k) return;
    const wahl = await dialog(`Kasten ${i + 1} auf Seite ${seite + 1} entfernen?`, [
      `Warum die Frage: Du hast Kasten ${i + 1} auf Seite ${seiteVon(k) + 1} gezogen. Er wird auch hier schwarz, weil `
        + "er für mehrere Seiten gilt. Nur auf dieser Seite frei lassen gibt es im Assistenten nicht: Die Vorlage merkt "
        + "sich keine Seitenzahlen, und beim nächsten Bericht träfe es die falsche Stelle.",
      "Was passiert: „Kasten ganz entfernen“ nimmt ihn von allen Seiten. „Fragen ändern“ stellt die Fragen neu, z. B. "
        + "„Nur wo … steht“ oder „Nur hier, in diesem Bericht“."],
    [["entfernen", "Kasten ganz entfernen (alle Seiten)"], ["aendern", "Fragen ändern"], [false, "Abbrechen", "zweitrangig"]]);
    if (wahl === "entfernen") { kastenFragen.delete(k); e.kaesten.splice(e.kaesten.indexOf(k), 1); invalidate(); render(); }
    else if (wahl === "aendern") { fragenStellen(k); invalidate(); render(); zumKasten(k); }
  }
  // Which label a freshly drawn box hangs on (same rule as saving). Quiet request: no busy overlay.
  const holtBeschriftung = new WeakSet();  // boxes whose label request is on its way
  async function beschriftungHolen(k) {
    holtBeschriftung.add(k);
    try {
      const r = await fetch(api + "/schwaerz-assistent/beschriftung", { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kasten: k }) });
      k.beschriftung = r.ok ? ((await r.json()).beschriftung ?? null) : null;
    } catch { k.beschriftung = null; }
    holtBeschriftung.delete(k);
    if (step !== 2) return;
    if (busy) nachherZeichnen = true; else render();  // never left at "sucht …" because another action was running
  }
  // Draggable line of one page (aria: name for screen readers, e.g. with the page number).
  function line(frame, value, text, update, aria = text) {
    const b = el("button", text, "sw-linie"); b.type = "button";
    b.style.top = `${value * 100}%`; b.setAttribute("aria-label", aria);
    b.dataset.etikett = text;
    if (text.startsWith("▼")) b.className += " sw-linie-fuß";
    b.setAttribute("role", "slider"); b.setAttribute("aria-valuemin", "0");
    b.setAttribute("aria-valuemax", "100"); b.setAttribute("aria-valuenow", String(Math.round(value * 100)));
    b.setAttribute("aria-orientation", "vertical");
    const snap = (y) => y < .01 ? 0 : y > .99 ? 1 : y;
    let dragging = false;
    b.addEventListener("pointerdown", (event) => {
      if (busy || (event.button != null && event.button !== 0)) return;
      event.preventDefault(); event.stopPropagation(); dragging = true; b.setPointerCapture(event.pointerId);
    });
    b.addEventListener("pointermove", (event) => { if (dragging) b.style.top = `${point(event, frame).y * 100}%`; });
    b.addEventListener("pointerup", (event) => { if (dragging) { dragging = false; update(snap(point(event, frame).y)); } });
    b.addEventListener("pointercancel", () => { dragging = false; b.style.top = `${value * 100}%`; });
    b.addEventListener("keydown", (event) => {
      const next = { ArrowUp: value - .01, ArrowDown: value + .01, Home: 0, End: 1 }[event.key];
      if (next !== undefined && !busy) { event.preventDefault(); update(snap(Math.max(0, Math.min(1, next)))); }
    }); frame.append(b);
  }
  function draw(frame, index, free) {
    let start = null, drag = null;
    const reset = () => { start = null; drag?.remove(); drag = null; };
    frame.className += " sw-zeichnen";
    frame.addEventListener("pointerdown", (event) => {
      if (busy || (event.button != null && event.button !== 0) || !["IMG", "DIV"].includes(event.target.tagName)) return;
      event.preventDefault(); start = point(event, frame); zieht = true; frame.setPointerCapture(event.pointerId);
    });
    frame.addEventListener("pointermove", (event) => {
      if (!start) return; drag?.remove();
      const k = kastenAusZug(start, point(event, frame), index);
      if (k) drag = rectangle(frame, k, free ? "sw-frei" : "sw-kasten");
    });
    frame.addEventListener("pointercancel", () => { zieht = false; reset(); });
    frame.addEventListener("pointerup", (event) => {
      zieht = false;
      if (!start || busy) return;
      const k = kastenAusZug(start, point(event, frame), index); reset();
      if (!k) return;
      // a released spot only inside the header of this page (the line the user sets in step 1)
      const top = kopfOben(index);
      if (free && !(top > 0 && k.y1 - .000001 < top)) {
        messages(["Ziehe die freie Stelle ganz innerhalb des schwarzen Kopfs."]); return;
      }
      if (!free && ohne) k.nur_hier = true;  // "Ohne Vorlage": a box of this report only, no label needed
      if (!free && !ohne) fragenStellen(k);  // the card with the box questions opens beside the page
      (free ? e.freigaben : e.kaesten).push(k); invalidate(); render();
      if (!free && !ohne) beschriftungHolen(k);
    });
  }
  // A released spot (step 1) gets its row; a box (steps 2 and 5) its question card while questions are open, else
  // its one-line row.
  function editor(k, index, free, wo = content) {
    if (!free) {
      if (kastenOffen(k)) kastenKarte(k, index, wo); else kastenZeileZeigen(k, index, wo);
      return;
    }
    const row = el("div", undefined, "sw-kasten-zeile"), label = el("label", `Kasten ${index + 1}: gilt für `);
    const select = el("select");
    [["erste", "Seite 1"], ["folge", "ab Seite 2"], ["letzte", "letzte Seite"], ["alle", "jede Seite"]].forEach(([value, text]) => {
      const option = el("option", text); option.value = value; option.selected = k.seiten === value; select.append(option);
    });
    select.addEventListener("change", () => { if (!busy) { k.seiten = select.value; invalidate(); render(); } });
    label.append(select); row.append(label);
    row.append(button("Kasten entfernen", () => { e.freigaben.splice(index, 1); invalidate(); render(); }));
    wo.append(row);
  }
  // <kasten-karte> Box questions (spec Z3, module kasten_fragen.js): at most two questions right after drawing.
  function fragenStellen(k) { kastenFragen.set(k, { antworten: {}, verlauf: [], tippen: false }); }
  function kastenKontext(k) {
    // the lab's name only once it is named (step 4) or comes from the template; before: "von diesem Labor"
    const labor = (reached >= 4 || data.quelle === "schwaerz") && typeof e.labor === "string" && e.labor.trim()
      ? e.labor.trim() : null;
    return { seite: seiteVon(k), muster: !!data.muster, ohneVorlage: ohne, labor, beschriftung: k.beschriftung };
  }
  function zumKasten(k) {
    const i = e.kaesten.indexOf(k);
    if (i >= 0) $(`sw-kasten-${i + 1}`)?.scrollIntoView?.({ block: "center" });
  }
  const FRAGE_WARUM = {
    wofuer: "Warum: Ein Kasten „für jeden Bericht“ kommt in die Vorlage und wird in jedem künftigen Bericht dieses "
      + "Labors schwarz. Was nur in diesem Bericht steht, gehört nicht in die Vorlage: „Nur hier“ gilt nur für dieses PDF.",
    folgeseiten: "Warum: Berichte sind verschieden lang. Die App merkt sich keine Seitenzahl, sondern ob der Kasten nur "
      + "auf Seite 1 oder auf jeder Seite gilt.",
    jede_folgeseite: "Warum: Steht an dieser Stelle auf manchen Folgeseiten ein Messwert, schwärzt ein fester Kasten ihn "
      + "weg. Mit einer Erkennung schwärzt die App nur die Seiten, auf denen dieser Text steht.",
  };
  // One answer: the next question, or the box is done (its pages / "only here" from kastenAus). "antippen" waits for
  // a tapped line on the page (tap mode); the box stays open until then.
  function kastenAntworten(k, frage, id) {
    const s = kastenFragen.get(k);
    if (!s || !KF()) return;
    s.antworten[frage.id] = id; s.verlauf.push(frage.id);
    const kontext = kastenKontext(k);
    if (KF().naechsteFrage(kontext, s.antworten) === null) {
      const neu = KF().kastenAus(k, kontext, s.antworten);
      if (neu) {
        ["nur_hier", "optional", "anker_punkt", "warteAufAntippen"].forEach((x) => delete k[x]);
        Object.assign(k, neu); delete k.warteAufAntippen;
        if (s.antworten.jede_folgeseite === "antippen" && kontext.seite !== 0) s.tippen = true;
        else kastenFragen.delete(k);
      }
    }
    invalidate(); render(); zumKasten(k);
  }
  function kastenZurueck(k) {
    const s = kastenFragen.get(k);
    if (!s) return;
    if (s.tippen) s.tippen = false;
    const letzte = s.verlauf.pop();
    if (letzte) delete s.antworten[letzte];
    invalidate(); render(); zumKasten(k);
  }
  function kastenEntfernen(k) {
    const i = e.kaesten.indexOf(k);
    kastenFragen.delete(k);
    if (i >= 0) e.kaesten.splice(i, 1);
    invalidate(); render();
  }
  // Question card beside the page: only the current question, its Warum before the answers, "Zurück", "Entfernen".
  // Guide of one box, like the flow rail: ✓ answered (with the answer), ● now, ○ still to come, then "Fertig".
  // Steps: "Wofür gilt er?" (not for a sample report), "Auf welchen Seiten?", "Erkennung antippen" when chosen.
  function kastenSchritte(k, s) {
    const kontext = kastenKontext(k), liste = el("ol", undefined, "sw-kasten-schritte");
    liste.setAttribute("aria-label", "Fragen zu diesem Kasten");
    const antwortText = (frage, id) => (frage && frage.antworten.find((a) => a.id === id)?.text) || "";
    const schritte = [];
    if (!kontext.muster) {
      const f1 = KF() ? KF().ersteFrage(kontext) : null;
      schritte.push({ titel: "Wofür gilt er?", antwort: antwortText(f1, s.antworten.wofuer) });
    }
    const nurHier = s.antworten.wofuer === "nur_hier";
    if (!nurHier) {
      const f2 = KF() ? KF().naechsteFrage(kontext, kontext.muster ? {} : { wofuer: s.antworten.wofuer || "vorlage" }) : null;
      const id = kontext.seite === 0 ? s.antworten.folgeseiten : s.antworten.jede_folgeseite;
      schritte.push({ titel: "Auf welchen Seiten?", antwort: f2 ? antwortText(f2, id) : "" });
      if (s.tippen || s.antworten.jede_folgeseite === "antippen") schritte.push({ titel: "Erkennung antippen", antwort: "" });
    }
    schritte.push({ titel: "Fertig", antwort: "" });
    const aktuell = s.tippen ? schritte.length - 2 : Math.min(s.verlauf.length, schritte.length - 1);
    schritte.forEach((st, i) => {
      const zustand = i < aktuell ? "erledigt" : i === aktuell ? "aktiv" : "offen";
      const li = el("li", undefined, `sw-kasten-schritt sw-kasten-schritt--${zustand}`);
      if (zustand === "aktiv") li.setAttribute("aria-current", "step");
      li.append(el("span", zustand === "erledigt" ? "✓" : zustand === "aktiv" ? "●" : "○", "sw-kasten-schritt__marke"),
        el("span", st.titel + (zustand === "erledigt" && st.antwort ? `: ${st.antwort}` : "")));
      liste.append(li);
    });
    return liste;
  }
  function kastenKarte(k, index, wo) {
    const s = kastenFragen.get(k), karte = el("section", undefined, "wz-karte sw-kasten-karte");
    karte.id = `sw-kasten-${index + 1}`;
    karte.append(el("h3", `Kasten ${index + 1}`));
    karte.append(kastenSchritte(k, s));
    const frage = KF() && k.beschriftung !== undefined && !s.tippen ? KF().naechsteFrage(kastenKontext(k), s.antworten) : null;
    if (!KF()) {
      const w = el("p", "Die Fragen zum Kasten konnten nicht geladen werden. Lade die Seite neu.", "sw-warnung");
      w.setAttribute("role", "alert"); karte.append(w);
    } else if (k.beschriftung === undefined) {
      karte.append(el("p", "Die App sucht neben dem Kasten nach festem Text …", "klein"));
      if (!holtBeschriftung.has(k)) beschriftungHolen(k);  // no request on its way: ask now, never wait forever
    } else if (s.tippen) {
      karte.append(el("p", `Tippe auf Seite ${seiteVon(k) + 1} die Zeile an, an der die App diese Seiten in anderen `
        + "Berichten erkennt.", "kasten-frage-text"),
      el("p", "Warum: Nur Seiten mit genau diesem Text werden an dieser Stelle schwarz. Darum geht nur fester Text "
        + "ohne Ziffern, nie Name oder Geburtsdatum.", "klein"),
      el("p", "Was passiert: Die App prüft die Zeile sofort. Danach zeigt dir Schritt 2, auf welchen Seiten dieses "
        + "Berichts der Kasten greift.", "klein"));
    } else if (frage) {
      karte.append(el("p", frage.text, "kasten-frage-text"));
      if (frage.hinweis) karte.append(el("p", frage.hinweis, "klein"));
      if (FRAGE_WARUM[frage.id]) karte.append(el("p", FRAGE_WARUM[frage.id], "klein"));
      frage.antworten.forEach((a) => karte.append(button(a.text, () => kastenAntworten(k, frage, a.id), "kasten-antwort")));
    }
    if (s.verlauf.length || s.tippen) karte.append(button("Zurück", () => kastenZurueck(k), "zweitrangig"));
    karte.append(button("Entfernen", () => kastenEntfernen(k), "zweitrangig"));
    wo.append(karte);
  }
  // One row per box once answered: "Kasten 2 · jeder Bericht · nur wo „…“ steht", with widen / change / remove.
  // In step 5 "Ändern" asks the questions again in step 2, beside the page (and comes back to the result).
  function kastenZeileZeigen(k, index, wo) {
    // lane colour like the rail and the tag on the page: orange = template, turquoise = this report only
    const zeile = el("div", undefined, `sw-kasten-zeile sw-kasten-zeile--${ohne || k.nur_hier ? "bericht" : "vorlage"}`);
    const text = KF() ? KF().kastenZeile(k) : k.nur_hier ? "nur hier" : "jeder Bericht";
    zeile.append(el("span", `Kasten ${index + 1} · ${text}`, "sw-beschriftung"));
    // done in words: the questions are answered, and what the box now does
    const was = ohne || k.nur_hier ? "Gilt nur in diesem Bericht."
      : k.optional && k.beschriftung ? `Gilt in jedem Bericht, auf Seiten mit „${k.beschriftung}“.`
        : "Gilt in jedem Bericht dieses Labors.";
    zeile.append(el("p", `✓ Fertig. ${was}`, "sw-kasten-fertig"));
    const rand = button("bis zum rechten Rand verlängern", () => { k.x1 = bisZumRand(k).x1; invalidate(); render(); });
    rand.disabled = k.x1 >= RECHTER_RAND;
    zeile.append(rand);
    if (!ohne) {
      // says what it leads to: a box "nur hier" can go into the template, a template box can be asked anew
      zeile.append(button(k.nur_hier ? "In die Vorlage übernehmen …" : "Wofür gilt er? Neu beantworten", async () => {
        // a box created from a hit ("nur hier", no questions) has no label yet: fetch it, so "Für jeden Bericht"
        // can offer "Nur wo „…“ steht" like for a drawn box
        if (k.beschriftung === undefined) await beschriftungHolen(k);
        fragenStellen(k);
        if (step === 5) { ziel = { seite: seiteVon(k), zurueck: 5, aendern: true }; await go(2); }
        else { invalidate(); render(); }
        zumKasten(k);
      }));
    }
    zeile.append(button("Entfernen", () => kastenEntfernen(k)));
    wo.append(zeile);
  }
  // Tap mode "Anderen Text als Erkennung antippen": the tapped line start becomes the box's label (server check:
  // anker_ok, no digit; a refusal keeps the tap mode and shows the reason).
  async function ankerTippen(k, seite, b) {
    const punkt = { seite, x: (b.x0 + b.x1) / 2, y: (b.y0 + b.y1) / 2 };
    const { beschriftung: _alt, ...lage } = k;
    const antwort = await request("/schwaerz-assistent/beschriftung",
      { kasten: { ...lage, seiten: "folge", optional: true, anker_punkt: punkt } });
    if (!antwort || typeof antwort.beschriftung !== "string" || !antwort.beschriftung) {
      messages(["Diesen Text kann die App nicht als Erkennung nehmen. Tippe eine andere Zeile an."]); return;
    }
    Object.assign(k, { seiten: "folge", optional: true, anker_punkt: punkt, beschriftung: antwort.beschriftung });
    if ("anker" in k) k.anker = antwort.beschriftung;  // a loaded label is replaced by the tapped one
    kastenFragen.delete(k); messages(); invalidate(); render(); zumKasten(k);
  }
  // </kasten-karte>
  // <flaechen> Black areas per page from the server's redaction rule (route /schwaerz-assistent/flaechen, the same
  // rule as the mask): step 2 draws them, step 3 checks taps against them. The browser never computes the rule.
  let flaechen = null, flaechenKey = null, flaechenLauf = null, flaechenFehler = null, zieht = false;
  let neuZeichnenGeplant = false;
  // Everything of the layout the areas depend on (the label is the server's own answer, released spots only cut).
  const flaechenSchluessel = () => JSON.stringify({ kopf: e.kopf_seiten, fuss: e.fuss_seiten,
    kaesten: e.kaesten.map(({ beschriftung, ...k }) => k) });
  const flaechenAktuell = () => !!flaechen && flaechenKey === flaechenSchluessel();
  // Header / footer line of a page as the user sets it in step 1 (the lines, not the redaction rule).
  const kopfOben = (i) => (Number.isFinite(e.kopf_seiten?.[i]) ? e.kopf_seiten[i] : 0);
  const fussUnten = (i) => (Number.isFinite(e.fuss_seiten?.[i]) ? e.fuss_seiten[i] : 1);
  // Page a box was drawn on (its settings stand beside that page).
  const seiteVon = (k) => (Number.isInteger(k && k.seite) && k.seite >= 0 && k.seite < data.seiten.length ? k.seite : 0);
  // Quiet request (no busy overlay, no animation). Old areas stay visible until the answer is there; an answer for
  // an older layout is dropped (the newer layout has its own request).
  function flaechenLaden() {
    const key = flaechenSchluessel();
    if (flaechenAktuell() || flaechenFehler?.key === key) return Promise.resolve();
    if (flaechenLauf?.key === key) return flaechenLauf.promise;
    const promise = (async () => {
      let antwort = null, fehler = null;
      try {
        const r = await fetch(api + "/schwaerz-assistent/flaechen", { method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ einteilung: ohne ? einzelEinteilung(e) : e }) });
        const json = await r.json();
        if (r.ok) antwort = json; else fehler = json && json.fehler;
      } catch { /* no answer: handled as an error below */ }
      if (flaechenLauf?.key === key) flaechenLauf = null;
      if (key !== flaechenSchluessel()) return;
      const seiten = antwort && antwort.seiten;
      if (Array.isArray(seiten) && seiten.length === data.seiten.length && seiten.every(Array.isArray)) {
        flaechen = seiten; flaechenKey = key; flaechenFehler = null;
      } else {
        flaechenFehler = { key, items: Array.isArray(fehler) && fehler.length ? fehler
          : ["Die schwarzen Flächen konnten nicht geladen werden. Tippe „Schwarze Flächen neu laden“."] };
      }
      neuZeichnen();
    })();
    flaechenLauf = { key, promise };
    return promise;
  }
  function flaechenAnstossen() { if (e && data) flaechenLaden(); }
  // Show the new areas: steps 2 and 3 draw again (not during a running action or a drag), other steps only update
  // the buttons (step 3 done and saving depend on "under black").
  function neuZeichnen() {
    if (busy || zieht) {
      if (!neuZeichnenGeplant) {
        neuZeichnenGeplant = true;
        setTimeout(() => { neuZeichnenGeplant = false; neuZeichnen(); }, 50);
      }
      return;
    }
    if (step !== 2 && step !== 3) { navigation(); return; }
    const y = window.scrollY; render();
    if (Number.isFinite(y)) window.scrollTo?.(0, y);
  }
  // Row of one page: the page on the left, what belongs to it in the column on the right (stacked below 900 px).
  function seitenZeile(i) {
    const zeile = el("section", undefined, "seiten-zeile"), seite = el("div", undefined, "seiten-zeile__seite");
    const spalte = el("div", undefined, "seiten-zeile__spalte");
    zeile.id = `sw-zeile-${i + 1}`; seite.append(el("h3", `Seite ${i + 1}`));
    zeile.append(seite, spalte); content.append(zeile);
    return { seite, spalte };
  }
  function flaechenWarnung() {
    if (!flaechenFehler || flaechenFehler.key !== flaechenSchluessel()) return;
    const box = el("div", undefined, "sw-warnung");
    box.setAttribute("role", "alert");
    flaechenFehler.items.forEach((item) => box.append(el("p", uiText(item.text || item.meldung || item))));
    box.append(button("Schwarze Flächen neu laden", async () => { flaechenFehler = null; await flaechenLaden(); render(); }));
    content.append(box);
  }
  // </flaechen>
  // Step 1: a line drawn on page i; later pages not drawn by hand take it over (spec Z2).
  function linieZiehen(art, i, wert) {
    const key = `${art}_seiten`;
    e[key] = linieSetzen(e[key], [...gezogen[art]], i, wert); gezogen[art].add(i);
    invalidate(); render();
  }
  // What the lines of page i mean, in words (beside the page).
  function linienText(i) {
    const prozent = (v) => `${Math.round(v * 100)} %`, k = kopfOben(i), f = fussUnten(i);
    const herkunft = (art) => (gezogen[art].has(i) ? "selbst gezogen" : "vorbelegt");
    return [`Kopf: ${k > 0 ? `oben bis ${prozent(k)} schwarz` : "keiner"} (${herkunft("kopf")})`,
      `Fuß: ${f < 1 ? `ab ${prozent(f)} schwarz` : "keiner"} (${herkunft("fuss")})`];
  }
  function stepOne() {
    heading("Zieh auf jeder Seite die Kopf- und die Fußlinie. An der Blattkante bleibt nichts schwarz.");
    content.append(el("p", ohne ? "Warum: Im Kopf und Fuß stehen oft Name, Geburtsdatum und Nummern. Was passiert: "
      + "Alles über der Kopflinie und unter der Fußlinie wird schwarz, nur in diesem Bericht. Ziehst du auf einer Seite, "
      + "übernehmen die folgenden Seiten die Linie, bis du dort selbst ziehst."
      : "Warum: Im Kopf und Fuß stehen oft Name, Geburtsdatum und Nummern. Was passiert: Alles über der Kopflinie und "
      + "unter der Fußlinie wird schwarz. Ziehst du auf einer Seite, übernehmen die folgenden Seiten die Linie, bis du "
      + "dort selbst ziehst. Seiten mit gleicher Linie erkennt die App in künftigen Berichten wieder.", "klein"));
    content.append(button(freeMode ? "Linien einstellen" : "Stelle im Kopf freigeben", () => { freeMode = !freeMode; render(); }));
    if (freeMode) {
      content.append(el("p", "Ziehe einen Kasten in der schwarzen Fläche im Kopf. Was passiert: Diese Stelle bleibt "
        + (ohne ? "in diesem Bericht" : "bei jedem Bericht dieses Labors") + " frei und ist für Claude lesbar. Der grüne "
        + "Rand zeigt sie. Warum: Manchmal steht im Kopf etwas, das Claude braucht, z. B. das Probendatum. Zieh sie nie "
        + "über Name, Geburtsdatum oder Nummern."));
    }
    data.seiten.forEach((_, i) => {
      const { seite, spalte } = seitenZeile(i);
      const frame = page(i, seite, "linien", freeMode);
      if (freeMode) draw(frame, i, true);
      else {
        line(frame, kopfOben(i), "▲ Kopf – darüber schwarz", (v) => linieZiehen("kopf", i, v),
          `Kopflinie Seite ${i + 1} – darüber schwarz`);
        line(frame, fussUnten(i), "▼ Fuß – darunter schwarz", (v) => linieZiehen("fuss", i, v),
          `Fußlinie Seite ${i + 1} – darunter schwarz`);
      }
      linienText(i).forEach((t) => spalte.append(el("p", t, "klein")));
      if (!(kopfOben(i) < fussUnten(i))) {
        const w = el("p", `Seite ${i + 1}: Die Kopflinie liegt unter der Fußlinie. Zieh die Kopflinie nach oben oder `
          + "die Fußlinie nach unten.", "sw-warnung");
        w.setAttribute("role", "alert"); spalte.append(w);
      }
      // released spots beside the page they were drawn on
      e.freigaben.forEach((k, n) => { if (seiteVon(k) === i) editor(k, n, true, spalte); });
    });
  }
  // Return path from step 2 to where the user came from (step 3 field or step 5 result).
  async function zurueckVomZiel() {
    const z = ziel;
    if (!z) return;
    if (z.zurueck === 3 && fields.includes(z.feld)) { fieldIndex = fields.indexOf(z.feld); fieldPage = z.seite || 0; }
    await go(z.zurueck);
  }
  // Name and birth date of the customer found in the read text (server: kundenabgleich.treffer). A hit counts as
  // covered when its middle lies inside a box of this page or under the server's black areas; areas not current yet
  // count as not covered (fail closed).
  function trefferGedeckt(t) {
    const [x0, y0, x1, y1] = t.bbox, p = { seite: t.seite, x: (x0 + x1) / 2, y: (y0 + y1) / 2 };
    if (e.kaesten.some((k) => seiteVon(k) === t.seite && p.x >= k.x0 && p.x <= k.x1 && p.y >= k.y0 && p.y <= k.y1)) return true;
    return covered(p, t.seite);
  }
  function offeneTreffer() {
    return (Array.isArray(data.treffer) ? data.treffer : []).filter((t) => t && Array.isArray(t.bbox)
      && Number.isInteger(t.seite) && !trefferGedeckt(t));
  }
  // One box "nur hier" exactly over each hit (no questions: a name in running text stands elsewhere in every report,
  // as a template box it would cover values next time). It is an ordinary box afterwards: "Ändern" or ✕.
  function trefferSchwaerzen(liste) {
    liste.forEach((t) => {
      const k = kastenAusBox(t.bbox, t.seite, false);
      const fertig = k && KF() ? KF().kastenAus(k, kastenKontext(k), { wofuer: "nur_hier" }) : null;
      if (!fertig) return;
      ["nur_hier", "optional", "anker_punkt", "warteAufAntippen"].forEach((x) => delete k[x]);
      Object.assign(k, fertig);
      e.kaesten.push(k);
    });
    invalidate(); render();
  }
  function trefferBeiSeite(frame, spalte, liste) {
    liste.forEach((t) => {
      const [x0, y0, x1, y1] = t.bbox;
      const r = rectangle(frame, { x0, y0, x1, y1 }, "sw-ziel sw-fund");
      r.setAttribute("aria-label", `${t.art} noch lesbar`);
      r.append(el("span", t.art));
    });
    if (!liste.length) return;
    const box = el("div", undefined, "sw-fund-liste");
    box.append(el("p", liste.length === 1 ? "Noch lesbar auf dieser Seite: 1 Stelle"
      : `Noch lesbar auf dieser Seite: ${liste.length} Stellen`, "sw-ziel-text"));
    liste.forEach((t) => {
      const zeile = el("div", undefined, "sw-aktionen");
      zeile.append(el("span", t.art), button("Kasten hier anlegen", () => trefferSchwaerzen([t])));
      box.append(zeile);
    });
    if (liste.length > 1) box.append(button(`Alle ${liste.length} schwärzen`, () => trefferSchwaerzen(liste)));
    box.append(el("p", "Was passiert: Ein Kasten genau über der Zeile, nur in diesem Bericht. Er ist danach ein ganz "
      + "normaler Kasten: „Entfernen“ macht die Stelle wieder lesbar.", "klein"));
    if (!ohne) box.append(el("p", "Soll die Stelle in jedem Bericht schwarz sein? Beim Kasten auf „In die Vorlage übernehmen …“: Die App "
      + "fragt dann wie bei einem gezogenen Kasten, wofür er gilt. Warum erst „nur hier“: Ein Name im Fließtext steht in "
      + "jedem Bericht woanders, als Vorlage würde der Kasten sonst Messwerte verdecken.", "klein"));
    spalte.append(box);
  }
  function stepTwo() {
    const extra = [];
    if (ziel && ziel.aendern) {
      // "Ändern" in the result: the questions stand beside the page the box was drawn on
      extra.push(el("p", `Beantworte die Fragen zum Kasten neben Seite ${(ziel.seite || 0) + 1}. Danach rechnet die App `
        + "das Ergebnis neu.", "sw-ziel-text"));
      extra.push(button("Zurück zum Ergebnis", () => zurueckVomZiel()));
    } else if (ziel) {
      extra.push(el("p", Number.isInteger(ziel.seite) ? `Seite ${ziel.seite + 1}: Hier fehlt Schwarz.`
        + (Array.isArray(ziel.bbox) ? " Die rot gestrichelte Stelle zeigt, wo." : " Zieh einen Kasten über die Stelle.")
        : "Hier fehlt Schwarz. Zieh einen Kasten über die Stelle, an der es noch lesbar ist.", "sw-ziel-text"));
      const k = !ziel.angelegt && Array.isArray(ziel.bbox) ? kastenAusBox(ziel.bbox, ziel.seite, false) : null;
      if (k) {
        extra.push(el("p", ohne ? "Was passiert: „Kasten genau hier anlegen“ legt einen Kasten auf die Stelle, nur in "
          + "diesem Bericht. Warum: Claude liest alles, was nicht schwarz ist."
          : "Was passiert: „Kasten genau hier anlegen“ legt einen Kasten auf die Stelle. Er gilt für "
          + "jeden künftigen Bericht dieses Labors. Warum: Die Vorlage entscheidet bei jedem Bericht, was Claude lesen kann.", "klein"));
        extra.push(button("Kasten genau hier anlegen", async () => {
          if (ohne) k.nur_hier = true;
          e.kaesten.push(k); ziel = { ...ziel, angelegt: true }; invalidate();
          if (!ohne) await beschriftungHolen(k);
          render();
        }));
      }
      extra.push(button(ziel.zurueck === 5 ? "Zurück zum Ergebnis" : `Zurück zu Schritt 3 – ${names[ziel.feld] || "Daten antippen"}`,
        () => zurueckVomZiel()));
    }
    heading("Ziehe Kästen um alles, was schwarz werden muss.", extra, !!ziel);
    content.append(el("p", ohne ? "Die Kästen gelten nur für diesen Bericht, genau an der Stelle, an der du sie ziehst. "
      + "Falsch gezogen? Tippe auf das ✕ am Kasten."
      : "Warum: Was nur in diesem Bericht steht, gehört nicht in die Vorlage. Was passiert: Nach jedem Kasten fragt "
      + "die App neben der Seite, wofür er gilt und auf welchen Seiten. Ein Kasten „nur hier“ trägt im Bild das Wort "
      + "„nur hier“. Falsch gezogen? Tippe auf das ✕ am Kasten.", "klein"));
    content.append(el("p", "„bis zum rechten Rand verlängern“: Warum: Ein Kasten ist so breit, wie du ihn ziehst; ein "
      + "längerer Name im nächsten Bericht ragt sonst heraus. Was passiert: Der Kasten reicht bis an den rechten "
      + "Blattrand. Nimm das nur, wenn rechts daneben nichts steht, das Claude braucht.", "klein"));
    flaechenAnstossen(); flaechenWarnung();
    const aktuell = flaechenAktuell();
    const offen = offeneTreffer();
    if (Array.isArray(data.treffer) && data.treffer.length) {
      content.append(el("p", offen.length
        ? `Name oder Geburtsdatum stehen noch an ${offen.length === 1 ? "1 Stelle" : `${offen.length} Stellen`} lesbar `
          + "(rot gestrichelt). Neben jeder Seite legst du dort mit einem Tipp Kästen an."
        : "Name und Geburtsdatum: Überall, wo die App sie im Text findet, sind sie unter Schwarz ✓", "sw-fund-text"));
      content.append(el("p", "Was die App findet: Vor- und Nachname, auch mit kleinem Tippfehler, und das Geburtsdatum "
        + "dieses Kunden. Adressen, Ärzte, Nummern und über einen Zeilenumbruch getrennte Namen findet sie nicht sicher. "
        + "Die siehst du selbst: Die Kästen sind durchsichtig, damit du darunter noch lesen kannst.", "klein"));
    }
    data.seiten.forEach((_, i) => {
      const { seite, spalte } = seitenZeile(i);
      const frame = page(i, seite, "flaechen", true); frame.id = `sw-seite-${i + 1}`;
      trefferBeiSeite(frame, spalte, offen.filter((t) => t.seite === i));
      erkennungZeigen(frame, i);
      if (ziel && ziel.seite === i && Array.isArray(ziel.bbox)) {
        const [x0, y0, x1, y1] = ziel.bbox;
        rectangle(frame, { x0, y0, x1, y1 }, "sw-ziel").setAttribute("aria-label", "Hier fehlt Schwarz");
      }
      // tap mode of a box on this page: fixed lines without a digit can be tapped as its label
      const tippend = e.kaesten.find((k) => kastenFragen.get(k)?.tippen && seiteVon(k) === i);
      if (tippend) {
        (data.seiten[i].boxen || []).filter((b) => b && typeof b.text === "string" && /\p{L}/u.test(b.text)
            && !/\d/.test(b.text) && [b.x0, b.y0, b.x1, b.y1].every(Number.isFinite)).forEach((b) => {
          const hit = button(b.text, () => ankerTippen(tippend, i, b), "sw-text");
          hit.setAttribute("aria-label", `„${b.text}“ als Erkennung für Kasten ${e.kaesten.indexOf(tippend) + 1} nehmen`);
          Object.assign(hit.style, { left: `${b.x0 * 100}%`, top: `${b.y0 * 100}%`, width: `${(b.x1 - b.x0) * 100}%` });
          frame.append(hit);
        });
      }
      draw(frame, i, false);
      // the box row beside the page it was drawn on; other pages it applies to (server areas) only link there
      e.kaesten.forEach((k, n) => { if (seiteVon(k) === i) editor(k, n, false, spalte); });
      if (!aktuell) return;
      [...new Set(flaechen[i].filter((f) => f && f.art === "kasten" && Number.isInteger(f.kasten)).map((f) => f.kasten))]
        .sort((a, b) => a - b).forEach((n) => {
          const k = e.kaesten[n];
          if (!k || seiteVon(k) === i) return;
          const a = el("a", `Kasten ${n + 1} (gezogen auf Seite ${seiteVon(k) + 1})`, "seiten-zeile__verweis");
          a.href = `#sw-zeile-${seiteVon(k) + 1}`; spalte.append(a);
        });
    });
  }
  // Under black on this page: inside a black box of the server's areas, or inside header/footer and not inside a
  // released spot (any released spot counts, never too much "under black"). Areas not current yet: not covered
  // (fail closed) and loading starts.
  function covered(p, index) {
    if (!flaechenAktuell()) { flaechenAnstossen(); return false; }
    const liste = flaechen[index];
    if (!Array.isArray(liste)) return false;
    if (punktInFlaechen(p, liste.filter((f) => f && f.art === "kasten"))) return true;
    return punktInFlaechen(p, liste.filter((f) => f && f.art !== "kasten")) &&
      !e.freigaben.some((k) => p.x >= k.x0 && p.x <= k.x1 && p.y >= k.y0 && p.y <= k.y1);
  }
  // The line a box recognises pages by ("Nur wo „…“ steht"): on the box's page the line starting with that text, the
  // nearest to the box. null if it is not on that page.
  function erkennungsZeile(k) {
    const text = typeof k.beschriftung === "string" ? k.beschriftung.trim() : "";
    const seite = seiteVon(k);
    if (!text || !Number.isInteger(seite)) return null;
    const passt = (data.seiten[seite]?.boxen || []).filter((b) => b && typeof b.text === "string"
      && b.text.trim().startsWith(text) && [b.x0, b.y0, b.x1, b.y1].every(Number.isFinite));
    const abstand = (b) => Math.abs((b.y0 + b.y1) / 2 - (k.y0 + k.y1) / 2);
    return passt.sort((a, b) => abstand(a) - abstand(b))[0] || null;
  }
  // Mark it on the page while the box's questions are open, and for a template box "nur wo … steht".
  function erkennungZeigen(frame, index) {
    e.kaesten.forEach((k, n) => {
      if (seiteVon(k) !== index || !k.beschriftung) return;
      if (!(kastenOffen(k) || (!k.nur_hier && k.optional))) return;
      const b = erkennungsZeile(k);
      if (!b) return;
      const r = rectangle(frame, { x0: b.x0, y0: b.y0, x1: b.x1, y1: b.y1 }, "sw-erkennung");
      r.setAttribute("aria-label", `Erkennung für Kasten ${n + 1}: „${k.beschriftung}“`);
      r.append(el("span", `Erkennung Kasten ${n + 1}`));
    });
  }
  // Text the app reads at a field's point (the line under it), for showing a suggestion in words; "" if none.
  function feldText(p) {
    if (!p || typeof p !== "object" || !Number.isInteger(p.seite)) return "";
    const b = (data.seiten[p.seite]?.boxen || []).find((x) => x && typeof x.text === "string"
      && p.x >= x.x0 && p.x <= x.x1 && p.y >= x.y0 && p.y <= x.y1);
    return b ? b.text.trim() : "";
  }
  // State of a field in words, for the progress row of step 3.
  function feldZustand(f) {
    const p = e.felder[f];
    if (p === false) return ohne ? "steht nicht im Bericht" : f === "name" ? "Labor druckt keinen" : "Labor druckt keins";
    if (f === "befunddatum" && p === null) return "steht nicht im Bericht";
    if (!p) return f === "befunddatum" ? "freiwillig" : "offen";
    if (!gepruefteFelder.has(f)) {  // filled in by the app, not by the user: show what it read
      const t = feldText(p);
      return t ? `„${t}“ – bitte bestätigen` : "Vorschlag – bitte bestätigen";
    }
    if (["name", "geburtsdatum"].includes(f)) return covered(p, p.seite) ? "unter Schwarz ✓" : "⚠ noch lesbar";
    return "angetippt ✓";
  }
  // Remember a checked field (and what was confirmed while tapping it), then go on.
  function uebernehmen(name, p, geklaert) {
    e.felder[name] = p;
    const geprueft = geprueftMit(geprueftOhneFeld(e.felder_geprueft, name), geklaert);
    if (geprueft.length) e.felder_geprueft = geprueft; else delete e.felder_geprueft;
    gepruefteFelder.add(name); invalidate();
  }
  function feldWeg(name, wert) {
    e.felder[name] = wert;
    const geprueft = geprueftOhneFeld(e.felder_geprueft, name);
    if (geprueft.length) e.felder_geprueft = geprueft; else delete e.felder_geprueft;
    gepruefteFelder.delete(name); invalidate();
  }
  function okZeilen(name, geklaert) {
    const unter = "Liegt unter Schwarz.";
    if (name === "name") {
      return [geklaert.includes("name_schreibweise") ? `Anders geschrieben als bei ${kunde} – du hast bestätigt: dieselbe Person.`
        : `Passt zu ${kunde}.`, unter];
    }
    if (name === "geburtsdatum") {
      return [geklaert.includes("geburtsdatum_abweichung") ? "Weicht ab – du hast bestätigt: Das Labor hat sich vertippt."
        : `Passt zu ${kunde}.`, unter];
    }
    return name === "probendatum" ? ["Ist ein Datum und nicht das Geburtsdatum."] : ["Ist ein Datum."];
  }
  // One window per tap with every check of the server (Was passiert / Warum, named buttons). Resolves with the
  // chosen action, "weiter" (all fine) or null (other field). Only closable by a choice while something is open.
  function pruefFenster(name, antwort, offen, notiz, geklaert) {
    return new Promise((resolve) => {
      const d = el("dialog", undefined, "sw-dialog"), h = el("h2", `Gelesen – ${names[name]}: ${antwort.text ?? ""}`);
      h.id = "sw-dialog-titel"; d.setAttribute("aria-labelledby", h.id); d.append(h);
      if (notiz) d.append(el("p", notiz, "sw-notiz"));
      const close = (value) => { d.close(); d.remove(); resolve(value); };
      const knopf = (value, text, cls) => {
        const b = el("button", text, cls); b.type = "button"; b.addEventListener("click", () => close(value)); return b;
      };
      if (!offen.length) {
        okZeilen(name, geklaert).forEach((t) => d.append(el("p", "✓ " + t, "sw-ok")));
        d.append(el("p", "Bitte prüfe, ob die App das richtige Feld gelesen hat."));
        d.append(knopf("weiter", "Stimmt – weiter"), knopf(null, "Anderes Feld antippen", "zweitrangig"));
      }
      offen.forEach((p) => {
        const box = el("section", undefined, `sw-pruefung sw-pruefung-${p.stufe === "stopp" ? "stopp" : "entscheiden"}`);
        box.append(el("p", p.stufe === "stopp" ? "Stopp" : "Bitte entscheiden", "sw-etikett"), el("h3", p.titel || ""));
        if (p.im_bericht) box.append(el("p", `Im Bericht: ${p.im_bericht}`));
        if (p.beim_kunden) box.append(el("p", `Beim Kunden ${kunde}: ${p.beim_kunden}`));
        if (p.was_passiert) box.append(el("p", "Was passiert: " + p.was_passiert));
        if (p.warum) box.append(el("p", "Warum: " + p.warum));
        if ((p.aktionen || []).some((a) => a.art === "kasten_bis_rand")) {
          box.append(el("p", "„Kasten bis zum rechten Rand“: Nimm das, wenn rechts daneben nichts steht, das Claude "
            + "braucht. Ein längerer Name im nächsten Bericht ragt sonst heraus.", "klein"));
        }
        const reihe = el("div", undefined, "sw-aktionen");
        (p.aktionen || []).forEach((a, i) => reihe.append(knopf(a, a.text, i === 0 ? "" : "zweitrangig")));
        if (!(p.aktionen || []).length) reihe.append(knopf(null, "Anderes Feld antippen"));  // never a dead end
        box.append(reihe); d.append(box);
      });
      d.addEventListener("cancel", (event) => { event.preventDefault(); if (!offen.length) close(null); });
      root.append(d); d.showModal();
    });
  }
  // "Der Kunde stimmt – das Datum ist falsch …": two honest causes. Only the tick confirms the lab's typo.
  // risikoWort (step 4): the risk level this confirmation leads to.
  function kundeStimmtFenster(risikoWort) {
    return new Promise((resolve) => {
      const d = el("dialog", undefined, "sw-dialog"), h = el("h2", "Der Kunde stimmt – das Datum ist falsch?");
      h.id = "sw-dialog-titel"; d.setAttribute("aria-labelledby", h.id); d.append(h);
      const close = (value) => { d.close(); d.remove(); resolve(value); };
      d.append(el("p", "Es gibt zwei Ursachen. Wähle die, die stimmt."));
      const eins = el("section", undefined, "sw-pruefung");
      eins.append(el("h3", "Beim Kunden steht das falsche Geburtsdatum"),
        el("p", "Korrigier es auf der Kundenseite. Danach prüft die App diesen Bericht neu. Was du hier im Assistenten "
          + "eingestellt hast, ist dann nicht gespeichert."));
      const link = el("a", "Zur Kundenseite", "knopf");
      link.href = `/kunden/${encodeURIComponent(root.dataset.kunde || "")}`;
      eins.append(link);
      const zwei = el("section", undefined, "sw-pruefung");
      const ok = el("button", "Richtiger Kunde – so bestätigen"); ok.type = "button"; ok.disabled = true;
      const haken = el("label", undefined, "sw-haken"), input = el("input"); input.type = "checkbox";
      input.addEventListener("change", () => { ok.disabled = !input.checked; });
      haken.append(input, document.createTextNode(`Ich habe den Namen im Original mit dem Namen von ${kunde} verglichen.`));
      ok.addEventListener("click", () => { if (input.checked) close(true); });
      zwei.append(el("h3", "Das Labor hat sich vertippt"), haken,
        el("p", "Was passiert: Die App merkt sich das für diesen Bericht und fragt am Ende nicht noch einmal. "
          + "Im Verlauf steht, dass du es bestätigt hast."),
        el("p", "Warum: Nur du kannst am Original sehen, wessen Bericht das ist."),
        ...(risikoWort ? [el("p", `Zählt für den Risikowert: ${risikoWort}.`, "klein")] : []), ok);
      const zurueck = el("button", "Zurück", "zweitrangig"); zurueck.type = "button";
      zurueck.addEventListener("click", () => close(false));
      d.append(eins, zwei, zurueck);
      d.addEventListener("cancel", (event) => event.preventDefault());
      root.append(d); d.showModal();
    });
  }
  // Wrong customer: remove this report (mandatory window, then a form post; the server redirects to the customer).
  async function berichtEntfernen() {
    const adresse = `/dokumente/${root.dataset.dokument}/entfernen`;
    const fenster = $("bericht-entfernen"), formular = $("bericht-entfernen-formular");
    if (fenster && formular && typeof fenster.showModal === "function") {
      formular.setAttribute("action", adresse); fenster.showModal(); return;  // shared window of the report page
    }
    const ok = await dialog(`Bericht bei ${kunde} entfernen?`,
      ["Was passiert: Die App löscht ihre Kopie des PDFs, die Vorschaubilder und alles, was du an diesem Bericht "
        + "geprüft hast. Deine PDF-Datei im Kundenordner bleibt, wie sie ist. An Claude ist nichts gegangen.",
      "Warum: Die App schwärzt nur Name und Geburtsdatum der Person, bei der der Bericht liegt. Lies das PDF danach "
        + "beim richtigen Kunden ein."],
      [[true, "Bericht entfernen"], [false, "Abbrechen"]], { pflicht: true });
    if (!ok) return;
    const form = el("form"); form.method = "post"; form.action = adresse; root.append(form); form.submit();
  }
  // Every tap: the server checks the field at once; the field is only taken when nothing is open (design 2, 6.6).
  async function feldPruefen(name, p) {
    const geklaert = [];
    let notiz = "";
    for (let runde = 0; runde < 20; runde++) {
      const probe = { ...e, felder: { ...e.felder, [name]: p },
        felder_geprueft: geprueftOhneFeld(e.felder_geprueft, name) };
      const antwort = await request("/schwaerz-assistent/feld-pruefen", { rolle: name, punkt: p, einteilung: probe });
      const offen = offenePruefungen(antwort.pruefungen, geklaert);
      const wahl = await pruefFenster(name, antwort, offen, notiz, geklaert);
      notiz = "";
      if (wahl === "weiter") { uebernehmen(name, p, geklaert); await nextField(); return; }
      const folge = tippAktion(wahl);
      if (folge.typ === "kasten") {
        const k = kastenAusBox(antwort.bbox, antwort.seite, folge.bisRand);
        if (!k) { messages(["Die App konnte hier keinen Kasten anlegen. Zieh ihn in Schritt 2 selbst."]); render(); return; }
        if (ohne) {
          k.nur_hier = true; e.kaesten.push(k); invalidate();
          notiz = `Kasten ${e.kaesten.length} angelegt, nur in diesem Bericht an dieser Stelle.`;
          continue;
        }
        e.kaesten.push(k); invalidate();
        await beschriftungHolen(k);
        notiz = `Kasten ${e.kaesten.length} angelegt, ${k.seiten === "erste" ? "auf Seite 1" : "ab Seite 2"} in jedem `
          + "künftigen Bericht. " + (kastenKannOptional(k) ? `Er hängt an „${k.beschriftung}“.`
          : "Er hängt an keiner Beschriftung und bleibt fest an dieser Stelle.");
        continue;
      }
      if (folge.typ === "geprueft") { geklaert.push(folge.wert); continue; }
      if (folge.typ === "kunde_stimmt") { if (await kundeStimmtFenster()) geklaert.push(folge.wert); continue; }
      if (folge.typ === "schritt") {
        ziel = { seite: antwort.seite, bbox: antwort.bbox, zurueck: 3, feld: name };
        await go(folge.schritt); zumZiel(); return;
      }
      if (folge.typ === "entfernen") { render(); await berichtEntfernen(); return; }
      render(); return;  // other field / other date: the field stays as it was
    }
  }
  async function pick(b) {
    await feldPruefen(fields[fieldIndex], { seite: fieldPage, x: (b.x0 + b.x1) / 2, y: (b.y0 + b.y1) / 2 });
  }
  async function nextField() {
    // the next field still without a tick (after the current one, then from the top); none left: on to step 4
    const reihe = [...fields.keys()].map((n) => (fieldIndex + 1 + n) % fields.length);
    const offen = reihe.find((n) => !feldFertig(fields[n]));
    if (offen !== undefined) { fieldIndex = offen; fieldPage = e.felder[fields[offen]]?.seite || 0; render(); showTop(); }
    // all ticked: on to step 4 only after the last field in order (as before); a field corrected later stays here
    else if (ohne || !fertig()[3] || fieldIndex !== fields.length - 1) { render(); showTop(); }
    else await go(4);
  }
  // Way out per field, in the task box: lab prints no name / no birth date, no sample date, no report date.
  async function keinFeld(name) {
    const anderes = name === "name" ? "geburtsdatum" : "name";
    let ok;
    if (e.felder[anderes] === false) {
      ok = await dialog("Weder Name noch Geburtsdatum im Bericht?",
        ["Was passiert: Die App kann bei diesem Labor gar nicht prüfen, ob der Kunde stimmt. Sie fragt dich deshalb "
          + "bei jedem Bericht: Richtiger Kunde?",
        "Warum: Die Schwärzung sucht nur nach den Daten des gewählten Kunden. Beim falschen Kunden bliebe ein fremder "
          + "Name lesbar."],
        [[true, "Verstanden"], [false, "Doch eines antippen"]], { pflicht: true });
    } else if (name === "name") {
      ok = await dialog("Dieses Labor druckt keinen Patientennamen?",
        ["Was passiert: Die Vorlage merkt sich das. Bei jedem Bericht dieses Labors prüft die App dann über das "
          + "Geburtsdatum, ob der Kunde stimmt, und fragt nicht mehr nach dem Namen. Die Namenssuche läuft trotzdem weiter.",
        "Warum: Sonst käme die Frage bei jedem Bericht wieder.",
        "Achtung: Eine Patienten-Nummer (z. B. Pat.ID) muss trotzdem unter einem Kasten liegen."],
        [[true, "Stimmt, kein Name"], [false, "Doch antippen"]], { pflicht: true });
    } else {
      ok = await dialog("Dieses Labor druckt kein Geburtsdatum?",
        ["Was passiert: Die Vorlage merkt sich das für jeden künftigen Bericht dieses Labors. Die App kann dann nicht "
          + "über das Datum prüfen, ob der Bericht zur richtigen Person gehört. Sie prüft über den Namen. Die Suche "
          + "nach dem Geburtsdatum beim Schwärzen läuft trotzdem weiter.",
        "Warum: Sie braucht mindestens eines von beiden."],
        [[true, "Stimmt, kein Geburtsdatum"], [false, "Doch antippen"]], { pflicht: true });
    }
    if (!ok) return;
    feldWeg(name, false); await nextField();
  }
  // Mode "Ohne Vorlage": a field that is not in this report (no lab-wide wording, nothing stored in a template).
  async function keinFeldOhne(name) {
    const anderes = { name: "geburtsdatum", geburtsdatum: "name" }[name];
    let ok;
    if (anderes && e.felder[anderes] === false) {
      ok = await dialog("Weder Name noch Geburtsdatum im Bericht?",
        ["Warum: Die Schwärzung sucht nur nach den Daten des gewählten Kunden. Beim falschen Kunden bliebe ein fremder "
          + "Name lesbar.",
        "Was passiert: Die App kann nicht prüfen, ob der Kunde stimmt. Sie fragt dich auf der Prüfseite: Richtiger Kunde?"],
        [[true, "Verstanden"], [false, "Doch eines antippen"]], { pflicht: true });
    } else if (name === "probendatum") {
      ok = await dialog("Kein Probendatum im Bericht?",
        ["Warum: Claude ordnet die Werte nach dem Datum der Probe. Ohne Datum kann der Bericht nicht an Claude.",
          "Was passiert: Auf der Prüfseite tippst du das Datum ein. Bis dahin bleibt die Freigabe gesperrt."],
        [[true, "Stimmt, Datum auf der Prüfseite eintippen"], [false, "Doch antippen"]], { pflicht: true });
    } else {
      ok = await dialog(name === "name" ? "Der Name steht nicht in diesem Bericht?" : "Das Geburtsdatum steht nicht in diesem Bericht?",
        [`Warum: Die App braucht mindestens eines von beiden, um zu prüfen, ob der Bericht zu ${kunde} gehört.`,
          "Was passiert: Die App prüft über " + (name === "name" ? "das Geburtsdatum" : "den Namen") + ". Die Suche nach "
          + "Name und Geburtsdatum vor der Freigabe läuft trotzdem."],
        [[true, "Stimmt, steht nicht drin"], [false, "Doch antippen"]], { pflicht: true });
    }
    if (!ok) return;
    feldWeg(name, false); await nextField();
  }
  function ausweg(name) {
    if (ohne && name !== "befunddatum") {
      return button(`${names[name]} steht nicht im Bericht`, () => keinFeldOhne(name), "zweitrangig");
    }
    if (name === "name") return button("Dieses Labor druckt keinen Patientennamen", () => keinFeld("name"), "zweitrangig");
    if (name === "geburtsdatum") return button("Dieses Labor druckt kein Geburtsdatum", () => keinFeld("geburtsdatum"), "zweitrangig");
    if (name === "probendatum") {
      return button("Kein Probendatum im Bericht", () => dialog("Kein Probendatum im Bericht?",
        ["Was du tust: Tippe stattdessen das Datum an, das der Probe am nächsten ist, z. B. das Eingangs- oder "
          + "Abnahmedatum.",
        "Was passiert: Die App nimmt dieses Datum als Probendatum, in jedem künftigen Bericht dieses Labors.",
        "Warum: Claude ordnet die Werte nach dem Datum der Probe. Ohne Datum kann der Bericht nicht an Claude."],
        [[true, "Verstanden – Datum antippen"]], { pflicht: true }), "zweitrangig");
    }
    return button("Steht nicht im Bericht", () => { feldWeg(name, null); return nextField(); }, "zweitrangig");
  }
  // Step 3 list: one row per field with what the app read, its state and, on the right, a tick to confirm it (the
  // server check runs on the tick) and "andere Stelle" to tap another spot in the picture. Never a dead end: every
  // field can be confirmed from its own row, not only the current one.
  const feldFertig = (f) => {
    const q = e.felder[f];
    if (q && typeof q === "object") return gepruefteFelder.has(f);
    return q === false || (f === "befunddatum" && q === null);  // null = "steht nicht im Bericht" was chosen
  };
  function feldSpringen(i) { fieldIndex = i; fieldPage = e.felder[fields[i]]?.seite || 0; render(); }
  function feldListe() {
    const liste = el("div", undefined, "sw-feld-liste");
    liste.setAttribute("role", "list");
    fields.forEach((f, i) => {
      const q = e.felder[f], objekt = !!q && typeof q === "object", fertigF = feldFertig(f);
      const zeile = el("div", undefined, `sw-feld-zeile${i === fieldIndex ? " sw-feld-zeile--aktiv" : ""}`);
      zeile.setAttribute("role", "listitem");
      if (i === fieldIndex) zeile.setAttribute("aria-current", "true");
      const name = button(names[f], () => feldSpringen(i), "sw-feld-name");
      if (f === "befunddatum") name.append(el("span", " (freiwillig)", "sw-feld-frei"));
      const t = objekt ? feldText(q) : "";
      const wert = el("span", objekt ? (t ? `„${t}“ · S. ${q.seite + 1}` : `angetippt · S. ${q.seite + 1}`)
        : feldZustand(f), "sw-feld-wert");
      const zustand = objekt ? (fertigF ? feldZustand(f) : "Vorschlag") : (fertigF ? "✓" : "offen");
      const warn = zustand.startsWith("⚠");
      const stand = el("span", zustand,
        `sw-feld-stand${fertigF && !warn ? " sw-feld-stand--ok" : ""}${warn ? " sw-feld-stand--warn" : ""}`);
      const rechts = el("span", undefined, "sw-feld-rechts");
      rechts.append(button("andere Stelle", () => feldSpringen(i), "sw-feld-link"));
      const haken = button(fertigF ? "✓" : "", async () => {
        if (fertigF) return;
        if (!objekt) { feldSpringen(i); return; }  // nothing read yet: tap the spot in the picture
        fieldIndex = i; fieldPage = q.seite || 0;
        await feldPruefen(f, q);
      }, `sw-feld-haken${fertigF ? " sw-feld-haken--ok" : ""}`);
      haken.setAttribute("aria-label", fertigF ? `${names[f]} bestätigt` : `${names[f]} bestätigen`);
      rechts.append(haken);
      zeile.append(name, wert, stand, rechts);
      liste.append(zeile);
    });
    const n = fields.filter(feldFertig).length;
    liste.append(el("p", `Daten bestätigt: ${n} von ${fields.length}`
      + (n < fields.length ? " · Weiter geht, sobald jede Pflicht-Zeile einen Haken hat" : " ✓"), "sw-feld-summe"));
    return liste;
  }
  function stepThree() {
    const name = fields[fieldIndex], p = e.felder[name], extra = [el("p", WAS_PASSIERT[name], "klein")];
    const wege = el("div", undefined, "sw-aktionen");
    wege.append(ausweg(name));
    if (p || p === false || (name === "befunddatum" && p === null)) {
      wege.append(button("Auswahl behalten – weiter", () => (p && !gepruefteFelder.has(name) ? feldPruefen(name, p) : nextField())));
    }
    extra.push(wege);
    if (name === "befunddatum") extra.push(el("p", "„Steht nicht im Bericht“: Dann geht „unbekannt“ als Befunddatum an Claude.", "klein"));
    if (p && !gepruefteFelder.has(name)) {
      const t = feldText(p);
      if (t) {
        const vorschlag = el("p", undefined, "sw-vorschlag");
        vorschlag.append(el("span", `Die App hat erkannt (Seite ${p.seite + 1}): `), el("strong", `„${t}“`));
        extra.push(vorschlag);
      }
      extra.push(el("p", "Die App schlägt die markierte Stelle vor. Stimmt sie, setz unten in der Zeile den Haken. Sonst tippe im Bild die richtige Stelle an.", "klein"));
    }
    const fortschritt = feldListe();
    const seiten = el("div", undefined, "sw-aktionen");
    data.seiten.forEach((_, i) => {
      const b = button(`Seite ${i + 1}`, () => { fieldPage = i; render(); });
      if (i === fieldPage) b.setAttribute("aria-current", "true");
      seiten.append(b);
    });
    extra.push(fortschritt, seiten);
    heading(AUFGABE[name], extra, true);
    flaechenAnstossen();
    ["name", "geburtsdatum"].forEach((f) => {
      const q = e.felder[f];
      if (q && !covered(q, q.seite)) {
        content.append(el("p", `${names[f]} liegt nicht unter Schwarz. Tippe es an und lege einen Kasten darüber, `
          + "sonst geht es nicht weiter.", "sw-warnung"));
      }
    });
    const frame = page(fieldPage), boxen = data.seiten[fieldPage].boxen || [];
    boxen.forEach((b) => {
      const hit = button(b.text, () => pick(b), "sw-text");
      const active = p?.seite === fieldPage && p.x >= b.x0 && p.x <= b.x1 && p.y >= b.y0 && p.y <= b.y1;
      hit.setAttribute("aria-pressed", String(!!active));
      Object.assign(hit.style, { left: `${b.x0 * 100}%`, top: `${b.y0 * 100}%`, width: `${(b.x1 - b.x0) * 100}%` }); frame.append(hit);
    });
    const liste = el("details", undefined, "sw-textliste-box"), list = el("div", undefined, "sw-textliste");
    const passend = boxenFuerFeld(boxen, name);
    liste.append(el("summary", name === "name" ? "Texte als Liste zeigen (Tastatur)"
      : `Daten als Liste zeigen (Tastatur, ${passend.length} auf dieser Seite)`));
    passend.forEach((b) => list.append(button(b.text, () => pick(b))));
    liste.append(list); content.append(liste);
  }
  // The server asks before it overwrites or duplicates a template: one question, two fitting answers.
  async function askSave(q) {
    if (q.rueckfrage === "umbenennen_oder_kopie") {
      return dialog(`Du hast den Namen geändert: „${q.name}“`,
        [`Warum die Frage: „${q.basis}“ ist die Vorlage, die zu diesem Bericht passt. Umbenennen ändert sie für alle `
          + "künftigen Berichte – eine Kopie lässt sie unverändert."],
        [["umbenennen", "Vorlage umbenennen"], ["kopie", "Als Kopie speichern"]]);
    }
    if (q.rueckfrage === "ersetzen_oder_anderer_name") {
      const choice = await dialog(`Eine Vorlage mit dem Namen „${q.name}“ gibt es schon.`,
        ["Warum die Frage: Ersetzen überschreibt die andere Vorlage für alle künftigen Berichte. "
          + "Mit einem anderen Namen bleibt sie erhalten."],
        [["ersetzen", "Ersetzen"], ["anderer_name", "Anderen Namen wählen"]]);
      if (choice === "anderer_name") {
        // The name field is in step 4; go there after the enclosing request has released inert.
        setTimeout(() => run(async () => { await go(4); $("sw-feld-name")?.focus(); }), 0);
        return null;
      }
      return choice || null;
    }
    return null;
  }
  // Mode "Ohne Vorlage", last "Weiter": the layout becomes this report's own values, then the check page (which is
  // the last check: pages, findings, release). Every report box goes along - the server replaces them with these.
  async function einzelAbschliessen() {
    const result = await request("/schwaerz-assistent/einzel", { einteilung: einzelEinteilung(e) });
    if (result && result.weiter) window.location.href = result.weiter;
  }
  async function postSave() {
    if (ohne) throw new Error("No template in mode without template");  // never a way to save or overwrite one
    let decision = null;
    for (;;) {
      try {
        return await request("/schwaerz-assistent/speichern", { einteilung: e, ...(decision ? { entscheidung: decision } : {}) });
      } catch (err) {
        if (err.status !== 409 || !err.rueckfrage) throw err;
        decision = await askSave(err.rueckfrage);
        if (!decision) return null;
      }
    }
  }
  // One field of step 4: label with input, a mark when the app suggested the value, the server message right at the
  // field, and Was passiert / Warum. Typing removes old messages at once and checks again after a short pause.
  function metadata(box, label, value, update, inputId, feld) {
    const gruppe = el("div", undefined, "sw-feld"), l = el("label", label, "sw-eingabe"), input = el("input");
    input.type = "text"; input.value = value;
    if (inputId) input.id = inputId;
    const hinweis = el("p", "Vorschlag der App – ändere ihn, wenn er nicht passt.", "klein sw-vorschlag-text");
    const fehler = el("div", undefined, "sw-feld-fehler");
    fehler.setAttribute("role", "alert"); fehler.id = `sw-fehler-${feld}`;
    input.setAttribute("aria-describedby", fehler.id);
    const zeigen = () => {
      const vorschlag = vorschlaege.has(feld);
      input.className = vorschlag ? "sw-vorschlag" : ""; hinweis.hidden = !vorschlag;
    };
    input.addEventListener("input", () => {
      if (busy) return;
      vorschlaege.delete(feld); update(input.value); invalidate(); zeigen();
      angabenGeaendert();
    });
    l.append(input); zeigen();
    const [was, warum] = BENENNEN_TEXT[feld];
    gruppe.append(l, hinweis, fehler, el("p", `Was passiert: ${was}`, "klein"), el("p", `Warum: ${warum}`, "klein"));
    angabenFelder[feld] = { fehler, input, zeigen };
    box.append(gruppe);
  }
  // <benennen> Step 4: values the server checks, the check itself (quiet, no busy overlay) and the messages.
  const angabenSchluessel = () => JSON.stringify([e.labor || "", e.name || "", e.erkennungsmerkmal || []]);
  const angabenAktuell = () => angabenKey !== null && angabenKey === angabenSchluessel();
  async function angabenPruefen() {
    const key = angabenSchluessel();
    let fehler;
    try {
      const r = await fetch(api + "/schwaerz-assistent/angaben-pruefen", { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ einteilung: e }) });
      const json = await r.json();
      fehler = r.ok && Array.isArray(json && json.fehler) ? json.fehler
        : (json && Array.isArray(json.fehler) && json.fehler.length ? json.fehler
          : [{ text: "Die Angaben konnten nicht geprüft werden. Tippe noch einmal „Weiter“." }]);
    } catch {
      fehler = [{ text: "Die Angaben konnten nicht geprüft werden. Tippe noch einmal „Weiter“." }];
    }
    if (key !== angabenSchluessel()) return;  // typed meanwhile: the newer values get their own check
    angabenFehler = fehler; angabenKey = key;
    angabenZeigen();
  }
  // Messages at their field (without a field: above the fields), the "missing" sentence and "Weiter".
  function angabenZeigen() {
    const liste = angabenAktuell() ? angabenFehler : [];
    BENENNEN_FELDER.forEach(([feld]) => {
      const f = angabenFelder[feld];
      if (f) f.fehler.replaceChildren(...liste.filter((x) => x && x.feld === feld).map((x) => el("p", uiText(x.text), "sw-warnung")));
    });
    const allgemein = $("sw-benennen-allgemein");
    if (allgemein) {
      allgemein.replaceChildren(...liste.filter((x) => !x || !BENENNEN_FELDER.some(([feld]) => feld === x.feld))
        .map((x) => el("p", uiText((x && (x.text || x.meldung)) || x), "sw-warnung")));
    }
    navigation();
  }
  function angabenGeaendert() {
    angabenFehler = []; angabenKey = null; messages(); angabenZeigen();
    clearTimeout(angabenTimer);
    angabenTimer = setTimeout(() => { if (step === 4) angabenPruefen(); }, 500);
  }
  // Suggested name "<Labor> (PDF)" while the name is empty or still the app's suggestion.
  function nameVorschlagen() {
    const neu = vorschlagName(e.labor);
    if (!neu || !(!(e.name || "").trim() || vorschlaege.has("name"))) return;
    if (e.name !== neu) { e.name = neu; invalidate(); }
    vorschlaege.add("name");
    const f = angabenFelder.name;
    if (f && step === 4) { f.input.value = neu; f.zeigen(); }
  }
  // </benennen>
  // Open findings that block saving, in display order, with their number.
  function offeneSperren(funde) {
    const sperren = new Set(speicherSperren(funde));
    return sortiert(funde).filter((f) => istOffen(f) && sperren.has(f));
  }
  function wasFehlt() {
    if (step !== 5) return "";
    if (!aktuell()) return speichernFehlt([], [], true);
    const funde = kartenFunde(), nr = nummern(funde), titel = (f) => (FK() ? FK().titelVon(f) : f.meldung || f.art);
    const offen = offeneSperren(funde).map((f) => `${nr[f.schluessel] ? zeichen(nr[f.schluessel]) + " " : ""}${uiText(titel(f))}`);
    const ungesehen = preview.seiten.map((_, i) => i).filter((i) => !seen.has(i)).map((i) => i + 1);
    return speichernFehlt(offen, ungesehen, false, funde.some((f) => f.art === "code_verdacht" && istOffen(f)));
  }
  // Sticky status bar of step 5 (like the check page): what is still open, how many result pages were looked at,
  // the risk badge, and a link to the next open point, else the next page still to look at, else saving.
  function stand() {
    const leiste = el("div", undefined, "pdf-stand sw-stand");
    leiste.setAttribute("role", "status");
    const seiten = (aktuell() && preview.seiten) || [];
    if (!seiten.length) {
      leiste.append(el("strong", "Erneuere die Vorschau"));
      return leiste;
    }
    const funde = kartenFunde(), offen = sortiert(funde).filter(istOffen), nr = nummern(funde);
    const gesehen = seiten.filter((_, i) => seen.has(i)).length;
    leiste.append(el("strong", offen.length ? `Noch ${offen.length} ${offen.length === 1 ? "Ding" : "Dinge"}`
      : gesehen === seiten.length ? "Alle Seiten angesehen" : "Noch nicht speicherbar"),
    el("span", `Seiten angesehen ${gesehen} von ${seiten.length}`));
    const plakette = FK() && risiko() ? FK().risikoPlakette(risiko()) : null;
    if (plakette) leiste.append(plakette);
    let a;
    if (offen.length && FK()) {
      const f = offen[0], n = nr[f.schluessel];
      a = el("a", `Weiter zu ${n ? zeichen(n) : "Punkt"}`);
      a.href = "#" + FK().ankerId(f.schluessel);
      a.addEventListener("click", (event) => { if (FK().zurKarte(f.schluessel)) event.preventDefault?.(); });
    } else {
      const naechste = seiten.findIndex((_, i) => !seen.has(i));
      a = el("a", naechste >= 0 ? `Zur Seite ${naechste + 1}` : "Zum Speichern");
      a.href = naechste >= 0 ? `#sw-ergebnis-${naechste + 1}` : "#sw-speichern";
    }
    leiste.append(a);
    return leiste;
  }
  // Apply the state answer of a card action. Changed images (repainted page) need a fresh look.
  function zustandUebernehmen(result) {
    if (result.seiten?.length !== preview.seiten.length || result.seiten.some((s, k) => s.bild !== preview.seiten[k].bild)) {
      invalidate(); render(); throw new Error("Preview changed");
    }
    preview = { ...preview, ...result };
    const y = window.scrollY;
    render();
    if (Number.isFinite(y)) window.scrollTo?.(0, y);  // the page stays where it was
  }
  function zumZiel() {
    if (ziel && step === 2 && Number.isInteger(ziel.seite)) $(`sw-seite-${ziel.seite + 1}`)?.scrollIntoView?.({ block: "center" });
  }
  function zurSeite(seite) {
    if (Number.isInteger(seite)) $(`sw-ergebnis-${seite + 1}`)?.scrollIntoView?.({ block: "start" });
  }
  async function kartenAktionAusfuehren(fund, aktion, extra) {
    const folge = kartenAktion(fund, aktion, extra);
    if (folge.typ === "kasten") {
      // "Kasten darüberlegen": a template box over the marked spot, then a new preview; the page stays in view
      const k = kastenAusBox(folge.bbox, folge.seite, false);
      if (!k) { messages(["Die App konnte hier keinen Kasten anlegen. Zieh ihn in Schritt 2 selbst."]); return; }
      e.kaesten.push(k); invalidate();
      await beschriftungHolen(k);
      await makePreview(); zurSeite(folge.seite); return;
    }
    if (folge.typ === "durchsehen") {
      // final check without a place: every result page has to be looked at again
      seen.clear(); render(); zurSeite(0); return;
    }
    if (folge.typ === "schritt") {
      if (folge.schritt === 2) {
        const feld = e.felder[aktion.feld || fund.feld];
        ziel = { seite: Number.isInteger(fund.seite) ? fund.seite : Number.isInteger(feld?.seite) ? feld.seite : null,
          zurueck: 5, bbox: FK()?.bboxVon(fund) ? Object.values(FK().bboxVon(fund)) : null };
      }
      if (folge.schritt === 3 && fields.includes(folge.feld)) {
        fieldIndex = fields.indexOf(folge.feld); fieldPage = e.felder[folge.feld]?.seite || 0;
      }
      await go(folge.schritt); zumZiel(); return;
    }
    if (folge.typ === "post") {
      if (!aktuell()) { messages(["Erneuere zuerst die Vorschau."]); return; }
      if (folge.fenster === "kunde_stimmt") {
        const wort = fund.gewicht > 0 && FK() ? FK().stufeNachBestaetigung(preview.risiko, fund.gewicht) : null;
        if (!(await kundeStimmtFenster(wort))) return;
      }
      let result;
      try { result = await request(folge.pfad, folge.body); }
      catch (err) {
        if (!err.status) throw err;  // no answer: the preview may be stale
        // the server refused and changed nothing: the preview stays valid, the reason stands under the card
        kartenFehler = { schluessel: fund.schluessel, text: (err.items || []).map((i) => i.text || i).join(" ") };
        const y = window.scrollY; render(); if (Number.isFinite(y)) window.scrollTo?.(0, y);
        return;
      }
      kartenFehler = null; zustandUebernehmen(result); messages(); return;
    }
    if (folge.typ === "entfernen") { await berichtEntfernen(); return; }
    if (folge.typ === "nur_beschriftung") {
      const k = e.kaesten[folge.kasten];
      if (kastenKannOptional(k)) { k.optional = true; await makePreview(); }
      return;
    }
    if (folge.typ === "zum_speichern") {
      const save = $("sw-speichern"); save?.scrollIntoView?.({ block: "center" }); save?.focus?.(); return;
    }
    messages(["Diesen Knopf gibt es im Assistenten nicht. Speichere die Vorlage und erledige den Punkt auf der Prüfseite."]);
  }
  function karteZeigen(fund, box, nummer) {
    if (!FK()) { box.append(el("p", uiText(fund.titel || fund.meldung || fund.art), "sw-warnung")); return; }
    box.append(FK().karte(fund, { nummer, risiko: preview.risiko,
      onAktion: (f, a, extra) => run(() => kartenAktionAusfuehren(f, a, extra)) }));
    if (istOffen(fund) && [fund.aktion, ...(fund.aktionen_weitere || [])].some((a) => a && a.art === "kasten_ziehen"
        && kartenAktion(fund, a).typ === "kasten")) {
      box.append(el("p", "Im Assistenten legt „Kasten darüberlegen“ den Kasten in die Vorlage. Er gilt dann für jeden "
        + "künftigen Bericht dieses Labors, und die App zeichnet die Vorschau neu.", "klein"));
    }
    if (kartenFehler && kartenFehler.schluessel === fund.schluessel && kartenFehler.text) {
      const p = el("p", uiText(kartenFehler.text), "sw-warnung"); p.setAttribute("role", "alert"); box.append(p);
    }
  }
  // Wizard hints as cards: a label missing on a page (offers "only where the label is"), a tapped field visible.
  function hinweisKarten(gruppen) {
    const karten = [];
    gruppen.kasten.forEach((h) => {
      const k = e.kaesten[h.kasten], m = /^Seite (\d+):/.exec(h.text);
      if (!(kastenKannOptional(k) && !k.optional)) return;
      karten.push({ schluessel: `hinweis-${h.index}`, art: "beschriftung_fehlt", status: "offen", stufe: "entscheiden",
        seite: m ? Number(m[1]) - 1 : null, titel: uiText(h.text),
        was_passiert: "Liegt der Kasten dort über einem Messwert, fehlt er Claude. Steht die Zeile nur auf manchen "
          + "Seiten, tippe „Nur dort schwärzen, wo die Beschriftung steht“. Das ändert die Vorlage.",
        warum: "Ohne Beschriftung kann die App den Kasten nicht mitschieben.",
        aktion: { art: "nur_mit_beschriftung", kasten: h.kasten, text: "Nur dort schwärzen, wo die Beschriftung steht" },
        aktionen_weitere: [] });
    });
    gruppen.feld.forEach((h) => {
      const wer = h.rolle === "geburtsdatum" ? "das Geburtsdatum" : "der Name";
      karten.push({ schluessel: `hinweis-${h.index}`, art: "feld_sichtbar", status: "offen", stufe: "stopp", seite: null,
        feld: h.rolle,
        titel: uiText(h.text), was_passiert: `So bliebe ${wer} in jedem Bericht dieses Labors lesbar. Tippe es in `
          + "Schritt 3 neu an. Die App bietet dir dann „Kasten darüberlegen“ an.",
        warum: "Claude liest alles, was nicht schwarz ist.",
        aktion: { art: "zu_schritt", schritt: 3, feld: h.rolle, text: `${names[h.rolle]} in Schritt 3 neu antippen` },
        aktionen_weitere: [{ art: "zu_schritt", schritt: 2, feld: h.rolle, text: "Selbst ziehen (Schritt 2)" }] });
    });
    return karten;
  }
  // Risk "hoch" before saving (design 6.2, last paragraph; spec 2026-11-20 goal 5): a warning, not a lock - the
  // server only refuses while the assignment is open. A mandatory window of the wizard, not the release window.
  async function risikoVorSpeichern(r) {
    if (!r || r.stufe !== "hoch") return true;
    const posten = r.posten || [], liste = el("ul");
    posten.forEach((p) => {
      const h = FK() ? FK().herkunftText(p.wo) : "";
      liste.append(el("li", `${uiText(p.titel || "Bestätigter Punkt")}${h ? ` – ${h}` : ""}`));
    });
    const zuordnung = posten.some((p) => p.art === "zuordnung");
    const ok = await dialog(zuordnung ? "Vorlage speichern – bei diesem Bericht ist noch unklar, wem er gehört"
      : "Vorlage speichern – du hast Punkte auf eigene Prüfung bestätigt", [
      "Das hast du auf deine eigene Prüfung bestätigt:", liste,
      "Was passiert: Die Vorlage wird gespeichert. Sie merkt sich nur, wo Name, Datum und Kästen stehen – nie, was "
        + "dort steht. Dass du den Kunden bestätigt hast, gilt nur für diesen einen Bericht. Beim nächsten Bericht "
        + "dieses Labors prüft die App wieder neu. Diesen Bericht gibt die App erst an Claude frei, wenn du die "
        + "Zuordnung vor der Freigabe noch einmal bestätigst.",
      "Warum: Die Vorlage ist für alle künftigen Berichte da. Wem ein einzelner Bericht gehört, entscheidest du bei "
        + "jedem Bericht neu."],
    [[true, "Vorlage speichern"], [false, "Noch einmal ansehen", "zweitrangig"]], { pflicht: true });
    if (ok !== true) {
      const schwerster = posten.reduce((a, p) => (!a || (p.gewicht || 0) > (a.gewicht || 0) ? p : a), null);
      if (schwerster && FK()) FK().zurKarte(schwerster.schluessel);
      return false;
    }
    return true;
  }
  // The server refuses to save while a differing birth date is open (wrong customer): its message goes on that card.
  async function sperreAnKarte(err) {
    if (err.status !== 400 || !aktuell()) return false;
    const text = (err.items || []).map((i) => i.text || i).join(" ");
    let z;
    try { z = await request("/pdf"); } catch { return false; }
    if (!Array.isArray(z.seiten) || z.seiten.length !== preview.seiten.length ||
        z.seiten.some((s, k) => !s || s.bild !== preview.seiten[k].bild)) return false;
    const f = (z.funde || []).find((x) => x && x.art === "zuordnung" && ZUORDNUNG_STOPP.includes(x.regel)
      && (x.status == null || x.status === "offen"));
    if (!f) return false;
    preview = { ...preview, ...z };
    kartenFehler = { schluessel: f.schluessel, text };
    messages(); render();
    if (FK()) FK().zurKarte(f.schluessel);
    return true;
  }
  // Step 4 "Benennen": lab, template name and marker before the result (spec goal 4, variants B + C).
  function stepFour() {
    heading("Gib der Vorlage einen Namen und sag, woran die App das Labor erkennt.");
    content.append(el("p", "Diese Angaben stehen in der Vorlage, nicht im Bericht. Die App prüft sie, sobald du tippst.",
      "klein"));
    const allgemein = el("div", undefined, "sw-feld-fehler"); allgemein.id = "sw-benennen-allgemein";
    allgemein.setAttribute("role", "alert");
    const angaben = el("section", undefined, "sw-angaben");
    angaben.append(allgemein);
    metadata(angaben, "Labor", e.labor || "", (v) => { e.labor = v; nameVorschlagen(); }, "sw-feld-labor", "labor");
    metadata(angaben, "Name der Vorlage", e.name || "", (v) => { e.name = v; }, "sw-feld-name", "name");
    metadata(angaben, "Erkennungsmerkmal (feste Beschriftung, keine Patientendaten; Texte mit | trennen)",
      (e.erkennungsmerkmal || []).join(" | "),
      (v) => { e.erkennungsmerkmal = v.split("|").map((s) => s.trim()).filter(Boolean); },
      "sw-feld-erkennungsmerkmal", "erkennungsmerkmal");
    const fehlt = el("p", "", "klein sw-benennen-fehlt"); fehlt.id = "sw-benennen-fehlt";
    fehlt.setAttribute("aria-live", "polite");
    angaben.append(fehlt);
    content.append(angaben);
    angabenZeigen();
  }
  // Step 5 "Ergebnis": the preview is computed when entering; after a change the sticky task asks to renew it.
  function stepFive() {
    const funde = kartenFunde(), offen = funde.filter(istOffen), nr = nummern(funde);
    if (!aktuell()) {
      heading(vorschauLaeuft ? "Die App rechnet das Ergebnis …"
        : "Du hast etwas geändert. Tippe „Vorschau erneuern“, dann siehst du das neue Ergebnis.",
      vorschauLaeuft ? [] : [el("p", "Was passiert: Die App schwärzt den Bericht mit deiner Einteilung neu. Warum: "
        + "Gespeichert wird genau das, was du im Ergebnis gesehen hast.", "klein"),
      button("Vorschau erneuern", () => makePreview())], true);
    } else {
      heading(offen.length ? (offen.length === 1 ? "1 Ding ist noch zu tun." : `${offen.length} Dinge sind noch zu tun.`)
        : "Alles in Ordnung. Sieh dir die Seiten an, dann speichern.");
    }
    if (preview && aktuell()) {
      content.append(stand());
      if (FK()) content.append(FK().zusammenfassung(funde, risiko()));
      // Only a visible customer value is a reason to add black - not unseen pages or an open question.
      if (offen.some((f) => ["schwaerz_treffer", "schlusspruefung", "feld_sichtbar"].includes(f.art))) {
        content.append(el("p", "Auf dem Ergebnis ist noch etwas Persönliches lesbar. Leg auf der Karte einen Kasten "
          + "darüber oder ergänze Schwarz in Schritt 2.", "sw-warnung"));
      }
      const gruppen = hinweisGruppen(preview.hinweise, preview.funde), zusatz = hinweisKarten(gruppen);
      if (gruppen.info.length) {
        const info = el("details", undefined, "fk-erledigt sw-info");
        info.append(el("summary", `Zur Kenntnis (${gruppen.info.length})`));
        const ul = el("ul"); gruppen.info.forEach((t) => ul.append(el("li", uiText(t)))); info.append(ul);
        content.append(info);
      }
      const ganz = [...funde.filter((f) => !Number.isInteger(f.seite)), ...zusatz.filter((f) => !Number.isInteger(f.seite))];
      if (ganz.length) {
        const block = el("section", undefined, "sw-ganzer-bericht");
        block.append(el("h3", "Zum ganzen Bericht"));
        sortiert(ganz).forEach((f) => karteZeigen(f, block, nr[f.schluessel]));
        content.append(block);
      }
      const generation = imageGeneration;
      preview.seiten.forEach((p, i) => {
        const section = el("section", undefined, "sw-ergebnis sw-ergebnis-raster"), img = el("img");
        const frame = el("div", undefined, "sw-seite"), spalte = el("div", undefined, "sw-ergebnis-karten");
        section.id = `sw-ergebnis-${i + 1}`;
        section.append(el("h3", `Ergebnis Seite ${i + 1}`)); img.alt = `Geschwärzte Seite ${i + 1}`;
        frame.append(img);
        const hier = sortiert([...funde, ...zusatz].filter((f) => f.seite === i));
        hier.filter(istOffen).forEach((f) => {
          // suspected code: the result is black there until answered; show the original through it (see-through),
          // so what lies under the spot (e.g. values) can be checked
          if (f.art === "code_verdacht" && Array.isArray(f.bbox) && data.seiten[i]?.bild) {
            const [x0, y0, x1, y1] = f.bbox, w = x1 - x0, h = y1 - y0;
            if (w > 0 && h > 0) {
              const fenster = el("div", undefined, "sw-original-fenster");
              Object.assign(fenster.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` });
              const orig = el("img"); orig.src = data.seiten[i].bild; orig.alt = ""; orig.draggable = false;
              Object.assign(orig.style, { width: `${100 / w}%`, left: `${(-x0 / w) * 100}%`, top: `${(-y0 / h) * 100}%` });
              fenster.append(orig, el("span", "Original darunter"));
              frame.append(fenster);
            }
          }
          const m = FK() ? FK().markierung(f, nr[f.schluessel]) : null;
          if (m) frame.append(m);
          karteZeigen(f, spalte, nr[f.schluessel]);
        });
        const confirm = button(seen.has(i) ? "Seite angesehen ✓" : "Seite angesehen", async () => {
          if (!loaded.has(i) || previewKey !== JSON.stringify(e)) return;
          const result = await request("/pdf/angesehen", { seite: i });
          if (result.seiten?.length !== preview.seiten.length || result.seiten.some((s, k) => s.bild !== preview.seiten[k].bild)) {
            invalidate(); render(); throw new Error("Preview changed");
          }
          if (!result.seiten[i].angesehen) throw new Error("Page not acknowledged");
          preview = { ...preview, ...result };
          seen.add(i); confirm.textContent = "Seite angesehen ✓"; navigation();
        }, "sw-knopf sw-angesehen");
        confirm.disabled = !loaded.has(i);
        spalte.append(confirm);
        hier.filter((f) => !istOffen(f)).forEach((f) => karteZeigen(f, spalte));
        img.addEventListener("load", () => {
          if (generation !== imageGeneration) return; loaded.add(i); confirm.disabled = false; navigation();
        });
        img.addEventListener("error", () => {
          if (generation !== imageGeneration) return; loaded.delete(i); seen.delete(i); confirm.disabled = true;
          messages(["Eine Vorschauseite konnte nicht geladen werden. Erneuere die Vorschau."]); navigation();
        });
        img.src = p.bild; section.append(frame, spalte); content.append(section);
      });
    }
    // The boxes, one row each: what they apply to, "Ändern" (questions again in step 2) and "Entfernen".
    if (e.kaesten.length) {
      const liste = el("section", undefined, "sw-angaben sw-kaesten-liste");
      liste.append(el("h3", "Deine Kästen"), el("p", "Warum: Hier siehst du, wofür jeder Kasten gilt, bevor du "
        + "speicherst. Was passiert: „Ändern“ stellt die Fragen in Schritt 2 neu, „Entfernen“ nimmt den Kasten weg. "
        + "Danach rechnet die App die Vorschau neu.", "klein"));
      e.kaesten.forEach((k, i) => kastenZeileZeigen(k, i, liste));
      content.append(liste);
    }
    // Saving: "Stimmt so, speichern" and what is still missing (naming happened in step 4).
    const angaben = el("section", undefined, "sw-angaben");
    angaben.append(el("p", `Vorlage „${e.name || ""}“ für ${e.labor || "dieses Labor"}. Ändern: Schritt 4 „Benennen“.`,
      "klein"));
    angaben.append(el("p", "Was passiert: Die App speichert die Schwärz-Vorlage. Sie gilt für jeden künftigen Bericht "
      + "dieses Labors. An Claude geht noch nichts, erst nach der Prüfung und Freigabe.", "klein"));
    const save = button("Stimmt so, speichern", async () => {
      if (!canSave()) return;
      if (!(await risikoVorSpeichern(risiko()))) return;
      let result;
      try { result = await postSave(); }
      catch (err) { if (await sperreAnKarte(err)) return; throw err; }
      if (result) window.location.href = result.weiter;
    }); save.id = "sw-speichern"; save.disabled = !canSave();
    const fehlt = el("p", wasFehlt(), "klein"); fehlt.id = "sw-was-fehlt";
    angaben.append(save, fehlt);
    content.append(angaben);
  }
  async function makePreview() {
    invalidate(); vorschauLaeuft = true; render();
    let result;
    try { result = await request("/schwaerz-assistent/vorschau", { einteilung: e }); }
    finally { vorschauLaeuft = false; }
    if (!Array.isArray(result.seiten) || result.seiten.length !== data.seiten.length ||
        result.seiten.some((p) => !p.bild)) throw new Error("Incomplete preview");
    preview = result; previewKey = JSON.stringify(e); render();
  }
  // Step 5 only with valid names: the server checks lab, name and marker first (also on "Weiter" in step 4).
  async function angabenGueltig() {
    clearTimeout(angabenTimer);
    if (!angabenAktuell()) await angabenPruefen();
    return !benennenFehlt(e, angabenAktuell() ? angabenFehler : [{ text: "" }]);
  }
  async function go(target) {
    if (target > reached + 1 || target < 1) return;
    if (target > step && [1, 2, 3].some((n) => n < target && !fertig()[n])) {
      messages(["Bitte schließe zuerst die vorherigen Schritte ab."]); return;
    }
    if (ohne && target > letzter) { messages(); await einzelAbschliessen(); return; }
    if (target === 5 && step !== 5 && !(await angabenGueltig())) {
      if (step === 4) { angabenZeigen(); $(`sw-feld-${(angabenFehler.find((f) => f && f.feld) || {}).feld}`)?.focus?.(); }
      else messages(["Bitte prüfe zuerst die Angaben in Schritt 4 „Benennen“."]);
      return;
    }
    messages();
    if (target !== 2) ziel = null;
    if (target !== step) invalidate();
    if (target === 4) nameVorschlagen();
    step = target; reached = Math.max(reached, step); render(); showTop();
    await tip();
    if (step === 4 && !angabenAktuell()) await angabenPruefen();
    if (step === 5 && !preview) await makePreview();
  }
  function render() {
    content.replaceChildren(); [stepOne, stepTwo, stepThree, stepFour, stepFive][step - 1](); navigation();
    werkzeugBox();
  }
  // Box "Was gilt wofür" right of the pages, scrolling along (like "Bearbeiten" on the check page): what goes into
  // the template (every future report) and what stays in this report only, with the boxes of each kind.
  function werkzeugBox() {
    const box = $("sw-werkzeug");
    if (!box || !e) return;
    box.replaceChildren(); box.hidden = false;
    const kaesten = (liste) => {
      const z = el("div", undefined, "sw-werkzeug__kaesten");
      if (!liste.length) { z.append(el("span", "noch keine", "klein")); return z; }
      liste.forEach(({ k, i }) => {
        if (step === 2) {
          const a = el("a", `Kasten ${i + 1}`); a.href = `#sw-kasten-${i + 1}`;
          a.addEventListener("click", (event) => { event.preventDefault(); zumKasten(k); });
          z.append(a);
        } else z.append(el("span", `Kasten ${i + 1}`));
      });
      return z;
    };
    const alle = e.kaesten.map((k, i) => ({ k, i }));
    const offen = alle.filter(({ k }) => kastenOffen(k));
    const hier = alle.filter(({ k }) => !kastenOffen(k) && (ohne || k.nur_hier));
    const vorlage = alle.filter(({ k }) => !kastenOffen(k) && !ohne && !k.nur_hier);
    const bahn = (art, titel, punkte, liste) => {
      const b = legendeBahn(art, titel, punkte);
      b.append(el("p", "Kästen:", "klein"), kaesten(liste));
      box.append(b);
    };
    box.append(el("h2", "Was gilt wofür"));
    if (kaestenStand()) box.append(el("p", kaestenStand() + (offen.length ? "" : " ✓"), offen.length ? "sw-ziel-text" : "sw-weiter-ok"));
    if (ohne) {
      box.append(el("p", "Ohne Vorlage: Alles hier gilt nur für diesen Bericht.", "sw-werkzeug__satz"));
      bahn("bericht", "Nur dieser Bericht", BERICHT_PUNKTE_OHNE, hier);
    } else {
      const labor = typeof e.labor === "string" && e.labor.trim() && (reached >= 4 || data.quelle === "schwaerz")
        ? e.labor.trim() : "dieses Labor";
      box.append(el("p", `Du lernst die Vorlage für ${labor} an. Was du ziehst, gilt für jeden künftigen Bericht – `
        + "außer du wählst „Nur hier“.", "sw-werkzeug__satz"));
      bahn("vorlage", "Vorlage – jeder künftige Bericht", VORLAGE_PUNKTE, vorlage);
      bahn("bericht", "Nur dieser Bericht", BERICHT_PUNKTE, hier);
      box.append(el("p", "Umstellen: beim Kasten „In die Vorlage übernehmen …“ oder „Wofür gilt er? Neu beantworten“.",
        "klein"));
    }
    if (offen.length) {
      const p = el("p", undefined, "sw-ziel-text");
      p.append(el("span", "Noch offen (Fragen beantworten): "), kaesten(offen));
      box.append(p);
    }
  }
  $("sw-zurueck").addEventListener("click", () => run(() => go(step - 1)));
  $("sw-weiter").addEventListener("click", () => run(() => go(step + 1)));
  try { $("sw-tipps-aus").checked = localStorage.getItem(storageKey) === "aus"; } catch { /* Storage may be disabled. */ }
  $("sw-tipps-aus").addEventListener("change", () => setTips($("sw-tipps-aus").checked));
  run(async () => {
    data = await request("/schwaerz-assistent");
    if (data.freigegeben) { messages(["Dieser Bericht wurde schon freigegeben."]); content.replaceChildren(); return; }
    if (!data.seiten?.length) throw new Error("No pages");
    e = structuredClone(data.einteilung);
    // lines per page only; old keys (kopf erste/folge, fuss) are converted and dropped, so the server reads one form
    Object.assign(e, linienAusEinteilung(e, data.seiten.length)); delete e.kopf; delete e.fuss;
    e.kaesten ||= []; e.freigaben ||= []; e.felder ||= {};
    e.kaesten.forEach((k, i) => { k.beschriftung = e.kaesten_beschriftung?.[i] ?? null; });
    // lab and marker the app filled in (from a table template or guessed from the report) are suggestions in step 4;
    // the name becomes one when the app proposes "<Labor> (PDF)" (nameVorschlagen)
    if (data.quelle !== "schwaerz") {
      if ((e.labor || "").trim()) vorschlaege.add("labor");
      if ((e.erkennungsmerkmal || []).length) vorschlaege.add("erkennungsmerkmal");
    }
    content.setAttribute("aria-busy", "false"); render(); await tip();
  });
})();
