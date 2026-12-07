/* Captura de la orden de compra: precarga el descuento fijo del proveedor en los renglones. Un descuento escrito a mano
   no se toca: al cambiar de proveedor solo se reemplazan los vacíos y los que traían el del proveedor anterior.
   Solo en el alta: al editar, la plantilla no trae `oc-descuentos`, igual que _formset_enviado en el servidor. */
(function () {
  const form = document.querySelector("form[data-dm-documento-captura]");
  const datos = document.getElementById("oc-descuentos");
  if (!form || !datos) return;
  const descuentos = JSON.parse(datos.textContent);
  const proveedor = form.querySelector('[name="proveedor"]');
  const lista = form.querySelector("[data-dm-documento-renglones]");
  const aviso = form.querySelector("[data-oc-aviso-descuento]");
  const de = (pk) => descuentos[pk] || "";
  const campos = (raiz) => raiz.querySelectorAll('input[name$="-descuento_porcentaje"]');
  let anterior = de(proveedor.value);

  function pintarAviso() {
    aviso.hidden = !anterior;
    aviso.textContent = anterior ? `Este proveedor tiene ${anterior} % de descuento fijo: ya va en cada partida. Para quitarlo, escribe 0.` : "";
  }

  function precargar() {
    const nuevo = de(proveedor.value);
    campos(lista).forEach((campo) => {
      const traiaElAnterior = anterior !== "" && campo.value !== "" && Number(campo.value) === Number(anterior);
      if (campo.value === "" || traiaElAnterior) campo.value = nuevo;
    });
    anterior = nuevo;
    pintarAviso();
  }

  // captura.js recalcula cuando el mismo «change» sube al formulario: para entonces los campos ya están puestos.
  proveedor.addEventListener("change", precargar);
  new MutationObserver((cambios) => {
    cambios.forEach((c) => c.addedNodes.forEach((nodo) => {
      if (nodo.nodeType === 1) campos(nodo).forEach((campo) => { if (campo.value === "") campo.value = de(proveedor.value); });
    }));
  }).observe(lista, { childList: true });
  pintarAviso();
})();
