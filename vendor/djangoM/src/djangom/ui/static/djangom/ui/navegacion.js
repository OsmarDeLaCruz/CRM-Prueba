/* djangoM ui — navegación: filtros que se envían solos, filas enlace, descargas y foco bajo barras pegajosas.
   Va después de borradores.js (ver el comentario inicial de nucleo.js).
   El selector de periodo es de djangom/periodo/periodo.js: aquí nada dentro de [data-periodo].

   Convenciones (atributos data-*), con el hallazgo de origen:
   - [data-autosubmit]           en <select>/<input>: envía su form al cambiar; una fecha solo completa y válida, tras
                                 una pausa al teclear (cimejal, Creativo; Chrome lanza change a media escritura).
   - tr[data-href="/url"]        toda la fila es enlace, menos sus controles; Cmd/Ctrl/Mayús o clic central abren
                                 pestaña nueva; seleccionar texto no navega (cimejal).
   - a[data-descarga]["texto"]   descarga por fetch con el botón ocupado («Generando PDF…» o el texto dado) y aviso si
                                 falla; un 401 o una página HTML no se guardan como archivo (cimejal). Con el botón de ancho fijo, el script
                                 pone data-dm-generando (el rótulo de ocupado) mientras dura y ui.css lo dibuja bajo el botón.
   - .dm-pestanas (_pestanas.html) y [data-dm-vistas] (djangom.vistas)  al cargar, la pestaña actual queda a la vista
                                 dentro de la barra y data-dm-mas="inicio|fin|ambos" marca de qué lado hay pestañas
                                 fuera (degradado en ui.css) (hatch-crm 2026-10-27; vistas.js se fundió aquí en 0.15).
   - .dm-filtros-plegable          <details> con todos los filtros: abierto en escritorio (>640 px, también al cruzar el
                                 corte) y cerrado en el teléfono hasta que se abra; sin JS queda cerrado (COEBSA 2026-10-29).
   - [data-filtros-activos]       en el summary de .dm-filtros-plegable o .dm-filtros-mas: « (n activos)» o « (n)» con
                                 los campos con valor dentro de su <details>; vacío si no hay. El periodo no cuenta:
                                 siempre tiene valor (COEBSA 2026-10-29).
   - .dm-tabla[data-compacta]      en el teléfono, data-dm-vacia en la [data-movil="meta"] que solo trae espacios y data-dm-inicio (o
                                 data-dm-reserva, «·» invisible) en la primera meta de cada renglón: el «·» de ui.css no queda suelto (MaxiFum 2026-11-15).
   - .dm-chip, .dm-estado          cortado con «…»: recibe data-dm-rotulo y title con su texto completo (catálogo, 2026-11-26).
   - [data-dm-fija="arriba|abajo"] barra pegajosa: el foco con teclado no queda debajo (WCAG 2.4.11). Se escucha focus
                                 en captura: Safari no dispara focusin al entrar con Tab a una fecha (cimejal t=1).
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  if (!ui || !ui._) { console.error("djangom/ui/navegacion.js se carga después de nucleo.js"); return; }
  if (ui._.cargados.has("navegacion")) return;
  ui._.cargados.add("navegacion");
  const { propia, avisar, sesionVencida } = ui._;

  // Envío automático de filtros ([data-autosubmit]).
  // Lo de [data-periodo] lo envía periodo.js. Una fecha a medias (Chrome lanza change con cada dígito del año) no se
  // envía: solo completa, válida y tras una pausa sin cambios.
  const PAUSA_FECHA_MS = 700;
  let esperaFecha = null;
  function enviarForm(form) {
    if (form.requestSubmit) form.requestSubmit();
    else form.submit();
  }
  document.addEventListener("change", (ev) => {
    const el = ev.target.closest && ev.target.closest("[data-autosubmit]");
    if (!el || el.closest("[data-periodo]") || !el.form) return;
    if (/\bchange\b/.test(el.form.getAttribute("hx-trigger") || "")) return; // htmx ya lo envía
    const form = el.form;
    if (el.matches("input[type=date], input[type=month], input[type=datetime-local], input[type=time]")) {
      clearTimeout(esperaFecha);
      if (el.value && (!el.validity.valid || Number(el.value.slice(0, 4)) < 1000)) return;
      esperaFecha = setTimeout(() => enviarForm(form), PAUSA_FECHA_MS);
      return;
    }
    enviarForm(form);
  });

  // Filtros plegables y contador de activos.
  const ESCRITORIO = window.matchMedia("(min-width: 641px)");
  function acomodarFiltros() {
    document.querySelectorAll(".dm-filtros-plegable").forEach((d) => { d.open = ESCRITORIO.matches; });
  }
  const NO_CUENTAN = new Set(["hidden", "button", "submit", "reset", "image"]);
  function filtrosActivos(caja) {
    let n = 0;
    caja.querySelectorAll("input, select, textarea").forEach((c) => {
      if (c.disabled || NO_CUENTAN.has(c.type) || c.closest("[data-periodo]")) return;
      if (c.type === "checkbox" || c.type === "radio") { if (c.checked && c.value !== "") n++; return; }
      if (c.value !== "") n++;
    });
    return n;
  }
  function contarFiltros(raiz) {
    raiz.querySelectorAll("[data-filtros-activos]").forEach((marca) => {
      const caja = marca.closest("details");
      if (!caja) return;
      const n = filtrosActivos(caja);
      if (!n) marca.textContent = "";
      else if (caja.classList.contains("dm-filtros-plegable")) marca.textContent = ` (${n} ${n === 1 ? "activo" : "activos"})`;
      else marca.textContent = ` (${n})`;
    });
  }
  acomodarFiltros();
  contarFiltros(document);
  ESCRITORIO.addEventListener("change", acomodarFiltros);
  // Un form de filtros que llega por htmx se acomoda y cuenta al insertarse, no hasta el primer cambio.
  document.addEventListener("htmx:load", (ev) => {
    const el = ev.target;
    if (!el.querySelectorAll) return;
    const nuevos = [...(el.matches(".dm-filtros-plegable") ? [el] : []), ...el.querySelectorAll(".dm-filtros-plegable")];
    nuevos.forEach((d) => { d.open = ESCRITORIO.matches; });
    contarFiltros(el.closest(".dm-filtros") || el);
  });
  ["input", "change"].forEach((tipo) => document.addEventListener(tipo, (ev) => {
    const form = ev.target.closest && ev.target.closest(".dm-filtros");
    if (form) contarFiltros(form);
  }));

  // Filas enlace (tr[data-href]).
  const CONTROLES_DE_FILA = "a, button, input, select, textarea, label, form, summary, [data-dm-abrir]";
  function seleccionandoEn(fila) {
    const sel = window.getSelection ? window.getSelection() : null;
    return Boolean(sel && !sel.isCollapsed && sel.anchorNode && fila.contains(sel.anchorNode));
  }
  function hrefDeFila(fila) {
    const u = propia(fila.dataset.href);
    return u ? u.href : "";
  }
  document.addEventListener("click", (ev) => {
    const fila = ev.target.closest && ev.target.closest("tr[data-href]");
    if (!fila || ev.defaultPrevented || ev.target.closest(CONTROLES_DE_FILA) || seleccionandoEn(fila)) return;
    const href = hrefDeFila(fila);
    if (!href) return;
    if (ev.metaKey || ev.ctrlKey || ev.shiftKey) window.open(href, "_blank", "noopener");
    else window.location.href = href;
  });
  document.addEventListener("mousedown", (ev) => {
    if (ev.button === 1 && ev.target.closest && ev.target.closest("tr[data-href]") && !ev.target.closest(CONTROLES_DE_FILA)) ev.preventDefault();
  });
  document.addEventListener("auxclick", (ev) => {
    if (ev.button !== 1 || !ev.target.closest) return;
    const fila = ev.target.closest("tr[data-href]");
    if (!fila || ev.target.closest(CONTROLES_DE_FILA)) return;
    const href = hrefDeFila(fila);
    if (!href) return;
    ev.preventDefault();
    window.open(href, "_blank", "noopener");
  });

  // Descargas (a[data-descarga]).
  function textoGenerando(boton) {
    if (boton.dataset.descarga) return boton.dataset.descarga;
    const destino = (boton.getAttribute("href") || "").toLowerCase();
    if (/formato=pdf|\.pdf(?:$|[?#])/.test(destino)) return "Generando PDF…";
    if (/formato=xlsx|\.xlsx(?:$|[?#])/.test(destino)) return "Generando Excel…";
    return "Descargando…";
  }

  // Nombre del archivo desde Content-Disposition (filename* de RFC 5987 primero).
  function nombreDeArchivo(resp, url) {
    const cd = resp.headers.get("Content-Disposition") || "";
    let m = cd.match(/filename\*\s*=\s*[\w-]+'[^']*'([^;]+)/i);
    if (m) {
      try { return decodeURIComponent(m[1].trim().replace(/^"|"$/g, "")); } catch (e) { /* sigue con filename */ }
    }
    m = cd.match(/filename\s*=\s*"([^"]+)"/i) || cd.match(/filename\s*=\s*([^;]+)/i);
    if (m && m[1].trim()) return m[1].trim();
    return new URL(url, window.location.href).pathname.split("/").filter(Boolean).pop() || "descarga";
  }

  function mensajeDescarga(resp) {
    if (resp.redirected) return "No se pudo generar el archivo. Recarga la página e inténtalo de nuevo.";
    if (resp.status === 403) return "No tienes permiso para descargar este archivo.";
    if (resp.status === 404) return "El archivo ya no existe. Recarga la página.";
    if (resp.status >= 500) return "El servidor no pudo generar el archivo. Inténtalo de nuevo en un momento.";
    return "No se pudo descargar el archivo.";
  }

  function guardarArchivo(blob, nombre) {
    const objeto = URL.createObjectURL(blob);
    const enlace = document.createElement("a");
    enlace.href = objeto;
    enlace.download = nombre;
    enlace.hidden = true;
    document.body.append(enlace);
    enlace.click();
    enlace.remove();
    setTimeout(() => URL.revokeObjectURL(objeto), 60000);
  }

  document.addEventListener("click", async (ev) => {
    const boton = ev.target.closest && ev.target.closest("a[data-descarga]");
    // Con teclas modificadoras o clic central, el navegador hace lo suyo (pestaña nueva, etc.).
    if (!boton || ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    ev.preventDefault();
    if (boton.getAttribute("aria-busy") === "true") return;
    const url = boton.href;
    const original = [...boton.childNodes].map((n) => n.cloneNode(true));
    const icono = boton.querySelector("svg");
    boton.setAttribute("aria-busy", "true");
    boton.setAttribute("aria-disabled", "true");
    // Un .dm-btn no cambia de ancho al ocuparse (ui.css): el texto nuevo es más largo y se fija la caja que tenía.
    const fijo = boton.classList.contains("dm-btn");
    // Se mide sin transform: con el ratón, el clic llega con el botón a media escala de :active (scale .97) y la caja
    // quedaba hasta 3 % corta. offsetWidth y el ancho calculado lo ignoran, pero redondean (a entero, a centésimas) y
    // movían al vecino una fracción de píxel. Quitar y devolver el transform en el mismo cuadro no se pinta.
    if (fijo) {
      const { transition, transform } = boton.style;
      boton.style.transition = "none";
      boton.style.transform = "none";
      const caja = boton.getBoundingClientRect();
      boton.style.transform = transform;
      boton.style.transition = transition;
      boton.style.width = `${caja.width}px`;
      boton.style.height = `${caja.height}px`;
    }
    boton.classList.add("dm-ocupado");
    const generando = textoGenerando(boton);
    // Con el botón de ancho fijo el rótulo no cabe: ui.css lo dibuja bajo el botón desde este atributo.
    if (fijo) boton.dataset.dmGenerando = generando;
    boton.replaceChildren(...(icono ? [icono.cloneNode(true)] : []), document.createTextNode(generando));
    try {
      let resp;
      try {
        resp = await fetch(url, { credentials: "same-origin", headers: { "X-Requested-With": "XMLHttpRequest" } });
      } catch (e) {
        throw new Error("Sin conexión con el servidor. Revisa tu red e inténtalo de nuevo.");
      }
      const tipo = resp.headers.get("Content-Type") || "";
      let datos = null;
      if (tipo.includes("application/json")) {
        try { datos = await resp.json(); } catch (e) { datos = null; }
      }
      if (resp.status === 401) { sesionVencida(datos || {}); return; }
      if (datos || !resp.ok || resp.redirected || tipo.includes("text/html")) {
        throw new Error((datos && datos.error) || mensajeDescarga(resp));
      }
      guardarArchivo(await resp.blob(), nombreDeArchivo(resp, url));
    } catch (err) {
      avisar(err.message || "No se pudo descargar el archivo.", "error");
    } finally {
      boton.replaceChildren(...original);
      boton.removeAttribute("aria-busy");
      boton.removeAttribute("aria-disabled");
      boton.classList.remove("dm-ocupado");
      delete boton.dataset.dmGenerando;
      if (fijo) { boton.style.width = ""; boton.style.height = ""; }
    }
  });

  // El foco con teclado no queda bajo las barras pegajosas (WCAG 2.4.11, cimejal t=1).
  // El navegador lleva a la vista lo enfocado pero no descuenta las barras pegajosas ([data-dm-fija]); Safari tampoco
  // al enfocar el campo que rechaza la validación al enviar. Con el puntero no aplica (el contenido se iba bajo el
  // puntero al seleccionar texto): se registra de dónde vino la última interacción. focus en captura, no focusin.
  const AIRE_FOCO = 12;
  let focoConPuntero = false;
  document.addEventListener("pointerdown", () => { focoConPuntero = true; }, true);
  document.addEventListener("keydown", () => { focoConPuntero = false; }, true);
  document.addEventListener("invalid", () => { focoConPuntero = false; }, true);

  function bajoLasBarras(el) {
    const r = el.getBoundingClientRect();
    let arriba = 0;
    let abajo = window.innerHeight;
    document.querySelectorAll("[data-dm-fija]").forEach((barra) => {
      const rb = barra.getBoundingClientRect();
      if (!rb.height) return;
      if (barra.dataset.dmFija === "abajo") { if (rb.bottom >= abajo - 1 && rb.top < abajo) abajo = rb.top; }
      else if (rb.top <= arriba + 1 && rb.bottom > arriba) arriba = rb.bottom;
    });
    if (r.top < arriba) return r.top - arriba - AIRE_FOCO;
    if (r.bottom > abajo) return Math.min(r.bottom - abajo + AIRE_FOCO, r.top - arriba - AIRE_FOCO);
    return 0;
  }

  document.addEventListener("focus", (ev) => {
    const el = ev.target;
    if (focoConPuntero || !(el instanceof Element) || !document.querySelector("[data-dm-fija]")) return;
    if (el.closest("[data-dm-fija], dialog")) return;
    requestAnimationFrame(() => { // después del desplazamiento que ya hizo el navegador
      if (document.activeElement !== el) return;
      const delta = bajoLasBarras(el);
      if (delta) window.scrollBy(0, delta);
    });
  }, true);

  // Pestañas (.dm-pestanas). En pantalla angosta la barra se desplaza dentro del nav y al cargar quedaba al inicio,
  // con la actual fuera y sin indicio de que había más (hatch-crm 2026-10-27). Se mueve solo el scrollLeft del nav:
  // scrollIntoView movería también la página. Sin animación, así que no hay nada que apagar con reduced-motion.
  function marcarPestanas(nav) {
    const max = nav.scrollWidth - nav.clientWidth;
    const inicio = nav.scrollLeft > 1;
    const fin = nav.scrollLeft < max - 1;
    const lado = inicio && fin ? "ambos" : inicio ? "inicio" : fin ? "fin" : "";
    if (lado) nav.dataset.dmMas = lado;
    else delete nav.dataset.dmMas;
  }
  function centrarPestanaActual(nav) {
    const actual = nav.querySelector('[aria-current="page"]');
    if (!actual || nav.scrollWidth <= nav.clientWidth) return;
    const rn = nav.getBoundingClientRect();
    const ra = actual.getBoundingClientRect();
    const centro = ra.left - rn.left + nav.scrollLeft + ra.width / 2 - nav.clientWidth / 2;
    nav.scrollLeft = Math.max(0, Math.min(centro, nav.scrollWidth - nav.clientWidth));
  }
  const BARRAS = ".dm-pestanas, [data-dm-vistas]";
  const barrasDePestanas = () => document.querySelectorAll(BARRAS);
  const centrarBarras = () => barrasDePestanas().forEach((nav) => {
    centrarPestanaActual(nav);
    marcarPestanas(nav);
  });
  centrarBarras();
  // Al cargar la tipografía los rótulos cambian de ancho unos píxeles y la actual quedaba corrida de su sitio.
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(centrarBarras);
  document.addEventListener("scroll", (ev) => {
    const nav = ev.target;
    if (nav instanceof Element && nav.matches(BARRAS)) marcarPestanas(nav);
  }, { capture: true, passive: true });
  let esperaMedida = 0;
  window.addEventListener("resize", () => {
    cancelAnimationFrame(esperaMedida);
    esperaMedida = requestAnimationFrame(() => barrasDePestanas().forEach(marcarPestanas));
  });
  // Tabla compacta: el «·» entre metas lo pone ui.css con ~, que no sabe de renglones ni de celdas con solo espacios.
  // Se limpia todo, se mide todo y se marca la primera visible de cada fila. Quitarle el «·» a la que abre un renglón
  // puede subir una del siguiente; por eso, solo en las filas que envuelven, los renglones se marcan uno a uno, midiendo
  // después de cada marca.
  const visibles = (metas) => metas.filter((m) => !m.hasAttribute("data-dm-vacia") && m.getClientRects().length);
  function siguienteInicio(metas, desde) {
    let previa = null;
    for (const m of metas) {
      const r = m.getBoundingClientRect();
      if (previa && r.top >= previa.top + previa.height / 2 && metas.indexOf(m) > desde) return m;
      previa = r;
    }
    return null;
  }
  function marcarMetas(tabla) {
    const filas = [...tabla.querySelectorAll(":scope > tbody > tr")].map((tr) =>
      [...tr.children].filter((c) => c.matches('[data-movil="meta"]')));
    filas.forEach((metas) => metas.forEach((m) => {
      m.toggleAttribute("data-dm-vacia", !m.children.length && !m.textContent.trim());
      m.removeAttribute("data-dm-inicio");
      m.removeAttribute("data-dm-reserva");
    }));
    const vivas = filas.map(visibles).filter((metas) => metas.length);
    const envuelven = vivas.filter((metas) => siguienteInicio(metas, 0));
    vivas.forEach((metas) => metas[0].setAttribute("data-dm-inicio", ""));
    envuelven.forEach((metas) => {
      let ultima = 0;
      for (let m = siguienteInicio(metas, ultima); m; m = siguienteInicio(metas, ultima)) {
        const i = metas.indexOf(m);
        m.setAttribute("data-dm-inicio", "");
        // Sin el «·» cupo en el renglón de arriba: se devuelve abajo con el «·» invisible, que guarda su ancho.
        if (siguienteInicio(metas, i - 1) !== m) {
          m.removeAttribute("data-dm-inicio");
          m.setAttribute("data-dm-reserva", "");
        }
        ultima = i;
      }
    });
  }
  // Solo el ancho vuelve a medir, y en el cuadro siguiente: marcar cambia el alto y, dentro del callback, Chromium
  // avisaría «ResizeObserver loop».
  const anchos = new WeakMap();
  const vigiaTablas = "ResizeObserver" in window ? new ResizeObserver((entradas) => {
    const cambiadas = entradas.filter((e) => anchos.get(e.target) !== e.contentRect.width);
    cambiadas.forEach((e) => anchos.set(e.target, e.contentRect.width));
    if (cambiadas.length) requestAnimationFrame(() => cambiadas.forEach((e) => marcarMetas(e.target)));
  }) : null;
  function engancharTablas(raiz) {
    const propia = raiz.closest && raiz.closest(".dm-tabla[data-compacta]");
    (propia ? [propia] : [...raiz.querySelectorAll(".dm-tabla[data-compacta]")]).forEach((tabla) => {
      marcarMetas(tabla);
      if (vigiaTablas) vigiaTablas.observe(tabla);
    });
  }
  engancharTablas(document);
  if (document.fonts) document.fonts.ready.then(() => engancharTablas(document));
  document.addEventListener("htmx:load", (ev) => { if (ev.target instanceof Element) engancharTablas(ev.target); });

  // Un chip cortado con «…» (ui.css) lleva en title su texto completo. Se mide al cargar y al pasar el puntero, porque
  // el corte depende del ancho de ese momento; el title que puso la plantilla no se toca.
  const CHIPS = ".dm-chip, .dm-estado";
  function rotularChips(raiz) {
    const chips = raiz.matches && raiz.matches(CHIPS) ? [raiz] : [...raiz.querySelectorAll(CHIPS)];
    chips.forEach((chip) => {
      const propio = chip.hasAttribute("data-dm-rotulo");
      if (chip.title && !propio) return;
      if (chip.scrollWidth > chip.clientWidth) {
        chip.title = chip.textContent.replace(/\s+/g, " ").trim();
        chip.setAttribute("data-dm-rotulo", "");
      } else if (propio) {
        chip.removeAttribute("title");
        chip.removeAttribute("data-dm-rotulo");
      }
    });
  }
  rotularChips(document);
  document.addEventListener("htmx:load", (ev) => { if (ev.target instanceof Element) rotularChips(ev.target); });
  document.addEventListener("pointerover", (ev) => {
    const chip = ev.target.closest && ev.target.closest(CHIPS);
    if (chip) rotularChips(chip);
  });
  ui._.arrancar("ui/navegacion", document.documentElement);
})();
