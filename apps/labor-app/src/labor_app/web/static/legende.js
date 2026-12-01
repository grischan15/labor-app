// Picture legend for hints and side boxes (check page, redaction wizard): the app's own elements in small, in the
// lane colours of the flow rail (orange = template / every future report, green = this report only). Same look
// everywhere, so the user recognises on the page what a hint shows. Global: window.Legende.
(function () {
  "use strict";
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined && text !== null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  // art: "linie" (dashed line, black above), "kasten" (box), "flaeche" (black area), "punkt" (tapped spot),
  // "fund" (red dashed hit, tag "Name"), "hier" (box with tag "nur hier"). schild: tag text instead of the default.
  const SCHILD = { fund: "Name", hier: "nur hier" };
  function muster(art, schild) {
    const m = el("span", undefined, `legende-muster legende-muster--${art}`);
    m.setAttribute("aria-hidden", "true");
    const text = schild !== undefined ? schild : SCHILD[art];
    if (text) m.append(el("span", text));
    return m;
  }
  // One lane: art "vorlage" | "bericht", a title and points [[picture, text, schild?], ...].
  function bahn(art, titel, punkte) {
    const b = el("section", undefined, `legende-bahn legende-bahn--${art}`);
    b.append(el("h3", titel));
    const ul = el("ul", undefined, "legende-liste");
    punkte.forEach(([bild, text, schild]) => {
      const li = el("li");
      li.append(muster(bild, schild), el("span", text));
      ul.append(li);
    });
    b.append(ul);
    return b;
  }
  window.Legende = { muster, bahn };
})();
