/* djangoM ui — htmx, si la página lo trae (sin requerirlo): otra sesión, sesión vencida, errores, un solo envío y
   diálogos destino de un intercambio, con las mismas piezas que el envío por fetch.
   Va al final, después de navegacion.js (ver el comentario inicial de nucleo.js). No lee atributos data-* propios.
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  if (!ui || !ui._) { console.error("djangom/ui/htmx.js se carga después de nucleo.js"); return; }
  if (ui._.cargados.has("htmx")) return;
  ui._.cargados.add("htmx");
  const { avisar, RECARGAR, programar, textoError, otraSesion, recargarConOtraSesion, pintarErrores, enviando, ultimoBoton, bloquear, liberar, liberarDespues, abridores, prepararDialogo, enfocarDialogo, sesionVencida, guardarAlSalir } = ui._;

  // htmx, si está (sin requerirlo).
  function leerJSON(texto) {
    try { return JSON.parse(texto); } catch (e) { return null; }
  }
  const formDe = (elt) => (elt && elt.closest ? elt.closest("form") : null);

  // En captura y antes que los demás: otra sesión no pinta nada; la sesión vencida (204 + HX-Redirect + X-CRM-Sesion)
  // guarda el borrador antes de que htmx se vaya al login. htmx 2 navega con HX-Redirect antes de fijar
  // detail.successful: se decide aquí, con el estado HTTP (Creativo).
  document.addEventListener("htmx:beforeOnLoad", (ev) => {
    const xhr = ev.detail.xhr;
    if (!xhr) return;
    const verbo = ((ev.detail.requestConfig && ev.detail.requestConfig.verb) || "get").toLowerCase();
    const quien = xhr.getResponseHeader("X-CRM-Usuario");
    if (otraSesion(quien)) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      recargarConOtraSesion(quien, verbo !== "get" && !(xhr.status >= 200 && xhr.status < 300));
      return;
    }
    if (xhr.getResponseHeader("X-CRM-Sesion") === "vencida") {
      guardarAlSalir(formDe(ev.detail.elt));
    }
  }, true);

  document.addEventListener("htmx:responseError", (ev) => {
    const xhr = ev.detail.xhr;
    const verbo = ev.detail.requestConfig && ev.detail.requestConfig.verb;
    const json = (xhr.getResponseHeader("Content-Type") || "").includes("json") ? leerJSON(xhr.responseText) : null;
    if (xhr.status === 401 && json) { sesionVencida(json, formDe(ev.detail.elt)); return; }
    const form = formDe(ev.detail.elt);
    if (form && json && json.errores) { pintarErrores(form, json); return; }
    const texto = (json && json.error) || textoError(xhr.status, verbo, (n) => xhr.getResponseHeader(n));
    avisar(texto, "error", (json && json.recargar) || xhr.getResponseHeader("X-CRM-Error") === "csrf" ? { accion: RECARGAR } : null);
  });
  document.addEventListener("htmx:sendError", (ev) => {
    avisar(textoError(0, ev.detail.requestConfig && ev.detail.requestConfig.verb), "error");
  });

  document.addEventListener("htmx:beforeRequest", (ev) => {
    const verbo = ((ev.detail.requestConfig && ev.detail.requestConfig.verb) || "").toLowerCase();
    const form = formDe(ev.detail.elt);
    if (form && verbo && verbo !== "get") bloquear(form, ultimoBoton.get(form));
  });
  document.addEventListener("htmx:afterRequest", (ev) => {
    const form = formDe(ev.detail.elt);
    if (!form || !enviando.has(form)) return;
    // Con HX-Redirect el navegador ya va a otra página: el botón sigue ocupado hasta que se vaya.
    if (ev.detail.xhr && ev.detail.xhr.getResponseHeader("HX-Redirect")) liberarDespues(form);
    else liberar(form);
  });

  // Un intercambio cuyo destino es un <dialog> lo abre; dentro de lo nuevo, el resumen de errores toma el foco.
  document.addEventListener("htmx:afterSwap", (ev) => {
    const destino = ev.detail.target;
    if (!(destino instanceof Element)) return;
    destino.querySelectorAll(".dm-toast").forEach(programar);
    if (destino instanceof HTMLDialogElement) {
      prepararDialogo(destino);
      if (!destino.open) {
        abridores.set(destino, ev.detail.requestConfig && ev.detail.requestConfig.elt);
        destino.showModal();
      }
      enfocarDialogo(destino);
      return;
    }
    const resumen = destino.querySelector("[data-dm-resumen-errores]");
    if (resumen) resumen.focus();
  });
  ui._.arrancar("ui/htmx", document.documentElement);
})();
