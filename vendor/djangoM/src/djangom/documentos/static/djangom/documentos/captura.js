/* djangoM documentos — captura de partidas (captura.html de ventas y de compras). Estado: en incubación.
   Vanilla, sin dependencias; funciona sin djangom/ui pero usa window.djangomUi.avisar si está.

   - Renglones: agregar (desde <template data-dm-documento-vacia>, cambiando __prefix__), quitar (marca DELETE y lo
     esconde: el formset de Django lo descarta), subir y bajar (mueve el renglón; ORDER se reescribe con el orden de la
     pantalla antes de recalcular y de guardar).
   - Producto: autocompletar con el JSON del catálogo (form[data-buscar] → ?q=&lista=&cantidad=). Al elegir, deja el
     id, la descripción si estaba vacía, la unidad y el precio que eligió el servidor (precio_de con la lista y la
     cantidad). Escribir otra cosa borra el id: sin elegir, el servidor busca el código exacto.
   - Recálculo: cada cambio manda el formulario a form[data-calcular] (con una pausa) y pinta lo que vuelve: importe
     de cada renglón, el bloque de totales y, en ventas, las direcciones del cliente. Aquí no se suma ni se multiplica nada: los
     montos salen de djangom.impuestos (docs/dominio.md). Una respuesta vieja que llega tarde se descarta.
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
  arrancar("documentos/captura", document.documentElement);
  const form = document.querySelector("form[data-dm-documento-captura]");
  if (!form || form.dataset.dmDocumentoListo) return;
  form.dataset.dmDocumentoListo = "1";

  const lista = form.querySelector("[data-dm-documento-renglones]");
  const plantilla = form.querySelector("template[data-dm-documento-vacia]");
  const total = form.querySelector('input[name="partidas-TOTAL_FORMS"]');
  const urlCalcular = form.dataset.calcular;
  const urlBuscar = form.dataset.buscar;
  const PAUSA_MS = 300;
  let turno = 0;
  let espera = null;

  function avisar(texto) {
    if (window.djangomUi && window.djangomUi.avisar) window.djangomUi.avisar(texto, "error");
  }
  const renglones = () => Array.from(lista.querySelectorAll("[data-dm-documento-renglon]")).filter((r) => !r.hidden);
  const campo = (renglon, nombre) => renglon.querySelector(`[name="${renglon.dataset.prefijo}-${nombre}"]`);

  function numerar() {
    renglones().forEach((r, i) => {
      const orden = campo(r, "ORDER");
      if (orden) orden.value = String(i + 1);
    });
    const vivos = renglones();
    vivos.forEach((r, i) => {
      r.querySelector("[data-dm-documento-subir]").disabled = i === 0;
      r.querySelector("[data-dm-documento-bajar]").disabled = i === vivos.length - 1;
    });
  }

  function preparar(renglon) {
    renglon.querySelectorAll("[data-dm-documento-subir], [data-dm-documento-bajar], [data-dm-documento-quitar]").forEach((b) => { b.hidden = false; });
    const entrada = campo(renglon, "buscar");
    if (entrada && urlBuscar) combo(renglon, entrada);
  }

  function agregar() {
    const n = Number(total.value);
    const caja = document.createElement("div");
    caja.innerHTML = plantilla.innerHTML.replace(/__prefix__/g, String(n)).trim();
    const renglon = caja.firstElementChild;
    const cantidad = campo(renglon, "cantidad");
    if (cantidad && !cantidad.value) cantidad.value = "1";
    lista.appendChild(renglon);
    total.value = String(n + 1);
    preparar(renglon);
    numerar();
    campo(renglon, "buscar").focus();
  }

  function quitar(renglon) {
    const borrar = campo(renglon, "DELETE");
    if (borrar) borrar.checked = true;
    renglon.hidden = true;
    numerar();
    recalcular();
    const siguiente = renglones()[0];
    if (siguiente) campo(siguiente, "buscar").focus();
  }

  function mover(renglon, arriba) {
    const vivos = renglones();
    const i = vivos.indexOf(renglon);
    const otro = vivos[arriba ? i - 1 : i + 1];
    if (!otro) return;
    if (arriba) lista.insertBefore(renglon, otro);
    else lista.insertBefore(otro, renglon);
    numerar();
    renglon.querySelector(arriba ? "[data-dm-documento-subir]" : "[data-dm-documento-bajar]").focus();
    recalcular();
  }

  // Autocompletar (combobox de ARIA 1.2 con lista emergente).
  function combo(renglon, entrada) {
    const listaOpciones = renglon.querySelector('[role="listbox"]');
    const oculto = campo(renglon, "producto");
    let resultados = [];
    let activo = -1;
    let pedido = 0;
    let pausa = null;
    entrada.setAttribute("role", "combobox");
    entrada.setAttribute("aria-autocomplete", "list");
    entrada.setAttribute("aria-expanded", "false");
    entrada.setAttribute("aria-controls", listaOpciones.id);

    function cerrar() {
      listaOpciones.hidden = true;
      entrada.setAttribute("aria-expanded", "false");
      entrada.removeAttribute("aria-activedescendant");
      activo = -1;
    }
    function marcar(i) {
      const items = listaOpciones.querySelectorAll('[role="option"]');
      items.forEach((li, j) => li.setAttribute("aria-selected", j === i ? "true" : "false"));
      activo = i;
      if (items[i]) {
        entrada.setAttribute("aria-activedescendant", items[i].id);
        items[i].scrollIntoView({ block: "nearest" });
      }
    }
    function pintar(datos) {
      resultados = datos.resultados || [];
      listaOpciones.textContent = "";
      if (!resultados.length) {
        const li = document.createElement("li");
        li.className = "dm-documento-op-vacio";
        li.textContent = "Sin productos con ese texto. Déjalo vacío y escribe la descripción para una partida libre.";
        listaOpciones.appendChild(li);
      }
      resultados.forEach((p, i) => {
        const li = document.createElement("li");
        li.id = `${listaOpciones.id}-${i}`;
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", "false");
        const nombre = document.createElement("span");
        nombre.textContent = `${p.codigo} · ${p.nombre}`;
        const sub = document.createElement("span");
        sub.className = "dm-documento-op-sub";
        sub.textContent = [p.unidad_texto, p.sin_precio ? "sin precio de catálogo" : `$${p.precio} ${p.moneda}`].filter(Boolean).join(" · ");
        li.append(nombre, sub);
        li.addEventListener("mousedown", (ev) => { ev.preventDefault(); elegir(i); });
        listaOpciones.appendChild(li);
      });
      listaOpciones.hidden = false;
      entrada.setAttribute("aria-expanded", "true");
    }
    function elegir(i) {
      const p = resultados[i];
      if (!p) return;
      oculto.value = String(p.id);
      entrada.value = `${p.codigo} · ${p.nombre}`;
      const descripcion = campo(renglon, "descripcion");
      if (descripcion && !descripcion.value.trim()) descripcion.value = p.nombre;
      const precio = campo(renglon, "precio_unitario");
      precio.value = p.precio || "";
      precio.placeholder = p.sin_precio ? "Sin precio" : "";
      renglon.querySelector("[data-dm-documento-unidad]").textContent = p.unidad_texto || "";
      cerrar();
      recalcular();
      (p.sin_precio ? precio : campo(renglon, "cantidad")).focus();
    }
    function buscar() {
      const q = entrada.value.trim();
      if (q.length < 1) { cerrar(); return; }
      const params = new URLSearchParams({ q, cantidad: campo(renglon, "cantidad").value || "1" });
      const listaPrecios = form.querySelector('[name="lista"]');
      if (listaPrecios && listaPrecios.value) params.set("lista", listaPrecios.value);
      const mio = ++pedido;
      fetch(`${urlBuscar}?${params}`, { headers: { Accept: "application/json", "X-Requested-With": "XMLHttpRequest" }, credentials: "same-origin" })
        .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
        .then((datos) => { if (mio === pedido && document.activeElement === entrada) pintar(datos); })
        .catch(() => { if (mio === pedido) cerrar(); });
    }
    entrada.addEventListener("input", () => {
      oculto.value = "";
      clearTimeout(pausa);
      pausa = setTimeout(buscar, 200);
    });
    entrada.addEventListener("keydown", (ev) => {
      const abierta = !listaOpciones.hidden && resultados.length;
      if (ev.key === "ArrowDown" && abierta) { ev.preventDefault(); marcar(Math.min(activo + 1, resultados.length - 1)); }
      else if (ev.key === "ArrowUp" && abierta) { ev.preventDefault(); marcar(Math.max(activo - 1, 0)); }
      else if (ev.key === "Enter" && abierta && activo >= 0) { ev.preventDefault(); elegir(activo); }
      else if (ev.key === "Escape" && !listaOpciones.hidden) { ev.preventDefault(); cerrar(); }
    });
    entrada.addEventListener("blur", () => setTimeout(cerrar, 120));
  }

  // Recálculo en el servidor.
  function pintarRenglones(datos) {
    renglones().forEach((r) => {
      const info = datos[r.dataset.prefijo];
      if (!info) return;
      r.querySelector("[data-dm-documento-importe]").textContent = info.importe;
      const precio = campo(r, "precio_unitario");
      if (precio && !precio.value) precio.placeholder = info.sugerido || "";
      if (info.unidad) r.querySelector("[data-dm-documento-unidad]").textContent = info.unidad;
      r.classList.toggle("dm-documento-con-error", info.errores.length > 0);
      const importe = r.querySelector("[data-dm-documento-importe]");
      importe.title = info.errores.join(" ");
    });
  }

  function recalcular() {
    if (!urlCalcular) return;
    clearTimeout(espera);
    espera = setTimeout(() => {
      numerar();
      const mio = ++turno;
      fetch(urlCalcular, {
        method: "POST", body: new FormData(form), credentials: "same-origin",
        headers: { Accept: "application/json", "X-Requested-With": "XMLHttpRequest" },
      })
        .then((r) => r.json().then((datos) => ({ ok: r.ok, datos })))
        .then(({ ok, datos }) => {
          if (mio !== turno) return;
          if (!ok) { avisar(datos.error || "No se pudo recalcular."); return; }
          pintarRenglones(datos.renglones || {});
          const caja = document.getElementById("dm-documento-totales");
          if (caja && typeof datos.totales === "string") caja.innerHTML = datos.totales;
          const direccion = form.querySelector('[name="direccion_entrega"]');
          if (direccion && typeof datos.direcciones === "string" && direccion.dataset.cliente !== clienteActual()) {
            direccion.innerHTML = datos.direcciones;
            direccion.dataset.cliente = clienteActual();
          }
        })
        .catch(() => { if (mio === turno) avisar("No se pudo recalcular: revisa tu conexión."); });
    }, PAUSA_MS);
  }
  const clienteActual = () => (form.querySelector('[name="cliente"]') || {}).value || "";

  form.addEventListener("click", (ev) => {
    const boton = ev.target.closest("button");
    if (!boton || !form.contains(boton)) return;
    const renglon = boton.closest("[data-dm-documento-renglon]");
    if (boton.matches("[data-dm-documento-agregar]")) agregar();
    else if (renglon && boton.matches("[data-dm-documento-quitar]")) quitar(renglon);
    else if (renglon && boton.matches("[data-dm-documento-subir]")) mover(renglon, true);
    else if (renglon && boton.matches("[data-dm-documento-bajar]")) mover(renglon, false);
  });
  form.addEventListener("input", (ev) => {
    if (ev.target.name && !ev.target.name.endsWith("-buscar")) recalcular();
  });
  form.addEventListener("change", (ev) => {
    if (ev.target.name && !ev.target.name.endsWith("-buscar")) recalcular();
  });
  form.addEventListener("submit", numerar);

  const direccion = form.querySelector('[name="direccion_entrega"]');
  if (direccion) direccion.dataset.cliente = clienteActual();
  renglones().forEach(preparar);
  form.querySelector("[data-dm-documento-agregar]").hidden = false;
  numerar();
  arrancar("documentos/captura", form);
})();
