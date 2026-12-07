/* djangoM ui — formularios: envío por fetch, errores por campo, un solo envío y confirmación.
   Va después de nucleo.js (ver su comentario inicial). Publica en window.djangomUi confirmar, pintarErrores y
   limpiarErrores.

   Convenciones (atributos data-*), con el hallazgo de origen:
   - form[data-dm-form]          se envía por fetch y espera el JSON de `responder`. Con error (400/422) pinta cada
     ="recargar|cerrar|quedar"   error junto a su campo (aria-invalid, aria-describedby) y un resumen con foco
                                 (cimejal D2, Creativo H09). Con éxito: «recargar» (por defecto) va a `next` del propio
                                 sitio o recarga, sin sumar al historial y con el aviso en messages (X-CRM-Recargar);
                                 «cerrar» cierra su <dialog> y avisa; «quedar» solo avisa. Siempre dispara
                                 `dm:guardado` en el form con el JSON. Un 302 seguido por fetch no es éxito
                                 (cimejal D1). Con 401, lo escrito queda como borrador y se recupera al volver
                                 (borradores.js).
     .dm-campo | [data-dm-campo] caja de un campo: su error va al final de la caja (sin caja, tras el control).
     [data-dm-errores-aqui]      dentro del form: dónde va el resumen de errores (por defecto, al inicio del form).
     input[type=hidden][data-dm-control="id"]  su error se pinta junto al control visible con ese id (el campo de
                                 texto de un autocompletar); sin él, el error de un hidden va al resumen.
   - form[data-dm-sin-guardia]   sin la guarda de un solo envío. Por defecto todo form POST manda un solo POST: el
                                 doble clic duplicaba altas (Creativo, auditoría 2026-10-09, con token_alta).
   - data-confirmar="Título"     en un form o en su botón de envío: pregunta en un <dialog> propio (nunca confirm())
     data-confirmar-detalle      antes de enviar; «Volver» tiene el foco. Con «Sí» se reenvía con el mismo botón
     data-confirmar-boton        (Creativo, confirmar de Pedidos y Producción).
     data-confirmar-peligro
   - [data-dm-resumen-errores]   resumen de errores pintado por el servidor (role="alert" tabindex="-1"): al cargar
                                 recibe el foco; sus enlaces #id llevan al campo y lo enfocan (cimejal, Creativo H09).
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  if (!ui || !ui._) { console.error("djangom/ui/formularios.js se carga después de nucleo.js"); return; }
  if (ui._.cargados.has("formularios")) return;
  ui._.cargados.add("formularios");
  const { avisar, enviarJSON, propia, nuevoId, RECARGAR, alCargar } = ui._;

  // Un solo envío por formulario (Creativo, auditoría 2026-10-09).
  // El doble clic en «Guardar» mandaba dos POST. No se desactiva el botón dentro de submit (saldría del POST si lleva
  // name/value): se marca el form y se cancela lo que llegue después. El servidor debe ser idempotente de todos modos.
  const enviando = new WeakMap(); // form → { boton, previo, temporizador }
  const ultimoBoton = new WeakMap();
  const SELECTOR_HTMX = "[hx-post],[hx-put],[hx-patch],[hx-delete],[data-hx-post],[data-hx-put],[data-hx-patch],[data-hx-delete]";
  const esHtmx = (form) => form.matches(SELECTOR_HTMX);
  const esPost = (form) => (form.getAttribute("method") || "").toLowerCase() === "post" || esHtmx(form);

  function bloquear(form, boton) {
    if (enviando.has(form)) return;
    boton = boton || form.querySelector("button:not([type]), [type=submit]");
    const estado = { boton, previo: boton ? boton.getAttribute("aria-disabled") : null, temporizador: null };
    enviando.set(form, estado);
    form.setAttribute("aria-busy", "true");
    if (boton) { boton.classList.add("dm-ocupado"); boton.setAttribute("aria-disabled", "true"); }
  }
  function liberar(form) {
    const estado = enviando.get(form);
    if (!estado) return;
    clearTimeout(estado.temporizador);
    enviando.delete(form);
    form.removeAttribute("aria-busy");
    if (estado.boton) {
      estado.boton.classList.remove("dm-ocupado");
      if (estado.previo === null) estado.boton.removeAttribute("aria-disabled");
      else estado.boton.setAttribute("aria-disabled", estado.previo);
    }
  }
  // Si la página sigue aquí mucho después (Detener, red caída, la respuesta fue una descarga), se libera.
  function liberarDespues(form) {
    const estado = enviando.get(form);
    if (estado) estado.temporizador = setTimeout(() => liberar(form), 20000);
  }

  // Confirmación con <dialog> propio (Creativo).
  /* confirmar({ titulo, detalle, boton, peligro, abridor }) → Promise<boolean>. «Volver» arranca con el foco: lo seguro.
     Se apila sobre un diálogo abierto (otro modal), sin tocar lo que había en él. */
  function confirmar(opciones) {
    opciones = opciones || {};
    const d = document.createElement("dialog");
    if (typeof d.showModal !== "function") {
      return Promise.resolve(window.confirm([opciones.titulo, opciones.detalle].filter(Boolean).join("\n\n")));
    }
    return new Promise((resolver) => {
      d.className = "dm-dialogo dm-confirmar";
      d.setAttribute("role", "alertdialog");
      const titulo = document.createElement("h2");
      titulo.id = "dm-confirmar-" + Date.now();
      titulo.textContent = opciones.titulo || "¿Seguro?";
      d.setAttribute("aria-labelledby", titulo.id);
      d.append(titulo);
      if (opciones.detalle) {
        const p = document.createElement("p");
        p.textContent = opciones.detalle;
        p.id = titulo.id + "-detalle";
        d.setAttribute("aria-describedby", p.id);
        d.append(p);
      }
      const pie = document.createElement("div");
      pie.className = "dm-confirmar-pie";
      const volver = document.createElement("button");
      volver.type = "button";
      volver.className = "dm-btn";
      volver.textContent = "Volver";
      const si = document.createElement("button");
      si.type = "button";
      si.className = "dm-btn " + (opciones.peligro ? "dm-btn-peligro" : "dm-btn-primario");
      si.dataset.dmConfirmarSi = "";
      si.textContent = opciones.boton || "Sí, continuar";
      pie.append(volver, si);
      d.append(pie);
      let respuesta = false;
      volver.addEventListener("click", () => d.close());
      si.addEventListener("click", () => { respuesta = true; d.close(); });
      d.addEventListener("close", () => { d.remove(); resolver(respuesta); }, { once: true }); // también Escape
      document.body.append(d);
      ui.abrirDialogo(d, { sinForm: true, abridor: opciones.abridor });
      volver.focus();
    });
  }

  /* data-confirmar en el form o en su botón. En window y en captura: corre antes que la guarda de un solo envío y que
     htmx, y el envío detenido no los alcanza. La marca data-dm-confirmado vive solo durante el reenvío (requestSubmit
     dispara submit en el acto): si el navegador lo frena por un campo inválido, el siguiente intento vuelve a preguntar. */
  window.addEventListener("submit", (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement) || form.dataset.dmConfirmado) return;
    const boton = ev.submitter && ev.submitter.hasAttribute("data-confirmar") ? ev.submitter : null;
    const fuente = boton || (form.hasAttribute("data-confirmar") ? form : null);
    if (!fuente) return;
    ev.preventDefault();
    ev.stopImmediatePropagation();
    const submitter = ev.submitter;
    confirmar({
      titulo: fuente.dataset.confirmar, detalle: fuente.dataset.confirmarDetalle,
      boton: fuente.dataset.confirmarBoton, peligro: fuente.hasAttribute("data-confirmar-peligro"),
      abridor: submitter || null,
    }).then((si) => {
      if (!si) return;
      form.dataset.dmConfirmado = "1";
      try {
        if (form.requestSubmit) form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
        else form.submit();
      } finally { delete form.dataset.dmConfirmado; }
    });
  }, true);

  // La guarda: en captura en document, después de confirmar y antes que htmx y que el envío por fetch.
  document.addEventListener("submit", (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement) || !esPost(form) || form.hasAttribute("data-dm-sin-guardia")) return;
    if (form.target && form.target !== "_self") return;
    if (enviando.has(form)) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      return;
    }
    ultimoBoton.set(form, ev.submitter);
    if (esHtmx(form) || form.hasAttribute("data-dm-form")) return; // se bloquean en su propio camino
    bloquear(form, ev.submitter);
    // Al terminar el evento: si otro manejador lo canceló, se libera.
    setTimeout(() => { if (ev.defaultPrevented) liberar(form); else liberarDespues(form); }, 0);
  }, true);

  // Errores por campo (cimejal D2, Creativo H09).
  function controlDe(form, nombre) {
    let c = form.elements.namedItem(nombre);
    if (c && !(c instanceof Element)) c = c[0]; // RadioNodeList
    return c || null;
  }

  function etiquetaDe(control) {
    const etiqueta = control.labels && control.labels[0];
    const grupo = (control.type === "radio" || control.type === "checkbox") && control.closest("fieldset");
    const leyenda = grupo && grupo.querySelector("legend");
    const texto = (leyenda || etiqueta || {}).textContent || "";
    return texto.replace(/\s+/g, " ").replace(/[*:]\s*$/, "").trim();
  }

  function limpiarErrores(form) {
    form.querySelectorAll("[data-dm-error]").forEach((n) => n.remove());
    form.querySelectorAll(".dm-con-error").forEach((n) => n.classList.remove("dm-con-error"));
    form.querySelectorAll("[data-dm-invalido]").forEach(desmarcar);
  }

  function desmarcar(c) {
    c.removeAttribute("aria-invalid");
    delete c.dataset.dmInvalido;
    const previo = c.dataset.dmDescritoPrevio;
    if (previo) c.setAttribute("aria-describedby", previo);
    else c.removeAttribute("aria-describedby");
    delete c.dataset.dmDescritoPrevio;
  }

  function marcar(c, idError) {
    c.dataset.dmInvalido = "";
    c.setAttribute("aria-invalid", "true");
    const previo = c.getAttribute("aria-describedby");
    if (previo) c.dataset.dmDescritoPrevio = previo;
    c.setAttribute("aria-describedby", (previo ? previo + " " : "") + idError);
  }

  /* pintarErrores(form, { error, errores: { nombre: [mensajes], __all__: [...] } }): cada error junto a su campo y un
     resumen arriba del form (role=alert, con foco) con enlaces a cada campo. Lo que no tiene campo visible va al resumen. */
  function pintarErrores(form, datos) {
    limpiarErrores(form);
    const renglones = []; // { texto, id }
    const generales = [];
    Object.entries((datos && datos.errores) || {}).forEach(([nombre, mensajes]) => {
      mensajes = [].concat(mensajes).map(String);
      let control = nombre === "__all__" ? null : controlDe(form, nombre);
      // Un hidden que lleva el valor de otro control (el id de autocompletar.js): el error va junto al que se ve.
      if (control && control.type === "hidden" && control.dataset.dmControl) control = document.getElementById(control.dataset.dmControl) || control;
      if (!control || control.type === "hidden" || control.closest("[hidden]")) { generales.push(...mensajes); return; }
      const opcion = control.type === "radio" || control.type === "checkbox";
      const grupo = opcion ? form.querySelectorAll(`[name="${CSS.escape(nombre)}"]`) : [control];
      const ancla = (opcion && control.closest("fieldset")) || control;
      const caja = ancla.closest(".dm-campo, [data-dm-campo]");
      const ul = document.createElement("ul");
      const n = nuevoId();
      ul.className = "dm-errores";
      ul.id = "dm-error-" + n;
      ul.dataset.dmError = "";
      mensajes.forEach((m) => { const li = document.createElement("li"); li.textContent = m; ul.append(li); });
      if (caja) { caja.classList.add("dm-con-error"); caja.append(ul); }
      else ancla.after(ul);
      grupo.forEach((c) => marcar(c, ul.id));
      if (!control.id) control.id = "dm-campo-" + n;
      const etiqueta = etiquetaDe(control);
      mensajes.forEach((m) => renglones.push({ texto: etiqueta ? `${etiqueta}: ${m}` : m, id: control.id }));
    });
    if (!generales.length && !renglones.length) generales.push((datos && datos.error) || "No se pudo guardar.");
    const resumen = document.createElement("div");
    resumen.className = "dm-resumen-errores";
    resumen.setAttribute("role", "alert");
    resumen.tabIndex = -1;
    resumen.dataset.dmError = "";
    resumen.dataset.dmResumenErrores = "";
    if (generales.length) {
      const p = document.createElement("p");
      p.className = "dm-resumen-general";
      p.textContent = generales.join(" ");
      resumen.append(p);
    }
    if (renglones.length) {
      const p = document.createElement("p");
      p.className = "dm-resumen-titulo";
      p.textContent = renglones.length === 1 ? "Revisa este dato:" : `Revisa estos ${renglones.length} datos:`;
      const ul = document.createElement("ul");
      renglones.forEach((r) => {
        const li = document.createElement("li");
        const a = document.createElement("a");
        a.href = "#" + r.id;
        a.textContent = r.texto;
        li.append(a);
        ul.append(li);
      });
      resumen.append(p, ul);
    }
    (form.querySelector("[data-dm-errores-aqui]") || form).prepend(resumen);
    resumen.focus();
    return resumen;
  }

  // Al corregir un campo se quitan su marca, su texto y su renglón del resumen: ya no es el valor rechazado (H09).
  function quitarError(ev) {
    const c = ev.target;
    if (!c || !c.matches || !c.matches("[data-dm-invalido]")) return;
    const form = c.form || document;
    const grupo = c.name && (c.type === "radio" || c.type === "checkbox")
      ? [...form.querySelectorAll(`[name="${CSS.escape(c.name)}"]`)] : [c];
    const ids = new Set();
    grupo.forEach((n) => (n.getAttribute("aria-describedby") || "").split(/\s+/).forEach((t) => { if (t.startsWith("dm-error-")) ids.add(t); }));
    ids.forEach((id) => {
      const nodo = document.getElementById(id);
      if (nodo) { const caja = nodo.closest(".dm-con-error"); if (caja) caja.classList.remove("dm-con-error"); nodo.remove(); }
    });
    grupo.forEach((n) => { if (n.hasAttribute("data-dm-invalido")) desmarcar(n); });
    const ident = grupo[0] && grupo[0].id;
    const enlace = ident && form.querySelector(`.dm-resumen-errores a[href="#${CSS.escape(ident)}"]`);
    if (!enlace) return;
    const resumen = enlace.closest(".dm-resumen-errores");
    resumen.removeAttribute("role"); // ya se anunció: quitar un renglón no lo vuelve a leer
    form.querySelectorAll(`.dm-resumen-errores a[href="#${CSS.escape(ident)}"]`).forEach((a) => a.closest("li").remove());
    const quedan = resumen.querySelectorAll("li").length;
    const titulo = resumen.querySelector(".dm-resumen-titulo");
    if (!quedan && !resumen.querySelector(".dm-resumen-general")) resumen.remove();
    else if (!quedan && titulo) titulo.remove();
    else if (titulo) titulo.textContent = quedan === 1 ? "Revisa este dato:" : `Revisa estos ${quedan} datos:`;
  }
  document.addEventListener("input", quitarError);
  document.addEventListener("change", quitarError);

  // Enlaces del resumen (del servidor o de pintarErrores): llevan al campo y le pasan el foco (el ancla sola solo desplaza).
  document.addEventListener("click", (ev) => {
    const enlace = ev.target.closest && ev.target.closest("[data-dm-resumen-errores] a[href^='#']");
    if (!enlace || ev.defaultPrevented) return;
    const id = decodeURIComponent(enlace.hash.slice(1));
    const campo = document.getElementById(id) || document.getElementById(id + "_0");
    if (!campo) return;
    ev.preventDefault();
    campo.scrollIntoView({ block: "center" });
    campo.focus({ preventScroll: true });
  });

  // reset() no dispara change: casillas, radios, archivos y selects avisan para que se resincronice lo que dependa de ellos.
  function reiniciarForm(form) {
    form.reset();
    form.querySelectorAll("input[type=checkbox], input[type=radio], input[type=file], select").forEach((c) => {
      if (!c.hasAttribute("data-autosubmit")) c.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }

  // form[data-dm-form]: envío por fetch.
  // A dónde ir tras guardar: `next` si es del propio sitio; si no, la misma página. Un `next` ajeno solo puede venir de
  // un script (p. ej. un borrador plantado, cimejal t=24).
  function destinoPropio(form) {
    const next = form.elements.namedItem("next");
    const u = next && next.value ? propia(next.value) : null;
    return u ? u.href : window.location.href;
  }

  document.addEventListener("submit", async (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute("data-dm-form") || ev.defaultPrevented) return;
    ev.preventDefault();
    if (enviando.has(form)) return;
    // Los datos se arman antes de marcar el botón: el pulsado viaja con su name/value, como en un envío normal.
    let datos;
    try { datos = new FormData(form, ev.submitter || undefined); } catch (e) { datos = new FormData(form); }
    if (ev.submitter && ev.submitter.name && !datos.has(ev.submitter.name)) datos.append(ev.submitter.name, ev.submitter.value);
    bloquear(form, ev.submitter);
    const modo = form.dataset.dmForm || "recargar";
    const url = (ev.submitter && ev.submitter.hasAttribute("formaction") && ev.submitter.formAction) || form.action;
    const metodo = (form.getAttribute("method") || "post").toUpperCase();
    let respuesta;
    try {
      respuesta = await enviarJSON(url, {
        metodo, datos: metodo === "GET" ? undefined : datos, form,
        cabeceras: modo === "recargar" ? { "X-CRM-Recargar": "1" } : {},
      });
    } catch (err) {
      if (err.csrf) avisar(err.message, "error", { accion: RECARGAR });
      pintarErrores(form, { ...(err.datos || {}), error: (err.datos && err.datos.error) || err.message });
      liberar(form);
      return;
    }
    limpiarErrores(form);
    form.dispatchEvent(new CustomEvent("dm:guardado", { bubbles: true, detail: respuesta }));
    if (modo === "recargar") {
      window.location.replace(destinoPropio(form));
      liberarDespues(form); // ocupado mientras carga la página siguiente
      return;
    }
    const dlg = form.closest("dialog");
    if (modo === "cerrar" && dlg) {
      dlg.close();
      reiniciarForm(form);
    }
    if (respuesta.mensaje) avisar(respuesta.mensaje, "bien");
    liberar(form);
  });

  Object.assign(ui, { confirmar, pintarErrores, limpiarErrores });
  Object.assign(ui._, {
    enviando, ultimoBoton, bloquear, liberar, liberarDespues, confirmar, controlDe, limpiarErrores, pintarErrores,
    reiniciarForm,
  });

  alCargar(() => {
    // Resumen de errores del servidor: se centra y recibe el foco (se anuncia y no queda abajo de la página).
    const resumen = document.querySelector("[data-dm-resumen-errores]");
    if (resumen && !resumen.closest("dialog:not([open])")) {
      resumen.scrollIntoView({ block: "center" });
      resumen.focus({ preventScroll: true });
    }
  });
  ui._.arrancar("ui/formularios", document.documentElement);
})();
