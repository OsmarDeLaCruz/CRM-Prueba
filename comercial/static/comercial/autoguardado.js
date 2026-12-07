/* Autoguardado del borrador de la cotización (pedido de COEBSA del 2026-11-06; el original guardaba cada 60 s).

   Cada minuto, si hubo cambios, hay cliente y al menos una partida con producto o descripción, manda el mismo
   formulario al mismo destino que «Guardar cotización», con `autoguardado=1`. El servidor guarda con las reglas de
   siempre (comercial.servicios.guardar_cotizacion) y responde JSON; si algo no valida, no guarda y aquí solo se avisa:
   nada de lo escrito se toca.

   Lo que cambia tras un guardado y este archivo pone al día sin recargar:
   - Cotización nueva: ya existe, así que el formulario pasa a enviarse a su «Editar» (también la barra de
     direcciones, para que recargar no la duplique), lleva su id para el recálculo y la razón social queda fija, como
     en la pantalla de editar.
   - Cada guardado vuelve a crear las partidas: los renglones reciben su id nuevo, con el que el siguiente guardado
     conserva su acoplamiento y su foto.
   - La foto recién subida ya está guardada: el campo se vacía para no volver a subirla.

   Al salir también se guarda (pedido de COEBSA del 2026-11-12): con un clic en un enlace del panel espera a que
   termine el guardado y sigue; al cerrar la pestaña, recargar o volver atrás lo manda con sendBeacon (`salida=1`).
   Una cotización nueva que nació así queda como borrador de quien la escribió, y al abrir «Nueva cotización» se le
   ofrece continuarla o eliminarla (comercial/cotizaciones/borradores.html).

   Si «Guardar cotización» se oprime con un autoguardado en camino, espera a que termine: dos altas a la vez
   duplicarían la cotización. Sin JavaScript no hay autoguardado y la pantalla funciona igual. */
