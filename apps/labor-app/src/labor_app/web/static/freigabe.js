// Freigabe: Knopf beim Absenden sperren, damit ein Doppelklick nicht zweimal uebergibt.
(function () {
  "use strict";
  const formular = document.getElementById("freigabe");
  if (!formular) return;
  formular.addEventListener("submit", () => {
    formular.querySelector("button").disabled = true;
  });
})();
