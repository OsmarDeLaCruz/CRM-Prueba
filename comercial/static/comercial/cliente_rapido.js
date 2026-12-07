/* Alta rápida de cliente desde la cotización o la oportunidad, sin salir de la pantalla.
   El diálogo es catalogos/_rapido.html en modo «cerrar»: formularios.js de djangoM lo envía por fetch, pinta los
   errores por campo y, al guardar, dispara `dm:guardado` con el JSON de catalogos.vistas_clientes.rapida
   ({id, nombre, persona}). Aquí solo se agrega el cliente al selector de la pantalla (`data-co-cliente-rapido` dice
   su name) y se deja elegido; si el alta trajo persona de contacto, también se agrega y se elige en el selector de
   contactos de la cotización. Lo demás que se haya capturado no se toca. */
(function () {
  "use strict";
  function opcion(valor, texto) {
    const o = document.createElement("option");
    o.value = String(valor);
    o.textContent = texto;
    return o;
  }

  document.addEventListener("dm:guardado", (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement) || !form.dataset.coClienteRapido) return;
    const datos = ev.detail || {};
    if (!datos.id) return;
    const destino = Array.from(document.querySelectorAll(`select[name="${form.dataset.coClienteRapido}"]`))
      .find((s) => !s.closest("dialog"));
    if (!destino) return;
    if (!destino.querySelector(`option[value="${datos.id}"]`)) destino.append(opcion(datos.id, datos.nombre || ""));
    const persona = document.querySelector("[data-co-persona]");
    if (persona && datos.persona) {
      const o = opcion(datos.persona.id, datos.persona.nombre);
      o.dataset.cliente = String(datos.id);
      persona.append(o);
    }
    destino.value = String(datos.id);
    // change: cotizaciones.js vuelve a filtrar los contactos por el cliente elegido.
    destino.dispatchEvent(new Event("change", { bubbles: true }));
    if (persona && datos.persona) persona.value = String(datos.persona.id);
    avisarFaltantes(destino, datos);
    destino.focus();
  });

  /* Un cliente que se da de alta sin RFC, código postal o régimen fiscal queda elegido, pero se avisa en la pantalla
     (no solo en el aviso que se va solo) de que no se le podrá facturar hasta completar su ficha. */
  function avisarFaltantes(destino, datos) {
    const previo = document.getElementById("co-aviso-cliente-incompleto");
    if (previo) previo.remove();
    if (!datos.faltan || !datos.faltan.length) return;
    const p = document.createElement("p");
    p.id = "co-aviso-cliente-incompleto";
    p.className = "dm-aviso";
    p.dataset.tono = "aviso";
    p.setAttribute("role", "alert");
    const fuerte = document.createElement("strong");
    fuerte.textContent = "Cliente agregado sin " + datos.faltan.join(" ni ") + ". ";
    p.append(fuerte, "No se podrá facturar hasta completarlo en su ficha.");
    const campo = destino.closest(".dm-campo") || destino.parentElement;
    campo.after(p);
  }
})();