(function () {
  "use strict";
  const form = document.querySelector("form[data-co-cotizacion][data-co-autoguardado]");
  if (!form || !window.fetch || !window.FormData) return;
  const CADA_MS = (Number(form.dataset.coAutoguardado) || 60) * 1000;
  const estado = document.querySelector("[data-co-autoguardado-estado]");
  let destino = window.location.pathname + window.location.search;
  let sucio = false;
  let enVuelo = null;
  let enviando = false;

  function decir(texto, tono) {
    if (!estado) return;
    estado.textContent = texto;
    if (tono) estado.dataset.tono = tono; else delete estado.dataset.tono;
  }
  const hora = () => new Date().toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" });

  const marcar = () => { sucio = true; };
  form.addEventListener("input", marcar);
  form.addEventListener("change", marcar);
  // Agregar, quitar y mover renglones es de captura.js y no dispara «input».
  form.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-dm-documento-agregar], [data-dm-documento-quitar], [data-dm-documento-subir], [data-dm-documento-bajar]")) marcar();
  });

  const valor = (raiz, sufijo) => {
    const campo = raiz.querySelector(`[name$="${sufijo}"]`);
    return campo ? campo.value.trim() : "";
  };
  function hayQueGuardar() {
    const cliente = form.querySelector('[name="cliente"]');
    if (!cliente || !cliente.value) return false;
    return Array.from(form.querySelectorAll("[data-dm-documento-renglon]:not([hidden])"))
      .some((r) => valor(r, "-producto") || valor(r, "-descripcion"));
  }

  function datosDelFormulario() {
    const datos = new FormData(form);
    // cotizaciones.js le quita el `name` a la foto elegida para no subirla en cada recálculo: aquí sí viaja.
    const fotos = [];
    form.querySelectorAll("[data-co-foto][data-co-nombre]").forEach((el) => {
      if (el.files && el.files[0]) { datos.set(el.dataset.coNombre, el.files[0]); fotos.push(el); }
    });
    datos.set("autoguardado", "1");
    return { datos, fotos };
  }

  // `d`: la respuesta de djangom.web.vistas.responder, con lo que agrega el editor (url_editar, folio, partidas).
  function alDia(d, fotos) {
    if (d.url_editar && destino !== d.url_editar) {
      destino = d.url_editar;
      form.setAttribute("action", d.url_editar);
      window.history.replaceState(null, "", d.url_editar);
      let id = form.querySelector('input[name="cotizacion"]');
      if (!id) {
        id = document.createElement("input");
        id.type = "hidden";
        id.name = "cotizacion";
        form.appendChild(id);
      }
      id.value = d.id;
      const razon = form.querySelector('[name="razon_social"]');
      if (razon) razon.disabled = true;
      const oportunidad = form.querySelector('[name="oportunidad"]');
      if (oportunidad) oportunidad.value = "";
    }
    Object.entries(d.partidas || {}).forEach(([prefijo, pk]) => {
      const campo = form.querySelector(`[name="${prefijo}-id"]`);
      if (campo) campo.value = pk;
    });
    fotos.forEach((el) => {
      const caja = el.closest("[data-co-foto-caja]");
      el.value = "";
      if (!caja) return;
      const previa = caja.querySelector("[data-co-foto-previa]");
      const quitar = caja.querySelector("[data-co-foto-quitar-caja]");
      if (previa && previa.src) previa.dataset.coOriginal = previa.src;
      if (quitar) quitar.hidden = false;
    });
  }

  function guardar() {
    if (!sucio || enVuelo || enviando || !hayQueGuardar()) return null;
    const { datos, fotos } = datosDelFormulario();
    sucio = false;
    decir("Guardando…");
    enVuelo = window.fetch(destino, {
      method: "POST", body: datos, credentials: "same-origin",
      headers: { "X-Requested-With": "XMLHttpRequest", Accept: "application/json" },
    }).then((r) => r.json().then((cuerpo) => ({ ok: r.ok && cuerpo.ok !== false, cuerpo })))
      .then(({ ok, cuerpo }) => {
        if (!ok) throw new Error(cuerpo.error || "");
        alDia(cuerpo, fotos);
        const folio = cuerpo.folio ? ` (${cuerpo.folio})` : "";
        decir(`Borrador guardado a las ${hora()}${folio}.`, "bien");
      })
      .catch((error) => {
        // Lo escrito sigue en pantalla: se vuelve a intentar al siguiente minuto o con «Guardar cotización».
        sucio = true;
        decir(error.message || "No se pudo guardar automáticamente; usa «Guardar cotización».", "aviso");
      })
      .finally(() => { enVuelo = null; });
    return enVuelo;
  }

  window.setInterval(guardar, CADA_MS);

  // Cambiar de vista con un enlace: se guarda y después se navega. Si no hay nada que guardar, el enlace sigue normal.
  document.addEventListener("click", (ev) => {
    const enlace = ev.target.closest("a[href]");
    if (!enlace || ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    if (enlace.target && enlace.target !== "_self") return;
    if (enlace.hasAttribute("download") || enlace.origin !== window.location.origin) return;
    if (enlace.pathname === window.location.pathname && enlace.search === window.location.search) return;
    if (enviando || (!enVuelo && !(sucio && hayQueGuardar()))) return;
    ev.preventDefault();
    const ir = () => window.location.assign(enlace.href);
    Promise.resolve(enVuelo || guardar()).then(ir, ir);
  }, true);

  // Cerrar la pestaña, recargar o volver atrás: el navegador no espera una respuesta, así que va por sendBeacon.
  window.addEventListener("pagehide", () => {
    if (enviando || enVuelo || !sucio || !hayQueGuardar() || !navigator.sendBeacon) return;
    const { datos } = datosDelFormulario();
    datos.set("salida", "1");
    if (navigator.sendBeacon(destino, datos)) sucio = false;
  });

  form.addEventListener("submit", (ev) => {
    if (!enVuelo) { enviando = true; return; }
    ev.preventDefault();
    ev.stopImmediatePropagation();
    const boton = ev.submitter;
    enVuelo.finally(() => {
      if (form.requestSubmit) form.requestSubmit(boton || undefined); else form.submit();
    });
  }, true);
})();
