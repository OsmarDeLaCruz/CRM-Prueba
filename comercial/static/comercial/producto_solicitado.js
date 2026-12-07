/* Producto pedido desde una partida de la cotización (comercial/_producto_solicitado.html). El botón «¿No está? Pedir
   producto nuevo» de cada renglón abre el diálogo y recuerda el renglón; formularios.js (djangoM) envía el formulario
   por fetch y, al guardar, dispara `dm:guardado` con el JSON de catalogos.vistas_solicitudes.solicitar
   ({id, codigo, nombre, descripcion, texto}). Aquí el producto queda elegido en ese renglón, como si se hubiera
   buscado, y se usa de inmediato; el precio se escribe a mano (el producto aún no tiene). */
(function () {
  "use strict";
  let renglon = null;

  document.addEventListener("click", (ev) => {
    const boton = ev.target.closest && ev.target.closest("[data-co-producto-nuevo]");
    if (boton) renglon = boton.closest("[data-dm-documento-renglon]");
  });

  document.addEventListener("dm:guardado", (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement) || !("coProductoSolicitado" in form.dataset)) return;
    const d = ev.detail || {};
    if (!d.id || !renglon) return;
    const en = (sufijo) => renglon.querySelector(`[name$="${sufijo}"]`);
    const oculto = en("-producto");
    const buscar = en("-buscar");
    const descripcion = en("-descripcion");
    if (oculto) oculto.value = String(d.id);
    if (buscar) { buscar.value = d.texto || ""; buscar.dispatchEvent(new Event("input", { bubbles: true })); }
    if (descripcion && !descripcion.value.trim()) {
      descripcion.value = d.descripcion || d.nombre || "";
      descripcion.dispatchEvent(new Event("input", { bubbles: true }));
    }
    const tipo = en("-tipo");
    if (tipo && tipo.value === "libre") { tipo.value = "catalogo"; tipo.dispatchEvent(new Event("change", { bubbles: true })); }
    const precio = en("-precio_unitario");
    if (precio) precio.focus();
    form.reset();
    renglon = null;
  });
})();
