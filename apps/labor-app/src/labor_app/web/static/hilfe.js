(function () {
  var knopf = document.getElementById("hinweise-einschalten");
  var status = document.getElementById("hinweise-status");
  // mandatory windows of the setup assistant for existing customer folders (pflichtfenster.js)
  var PFLICHTFENSTER = ["pflichtfenster-archiv-1", "pflichtfenster-archiv-2", "pflichtfenster-archiv-3",
    "pflichtfenster-archiv-4", "pflichtfenster-archiv-5"];
  if (knopf) {
    knopf.addEventListener("click", function () {
      var schluessel = [];
      try { schluessel = JSON.parse(knopf.getAttribute("data-schluessel") || "[]"); } catch (e) { schluessel = []; }
      schluessel = schluessel.concat(PFLICHTFENSTER);
      schluessel.forEach(function (k) {
        try { localStorage.setItem(k, "an"); } catch (e) { /* storage blocked: nothing to reset */ }
      });
      if (status) status.textContent = "Hinweisfenster sind wieder eingeschaltet.";
    });
  }
  document.querySelectorAll("button[data-kopieren]").forEach(function (b) {
    b.addEventListener("click", function () {
      var pre = b.previousElementSibling;
      if (!pre || pre.tagName !== "PRE" || !navigator.clipboard) return;
      var alt = b.textContent;
      navigator.clipboard.writeText(pre.textContent).then(function () {
        b.textContent = "Kopiert";
        setTimeout(function () { b.textContent = alt; }, 2000);
      });
    });
  });
})();
