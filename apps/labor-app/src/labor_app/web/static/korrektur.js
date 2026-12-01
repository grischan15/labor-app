// Korrektur: Sonderzeichen (µ, ², ≤ ...) per Klick an der Cursorstelle einfuegen - ohne Windows-Zeichentabelle.
(function () {
  "use strict";
  document.querySelectorAll(".korrektur").forEach((formular) => {
    const feld = formular.querySelector('input[name="text"]');
    let pos = null;
    const merken = () => { pos = [feld.selectionStart, feld.selectionEnd]; };
    ["keyup", "click", "select", "input"].forEach((art) => feld.addEventListener(art, merken));
    formular.querySelectorAll(".zeichen").forEach((knopf) => {
      // mousedown would steal focus before we read the cursor; keep the field focused.
      knopf.addEventListener("mousedown", (e) => e.preventDefault());
      knopf.addEventListener("click", () => {
        const [a, b] = pos || [feld.value.length, feld.value.length];
        feld.setRangeText(knopf.dataset.zeichen, a, b, "end");
        feld.focus();
        merken();
      });
    });
  });
})();
