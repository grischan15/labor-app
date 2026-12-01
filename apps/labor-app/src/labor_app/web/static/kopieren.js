// Copy buttons: <button data-kopieren-von="<id>"> copies the value (input/textarea) or the text of that element.
(function () {
  "use strict";
  function text(el) {
    return (el.tagName === "INPUT" || el.tagName === "TEXTAREA") ? el.value : el.textContent;
  }
  function altweg(t) {  // no clipboard API (older browser): copy through a hidden textarea
    var f = document.createElement("textarea");
    f.value = t;
    f.setAttribute("readonly", "");
    f.style.position = "fixed";
    f.style.opacity = "0";
    document.body.appendChild(f);
    f.select();
    try { document.execCommand("copy"); } catch (e) { /* nothing more to try */ }
    document.body.removeChild(f);
    return Promise.resolve();
  }
  document.querySelectorAll("button[data-kopieren-von]").forEach(function (b) {
    b.addEventListener("click", function () {
      var el = document.getElementById(b.getAttribute("data-kopieren-von"));
      if (!el) return;
      var t = text(el).trim();
      var p = navigator.clipboard ? navigator.clipboard.writeText(t).catch(function () { return altweg(t); }) : altweg(t);
      var alt = b.textContent;
      p.then(function () {
        b.textContent = "Kopiert";
        setTimeout(function () { b.textContent = alt; }, 2000);
      });
    });
  });
})();
