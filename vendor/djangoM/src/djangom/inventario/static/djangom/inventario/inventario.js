/* djangom.inventario — dos ayudas de captura, vanilla y sin dependencias. Sin JS las pantallas funcionan igual.

   - input[data-dm-inv-producto] dentro de un elemento con data-dm-inv-buscar="<url>": propone productos
     inventariables mientras se escribe, desde el JSON de búsqueda del catálogo ({resultados: [{codigo, nombre,
     inventariable}]}), en un <datalist> nativo. El valor del campo es el código: el servidor lo resuelve.
   - table[data-dm-inv-hoja]: la captura del conteo se lleva como una hoja. Enter y flecha abajo bajan a la siguiente
     fila, Mayús+Enter y flecha arriba suben; Enter no envía el formulario (se guarda con el botón o Ctrl+Enter).
*/
(function () {
  "use strict";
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
  if (window.djangomInventario) return;
  window.djangomInventario = true;

  const ESPERA_MS = 200;
  let siguienteId = 0;

  function autocompletar(campo, url) {
    const lista = document.createElement("datalist");
    lista.id = "dm-inv-productos-" + ++siguienteId;
    campo.after(lista);
    campo.setAttribute("list", lista.id);
    let reloj = null;
    let ultima = "";
    let control = null;

    async function buscar(texto) {
      if (control) control.abort();
      control = new AbortController();
      try {
        const respuesta = await fetch(url + "?q=" + encodeURIComponent(texto), {
          headers: { Accept: "application/json", "X-Requested-With": "XMLHttpRequest" },
          credentials: "same-origin",
          signal: control.signal,
        });
        if (!respuesta.ok) return;
        const datos = await respuesta.json();
        lista.replaceChildren(
          ...(datos.resultados || [])
            .filter((p) => p.inventariable)
            .map((p) => {
              const opcion = document.createElement("option");
              opcion.value = p.codigo;
              opcion.label = p.nombre;
              opcion.textContent = p.nombre;
              return opcion;
            })
        );
      } catch (error) {
        if (error.name !== "AbortError") lista.replaceChildren();
      }
    }

    campo.addEventListener("input", () => {
      const texto = campo.value.trim();
      if (texto.length < 2 || texto === ultima) return;
      ultima = texto;
      clearTimeout(reloj);
      reloj = setTimeout(() => buscar(texto), ESPERA_MS);
    });
  }

  function hoja(tabla) {
    tabla.addEventListener("keydown", (evento) => {
      const campo = evento.target;
      if (!(campo instanceof HTMLInputElement)) return;
      if (evento.key === "Enter" && (evento.ctrlKey || evento.metaKey)) return; // Ctrl+Enter sí guarda
      let paso = 0;
      if (evento.key === "Enter") paso = evento.shiftKey ? -1 : 1;
      else if (evento.key === "ArrowDown") paso = 1;
      else if (evento.key === "ArrowUp") paso = -1;
      if (!paso) return;
      evento.preventDefault();
      const campos = Array.from(tabla.querySelectorAll("input:not([type=hidden]):not([disabled])"));
      const destino = campos[campos.indexOf(campo) + paso];
      if (destino) {
        destino.focus();
        destino.select();
      }
    });
  }

  function iniciar() {
    document.querySelectorAll("[data-dm-inv-buscar] input[data-dm-inv-producto]").forEach((campo) => {
      if (campo.dataset.dmInvListo) return;
      campo.dataset.dmInvListo = "1";
      arrancar("inventario/inventario", campo, (c) => autocompletar(c, c.closest("[data-dm-inv-buscar]").dataset.dmInvBuscar));
    });
    document.querySelectorAll("table[data-dm-inv-hoja]").forEach((tabla) => {
      if (tabla.dataset.dmInvListo) return;
      tabla.dataset.dmInvListo = "1";
      arrancar("inventario/inventario", tabla, hoja);
    });
    arrancar("inventario/inventario", document.documentElement);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciar);
  else iniciar();
})();
