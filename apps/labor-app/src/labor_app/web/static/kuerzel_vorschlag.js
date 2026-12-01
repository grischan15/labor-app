// New-customer form: fill the three letters with the app's suggestion while the name is typed.
// Once the user types into the field, it stays as they wrote it; emptying it lets the suggestion return.
// The name goes only in the POST body, never in a URL.
(function () {
  const feld = document.getElementById("neu-buchstaben");
  if (!feld) return;
  const form = feld.form;
  const vorname = form.elements["vorname"];
  const nachname = form.elements["nachname"];
  let selbst = feld.value.trim() !== "";
  let anfrage = 0;

  feld.addEventListener("input", function () {
    feld.value = feld.value.toUpperCase();
    selbst = feld.value.trim() !== "";
    if (!selbst) vorschlagen();
  });

  async function vorschlagen() {
    if (selbst) return;
    const nr = ++anfrage;
    const daten = new URLSearchParams({ vorname: vorname.value, nachname: nachname.value });
    try {
      const antwort = await fetch("/kunden/kuerzel-vorschlag", { method: "POST", body: daten });
      if (!antwort.ok) return;
      const json = await antwort.json();
      if (nr === anfrage && !selbst) feld.value = json.buchstaben;
    } catch (e) {
      // no suggestion: an empty field still means initials on the server
    }
  }

  vorname.addEventListener("input", vorschlagen);
  nachname.addEventListener("input", vorschlagen);
  if (!selbst && vorname.value && nachname.value) vorschlagen();
})();
