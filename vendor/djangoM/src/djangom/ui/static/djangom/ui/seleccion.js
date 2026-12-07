/* djangoM ui — selección múltiple en las listas y estado de carga con esqueleto (seleccion.css).
   Va después de autocompletar.js (ver el comentario inicial de nucleo.js). La hoja (djangom/hoja/masivo.js) usa la
   misma selección con sus propios atributos: registra su tipo con djangomUi.seleccion.registrar.
   Origen: el cambio masivo de la hoja (Creativo pidió «edición masiva» a la semana de usar su CRM); la barra flotante
   y el esqueleto son de la maqueta «premium» de djangoM (2026-11-01).

   Selección, en cualquier tipo registrado:
   - clic en una casilla la marca; Mayús+clic (o Mayús+espacio) marca o desmarca el rango desde la última que se tocó;
     la casilla del encabezado marca todas las de la página (a medias, indeterminate, si van algunas); las casillas
     disabled ni se marcan con ella ni cuentan;
   - la fila de una casilla marcada lleva aria-selected="true";
   - Esc quita la selección (no mientras se escribe en un campo ni con un diálogo abierto).

   Convenciones (atributos data-*) de la lista genérica (_barra_seleccion.html, templatetag barra_seleccion):
   - table[data-dm-seleccion="<id>"]   la lista; <id> es el del <form> de la barra. Casillas: en el tbody,
                                       input[type=checkbox][name=ids][value=<pk>][form=<id>]; en el thead, una casilla
                                       sin name para «todas». Un clic en la celda .dm-seleccion-marca fuera de la casilla
                                       también la marca (y no abre la fila de un tr[data-href]).
   - [data-dm-barra-seleccion="<id>"]  la barra: visible (data-dm-estado="visible") con al menos una marcada; mientras
     data-dm-estado                    se ve, su caja lleva data-dm-fija="abajo" (el foco no queda debajo, navegacion.js).
     data-dm-fija                      Dentro: [data-dm-seleccion-conteo] («N seleccionadas»),
     data-dm-seleccion-conteo          [data-dm-seleccion-limpiar] (quitar la selección) y [data-dm-seleccion-anuncio]
     data-dm-seleccion-limpiar         (región viva que anuncia el conteo). Sin JS la barra es un form normal debajo de
     data-dm-seleccion-anuncio         la lista y la columna de casillas se envía igual.

   Esqueleto:
   - [data-dm-resultados["<id>"]]      contenedor de resultados: lleva aria-busy="true" y una capa .dm-esqueleto-capa
                                       mientras se envía un form de filtros por GET (.dm-filtros o con [data-autosubmit],
                                       por navegacion.js o a mano) o mientras htmx carga ese contenedor (o algo dentro).
                                       Con valor, solo lo ocupa el form con ese id. Al volver con «Atrás» se libera.

   API: window.djangomUi.seleccion = { registrar({raiz, marca, todas, alCambiar(raiz, n)}), limpiar(raiz),
   marcadas(raiz), ocupar(contenedor), liberar(contenedor) }.
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  if (!ui || !ui._) { console.error("djangom/ui/seleccion.js se carga después de nucleo.js"); return; }
  if (ui._.cargados.has("seleccion")) return;
  ui._.cargados.add("seleccion");

  const tipos = [];
  const ultimas = new WeakMap(); // raíz → última casilla tocada (para el rango con Mayús)
  let rangoConTeclado = null; // casilla con Mayús+espacio en curso: el clic que genera el navegador no trae shiftKey
  const plural = (n, una, varias) => (n === 1 ? una : varias);

  // Una casilla deshabilitada no se elige ni con «todas» ni con un rango, y no cuenta.
  const marcasDe = (raiz, tipo) => [...raiz.querySelectorAll(tipo.marca)].filter((m) => !m.disabled);
  const marcadas = (raiz) => {
    const tipo = tipos.find((t) => raiz.matches(t.raiz));
    return tipo ? marcasDe(raiz, tipo).filter((m) => m.checked) : [];
  };

  function refrescar(raiz, tipo) {
    const todas = marcasDe(raiz, tipo);
    const n = todas.filter((m) => m.checked).length;
    todas.forEach((m) => {
      const fila = m.closest("tr");
      if (fila) fila.setAttribute("aria-selected", String(m.checked));
    });
    const cabeza = tipo.todas && raiz.querySelector(tipo.todas);
    if (cabeza) {
      cabeza.checked = n > 0 && n === todas.length;
      cabeza.indeterminate = n > 0 && n < todas.length;
    }
    if (tipo.alCambiar) tipo.alCambiar(raiz, n);
  }

  function limpiar(raiz) {
    const tipo = tipos.find((t) => raiz.matches(t.raiz));
    if (!tipo) return;
    marcasDe(raiz, tipo).forEach((m) => { m.checked = false; });
    // La última tocada se olvida después de pintar: pintarBarra la usa para devolverle el foco.
    refrescar(raiz, tipo);
    ultimas.delete(raiz);
  }

  function iniciarEn(contenedor) {
    tipos.forEach((tipo) => {
      const raices = [...contenedor.querySelectorAll(tipo.raiz)];
      if (contenedor instanceof Element && contenedor.matches(tipo.raiz)) raices.push(contenedor);
      raices.forEach((raiz) => refrescar(raiz, tipo));
    });
  }

  function registrar(tipo) {
    tipos.push(tipo);
    document.querySelectorAll(tipo.raiz).forEach((raiz) => refrescar(raiz, tipo));
  }

  document.addEventListener("click", (ev) => {
    const objetivo = ev.target;
    if (!objetivo.closest) return;
    for (const tipo of tipos) {
      const raiz = objetivo.closest(tipo.raiz);
      if (!raiz) continue;
      const marca = objetivo.closest(tipo.marca);
      if (marca && raiz.contains(marca)) {
        const ultima = ultimas.get(raiz);
        const rango = ev.shiftKey || rangoConTeclado === marca;
        if (rango && ultima && ultima !== marca && ultima.isConnected) {
          const lista = marcasDe(raiz, tipo);
          const [a, b] = [lista.indexOf(ultima), lista.indexOf(marca)].sort((x, y) => x - y);
          if (a >= 0) lista.slice(a, b + 1).forEach((m) => { m.checked = marca.checked; });
        }
        ultimas.set(raiz, marca);
        refrescar(raiz, tipo);
        return;
      }
      const todas = tipo.todas && objetivo.closest(tipo.todas);
      if (todas && raiz.contains(todas)) {
        marcasDe(raiz, tipo).forEach((m) => { m.checked = todas.checked; });
        refrescar(raiz, tipo);
        return;
      }
    }
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key === " " && ev.shiftKey && ev.target.matches && ev.target.matches("input[type=checkbox]")) {
      rangoConTeclado = ev.target;
    }
  });
  document.addEventListener("keyup", (ev) => {
    if (ev.key === " ") setTimeout(() => { rangoConTeclado = null; }, 0);
  });

  // Esc quita la selección; no mientras se escribe ni con un diálogo abierto (los editores de la hoja usan Esc).
  const ESCRIBE = "textarea, select, [contenteditable], input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit])";
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape" || ev.defaultPrevented || ev.isComposing) return;
    if (ev.target.closest && ev.target.closest(ESCRIBE)) return;
    if (document.querySelector("dialog[open]")) return;
    let limpio = false;
    tipos.forEach((tipo) => document.querySelectorAll(tipo.raiz).forEach((raiz) => {
      if (marcasDe(raiz, tipo).some((m) => m.checked)) { limpiar(raiz); limpio = true; }
    }));
    if (limpio) ev.preventDefault();
  });

  // Lista genérica y su barra.
  const barraDe = (id) => document.querySelector(`[data-dm-barra-seleccion="${CSS.escape(id)}"]`);
  const listasDe = (id) => document.querySelectorAll(`table[data-dm-seleccion="${CSS.escape(id)}"]`);

  function pintarBarra(barra) {
    const form = document.getElementById(barra.dataset.dmBarraSeleccion);
    if (!form) return;
    const n = [...form.elements].filter((c) => c.name === "ids" && c.checked && !c.disabled).length;
    const caja = barra.querySelector("form") || barra.firstElementChild;
    const antes = barra.dataset.dmEstado === "visible";
    const texto = `${n} ${plural(n, "seleccionada", "seleccionadas")}`;
    const conteo = barra.querySelector("[data-dm-seleccion-conteo]");
    if (conteo) {
      // Dos textos: el largo y «N elegidas» para el teléfono (seleccion.css elige cuál se ve); el lector oye el largo.
      const largo = document.createElement("span");
      largo.className = "dm-barra-seleccion-largo";
      largo.textContent = texto;
      const corto = document.createElement("span");
      corto.className = "dm-barra-seleccion-corto";
      corto.setAttribute("aria-hidden", "true");
      corto.textContent = `${n} ${plural(n, "elegida", "elegidas")}`;
      conteo.replaceChildren(largo, corto);
    }
    barra.dataset.dmEstado = n ? "visible" : "oculta";
    if (n) caja.setAttribute("data-dm-fija", "abajo");
    else caja.removeAttribute("data-dm-fija");
    const anuncio = barra.querySelector("[data-dm-seleccion-anuncio]");
    if (anuncio && (n || antes)) anuncio.textContent = n ? texto : "Sin selección";
    // Lo enfocado dentro de la barra que se va: el foco vuelve a la lista, no al <body>.
    if (!n && antes && barra.contains(document.activeElement)) {
      const lista = listasDe(barra.dataset.dmBarraSeleccion)[0];
      const destino = lista && (ultimas.get(lista) || lista.querySelector("input[type=checkbox]"));
      if (destino && destino.isConnected) destino.focus();
    }
  }

  document.addEventListener("click", (ev) => {
    const boton = ev.target.closest && ev.target.closest("[data-dm-seleccion-limpiar]");
    if (!boton) return;
    const barra = boton.closest("[data-dm-barra-seleccion]");
    if (barra) listasDe(barra.dataset.dmBarraSeleccion).forEach(limpiar);
  });

  // Celda de la casilla: el clic fuera de la casilla la marca. En captura, antes que la fila enlace de navegacion.js.
  document.addEventListener("click", (ev) => {
    const celda = ev.target.closest && ev.target.closest("table[data-dm-seleccion] .dm-seleccion-marca");
    if (!celda || ev.target.closest("input, a, button, label")) return;
    const casilla = celda.querySelector("input[type=checkbox]");
    if (!casilla) return;
    ev.preventDefault();
    casilla.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, shiftKey: ev.shiftKey }));
    casilla.focus();
  }, true);

  registrar({
    raiz: "table[data-dm-seleccion]",
    marca: "tbody input[type=checkbox][name=ids]",
    todas: "thead input[type=checkbox]",
    alCambiar(raiz) {
      const barra = barraDe(raiz.dataset.dmSeleccion);
      if (barra) pintarBarra(barra);
    },
  });

  // Esqueleto: [data-dm-resultados] ocupado mientras llegan resultados.
  const FILAS_MAX = 12;
  function ocupar(contenedor) {
    if (contenedor.getAttribute("aria-busy") === "true") return;
    contenedor.setAttribute("aria-busy", "true");
    const capa = document.createElement("div");
    capa.className = "dm-esqueleto-capa";
    capa.setAttribute("aria-hidden", "true");
    const filas = Math.max(3, Math.min(FILAS_MAX, Math.floor(contenedor.clientHeight / 44)));
    for (let i = 0; i < filas; i++) {
      const fila = document.createElement("div");
      fila.className = "dm-esqueleto-fila";
      for (let j = 0; j < 3; j++) {
        const bloque = document.createElement("span");
        bloque.className = "dm-esqueleto";
        fila.append(bloque);
      }
      capa.append(fila);
    }
    contenedor.append(capa);
  }
  function liberar(contenedor) {
    contenedor.removeAttribute("aria-busy");
    contenedor.querySelectorAll(":scope > .dm-esqueleto-capa").forEach((c) => c.remove());
  }

  // En window y sin captura: corre después de htmx (que cancela el envío y avisa con sus eventos) y de data-confirmar.
  window.addEventListener("submit", (ev) => {
    const form = ev.target;
    if (ev.defaultPrevented || !(form instanceof HTMLFormElement) || form.method !== "get") return;
    if (!form.matches(".dm-filtros") && !form.querySelector("[data-autosubmit]")) return;
    document.querySelectorAll("[data-dm-resultados]").forEach((c) => {
      const de = c.dataset.dmResultados;
      if (!de || de === form.id) ocupar(c);
    });
  });

  const resultadosDe = (destino) => {
    if (!(destino instanceof Element)) return [];
    const fuera = destino.closest("[data-dm-resultados]");
    return fuera ? [fuera] : [...destino.querySelectorAll("[data-dm-resultados]")];
  };
  const ocupadosPor = new WeakMap(); // elemento de htmx → contenedores que ocupó su petición
  document.addEventListener("htmx:beforeRequest", (ev) => {
    const lista = resultadosDe(ev.detail.target);
    lista.forEach(ocupar);
    if (ev.detail.elt) ocupadosPor.set(ev.detail.elt, lista);
  });
  document.addEventListener("htmx:afterRequest", (ev) => {
    (ocupadosPor.get(ev.detail.elt) || []).forEach(liberar);
    resultadosDe(ev.detail.target).forEach(liberar);
  });

  function iniciar() {
    iniciarEn(document);
    document.querySelectorAll("[data-dm-barra-seleccion]").forEach(pintarBarra);
  }
  window.addEventListener("pageshow", (ev) => {
    if (ev.persisted) document.querySelectorAll('[data-dm-resultados][aria-busy="true"]').forEach(liberar);
    iniciar();
  });
  document.addEventListener("htmx:load", (ev) => {
    if (!(ev.target instanceof Element)) return;
    iniciarEn(ev.target);
    ev.target.querySelectorAll("[data-dm-barra-seleccion]").forEach(pintarBarra);
  });

  ui.seleccion = { registrar, limpiar, marcadas, ocupar, liberar };
  ui._.arrancar("ui/seleccion", document.documentElement);
})();
