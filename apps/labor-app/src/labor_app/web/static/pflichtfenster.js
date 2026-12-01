// Mandatory help windows: <dialog data-pflichtfenster="<name>"> opens when the page loads, explains
// "Was du tust / Warum" and closes only with "Verstanden" (Escape is blocked). The tick "Hinweise dauerhaft
// ausblenden" is stored as localStorage "pflichtfenster-<name>" = "aus"; the help page resets it to "an".
(function () {
  var PREFIX = "pflichtfenster-";

  function gemerkt(name) {
    try { return localStorage.getItem(PREFIX + name); } catch (e) { return null; /* storage blocked: show it */ }
  }

  function oeffnen(d) {
    if (d.open || typeof d.showModal !== "function") return;
    var haken = d.querySelector("[data-pflichtfenster-aus]");
    if (haken) haken.checked = gemerkt(d.getAttribute("data-pflichtfenster")) === "aus";
    d.showModal();
  }

  document.querySelectorAll("dialog[data-pflichtfenster]").forEach(function (d) {
    var name = d.getAttribute("data-pflichtfenster");
    d.addEventListener("cancel", function (event) { event.preventDefault(); });
    var ok = d.querySelector("[data-pflichtfenster-ok]");
    if (ok) {
      ok.addEventListener("click", function () {
        var haken = d.querySelector("[data-pflichtfenster-aus]");
        try { localStorage.setItem(PREFIX + name, haken && haken.checked ? "aus" : "an"); } catch (e) { /* not remembered */ }
        d.close();
      });
    }
    if (gemerkt(name) !== "aus") oeffnen(d);
  });

  document.querySelectorAll("[data-pflichtfenster-zeigen]").forEach(function (b) {
    b.addEventListener("click", function () {
      var d = document.querySelector('dialog[data-pflichtfenster="' + b.getAttribute("data-pflichtfenster-zeigen") + '"]');
      if (d) oeffnen(d);
    });
  });
})();
