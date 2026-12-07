/* djangom.sinconexion — la PWA en la página: registra el service worker, el indicador, la cola de formularios, la
   página de pendientes, «descargar mi día» y el vaciado al salir. Va después de djangom/ui y de cola.js
   ({% sinconexion_cabecera %} los pone en orden). Configuración en <script id="dm-sinconexion-config">.

   Convenciones (atributos data-*):
   - form[data-dm-sinconexion="Título"]   se envía por fetch con X-DM-Clave; sin red, o si la red falla, queda en la
                                           cola (con sus archivos) y sube sola después. Nunca por un 4xx o 5xx del
                                           envío directo: el 4xx pinta los errores como formularios.js. Respeta
                                           data-dm-form="recargar|cerrar|quedar" y espera el JSON de `responder`.
   - data-dm-sinconexion-fotos="1600"      en el form: las imágenes se reducen a ese lado mayor y van en JPEG.
   - [data-dm-sc-descargar]                botón: baja las páginas del día (SINCONEXION_PAGINAS) y avisa cuántas.
   - [data-dm-sc-pendientes]               raíz de la lista de pendientes (reintentar, corregir, descartar).
   - form[data-dm-salir]                   al salir se vacían la cola y las páginas guardadas de la persona; si hay
                                           pendientes, se pregunta antes.
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  if (!ui || !ui._) { console.error("djangom/sinconexion/sinconexion.js se carga después de djangom/ui"); return; }
  if (ui._.cargados.has("sinconexion")) return;
  ui._.cargados.add("sinconexion");
  const cola = window.djangomCola;
  const nodoConfig = document.getElementById("dm-sinconexion-config");
  const cfg = nodoConfig ? JSON.parse(nodoConfig.textContent) : null;
  const { USUARIO, avisar, arrancar, alCargar } = ui._;

  const estado = { pendientes: 0, sesion: 0, rechazados: 0, subiendo: false, copia: "" };
  let indicador = null;

  const plural = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;
  // Sin usuario (página sin sesión), nada: lo capturado por otra persona nunca se cuenta, se lista ni se abre.
  const mias = (lista) => lista.filter((e) => USUARIO && e.usuario === USUARIO);
  const hora = (iso) => {
    const f = new Date(iso);
    return isNaN(f) ? "" : f.toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" });
  };

  function pintarIndicador() {
    if (!indicador) return;
    const enLinea = navigator.onLine;
    const n = estado.pendientes;
    let tono = "bien";
    let texto = "En línea";
    if (estado.subiendo) { tono = "subiendo"; texto = "Subiendo…"; }
    else if (!enLinea) { tono = "sin"; texto = n ? `Sin señal · ${plural(n, "pendiente", "pendientes")}` : "Sin señal"; }
    else if (estado.sesion) { tono = "aviso"; texto = `Entra para subir ${plural(estado.sesion, "pendiente", "pendientes")}`; }
    else if (estado.rechazados) { tono = "error"; texto = `${plural(estado.rechazados, "por corregir", "por corregir")}`; }
    else if (n) { tono = "aviso"; texto = plural(n, "pendiente", "pendientes"); }
    indicador.dataset.estado = tono;
    indicador.querySelector(".dm-sc-texto").textContent = texto;
  }

  async function recontar() {
    if (!cola) return;
    let lista = [];
    try { lista = mias(await cola.todas()); } catch (e) { lista = []; }
    estado.pendientes = lista.length;
    estado.sesion = lista.filter((e) => e.estado === "sesion").length;
    estado.rechazados = lista.filter((e) => e.estado === "rechazado").length;
    pintarIndicador();
    document.querySelectorAll("[data-dm-sc-pendientes]").forEach((raiz) => pintarPendientes(raiz, lista));
  }

  function crearIndicador() {
    indicador = document.createElement("div");
    indicador.className = "dm-sc-indicador";
    indicador.dataset.dmScIndicador = "";
    indicador.setAttribute("role", "status");
    const enlace = document.createElement("a");
    enlace.href = cfg.pendientes;
    const punto = document.createElement("span");
    punto.className = "dm-sc-punto";
    punto.setAttribute("aria-hidden", "true");
    const texto = document.createElement("span");
    texto.className = "dm-sc-texto";
    enlace.append(punto, texto);
    indicador.append(enlace);
    document.body.append(indicador);
    const meta = document.querySelector('meta[name="dm-sinconexion-copia"]');
    if (meta) {
      estado.copia = meta.content;
      const banda = document.createElement("p");
      banda.className = "dm-sc-copia";
      banda.setAttribute("role", "status");
      banda.dataset.dmScCopia = "";
      banda.textContent = `Sin señal: es la copia guardada de las ${hora(meta.content)}. Lo que captures se sube al volver la señal.`;
      document.body.prepend(banda);
    }
    pintarIndicador();
  }

  // Subida: al cargar, al volver la señal, al volver a la pestaña, cuando el SW avisa y al vencer la espera de un 5xx.
  // La manual (forzar: «Subir ahora», «Reintentar») espera a que termine la que esté corriendo; la automática se salta.
  let temporizador = null;
  async function subir(forzar) {
    if (!cola || !USUARIO || !navigator.onLine) return;
    const r = await cola.subir({
      usuario: USUARIO, csrf: ui.csrf(), login: cfg.login, forzar, esperar: Boolean(forzar),
      alCambiar: (c) => { estado.subiendo = Boolean(c.subiendo); pintarIndicador(); },
    });
    if (r.ocupado) return;
    if (r.subidos) avisar(r.subidos === 1 ? "Se subió 1 pendiente." : `Se subieron ${r.subidos} pendientes.`, "bien");
    await recontar();
    programarReintento();
  }

  async function programarReintento() {
    clearTimeout(temporizador);
    const lista = mias(await cola.todas()).filter((e) => e.estado === "error" && e.siguiente);
    if (!lista.length) return;
    const espera = Math.max(500, Math.min(...lista.map((e) => e.siguiente)) - Date.now());
    temporizador = setTimeout(() => subir(false), espera);
  }

  function pedirSync() {
    if (!("serviceWorker" in navigator)) return;
    navigator.serviceWorker.ready
      .then((reg) => (reg.sync ? reg.sync.register(cola.ETIQUETA_SYNC) : null))
      .catch(() => {}); // sin Background Sync (iPhone, Firefox): sube con `online` o al abrir
  }

  // Fotos: reducidas y en JPEG antes de guardar o enviar. Si el navegador no puede decodificarla, va la original.
  async function reducir(archivo, lado) {
    if (!(archivo instanceof Blob) || !/^image\/(jpeg|png|webp|heic|heif)$/i.test(archivo.type || "") || !archivo.size) return archivo;
    try {
      const imagen = await createImageBitmap(archivo);
      const escala = Math.min(1, lado / Math.max(imagen.width, imagen.height));
      const ancho = Math.round(imagen.width * escala);
      const alto = Math.round(imagen.height * escala);
      let blob;
      if (typeof OffscreenCanvas === "function") {
        const lienzo = new OffscreenCanvas(ancho, alto);
        lienzo.getContext("2d").drawImage(imagen, 0, 0, ancho, alto);
        blob = await lienzo.convertToBlob({ type: "image/jpeg", quality: 0.82 });
      } else {
        const lienzo = document.createElement("canvas");
        lienzo.width = ancho;
        lienzo.height = alto;
        lienzo.getContext("2d").drawImage(imagen, 0, 0, ancho, alto);
        blob = await new Promise((r) => lienzo.toBlob(r, "image/jpeg", 0.82));
      }
      imagen.close();
      if (!blob || (escala === 1 && blob.size >= archivo.size)) return archivo;
      const nombre = (archivo.name || "foto").replace(/\.[^.]+$/, "") + ".jpg";
      return new File([blob], nombre, { type: "image/jpeg", lastModified: Date.now() });
    } catch (e) {
      return archivo;
    }
  }

  async function caber(envio, reemplaza) {
    const lista = await cola.todas();
    const otros = lista.filter((e) => e.clave !== envio.clave && e.clave !== reemplaza);
    if (otros.length >= cfg.colaMax) return `Hay ${otros.length} pendientes: es el máximo. Sube los que hay antes de capturar más.`;
    const total = otros.reduce((s, e) => s + (e.bytes || 0), 0) + envio.bytes;
    if (total > cfg.colaMb * 1024 * 1024) return "Los pendientes ya ocupan el espacio máximo. Sube los que hay antes de capturar más.";
    try {
      const est = navigator.storage && navigator.storage.estimate ? await navigator.storage.estimate() : null;
      if (est && est.quota && est.usage + envio.bytes > est.quota * 0.9) return "El teléfono no tiene espacio para guardar esto sin señal.";
    } catch (e) { /* sin estimate: manda el tope de la cola */ }
    return "";
  }

  function irAEntrar() {
    const login = new URL(cfg.login, window.location.href);
    if (!login.searchParams.has("next")) login.searchParams.set("next", window.location.pathname + window.location.search);
    setTimeout(() => window.location.assign(login.href), 1500);
  }

  function terminar(form, modo) {
    const dlg = form.closest("dialog");
    if (modo === "cerrar" && dlg) dlg.close();
    ui._.reiniciarForm(form);
  }

  // Huella de lo capturado (sin el token CSRF; de un archivo, su nombre, tamaño y tipo): la clave del formulario solo
  // se reusa con los mismos datos. Con otros, el servidor respondería 409 de huella para siempre.
  function huellaDe(lista) {
    const texto = lista.filter(([nombre]) => nombre !== "csrfmiddlewaretoken")
      .map(([nombre, valor, archivo]) => (typeof valor === "string"
        ? `${nombre}=${valor}` : `${nombre}@${archivo || valor.name || ""}:${valor.size}:${valor.type}`))
      .join("\u0000");
    let a = 0xdeadbeef;
    let b = 0x41c6ce57;
    for (let i = 0; i < texto.length; i++) {
      const c = texto.charCodeAt(i);
      a = Math.imul(a ^ c, 2654435761);
      b = Math.imul(b ^ c, 1597334677);
    }
    a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909);
    b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909);
    return (b >>> 0).toString(36) + "-" + (a >>> 0).toString(36);
  }
  function soltarClave(form) {
    delete form.dataset.dmScClave;
    delete form.dataset.dmScHuella;
  }
  // El pendiente que este formulario corrige, si el envío nuevo lleva otra clave: lo reemplaza y sale de la cola.
  async function soltarCorregido(form, clave) {
    const corrige = form.dataset.dmScCorrige;
    delete form.dataset.dmScCorrige;
    if (corrige && corrige !== clave) await cola.borrar(corrige);
  }

  async function enviarForm(form, datos, submitter) {
    const lado = Number(form.dataset.dmSinconexionFotos || 0);
    const lista = cola.campos(datos);
    const huella = huellaDe(lista); // antes de reducir: la misma foto elegida da la misma huella
    if (lado > 0) for (const c of lista) if (c[1] instanceof Blob) { c[1] = await reducir(c[1], lado); if (c[1].name) c[2] = c[1].name; }
    const url = (submitter && submitter.hasAttribute("formaction") && submitter.formAction) || form.action;
    // Reenviar el mismo cuerpo conserva la clave (el servidor lo repite sin volver a correr la vista); otros datos
    // estrenan una.
    const misma = form.dataset.dmScClave && form.dataset.dmScHuella === huella;
    const envio = {
      clave: misma ? form.dataset.dmScClave : cola.nuevaClave(), usuario: USUARIO, url, campos: lista,
      titulo: form.dataset.dmSinconexion || document.title, origen: window.location.pathname + window.location.search,
      creado: Date.now(), estado: "pendiente", intentos: 0,
    };
    envio.bytes = cola.bytes(envio);
    form.dataset.dmScClave = envio.clave;
    form.dataset.dmScHuella = huella;
    const modo = form.dataset.dmForm || "recargar";
    const r = navigator.onLine
      ? await cola.enviar(envio, { csrf: ui.csrf(), login: cfg.login, recargar: modo === "recargar" })
      : { tipo: "red" };
    if (r.tipo === "hecho") {
      soltarClave(form);
      await cola.borrar(envio.clave); // si era la corrección de un pendiente
      await soltarCorregido(form, envio.clave);
      ui.limpiarErrores(form);
      form.dispatchEvent(new CustomEvent("dm:guardado", { bubbles: true, detail: r.datos }));
      // La vista redirigió (@idempotente se lo pasa a la cola como `redirigir`): el formulario abierto va ahí.
      const destinoVista = r.datos.redirigir ? ui._.propia(r.datos.redirigir) : null;
      if (destinoVista) {
        window.location.assign(destinoVista.href);
        return;
      }
      if (modo === "recargar") {
        const next = form.elements.namedItem("next");
        const destino = next && next.value ? ui._.propia(next.value) : null;
        window.location.replace(destino ? destino.href : window.location.href);
        return;
      }
      terminar(form, modo);
      if (r.datos.mensaje) avisar(r.datos.mensaje, "bien");
      return;
    }
    if (r.tipo === "rechazado") {
      if (r.motivo === "conflicto") soltarClave(form); // la clave ya es de otro cuerpo u otra persona: el siguiente estrena
      ui.pintarErrores(form, { ...r.datos, error: r.mensaje });
      return;
    }
    const lleno = await caber(envio, form.dataset.dmScCorrige);
    if (lleno) { ui.pintarErrores(form, { error: lleno }); return; }
    if (r.tipo === "sesion") {
      await cola.guardar({ ...envio, estado: "sesion", mensaje: r.mensaje });
      await soltarCorregido(form, envio.clave);
      soltarClave(form);
      avisar("Tu sesión terminó. Lo que capturaste quedó en Pendientes y se sube cuando vuelvas a entrar.", "error");
      await recontar();
      irAEntrar();
      return;
    }
    if (r.tipo === "error") {
      await cola.guardar({ ...envio, estado: "error", intentos: 1, siguiente: Date.now() + cola.espera(1), mensaje: r.mensaje });
      avisar("El servidor falló. Quedó en Pendientes y se reintenta solo.", "aviso");
    } else {
      await cola.guardar(envio);
      pedirSync();
      avisar("Sin señal: quedó en Pendientes y se sube sola al volver la señal.", "aviso");
    }
    await soltarCorregido(form, envio.clave);
    soltarClave(form);
    terminar(form, modo);
    await recontar();
    programarReintento();
    if (r.tipo === "red" && navigator.onLine) subir(false); // la señal volvió mientras se guardaba
  }

  // En window y en captura: después de data-confirmar (formularios.js, registrado antes) y antes de la guarda de un
  // solo envío y del fetch de data-dm-form, que no deben correr para estos formularios.
  window.addEventListener("submit", (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute("data-dm-sinconexion") || ev.defaultPrevented) return;
    if ((form.getAttribute("method") || "").toLowerCase() !== "post" || !cola || !cfg) return;
    ev.preventDefault();
    ev.stopImmediatePropagation();
    if (ui._.enviando.has(form)) return;
    // Este manejador corta el submit antes de que llegue al form: quien valida en el cliente (firmas/firma.js) escucha
    // djangom:validar en su form y lo cancela. Va antes de armar el FormData, para que lo que el validador escriba viaje.
    if (!form.dispatchEvent(new CustomEvent("djangom:validar", { bubbles: false, cancelable: true, detail: { submitter: ev.submitter || null } }))) return;
    let datos;
    try { datos = new FormData(form, ev.submitter || undefined); } catch (e) { datos = new FormData(form); }
    if (ev.submitter && ev.submitter.name && !datos.has(ev.submitter.name)) datos.append(ev.submitter.name, ev.submitter.value);
    ui._.bloquear(form, ev.submitter);
    enviarForm(form, datos, ev.submitter)
      .catch((error) => { console.error("djangom sinconexion:", error); ui.pintarErrores(form, { error: "No se pudo guardar ni dejar en Pendientes. Inténtalo de nuevo." }); })
      .finally(() => ui._.liberar(form));
  }, true);

  // Salir: la cola y las páginas guardadas de esta persona se borran del teléfono (teléfonos compartidos).
  async function vaciar() {
    await cola.vaciar(USUARIO);
    if (window.caches) { await caches.delete(cfg.cachePaginas); await caches.delete(cfg.cacheEstaticos); }
    await cola.fijarUsuario("");
  }

  // Teléfono compartido: la página dice quién tiene la sesión. Si cambió, lo descargado por la persona anterior
  // (páginas y estáticos, cada copia con su dueño) se borra: una copia nunca se le sirve a otra, y el SW sube solo los
  // pendientes de quien abrió la última ventana. Una página sin sesión deja al SW sin usuario: no sirve ninguna copia
  // del día ni sube nada. Las copias se quedan para su dueño, que las recupera al volver a entrar; si entra otra
  // persona, se borran.
  async function anotarUsuario() {
    if (!window.caches) return;
    const antes = await cola.usuarioActual();
    if (!USUARIO) {
      if (antes) await cola.fijarUsuario("");
      return;
    }
    if (antes === USUARIO) return;
    for (const nombre of [cfg.cachePaginas, cfg.cacheEstaticos]) {
      if (!(await caches.has(nombre))) continue;
      const cache = await caches.open(nombre);
      for (const req of await cache.keys()) {
        const copia = await cache.match(req);
        if (!copia || copia.headers.get(cola.DUENO) !== USUARIO) await cache.delete(req);
      }
    }
    await cola.fijarUsuario(USUARIO);
  }
  window.addEventListener("submit", (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute("data-dm-salir") || form.dataset.dmScSaliendo) return;
    if (!cola || !cfg || ev.defaultPrevented) return;
    ev.preventDefault();
    ev.stopImmediatePropagation();
    const submitter = ev.submitter;
    (async () => {
      const lista = mias(await cola.todas());
      if (lista.length) {
        const si = await ui.confirmar({
          titulo: `Tienes ${plural(lista.length, "pendiente", "pendientes")} sin subir`,
          detalle: "Si sales ahora se borran de este teléfono y no llegan al sistema. Para no perderlos, espera a tener señal y a que suban.",
          boton: "Salir y borrarlos", peligro: true, abridor: submitter || null,
        });
        if (!si) return;
      }
      await vaciar();
      form.dataset.dmScSaliendo = "1";
      if (form.requestSubmit) form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
      else form.submit();
    })().catch((error) => console.error("djangom sinconexion (salir):", error));
  }, true);

  // Descargar mi día. Cada página guarda también sus <script src>, <link rel=stylesheet> e <img> del mismo origen: el
  // cascarón solo trae los de djangom, y una página sin su JS o su CSS no sirve sin señal.
  function subrecursos(html, base) {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const urls = [];
    doc.querySelectorAll("script[src], link[rel~=stylesheet][href], img[src]").forEach((n) => {
      try {
        const u = new URL(n.getAttribute(n.tagName === "LINK" ? "href" : "src"), base);
        u.hash = "";
        if (u.origin === window.location.origin) urls.push(u.href);
      } catch (e) { /* URL inválida: no se guarda */ }
    });
    return urls;
  }
  // Cada estático lleva su dueño, igual que las páginas. Solo una descarga completa poda lo que ya no se usa: en una
  // parcial faltan los subrecursos de las páginas que fallaron y se borrarían los que ya estaban guardados.
  async function guardarSubrecursos(urls, completa) {
    const cache = await caches.open(cfg.cacheEstaticos);
    for (const url of urls) {
      try {
        const resp = await fetch(url, { credentials: "same-origin" });
        if (cola.guardable(resp)) await cola.copia(cache, url, resp, USUARIO);
      } catch (e) { /* sin ese recurso la página abre igual, con menos */ }
    }
    if (completa) for (const req of await cache.keys()) if (!urls.includes(req.url)) await cache.delete(req);
  }
  async function descargarDia(boton) {
    if (!navigator.onLine) { avisar("Sin señal: conéctate para descargar tu día.", "aviso"); return; }
    boton.setAttribute("aria-busy", "true");
    boton.classList.add("dm-ocupado");
    try {
      const { urls } = await ui.enviarJSON(cfg.dia, { metodo: "GET" });
      const cache = await caches.open(cfg.cachePaginas);
      const vigentes = new Set(urls.map((u) => new URL(u, window.location.href).href));
      let n = 0;
      const recursos = new Set();
      for (const url of vigentes) {
        try {
          const resp = await fetch(url, { credentials: "same-origin", headers: { Accept: "text/html" } });
          if (cola.guardable(resp)) {
            subrecursos(await resp.clone().text(), url).forEach((u) => recursos.add(u));
            await cola.copia(cache, url, resp, USUARIO);
            n++;
          }
        } catch (e) { /* esa página no se guardó: el aviso dice cuántas sí */ }
      }
      for (const req of await cache.keys()) if (!vigentes.has(req.url)) await cache.delete(req);
      await guardarSubrecursos([...recursos], n === vigentes.size);
      if (n === vigentes.size) avisar(`Listo: ${plural(n, "página guardada", "páginas guardadas")} para usar sin señal.`, "bien");
      else avisar(`Se guardaron ${n} de ${vigentes.size} páginas. Vuelve a intentarlo con mejor señal.`, "aviso");
    } catch (error) {
      avisar(error.message || "No se pudo descargar tu día.", "error");
    } finally {
      boton.removeAttribute("aria-busy");
      boton.classList.remove("dm-ocupado");
    }
  }

  // Pendientes.
  const ESTADOS = { pendiente: "Espera señal", error: "Reintento pendiente", sesion: "Espera que entres", rechazado: "Por corregir" };

  function boton(texto, accion, clave, peligro) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "dm-btn" + (peligro ? " dm-btn-peligro" : "");
    b.textContent = texto;
    b.dataset.dmScAccion = accion;
    b.dataset.clave = clave;
    return b;
  }

  function pintarPendientes(raiz, lista) {
    const ul = raiz.querySelector("[data-dm-sc-lista]");
    const vacio = raiz.querySelector("[data-dm-sc-vacio]");
    if (!ul) return;
    ul.replaceChildren(...lista.map((e) => {
      const li = document.createElement("li");
      li.className = "dm-sc-pendiente";
      li.dataset.estado = e.estado;
      li.dataset.clave = e.clave;
      const cabeza = document.createElement("div");
      cabeza.className = "dm-sc-pendiente-cabeza";
      const titulo = document.createElement("strong");
      titulo.textContent = e.titulo || "Captura";
      const insignia = document.createElement("span");
      insignia.className = "dm-sc-insignia";
      insignia.textContent = ESTADOS[e.estado] || e.estado;
      cabeza.append(titulo, insignia);
      const detalle = document.createElement("p");
      detalle.className = "dm-sc-pendiente-detalle";
      const errores = Object.entries(e.errores || {});
      const conErrores = errores.length > 0;
      const archivos = e.campos.filter((c) => c[1] instanceof Blob && c[1].size).length;
      detalle.textContent = `Capturado a las ${hora(e.creado)}` + (archivos ? ` · ${plural(archivos, "archivo", "archivos")}` : "")
        + (e.mensaje && !(e.estado === "rechazado" && conErrores) ? ` · ${e.mensaje}` : "");
      li.append(cabeza, detalle);
      if (e.estado === "rechazado" && errores.length) {
        const lista = document.createElement("ul");
        lista.className = "dm-errores";
        errores.forEach(([, msgs]) => [].concat(msgs).forEach((m) => {
          const item = document.createElement("li");
          item.textContent = String(m); // el nombre técnico del campo no le dice nada a quien captura
          lista.append(item);
        }));
        li.append(lista);
      }
      const acciones = document.createElement("div");
      acciones.className = "dm-sc-pendiente-acciones";
      if (e.estado === "rechazado") {
        const a = document.createElement("a");
        a.className = "dm-btn dm-btn-primario";
        a.href = (ui._.propia(e.origen) ? e.origen : "/") + "#dm-sc-corregir=" + encodeURIComponent(e.clave);
        a.textContent = "Abrir y corregir";
        acciones.append(a);
      } else {
        acciones.append(boton("Reintentar", "reintentar", e.clave));
      }
      acciones.append(boton("Descartar", "descartar", e.clave, true));
      li.append(acciones);
      return li;
    }));
    if (vacio) vacio.hidden = lista.length > 0;
  }

  async function alPulsarPendiente(b) {
    const e = await cola.leer(b.dataset.clave);
    if (!e || !USUARIO || e.usuario !== USUARIO) return recontar();
    if (b.dataset.dmScAccion === "reintentar") {
      await cola.guardar({ ...e, estado: e.estado === "sesion" ? "sesion" : "pendiente", siguiente: 0 });
      if (!navigator.onLine) avisar("Sin señal: se sube en cuanto vuelva.", "aviso");
      else await subir(true);
      return recontar();
    }
    const si = await ui.confirmar({
      titulo: `¿Descartar «${e.titulo || "Captura"}»?`,
      detalle: "Se borra de este teléfono y no llega al sistema. No se puede deshacer.",
      boton: "Descartar", peligro: true, abridor: b,
    });
    if (!si) return;
    await cola.borrar(e.clave);
    avisar("Se descartó el pendiente.", "bien");
    return recontar();
  }

  // Corregir un rechazado: su formulario se rellena con lo capturado (archivos incluidos) y los errores del servidor.
  // Cada campo que se rellena recibe `input` y `change` (con burbujeo) para que sus widgets se enteren (firmas/firma.js
  // redibuja el trazo desde su input oculto).
  const avisarCampo = (c) => {
    c.dispatchEvent(new Event("input", { bubbles: true }));
    c.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const IGNORADOS = new Set(["submit", "button", "reset", "image"]);
  function comoArchivo([valor, nombre]) {
    const final = nombre || valor.name || "archivo"; // un Blob sin nombre conserva el que se guardó al capturarlo
    return valor instanceof File && valor.name === final
      ? valor
      : new File([valor], final, { type: valor.type, lastModified: valor.lastModified || Date.now() });
  }
  async function corregir() {
    const m = window.location.hash.match(/^#dm-sc-corregir=(.+)$/);
    if (!m) return;
    const e = await cola.leer(decodeURIComponent(m[1]));
    if (!e || !USUARIO || e.usuario !== USUARIO) return; // lo de otra persona no se abre, ni sin sesión
    const forms = [...document.querySelectorAll("form[data-dm-sinconexion]")];
    const form = forms.find((f) => f.action === e.url) || forms[0];
    if (!form) return;
    const valores = new Map();
    e.campos.forEach(([nombre, valor, archivo]) => {
      if (nombre === "csrfmiddlewaretoken") return;
      if (!valores.has(nombre)) valores.set(nombre, []);
      valores.get(nombre).push([valor, archivo]);
    });
    const tocados = new Set();
    const controles = [...form.elements].filter((c) => c.name && !IGNORADOS.has(c.type));
    // Casillas y radios: marcadas exactamente las que viajaron (una ausente iba desmarcada).
    controles.filter((c) => c.type === "checkbox" || c.type === "radio").forEach((c) => {
      const marcar = (valores.get(c.name) || []).some(([v]) => v === c.value);
      if (c.checked !== marcar) { c.checked = marcar; tocados.add(c); }
    });
    for (const [nombre, lista] of valores) {
      const delNombre = controles.filter((c) => c.name === nombre);
      const archivos = lista.filter(([v]) => v instanceof Blob && v.size).map(comoArchivo);
      const textos = lista.filter(([v]) => typeof v === "string").map(([v]) => v);
      const deArchivo = delNombre.filter((c) => c.type === "file");
      if (archivos.length && deArchivo.length && typeof DataTransfer === "function") {
        // Un input multiple recibe todos; varios inputs con el mismo nombre, uno cada uno y en orden.
        const reparto = deArchivo.length === 1 ? [archivos] : deArchivo.map((_, k) => (archivos[k] ? [archivos[k]] : []));
        deArchivo.forEach((input, k) => {
          const dt = new DataTransfer();
          (input.multiple ? reparto[k] : reparto[k].slice(-1)).forEach((f) => dt.items.add(f));
          if (!dt.files.length) return;
          input.files = dt.files;
          tocados.add(input);
        });
      }
      let k = 0;
      delNombre.forEach((c) => {
        if (c.type === "checkbox" || c.type === "radio" || c.type === "file") return;
        if (c instanceof HTMLSelectElement && c.multiple) {
          [...c.options].forEach((o) => { o.selected = textos.includes(o.value); });
          tocados.add(c);
          return;
        }
        if (k < textos.length) { c.value = textos[k++]; tocados.add(c); }
      });
    }
    tocados.forEach(avisarCampo);
    // Su clave, si se reenvía tal cual; con datos corregidos estrena otra y este pendiente sale de la cola al subir.
    form.dataset.dmScClave = e.clave;
    form.dataset.dmScHuella = huellaDe(e.campos);
    form.dataset.dmScCorrige = e.clave;
    ui.pintarErrores(form, { errores: e.errores || {}, error: e.mensaje });
  }

  function iniciarPendientes(raiz) {
    raiz.addEventListener("click", (ev) => {
      const b = ev.target.closest && ev.target.closest("[data-dm-sc-accion]");
      if (b) alPulsarPendiente(b).catch((error) => console.error("djangom sinconexion:", error));
      const s = ev.target.closest && ev.target.closest("[data-dm-sc-subir]");
      if (s) subir(true);
    });
  }

  document.addEventListener("click", (ev) => {
    const b = ev.target.closest && ev.target.closest("[data-dm-sc-descargar]");
    if (b && cfg) descargarDia(b);
    if (ev.target.closest && ev.target.closest("[data-dm-sc-reintentar]")) window.location.reload();
  });

  alCargar(() => {
    if (!cfg || !cola) return;
    document.querySelectorAll("[data-dm-sc-pendientes]").forEach((raiz) => arrancar("sinconexion/sinconexion", raiz, iniciarPendientes));
    crearIndicador();
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register(cfg.sw, { scope: cfg.alcance })
        .catch((error) => console.warn("djangom sinconexion: el service worker no se registró:", error.message));
      navigator.serviceWorker.addEventListener("message", (ev) => { if (ev.data && ev.data.tipo === "dm-sc-cola") recontar(); });
    }
    if (navigator.storage && navigator.storage.persist) {
      navigator.storage.persisted().then((ya) => ya || navigator.storage.persist()).catch(() => {});
    }
    if (cola.canal) cola.canal.addEventListener("message", () => recontar());
    window.addEventListener("online", () => { pintarIndicador(); subir(false); });
    window.addEventListener("offline", pintarIndicador);
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") subir(false); });
    anotarUsuario().catch((error) => console.error("djangom sinconexion (usuario):", error))
      .then(recontar).then(() => { corregir(); subir(false); });
  });
  arrancar("sinconexion/sinconexion", document.documentElement);
})();
