/* Acoplamiento de una partida (acoplamiento.html). Completa lo que captura.js (de djangoM) no conoce:
   - Al elegir un producto en «Código» llena marca, tipo, costo unitario y moneda con lo ya registrado del producto
     (cotizaciones/productos/<id>/acoplamiento/) y muestra su foto si la pieza no tiene una propia. Lo escrito después
     a mano manda.
   - Foto: clic en la miniatura para cargar otra (solo de esta pieza: la del producto no cambia) y «Del producto» para
     volver a la del producto. Al pasar el cursor se amplía (nucleo.css: .co-zoom).
   - Importe de la fila (cantidad × costo, en la moneda de la fila): solo lo que se ve mientras se captura; al guardar
     se vuelve a calcular en el servidor. */
(function () {
  "use strict";
  const form = document.querySelector("form[data-producto]");
  if (!form) return;
  const lista = form.querySelector("[data-dm-documento-renglones]");
  const urlProducto = form.dataset.producto;
  const en = (renglon, nombre) => renglon.querySelector(`[name$="-${nombre}"]`);
  const cifra = new Intl.NumberFormat("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  // `hidden` más estilo en línea: el icono y la foto nunca se ven a la vez, sin importar la hoja de estilos cargada.
  function mostrar(el, si) { el.hidden = !si; el.style.display = si ? "" : "none"; }

  function pintarFoto(renglon, url) {
    const caja = renglon.querySelector("[data-co-acop-foto-caja]");
    caja.querySelectorAll("[data-co-acop-mini], [data-co-acop-grande]").forEach((img) => {
      if (url) img.src = url; else img.removeAttribute("src");
    });
    mostrar(caja.querySelector("[data-co-acop-zoom]"), !!url);
    mostrar(caja.querySelector("[data-co-acop-sinfoto]"), !url);
  }

  // Sin cantidad escrita cuenta 1, como al guardar (la primera fila viene sin cantidad; las que se agregan, con 1).
  function cantidadDe(renglon) {
    const c = parseFloat((en(renglon, "cantidad") || {}).value);
    return Number.isNaN(c) ? 1 : c;
  }

  function importe(renglon) {
    const salida = renglon.querySelector("[data-co-acop-importe]");
    if (!salida) return;
    const cantidad = cantidadDe(renglon);
    const costo = parseFloat(en(renglon, "costo_unitario").value);
    if (Number.isNaN(cantidad) || Number.isNaN(costo)) { salida.textContent = "—"; return; }
    salida.textContent = `$${cifra.format(cantidad * costo)} ${en(renglon, "moneda").value || "MXN"}`;
  }

  /* Costo interno de la partida, en vivo: lo que suman las piezas mostradas (cantidad × costo, cada una en su moneda) en la
     moneda de la cotización, con el tipo de cambio de los parámetros para las piezas y el de la cotización para el total.
     Antes quedaba en $0.00 hasta guardar y volver a entrar. */
  const total = form.querySelector("[data-co-costo-interno]");
  const monedaCot = form.dataset.coMoneda || "MXN";
  const tcCot = parseFloat(form.dataset.coTc) || 1;
  const tcs = (() => { try { return JSON.parse(form.dataset.coTcs || "{}"); } catch (e) { return {}; } })();
  function costoInterno() {
    if (!total) return;
    const destino = monedaCot === "MXN" ? 1 : tcCot;
    let suma = 0;
    for (const r of lista.querySelectorAll("[data-dm-documento-renglon]")) {
      if (r.hidden) continue;
      const cantidad = cantidadDe(r);
      const costo = parseFloat((en(r, "costo_unitario") || {}).value);
      if (Number.isNaN(costo)) continue;
      const tc = parseFloat(tcs[(en(r, "moneda") || {}).value || "MXN"]);
      if (!(tc > 0) || !(destino > 0)) { total.textContent = "Falta tipo de cambio"; return; }
      suma += cantidad * costo * tc / destino;
    }
    total.textContent = `$${cifra.format(suma)}${monedaCot === "MXN" ? "" : " " + monedaCot}`;
  }

  function conProducto(renglon, id) {
    fetch(urlProducto.replace("/0/", `/${id}/`), { headers: { Accept: "application/json" }, credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((p) => {
        if (en(renglon, "producto").value !== String(id)) return; // eligió otro mientras llegaba
        en(renglon, "marca").value = p.marca || "";
        if (p.tipo) en(renglon, "tipo").value = p.tipo;
        if (p.costo !== "") { en(renglon, "costo_unitario").value = p.costo; en(renglon, "moneda").value = p.moneda; }
        const quitarCaja = renglon.querySelector("[data-co-acop-quitar-caja]");
        quitarCaja.dataset.producto = p.foto || "";
        const archivo = renglon.querySelector("[data-co-acop-foto]");
        const propia = (archivo && archivo.files && archivo.files.length) || en(renglon, "imagen_actual").value;
        const quitada = renglon.querySelector("[data-co-acop-foto-quitar]").checked;
        if (!propia || quitada) pintarFoto(renglon, p.foto);
        importe(renglon);
        costoInterno();
      })
      .catch(() => {});
  }

  // captura.js deja el id del producto elegido con `oculto.value = …` (sin evento): se vigila esa asignación.
  const valor = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
  function vigilar(renglon) {
    const oculto = en(renglon, "producto");
    if (!oculto || oculto.dataset.coVigilado) return;
    oculto.dataset.coVigilado = "1";
    Object.defineProperty(oculto, "value", {
      get() { return valor.get.call(this); },
      set(v) { valor.set.call(this, v); if (v) conProducto(renglon, v); },
    });
  }
  const renglones = () => lista.querySelectorAll("[data-dm-documento-renglon]");
  renglones().forEach(vigilar);
  // Agregar o quitar una pieza (captura.js oculta la quitada con `hidden`) también cambia el costo interno.
  new MutationObserver(() => { renglones().forEach(vigilar); costoInterno(); })
    .observe(lista, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });

  form.addEventListener("input", (ev) => {
    const renglon = ev.target.closest("[data-dm-documento-renglon]");
    if (renglon && /-(cantidad|costo_unitario)$/.test(ev.target.name || "")) importe(renglon);
    costoInterno();
  });
  form.addEventListener("change", (ev) => {
    const el = ev.target;
    const renglon = el.closest("[data-dm-documento-renglon]");
    if (!renglon) return;
    if ((el.name || "").endsWith("-moneda")) { importe(renglon); costoInterno(); return; }
    const quitarCaja = renglon.querySelector("[data-co-acop-quitar-caja]");
    if (el.matches("[data-co-acop-foto]")) {
      const archivo = el.files && el.files[0];
      if (!archivo) return;
      renglon.querySelector("[data-co-acop-foto-quitar]").checked = false;
      quitarCaja.hidden = false;
      const lector = new FileReader();
      lector.addEventListener("load", () => pintarFoto(renglon, String(lector.result)));
      lector.readAsDataURL(archivo);
    } else if (el.matches("[data-co-acop-foto-quitar]") && el.checked) {
      const archivo = renglon.querySelector("[data-co-acop-foto]");
      if (archivo) archivo.value = "";
      pintarFoto(renglon, quitarCaja.dataset.producto || "");
      quitarCaja.hidden = true; // la casilla sigue marcada y viaja: el servidor suelta la foto propia
    }
  });
})();
