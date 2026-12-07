/* djangoM hoja — edición celda por celda de djangom.hoja (templates/djangom/hoja/hoja.html). Estado: en incubación.
   Va después de los JS de djangom/ui (usa window.djangomUi: enviarJSON, avisar); masivo.js va después de este.
   Origen: gardenia (crm/static/crm/app.js: Esc deshace, salir de la celda sin cambiar no guarda, Enter o espacio abren
   la celda, clic edita) y su hoja de contactos en uso diario. El teclado de hoja de cálculo es nuevo aquí.

   Teclado, con una celda activa (la tabla es una sola parada de Tab):
   - flechas, Inicio y Fin (con Ctrl, de toda la tabla), RePág y AvPág se mueven; Tab y Mayús+Tab van a la celda de
     datos siguiente o anterior y en la última o la primera salen de la tabla;
   - Enter, F2 o espacio editan; una letra o un número empiezan a editar con esa tecla (no en listas ni fechas);
   - espacio sobre la casilla de una fila la marca (Mayús: el rango desde la última marcada, en masivo.js).
   Editando: Enter guarda y se queda en la celda; Tab y Mayús+Tab guardan y se mueven; Esc deshace sin guardar; salir
   de la celda (clic en otra parte) guarda. Lo que no cambió no se manda. En una lista, elegir con el ratón guarda.
   Guardado optimista: la celda muestra lo tecleado atenuado mientras va y un destello al volver. Con 400 (o sin red)
   queda en error con lo tecleado y el motivo: no se pierde, Enter lo reabre como estaba. Con 409 toma el valor que
   dejó la otra persona y conserva lo tecleado para guardarlo encima si se insiste. Cada celda manda un guardado a la
   vez, en orden, con el `original` que dejó el anterior. En el teléfono (640 px o menos) no se edita.

   Convenciones (atributos data-*):
   - [data-dm-hoja]              la hoja. data-url-celda (con __pk__ y __campo__), data-url-opciones (con __campo__),
     data-url-celda              data-url-masivo y data-max-masivo (para masivo.js); data-editores es el id del
     data-url-opciones           json_script con {campo: {editor, titulo, vacio, masiva, opciones, max}}. Sin
     data-url-masivo             data-editores, nada se edita.
     data-max-masivo
     data-editores
   - tr[data-pk][data-titulo]    una fila: su pk y cómo se le nombra en los avisos.
   - td[data-campo]              una celda de datos; data-original (el valor crudo con que se pintó, el que se manda
     data-original               para detectar un conflicto) y aria-readonly="false" solo si el usuario la puede editar.
   - [data-dm-hoja-anuncio]      región viva donde se anuncia lo guardado.
   API para masivo.js: window.djangomHoja = { crearEditor, editores, actualizarCelda, anunciar }.
*/
(function () {
  "use strict";
  if (window.djangomHoja) return;
  const ui = window.djangomUi;
  if (!ui || !ui.enviarJSON || !ui._) { console.error("djangom/hoja/hoja.js va después de los JS de djangom/ui"); return; }

  const TELEFONO = window.matchMedia("(max-width: 640px)");
  const EDITA_AL_TECLEAR = ["texto", "numero", "dinero", "fk"];
  const configs = new WeakMap(); // hoja → editores
  const editando = new WeakMap(); // td → editor abierto
  const cola = new WeakMap(); // td → promesa del último guardado
  const pendientes = new WeakMap(); // td → { valor, texto } tecleado que no se guardó
  const confirmados = new WeakMap(); // td → texto que tiene el servidor
  let ultimoId = 0;

  const hojaDe = (el) => (el && el.closest ? el.closest("[data-dm-hoja]") : null);
  const celdasDe = (tr) => [...tr.children].filter((x) => x.tagName === "TD");
  const filasDe = (hoja) => [...hoja.querySelectorAll("tbody > tr")];
  const esEditable = (td) => td.getAttribute("aria-readonly") === "false";
  const valorDe = (td) => td.querySelector(".dm-hoja-valor");

  function editores(hoja) {
    if (!configs.has(hoja)) {
      const script = hoja.dataset.editores && document.getElementById(hoja.dataset.editores);
      let datos = {};
      try { datos = script ? JSON.parse(script.textContent) : {}; } catch (e) { datos = {}; }
      configs.set(hoja, datos);
    }
    return configs.get(hoja);
  }

  function url(plantilla, partes) {
    return Object.entries(partes).reduce((u, [k, v]) => u.replace(`__${k}__`, encodeURIComponent(v)), plantilla);
  }

  function anunciar(hoja, texto) {
    const region = hoja.querySelector("[data-dm-hoja-anuncio]");
    if (!region) return;
    region.textContent = "";
    setTimeout(() => { region.textContent = texto; }, 60);
  }

  // Lo que se ve en la celda.
  function confirmado(td) {
    if (!confirmados.has(td)) confirmados.set(td, valorDe(td).textContent);
    return confirmados.get(td);
  }
  function ponerTexto(td, texto) {
    valorDe(td).textContent = texto;
    if (texto && texto.length > 24) td.title = texto;
    else td.removeAttribute("title");
  }
  function destello(td) {
    td.classList.remove("dm-hoja-guardado");
    void td.offsetWidth; // reinicia la animación si se guarda dos veces seguidas
    td.classList.add("dm-hoja-guardado");
    setTimeout(() => td.classList.remove("dm-hoja-guardado"), 1500);
  }
  function limpiarError(td) {
    td.classList.remove("dm-hoja-error");
    td.removeAttribute("aria-invalid");
    td.removeAttribute("aria-describedby");
    const caja = td.querySelector(".dm-hoja-error-texto");
    if (caja) caja.remove();
  }
  function marcarError(td, pendiente, mensaje) {
    pendientes.set(td, pendiente);
    limpiarError(td);
    td.classList.add("dm-hoja-error");
    td.setAttribute("aria-invalid", "true");
    const caja = document.createElement("span");
    caja.className = "dm-hoja-error-texto";
    caja.id = "dm-hoja-error-" + (++ultimoId);
    caja.textContent = mensaje;
    td.setAttribute("aria-describedby", caja.id);
    td.append(caja);
    ponerTexto(td, pendiente.texto);
  }

  // Editores: texto, número, dinero, fecha, opción, sí/no y FK con búsqueda. Los usa también la barra de masivo.js.
  // crearEditor(conf, { valor, texto, urlOpciones, etiqueta, alElegir }) → { el, control, valor(), texto(), enfocar(),
  // cerrarLista(), elegirActiva() }. valor() es lo que se manda; undefined si lo tecleado no es una opción de la FK.
  function crearEditor(conf, o) {
    if (conf.editor === "fk") return editorFk(conf, o);
    let control;
    if (conf.editor === "opcion" || conf.editor === "si_no") {
      control = document.createElement("select");
      (conf.opciones || []).forEach(([v, t]) => control.append(new Option(t, v, false, v === o.valor)));
      let flecha = false; // con el select cerrado, las flechas cambian el valor (y lanzan change) en Windows
      control.addEventListener("keydown", (ev) => { flecha = ev.key.startsWith("Arrow"); });
      control.addEventListener("change", () => {
        if (flecha) { flecha = false; return; }
        if (o.alElegir) o.alElegir();
      });
    } else {
      control = document.createElement("input");
      control.type = conf.editor === "fecha" ? "date" : "text";
      if (conf.editor === "numero" || conf.editor === "dinero") control.inputMode = "decimal";
      if (conf.max) control.maxLength = conf.max;
      control.autocomplete = "off";
      control.value = o.valor || "";
    }
    control.className = "dm-hoja-editor";
    control.setAttribute("aria-label", o.etiqueta || conf.titulo);
    return {
      el: control,
      control,
      valor: () => control.value,
      texto: () => (control.tagName === "SELECT" ? (control.selectedOptions[0] || {}).text || "" : control.value),
      enfocar(seleccionar) {
        control.focus();
        if (seleccionar && control.select && control.type === "text") control.select();
      },
      cerrarLista: () => false,
      elegirActiva: () => false,
    };
  }

  function editorFk(conf, o) {
    const caja = document.createElement("span");
    caja.className = "dm-hoja-combo";
    const input = document.createElement("input");
    const lista = document.createElement("ul");
    const id = "dm-hoja-lista-" + (++ultimoId);
    input.type = "text";
    input.className = "dm-hoja-editor";
    input.autocomplete = "off";
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-controls", id);
    input.setAttribute("aria-label", o.etiqueta || conf.titulo);
    input.value = o.texto || "";
    lista.id = id;
    lista.className = "dm-hoja-lista";
    lista.setAttribute("role", "listbox");
    lista.hidden = true;
    caja.append(input, lista);
    let elegido = { valor: o.valor || "", texto: o.texto || "" };
    let opciones = [];
    let activa = -1;
    let turno = 0;
    let espera = null;

    function pintar(aviso) {
      lista.replaceChildren();
      if (aviso) {
        const li = document.createElement("li");
        li.className = "dm-hoja-lista-nada";
        li.textContent = aviso;
        lista.append(li);
      }
      opciones.forEach((op, i) => {
        const li = document.createElement("li");
        li.id = `${id}-${i}`;
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", String(i === activa));
        li.textContent = op.texto;
        // mousedown y no click: el foco se queda en el campo y la celda no se cierra antes de elegir.
        li.addEventListener("mousedown", (ev) => { ev.preventDefault(); elegir(i); if (o.alElegir) o.alElegir(); });
        lista.append(li);
      });
      lista.hidden = false;
      input.setAttribute("aria-expanded", "true");
      if (activa >= 0) {
        input.setAttribute("aria-activedescendant", `${id}-${activa}`);
        const li = lista.children[activa + (aviso ? 1 : 0)];
        if (li) li.scrollIntoView({ block: "nearest" });
      } else input.removeAttribute("aria-activedescendant");
    }
    async function cargar(q) {
      const n = ++turno;
      try {
        const datos = await ui.enviarJSON(`${o.urlOpciones}?q=${encodeURIComponent(q)}`, { metodo: "GET" });
        if (n !== turno) return;
        opciones = datos.opciones || [];
        if (datos.vacio && !q) opciones.unshift({ valor: "", texto: "— (vacío)" });
        activa = elegido ? opciones.findIndex((op) => op.valor === elegido.valor) : -1;
        if (activa < 0 && q && opciones.length) activa = 0;
        pintar(opciones.length ? "" : "Nada coincide.");
      } catch (e) {
        if (n === turno) { opciones = []; pintar(e.message); }
      }
    }
    function elegir(i) {
      const op = opciones[i];
      if (!op) return;
      elegido = { valor: op.valor, texto: op.valor ? op.texto : "" };
      input.value = elegido.texto;
      cerrar();
    }
    function cerrar() {
      if (lista.hidden) return false;
      lista.hidden = true;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      return true;
    }
    input.addEventListener("input", () => {
      elegido = null;
      clearTimeout(espera);
      espera = setTimeout(() => cargar(input.value.trim()), 200);
    });
    // Al entrar se ofrece la lista; al salir se cierra (elegir con el ratón no saca el foco: mousedown).
    input.addEventListener("focus", () => { if (lista.hidden) cargar(elegido ? "" : input.value.trim()); });
    input.addEventListener("blur", () => { turno++; cerrar(); });
    input.addEventListener("keydown", (ev) => {
      if (ev.key !== "ArrowDown" && ev.key !== "ArrowUp") return;
      ev.preventDefault();
      ev.stopPropagation();
      if (lista.hidden) { cargar(elegido ? "" : input.value.trim()); return; }
      if (!opciones.length) return;
      activa = (activa + (ev.key === "ArrowDown" ? 1 : -1) + opciones.length) % opciones.length;
      pintar("");
    });
    return {
      el: caja,
      control: input,
      valor() {
        if (elegido) return elegido.valor;
        return input.value.trim() === "" && conf.vacio ? "" : undefined;
      },
      texto: () => (elegido ? elegido.texto : input.value),
      enfocar(seleccionar) {
        input.focus();
        if (seleccionar) input.select();
      },
      cerrarLista: cerrar,
      elegirActiva() {
        if (lista.hidden || activa < 0 || (elegido && !input.value.trim())) return false;
        elegir(activa);
        return true;
      },
    };
  }

  // Edición de una celda.
  function editar(td, inicial, sinLista) {
    if (editando.has(td) || TELEFONO.matches || !esEditable(td)) return;
    const hoja = hojaDe(td);
    const campo = td.dataset.campo;
    const conf = editores(hoja)[campo];
    if (!conf) return;
    const pendiente = pendientes.get(td);
    const fila = td.parentElement;
    const ed = crearEditor(conf, {
      valor: pendiente ? pendiente.valor : td.dataset.original,
      texto: pendiente ? pendiente.texto : confirmado(td),
      urlOpciones: url(hoja.dataset.urlOpciones, { campo }),
      etiqueta: `${conf.titulo} de «${fila.dataset.titulo}»`,
      alElegir: () => terminar(td, true),
    });
    editando.set(td, ed);
    td.classList.add("dm-hoja-editando");
    td.prepend(ed.el);
    if (inicial !== undefined) {
      ed.control.value = inicial;
      ed.control.dispatchEvent(new Event("input"));
      ed.control.focus();
    } else {
      ed.enfocar(true);
      // Clic en una lista: se abre de una vez (Chrome y Safari recientes; si no se puede, queda enfocada).
      // Al reabrir tras un error del servidor no: la lista abierta se queda con el primer Escape y no deja cancelar.
      if (!sinLista && ed.control.tagName === "SELECT" && navigator.userActivation && navigator.userActivation.isActive) {
        try { ed.control.showPicker(); } catch (e) { /* sin showPicker: el usuario la abre */ }
      }
    }
  }

  function terminar(td, guardar) {
    const ed = editando.get(td);
    if (!ed) return;
    const valor = guardar ? ed.valor() : null;
    const texto = guardar ? ed.texto() : "";
    editando.delete(td);
    td.classList.remove("dm-hoja-editando");
    const conFoco = td.contains(document.activeElement);
    ed.el.remove();
    if (conFoco) td.focus({ preventScroll: true });
    if (!guardar) {
      pendientes.delete(td);
      limpiarError(td);
      ponerTexto(td, confirmado(td));
      return;
    }
    if (valor === undefined) {
      marcarError(td, { valor: "", texto }, "Elige una opción de la lista.");
      return;
    }
    if (valor === td.dataset.original) {
      pendientes.delete(td);
      limpiarError(td);
      ponerTexto(td, confirmado(td));
      return;
    }
    enviar(td, valor, texto);
  }

  function enviar(td, valor, texto) {
    const hoja = hojaDe(td);
    const fila = td.parentElement;
    const titulo = (editores(hoja)[td.dataset.campo] || {}).titulo || td.dataset.campo;
    confirmado(td);
    pendientes.delete(td);
    limpiarError(td);
    ponerTexto(td, texto);
    td.classList.add("dm-hoja-guardando");
    td.setAttribute("aria-busy", "true");
    const previo = cola.get(td) || Promise.resolve();
    const tarea = previo.then(async () => {
      const datos = new FormData();
      datos.append("valor", valor);
      datos.append("original", td.dataset.original);
      try {
        const r = await ui.enviarJSON(url(hoja.dataset.urlCelda, { pk: fila.dataset.pk, campo: td.dataset.campo }), { datos });
        td.dataset.original = r.valor;
        confirmados.set(td, r.texto);
        if (!pendientes.has(td) && !editando.has(td)) ponerTexto(td, r.texto);
        destello(td);
        anunciar(hoja, `Guardado: ${titulo} de «${fila.dataset.titulo}».`);
      } catch (e) {
        const d = e.datos || {};
        if (e.estado === 409 && d.conflicto) {
          td.dataset.original = d.valor;
          confirmados.set(td, d.texto || "");
        } else if (e.estado === 403 || e.estado === 404) {
          ponerTexto(td, confirmado(td));
          ui.avisar(e.message, "error");
          return;
        }
        marcarError(td, { valor, texto }, e.message);
        if (document.activeElement === td && !editando.has(td)) editar(td, undefined, true);
      } finally {
        td.classList.remove("dm-hoja-guardando");
        td.removeAttribute("aria-busy");
      }
    });
    cola.set(td, tarea.catch(() => {}));
  }

  // Celda activa y movimiento (una sola parada de Tab: tabindex 0 en la activa y -1 en las demás).
  function activar(td, enfocar) {
    const hoja = hojaDe(td);
    hoja.querySelectorAll('tbody td[tabindex="0"]').forEach((x) => { if (x !== td) x.tabIndex = -1; });
    td.tabIndex = 0;
    if (enfocar) {
      td.focus({ preventScroll: true });
      td.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }

  function vecina(td, df, dc) {
    const filas = filasDe(hojaDe(td));
    const i = filas.indexOf(td.parentElement);
    const j = celdasDe(td.parentElement).indexOf(td);
    const fila = filas[Math.min(filas.length - 1, Math.max(0, i + df))];
    const celdas = celdasDe(fila);
    return celdas[Math.min(celdas.length - 1, Math.max(0, j + dc))];
  }

  function siguienteDeDatos(td, atras) {
    const todas = filasDe(hojaDe(td)).flatMap((f) => celdasDe(f).filter((c) => c.dataset.campo));
    const i = todas.indexOf(td);
    return todas[i + (atras ? -1 : 1)] || null;
  }

  function moverCon(ev, td) {
    const filas = filasDe(hojaDe(td));
    const celdas = celdasDe(td.parentElement);
    switch (ev.key) {
      case "ArrowUp": return vecina(td, -1, 0);
      case "ArrowDown": return vecina(td, 1, 0);
      case "ArrowLeft": return vecina(td, 0, -1);
      case "ArrowRight": return vecina(td, 0, 1);
      case "PageUp": return vecina(td, -10, 0);
      case "PageDown": return vecina(td, 10, 0);
      case "Home": return ev.ctrlKey || ev.metaKey ? celdasDe(filas[0])[0] : celdas[0];
      case "End": {
        if (!(ev.ctrlKey || ev.metaKey)) return celdas[celdas.length - 1];
        const ultima = celdasDe(filas[filas.length - 1]);
        return ultima[ultima.length - 1];
      }
      default: return null;
    }
  }

  document.addEventListener("keydown", (ev) => {
    const hoja = hojaDe(ev.target);
    if (!hoja || TELEFONO.matches) return;
    const td = ev.target.closest("tbody td");
    if (!td) return;
    const ed = editando.get(td);
    if (ed) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        if (!ed.cerrarLista()) terminar(td, false);
      } else if (ev.key === "Enter" && !ev.isComposing) {
        ev.preventDefault();
        ed.elegirActiva();
        terminar(td, true);
      } else if (ev.key === "Tab") {
        const destino = siguienteDeDatos(td, ev.shiftKey);
        ed.elegirActiva();
        terminar(td, true);
        if (destino) { ev.preventDefault(); activar(destino, true); }
      }
      return;
    }
    if (ev.altKey) return;
    if (ev.target.matches("input[type=checkbox]") && ev.key === " ") return; // la casilla se marca sola
    if (ev.key === "Tab") {
      const destino = siguienteDeDatos(td, ev.shiftKey);
      if (destino) { ev.preventDefault(); activar(destino, true); }
      return;
    }
    const destino = moverCon(ev, td);
    if (destino) { ev.preventDefault(); activar(destino, true); return; }
    if (ev.key === "Enter" || ev.key === "F2" || ev.key === " ") {
      const marca = td.querySelector("input[type=checkbox]");
      const enlace = td.querySelector("a[href]");
      if (marca && ev.key === " ") {
        ev.preventDefault();
        marca.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, shiftKey: ev.shiftKey }));
      } else if (enlace && ev.key === "Enter") {
        enlace.click();
      } else if (esEditable(td)) {
        ev.preventDefault();
        editar(td);
      }
      return;
    }
    const conf = esEditable(td) && editores(hoja)[td.dataset.campo];
    if (conf && ev.key.length === 1 && !ev.ctrlKey && !ev.metaKey && EDITA_AL_TECLEAR.includes(conf.editor)) {
      ev.preventDefault();
      editar(td, ev.key);
    }
  });

  document.addEventListener("click", (ev) => {
    const td = ev.target.closest && ev.target.closest("[data-dm-hoja] tbody td");
    if (!td || TELEFONO.matches) return;
    if (editando.has(td)) return;
    if (ev.target.closest("a, input")) { activar(td, false); return; }
    activar(td, true);
    if (esEditable(td)) editar(td);
  });

  document.addEventListener("focusin", (ev) => {
    const td = ev.target.closest && ev.target.closest("[data-dm-hoja] tbody td");
    if (td && td.tabIndex !== 0) activar(td, false);
  });

  // Salir de la celda guarda; si no cambió, terminar() no manda nada.
  document.addEventListener("focusout", (ev) => {
    const td = ev.target.closest && ev.target.closest("td.dm-hoja-editando");
    if (!td || td.contains(ev.relatedTarget)) return;
    setTimeout(() => {
      if (td.isConnected && editando.has(td) && !td.contains(document.activeElement)) terminar(td, true);
    }, 0);
  });

  // Lo que cambió masivo.js: misma celda, mismo estado que un guardado propio.
  function actualizarCelda(hoja, pk, campo, valor, texto) {
    const fila = hoja.querySelector(`tbody tr[data-pk="${CSS.escape(String(pk))}"]`);
    const td = fila && fila.querySelector(`td[data-campo="${CSS.escape(campo)}"]`);
    if (!td) return;
    if (esEditable(td)) td.dataset.original = valor;
    confirmados.set(td, texto);
    pendientes.delete(td);
    limpiarError(td);
    if (!editando.has(td)) ponerTexto(td, texto);
    destello(td);
  }

  function iniciar() {
    document.querySelectorAll("[data-dm-hoja]").forEach((h) => ui._.arrancar("hoja/hoja", h, (hoja) => {
      if (hoja.querySelector('tbody td[tabindex="0"]')) return;
      const primera = hoja.querySelector("tbody td[data-campo]");
      if (primera) primera.tabIndex = 0;
    }));
    ui._.arrancar("hoja/hoja", document.documentElement);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciar);
  else iniciar();

  window.djangomHoja = { crearEditor, editores, actualizarCelda, anunciar };
})();
