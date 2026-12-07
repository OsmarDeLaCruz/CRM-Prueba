/* djangoM ui — autocompletar: un campo de texto que busca en un endpoint JSON y guarda el id elegido en su hidden.
   Va después de navegacion.js (ver el comentario inicial de nucleo.js). Sin dependencias. Reemplaza a un <select> que
   con cientos de contactos o productos ya no se podía recorrer. El widget de Django que lo pinta es
   djangom.ui.widgets.Autocompletar (plantilla djangom/ui/autocompletar.html).

   Convenciones (atributos data-*):
   - input[data-dm-autocompletar="/url/"]   el campo de texto, con role="combobox" y aria-controls hacia su
                                 role="listbox". Al teclear busca con ?q= (pausa de 250 ms) y espera
                                 {"resultados": [{id, nombre, detalle?}], "mas": bool}: el JSON de los endpoints
                                 «buscar/» (djangom_contactos:buscar, djangom_catalogo:buscar). Flechas recorren las
                                 opciones (aria-activedescendant: el foco no deja el campo), Enter elige, Escape cierra
                                 la lista sin cerrar el diálogo que lo contiene, Tab sale sin elegir; Alt+↓ abre la
                                 lista (también con el campo vacío: el endpoint decide qué ofrece sin texto) y Alt+↑ la
                                 cierra. Elegir escribe el
                                 nombre en el campo, el id en el hidden y dispara change en el hidden. Escribir de nuevo
                                 borra el id: lo que queda escrito sin elegir no se toma por elegido.
     data-dm-autocompletar-valor="id"  el id del <input type="hidden"> que viaja con el form.
     data-dm-autocompletar-crear="/url/"  opcional (Creativo, combobox.js): sin coincidencia exacta (sin acentos ni
                                 mayúsculas) la lista termina con la opción «Agregar «texto»». Elegirla hace POST con
                                 nombre=<texto> a esa URL, que da de alta y responde {id, nombre, detalle?} (o
                                 {"error": "…"} con un 4xx): queda elegido como cualquier otro. El error se ve en la
                                 lista. Sin el atributo no hay alta. La URL pasa por permisos como cualquier escritura.
   - [data-dm-inicial]           en el hidden: su valor inicial. form.reset() no devuelve un hidden a su valor (para
                                 el navegador, el valor es el atributo), así que se restaura desde aquí.
   - [data-dm-autocompletar-estado]  región viva junto al campo: «N resultados» o «Sin resultados».
   Una búsqueda que tarda más de 300 ms marca el listbox con aria-busy="true", atenúa la lista anterior y, si estaba
   cerrada, muestra «Buscando…»; una más rápida no cambia nada.
   Si la búsqueda falla (sin red, error del servidor), la lista muestra el mensaje con data-tono="error" y la región
   viva lo anuncia.
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  if (!ui || !ui._) { console.error("djangom/ui/autocompletar.js se carga después de nucleo.js"); return; }
  if (ui._.cargados.has("autocompletar")) return;
  ui._.cargados.add("autocompletar");
  const { enviarJSON, propia, nuevoId } = ui._;

  const PAUSA_MS = 250;
  const ESPERA_MS = 300; // una respuesta más rápida no marca «buscando»: evita el parpadeo con un servidor ágil
  const estados = new WeakMap(); // input → { temporizador, consulta, resultados, activo, nuevo, creando, elecciones }

  function estadoDe(input) {
    let e = estados.get(input);
    if (!e) {
      e = { temporizador: 0, espera: 0, consulta: 0, resultados: [], activo: -1, nuevo: "", creando: false, elecciones: 0 };
      estados.set(input, e);
    }
    return e;
  }
  const limpio = (t) => (t || "").trim().split(/\s+/).filter(Boolean).join(" ");
  const normalizar = (t) => limpio(t).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  const listaDe = (input) => document.getElementById(input.getAttribute("aria-controls") || "");
  const ocultoDe = (input) => document.getElementById(input.dataset.dmAutocompletarValor || "");
  const regionDe = (input) => {
    const caja = input.closest(".dm-autocompletar");
    return caja ? caja.querySelector("[data-dm-autocompletar-estado]") : null;
  };

  function anunciar(input, texto) {
    const region = regionDe(input);
    if (region) region.textContent = texto;
  }

  // Pasados ESPERA_MS sin respuesta, la lista se marca aria-busy (la anterior se atenúa, ver app.css) y, si estaba
  // cerrada, abre con «Buscando…». pintar, pintarError y cerrar lo quitan.
  function ocupar(input) {
    const lista = listaDe(input);
    if (!lista) return;
    lista.setAttribute("aria-busy", "true");
    if (lista.hidden) {
      const aviso = document.createElement("li");
      aviso.className = "dm-autocompletar-vacio";
      aviso.textContent = "Buscando…";
      lista.replaceChildren(aviso);
      lista.hidden = false;
      input.setAttribute("aria-expanded", "true");
    }
    anunciar(input, "Buscando…");
  }
  function desocupar(input) {
    const e = estadoDe(input);
    clearTimeout(e.espera);
    const lista = listaDe(input);
    if (lista) lista.removeAttribute("aria-busy");
  }

  function cerrar(input) {
    desocupar(input);
    const lista = listaDe(input);
    if (lista) { lista.hidden = true; lista.replaceChildren(); }
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    estadoDe(input).activo = -1;
  }

  function marcar(input, indice) {
    const e = estadoDe(input);
    const lista = listaDe(input);
    const opciones = lista ? [...lista.querySelectorAll("[role=option]")] : [];
    if (!opciones.length) return;
    e.activo = (indice + opciones.length) % opciones.length;
    opciones.forEach((o, i) => o.setAttribute("aria-selected", String(i === e.activo)));
    const actual = opciones[e.activo];
    input.setAttribute("aria-activedescendant", actual.id);
    actual.scrollIntoView({ block: "nearest" });
  }

  function pintar(input, datos, q) {
    const e = estadoDe(input);
    const lista = listaDe(input);
    if (!lista) return;
    desocupar(input);
    e.resultados = (datos && datos.resultados) || [];
    e.activo = -1;
    // «Agregar» solo sin coincidencia exacta entre lo que llegó: con «mas», el endpoint de alta evita el duplicado.
    const buscado = normalizar(q);
    e.nuevo = input.dataset.dmAutocompletarCrear && buscado
      && !e.resultados.some((r) => normalizar(r.nombre || String(r.id)) === buscado) ? limpio(q) : "";
    lista.replaceChildren();
    e.resultados.forEach((r, i) => {
      const li = document.createElement("li");
      li.id = `${lista.id}-${nuevoId()}`;
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", "false");
      li.className = "dm-autocompletar-opcion";
      li.dataset.dmIndice = String(i);
      const nombre = document.createElement("span");
      nombre.textContent = r.nombre || String(r.id);
      li.append(nombre);
      if (r.detalle) {
        const detalle = document.createElement("span");
        detalle.className = "dm-autocompletar-detalle";
        detalle.textContent = r.detalle;
        li.append(detalle);
      }
      lista.append(li);
    });
    if (e.nuevo) {
      const li = document.createElement("li");
      li.id = `${lista.id}-${nuevoId()}`;
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", "false");
      li.className = "dm-autocompletar-opcion dm-autocompletar-crear";
      li.dataset.dmIndice = String(e.resultados.length);
      li.textContent = `Agregar «${e.nuevo}»`;
      lista.append(li);
    }
    if (!e.resultados.length && !e.nuevo) {
      const vacio = document.createElement("li");
      vacio.className = "dm-autocompletar-vacio";
      vacio.textContent = "Sin resultados.";
      lista.append(vacio);
    } else if (datos.mas) {
      const mas = document.createElement("li");
      mas.className = "dm-autocompletar-vacio";
      mas.textContent = "Hay más: escribe algo más preciso.";
      lista.append(mas);
    }
    lista.hidden = false;
    input.setAttribute("aria-expanded", "true");
    const n = e.resultados.length;
    const cuenta = n ? `${n}${datos.mas ? " o más" : ""} resultado${n === 1 ? "" : "s"}.` : "Sin resultados.";
    anunciar(input, e.nuevo ? `${cuenta} Puedes agregar «${e.nuevo}».` : cuenta);
  }

  // El error se ve en la lista y no solo en la región viva: antes la lista se cerraba y quien ve la pantalla no sabía
  // por qué no salía nada (catálogo, 2026-11-17).
  function pintarError(input, texto) {
    const e = estadoDe(input);
    const lista = listaDe(input);
    if (!lista) return;
    desocupar(input);
    e.resultados = [];
    e.nuevo = "";
    e.activo = -1;
    const aviso = document.createElement("li");
    aviso.className = "dm-autocompletar-vacio";
    aviso.dataset.tono = "error";
    aviso.textContent = texto;
    lista.replaceChildren(aviso);
    lista.hidden = false;
    input.setAttribute("aria-expanded", "true");
    input.removeAttribute("aria-activedescendant");
    anunciar(input, texto);
  }

  // Solo pinta la respuesta de la última consulta: una lenta que llega tarde no tapa a la de lo escrito después.
  async function buscar(input, aunVacio) {
    const e = estadoDe(input);
    const q = input.value.trim();
    const numero = ++e.consulta;
    if (!q && !aunVacio) { cerrar(input); return; }
    const url = propia(input.dataset.dmAutocompletar);
    if (!url) return;
    url.searchParams.set("q", q);
    clearTimeout(e.espera);
    e.espera = setTimeout(() => ocupar(input), ESPERA_MS);
    let datos;
    try {
      datos = await enviarJSON(url.href, { metodo: "GET" });
    } catch (err) {
      if (numero !== e.consulta) return;
      if (document.activeElement === input) pintarError(input, err.message || "No se pudo buscar.");
      else cerrar(input);
      return;
    }
    if (numero === e.consulta && document.activeElement === input) pintar(input, datos, q);
  }

  function elegir(input, indice) {
    const e = estadoDe(input);
    if (e.nuevo && indice === e.resultados.length) { crear(input); return; }
    const r = e.resultados[indice];
    if (r) fijar(input, r);
  }

  function fijar(input, r) {
    // Una búsqueda pendiente o en vuelo reabriría la lista encima de lo elegido.
    const e = estadoDe(input);
    clearTimeout(e.temporizador);
    ++e.consulta;
    ++e.elecciones;
    input.value = r.nombre || String(r.id);
    const oculto = ocultoDe(input);
    if (oculto) {
      oculto.value = String(r.id);
      oculto.dispatchEvent(new Event("change", { bubbles: true }));
    }
    input.dispatchEvent(new Event("change", { bubbles: true })); // quita su marca de error (formularios.js)
    cerrar(input);
    anunciar(input, `Elegido: ${input.value}.`);
  }

  /* Alta al vuelo: la opción dice «Agregando…» y no acepta un segundo Enter mientras va el POST. Lo creado queda elegido
     aunque se haya escrito algo mientras tanto: el registro ya existe y fue lo que se pidió. */
  async function crear(input) {
    const e = estadoDe(input);
    const url = propia(input.dataset.dmAutocompletarCrear);
    if (e.creando || !e.nuevo || !url) return;
    const texto = e.nuevo;
    const eleccion = e.elecciones;
    e.creando = true;
    // Enter sobre «Agregar» dentro de la pausa de lo escrito: al vencer, la búsqueda reabría la lista encima de lo creado.
    clearTimeout(e.temporizador);
    ++e.consulta;
    const lista = listaDe(input);
    const opcion = lista && lista.querySelector(".dm-autocompletar-crear");
    if (opcion) { opcion.textContent = `Agregando «${texto}»…`; opcion.setAttribute("aria-disabled", "true"); }
    anunciar(input, `Agregando «${texto}»…`);
    const datos = new FormData();
    datos.set("nombre", texto);
    let aviso = "";
    try {
      const r = await enviarJSON(url.href, { metodo: "POST", datos });
      // Un 200 sin id no dejó nada que elegir: es un error, no un éxito mudo.
      const conId = r && r.id !== undefined && r.id !== null && r.id !== "";
      // Lo creado no pisa lo que la persona eligió mientras iba el POST; si solo escribió, sí queda lo creado.
      if (conId && e.elecciones !== eleccion) anunciar(input, `«${texto}» se agregó; se queda lo que elegiste.`);
      else if (conId) fijar(input, r);
      else aviso = `No se pudo agregar «${texto}».`;
    } catch (err) {
      aviso = err.message || `No se pudo agregar «${texto}».`;
    } finally {
      e.creando = false;
    }
    if (aviso) {
      ++e.consulta; // una búsqueda que llegue después no tapa el error
      if (document.activeElement === input) pintarError(input, aviso);
      else anunciar(input, aviso);
    }
    // Si nadie repintó la lista (el error con el foco fuera), la opción no se queda en «Agregando…» para siempre.
    if (opcion && opcion.isConnected && opcion.getAttribute("aria-disabled") === "true") {
      opcion.textContent = `Agregar «${texto}»`;
      opcion.removeAttribute("aria-disabled");
    }
  }

  const esCampo = (el) => el instanceof HTMLInputElement && el.hasAttribute("data-dm-autocompletar");

  document.addEventListener("input", (ev) => {
    const input = ev.target;
    if (!esCampo(input)) return;
    const oculto = ocultoDe(input);
    if (oculto && oculto.value) {
      oculto.value = "";
      oculto.dispatchEvent(new Event("change", { bubbles: true }));
    }
    const e = estadoDe(input);
    clearTimeout(e.temporizador);
    e.temporizador = setTimeout(() => buscar(input), PAUSA_MS);
  });

  document.addEventListener("keydown", (ev) => {
    const input = ev.target;
    if (!esCampo(input)) return;
    const abierta = input.getAttribute("aria-expanded") === "true";
    const e = estadoDe(input);
    // Abierta sin opciones (un error, «Sin resultados»): ↓ y Alt+↓ vuelven a buscar, para reintentar sin pasar por Esc.
    const lista = listaDe(input);
    const sinOpciones = abierta && !(lista && (lista.querySelector("[role=option]") || lista.getAttribute("aria-busy") === "true"));
    if (ev.altKey && (ev.key === "ArrowDown" || ev.key === "ArrowUp")) {
      ev.preventDefault(); // Alt+↓ abre sin mover la opción activa; Alt+↑ cierra (patrón combobox de ARIA)
      if (ev.key === "ArrowUp") { if (abierta) cerrar(input); } else if (!abierta || (sinOpciones && !ev.repeat)) buscar(input, true);
    } else if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      if (!abierta) { buscar(input); return; }
      if (sinOpciones) { if (ev.key === "ArrowDown" && !ev.repeat) buscar(input); return; } // mantenida: un GET, no uno por repetición
      marcar(input, e.activo + (ev.key === "ArrowDown" ? 1 : -1) + (e.activo < 0 && ev.key === "ArrowUp" ? 1 : 0));
    } else if (ev.key === "Enter" && abierta) {
      ev.preventDefault(); // Enter elige; no envía el form
      if (e.activo >= 0) elegir(input, e.activo);
    } else if (ev.key === "Escape" && abierta) {
      ev.preventDefault(); // cierra la lista, no el <dialog>
      ev.stopPropagation();
      cerrar(input);
    }
  });

  // mousedown y no click: el clic en la opción no le quita el foco al campo (blur cerraría la lista antes).
  document.addEventListener("mousedown", (ev) => {
    const opcion = ev.target.closest && ev.target.closest(".dm-autocompletar-opcion");
    if (!opcion) return;
    const lista = opcion.closest("[role=listbox]");
    const input = lista && document.querySelector(`[aria-controls="${CSS.escape(lista.id)}"]`);
    if (!input) return;
    ev.preventDefault();
    if (opcion.getAttribute("aria-disabled") !== "true") elegir(input, Number(opcion.dataset.dmIndice));
  });

  document.addEventListener("focusout", (ev) => {
    if (esCampo(ev.target)) cerrar(ev.target);
  });

  /* form.reset() no devuelve el hidden: se restaura desde data-dm-inicial, como queda el campo de texto. En el acto y
     no después: el evento llega antes del reinicio, que deja al hidden con lo escrito aquí, y quien reinicia (abrir un
     diálogo con data-dm-llenar) puede escribir su propio valor justo después. */
  document.addEventListener("reset", (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement)) return;
    form.querySelectorAll("input[data-dm-autocompletar]").forEach((input) => {
      cerrar(input);
      const oculto = ocultoDe(input);
      if (oculto) oculto.value = oculto.dataset.dmInicial || "";
    });
  }, true);
  ui._.arrancar("ui/autocompletar", document.documentElement);
})();
