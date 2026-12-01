// Step 3 puts every setting that belongs to exactly ONE page into the column beside that page
// (.seiten-zeile__spalte, CSS block "Seite mit Spalte"):
//   - table page: "Nächste Tabellenseite ansehen", "Ab dieser Seite andere Spalten" (+ its explanation)
//   - graphic page: "Als Bild an Claude geben" (+ why)
//   - graphic given as image: "+ Abdeckung hinzufügen", "Nicht als Bild an Claude geben" (+ why)
//   - text page: "zweispaltig" (+ explanation)
// Template-wide settings stay below the page: red-values switch, "+ Linie einfügen", column lines and labels,
// header/footer lines (step 2), "Als Vorlage speichern" / "Nur für diesen Bericht" (step 5).
// A sample report ("muster" in the assistant answer) hides "Nur für diesen Bericht".
// Pure helpers are also executed by the Node tests.
// <wizard-helfer>
const WZ_ROLES = [["parameter", "Parameter"], ["wert", "Wert"], ["einheit", "Einheit"],
  ["referenz", "Referenz"], ["flag", "Markierung (+/-)"], ["vorwert", "Vorwert"],
  ["hinweis", "Hinweis (Text)"], ["ignorieren", "weglassen"]];
function streifenTeilen(streifen, seite, y) {
  return streifen.flatMap((s) => s.seite === seite && y > s.y_von + .005 && y < s.y_bis - .005
    ? [{ ...s, y_bis: y }, { seite, y_von: y, y_bis: s.y_bis, etikett: "text" }] : [{ ...s }]);
}
function streifenLinieLoeschen(streifen, seite, y) {
  const result = streifen.map((s) => ({ ...s }));
  const k = result.findIndex((s) => s.seite === seite && Math.abs(s.y_von - y) < .0001);
  if (k > 0 && result[k - 1].seite === seite) {
    result[k - 1].y_bis = result[k].y_bis;
    result.splice(k, 1);
  }
  return result;
}
function abschnitte(streifen) {
  const result = [];
  let table = 0;
  [...streifen].sort((a, b) => a.seite - b.seite || a.y_von - b.y_von).forEach((s) => {
    let last = result[result.length - 1];
    if (!last || last.etikett !== s.etikett || s.neu) {
      last = { etikett: s.etikett, streifen: [], tabelle: s.etikett === "tabellen" ? table++ : null };
      result.push(last);
    }
    last.streifen.push({ ...s });
  });
  return result;
}
function spaltenEtikett(k, rolle) {
  const label = WZ_ROLES.find(([r]) => r === rolle);
  return label ? `${k + 1} · ${label[1]} ▾` : `Spalte ${k + 1} ▾`;
}
function offeneSpalten(tabellen) {
  return tabellen.flatMap((t, i) => (t.rollen || []).flatMap((r, k) => r == null || r === "" ? [[i, k]] : []));
}
// A cover is dragged out between two points (page fractions); a tap or a sliver makes none.
function abdeckungNeu(abdeckungen, a, b) {
  const c = (v) => Math.max(0, Math.min(1, v));
  const r = [c(Math.min(a.x, b.x)), c(Math.min(a.y, b.y)), c(Math.max(a.x, b.x)), c(Math.max(a.y, b.y))];
  return r[2] - r[0] < .01 || r[3] - r[1] < .01 ? abdeckungen : [...abdeckungen, r];
}
// A cover moved by (dx, dy) page fractions; size is kept, the cover stays on the sheet.
function abdeckungVerschieben(abdeckungen, k, dx, dy) {
  return abdeckungen.map((r, j) => {
    if (j !== k) return r;
    const w = r[2] - r[0], h = r[3] - r[1];
    const x = Math.max(0, Math.min(1 - w, r[0] + dx)), y = Math.max(0, Math.min(1 - h, r[1] + dy));
    return [x, y, x + w, y + h].map((v) => Math.round(v * 10000) / 10000);
  });
}
// Two-column text on: the suggested split line, else the middle; off: no split line.
function trennerUmschalten(eintrag, an) {
  return { ...eintrag, spalten_trenner: an ? eintrag.spalten_trenner ?? eintrag.vorschlag ?? .5 : null };
}
function grenzeLoeschen(grenzen, rollen, k) {
  const g = [...grenzen].sort((a, b) => a - b), r = [...rollen];
  if (Number.isInteger(k) && k > 0 && k < g.length - 1) {
    const merged = r[k - 1] === "ignorieren" ? r[k] : r[k - 1];
    r.splice(k - 1, 2, merged ?? null);
    g.splice(k, 1);
  }
  return { grenzen: g, rollen: r };
}
function grenzeEinfuegen(grenzen, rollen, x) {
  const g = [...grenzen].sort((a, b) => a - b), r = [...rollen];
  if (!Number.isFinite(x) || x < 0 || x > 1 || g.some((v) => Math.abs(v - x) < .005))
    return { grenzen: g, rollen: r };
  let k = g.findIndex((v) => v > x);
  if (k < 0) k = g.length;
  if (r.length) r.splice(k === 0 ? 0 : k, 0, "ignorieren");
  g.splice(k, 0, x);
  return { grenzen: g, rollen: r };
}
// Lower edge of a letterhead strip at the top of page 1: the page-1 header line belongs there.
function briefkopfKante(streifen) {
  const s = streifen.find((x) => x.seite === 0 && x.y_von === 0);
  return s && s.etikett === "briefkopf" && s.y_bis < 1 ? s.y_bis : null;
}
// Follow page `seite` switches between "with header line" and "without header" (nothing cut at the top).
function kopfSeiteUmschalten(kopf, seite) {
  const ohne = kopf.folge_ohne_kopf || [];
  const neu = ohne.includes(seite) ? ohne.filter((n) => n !== seite) : [...ohne, seite].sort((a, b) => a - b);
  return { ...kopf, folge: ohne.includes(seite) ? kopf.folge ?? 0 : kopf.folge, folge_ohne_kopf: neu };
}
// A line dragged to the edge of the sheet means "no header / no footer here".
function randEinrasten(y) {
  return y < .01 ? 0 : y > .99 ? 1 : y;
}
// Step 4: the way out of each date field, in the task box (never below the page).
const WZ_AUSWEG = { probendatum: "Kein Probendatum im Bericht", geburtsdatum: "Dieses Labor druckt kein Geburtsdatum",
  befunddatum: "Steht nicht im Bericht" };
// Fields whose deviation the user confirmed while tapping ("felder_geprueft"); art null drops the entry.
function feldGeprueft(geprueft, rolle, art) {
  const neu = { ...(geprueft && typeof geprueft === "object" ? geprueft : {}) };
  if (art) neu[rolle] = art; else delete neu[rolle];
  return neu;
}
// What the tap check says: the first finding decides the window; no finding = the tap fits.
function tippErgebnis(antwort) {
  const p = ((antwort && antwort.pruefungen) || [])[0];
  return p && p.art ? p.art : "ok";
}
// </wizard-helfer>

