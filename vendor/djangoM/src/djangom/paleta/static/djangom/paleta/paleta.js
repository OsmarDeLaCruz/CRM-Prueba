/* djangom.paleta: paleta de comandos (⌘K / Ctrl+K o «/»), búsqueda global y atajos de teclado.

   La pinta {% paleta %} (templatetags/djangom_paleta.py). No depende de djangom/ui; si está, convive con él.

   Atributos que lee, en la página:
   - data-dm-comando="Texto"   botón o enlace que la página ya muestra (porque el rol lo permite): sale en «En esta
                               página» y ↵ le hace .click(). Sin texto, usa el del elemento. Se salta si está
                               deshabilitado (disabled, aria-disabled="true"), dentro de [inert] o de un <dialog> cerrado.
   - data-dm-ir="Texto"        enlace del riel (dentro de .dm-riel o de [data-dm-riel]): sale en «Ir a». Sin texto, usa
                               el del elemento. Fuera del riel no cuenta: djangom.tablero usa data-dm-ir para otra cosa.
   - data-dm-atajo="c"         en un enlace del riel o en un data-dm-comando: «g» y luego «c» le hace clic. Se ve en la
                               paleta y en «?». Fuera de esos dos no cuenta, por la misma razón.
   - data-dm-paleta-contexto="En AFC-0001262"   etiqueta junto al campo: dónde está la persona.
   - data-dm-paleta-abrir      botón que abre la paleta ({% paleta_disparador %}); data-dm-paleta-mod, su tecla ⌘/Ctrl.

   En lo que pinta {% paleta %}:
   - data-dm-paleta            el <dialog>; data-url-buscar (vacía: sin servidor), data-minimo (caracteres), data-mac.
   - data-dm-paleta-campo, data-dm-paleta-lista, data-dm-paleta-vacio, data-dm-paleta-anuncio, data-dm-paleta-etiqueta.
   - data-dm-paleta-ayuda      el <dialog> de «?»; data-dm-paleta-ayuda-lista su cuerpo; data-dm-paleta-cerrar su X.
   - data-dm-paleta-iconos     <template> con los <svg data-icono="nombre"> que pueden pedir las fuentes del servidor.

   data-dm-fijo en los dos <dialog>: el clic en el fondo lo maneja este archivo (cierra en seco), no dialogos.js.

   Teclas: ⌘K / Ctrl+K abre y cierra (también con el foco en un campo); «/» abre, «?» muestra los atajos y «g» + letra
   navega, salvo con el foco en un campo de texto o con otro diálogo modal abierto. En la paleta: ↑ ↓ mueven, ↵ ejecuta
   (⌘↵ / Ctrl↵ abre un enlace en otra pestaña), «?» con el campo vacío pasa a la ayuda, Esc cierra y devuelve el foco a donde estaba.

   Servidor: GET data-url-buscar?q= con debounce de 120 ms; la consulta anterior se aborta. Responde
   {"grupos": [{"clave", "titulo", "icono", "resultados": [{"titulo", "url", "detalle", "icono"}]}]}.

   Publica window.djangomPaleta = { abrir, cerrar, ayuda } para abrirla desde el código del proyecto.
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
  if (window.djangomPaleta) return;

  const ESPERA_SERVIDOR = 120;
  const ESPERA_G = 1200;
  const MAX_PAGINA = 6;
  const MAX_IR = 40;

  const mac = /Mac|iPhone|iPad/i.test((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || "");
  const MOD = mac ? "⌘" : "Ctrl";

  const IR = ".dm-riel [data-dm-ir], [data-dm-riel] [data-dm-ir]";
  const ATAJO = ".dm-riel [data-dm-ir][data-dm-atajo], [data-dm-riel] [data-dm-ir][data-dm-atajo], [data-dm-comando][data-dm-atajo]";
  const paleta = () => document.querySelector("dialog[data-dm-paleta]");
  const ayudaDlg = () => document.querySelector("dialog[data-dm-paleta-ayuda]");
  const pieza = (d, nombre) => d.querySelector(`[data-dm-paleta-${nombre}]`);

  const estado = {
    items: [],
    activo: -1,
    servidor: [],
    servidorQ: "",
    pendiente: false,
    controlador: null,
    temporizador: 0,
    cache: new Map(),
    esperandoG: false,
    temporizadorG: 0,
  };

  // Texto sin acentos ni mayúsculas, con el índice del carácter original de cada carácter normalizado (para resaltar
  // sobre el texto que se ve).
  function plano(texto) {
    let t = "";
    const mapa = [];
    let i = 0;
    for (const ch of texto) {
      const n = ch.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
      for (const c of n) { t += c; mapa.push(i); }
      i += ch.length;
    }
    return { t, mapa };
  }

  const normalConsulta = (q) => plano(q).t.replace(/\s+/g, " ").trim();

  // Difuso: la frase entera (mejor si empieza palabra y cuanto antes), luego todas las palabras en cualquier orden,
  // luego las letras en orden con huecos acotados. Devuelve puntos y los índices originales a resaltar, o null.
  function coincidir(q, texto) {
    const p = plano(texto);
    const t = p.t;
    let idx = new Set();
    const marcar = (desde, largo) => { for (let k = desde; k < desde + largo; k++) idx.add(p.mapa[k]); };
    const pos = t.indexOf(q);
    if (pos >= 0) {
      marcar(pos, q.length);
      const inicioPalabra = pos === 0 || !/[a-z0-9]/.test(t[pos - 1]);
      return { puntos: 1000 - pos + (inicioPalabra ? 200 : 0), idx };
    }
    const palabras = q.split(" ").filter(Boolean);
    if (palabras.length > 1) {
      const posiciones = palabras.map((w) => t.indexOf(w));
      if (posiciones.every((x) => x >= 0)) {
        palabras.forEach((w, n) => marcar(posiciones[n], w.length));
        return { puntos: 600 - Math.min(...posiciones), idx };
      }
    }
    // Una letra suelta a media palabra es ruido («prórr» no debe encontrar «por correo»): cada tramo de letras
    // seguidas empieza palabra o lleva al menos dos letras.
    const s = q.replace(/ /g, "");
    const empiezaPalabra = (i) => i === 0 || !/[a-z0-9]/.test(t[i - 1]);
    let j = 0, inicio = -1, ultimo = -1, huecos = 0, tramo = 0, tramoInicio = -1;
    const tramoValido = () => tramo === 0 || tramo > 1 || empiezaPalabra(tramoInicio);
    idx = new Set();
    for (let i = 0; i < t.length && j < s.length; i++) {
      if (t[i] !== s[j]) continue;
      if (inicio < 0) inicio = i;
      if (ultimo >= 0) huecos += i - ultimo - 1;
      if (ultimo >= 0 && i === ultimo + 1) tramo++;
      else {
        if (!tramoValido()) return null;
        tramo = 1;
        tramoInicio = i;
      }
      ultimo = i;
      idx.add(p.mapa[i]);
      j++;
    }
    if (j < s.length || !tramoValido() || huecos > s.length * 3) return null;
    return { puntos: 300 - huecos - inicio, idx };
  }

  function resaltar(el, texto, idx) {
    el.textContent = "";
    if (!idx || !idx.size) { el.textContent = texto; return; }
    let buf = "", dentro = false, i = 0;
    const vaciar = () => {
      if (!buf) return;
      if (dentro) { const m = document.createElement("mark"); m.textContent = buf; el.append(m); }
      else el.append(buf);
      buf = "";
    };
    for (const ch of texto) {
      const marca = idx.has(i);
      if (marca !== dentro) { vaciar(); dentro = marca; }
      buf += ch;
      i += ch.length;
    }
    vaciar();
  }

  function icono(nombre) {
    const t = document.querySelector("template[data-dm-paleta-iconos]");
    const svg = t && nombre ? t.content.querySelector(`svg[data-icono="${CSS.escape(nombre)}"]`) : null;
    return svg ? svg.cloneNode(true) : null;
  }

  function iconoDe(el, respaldo) {
    const propio = el.querySelector("svg");
    if (!propio) return icono(respaldo);
    const copia = propio.cloneNode(true);
    copia.querySelectorAll("[id]").forEach((n) => n.removeAttribute("id"));
    copia.removeAttribute("id");
    copia.setAttribute("class", "dm-paleta-ico");
    copia.setAttribute("aria-hidden", "true");
    copia.setAttribute("focusable", "false");
    return copia;
  }

  const limpio = (texto) => (texto || "").replace(/\s+/g, " ").trim();

  function deshabilitado(el) {
    return el.disabled || el.getAttribute("aria-disabled") === "true";
  }

  // Lo de la página se lee al abrir: la paleta ofrece lo que la página muestra en ese momento.
  function comandos() {
    const vistos = new Set();
    const lista = [];
    for (const el of document.querySelectorAll("[data-dm-comando]")) {
      if (el.closest("[data-dm-paleta], [data-dm-paleta-ayuda], [inert], dialog:not([open])") || deshabilitado(el)) continue;
      const titulo = limpio(el.dataset.dmComando || el.textContent);
      if (!titulo || vistos.has(titulo)) continue;
      vistos.add(titulo);
      lista.push({ tipo: "comando", titulo, atajo: el.dataset.dmAtajo || "", el, icono: () => iconoDe(el, "chevron-right") });
    }
    return lista;
  }

  function destinos() {
    const vistos = new Set();
    const lista = [];
    for (const el of document.querySelectorAll(IR)) {
      if (el.closest("[data-dm-paleta], [data-dm-paleta-ayuda]")) continue;
      const titulo = limpio(el.dataset.dmIr || el.textContent);
      const clave = titulo + "\n" + (el.getAttribute("href") || "");
      if (!titulo || vistos.has(clave)) continue;
      vistos.add(clave);
      lista.push({ tipo: "ir", titulo, atajo: el.dataset.dmAtajo || "", el, icono: () => iconoDe(el, "arrow-right") });
    }
    return lista;
  }

  function porAtajo(letra) {
    for (const el of document.querySelectorAll(ATAJO)) {
      if ((el.dataset.dmAtajo || "").toLowerCase() !== letra) continue;
      // Igual que «En esta página»: un botón de un <dialog> cerrado no se dispara saltándose su confirmación.
      if (el.closest("[data-dm-paleta], [data-dm-paleta-ayuda], [inert], dialog:not([open])") || deshabilitado(el)) continue;
      return el;
    }
    return null;
  }

  let locales = { comandos: [], destinos: [] };
  // A dónde vuelve el foco al cerrar cada diálogo (la paleta y la ayuda se pueden abrir una desde la otra).
  const previos = new WeakMap();

  function filtrar(lista, q, max) {
    if (!q) return lista.slice(0, max).map((it) => ({ ...it, idx: null }));
    return lista
      .map((it) => ({ it, m: coincidir(q, it.titulo) }))
      .filter((x) => x.m)
      .sort((a, b) => b.m.puntos - a.m.puntos)
      .slice(0, max)
      .map((x) => ({ ...x.it, idx: x.m.idx }));
  }

  function grupos(q) {
    const salida = [];
    const pagina = filtrar(locales.comandos, q, MAX_PAGINA);
    if (pagina.length) salida.push({ titulo: "En esta página", filas: pagina });
    for (const g of estado.servidor) {
      const filas = g.resultados.map((r) => ({
        tipo: "url",
        titulo: r.titulo,
        detalle: r.detalle,
        url: r.url,
        idx: q ? (coincidir(q, r.titulo) || {}).idx : null,
        icono: () => icono(r.icono) || icono(g.icono) || icono("search"),
      }));
      if (filas.length) salida.push({ titulo: g.titulo, filas });
    }
    const ir = filtrar(locales.destinos, q, q ? MAX_PAGINA : MAX_IR);
    if (ir.length) salida.push({ titulo: "Ir a", filas: ir });
    return salida;
  }

  function kbd(texto) {
    const k = document.createElement("kbd");
    k.textContent = texto;
    return k;
  }

  const claveDe = (it) => it ? [it.tipo, it.titulo, it.url || ""].join("\n") : "";

  // `conservar`: al llegar la respuesta del servidor la opción activa se queda donde estaba; al teclear vuelve a la
  // primera (si no, ↵ ejecutaría lo que se eligió para la consulta anterior).
  function pintar(conservar = false) {
    const d = paleta();
    if (!d) return;
    const campo = pieza(d, "campo");
    const lista = pieza(d, "lista");
    const vacio = pieza(d, "vacio");
    const crudo = campo.value.trim();
    const q = normalConsulta(crudo);
    const antes = conservar ? claveDe(estado.items[estado.activo]) : "";

    lista.textContent = "";
    estado.items = [];
    grupos(q).forEach((g, n) => {
      const grupo = document.createElement("div");
      grupo.className = "dm-paleta-grupo";
      grupo.setAttribute("role", "group");
      const titulo = document.createElement("div");
      titulo.className = "dm-paleta-grupo-titulo";
      titulo.id = `dm-paleta-g${n}`;
      titulo.textContent = g.titulo;
      grupo.setAttribute("aria-labelledby", titulo.id);
      grupo.append(titulo);
      for (const it of g.filas) {
        const i = estado.items.length;
        const op = document.createElement("div");
        op.className = "dm-paleta-opcion";
        op.id = `dm-paleta-op${i}`;
        op.setAttribute("role", "option");
        op.setAttribute("aria-selected", "false");
        op.dataset.indice = String(i);
        const ico = it.icono();
        if (ico) op.append(ico);
        const texto = document.createElement("span");
        texto.className = "dm-paleta-texto";
        const principal = document.createElement("span");
        principal.className = "dm-paleta-titulo";
        resaltar(principal, it.titulo, it.idx);
        texto.append(principal);
        if (it.detalle) {
          const det = document.createElement("small");
          det.className = "dm-paleta-detalle";
          det.textContent = it.detalle;
          texto.append(det);
        }
        op.append(texto);
        const teclas = document.createElement("span");
        teclas.className = "dm-paleta-teclas";
        teclas.setAttribute("aria-hidden", "true");
        if (it.atajo) teclas.append(kbd("G"), kbd(it.atajo.toUpperCase()));
        const intro = kbd("↵");
        intro.className = "dm-paleta-intro";
        teclas.append(intro);
        op.append(teclas);
        if (it.atajo) op.setAttribute("aria-keyshortcuts", `G ${it.atajo.toUpperCase()}`);
        grupo.append(op);
        estado.items.push(it);
      }
      lista.append(grupo);
    });

    const total = estado.items.length;
    lista.hidden = total === 0;
    lista.setAttribute("aria-busy", estado.pendiente ? "true" : "false");
    vacio.hidden = total > 0;
    vacio.textContent = !crudo ? "Nada que ofrecer en esta página." : estado.pendiente ? "Buscando…" : `Sin resultados para «${crudo}».`;
    pieza(d, "anuncio").textContent = crudo && !estado.pendiente ? (total === 1 ? "1 resultado" : `${total} resultados`) : "";
    const otra = antes ? estado.items.findIndex((it) => claveDe(it) === antes) : -1;
    activar(otra >= 0 ? otra : total ? 0 : -1, false);
  }

  function activar(i, desplazar = true) {
    const d = paleta();
    const campo = pieza(d, "campo");
    const anterior = d.querySelector('.dm-paleta-opcion[aria-selected="true"]');
    if (anterior) anterior.setAttribute("aria-selected", "false");
    estado.activo = i;
    const op = i >= 0 ? d.querySelector(`#dm-paleta-op${i}`) : null;
    if (!op) { campo.removeAttribute("aria-activedescendant"); return; }
    op.setAttribute("aria-selected", "true");
    campo.setAttribute("aria-activedescendant", op.id);
    if (desplazar) op.scrollIntoView({ block: "nearest" });
  }

  function mover(paso) {
    const total = estado.items.length;
    if (!total) return;
    activar((estado.activo + paso + total) % total);
  }

  function ejecutar(i, otraPestana) {
    const it = estado.items[i];
    if (!it) return;
    const d = paleta();
    const url = it.tipo === "url" ? it.url : it.el.getAttribute("href");
    if (otraPestana && url) {
      window.open(url, "_blank", "noopener");
      return;
    }
    // Sin fundido: el comando puede abrir su propio diálogo y la paleta no debe quedar encima mientras sale.
    d.close();
    if (it.tipo === "url") window.location.assign(it.url);
    else it.el.click();
  }

  // Servidor.
  function programarServidor() {
    const d = paleta();
    const url = d.dataset.urlBuscar;
    const minimo = parseInt(d.dataset.minimo || "2", 10);
    const q = pieza(d, "campo").value.trim();
    clearTimeout(estado.temporizador);
    if (estado.controlador) estado.controlador.abort();
    estado.controlador = null;
    if (!url || q.length < minimo) {
      estado.servidor = [];
      estado.servidorQ = "";
      estado.pendiente = false;
      return;
    }
    if (estado.cache.has(q)) {
      estado.servidor = estado.cache.get(q);
      estado.servidorQ = q;
      estado.pendiente = false;
      return;
    }
    // Mientras llega la respuesta se conservan los resultados de una consulta que esta solo alarga («an» → «anf»);
    // los de otra consulta se quitan para no ofrecer filas que ya no corresponden.
    if (!estado.servidorQ || !q.toLowerCase().startsWith(estado.servidorQ.toLowerCase())) estado.servidor = [];
    estado.pendiente = true;
    estado.temporizador = setTimeout(() => consultar(url, q), ESPERA_SERVIDOR);
  }

  async function consultar(url, q) {
    const controlador = new AbortController();
    estado.controlador = controlador;
    let grupos = [];
    try {
      const destino = new URL(url, window.location.href);
      destino.searchParams.set("q", q);
      const r = await fetch(destino, {
        signal: controlador.signal,
        credentials: "same-origin",
        headers: { Accept: "application/json", "X-Requested-With": "XMLHttpRequest" },
      });
      if (r.ok) {
        const datos = await r.json();
        grupos = Array.isArray(datos.grupos) ? datos.grupos : [];
        estado.cache.set(q, grupos);
        if (estado.cache.size > 30) estado.cache.delete(estado.cache.keys().next().value);
      }
    } catch (e) {
      if (e.name === "AbortError") return;
    }
    if (estado.controlador !== controlador) return;
    estado.controlador = null;
    const d = paleta();
    if (!d || !d.open || pieza(d, "campo").value.trim() !== q) return;
    estado.servidor = grupos;
    estado.servidorQ = q;
    estado.pendiente = false;
    pintar(true);
  }

  // Abrir y cerrar.
  function otroModal() {
    for (const d of document.querySelectorAll("dialog[open]")) {
      if (d.matches("[data-dm-paleta], [data-dm-paleta-ayuda]")) continue;
      try { if (d.matches(":modal")) return true; } catch (e) { return true; }
    }
    return false;
  }

  function abrir() {
    const d = paleta();
    if (!d) return;
    const campo = pieza(d, "campo");
    if (d.open) { campo.select(); return; }
    const ayuda = ayudaDlg();
    if (ayuda && ayuda.open) ayuda.close();
    previos.set(d, document.activeElement);
    locales = { comandos: comandos(), destinos: destinos() };
    const contexto = document.querySelector("[data-dm-paleta-contexto]");
    const etiqueta = pieza(d, "etiqueta");
    etiqueta.textContent = contexto ? limpio(contexto.dataset.dmPaletaContexto) : "";
    etiqueta.hidden = !etiqueta.textContent;
    campo.value = "";
    estado.servidor = [];
    estado.servidorQ = "";
    estado.pendiente = false;
    estado.activo = -1;
    d.showModal();
    pintar();
    campo.focus();
  }

  // Cierra en seco, como abre (paleta.css: sin animación).
  function cerrar() {
    const d = paleta();
    if (d && d.open) d.close();
  }

  // El evento close llega en una tarea aparte: con la paleta ya reabierta (Esc y Ctrl+K seguidos) es el cierre de antes,
  // y no debe cancelar la búsqueda de lo recién tecleado ni olvidar a dónde vuelve el foco.
  function alCerrar() {
    if (this.open) return;
    clearTimeout(estado.temporizador);
    if (estado.controlador) estado.controlador.abort();
    estado.controlador = null;
    const previo = previos.get(this);
    previos.delete(this);
    const foco = document.activeElement;
    if (previo && previo.isConnected && typeof previo.focus === "function" && (!foco || foco === document.body || this.contains(foco))) {
      previo.focus({ preventScroll: true });
    }
  }

  function filaAtajo(lista, teclas, texto) {
    const dt = document.createElement("dt");
    teclas.forEach((t, n) => {
      if (n && t === "luego") { dt.append(" luego "); return; }
      dt.append(kbd(t));
    });
    const dd = document.createElement("dd");
    dd.textContent = texto;
    lista.append(dt, dd);
  }

  function ayuda() {
    const a = ayudaDlg();
    if (!a) return;
    const p = paleta();
    if (p && p.open) {
      previos.set(a, previos.get(p));
      p.close();
    }
    const cuerpo = a.querySelector("[data-dm-paleta-ayuda-lista]");
    cuerpo.textContent = "";
    const seccion = (titulo) => {
      const h = document.createElement("h3");
      h.textContent = titulo;
      const dl = document.createElement("dl");
      dl.className = "dm-paleta-atajos";
      cuerpo.append(h, dl);
      return dl;
    };
    const generales = seccion("Generales");
    filaAtajo(generales, [MOD, "K"], "Buscar o ejecutar");
    filaAtajo(generales, ["/"], "Buscar");
    filaAtajo(generales, ["?"], "Ver estos atajos");
    filaAtajo(generales, ["↑", "↓"], "Moverse entre resultados");
    filaAtajo(generales, ["↵"], "Ejecutar o abrir");
    filaAtajo(generales, ["Esc"], "Cerrar");
    const vistos = new Set();
    let ir = null;
    for (const el of document.querySelectorAll(ATAJO)) {
      const letra = (el.dataset.dmAtajo || "").toLowerCase();
      if (!letra || vistos.has(letra) || el.closest("[data-dm-paleta], [data-dm-paleta-ayuda]")) continue;
      vistos.add(letra);
      ir = ir || seccion("Ir a");
      filaAtajo(ir, ["G", "luego", letra.toUpperCase()], limpio(el.dataset.dmIr || el.dataset.dmComando || el.textContent));
    }
    if (!previos.has(a)) previos.set(a, document.activeElement);
    a.showModal();
    // El foco va a la lista (se desplaza con las flechas), no a la X: Esc ya cierra.
    cuerpo.focus();
  }

  function escribiendo(el) {
    if (!(el instanceof Element)) return false;
    if (el.closest("textarea, select, [contenteditable]:not([contenteditable='false'])")) return true;
    return el.matches("input") && !["checkbox", "radio", "button", "submit", "reset", "range", "color", "file"].includes(el.type);
  }

  function olvidarG() {
    estado.esperandoG = false;
    clearTimeout(estado.temporizadorG);
  }

  document.addEventListener("keydown", (e) => {
    const d = paleta();
    if (!d || e.isComposing) return;
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
      if (otroModal()) return;
      e.preventDefault();
      olvidarG();
      if (d.open) cerrar();
      else abrir();
      return;
    }
    if (d.open || e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
    const a = ayudaDlg();
    if (escribiendo(e.target) || otroModal() || (a && a.open)) { olvidarG(); return; }
    if (estado.esperandoG) {
      olvidarG();
      const el = porAtajo(e.key.toLowerCase());
      if (el) { e.preventDefault(); el.click(); }
      return;
    }
    if (e.key === "/") { e.preventDefault(); abrir(); }
    else if (e.key === "?") { e.preventDefault(); ayuda(); }
    else if (e.key === "g" && document.querySelector(ATAJO)) {
      estado.esperandoG = true;
      estado.temporizadorG = setTimeout(olvidarG, ESPERA_G);
    }
  });

  // Un clic en el fondo cierra; solo si la pulsación empezó ahí (soltar ahí al seleccionar texto no cierra).
  let fondo = null;
  function enFondo(e) {
    const d = e.target;
    if (!(d instanceof HTMLDialogElement) || !d.matches("[data-dm-paleta], [data-dm-paleta-ayuda]")) return false;
    const r = d.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  }
  document.addEventListener("pointerdown", (e) => { fondo = enFondo(e) ? e.target : null; });

  document.addEventListener("click", (e) => {
    if (!(e.target instanceof Element)) return;
    if (e.target.closest("[data-dm-paleta-abrir]")) { e.preventDefault(); abrir(); return; }
    if (e.target.closest("[data-dm-paleta-cerrar]")) { e.target.closest("dialog").close(); return; }
    if (enFondo(e) && fondo === e.target) {
      if (e.target.matches("[data-dm-paleta]")) cerrar();
      else e.target.close();
    }
    fondo = null;
  });

  function preparar() {
    document.querySelectorAll("[data-dm-paleta-mod]").forEach((k) => { k.textContent = MOD; });
    document.querySelectorAll("[data-dm-paleta-abrir]").forEach((b) => b.setAttribute("aria-keyshortcuts", mac ? "Meta+K" : "Control+K"));
    const d = paleta();
    arrancar("paleta/paleta", document.documentElement);
    if (!d || d.dataset.dmPaletaLista) return;
    d.dataset.dmPaletaLista = "1";
    const campo = pieza(d, "campo");
    const lista = pieza(d, "lista");
    campo.addEventListener("input", () => { programarServidor(); pintar(); });
    campo.addEventListener("keydown", (e) => {
      if (e.isComposing) return;
      if (e.key === "ArrowDown") { e.preventDefault(); mover(1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); mover(-1); }
      else if (e.key === "?" && !campo.value) { e.preventDefault(); ayuda(); }
      else if (e.key === "Enter") { e.preventDefault(); ejecutar(estado.activo, e.metaKey || e.ctrlKey); }
    });
    d.addEventListener("cancel", (e) => { e.preventDefault(); cerrar(); });
    d.addEventListener("close", alCerrar);
    const a = ayudaDlg();
    if (a) a.addEventListener("close", alCerrar);
    // mousedown no roba el foco del campo: el combobox lo conserva mientras se elige con el puntero.
    lista.addEventListener("mousedown", (e) => e.preventDefault());
    lista.addEventListener("pointermove", (e) => {
      const op = e.target.closest(".dm-paleta-opcion");
      if (op && Number(op.dataset.indice) !== estado.activo) activar(Number(op.dataset.indice), false);
    });
    lista.addEventListener("click", (e) => {
      const op = e.target.closest(".dm-paleta-opcion");
      if (op) ejecutar(Number(op.dataset.indice), e.metaKey || e.ctrlKey);
    });
    arrancar("paleta/paleta", d);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", preparar);
  else preparar();
  // htmx con hx-boost cambia el <body> sin recargar: la paleta nueva se prepara otra vez.
  document.addEventListener("htmx:afterSettle", preparar);

  window.djangomPaleta = { abrir, cerrar, ayuda };
})();
