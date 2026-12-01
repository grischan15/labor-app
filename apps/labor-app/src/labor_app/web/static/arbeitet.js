// Visible feedback while the app works (e.g. "PDF vorbereiten" renders and checks every page, which can take minutes).
// A layer over the whole window greys out and blocks the page, and a box in the middle of the screen shows the running
// time and a loading bar. It stays in view while scrolling, so nobody clicks below and wonders why nothing happens.
(function () {
  // <arbeitet-helfer>
  function wartetext(sekunden) {
    const zeit = sekunden < 60 ? `${sekunden} s` : `${Math.floor(sekunden / 60)} min ${sekunden % 60} s`;
    return `Die App arbeitet (seit ${zeit}). Bei Berichten mit vielen Seiten kann das einige Minuten dauern. `
      + "Bitte warten und das Fenster offen lassen.";
  }
  // </arbeitet-helfer>

  const VERZOEGERUNG_MS = 800;  // fast actions finish before the layer appears, so nothing flickers

  // Shows the layer after a short delay; returns a function that removes it again.
  function arbeitetZeigen() {
    const start = Date.now();
    let schicht = null, text = null, ticker = null;
    const tick = () => { text.textContent = wartetext(Math.round((Date.now() - start) / 1000)); };
    const timer = setTimeout(() => {
      schicht = document.createElement("div");
      schicht.className = "arbeitet-schicht";
      const box = document.createElement("div");
      box.className = "arbeitet-box";
      box.setAttribute("role", "status");
      text = document.createElement("p");
      const balken = document.createElement("div");
      balken.className = "arbeitet-balken";
      balken.append(document.createElement("span"));
      box.append(text, balken);
      schicht.append(box);
      document.body.append(schicht);
      document.body.setAttribute("aria-busy", "true");
      tick(); ticker = setInterval(tick, 1000);
    }, VERZOEGERUNG_MS);
    return () => {
      clearTimeout(timer); clearInterval(ticker);
      if (schicht) schicht.remove();
      document.body.removeAttribute("aria-busy");
    };
  }
  window.wartetext = wartetext;
  window.arbeitetZeigen = arbeitetZeigen;  // also used by pages that work via fetch (e.g. the PDF check page)

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (event.defaultPrevented || !(form instanceof HTMLFormElement)) return;
    if ((form.getAttribute("method") || "get").toLowerCase() !== "post") return;
    if (form.target && form.target !== "_self") return;
    arbeitetZeigen();  // the page navigates when the server answers, which removes the layer
  });

  // Menu group "Labore": a click outside or Escape closes it again.
  document.addEventListener("click", (event) => {
    document.querySelectorAll("details.menue-gruppe[open]").forEach((d) => { if (!d.contains(event.target)) d.open = false; });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") document.querySelectorAll("details.menue-gruppe[open]").forEach((d) => { d.open = false; });
  });

  // Back/forward cache: a page restored from history must not keep the layer.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    document.querySelectorAll(".arbeitet-schicht").forEach((el) => el.remove());
    document.body.removeAttribute("aria-busy");
  });
})();
