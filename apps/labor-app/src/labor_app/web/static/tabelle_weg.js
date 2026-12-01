// Table path on the report page: check points, preview and release only appear once the user chooses the table.
// The choice is remembered per report (localStorage), so a "Passt so" reload keeps it open.
(function () {
  "use strict";
  const knopf = document.getElementById("tabelle-zeigen");
  if (!knopf) return;
  const schluessel = "labor-app.tabelle." + knopf.dataset.dokument;
  const bereiche = ["tabelle-bereich", "tabelle-inhalt"].map((id) => document.getElementById(id)).filter(Boolean);

  function zeigen(merken) {
    bereiche.forEach((b) => { b.hidden = false; });
    knopf.hidden = true;
    if (merken) {
      try { localStorage.setItem(schluessel, "1"); } catch (e) { /* private window: open for this page only */ }
    }
  }

  let gemerkt = false;
  try { gemerkt = localStorage.getItem(schluessel) === "1"; } catch (e) { gemerkt = false; }
  const suche = new URLSearchParams(location.search);
  // Jumps into the comparison (thumbnail link) and links with ?weg=tabelle open the table path directly.
  if (gemerkt || suche.get("weg") === "tabelle" || suche.has("stelle") || location.hash.startsWith("#original-seite")) {
    zeigen(!gemerkt);
    if (location.hash) {
      const ziel = document.getElementById(location.hash.slice(1));
      if (ziel) ziel.scrollIntoView();
    }
  }
  knopf.addEventListener("click", () => {
    zeigen(true);
    const erstes = bereiche.find((b) => b.id === "tabelle-inhalt") || bereiche[0];
    if (erstes) erstes.scrollIntoView();
  });
})();
