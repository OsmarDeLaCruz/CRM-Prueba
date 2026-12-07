/* djangoM tablero — arrastrar y soltar tarjetas entre columnas (SortableJS) y «Mover a…» sin arrastrar.
   Estado: en incubación. Lo que pagaron en uso real el tablero de producción de Creativo
   (crm/static/crm/areas/produccion.js) y el de prospectos de cimejal (crm/static/crm/app.js, [data-board]).
   Habla con djangom.tablero.vistas.mover por window.djangomUi.enviarJSON (POST objeto, columna, desde) y avisa con
   djangomUi.avisar. Se carga después de los JS de djangom/ui y de vendor/Sortable.min.js (defer y en ese orden;
   djangom/tablero/tablero.html los trae). Sin Sortable queda «Mover a…». Se puede cargar dos veces.

   Convenciones (atributos data-*), con el hallazgo de origen:
   - [data-dm-tablero]           el tablero. data-dm-mover-url: el endpoint de mover (sin él, solo se mira).
   - [data-dm-columnas]          el contenedor que se desplaza en horizontal. Mide el alto que le queda en la ventana
                                 y cada columna se desplaza por dentro: con un descuento fijo sobraba una franja
                                 (cimejal n=28) y con el alto de la columna más larga se perdían los títulos (Creativo).
   - [data-dm-columna="valor"]   una columna. data-dm-ocultas: tarjetas fuera del límite, que cuentan en su total.
   - [data-dm-lista]             la lista de tarjetas que maneja Sortable. data-dm-vacia: el texto de columna vacía,
                                 que también es dónde soltar (Creativo; cimejal D8: una columna corta era difícil).
   - [data-dm-conteo]            el total de la columna (en su título y en el índice); se recuenta en cada movimiento.
   - [data-dm-nombre]            el título de la columna, para los avisos.
   - [data-dm-tarjeta="pk"]      una tarjeta. data-dm-titulo: su nombre en los avisos. data-dm-fija: no se mueve
                                 (Creativo N14).
   - [data-dm-mover]             botón «Mover a…» de la tarjeta (teclado, lector y dedo; Creativo, cimejal M6).
   - [data-dm-menu]              el <dialog> de «Mover a…», con [data-dm-menu-titulo], [data-dm-menu-donde] y un
                                 botón [data-dm-destino="valor"] por columna.
   - [data-dm-pide="valor"]      <dialog> de una columna que pide datos antes de recibir una tarjeta (perder exige el
                                 motivo; cimejal «No interesado»). Soltar ahí o elegirla en «Mover a…» lo abre con la
                                 tarjeta ya en la columna, ocupada; su form (del servidor, con «objeto» y «desde» que se
                                 llenan aquí) es el que viaja a mover. Un error por campo se pinta en el form con
                                 djangomUi.pintarErrores y el diálogo sigue abierto; cerrarlo sin mover devuelve la
                                 tarjeta y lo anuncia. [data-dm-pide-titulo]: dónde va el nombre de la tarjeta.
   - [data-dm-anuncio]           región viva del tablero: a dónde volvió una tarjeta que no se movió.
   - [data-dm-ir="valor"]        enlace del índice de columnas (teléfono): lleva a la columna y marca la que se ve.
   - [data-dm-deshacer]          el «Deshacer» del aviso tras mover (lo pone este script); Ctrl+Z o ⌘Z lo pulsa.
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
  if (window.djangomTablero) return;
  const ui = window.djangomUi;
  if (!ui) { console.error("djangom/tablero/tablero.js se carga después de los JS de djangom/ui"); return; }

  const GUARDANDO = "dm-tablero-guardando";
  const quieto = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const columnaDe = (el) => el.closest("[data-dm-columna]");
  const valorDe = (tarjeta) => (columnaDe(tarjeta) ? columnaDe(tarjeta).dataset.dmColumna : "");
  const columnasDe = (tablero) => [...tablero.querySelectorAll("[data-dm-columna]")];
  const columna = (tablero, valor) => columnasDe(tablero).find((c) => c.dataset.dmColumna === valor) || null;
  const listaDe = (tablero, valor) => { const c = columna(tablero, valor); return c ? c.querySelector("[data-dm-lista]") : null; };
  const tituloDe = (tarjeta) => tarjeta.dataset.dmTitulo || "La tarjeta";
  function nombreDe(tablero, valor) {
    const c = columna(tablero, valor);
    const n = c && c.querySelector("[data-dm-nombre]");
    return (n ? n.textContent : valor).trim();
  }

  // Conteos: las tarjetas que se ven más las que no caben (data-dm-ocultas), como lo cuenta el servidor.
  function contar(tablero) {
    columnasDe(tablero).forEach((col) => {
      const n = col.querySelectorAll("[data-dm-lista] > [data-dm-tarjeta]").length + Number(col.dataset.dmOcultas || 0);
      const ir = [...tablero.querySelectorAll("[data-dm-ir]")].find((a) => a.dataset.dmIr === col.dataset.dmColumna);
      [...col.querySelectorAll("[data-dm-conteo]"), ...(ir ? ir.querySelectorAll("[data-dm-conteo]") : [])]
        .forEach((nodo) => { nodo.textContent = String(n); });
    });
  }

  // Se vacía y se escribe un momento después: el mismo texto dos veces seguidas también se anuncia.
  function anunciar(tablero, texto) {
    const region = tablero.querySelector("[data-dm-anuncio]");
    if (!region) return;
    region.textContent = "";
    setTimeout(() => { region.textContent = texto; }, 60);
  }

  // Mientras se guarda, la tarjeta no se arrastra ni abre «Mover a…»: dos movimientos de la misma tarjeta no viajan
  // juntos. aria-disabled y no disabled: el foco vuelve a ese botón al cerrar el menú, y uno desactivado no lo toma.
  function ocupar(tarjeta, si) {
    tarjeta.classList.toggle(GUARDANDO, si);
    if (si) tarjeta.setAttribute("aria-busy", "true"); else tarjeta.removeAttribute("aria-busy");
    tarjeta.querySelectorAll("[data-dm-mover]").forEach((b) => {
      if (si) b.setAttribute("aria-disabled", "true"); else b.removeAttribute("aria-disabled");
    });
  }

  // Mover el nodo le quita el foco a lo que lo tenía dentro (cimejal colocarTarjeta): se le devuelve.
  function poner(tarjeta, lista, antesDe) {
    const conFoco = tarjeta.contains(document.activeElement) ? document.activeElement : null;
    lista.insertBefore(tarjeta, antesDe && antesDe.parentElement === lista ? antesDe : null);
    if (conFoco) conFoco.focus({ preventScroll: true });
  }
  const lugarDe = (tarjeta) => ({ lista: tarjeta.parentElement, siguiente: tarjeta.nextElementSibling });

  // Dónde quedó: a la vista dentro de su columna y la columna dentro del tablero, con un resalte breve. Al soltarla
  // en su lugar parecía desaparecer (Creativo N15). Solo se desplazan la lista y el tablero, no la página.
  function mostrar(tarjeta) {
    const suave = quieto() ? "auto" : "smooth";
    const lista = tarjeta.parentElement;
    const cont = tarjeta.closest("[data-dm-columnas]");
    if (lista) {
      const c = lista.getBoundingClientRect();
      const t = tarjeta.getBoundingClientRect();
      const dy = t.top < c.top ? t.top - c.top - 8 : t.bottom > c.bottom ? t.bottom - c.bottom + 8 : 0;
      if (dy) lista.scrollBy({ top: dy, behavior: suave });
    }
    const col = columnaDe(tarjeta);
    if (cont && col) {
      const c = cont.getBoundingClientRect();
      const k = col.getBoundingClientRect();
      const dx = k.left < c.left ? k.left - c.left : k.right > c.right ? k.right - c.right : 0;
      if (dx) cont.scrollBy({ left: dx, behavior: suave });
    }
    tarjeta.classList.remove("dm-tablero-recien");
    void tarjeta.offsetWidth; // reinicia el resalte si se mueve dos veces seguidas
    tarjeta.classList.add("dm-tablero-recien");
    clearTimeout(Number(tarjeta.dataset.dmResalte || 0));
    tarjeta.dataset.dmResalte = String(setTimeout(() => tarjeta.classList.remove("dm-tablero-recien"), 1600));
  }

  /* La tarjeta ya está en la columna `a` (la soltaron ahí o la puso «Mover a…»); `lugar` es de dónde salió. Si el
     servidor no lo guarda vuelve a su lugar con el motivo (cimejal M6). Si otra persona ya la había movido (409), va a
     la columna donde está de verdad (Creativo H26). Un 401 o una redirección los resuelve enviarJSON (cimejal D1:
     el login se tomaba por éxito). Con `form` (el del diálogo de una columna que pide datos), sus campos viajan y un
     error por campo se queda en el form: devuelve "corregir" y la tarjeta sigue esperando en su destino. */
  async function mover(tablero, tarjeta, de, a, lugar, form, esDeshacer) {
    retirarDeshacer();
    ocupar(tarjeta, true);
    contar(tablero);
    const datos = form ? new FormData(form) : new FormData();
    datos.set("objeto", tarjeta.dataset.dmTarjeta);
    datos.set("columna", a);
    datos.set("desde", de);
    try {
      const r = await ui.enviarJSON(tablero.dataset.dmMoverUrl, { datos, form });
      ocupar(tarjeta, false);
      if (esDeshacer) ui.avisar(`Se deshizo: «${tituloDe(tarjeta)}» volvió a «${nombreDe(tablero, a)}».`, "bien");
      else ofrecerDeshacer(tablero, tarjeta, de, a, lugar, r.mensaje || `«${tituloDe(tarjeta)}» pasó a «${nombreDe(tablero, a)}».`);
      mostrar(tarjeta);
      return true;
    } catch (err) {
      const datosError = err.datos || {};
      if (form && datosError.errores && err.estado === 400) {
        ui.pintarErrores(form, { ...datosError, error: datosError.error || err.message });
        return "corregir";
      }
      ocupar(tarjeta, false);
      const real = err.estado === 409 ? listaDe(tablero, datosError.columna || "") : null;
      if (real) {
        poner(tarjeta, real, real.firstElementChild);
        anunciar(tablero, `«${tituloDe(tarjeta)}» está en «${nombreDe(tablero, datosError.columna)}».`);
      } else {
        poner(tarjeta, lugar.lista, lugar.siguiente);
        anunciar(tablero, `«${tituloDe(tarjeta)}» volvió a «${nombreDe(tablero, de)}».`);
      }
      contar(tablero);
      const recargar = datosError.recargar ? { accion: { texto: "Recargar", alPulsar: () => window.location.reload() } } : undefined;
      ui.avisar(err.message || "No se pudo mover. Inténtalo de nuevo.", err.estado === 409 ? "aviso" : "error", recargar);
      return false;
    }
  }

  /* Deshacer (cimejal M6): el aviso de un movimiento guardado ofrece «Deshacer», y Ctrl+Z (⌘Z en Mac) lo pulsa. La
     tarjeta vuelve a su columna y lugar de antes por el mismo endpoint de mover (de `a` a `de`), así que pasa por los
     mismos permisos y el mismo 409: si el servidor lo niega, se queda donde está y el aviso dice por qué. Solo se
     deshace el último movimiento: cualquier otro (también el que abre el diálogo de una columna que pide datos) le
     quita el «Deshacer» al aviso anterior. No se ofrece si la columna de origen pide datos, porque volver a ella
     abriría su diálogo; ni tras deshacer (no hay rehacer). cimejal usaba un endpoint aparte que borra el cambio de la
     bitácora; aquí el regreso es un movimiento más y queda en la bitácora del proyecto como tal. */
  const ATAJO = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || "") ? "⌘Z" : "Ctrl+Z";
  let deshacible = null; // { boton, tecla, tablero, tarjeta, de, a, lugar } del último movimiento
  function retirarDeshacer() {
    if (!deshacible) return;
    deshacible.boton.remove();
    deshacible.tecla.remove();
    deshacible = null;
  }
  function ofrecerDeshacer(tablero, tarjeta, de, a, lugar, texto) {
    if (dialogoPide(tablero, de)) { ui.avisar(texto, "bien"); return; }
    const m = { tablero, tarjeta, de, a, lugar, conTeclado: false, porAtajo: false };
    const aviso = ui.avisar(texto, "bien", { accion: { texto: "Deshacer", alPulsar: () => deshacer(m) } });
    m.boton = aviso.querySelector(".dm-toast-accion");
    m.boton.setAttribute("data-dm-deshacer", "");
    m.boton.setAttribute("aria-keyshortcuts", "Control+Z Meta+Z");
    m.boton.title = `Deshacer (${ATAJO})`;
    m.tecla = document.createElement("kbd");
    m.tecla.className = "dm-kbd dm-tablero-atajo";
    m.tecla.textContent = ATAJO;
    m.boton.after(m.tecla);
    // nucleo.js cierra el aviso antes de llamar a alPulsar y el foco se va a <main>: se anota antes si venía del teclado.
    // Ctrl+Z hace un click() programático sobre un botón sin foco, así que el atajo lo marca aparte.
    m.boton.addEventListener("click", () => {
      m.conTeclado = m.porAtajo || m.boton.matches(":focus-visible");
      m.porAtajo = false;
    }, true);
    deshacible = m;
  }
  function deshacer(m) {
    if (deshacible !== m) return;
    deshacible = null;
    const { tablero, tarjeta, de, a } = m;
    const lista = listaDe(tablero, de);
    // La tarjeta ya no está donde la dejó ese movimiento (la recargó htmx, la movió otra cosa, la ocupa el script de un
    // CRM: el tablero mismo retira el «Deshacer» al mover): no hay qué deshacer. nucleo.js ya cerró el aviso, así que se
    // dice por qué no pasó nada.
    if (!lista || !tarjeta.isConnected || valorDe(tarjeta) !== a || tarjeta.classList.contains(GUARDANDO)) {
      ui.avisar("Ya no se puede deshacer ese movimiento.", "aviso");
      return;
    }
    const aqui = lugarDe(tarjeta);
    poner(tarjeta, lista, m.lugar.lista === lista ? m.lugar.siguiente : lista.firstElementChild);
    const foco = m.conTeclado && (tarjeta.querySelector("[data-dm-mover]") || tarjeta.querySelector(".dm-tablero-enlace"));
    if (foco) foco.focus({ preventScroll: true });
    mover(tablero, tarjeta, a, de, aqui, null, true);
  }
  // Ctrl+Z (⌘Z) pulsa el «Deshacer» vigente. No dentro de un campo de texto (ahí deshace lo escrito), con un diálogo
  // abierto, con Mayús (rehacer) ni con Alt.
  document.addEventListener("keydown", (ev) => {
    if ((ev.key || "").toLowerCase() !== "z" || !(ev.ctrlKey || ev.metaKey) || ev.shiftKey || ev.altKey) return;
    if (ev.repeat || ev.defaultPrevented || !deshacible || !deshacible.boton.isConnected) return;
    const t = ev.target;
    if (t && (t.isContentEditable || (t.closest && t.closest("input, textarea, select, [contenteditable]")))) return;
    if (document.querySelector("dialog[open]")) return;
    ev.preventDefault();
    deshacible.porAtajo = true;
    deshacible.boton.click();
  });

  /* Columnas que piden datos: la tarjeta espera en su destino, ocupada, mientras el diálogo está abierto. Solo el
     envío del form la mueve; cerrar el diálogo de otro modo (Volver, Escape, el fondo) la devuelve. */
  let espera = null; // { tablero, tarjeta, de, a, lugar, dialogo, enviando }
  const dialogoPide = (tablero, valor) => [...tablero.querySelectorAll("[data-dm-pide]")].find((d) => d.dataset.dmPide === valor) || null;

  function llevar(tablero, tarjeta, de, a, lugar) {
    const d = dialogoPide(tablero, a);
    if (!d || typeof d.showModal !== "function") { mover(tablero, tarjeta, de, a, lugar); return; }
    retirarDeshacer();
    ocupar(tarjeta, true);
    contar(tablero);
    espera = { tablero, tarjeta, de, a, lugar, dialogo: d, enviando: false };
    const titulo = d.querySelector("[data-dm-pide-titulo]");
    if (titulo) titulo.textContent = `«${tituloDe(tarjeta)}»`;
    const form = d.querySelector("form");
    if (form) ui.limpiarErrores(form); // los errores de la vez anterior no son de este intento
    // llenar: otra tarjeta vacía el form; reabrirlo para la misma conserva lo escrito (dialogos.js).
    const llenar = JSON.stringify({ objeto: tarjeta.dataset.dmTarjeta, desde: de });
    ui.abrirDialogo(d, { abridor: tarjeta.querySelector("[data-dm-mover]"), llenar });
  }

  function devolver(p) {
    ocupar(p.tarjeta, false);
    poner(p.tarjeta, p.lugar.lista, p.lugar.siguiente);
    contar(p.tablero);
    anunciar(p.tablero, `«${tituloDe(p.tarjeta)}» volvió a «${nombreDe(p.tablero, p.de)}»: no se movió.`);
  }

  document.addEventListener("submit", async (ev) => {
    const form = ev.target;
    const d = form instanceof HTMLFormElement && form.closest("[data-dm-pide]");
    if (!d) return;
    ev.preventDefault();
    const p = espera;
    if (!p || p.dialogo !== d || p.enviando) return;
    p.enviando = true;
    d.setAttribute("data-dm-fijo", ""); // mientras viaja, el clic en el fondo no lo cierra
    form.setAttribute("aria-busy", "true");
    const r = await mover(p.tablero, p.tarjeta, p.de, p.a, p.lugar, form);
    p.enviando = false;
    d.removeAttribute("data-dm-fijo");
    form.removeAttribute("aria-busy");
    if (r === "corregir") return;
    espera = null; // ya resuelto: cerrar no la devuelve
    d.close();
  });
  // Escape mientras viaja tampoco lo cierra: la respuesta decide dónde queda la tarjeta.
  document.addEventListener("cancel", (ev) => {
    if (espera && espera.enviando && ev.target === espera.dialogo) ev.preventDefault();
  }, true);
  // El evento close llega en una tarea aparte: si el diálogo ya se volvió a abrir (otra tarjeta a la misma columna), es
  // el cierre de antes y no devuelve a la de ahora.
  document.addEventListener("close", (ev) => {
    if (!espera || ev.target !== espera.dialogo || ev.target.open) return;
    const p = espera;
    espera = null;
    devolver(p);
  }, true);

  // «Mover a…»: un <dialog> con una opción por columna; la actual está desactivada y dice «Aquí está».
  let abierto = null; // { tablero, tarjeta } del menú abierto
  function abrirMenu(tablero, tarjeta, boton) {
    const d = tablero.querySelector("[data-dm-menu]");
    if (!d || typeof d.showModal !== "function" || tarjeta.classList.contains(GUARDANDO)) return;
    const de = valorDe(tarjeta);
    d.querySelector("[data-dm-menu-titulo]").textContent = `«${tituloDe(tarjeta)}»`;
    d.querySelector("[data-dm-menu-donde]").textContent = `Está en «${nombreDe(tablero, de)}». Elige a qué columna pasa.`;
    const botones = [...d.querySelectorAll("[data-dm-destino]")];
    botones.forEach((b) => {
      const aqui = b.dataset.dmDestino === de;
      b.disabled = aqui;
      let marca = b.querySelector(".dm-tablero-aqui");
      if (aqui && !marca) {
        marca = document.createElement("span");
        marca.className = "dm-tablero-aqui";
        marca.textContent = "Aquí está";
        b.append(marca);
      } else if (!aqui && marca) {
        marca.remove();
      }
    });
    abierto = { tablero, tarjeta };
    if (ui.abrirDialogo) ui.abrirDialogo(d, { sinForm: true, abridor: boton });
    else d.showModal();
    // El foco arranca en la columna siguiente: es el movimiento de casi siempre (Creativo).
    const i = botones.findIndex((b) => b.dataset.dmDestino === de);
    const siguiente = botones[i + 1] && !botones[i + 1].disabled ? botones[i + 1] : botones.find((b) => !b.disabled);
    if (siguiente) siguiente.focus();
  }

  document.addEventListener("click", (ev) => {
    if (!ev.target.closest) return;
    const boton = ev.target.closest("[data-dm-mover]");
    if (boton) {
      const tablero = boton.closest("[data-dm-tablero]");
      const tarjeta = boton.closest("[data-dm-tarjeta]");
      ev.preventDefault();
      if (tablero && tarjeta && boton.getAttribute("aria-disabled") !== "true") abrirMenu(tablero, tarjeta, boton);
      return;
    }
    const destino = ev.target.closest("[data-dm-destino]");
    if (!destino || destino.disabled || !abierto) return;
    const { tablero, tarjeta } = abierto;
    abierto = null;
    destino.closest("dialog").close(); // dialogos.js devuelve el foco a «Mover a…», ya en la columna nueva
    const de = valorDe(tarjeta);
    const a = destino.dataset.dmDestino;
    const lista = listaDe(tablero, a);
    if (!lista || a === de || tarjeta.classList.contains(GUARDANDO)) return;
    const lugar = lugarDe(tarjeta);
    poner(tarjeta, lista, lista.firstElementChild);
    llevar(tablero, tarjeta, de, a, lugar);
  });
  // Con el menú ya reabierto, el close rezagado del cierre anterior (Esc y Enter seguidos) no lo olvida: dejaba el clic
  // en el destino sin efecto y el menú abierto.
  document.addEventListener("close", (ev) => {
    if (ev.target.matches && ev.target.matches("[data-dm-menu]") && !ev.target.open) abierto = null;
  }, true);

  /* Desplazamiento propio en las orillas y no el de Sortable (scroll: false): el de Sortable 1.15 seguía desplazando
     con el dedo ya fuera de la orilla y soltaba en otra columna (Creativo H27), y en el margen del teléfono desplazaba
     la página y no el tablero (N16). Aquí manda el puntero contra la orilla visible del tablero, cuadro a cuadro. */
  const ORILLA = 60; // px desde la orilla, con margen para el dedo
  const VELOCIDAD = 330; // px/s: llega a la columna de al lado sin pasarse
  let puntero = null;
  let cuadro = 0;
  function seguirPuntero(e) {
    const p = e.touches ? e.touches[0] : e;
    if (p) puntero = { x: p.clientX, y: p.clientY };
  }
  ["pointermove", "touchmove"].forEach((tipo) => document.addEventListener(tipo, seguirPuntero, { capture: true, passive: true }));
  function desplazarEnOrillas(cont) {
    cancelAnimationFrame(cuadro);
    let antes = 0;
    let resto = 0;
    const paso = (ahora) => {
      if (!cont.classList.contains("dm-tablero-arrastrando")) return;
      const dt = antes ? Math.min(ahora - antes, 50) / 1000 : 0;
      antes = ahora;
      const caja = cont.getBoundingClientRect();
      const izquierda = Math.max(caja.left, 0);
      const derecha = Math.min(caja.right, document.documentElement.clientWidth);
      const altura = puntero && puntero.y >= caja.top - ORILLA && puntero.y <= caja.bottom + ORILLA;
      const sentido = !altura ? 0 : puntero.x >= derecha - ORILLA ? 1 : puntero.x <= izquierda + ORILLA ? -1 : 0;
      if (sentido && dt) {
        resto += sentido * VELOCIDAD * dt;
        const px = Math.trunc(resto);
        if (px) { cont.scrollLeft += px; resto -= px; }
      } else {
        resto = 0;
      }
      cuadro = requestAnimationFrame(paso);
    };
    cuadro = requestAnimationFrame(paso);
  }

  const lugares = new WeakMap(); // tarjeta elegida → de dónde salió
  let soltadaEn = 0;
  function iniciarArrastre(tablero) {
    const Sortable = window.Sortable;
    const cont = tablero.querySelector("[data-dm-columnas]");
    if (!Sortable || !cont || !tablero.dataset.dmMoverUrl) return;
    tablero.querySelectorAll("[data-dm-lista]").forEach((lista) => {
      if (lista.dataset.dmArrastre) return;
      lista.dataset.dmArrastre = "1";
      Sortable.create(lista, {
        group: tablero.id || "dm-tablero",
        sort: false, // el orden dentro de la columna lo pone el servidor: reordenar a mano no se guardaría
        draggable: "[data-dm-tarjeta]:not([data-dm-fija]):not(." + GUARDANDO + ")",
        filter: "[data-dm-mover]",
        preventOnFilter: false, // «Mover a…» sigue recibiendo su clic
        animation: quieto() ? 0 : 150,
        delay: 150,
        delayOnTouchOnly: true, // con el dedo: tocar y esperar arrastra; deslizar desplaza el tablero
        touchStartThreshold: 6, // un dedo que tiembla no cancela el arrastre
        forceFallback: true, // con el dedo no hay dragover: sin esto no sigue al dedo de columna en columna
        fallbackOnBody: true, // la copia que sigue al puntero no se recorta en su columna
        scroll: false, // lo hace desplazarEnOrillas
        ghostClass: "dm-tablero-hueco",
        chosenClass: "dm-tablero-elegida",
        fallbackClass: "dm-tablero-flotante",
        onChoose: (ev) => { lugares.set(ev.item, lugarDe(ev.item)); },
        onStart: () => {
          cont.classList.add("dm-tablero-arrastrando");
          desplazarEnOrillas(cont);
        },
        onEnd: (ev) => {
          cont.classList.remove("dm-tablero-arrastrando");
          cancelAnimationFrame(cuadro);
          soltadaEn = Date.now();
          if (ev.from === ev.to) return;
          const lugar = lugares.get(ev.item) || { lista: ev.from, siguiente: null };
          llevar(tablero, ev.item, columnaDe(ev.from).dataset.dmColumna, columnaDe(ev.to).dataset.dmColumna, lugar);
        },
      });
    });
  }
  // Soltar la tarjeta no es abrirla: el clic que llega justo después del arrastre no navega (Creativo).
  document.addEventListener("click", (e) => {
    if (Date.now() - soltadaEn < 400 && e.target.closest && e.target.closest("[data-dm-tarjeta]")) {
      e.preventDefault();
      e.stopPropagation();
    }
  }, true);

  /* Alto: lo que queda de la ventana desde donde empieza el tablero, menos lo que va debajo de él en la página. Lo de
     abajo se mide hasta el final del <body> y no con scrollHeight, que nunca es menor que la ventana: en una página
     corta contaba el hueco vacío como contenido y el tablero quedaba 165 px más bajo (la franja de cimejal n=28). */
  function medir(tablero) {
    const cont = tablero.querySelector("[data-dm-columnas]");
    if (!cont || !cont.isConnected) return;
    const caja = cont.getBoundingClientRect();
    const fin = document.body.getBoundingClientRect().bottom + parseFloat(getComputedStyle(document.body).marginBottom || "0");
    const abajo = Math.max(0, fin - caja.bottom);
    cont.style.setProperty("--dm-tablero-arriba", `${Math.round(caja.top + window.scrollY)}px`);
    cont.style.setProperty("--dm-tablero-abajo", `${Math.round(abajo)}px`);
    marcarOrillas(cont);
  }
  // Hay más columnas a un lado: la orilla se desvanece para que se note (Creativo, laptop de 1024 y teléfono).
  function marcarOrillas(cont) {
    cont.classList.toggle("dm-tablero-mas-izq", cont.scrollLeft > 2);
    cont.classList.toggle("dm-tablero-mas-der", cont.scrollLeft + cont.clientWidth < cont.scrollWidth - 2);
  }

  // Índice de columnas (teléfono): la primera que se ve casi entera marca su enlace.
  function iniciarIndice(tablero, cont) {
    const indice = [...tablero.querySelectorAll("[data-dm-ir]")];
    if (!indice.length || typeof IntersectionObserver !== "function") return;
    const vistas = new Map();
    const observador = new IntersectionObserver((entradas) => {
      entradas.forEach((e) => vistas.set(e.target.dataset.dmColumna, e.intersectionRatio >= 0.6));
      const primera = columnasDe(tablero).map((c) => c.dataset.dmColumna).find((v) => vistas.get(v));
      if (primera === undefined) return;
      indice.forEach((a) => {
        if (a.dataset.dmIr === primera) a.setAttribute("aria-current", "true");
        else a.removeAttribute("aria-current");
      });
    }, { root: cont, threshold: 0.6 });
    columnasDe(tablero).forEach((c) => observador.observe(c));
  }
  document.addEventListener("click", (e) => {
    const enlace = e.target.closest && e.target.closest("[data-dm-ir]");
    const tablero = enlace && enlace.closest("[data-dm-tablero]");
    const col = tablero && columna(tablero, enlace.dataset.dmIr);
    if (!col) return;
    e.preventDefault();
    col.scrollIntoView({ inline: "start", block: "nearest", behavior: quieto() ? "auto" : "smooth" });
  });

  function iniciar(tablero) {
    if (tablero.dataset.dmIniciado) return;
    tablero.dataset.dmIniciado = "1";
    const cont = tablero.querySelector("[data-dm-columnas]");
    iniciarArrastre(tablero);
    if (!cont) return;
    medir(tablero);
    cont.addEventListener("scroll", () => marcarOrillas(cont), { passive: true });
    iniciarIndice(tablero, cont);
  }
  function iniciarTodos() {
    document.querySelectorAll("[data-dm-tablero]").forEach((t) => arrancar("tablero/tablero", t, iniciar));
    arrancar("tablero/tablero", document.documentElement);
  }
  let pendiente = 0;
  window.addEventListener("resize", () => {
    cancelAnimationFrame(pendiente);
    pendiente = requestAnimationFrame(() => document.querySelectorAll("[data-dm-tablero]").forEach(medir));
  });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => document.querySelectorAll("[data-dm-tablero]").forEach(medir));
  // Un tablero que llega con htmx (filtros) es otro nodo.
  document.addEventListener("htmx:afterSettle", iniciarTodos);
  // «Atrás» desde la ficha con la página en memoria (bfcache) mostraba el tablero de antes (Creativo).
  window.addEventListener("pageshow", (e) => {
    if (e.persisted && document.querySelector("[data-dm-tablero]")) window.location.reload();
  });

  window.djangomTablero = { iniciar, contar };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciarTodos);
  else iniciarTodos();
})();