(function () {
  "use strict";
  const root = document.getElementById("wizard");
  if (!root) return;
  const $ = (id) => document.getElementById(id);
  const content = $("wz-inhalt"), errors = $("wz-fehler");
  const id = root.dataset.dokument, api = `/api/dokumente/${id}/assistent`;
  const doc = `/dokumente/${id}`;
  const labels = [["briefkopf", "Briefkopf"], ["tabellen", "Tabellen"], ["text", "Erklärtext"],
    ["grafik", "Grafik"], ["weg", "Weg"]];
  const titles = ["Seiten einteilen", "Patientendaten wegschneiden", "Tabellen bestätigen",
    "Daten antippen", "Prüfen und speichern"];
  // Step 4 asks for the dates in this order; all but the sample date may be missing in a report.
  const FIELDS = ["probendatum", "geburtsdatum", "befunddatum"];
  const FIELD_NAMES = { probendatum: "Probendatum", geburtsdatum: "Geburtsdatum", befunddatum: "Befunddatum" };
  const FIELD_HEADINGS = {
    probendatum: "Tippe auf das Datum, an dem die Probe genommen wurde. Es geht an Claude.",
    geburtsdatum: "Tippe auf das Geburtsdatum. Es geht nie an Claude – die App prüft damit nur, ob der Bericht zur richtigen Person gehört.",
    befunddatum: "Tippe auf das Befunddatum (Datum des Berichts, oft „Ausgang“ oder „Befund vom“). Es geht an Claude.",
  };
  let data, e, step = 1, reached = 1, mixed = null, field = "probendatum", fieldPage = 0;
  let busy = false, pickFeature = false, previewValid = false, briefkopfSync = null;
  let frameSequence = 0;
  const changed = new Map(), pageOffsets = new Map();
  // Jump from a check card: which step/page/spot to show, and the open template cards of the last check.
  let jump = null, openTemplate = [], frameList = [], saveButton = null, saveHint = null, draftOff = false;
  const DRAFT_KEY = `labor-app.entwurf.${id}`;
  const JUMP_HINT = "Deine Einstellungen bleiben erhalten. Wenn du fertig bist: Weiter bis Schritt 5.";
  // The draft lives in this browser tab only (sessionStorage); every access may fail and must never stop the wizard.
  function saveDraft() {
    if (draftOff || !e) return;
    try { sessionStorage.setItem(DRAFT_KEY, JSON.stringify(e)); } catch { /* storage blocked: no draft */ }
  }
  function readDraft() {
    try {
      const draft = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || "null");
      return draft && typeof draft === "object" && Array.isArray(draft.streifen) && draft.kopf ? draft : null;
    } catch { return null; }
  }
  function dropDraft() {
    draftOff = true;
    try { sessionStorage.removeItem(DRAFT_KEY); } catch { /* storage blocked */ }
  }
  function parseStelle(text) {
    const n = String(text || "").replace(/^\[|\]$/g, "").split(",").map(Number);
    return n.length === 4 && n.every(Number.isFinite) ? n : null;
  }
  // Show the page of the spot: table step opens the right table page, date step the right page.
  function focusPage(schritt, seite) {
    if (!Number.isInteger(seite) || seite < 0) return;
    if (schritt === 4) fieldPage = Math.min(seite, data.seiten.length - 1);
    if (schritt === 3) tables().forEach((a) => {
      const k = a.streifen.findIndex((s) => s.seite === seite);
      if (k >= 0) pageOffsets.set(key(a), k);
    });
  }
  function markJump() {
    const bar = $("wz-hinweis");
    if (bar) { bar.textContent = jump && step < 5 ? JUMP_HINT : ""; bar.hidden = !(jump && step < 5); }
    if (!jump || jump.schritt !== step || !jump.stelle) return;
    const frame = frameList.find((f) => f.dataset.seite === String(jump.seite));
    if (!frame) return;
    const [x0, y0, x1, y1] = jump.stelle, mark = el("div", undefined, "wz-stelle");
    mark.setAttribute("aria-label", "Markierte Stelle");
    Object.assign(mark.style, { left: `${x0 * 100}%`, top: `${y0 * 100}%`,
      width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%` });
    frame.append(mark);
  }
  function jumpTo(schritt, seite, stelle, regel) {
    const wanted = FIELDS.find((f) => String(regel || "").includes(f));
    jump = { schritt, seite: Number.isInteger(seite) ? seite : null, stelle, field: wanted };
    focusPage(schritt, jump.seite);
    return go(schritt);
  }
  function updateSave() {
    const blocked = openTemplate.length > 0;
    if (saveButton) saveButton.disabled = !!data.freigegeben || blocked;
    if (saveHint) {
      saveHint.hidden = !blocked;
      saveHint.textContent = blocked
        ? `Noch ${openTemplate.length} offene${openTemplate.length === 1 ? "r Prüfpunkt" : " Prüfpunkte"} der Vorlage. `
          + "Warum: Die Vorlage gilt für alle künftigen Berichte dieses Labors – ein offener Punkt käme jedes Mal wieder. "
          + "Löse ihn mit „Passt so“ oder über den Knopf zur Stelle."
        : "";
    }
  }
  function onFundClick(event) {
    const b = event.target.closest?.("[data-aktion]");
    if (!b || busy) return;
    const d = b.dataset;
    if (d.aktion === "akzeptieren" && d.regel) {
      event.preventDefault?.();
      run(async () => {
        // The rule counts only once the check succeeded: a failed check must not leave it half accepted.
        const before = e.akzeptiert;
        e.akzeptiert = [...(Array.isArray(before) ? before : [])];
        if (!e.akzeptiert.includes(d.regel)) e.akzeptiert.push(d.regel);
        try { await check(); } catch (error) { e.akzeptiert = before; throw error; }
        b.disabled = true;
        (b.closest("li") || b.parent)?.append(el("p", "Passt so", "wz-passt"));
        saveDraft();
      });
    } else if (d.aktion === "sprung") {
      event.preventDefault?.();
      const seite = d.seite === "" || d.seite === undefined ? null : Number(d.seite);
      run(() => jumpTo(Number(d.schritt), seite, parseStelle(d.bbox), d.regel));
    }
  }
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const button = (text, action, cls = "wz-knopf") => {
    const b = el("button", text, cls);
    b.type = "button";
    b.addEventListener("click", () => run(action));
    return b;
  };
  function uiText(text) {
    return String(text).replace(/Bereiche/g, "Abschnitte").replace(/Bereich/g, "Abschnitt")
      .replace(/Anker/g, "Beschriftung").replace(/Signatur/g, "Erkennungsmerkmal")
      .replace(/Boxen/g, "Texte").replace(/Box/g, "Text").replace(/Rollen/g, "Bedeutungen")
      .replace(/Rolle/g, "Bedeutung").replace(/ignorieren/g, "weglassen");
  }
  function messages(items) {
    errors.replaceChildren();
    for (const item of items) {
      const p = el("p", uiText(typeof item === "string" ? item : item.text));
      if (item.schritt) {
        const link = el("a", `Zurück zu Schritt ${item.schritt}`);
        link.href = `?schritt=${item.schritt}`;
        link.addEventListener("click", (event) => { event.preventDefault(); run(() => go(item.schritt)); });
        p.append(" ", link);
      }
      errors.append(p);
    }
    errors.hidden = !items.length;
  }
  // After a step change the new heading sits at the top: go there (smoothly unless the system asks for less motion).
  // Done once the content is released, since an inert heading cannot take focus.
  let toTop = false;
  function showTop() {
    let still = true;
    try { still = window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch { /* no media queries */ }
    root.scrollIntoView?.({ behavior: still ? "auto" : "smooth", block: "start" });
    content.querySelector("h2")?.focus({ preventScroll: true });
  }
  async function run(action) {
    if (busy) return;
    busy = true;
    root.setAttribute("aria-busy", "true");
    // Inert also prevents edits while the server is checking this exact state.
    content.inert = true;
    $("wz-weiter").disabled = true;
    $("wz-zurueck").disabled = true;
    try { await action(); }
    catch (err) { messages(err.items || ["Das hat nicht geklappt. Bitte versuche es erneut."]); }
    finally {
      busy = false;
      content.inert = false;
      root.setAttribute("aria-busy", "false");
      navigation();
      if (toTop) { toTop = false; showTop(); }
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
      err.items = Array.isArray(result.fehler) ? result.fehler : [result.fehler || "Bitte prüfe deine Eingaben."];
      throw err;
    }
    return result;
  }
  const tables = () => abschnitte(e.streifen).filter((a) => a.etikett === "tabellen");
  const textAreas = () => abschnitte(e.streifen).filter((a) => a.etikett === "text");
  // Step 3 also shows graphics (offer them as image) and two-column switches where the app has a suggestion.
  const stepThreeNeeded = () => tables().length > 0 || e.streifen.some((s) => s.etikett === "grafik") ||
    textAreas().some((_, j) => { const t = (e.texte || [])[j]; return t && (t.spalten_trenner != null || t.vorschlag != null); });
  const splitChecked = new Set();
  const topOf = (seite) => seite === 0 ? e.kopf.erste : (e.kopf.folge_ohne_kopf || []).includes(seite) ? 0 : e.kopf.folge;
  const key = (a) => `${a.streifen[0].seite}:${a.streifen[0].y_von}`;
  function edited(i) { changed.set(key(tables()[i]), structuredClone(e.tabellen[i])); previewValid = false; }
  async function columns() {
    if (!tables().length) { e.tabellen = []; return; }
    const result = await request("/spalten", { einteilung: e });
    const proposed = tables().map((a, i) => structuredClone(changed.get(key(a)) || result.tabellen[i]));
    if (proposed.some((t) => !t)) throw new Error("Missing column proposal");
    e.tabellen = proposed;
  }
  function navigation() {
    if (!e) return;
    $("wz-zurueck").disabled = busy || step === 1;
    $("wz-weiter").hidden = step === 5;
    $("wz-weiter").disabled = busy || (step === 1 && !e.streifen.some((s) => ["tabellen", "text"].includes(s.etikett)));
    $("wz-schritte").replaceChildren(...titles.map((t, i) => {
      const n = i + 1, skipped = n === 3 && !stepThreeNeeded();
      const b = button(`${n} ${t}${skipped ? " (entfällt)" : ""}`, () => go(n));
      b.disabled = busy || n > reached || skipped;
      if (n === step) b.setAttribute("aria-current", "step");
      return b;
    }));
  }
  // The task of the moment, set apart so it is never missed.
  function heading(text, label = "Deine Aufgabe") {
    const box = el("div", undefined, "wz-aufgabe");
    const h = el("h2", text);
    h.tabIndex = -1;
    box.append(el("p", label, "wz-aufgabe-label"), h);
    content.append(box);
    return box;
  }
  function menu(anchor, options, select) {
    const old = content.querySelector(".wz-menu");
    if (old) old.remove();
    const pop = el("div", undefined, "wz-menu");
    pop.setAttribute("role", "group");
    pop.setAttribute("aria-label", "Auswahl");
    options.forEach(([value, text]) => pop.append(button(text, () => { pop.remove(); return select(value); })));
    pop.append(button("Schließen", () => { pop.remove(); anchor.focus(); }));
    anchor.after(pop);
    pop.addEventListener("keydown", (event) => { if (event.key === "Escape") { pop.remove(); anchor.focus(); } });
    // The request wrapper releases inert before moving focus into the menu.
    setTimeout(() => pop.firstElementChild?.focus(), 0);
  }
  function page(index, parent = content) {
    const frame = el("div", undefined, "wz-seite");
    frame.dataset.sequence = String(frameSequence++);
    frame.dataset.seite = String(index);
    frameList.push(frame);
    const img = el("img");
    img.src = data.seiten[index].bild;
    img.alt = `Seite ${index + 1}`;
    img.draggable = false;
    frame.append(img);
    parent.append(frame);
    return frame;
  }
  // A page with its column beside it; returns the frame and the column for the settings of this one page.
  function pageWithColumn(index) {
    const row = el("div", undefined, "seiten-zeile");
    const side = el("div", undefined, "seiten-zeile__seite"), column = el("aside", undefined, "seiten-zeile__spalte");
    row.append(side, column); content.append(row);
    return { frame: page(index, side), column };
  }
  const clamp = (v, min = 0, max = 1) => Math.max(min, Math.min(max, v));
  function point(event, frame, vertical) {
    const r = frame.getBoundingClientRect();
    return clamp(vertical ? (event.clientX - r.left) / r.width : (event.clientY - r.top) / r.height);
  }
  function line(frame, value, vertical, name, update, remove, min = 0, max = 1) {
    const b = button(name, () => {}, `wz-linie ${vertical ? "wz-senkrecht" : "wz-waagrecht"}`);
    b.id = `wz-linie-${frame.dataset.sequence}-${name.replace(/\s/g, "-")}`;
    b.setAttribute("aria-label", name);
    // Visible tag on horizontal lines; the arrow points to the part that is cut off.
    const tags = { Briefkopf: "▲ Briefkopf – darüber weg", Kopfzeile: "▲ Kopfzeile – darüber weg",
      "Fußzeile": "▼ Fußzeile – darunter weg" };
    if (!vertical) { b.dataset.etikett = tags[name] || name; if (name === "Fußzeile") b.classList.add("wz-etikett-oben"); }
    b.setAttribute("role", "slider");
    b.setAttribute("aria-orientation", vertical ? "horizontal" : "vertical");
    b.setAttribute("aria-valuemin", String(Math.round(min * 100)));
    b.setAttribute("aria-valuemax", String(Math.round(max * 100)));
    const place = () => {
      b.style[vertical ? "left" : "top"] = `${value * 100}%`;
      b.setAttribute("aria-valuenow", String(Math.round(value * 100)));
    };
    place();
    b.addEventListener("pointerdown", (event) => {
      if (busy) return;
      event.preventDefault(); event.stopPropagation(); b.setPointerCapture(event.pointerId);
    });
    b.addEventListener("pointermove", (event) => {
      if (!b.hasPointerCapture(event.pointerId)) return;
      value = clamp(point(event, frame, vertical), min, max); place();
    });
    b.addEventListener("pointerup", (event) => {
      if (!b.hasPointerCapture(event.pointerId)) return;
      value = clamp(point(event, frame, vertical), min, max);
      b.releasePointerCapture(event.pointerId);
      run(() => update(value));
    });
    b.addEventListener("keydown", (event) => {
      if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) return;
      event.preventDefault();
      value = clamp(value + (["ArrowRight", "ArrowDown"].includes(event.key) ? .005 : -.005), min, max);
      place(); run(() => update(value)).then(() => $(b.id)?.focus());
    });
    frame.append(b);
    if (remove) {
      const x = button("×", remove, `wz-loeschen ${vertical ? "wz-loeschen-spalte" : "wz-loeschen-streifen"}`);
      x.setAttribute("aria-label", `${name} löschen`);
      x.style[vertical ? "left" : "top"] = `${value * 100}%`;
      frame.append(x);
    }
  }
  function stepOne() {
    heading("Was steht auf welcher Seite? Tippe auf ein Etikett, wenn es nicht stimmt.");
    const grid = el("div", undefined, "wz-raster"); content.append(grid);
    data.seiten.forEach((_, i) => {
      const card = el("article", undefined, "wz-karte"); grid.append(card);
      page(i, card);
      const strips = e.streifen.filter((s) => s.seite === i);
      const name = strips.length > 1 ? "Gemischt" : labels.find(([v]) => v === strips[0]?.etikett)?.[1];
      const b = button(`Seite ${i + 1} · ${name} ▾`, () => menu(b, [...labels, ["gemischt", "Gemischt"]], (v) => {
        previewValid = false;
        if (v === "gemischt") {
          mixed = i;
          if (strips.length === 1) e.streifen = streifenTeilen(e.streifen, i, .5);
        } else {
          e.streifen = e.streifen.filter((s) => s.seite !== i);
          for (const [k, c] of [...changed]) if (c.typ === "bild" && k.startsWith(`${i}:`)) changed.delete(k);
          e.streifen.push({ seite: i, y_von: 0, y_bis: 1, etikett: v });
          e.streifen.sort((a, c) => a.seite - c.seite || a.y_von - c.y_von);
          mixed = null;
        }
        render();
      }));
      card.append(b);
      if (strips.length > 1) card.append(button("Trennlinien ändern", () => { mixed = i; render(); }));
    });
    if (mixed !== null) {
      const i = mixed;
      content.append(el("h3", `Seite ${i + 1} wechselt. Zieh eine Linie, wo etwas Neues beginnt.`));
      const frame = page(i);
      const strips = e.streifen.filter((s) => s.seite === i);
      frame.addEventListener("click", (event) => {
        if (event.target !== frame && event.target.tagName !== "IMG") return;
        e.streifen = streifenTeilen(e.streifen, i, point(event, frame, false)); previewValid = false; render();
      });
      strips.forEach((s, k) => {
        const label = labels.find(([v]) => v === s.etikett)[1];
        const b = button(label + " ▾", () => menu(b, labels, (v) => {
          s.etikett = v; previewValid = false; render();
        }), "wz-streifen-etikett");
        b.style.top = `${(s.y_von + s.y_bis) * 50}%`; frame.append(b);
        if (k) line(frame, s.y_von, false, "Trennlinie", (y) => {
          const oldKey = `${i}:${s.y_von}`, newKey = `${i}:${y}`;
          if (changed.has(oldKey)) { changed.set(newKey, changed.get(oldKey)); changed.delete(oldKey); }
          strips[k - 1].y_bis = y; s.y_von = y; previewValid = false; render();
        }, () => { e.streifen = streifenLinieLoeschen(e.streifen, i, s.y_von); previewValid = false; render(); },
        strips[k - 1].y_von + .01, s.y_bis - .01);
      });
      content.append(button("Fertig", () => { mixed = null; render(); }));
    }
  }
  function stepTwo() {
    heading("Schneide Briefkopf, Kopfzeile und Fußzeile weg. Was außerhalb der Linien liegt, geht nicht an Claude.");
    const grid = el("div", undefined, "wz-nebeneinander"); content.append(grid);
    const without = e.kopf.folge_ohne_kopf || [];
    // Prefer a follow page with content; a graphic or advert page with the patient header still needs the line.
    const withHead = data.seiten.map((_, i) => i).filter((i) => i > 0 && !without.includes(i));
    const following = withHead.find((i) => e.streifen.some((s) => s.seite === i && ["tabellen", "text"].includes(s.etikett)))
      ?? withHead[0] ?? -1;
    const setFooter = (y) => { e.fuss = randEinrasten(y); previewValid = false; render(); };
    function footer(frame, card) {
      // The footer line applies to every page; show it wherever a page is shown.
      line(frame, e.fuss ?? 1, false, "Fußzeile", setFooter, null, Math.max(e.kopf.erste || 0, e.kopf.folge || 0) + .01, 1);
      if ((e.fuss ?? 1) >= 1) card.append(el("p", "Keine Fußzeile: unten wird nichts weggeschnitten.", "klein"));
    }
    function example(i, type, title, name, hint) {
      const card = el("article", undefined, "wz-karte"); grid.append(card);
      card.append(el("h3", title), el("p", hint, "klein"));
      const frame = page(i, card);
      const set = (y) => { e.kopf[type] = clamp(randEinrasten(y), 0, (e.fuss ?? 1) - .01); previewValid = false; render(); };
      // No line yet = nothing cut: show it at the top edge, where "no header" lives.
      line(frame, e.kopf[type] ?? 0, false, name, set, null, 0, (e.fuss ?? 1) - .01);
      frame.addEventListener("click", (event) => { if (event.target.tagName === "IMG") set(point(event, frame, false)); });
      if (!e.kopf[type]) card.append(el("p", `Kein${type === "erste" ? "" : "e"} ${name}: oben wird nichts weggeschnitten.`, "klein"));
      else if (type === "erste" && briefkopfSync != null && e.kopf.erste === briefkopfSync) {
        card.append(el("p", "Vorgeschlagen aus deinem Briefkopf in Schritt 1.", "klein"));
      }
      footer(frame, card);
    }
    example(0, "erste", "Seite 1", "Briefkopf",
      "Zieh die Linie Briefkopf unter den Namen der Person. Gilt nur für Seite 1.");
    if (following > 0) example(following, "folge", "Folgeseiten", "Kopfzeile",
      "Zieh die Linie Kopfzeile unter den Seitenkopf. Gilt für alle Folgeseiten.");
    content.append(el("p", "Die Fußzeile gilt für alle Seiten: Zieh sie über die Adresse des Labors. "
      + "Keine Kopf- oder Fußzeile? Zieh die Linie ganz an den Blattrand."));
    if (without.length) {
      const card = el("article", undefined, "wz-karte"); grid.append(card);
      card.append(el("h3", "Folgeseite ohne Kopf"), el("p", "Hier steht kein Patientenkopf – hier wird nichts weggeschnitten"));
      const frame = page(without[0], card);
      footer(frame, card);
    }
    if (data.seiten.length > 1) {
      // Headers often appear on some follow pages only (e.g. every second page): decide per page.
      content.append(el("h3", "Welche Folgeseiten haben eine Kopfzeile?"),
        el("p", "Tippe auf eine Seite, um zwischen „mit Kopfzeile“ und „ohne Kopfzeile“ zu wechseln. "
          + "Auf Seiten ohne Kopfzeile wird oben nichts weggeschnitten.", "klein"));
      const pages = el("div", undefined, "wz-raster wz-kopfseiten"); content.append(pages);
      data.seiten.forEach((_, i) => {
        if (i === 0) return;
        const card = el("article", undefined, "wz-karte"); pages.append(card);
        page(i, card);
        const has = !without.includes(i);
        const b = button(`Seite ${i + 1} · ${has ? "mit Kopfzeile" : "ohne Kopfzeile"}`, () => {
          e.kopf = kopfSeiteUmschalten(e.kopf, i); previewValid = false; render();
        }, has ? "wz-knopf" : "wz-knopf zweitrangig");
        b.setAttribute("aria-pressed", String(has));
        card.append(b);
      });
    }
  }
  function stepThree() {
    readingBoxes.length = 0;
    heading("Stimmen die Spalten? Zieh eine Linie, wenn sie falsch sitzt. Tippe auf ein Etikett, um die Bedeutung zu ändern.");
    redSwitch();
    tables().forEach((a, i) => {
      const t = e.tabellen[i];
      if (t.typ === "bild") { imageArea(a, i, t); return; }
      const offset = Math.min(pageOffsets.get(key(a)) || 0, a.streifen.length - 1);
      const s = a.streifen[offset];
      content.append(el("h3", `Tabelle ${i + 1} · Seite ${s.seite + 1}`));
      (t.hinweise || []).forEach((h) => content.append(el("p", uiText(h.text || h))));
      const { frame, column } = pageWithColumn(s.seite);
      frame.className += " wz-mit-etiketten";
      const top = Math.max(s.y_von, topOf(s.seite) || 0);
      const update = (v) => { Object.assign(t, v); edited(i); render(); };
      t.grenzen.forEach((x, k) => line(frame, x, true, `Spaltenlinie ${k + 1}`, (v) => {
        t.grenzen[k] = v; edited(i); render();
      }, k > 0 && k < t.grenzen.length - 1 ? () => update(grenzeLoeschen(t.grenzen, t.rollen, k)) : null,
      k ? t.grenzen[k - 1] + .006 : 0, k < t.grenzen.length - 1 ? t.grenzen[k + 1] - .006 : 1));
      t.rollen.forEach((r, k) => {
        const anchor = el("div", undefined, "wz-spalten-anker");
        anchor.style.left = `${(t.grenzen[k] + t.grenzen[k + 1]) * 50}%`;
        // Right above the table start: that strip is cut away anyway, so the label never hides a value.
        anchor.style.top = `${top * 100}%`;
        const b = button(spaltenEtikett(k, r), () => menu(b, WZ_ROLES, (v) => {
          t.rollen[k] = v; edited(i); render();
        }), "wz-spalten-etikett");
        b.id = `wz-spalte-${i}-${k}`;
        anchor.append(b); frame.append(anchor);
      });
      frame.addEventListener("dblclick", (event) => {
        if (event.target.tagName === "IMG") update(grenzeEinfuegen(t.grenzen, t.rollen, point(event, frame, true)));
      });
      let lastTap = 0;
      frame.addEventListener("pointerup", (event) => {
        if (event.pointerType !== "touch" || event.target.tagName !== "IMG") return;
        const now = Date.now();
        if (now - lastTap < 350) { update(grenzeEinfuegen(t.grenzen, t.rollen, point(event, frame, true))); lastTap = 0; }
        else lastTap = now;
      });
      const actions = el("div", undefined, "wz-aktionen"); content.append(actions);
      actions.append(button("+ Linie einfügen", () => {
        let k = 0;
        t.rollen.forEach((_, j) => { if (t.grenzen[j + 1] - t.grenzen[j] > t.grenzen[k + 1] - t.grenzen[k]) k = j; });
        update(grenzeEinfuegen(t.grenzen, t.rollen, (t.grenzen[k] + t.grenzen[k + 1]) / 2));
      }));
      const pageActions = el("div", undefined, "wz-aktionen");
      const next = button("Nächste Tabellenseite ansehen", () => {
        pageOffsets.set(key(a), (offset + 1) % a.streifen.length); render();
      });
      next.disabled = a.streifen.length < 2; pageActions.append(next);
      const split = button("Ab dieser Seite andere Spalten", async () => {
        const original = e.streifen.find((v) => v.seite === s.seite && v.y_von === s.y_von);
        const previous = original.neu;
        original.neu = true; previewValid = false;
        try { await columns(); }
        catch (err) {
          if (previous === undefined) delete original.neu;
          else original.neu = previous;
          throw err;
        }
        render();
      });
      split.disabled = offset === 0; pageActions.append(split);
      column.append(pageActions, el("p", "„Ab dieser Seite andere Spalten“: Die Tabelle bekommt ab hier eigene Spaltenlinien. Nimm "
        + "das, wenn die Spalten auf dieser Seite anders sitzen als vorher. Sonst landet z. B. die Einheit beim Wert.", "klein"));
      const parameter = t.rollen.filter((r) => r === "parameter").length;
      const value = t.rollen.filter((r) => r === "wert").length;
      if (parameter !== 1 || value !== 1) content.append(el("p", "Wähle genau einmal Parameter und genau einmal Wert.", "wz-fehler"));
      content.append(el("p", "Grafiken wie Balken oder Ampeln liest die App nicht – sie gehen nicht an Claude. Entscheidend "
        + "sind Wert und Referenz als Zahl. Eine leere Einheit ist richtig, wenn im Bericht keine steht.", "klein"));
      const reading = el("div", undefined, "wz-lesart"); content.append(reading);
      readingBoxes[i] = reading;
    });
    graphicCards();
    textSwitches();
    readTables();
  }
  function redSwitch() {
    const label = el("label", undefined, "haken"), box = el("input");
    box.type = "checkbox"; box.id = "wz-rot"; box.checked = e.rot_als_markierung !== false;
    box.addEventListener("change", () => { e.rot_als_markierung = box.checked; previewValid = false; saveDraft(); });
    label.append(box, el("span", " Rot gedruckte Werte als auffällig markieren"));
    content.append(label, el("p", "Warum: Viele Labore drucken Werte außerhalb des Bereichs rot. Die App liest die Farbe "
      + "und gibt Claude nur das feste Wort „auffällig“ – keinen Text aus dem Bericht.", "klein"));
  }
  const stripKey = (s) => `${s.seite}:${s.y_von}`;
  function asImage(s) {
    const sorted = [...e.streifen].sort((a, b) => a.seite - b.seite || a.y_von - b.y_von);
    const next = sorted[sorted.indexOf(s) + 1];
    // Own section: neither the strip before nor the one after may merge with it.
    if (next && next.etikett === "tabellen") next.neu = true;
    s.etikett = "tabellen"; s.neu = true;
    const hint = (e.grafik_vorschlaege || []).find((g) => g.seite === s.seite && Math.abs(g.y_von - s.y_von) < .0001);
    const entry = { typ: "bild", grenzen: hint && hint.grenzen && hint.grenzen.length === 2 ? [...hint.grenzen] : [0, 1],
      nur_seite: s.seite, abdeckungen: [] };
    e.tabellen.splice(tables().findIndex((a) => key(a) === stripKey(s)), 0, entry);
    changed.set(stripKey(s), structuredClone(entry));
    previewValid = false;
  }
  function notAsImage(copy, i) {
    const s = e.streifen.find((x) => stripKey(x) === stripKey(copy));  // sections hold copies of the strips
    s.etikett = "grafik"; delete s.neu;
    e.tabellen.splice(i, 1);
    changed.delete(stripKey(s));
    previewValid = false;
  }
  // A graphic area not given to Claude: offer it as an image.
  function graphicCards() {
    e.streifen.filter((s) => s.etikett === "grafik").forEach((s) => {
      content.append(el("h3", `Grafik · Seite ${s.seite + 1}`));
      const { frame, column } = pageWithColumn(s.seite), top = Math.max(s.y_von, topOf(s.seite) || 0);
      const box = el("div", undefined, "wz-bild-rahmen wz-bild-vorschlag");
      Object.assign(box.style, { left: "0%", width: "100%", top: `${top * 100}%`, height: `${(s.y_bis - top) * 100}%` });
      frame.append(box);
      column.append(el("p", "Diese Grafik geht nicht an Claude.", "klein"));
      const actions = el("div", undefined, "wz-aktionen"); column.append(actions);
      actions.append(button("Als Bild an Claude geben", () => { asImage(s); render(); }));
      column.append(el("p", "Warum: Claude sieht dann die Grafik, die App prüft sie vorher auf Namen.", "klein"));
    });
  }
  // A graphic area given to Claude as an image: frame (left/right), covers (rectangles dragged over names).
  function imageArea(a, i, t) {
    const s = a.streifen[0], top = Math.max(s.y_von, topOf(s.seite) || 0);
    t.abdeckungen = Array.isArray(t.abdeckungen) ? t.abdeckungen : [];
    content.append(el("h3", `Grafik als Bild · Seite ${s.seite + 1}`),
      el("p", "Der Rahmen zeigt, was an Claude geht. Zieh über Namen oder Nummern in der Grafik ein Rechteck: "
        + "Es wird weiß.", "klein"));
    const { frame, column } = pageWithColumn(s.seite);
    frame.className += " wz-mit-etiketten wz-zeichnen";
    const box = el("div", undefined, "wz-bild-rahmen");
    Object.assign(box.style, { left: `${t.grenzen[0] * 100}%`, width: `${(t.grenzen[1] - t.grenzen[0]) * 100}%`,
      top: `${top * 100}%`, height: `${(s.y_bis - top) * 100}%` });
    frame.append(box);
    const update = (v) => { Object.assign(t, v); edited(i); render(); };
    line(frame, t.grenzen[0], true, "Grafik links", (v) => update({ grenzen: [v, t.grenzen[1]] }), null, 0, t.grenzen[1] - .02);
    line(frame, t.grenzen[1], true, "Grafik rechts", (v) => update({ grenzen: [t.grenzen[0], v] }), null, t.grenzen[0] + .02, 1);
    let moving = null;
    t.abdeckungen.forEach((r, k) => {
      const cover = el("div", undefined, "wz-abdeckung");
      Object.assign(cover.style, { left: `${r[0] * 100}%`, top: `${r[1] * 100}%`,
        width: `${(r[2] - r[0]) * 100}%`, height: `${(r[3] - r[1]) * 100}%` });
      const x = button("×", () => update({ abdeckungen: t.abdeckungen.filter((_, j) => j !== k) }),
        "wz-loeschen wz-loeschen-abdeckung");
      x.setAttribute("aria-label", `Abdeckung ${k + 1} löschen`);
      x.style.left = `${r[2] * 100}%`; x.style.top = `${r[1] * 100}%`;
      // A cover is moved by dragging it; the pointer-up of the frame ends the drag.
      cover.addEventListener("pointerdown", (event) => {
        if (busy) return;
        event.preventDefault?.();
        moving = { k, x: point(event, frame, true), y: point(event, frame, false) };
      });
      frame.append(cover, x);
    });
    let start = null;
    frame.addEventListener("pointerdown", (event) => {
      if (busy || event.target.tagName !== "IMG") return;
      start = { x: point(event, frame, true), y: point(event, frame, false) };
    });
    frame.addEventListener("pointerup", (event) => {
      if (moving) {
        const m = moving; moving = null;
        const dx = point(event, frame, true) - m.x, dy = point(event, frame, false) - m.y;
        if (Math.abs(dx) > .002 || Math.abs(dy) > .002) {
          run(() => update({ abdeckungen: abdeckungVerschieben(t.abdeckungen, m.k, dx, dy) }));
        }
        return;
      }
      if (!start) return;
      const from = start; start = null;
      const next = abdeckungNeu(t.abdeckungen, from, { x: point(event, frame, true), y: point(event, frame, false) });
      if (next.length !== t.abdeckungen.length) run(() => update({ abdeckungen: next }));
    });
    const actions = el("div", undefined, "wz-aktionen"); column.append(actions);
    actions.append(button("+ Abdeckung hinzufügen", () => {
      const w = t.grenzen[1] - t.grenzen[0], h = s.y_bis - top;
      update({ abdeckungen: [...t.abdeckungen, [t.grenzen[0] + w * .25, top + h * .25, t.grenzen[0] + w * .5, top + h * .4]
        .map((v) => Math.round(v * 10000) / 10000)] });
    }));
    actions.append(button("Nicht als Bild an Claude geben", () => { notAsImage(s, i); render(); }));
    column.append(el("p", "Warum: Die App liest den Text im Bild und sucht darin Name und Geburtsdatum. Findet sie etwas, "
      + "gibt sie nichts frei, bis du es abgedeckt hast.", "klein"));
  }
  // Two-column text: one split line, suggested by the app; without it the lines of both columns would run together.
  function textSwitches() {
    const areas = textAreas();
    if (!areas.length) return;
    e.texte = Array.isArray(e.texte) ? e.texte : [];
    areas.forEach((a, j) => {
      if (!e.texte[j] || typeof e.texte[j] !== "object") e.texte[j] = { spalten_trenner: null };
      const t = e.texte[j], id = key(a);
      if (!splitChecked.has(id)) {
        splitChecked.add(id);
        if (t.spalten_trenner == null && t.vorschlag != null) Object.assign(t, trennerUmschalten(t, true));
      }
      const first = a.streifen[0];
      content.append(el("h3", `Erklärtext · Seite ${first.seite + 1}`));
      const on = t.spalten_trenner != null;
      const { frame, column } = pageWithColumn(first.seite);
      const b = button("zweispaltig", () => { Object.assign(t, trennerUmschalten(t, !on)); previewValid = false; render(); },
        on ? "wz-knopf" : "wz-knopf zweitrangig");
      b.setAttribute("aria-pressed", String(on));
      column.append(b);
      column.append(el("p", on ? "Zieh die Linie zwischen die zwei Spalten. Warum: Sonst liest die App Zeilen quer über "
        + "beide Spalten und die Sätze geraten durcheinander." : "Steht der Text in einer Spalte, lass den Schalter aus.", "klein"));
      if (on) {
        line(frame, t.spalten_trenner, true, "Trennlinie Spalten", (v) => { t.spalten_trenner = v; previewValid = false; render(); },
          null, .05, .95);
      }
    });
  }
  // "How the app reads this table": the first rows exactly as they go to Claude (server runs the real extraction).
  let readingCache = { key: null, data: null }, readingPending = null;
  const readingBoxes = [];
  function fillReadings(result, failed) {
    readingBoxes.forEach((box, i) => {
      if (!box) return;
      box.replaceChildren(el("h4", "So liest die App diese Tabelle"));
      if (failed) { box.append(el("p", "Die Vorschau ist gerade nicht möglich. Schritt 5 zeigt alles.", "klein")); return; }
      if (!result) { box.append(el("p", "Wird gelesen …", "klein")); return; }
      const t = result.tabellen.find((x) => x.tabelle === i);
      if (!t) { box.append(el("p", "Diese Tabelle geht so nicht an Claude. Prüfe die Einteilung in Schritt 1.", "klein")); return; }
      if (t.hinweis) { box.append(el("p", uiText(t.hinweis), "klein")); return; }
      if (!t.zeilen.length) {
        box.append(el("p", "Die App findet hier noch keine Ergebniszeile. Prüfe Linien und Bedeutungen.", "klein")); return;
      }
      // Parameter, Wert, Einheit, Referenz always; the other columns only when this table fills them.
      const cols = result.spalten.map((name, k) => k).filter((k) => k < 4 || t.zeilen.some((z) => z[k]));
      const table = el("table", undefined, "liste wz-lesart-tabelle");
      const head = el("tr"); cols.forEach((k) => head.append(el("th", result.spalten[k])));
      const thead = el("thead"); thead.append(head); table.append(thead);
      const body = el("tbody");
      t.zeilen.forEach((z) => { const tr = el("tr"); cols.forEach((k) => tr.append(el("td", z[k] || "–"))); body.append(tr); });
      table.append(body); box.append(table);
      box.append(el("p", `Erste ${t.zeilen.length} von ${t.anzahl} Zeilen. „–“ heißt: leer, so geht es an Claude.`, "klein"));
    });
  }
  function readTables() {
    const k = JSON.stringify([e.streifen, e.kopf, e.fuss, e.tabellen]);
    if (readingCache.key === k) { fillReadings(readingCache.data); return; }
    fillReadings(null);
    if (readingPending === k) return;
    readingPending = k;
    request("/tabellen-vorschau", { einteilung: e }).then((result) => {
      readingCache = { key: k, data: result };
      if (step === 3 && readingPending === k) fillReadings(result);
    }).catch(() => { if (step === 3 && readingPending === k) fillReadings(null, true); })
      .finally(() => { if (readingPending === k) readingPending = null; });
  }
  function textChoices(index, selected, onSelect) {
    const frame = page(index);
    data.seiten[index].boxen.forEach((b) => {
      const hit = button(b.text, () => onSelect(b), "wz-text");
      hit.setAttribute("aria-label", b.text);
      hit.style.left = `${b.x0 * 100}%`; hit.style.top = `${b.y0 * 100}%`;
      hit.style.width = `${(b.x1 - b.x0) * 100}%`; hit.style.height = `${(b.y1 - b.y0) * 100}%`;
      const active = selected && selected.seite === index && selected.x >= b.x0 && selected.x <= b.x1 &&
        selected.y >= b.y0 && selected.y <= b.y1;
      hit.setAttribute("aria-pressed", String(!!active));
      if (active) { content.append(el("p", "Gelesen: " + b.text)); }
      frame.append(hit);
    });
  }
  // What the way out of each field means, right under its button in the task box.
  const AUSWEG_FOLGE = {
    probendatum: "Steht kein Probendatum im Bericht? Dann sagt dir die App, welches Datum du stattdessen antippst.",
    geburtsdatum: "Was passiert bei „Dieses Labor druckt kein Geburtsdatum“: Die App kann dann nicht über das Datum "
      + "prüfen, ob der Bericht zur richtigen Person gehört. Achte beim Hochladen besonders auf den richtigen Kunden.",
    befunddatum: "„Steht nicht im Bericht“: Dann geht „unbekannt“ als Befunddatum an Claude.",
  };
  function stepFour() {
    const box = heading(FIELD_HEADINGS[field], `Deine Aufgabe · Datum ${FIELDS.indexOf(field) + 1} von ${FIELDS.length}`);
    const selected = e.felder[field];
    // The way out sits in the task box, so it is seen before the page and its many texts.
    const choices = el("div", undefined, "wz-aktionen"); box.append(choices);
    if (selected) choices.append(button("Auswahl behalten – weiter", () => dateNext()));
    choices.append(button(WZ_AUSWEG[field], () => wayOut(), selected ? "wz-knopf zweitrangig" : "wz-knopf"));
    box.append(el("p", AUSWEG_FOLGE[field], "klein"));
    if (selected && (e.felder_geprueft || {})[field] === "abweichung") {
      box.append(el("p", "Beim Antippen bestätigt: Der Kunde stimmt, das Labor hat sich beim Geburtsdatum vertippt. "
        + "Die Prüfseite fragt bei diesem Bericht nicht noch einmal.", "klein"));
    }
    const nav = el("div", undefined, "wz-aktionen"); content.append(nav);
    data.seiten.forEach((_, i) => nav.append(button(`Seite ${i + 1}`, () => { fieldPage = i; render(); })));
    textChoices(fieldPage, selected, (b) => tapped(b));
  }
  function setField(punkt, geprueft) {
    e.felder[field] = punkt;
    e.felder_geprueft = feldGeprueft(e.felder_geprueft, field, geprueft);  // a new tap drops an old confirmation
    previewValid = false;
  }
  // Points the tap check has passed in this tab (field -> point): a suggested or loaded field is checked on "weiter".
  const verified = {};
  const pointKey = (punkt) => JSON.stringify(punkt ? [punkt.seite, punkt.x, punkt.y] : null);
  // A tapped text: the server checks it at once (date? another person's birth date? the birth date as sample date?).
  function tapped(b) {
    return checkField({ seite: fieldPage, x: (b.x0 + b.x1) / 2, y: (b.y0 + b.y1) / 2 }, b.text, false);
  }
  // `keep`: the field was already set (suggestion, template): on success go on without the "Gelesen" window.
  async function checkField(punkt, text, keep) {
    const name = FIELD_NAMES[field];
    const antwort = await request("/feld-pruefen", { rolle: field, punkt });
    const art = tippErgebnis(antwort), p = (antwort.pruefungen || [])[0];
    const shown = text ?? antwort.text;
    if (art === "kein_datum") {
      if (keep) { setField(null, null); render(); }  // a kept field that is no date is not taken
      await dialog(`Hier steht kein Datum: „${shown}“`, [[false, p.aktionen[0]?.text || "Anderes Feld wählen"]],
        [`Was passiert: ${p.was_passiert}`, `Warum: ${p.warum}`]);
      return;
    }
    if (art !== "ok" && art !== "geburtsdatum_abweichend") {  // e.g. the birth date tapped as sample date
      if (keep) { setField(null, null); render(); }
      await dialog(p.titel, [[false, p.aktionen[0]?.text || "Anderes Datum antippen"]],
        [`Gelesen: ${antwort.datum}`, `Was passiert: ${p.was_passiert}`, `Warum: ${p.warum}`], { escape: false });
      return;
    }
    if (art === "geburtsdatum_abweichend") {
      if (!(await deviation(antwort, p))) return;
      setField(punkt, "abweichung"); verified[field] = pointKey(punkt); render();
      await nextField();
      return;
    }
    verified[field] = pointKey(punkt);
    if (keep) { await nextField(); return; }
    // Say plainly what was read, and let the user decide: go on, or pick another date.
    setField(punkt, null); render();
    const ok = await dialog(`Gelesen – ${name}: ${antwort.datum}`, [[true, "Stimmt – weiter"], [false, "Anderes Datum wählen"]],
      [`Aus dem Feld: „${shown}“`, field === "geburtsdatum" ? "✓ Passt zum gewählten Kunden. Es geht nicht an Claude – "
        + "nur zur Kontrolle." : "Es geht an Claude."]);
    if (ok) await dateNext();
  }
  // Birth date of another person: stop. Three ways; none takes the date silently.
  async function deviation(antwort, p) {
    const kunde = antwort.kunde || {};
    const choice = await dialog(p.titel, p.aktionen.map((a) => [a.art, a.text]),
      [`Im Bericht: ${antwort.datum} · Beim Kunden ${antwort.kunden_id}: ${kunde.geburtsdatum || "unbekannt"}`,
        `Was passiert: ${p.was_passiert}`, `Warum: ${p.warum}`], { escape: false });
    if (choice === "bericht_entfernen") { await removeReport(antwort.kunden_id); return false; }
    if (choice === "labor_vertippt") return labTypo(antwort);
    return false;  // another date: the field stays as it was
  }
  async function removeReport(kunde) {
    const yes = await dialog(`Bericht bei ${kunde} entfernen?`, [[true, "Ja, Bericht entfernen"], [false, "Abbrechen"]],
      ["Was passiert: Die App löscht hier die eingelesene Kopie, die Vorschaubilder und alles, was du an diesem Bericht "
        + "geprüft hast. An Claude ist nichts gegangen.", "Lies das PDF danach beim richtigen Kunden ein."], { escape: false });
    if (!yes) return;
    dropDraft();
    const form = el("form");
    form.method = "post"; form.action = `${doc}/entfernen`;
    root.append(form); form.submit();
  }
  // "The lab mistyped": only with the tick that the name was compared in the original.
  function labTypo(antwort) {
    return new Promise((resolve) => {
      const kunde = antwort.kunde || {};
      const d = el("dialog", undefined, "wz-dialog"), p = el("p", "Der Kunde stimmt – das Labor hat sich vertippt?", "wz-dialog-titel");
      p.id = "wz-dialog-text"; d.setAttribute("aria-labelledby", p.id); d.append(p);
      d.append(el("p", `Im Bericht: ${antwort.datum} · Beim Kunden ${antwort.kunden_id}: ${kunde.geburtsdatum || "unbekannt"}`, "klein"),
        el("p", "Was passiert: Die App übernimmt das Datum und merkt sich für diesen Bericht, dass du die Abweichung "
          + "geprüft hast. Am Ende fragt sie nicht noch einmal. Im Protokoll steht, dass du es bestätigt hast.", "klein"),
        el("p", "Warum: Nur du kannst am Original sehen, wessen Bericht das ist.", "klein"));
      const label = el("label", undefined, "haken"), tick = el("input");
      tick.type = "checkbox"; tick.id = "wz-vertippt-haken";
      label.append(tick, el("span", ` Ich habe den Namen im Original mit ${kunde.name || antwort.kunden_id} verglichen.`));
      const finish = (value) => { d.close(); d.remove(); resolve(value); };
      const yes = el("button", "Richtiger Kunde – so bestätigen"); yes.type = "button"; yes.disabled = true;
      const no = el("button", "Abbrechen"); no.type = "button";
      tick.addEventListener("change", () => { yes.disabled = !tick.checked; });
      yes.addEventListener("click", () => { if (tick.checked) finish(true); });
      no.addEventListener("click", () => finish(false));
      d.addEventListener("cancel", (event) => event.preventDefault());  // only a named choice closes it
      d.append(label, yes, no);
      root.append(d); d.showModal();
    });
  }
  // The way out of a field: always through a window that says what follows (except the optional report date).
  async function wayOut() {
    if (field === "probendatum") {
      await dialog("Kein Probendatum im Bericht?", [[true, "Verstanden – Datum antippen"]], [
        "Was du tust: Tippe stattdessen das Datum an, das am nächsten dran ist, z. B. das Abnahme- oder Eingangsdatum.",
        "Was passiert: Die App nimmt dieses Datum als Probendatum, bei diesem und jedem künftigen Bericht dieses Labors.",
        "Warum: Claude ordnet die Werte nach dem Datum der Probe. Ohne Datum kann ein Bericht nicht an Claude."],
      { escape: false });
      return;
    }
    if (field === "geburtsdatum") {
      const sure = await dialog("Dieses Labor druckt kein Geburtsdatum?", [[true, "Stimmt, kein Geburtsdatum"], [false, "Doch antippen"]], [
        "Was passiert: Die Vorlage bekommt kein Geburtsdatum. Die App kann dann bei keinem Bericht dieses Labors über "
          + "das Datum prüfen, ob er zur richtigen Person gehört. Achte beim Hochladen besonders auf den richtigen Kunden.",
        "Warum: Die App sucht vor der Übergabe nur nach Name und Geburtsdatum des gewählten Kunden. Beim falschen "
          + "Kunden bliebe ein fremder Name für Claude lesbar.",
        "Steht doch ein Geburtsdatum im Bericht, tippe es an, auch wenn es anders aussieht als beim Kunden."],
      { escape: false });
      if (!sure) return;
    }
    setField(null, null);
    await nextField();
  }
  async function nextField() {
    const k = FIELDS.indexOf(field);
    if (k < FIELDS.length - 1) {
      field = FIELDS[k + 1]; fieldPage = e.felder[field]?.seite || 0; render(); toTop = true;
    } else await go(5);
  }
  async function dateNext() {
    if (!e.felder[field]) { messages(["Tippe zuerst auf das Datum."]); return; }
    // A field the user did not tap here (suggestion, template, draft) gets the same check before it is kept.
    const confirmed = (e.felder_geprueft || {})[field] === "abweichung";
    if (verified[field] !== pointKey(e.felder[field]) && !confirmed) {
      await checkField(e.felder[field], null, true);
      return;
    }
    await nextField();
  }
  async function check() {
    previewValid = false;
    const result = await request("/pruefen", { einteilung: e });
    messages(result.hinweise || []);
    // Open template cards block "Als Vorlage speichern": they would come back with every future report.
    openTemplate = (result.funde || []).filter((f) => f.gruppe === "vorlage" && f.status === "offen");
    const response = await fetch(`${doc}/anlernen/vorschau`);
    if (!response.ok) throw new Error("Preview failed");
    const target = $("wz-vorschau");
    target.innerHTML = await response.text();
    if (window.htmx) window.htmx.process(target);
    previewValid = true;
    updateSave();
  }
  // The server asks before it overwrites or duplicates a template: one question, two fitting answers.
  async function askSave(q) {
    if (q.rueckfrage === "umbenennen_oder_kopie") {
      return dialog(`Du hast den Namen geändert: „${q.name}“`,
        [["umbenennen", "Vorlage umbenennen"], ["kopie", "Als Kopie speichern"]],
        [`Warum die Frage: „${q.basis}“ ist die Vorlage, die zu diesem Bericht passt. Umbenennen ändert sie für alle `
          + "künftigen Berichte – eine Kopie lässt sie unverändert."]);
    }
    if (q.rueckfrage === "ersetzen_oder_anderer_name") {
      const choice = await dialog(`Eine Vorlage mit dem Namen „${q.name}“ gibt es schon.`,
        [["ersetzen", "Ersetzen"], ["anderer_name", "Anderen Namen wählen"]],
        ["Warum die Frage: Ersetzen überschreibt die andere Vorlage für alle künftigen Berichte. "
          + "Mit einem anderen Namen bleibt sie erhalten."]);
      if (choice === "anderer_name") {
        // Focus after the enclosing request has released inert.
        setTimeout(() => $("wz-feld-name")?.focus(), 0);
        return null;
      }
      return choice || null;
    }
    return null;
  }
  async function postSave(once) {
    let decision = null;
    for (;;) {
      try {
        return await request("/speichern", { einteilung: e, einmalig: once, ...(decision ? { entscheidung: decision } : {}) });
      } catch (err) {
        if (err.status !== 409 || !err.rueckfrage) throw err;
        decision = await askSave(err.rueckfrage);
        if (!decision) return null;
      }
    }
  }
  async function save(once) {
    await confirmOpen();
    if (offeneSpalten(e.tabellen).length) return;
    if (!previewValid) await check();
    if (!once && openTemplate.length) return;
    const result = await postSave(once);
    if (!result) return;
    dropDraft();
    window.location.href = result.weiter;
  }
  function stepFive() {
    heading("Prüfe den Bericht und speichere deine Vorlage.");
    const form = el("div", undefined, "wz-formular"); content.append(form);
    [["labor", "Labor"], ["name", "Name der Vorlage"], ["erkennungsmerkmal", "Erkennungsmerkmal"]].forEach(([k, title]) => {
      const label = el("label", title), input = el(k === "erkennungsmerkmal" ? "textarea" : "input");
      input.value = k === "erkennungsmerkmal" ? e[k].join("\n") : e[k];
      input.addEventListener("input", () => {
        e[k] = k === "erkennungsmerkmal" ? input.value.split(/\n/).map((s) => s.trim()).filter(Boolean) : input.value;
        previewValid = false;
      });
      input.id = `wz-feld-${k}`;
      label.append(input); form.append(label);
    });
    content.append(button("Anderen Text im Bericht wählen", () => { pickFeature = !pickFeature; render(); }));
    if (pickFeature) textChoices(0, null, (b) => {
      e.erkennungsmerkmal = [b.text]; pickFeature = false; previewValid = false; render();
    });
    const actions = el("div", undefined, "wz-aktionen"); content.append(actions);
    actions.append(button("Prüfen", check));
    saveHint = el("p", undefined, "wz-speichern-hinweis"); saveHint.hidden = true; content.append(saveHint);
    const preview = el("div", undefined, "wz-vorschau"); preview.id = "wz-vorschau"; content.append(preview);
    preview.addEventListener("click", onFundClick);
    // A sample report never goes out as a single report: only the template variant is offered.
    const sample = data.muster === true;
    [["Als Vorlage speichern", () => save(false)], ...(sample ? [] : [["Nur für diesen Bericht", () => save(true)]]),
      ["Feinarbeit", async () => { await check(); window.location.href = `${doc}/editor`; }]].forEach(([text, action]) => {
      const b = button(text, action); b.disabled = !!data.freigegeben; actions.append(b);
      if (text === "Als Vorlage speichern") saveButton = b;
    });
    content.append(el("p", "„Als Vorlage speichern“: gilt für diesen und jeden künftigen Bericht dieses Labors. "
      + (sample ? "" : "„Nur für diesen Bericht“: liest nur diesen Bericht so, keine Vorlage ändert sich. ")
      + "„Feinarbeit“: öffnet den Editor für "
      + "Sonderfälle. Warum: Eine Vorlage entscheidet bei jedem künftigen Bericht, was an Claude geht.", "klein"));
    updateSave();
    if (data.freigegeben) content.append(el("p", "Der Bericht ist schon an Claude übergeben."));
  }
  // Guidance per step: a window that has to be closed with "Verstanden" before working on (it explains the why, so it
  // must not be skipped by accident). The checkbox above switches all of them off for good (remembered on this PC).
  const TIPPS = [
    ["Schritt 1: Seiten einteilen", [
      "Was du tust: Für jede Seite sagst du, was darauf steht. Die App hat schon vorsortiert – tippe auf das Etikett unter "
        + "einer Seite, wenn es nicht stimmt.",
      "Warum: An Claude geht nur, was du ausdrücklich als Tabelle oder Erklärtext markierst. Alles andere – Briefkopf, "
        + "Grafik, Weg – fällt weg. So kann nichts Persönliches „aus Versehen“ mitrutschen.",
      "Wechselt eine Seite – oben Briefkopf, darunter Tabelle –, wähle „Gemischt“ und zieh eine Trennlinie. Warum: "
        + "Sonst würde die ganze Seite gleich behandelt, und der Briefkopf ginge mit."]],
    ["Schritt 2: Patientendaten wegschneiden", [
      "Was du tust: Du ziehst drei Linien – Briefkopf (Seite 1), Kopfzeile (Folgeseiten) und Fußzeile (alle Seiten).",
      "Warum: Oben auf den Seiten stehen Name, Geburtsdatum und Nummern der Person, unten oft die Adresse. Alles "
        + "außerhalb der Linien geht nie an Claude – auch bei jedem künftigen Bericht dieses Labors.",
      "Warum zwei Linien oben: Der Briefkopf auf Seite 1 ist meist größer als die Kopfzeile der Folgeseiten. Nicht jede "
        + "Folgeseite hat eine? Stell unten je Seite „mit“ oder „ohne Kopfzeile“ ein – sonst würde Inhalt abgeschnitten.",
      "Keine Kopf- oder Fußzeile? Zieh die Linie ganz an den Blattrand.",
      "Die Daten für Schritt 4 liest die App trotzdem – auch aus dem weggeschnittenen Teil. Sie gehen nur nicht an Claude."]],
    ["Schritt 3: Tabellen bestätigen", [
      "Was du tust: Du prüfst, wo die Spalten der Tabelle getrennt sind und was jede Spalte bedeutet.",
      "Warum: Claude bekommt jede Zeile als Parameter, Wert, Einheit und Referenz. Sitzt eine Linie falsch, landet "
        + "z. B. die Einheit beim Wert – und die Auswertung wird falsch.",
      "Warum genau einmal Parameter und Wert: Daran erkennt die App eine Ergebniszeile. Ohne sie geht die Tabelle nicht an Claude.",
      "Grafiken wie Balken oder Ampeln liest die App nicht – sie gehen nicht an Claude. Unter jeder Tabelle siehst du, "
        + "wie die App die ersten Zeilen liest: So erkennst du Fehler, bevor sie an Claude gehen."]],
    ["Schritt 4: Daten antippen", [
      "Was du tust: Du tippst nacheinander drei Daten an – Probendatum, Geburtsdatum, Befunddatum. Die App prüft jedes "
        + "Datum gleich beim Antippen.",
      "Warum das Probendatum: Es geht an Claude. Claude braucht es für den Verlauf der Werte, und die App rechnet damit "
        + "das Alter bei der Probe aus – das Geburtsdatum selbst muss dafür nie an Claude.",
      "Warum die Beschriftung zählt: Die App merkt sich den Text vor dem Datum, nicht das Datum selbst – so findet sie "
        + "es in jedem Bericht des Labors.",
      "Steht kein Probendatum im Bericht? Dann tippe das Datum, das am nächsten dran ist, z. B. das Abnahme- oder "
        + "Eingangsdatum. Den Knopf dazu findest du oben in der Aufgabe."]],
    ["Schritt 5: Prüfen und speichern", [
      "Was du tust: Du siehst, was an Claude geht – und was nicht –, und speicherst die Vorlage.",
      "Warum prüfen: Das ist dein letzter Blick, bevor die App den Bericht so liest. Was hier fehlt oder zu viel ist, "
        + "korrigierst du mit „Zurück zu Schritt …“.",
      "Warum es trotzdem sicher ist: Vor jeder Freigabe sucht die App noch einmal Name und Geburtsdatum im ganzen Text. "
        + "Findet sie etwas, gibt sie nichts frei.",
      "„Als Vorlage speichern“: gilt für alle künftigen Berichte dieses Labors. „Nur für diesen Bericht“: ändert keine "
        + "Vorlage. „Feinarbeit“: Editor für Sonderfälle."]],
  ];
  // Step 4 explains the why right before each date is chosen.
  const FIELD_TIPPS = {
    geburtsdatum: ["Schritt 4: Geburtsdatum – nur zur Kontrolle", [
      "Das Geburtsdatum geht nie an Claude.",
      "Warum du es trotzdem antippst: Die App vergleicht es mit dem Kunden, den du gewählt hast. Passt es nicht, stoppt "
        + "sie. So landet kein Bericht beim falschen Kunden.",
      "Warum die App Name und Geburtsdatum des Kunden kennt: Vor jeder Übergabe sucht sie den ganzen Text für Claude "
        + "danach ab – in jeder Schreibweise. Findet sie etwas, gibt es keinen Freigabe-Knopf, bis es entfernt ist. "
        + "So ist sicher, dass beides wirklich überall weg ist.",
      "Steht kein Geburtsdatum im Bericht? Dann tippe oben „Dieses Labor druckt kein Geburtsdatum“. Was passiert: Die App "
        + "kann dann nicht über das Datum prüfen, ob der Bericht zur richtigen Person gehört. Achte beim Hochladen "
        + "besonders auf den richtigen Kunden."]],
    befunddatum: ["Schritt 4: Befunddatum", [
      "Das Befunddatum ist das Datum des Berichts – oft steht „Ausgang“, „Befund vom“ oder „Befunddatum“ davor.",
      "Warum: Es geht an Claude. So ist klar, wann das Labor den Befund erstellt hat, auch wenn Probe und Befund "
        + "Tage auseinanderliegen.",
      "Hat der Bericht keins? Dann tippe oben „Steht nicht im Bericht“ – an Claude geht dann „unbekannt“."]],
  };
  const TIPPS_KEY = "labor-app.wizard.hinweise";
  let tipsOn = true, tipOpen = null;
  try { tipsOn = localStorage.getItem(TIPPS_KEY) !== "aus"; } catch { /* storage blocked: keep notes on */ }
  // Picture legend (legende.js) in the hint of a step: this wizard teaches the TABLE template, so what is set here
  // applies to every future report of the lab (orange lane), shown with the elements the user sees on the pages.
  const TIPP_BILD = {
    1: [["flaeche", "Briefkopf, Grafik, Weg: geht nie an Claude"], ["kasten", "Tabelle oder Erklärtext: geht an Claude"]],
    2: [["linie", "Briefkopf (Seite 1), Kopfzeile (Folgeseiten), Fußzeile (alle Seiten)"]],
    4: [["punkt", "Probendatum, Geburtsdatum, Befunddatum: die App merkt sich die Beschriftung davor"]],
  };
  function tippBild(nr) {
    const LG = window.Legende || null;
    if (!LG || !TIPP_BILD[nr]) return null;
    const w = el("div", undefined, "legende-bild");
    w.append(LG.bahn("vorlage", "Tabellen-Vorlage – jeder künftige Bericht", TIPP_BILD[nr]));
    return w;
  }
  const tipsClosed = new Set();
  function tip() {
    $("wz-tipps-aus").checked = !tipsOn;
    const shown = step === 4 && FIELD_TIPPS[field] ? `4-${field}` : String(step);
    if (!tipsOn || tipsClosed.has(shown) || tipOpen) return;
    const [title, lines] = (step === 4 && FIELD_TIPPS[field]) || TIPPS[step - 1];
    const d = el("dialog", undefined, "wz-dialog wz-tipp");
    const h = el("h2", title); h.id = "wz-tipp-titel"; d.setAttribute("aria-labelledby", h.id);
    const list = el("ul"); lines.forEach((t) => list.append(el("li", t)));
    const ok = el("button", "Verstanden"); ok.type = "button";
    const finish = () => {
      tipsClosed.add(shown); tipOpen = null; d.close(); d.remove();
      content.querySelector("h2")?.focus({ preventScroll: true });
      tip();  // the step may have changed meanwhile
    };
    ok.addEventListener("click", finish);
    d.addEventListener("cancel", (event) => event.preventDefault());  // Escape does not skip it: read, then close
    const bild = step === 4 && FIELD_TIPPS[field] ? null : tippBild(step);
    d.append(h, list, ...(bild ? [bild] : []), ok);
    root.append(d); tipOpen = d; d.showModal();
  }
  $("wz-tipps-aus").addEventListener("change", () => {
    tipsOn = !$("wz-tipps-aus").checked; tipsClosed.clear();
    try { localStorage.setItem(TIPPS_KEY, tipsOn ? "an" : "aus"); } catch { /* not remembered, still switched */ }
    if (tipsOn) tip();
  });
  function render() {
    frameSequence = 0; frameList = []; saveButton = null; saveHint = null;
    content.replaceChildren();
    [stepOne, stepTwo, stepThree, stepFour, stepFive][step - 1]();
    markJump(); saveDraft();
    content.setAttribute("aria-busy", "false"); navigation(); tip();
  }
  // `escape: false`: a mandatory window, closed only by one of its named choices.
  function dialog(text, options, details = [], { escape = true } = {}) {
    return new Promise((resolve) => {
      const d = el("dialog", undefined, "wz-dialog"), p = el("p", text, "wz-dialog-titel");
      p.id = "wz-dialog-text"; d.setAttribute("aria-labelledby", p.id); d.append(p);
      details.forEach((t) => d.append(el("p", t, "klein")));
      const finish = (value) => { d.close(); d.remove(); resolve(value); };
      options.forEach(([value, label]) => {
        const b = el("button", label); b.type = "button"; b.addEventListener("click", () => finish(value)); d.append(b);
      });
      d.addEventListener("cancel", (event) => { event.preventDefault(); if (escape) finish(false); });
      root.append(d); d.showModal();
    });
  }
  async function confirmOpen() {
    for (const [i, k] of offeneSpalten(e.tabellen)) {
      const yes = await dialog(`Spalte ${k + 1} hat noch keine Bedeutung. Weglassen?`,
        [[true, "Ja, weglassen"], [false, "Bedeutung wählen"]],
        ["Was passiert: Diese Spalte geht bei keinem Bericht dieses Labors an Claude.",
          "Warum: Steht darin ein Wert, eine Einheit oder eine Referenz, fehlt sie Claude. Dann wähle lieber die Bedeutung."]);
      if (!yes) {
        step = 3; render();
        // Focus after the enclosing request has released inert.
        setTimeout(() => $(`wz-spalte-${i}-${k}`)?.focus(), 0); return;
      }
      e.tabellen[i].rollen[k] = "ignorieren"; edited(i);
    }
  }
  async function go(next) {
    messages([]);
    if (next > step && step === 1 && !e.streifen.some((s) => ["tabellen", "text"].includes(s.etikett))) return;
    if (step === 1 && next > 1) {
      // A letterhead cut off in step 1 proposes the page-1 line (follow pages keep their own header line);
      // only when the letterhead changed, so a line moved by hand in step 2 stays where it is.
      const edge = briefkopfKante(e.streifen);
      if (edge != null && edge !== briefkopfSync) { e.kopf.erste = edge; previewValid = false; }
      briefkopfSync = edge;
    }
    if (next > 2 && step <= 2) await columns();
    if (next === 3 && !stepThreeNeeded()) next = next > step ? 4 : 2;
    if (next > 3 && tables().length) {
      await confirmOpen();
      if (offeneSpalten(e.tabellen).length) return;
      if (e.tabellen.some((t) => t.typ !== "bild" && (t.rollen.filter((r) => r === "parameter").length !== 1 ||
        t.rollen.filter((r) => r === "wert").length !== 1))) {
        step = 3; render(); messages(["Wähle in jeder Tabelle genau einmal Parameter und genau einmal Wert."]); return;
      }
    }
    step = next; reached = Math.max(reached, step);
    if (step === 4) {
      field = jump?.schritt === 4 && jump.field ? jump.field : "probendatum";
      fieldPage = jump?.schritt === 4 && jump.seite !== null ? Math.min(jump.seite, data.seiten.length - 1)
        : e.felder[field]?.seite || 0;
    }
    if (step === 5) jump = null;
    render(); toTop = true;
    if (step === 5) await check();
  }
  $("wz-zurueck").addEventListener("click", () => run(() => {
    if (step === 4 && field !== FIELDS[0]) {
      field = FIELDS[FIELDS.indexOf(field) - 1]; fieldPage = e.felder[field]?.seite || 0; render(); toTop = true;
    }
    else return go(step === 4 && !stepThreeNeeded() ? 2 : step - 1);
  }));
  $("wz-weiter").addEventListener("click", () => run(() => step === 4 ? dateNext() : go(step + 1)));
  run(async () => {
    data = await request(""); e = data.einteilung;
    e.akzeptiert = Array.isArray(e.akzeptiert) ? e.akzeptiert : [];
    e.rot_als_markierung = e.rot_als_markierung ?? true;
    briefkopfSync = briefkopfKante(e.streifen);  // a loaded template keeps its saved page-1 line
    if (data.aus_vorlage) {
      reached = 5;
      tables().forEach((a, i) => changed.set(key(a), structuredClone(e.tabellen[i])));
    }
    const draft = data.freigegeben ? null : readDraft();
    if (draft && JSON.stringify(draft) !== JSON.stringify(e)) {
      const resume = await dialog("Du warst mittendrin. Weitermachen?", [[true, "Weitermachen"], [false, "Verwerfen"]],
        ["Warum die Frage: Deine Einstellungen aus diesem Tab sind noch gespeichert. Mit „Verwerfen“ beginnst du neu."]);
      if (resume) {
        e = draft;
        e.akzeptiert = Array.isArray(e.akzeptiert) ? e.akzeptiert : [];
        e.rot_als_markierung = e.rot_als_markierung ?? true;
        reached = 5;
        briefkopfSync = briefkopfKante(e.streifen);
        tables().forEach((a, i) => { if (e.tabellen[i]) changed.set(key(a), structuredClone(e.tabellen[i])); });
      }
    }
    if (data.feinarbeit) {
      const stay = await dialog("Diese Vorlage wurde mit Feinarbeit angepasst. Wenn du sie hier änderst, baut die App die Abschnitte neu auf. Ausgeschlossene Stellen bleiben erhalten.",
        [[true, "Trotzdem hier ändern"], [false, "In der Feinarbeit ändern"]]);
      if (!stay) { window.location.href = `${doc}/editor`; return; }
    }
    const requested = Number(root.dataset.schritt);
    // Entry from a check card on the document page: ?schritt=&seite=&stelle=
    const query = new URLSearchParams(window.location.search || "");
    const entrySeite = query.get("seite") === null || query.get("seite") === "" ? NaN : Number(query.get("seite"));
    if (query.has("seite") || query.has("stelle")) {
      jump = { schritt: requested, seite: Number.isInteger(entrySeite) ? entrySeite : null,
        stelle: parseStelle(query.get("stelle")), field: undefined };
      if (requested >= 1 && requested <= 5) focusPage(requested, jump.seite);
    }
    await go(Number.isInteger(requested) && requested >= 1 && requested <= 5 ? requested : 1);
  });
})();
