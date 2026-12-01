// Box questions: at most two questions after a box was drawn (replaces select + checkbox).
// Page numbers in the context are 0-based (0 = first page), like in schwaerz.js.
// <kasten-helfer>
function kastenBeschriftungOk(kontext) {
  return typeof kontext.beschriftung === "string" && kontext.beschriftung.trim() !== "";
}

function kastenFrageWofuer(kontext) {
  const labor = kontext.labor ? `von ${kontext.labor}` : "von diesem Labor";
  return {
    id: "wofuer",
    text: "Wofür gilt dieser Kasten?",
    antworten: [
      {id: "nur_hier", text: "Nur hier, in diesem Bericht"},
      {id: "vorlage", text: `Für jeden Bericht ${labor}`},
    ],
  };
}

function kastenFrageFolgeseiten() {
  return {
    id: "folgeseiten",
    text: "Steht das auch auf den Folgeseiten?",
    antworten: [
      {id: "nein", text: "Nein, nur Seite 1"},
      {id: "ja", text: "Ja, auf jeder Seite"},
    ],
  };
}

function kastenFrageJedeFolgeseite(kontext) {
  const antworten = [{id: "ja", text: "Ja, auf jeder Folgeseite"}];
  if (kastenBeschriftungOk(kontext)) {
    antworten.push({id: "nur_wo", text: `Nur wo „${kontext.beschriftung}“ steht`});
  }
  antworten.push({id: "antippen", text: "Anderen Text als Erkennung antippen"});
  const frage = {
    id: "jede_folgeseite",
    text: "Steht das in anderen Berichten auf jeder Folgeseite?",
    antworten,
  };
  if (!kastenBeschriftungOk(kontext)) {
    frage.hinweis = "Die App findet neben dem Kasten keinen festen Text, an dem sie andere Seiten erkennt.";
  }
  return frage;
}

function kastenAntwortGueltig(frage, id) {
  return frage.antworten.some(a => a.id === id);
}

// -> next unanswered question or null (null: no more questions)
function naechsteFrage(kontext, antworten) {
  antworten = antworten || {};
  if (kontext.ohneVorlage) return null;
  if (!kontext.muster) {
    const f1 = kastenFrageWofuer(kontext);
    if (!kastenAntwortGueltig(f1, antworten.wofuer)) return f1;
    if (antworten.wofuer === "nur_hier") return null;
  }
  const f2 = kontext.seite === 0 ? kastenFrageFolgeseiten() : kastenFrageJedeFolgeseite(kontext);
  const id = kontext.seite === 0 ? antworten.folgeseiten : antworten.jede_folgeseite;
  return kastenAntwortGueltig(f2, id) ? null : f2;
}

function ersteFrage(kontext) {
  return naechsteFrage(kontext, {});
}

// -> box dict for the division / server, or null while answers are missing or invalid (fail closed)
function kastenAus(kasten, kontext, antworten) {
  antworten = antworten || {};
  const neu = Object.assign({}, kasten);
  delete neu.nur_hier;
  delete neu.optional;
  delete neu.warteAufAntippen;
  if (kontext.ohneVorlage || (!kontext.muster && antworten.wofuer === "nur_hier")) {
    if (!kontext.ohneVorlage && !kastenAntwortGueltig(kastenFrageWofuer(kontext), antworten.wofuer)) return null;
    delete neu.anker_punkt;
    neu.nur_hier = true;
    return neu;
  }
  if (naechsteFrage(kontext, antworten) !== null) return null;
  if (kontext.seite === 0) {
    delete neu.anker_punkt;
    neu.seiten = antworten.folgeseiten === "ja" ? "alle" : "erste";
    return neu;
  }
  neu.seiten = "folge";
  if (antworten.jede_folgeseite === "ja") {
    delete neu.anker_punkt;
  } else if (antworten.jede_folgeseite === "nur_wo") {
    delete neu.anker_punkt;
    neu.optional = true;
  } else {
    neu.optional = true; // "antippen": the caller sets anker_punkt after the tap
  }
  return neu;
}

// -> one-line summary (the caller adds the "Kasten n · " prefix)
function kastenZeile(kasten) {
  if (kasten.nur_hier) return "nur hier";
  if (kasten.seiten === "letzte") return "nur letzte Seite";
  if (kasten.seiten === "erste") return "jeder Bericht · nur Seite 1";
  if (kasten.seiten === "alle") return "jeder Bericht · auf jeder Seite";
  if (kasten.seiten === "folge") {
    if (!kasten.optional) return "jeder Bericht · auf jeder Folgeseite";
    const text = kasten.anker || kasten.beschriftung || "";
    return text ? `jeder Bericht · nur wo „${text}“ steht` : "jeder Bericht · nur wo die Erkennung steht";
  }
  return "nur hier";
}
// </kasten-helfer>

// DOM part: shows only the current question; "Zurück" goes to the previous one.
(function (root) {
  if (typeof document === "undefined") {
    return;
  }

  function karte(container, kasten, kontext, onFertig) {
    const antworten = {};
    const verlauf = []; // question ids already answered, in order
    container.textContent = "";

    function zeigen() {
      container.textContent = "";
      const frage = naechsteFrage(kontext, antworten);
      if (frage === null) {
        const fertig = kastenAus(kasten, kontext, antworten);
        if (fertig === null) return;
        const tippen = fertig.optional && kontext.seite !== 0 && antworten.jede_folgeseite === "antippen";
        onFertig(tippen ? Object.assign({}, fertig, {warteAufAntippen: true}) : fertig);
        return;
      }
      const wrap = document.createElement("div");
      wrap.className = "kasten-frage";
      const p = document.createElement("p");
      p.className = "kasten-frage-text";
      p.textContent = frage.text;
      wrap.appendChild(p);
      if (frage.hinweis) {
        const h = document.createElement("p");
        h.className = "kasten-frage-hinweis";
        h.textContent = frage.hinweis;
        wrap.appendChild(h);
      }
      frage.antworten.forEach(a => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "kasten-antwort";
        b.style.minHeight = "48px";
        b.textContent = a.text;
        b.addEventListener("click", () => {
          antworten[frage.id] = a.id;
          verlauf.push(frage.id);
          zeigen();
        });
        wrap.appendChild(b);
      });
      if (verlauf.length) {
        const zurueck = document.createElement("button");
        zurueck.type = "button";
        zurueck.className = "kasten-zurueck";
        zurueck.style.minHeight = "48px";
        zurueck.textContent = "Zurück";
        zurueck.addEventListener("click", () => {
          delete antworten[verlauf.pop()];
          zeigen();
        });
        wrap.appendChild(zurueck);
      }
      container.appendChild(wrap);
    }

    zeigen();
  }

  root.KastenFragen = {karte, ersteFrage, naechsteFrage, kastenAus, kastenZeile};
})(typeof window !== "undefined" ? window : this);
