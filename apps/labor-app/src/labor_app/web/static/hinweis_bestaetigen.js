// Accepting a hard check point needs a conscious "yes": forms with data-bestaetigen open a window first and only
// send bestaetigt=1 after "Ja, akzeptieren". Without JS the field stays empty and the server refuses (fail closed).
(function () {
  "use strict";
  const TITEL = "Wirklich akzeptieren?";
  const TEXTE = [
    "Die App hat hier Name oder Geburtsdatum deiner Kundin/deines Kunden erkannt. Akzeptierst du, geht diese Stelle so an Claude.",
    "Warum: Mach das nur, wenn es kein Kundendatum ist – z. B. ein falsch erkannter Name, ein anderes Datum oder ein anderer Mensch.",
    "Das gilt nur für diesen Bericht und nur, solange die Stelle gleich bleibt. Die Vorlage ändert sich nicht.",
  ];
  let offen = null;

  function knopf(text, klasse) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = text;
    if (klasse) b.className = klasse;
    return b;
  }

  function fragen(formular) {
    if (offen) return;
    const d = document.createElement("dialog");
    d.className = "wz-dialog wz-tipp hinweis-bestaetigen";
    const h = document.createElement("h2");
    h.id = "hinweis-bestaetigen-titel";
    h.textContent = TITEL;
    d.setAttribute("aria-labelledby", h.id);
    d.append(h);
    TEXTE.forEach((t) => d.append(Object.assign(document.createElement("p"), { textContent: t })));
    const ja = knopf("Ja, akzeptieren");
    const nein = knopf("Abbrechen", "zweitrangig");
    const schliessen = () => { offen = null; d.close(); d.remove(); };
    nein.addEventListener("click", schliessen);
    d.addEventListener("cancel", (event) => { event.preventDefault(); schliessen(); });  // Escape = Abbrechen
    ja.addEventListener("click", () => {
      const feld = formular.querySelector('input[name="bestaetigt"]');
      if (feld) feld.value = "1";
      schliessen();
      formular.dataset.bestaetigtGesendet = "1";
      formular.submit();  // submit() does not fire the submit event again
    });
    d.append(ja, nein);
    document.body.append(d);
    offen = d;
    d.showModal();
    nein.focus();  // the safe choice has the focus
  }

  document.addEventListener("submit", (event) => {
    const formular = event.target;
    if (!(formular instanceof HTMLFormElement) || !formular.hasAttribute("data-bestaetigen")) return;
    if (formular.dataset.bestaetigtGesendet === "1") return;
    event.preventDefault();
    fragen(formular);
  });
})();
