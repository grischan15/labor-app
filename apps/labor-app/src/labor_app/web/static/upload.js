// Drag & Drop auf die Ablage + Hinweis waehrend des Einlesens.
(function () {
  const formular = document.getElementById("upload");
  const ablage = document.getElementById("ablage");
  if (!formular || !ablage) return;
  const eingabe = ablage.querySelector("input[type=file]");
  ["dragenter", "dragover"].forEach((ev) =>
    ablage.addEventListener(ev, (e) => { e.preventDefault(); ablage.classList.add("aktiv"); }));
  ["dragleave", "drop"].forEach((ev) =>
    ablage.addEventListener(ev, (e) => { e.preventDefault(); ablage.classList.remove("aktiv"); }));
  ablage.addEventListener("drop", (e) => {
    if (e.dataTransfer.files.length) {
      eingabe.files = e.dataTransfer.files;
      formular.requestSubmit();
    }
  });
  eingabe.addEventListener("change", () => {
    ablage.querySelector("span").textContent = eingabe.files[0] ? eingabe.files[0].name : "PDF hierher ziehen oder klicken";
  });
  formular.addEventListener("submit", () => {
    document.getElementById("laeuft").hidden = false;
    formular.querySelector("button").disabled = true;
  });
})();
