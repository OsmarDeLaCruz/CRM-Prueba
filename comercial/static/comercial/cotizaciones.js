/* Editor de cotizaciones: lo que captura.js de djangoM no sabe de COEBSA.
   - Contacto: solo las personas del cliente elegido.
   - Machote: al elegirlo copia su texto, salvo que ya se haya escrito otro (pregunta antes de reemplazarlo).
   - `lista`: «moneda|tipo de cambio» para que la búsqueda de productos dé el precio en la moneda de la cotización.
   - Existencia y tiempo de entrega por renglón: el servidor los manda dentro del bloque de totales (captura.js solo pinta
     importes). El texto automático se reescribe solo mientras nadie lo haya cambiado; lo escrito a mano se respeta.
   - Foto de la partida: vista previa al elegirla y «Quitar foto». captura.js manda el formulario entero en cada
     recálculo; para no subir la foto en cada tecla, su input pierde el `name` al elegir archivo y lo recupera al
     guardar. El renglón nuevo sale vacío del <template> de captura.js con su índice ya puesto.
   - Acoplamiento: «Agregar acoplamiento» suma un renglón de tipo equipo; «Acoplamiento» de un renglón guarda la
     cotización (con `ir_acoplamiento` = prefijo del renglón) y el servidor abre las piezas de esa partida.
   Ningún monto se calcula aquí: el recálculo es del servidor. */
