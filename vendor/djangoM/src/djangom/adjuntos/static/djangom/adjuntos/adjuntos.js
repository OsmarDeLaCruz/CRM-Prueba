/* Zona para soltar archivos de djangom.adjuntos (templates/djangom/adjuntos/del_objeto.html). Portado de cimejal.
   [data-dm-dropzone] es el <label> que envuelve el input file: sin este JS se elige con el input y se sube con el
   botón. Con él, soltar archivos encima los pone en el input y el texto dice cuáles van.
   Se carga una vez por página, con defer, desde {% static 'djangom/adjuntos/adjuntos.js' %}. */
(function () {
  // data-dm-listo junta el nombre de cada script que terminó su arranque en un elemento (<html> para lo de toda la
  // página); lo esperan las pruebas en navegador (djangom.pruebas.navegador). Cada raíz arranca en su try: el error de
  // una se reporta y no apaga a las demás.
  function arrancar(nombre, raiz, init) {
    try {
      if (init) init(raiz);
    } catch (error) {
      console.error("djangom " + nombre + ":", error);
      return;
    }
    var hechos = (raiz.getAttribute("data-dm-listo") || "").split(" ").filter(Boolean);
    if (hechos.indexOf(nombre) < 0) raiz.setAttribute("data-dm-listo", hechos.concat(nombre).join(" "));
  }
  if (window.djangomAdjuntos) return;
  window.djangomAdjuntos = true;

  function nombrar(zona, input) {
    const texto = zona.querySelector("[data-dm-dropzone-texto]");
    if (!texto) return;
    const n = input.files ? input.files.length : 0;
    texto.textContent = n === 1 ? input.files[0].name : n > 1 ? `${n} archivos elegidos` : texto.dataset.vacio || "";
  }

  function preparar(zona) {
    if (zona.dataset.dmDropzonePreparada) return;
    zona.dataset.dmDropzonePreparada = "1";
    const input = zona.querySelector("input[type=file]");
    if (!input) return;
    ["dragenter", "dragover"].forEach((t) =>
      zona.addEventListener(t, (e) => {
        e.preventDefault();
        zona.classList.add("dm-encima");
      })
    );
    ["dragleave", "drop"].forEach((t) =>
      zona.addEventListener(t, (e) => {
        e.preventDefault();
        zona.classList.remove("dm-encima");
      })
    );
    zona.addEventListener("drop", (e) => {
      if (!e.dataTransfer || !e.dataTransfer.files.length) return;
      input.files = e.dataTransfer.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
    input.addEventListener("change", () => nombrar(zona, input));
  }

  function todas() {
    document.querySelectorAll("[data-dm-dropzone]").forEach((zona) => arrancar("adjuntos/adjuntos", zona, preparar));
    arrancar("adjuntos/adjuntos", document.documentElement);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", todas);
  else todas();
  // htmx: lo que llega en un fragmento también se prepara.
  document.addEventListener("htmx:afterSwap", todas);
})();