(function () {
  "use strict";
  const form = document.querySelector("form[data-co-cotizacion]");
  if (!form) return;
  const campo = (n) => form.querySelector(`[name="${n}"]`);

  const cliente = campo("cliente");
  const persona = form.querySelector("[data-co-persona]");
  function filtrarPersonas() {
    if (!cliente || !persona) return;
    Array.from(persona.options).forEach((o) => {
      if (!o.value) return;
      const visible = o.dataset.cliente === cliente.value;
      o.hidden = !visible;
      o.disabled = !visible;
      if (!visible && o.selected) persona.value = "";
    });
  }
  if (cliente) cliente.addEventListener("change", filtrarPersonas);
  filtrarPersonas();

  // Levantamiento: solo los del cliente elegido; al ligar uno, su contacto se elige si la cotización aún no tiene.
  const levantamiento = form.querySelector("[data-co-levantamiento]");
  function filtrarLevantamientos() {
    if (!cliente || !levantamiento) return;
    Array.from(levantamiento.options).forEach((o) => {
      if (!o.value) return;
      const visible = o.dataset.cliente === cliente.value;
      o.hidden = !visible;
      o.disabled = !visible;
      if (!visible && o.selected) levantamiento.value = "";
    });
  }
  if (cliente) cliente.addEventListener("change", filtrarLevantamientos);
  filtrarLevantamientos();
  if (levantamiento) levantamiento.addEventListener("change", () => {
    const elegido = levantamiento.selectedOptions[0];
    if (elegido && elegido.dataset.persona && persona && !persona.value) {
      persona.value = elegido.dataset.persona;
      persona.dispatchEvent(new Event("change", { bubbles: true }));
    }
  });

  // Machote de términos: lo que se elige se ve al momento. Solo se ofrecen los de la razón social de la cotización (y los
  // generales); al cambiar de empresa se toma el que esa empresa lleva por defecto, y bajo la lista se dice cuál saldrá en
  // el PDF. El texto escrito a mano no se pisa sin preguntar.
  const machote = form.querySelector("[data-co-machote]");
  const texto = campo("terminos_texto");
  const razon = campo("razon_social");
  const vista = form.querySelector("[data-co-machote-vista]");
  const textoDe = (o) => (o && o.dataset.texto) || "";
  let anterior = machote ? textoDe(machote.selectedOptions[0]) : "";
  function ofrecerMachotes() {
    if (!machote || !razon) return;
    Array.from(machote.options).forEach((o) => {
      if (!o.value) return;
      const ofrecido = !o.dataset.razon || o.dataset.razon === razon.value;
      o.hidden = !ofrecido;
      o.disabled = !ofrecido;
    });
  }
  function machotePorDefecto() {
    const propios = Array.from(machote.options).filter((o) => o.value && !o.disabled && "defecto" in o.dataset);
    return propios.find((o) => o.dataset.razon) || propios[0] || machote.options[0];
  }
  function pintarMachote() {
    if (!vista || !machote) return;
    const o = machote.selectedOptions[0];
    const modificado = texto && o && o.value && texto.value.trim() !== textoDe(o).trim();
    if (!o || !o.value) vista.textContent = texto && texto.value.trim() ? "Saldrá el texto escrito abajo, sin machote." : "No saldrán términos y condiciones.";
    else vista.textContent = `Saldrá en el PDF: «${o.dataset.nombre}»${modificado ? ", con los cambios que escribiste abajo" : ""}.`;
  }
  function poner(opcion) {
    const nuevo = textoDe(opcion);
    const escrito = texto ? texto.value.trim() : "";
    if (texto && (!escrito || escrito === anterior.trim() || window.confirm("¿Reemplazar los términos escritos por los del machote?"))) {
      texto.value = nuevo;
      anterior = nuevo;
    }
    pintarMachote();
  }
  if (machote && texto) {
    ofrecerMachotes();
    machote.addEventListener("change", () => poner(machote.selectedOptions[0]));
    texto.addEventListener("input", pintarMachote);
    if (razon && !razon.disabled) {
      razon.addEventListener("change", () => {
        ofrecerMachotes();
        const elegido = machote.selectedOptions[0];
        if (!elegido || !elegido.value || elegido.disabled) {
          const otro = machotePorDefecto();
          machote.value = otro ? otro.value : "";
          poner(machote.selectedOptions[0]);
        } else if (elegido.dataset.razon === "" && machotePorDefecto() !== elegido) {
          const otro = machotePorDefecto();
          if (otro && otro.dataset.razon) { machote.value = otro.value; poner(otro); }
        }
      });
    }
    pintarMachote();
  }

  const lista = form.querySelector("[data-co-lista]");
  const moneda = campo("moneda");
  const tc = campo("tipo_cambio");
  function actualizarLista() {
    if (lista && moneda) lista.value = `${moneda.value}|${tc ? tc.value : ""}`;
  }
  [moneda, tc].forEach((c) => { if (c) c.addEventListener("input", actualizarLista); });
  [moneda, tc].forEach((c) => { if (c) c.addEventListener("change", actualizarLista); });
  actualizarLista();

  /* Al cambiar la moneda, los precios escritos se convierten con el tipo de cambio de cada lado (conversion_moneda.js)
     y el tipo de cambio de la moneda nueva se llena con el de los parámetros. Un precio que viene de la suma del
     acoplamiento se vacía: el servidor lo vuelve a sumar en la moneda nueva. El tipo de cambio escrito a mano solo
     cambia la equivalencia en pesos, no los precios. */
  const tcs = (() => { try { return JSON.parse(form.dataset.coTcs || "{}"); } catch (e) { return {}; } })();
  let previaMoneda = { moneda: moneda ? moneda.value : "MXN", tc: tc ? tc.value : "" };
  if (tc) tc.addEventListener("input", () => { previaMoneda.tc = tc.value; });
  if (moneda && window.CoMoneda) {
    moneda.addEventListener("change", () => {
      const nueva = moneda.value;
      const tcNuevo = nueva === "MXN" ? "1" : (tcs[nueva] || "");
      form.querySelectorAll('[name$="-precio_unitario"]').forEach((precio) => {
        const prefijo = precio.name.slice(0, -"precio_unitario".length);
        if (prefijo.includes("__prefix__")) return;
        const auto = campo(`${prefijo}precio_auto`);
        if (auto && auto.value) { precio.value = ""; auto.value = ""; }
        else if (precio.value.trim()) {
          // Volver a la moneda de origen sin tocar el precio devuelve el monto exacto (sin la pérdida de centavos).
          const origen = precio.dataset.coOrigen ? JSON.parse(precio.dataset.coOrigen) : null;
          if (origen && origen.moneda === nueva && precio.value === origen.convertido) precio.value = origen.monto;
          else {
            const nuevo = window.CoMoneda.convertir(precio.value, previaMoneda.moneda, previaMoneda.tc, nueva, tcNuevo);
            if (nuevo !== null) {
              precio.dataset.coOrigen = JSON.stringify({ moneda: previaMoneda.moneda, monto: precio.value, convertido: nuevo });
              precio.value = nuevo;
            }
          }
        }
        precio.dispatchEvent(new Event("input", { bubbles: true }));
      });
      if (tc) tc.value = tcNuevo;
      previaMoneda = { moneda: nueva, tc: tcNuevo };
      actualizarLista();
    });
  }

  function pintarExistencias(renglones) {
    form.querySelectorAll("[data-dm-documento-renglon]").forEach((r) => {
      const info = renglones[r.dataset.prefijo];
      if (!info) return;
      const caja = r.querySelector("[data-co-existencia]");
      caja.textContent = [info.existencia, info.aviso].filter(Boolean).join(" · ");
      if (info.aviso) caja.dataset.tono = "aviso"; else delete caja.dataset.tono;
      pintarAcoplamiento(r, info);
      const entrega = campo(`${r.dataset.prefijo}-tiempo_entrega`);
      const marca = campo(`${r.dataset.prefijo}-entrega_auto`);
      const automatica = !entrega.value.trim() || entrega.value === marca.value;
      if (automatica) { entrega.value = info.entrega; marca.value = info.entrega; }
      // El vendedor debe ver que hay un plazo por escribir; se abre al aparecer el aviso, no en cada recálculo.
      if (info.aviso && automatica && r.dataset.coAviso !== info.aviso) r.querySelector("details.co-cot-extra").open = true;
      r.dataset.coAviso = info.aviso;
      avisarSinEntrega(r);
    });
  }
  // Lo que el servidor sabe del acoplamiento guardado de la partida: piezas, costo interno y el aviso de precio bajo.
  function pintarAcoplamiento(r, info) {
    if (info.acople_n === undefined) return;
    const n = r.querySelector("[data-co-acople-n]");
    if (n) n.textContent = info.acople_n;
    const vacio = r.querySelector("[data-co-acople-vacio]");
    const lleno = r.querySelector("[data-co-acople-lleno]");
    if (vacio) vacio.hidden = !!info.acople_n;
    if (lleno) lleno.hidden = !info.acople_n;
    const costo = r.querySelector("[data-co-acople-costo]");
    if (costo) {
      costo.hidden = !info.acople_costo;
      costo.querySelector("[data-co-acople-costo-valor]").textContent = info.acople_costo;
    }
    const aviso = r.querySelector("[data-co-acople-aviso]");
    if (aviso) { aviso.hidden = !info.acople_aviso; aviso.textContent = info.acople_aviso; }
    const nota = r.querySelector("[data-co-precio-acople]");
    if (nota) nota.hidden = !info.acople_n;
    r.dataset.coAcopleN = String(info.acople_n || 0);
    marcaDelRenglon(r);
    const margen = r.querySelector("[data-co-margen]");
    if (margen && info.costo_base !== undefined) {
      margen.querySelector("[data-co-margen-costo]").textContent = info.costo_base;
      margen.querySelector("[data-co-margen-pct]").placeholder = info.margen_sug || "";
      pintarMargen(r);
    }
  }
  // La marca de un acoplamiento va en cada producto de sus piezas: el renglón de un acoplamiento no la captura.
  function marcaDelRenglon(r) {
    const caja = r.querySelector("[data-co-marca-partida]");
    const tipo = r.querySelector('select[name$="-tipo"]');
    if (!caja || !tipo) return;
    caja.hidden = tipo.value === "equipo" || Number(r.dataset.coAcopleN || 0) > 0;
  }
  form.addEventListener("change", (ev) => {
    if (ev.target.matches && ev.target.matches('select[name$="-tipo"]')) {
      const r = ev.target.closest("[data-dm-documento-renglon]");
      if (r) marcaDelRenglon(r);
    }
  });
  /* Tablita de margen del renglón (solo quien ve costos): precio sugerido = costo × (1 + margen/100). Escribir el
     margen o el precio sugerido recalcula el otro; «Usar como precio» lo pasa al precio de la partida. */
  const numero = (v) => { const n = parseFloat(v); return Number.isFinite(n) ? n : null; };
  function margenDe(caja) {
    const pct = caja.querySelector("[data-co-margen-pct]");
    return numero(pct.value) ?? numero(pct.placeholder);
  }
  function pintarMargen(r) {
    const caja = r.querySelector("[data-co-margen]");
    if (!caja) return;
    const costo = numero(caja.querySelector("[data-co-margen-costo]").textContent);
    const sugerido = caja.querySelector("[data-co-margen-precio]");
    const margen = margenDe(caja);
    sugerido.value = costo === null ? "" : (costo * (1 + (margen ?? 0) / 100)).toFixed(2);
  }
  form.addEventListener("input", (ev) => {
    const caja = ev.target.closest && ev.target.closest("[data-co-margen]");
    if (!caja) return;
    const r = caja.closest("[data-dm-documento-renglon]");
    if (ev.target.matches("[data-co-margen-pct]")) pintarMargen(r);
    else if (ev.target.matches("[data-co-margen-precio]")) {
      const costo = numero(caja.querySelector("[data-co-margen-costo]").textContent);
      const precio = numero(ev.target.value);
      if (costo && precio !== null) caja.querySelector("[data-co-margen-pct]").value = ((precio / costo - 1) * 100).toFixed(2);
    }
  });
  form.addEventListener("click", (ev) => {
    const boton = ev.target.closest && ev.target.closest("[data-co-margen-usar]");
    if (!boton) return;
    const r = boton.closest("[data-dm-documento-renglon]");
    const sugerido = r.querySelector("[data-co-margen-precio]").value;
    const precio = r.querySelector('[name$="-precio_unitario"]');
    if (sugerido && precio) { precio.value = sugerido; precio.dispatchEvent(new Event("input", { bubbles: true })); }
  });
  form.querySelectorAll("[data-dm-documento-renglon]").forEach(pintarMargen);

  // «Sin tiempo de entrega» mientras el campo de la partida esté vacío: nada lo llena solo cuando hay existencia.
  function avisarSinEntrega(r) {
    const aviso = r.querySelector("[data-co-sin-entrega]");
    const entrega = campo(`${r.dataset.prefijo}-tiempo_entrega`);
    if (aviso && entrega) aviso.hidden = !!entrega.value.trim();
  }
  form.addEventListener("input", (ev) => {
    if (!ev.target.name || !ev.target.name.endsWith("-tiempo_entrega")) return;
    avisarSinEntrega(ev.target.closest("[data-dm-documento-renglon]"));
  });
  const totales = document.getElementById("dm-documento-totales");
  if (totales) {
    new MutationObserver(() => {
      const datos = totales.querySelector("#co-renglones");
      if (datos) pintarExistencias(JSON.parse(datos.textContent));
    }).observe(totales, { childList: true });
  }
  // captura.js no recalcula mientras se escribe en «Producto»: lo mostrado sería del producto anterior.
  form.addEventListener("input", (ev) => {
    if (!ev.target.name || !ev.target.name.endsWith("-buscar")) return;
    const caja = ev.target.closest("[data-dm-documento-renglon]").querySelector("[data-co-existencia]");
    caja.textContent = "";
    delete caja.dataset.tono;
  });

  // La foto que se ve en el renglón: la propia de la partida (la subida ahora o la ya guardada) y, sin ella, la del
  // producto; sin ninguna, el icono de agregar foto. Subir una foto nunca cambia la del producto.
  const renglonDe = (el) => el.closest("[data-co-foto-caja]");
  // `hidden` más estilo en línea: el icono y la foto nunca se ven a la vez, sin importar la hoja de estilos cargada.
  function mostrar(el, si) { el.hidden = !si; el.style.display = si ? "" : "none"; }
  function pintarFoto(caja, url) {
    caja.querySelectorAll("[data-co-foto-previa], [data-co-foto-grande]").forEach((img) => {
      if (url) img.src = url; else img.removeAttribute("src");
    });
    mostrar(caja.querySelector("[data-co-foto-zoom]"), !!url);
    mostrar(caja.querySelector("[data-co-foto-sin]"), !url);
  }
  const original = (caja) => caja.querySelector("[data-co-foto-previa]").dataset.coOriginal || "";
  const delProducto = (caja) => caja.dataset.coProductoFoto || "";
  function tienePropia(caja) {
    const archivo = caja.querySelector("[data-co-foto]");
    const quitar = caja.querySelector("[data-co-foto-quitar]");
    return !!((archivo && archivo.files && archivo.files.length) || (original(caja) && !(quitar && quitar.checked)));
  }
  form.addEventListener("change", (ev) => {
    const el = ev.target;
    if (el.matches("[data-co-foto]")) {
      const caja = renglonDe(el);
      const previa = caja.querySelector("[data-co-foto-previa]");
      const quitar = caja.querySelector("[data-co-foto-quitar]");
      const archivo = el.files && el.files[0];
      if (el.name) { el.dataset.coNombre = el.name; el.removeAttribute("name"); }
      if (!archivo) return;
      if (quitar) quitar.checked = false;
      caja.querySelector("[data-co-foto-quitar-caja]").hidden = false;
      const lector = new FileReader();
      // Fuera de Safari no se pinta HEIC: se queda la foto de antes en vez de una imagen rota (el servidor la guarda en JPEG).
      previa.addEventListener("error", () => { pintarFoto(caja, original(caja) || delProducto(caja)); }, { once: true });
      lector.addEventListener("load", () => pintarFoto(caja, String(lector.result)));
      lector.readAsDataURL(archivo);
    } else if (el.matches("[data-co-foto-quitar]")) {
      const caja = renglonDe(el);
      const entrada = caja.querySelector("[data-co-foto]");
      if (el.checked) {
        if (entrada) entrada.value = "";
        pintarFoto(caja, delProducto(caja));
      } else {
        pintarFoto(caja, original(caja) || delProducto(caja));
      }
    }
  }, true);
  form.addEventListener("submit", () => {
    form.querySelectorAll("[data-co-foto][data-co-nombre]").forEach((el) => { el.name = el.dataset.coNombre; });
  });

  // Marca automática: al elegir un producto del catálogo, el renglón toma su marca (se puede cambiar o elegir otra de
  // la lista). captura.js deja el id con `oculto.value = …` sin evento: se vigila esa asignación, como en el acoplamiento.
  const urlProducto = form.dataset.coUrlProducto;
  const valor = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
  function vigilar(renglon) {
    const oculto = renglon.querySelector('[name$="-producto"]');
    if (!oculto || oculto.dataset.coVigilado || !urlProducto) return;
    oculto.dataset.coVigilado = "1";
    Object.defineProperty(oculto, "value", {
      get() { return valor.get.call(this); },
      set(v) {
        valor.set.call(this, v);
        if (!v) return;
        fetch(urlProducto.replace("/0/", `/${v}/`), { headers: { Accept: "application/json" }, credentials: "same-origin" })
          .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
          .then((p) => {
            if (oculto.value !== String(v)) return; // eligió otro mientras llegaba
            const marca = renglon.querySelector('[name$="-marca"]');
            if (marca && p.marca) marca.value = p.marca;
            const caja = renglon.querySelector("[data-co-foto-caja]");
            if (caja) {
              caja.dataset.coProductoFoto = p.foto || "";
              if (!tienePropia(caja)) pintarFoto(caja, p.foto || "");
            }
          })
          .catch(() => {});
      },
    });
  }
  const listaPartidas = form.querySelector("[data-dm-documento-renglones]");
  if (listaPartidas) {
    const vigilarTodos = () => listaPartidas.querySelectorAll("[data-dm-documento-renglon]").forEach(vigilar);
    vigilarTodos();
    new MutationObserver(vigilarTodos).observe(listaPartidas, { childList: true });
  }

  form.classList.add("co-con-js");
  const irAcople = form.querySelector("[data-co-ir-acoplamiento]");
  const agregarAcople = form.querySelector("[data-co-agregar-acoplamiento]");
  const agregarPartida = form.querySelector("[data-dm-documento-agregar]");
  if (agregarAcople && agregarPartida) {
    agregarAcople.hidden = false;
    agregarAcople.addEventListener("click", () => {
      agregarPartida.click();
      const renglones = form.querySelectorAll("[data-dm-documento-renglon]");
      const nuevo = renglones[renglones.length - 1];
      const tipo = nuevo && nuevo.querySelector('select[name$="-tipo"]');
      if (!tipo) return;
      tipo.value = "equipo";
      tipo.dispatchEvent(new Event("change", { bubbles: true }));
      const descripcion = nuevo.querySelector('[name$="-descripcion"]');
      if (descripcion) descripcion.focus();
    });
  }
  form.addEventListener("click", (ev) => {
    const boton = ev.target.closest("[data-co-acoplamiento]");
    if (!boton || !irAcople) return;
    irAcople.value = boton.closest("[data-dm-documento-renglon]").dataset.prefijo;
    if (form.requestSubmit) form.requestSubmit(); else form.submit();
    irAcople.value = ""; // si el envío se frena (autoguardado o errores), «Guardar cotización» vuelve al detalle
  });
})();
