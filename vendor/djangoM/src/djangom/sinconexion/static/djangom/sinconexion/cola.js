/* djangom.sinconexion — la cola de envíos en IndexedDB. La usan la página (sinconexion.js) y el service worker
   (importScripts, para Background Sync): por eso no toca el DOM salvo para su marca de arranque. Publica
   self.djangomCola.

   Un envío: { clave (UUID), usuario (pk de quien lo capturó), url, campos: [[nombre, texto|Blob, nombreDeArchivo]],
   titulo, origen (la página del formulario), creado, estado, intentos, siguiente, mensaje, errores, bytes }.
   Estados: pendiente (espera red), error (5xx: espera `siguiente`), sesion (sin sesión o CSRF vencido: espera a que su
   autor entre), rechazado (4xx: espera que lo corrijan). Solo se borra al subir o cuando la persona lo descarta. */
(function () {
  "use strict";
  if (self.djangomCola) return;

  const BASE = "dm-sinconexion";
  const ALMACEN = "envios";
  const MARCA = "X-DM-Copia";
  const DUENO = "X-DM-Copia-De"; // el pk de quien descargó la copia: nunca se le sirve a otra persona
  // El último usuario que abrió una ventana: lo que el SW sabe de la sesión para subir y servir copias sin ventana.
  const CACHE_SESION = "dm-sc-sesion-1";
  const ETIQUETA_SYNC = "dm-sinconexion";
  const canal = typeof BroadcastChannel === "function" ? new BroadcastChannel(BASE) : null;

  let conexion = null;
  function abrir() {
    if (conexion) return conexion;
    conexion = new Promise((resolver, rechazar) => {
      const pedido = indexedDB.open(BASE, 1);
      pedido.onupgradeneeded = () => {
        const almacen = pedido.result.createObjectStore(ALMACEN, { keyPath: "clave" });
        almacen.createIndex("creado", "creado");
      };
      pedido.onsuccess = () => {
        const db = pedido.result;
        db.onversionchange = () => { db.close(); conexion = null; }; // otra pestaña borra la base al salir
        resolver(db);
      };
      pedido.onerror = () => { conexion = null; rechazar(pedido.error); };
    });
    return conexion;
  }

  async function operar(modo, hacer) {
    const db = await abrir();
    return new Promise((resolver, rechazar) => {
      const tx = db.transaction(ALMACEN, modo);
      let resultado;
      const pedido = hacer(tx.objectStore(ALMACEN));
      if (pedido) pedido.onsuccess = () => { resultado = pedido.result; };
      tx.oncomplete = () => resolver(resultado);
      tx.onerror = () => rechazar(tx.error);
      tx.onabort = () => rechazar(tx.error || new Error("IndexedDB abortó"));
    });
  }

  function avisarCambio() {
    if (canal) canal.postMessage({ tipo: "cambio" });
  }

  async function todas() {
    const lista = await operar("readonly", (a) => a.index("creado").getAll());
    return lista || [];
  }
  const leer = (clave) => operar("readonly", (a) => a.get(clave));
  async function guardar(envio) {
    await operar("readwrite", (a) => a.put({ ...envio, actualizado: Date.now() }));
    avisarCambio();
  }
  async function borrar(clave) {
    await operar("readwrite", (a) => a.delete(clave));
    avisarCambio();
  }

  // Los de `usuario` (sin usuario, ninguno: nada sale de la cola sin subirse o sin que su autor lo descarte); si con
  // eso la base queda vacía, se borra entera (teléfono compartido). Toma el candado de la cola, esperando: un `subir()`
  // en curso volvería a guardar su pendiente después. Resuelve solo cuando la base de verdad se borró.
  async function vaciar(usuario) {
    const hacer = async () => {
      const lista = await todas();
      const quedan = lista.filter((e) => !usuario || e.usuario !== usuario);
      if (usuario) await operar("readwrite", (a) => { lista.filter((e) => e.usuario === usuario).forEach((e) => a.delete(e.clave)); });
      if (!quedan.length) {
        const db = await abrir();
        db.close();
        conexion = null;
        await new Promise((resolver, rechazar) => {
          // onblocked no es el final: el borrado sigue en espera hasta que las otras pestañas cierren (onversionchange).
          const pedido = indexedDB.deleteDatabase(BASE);
          pedido.onsuccess = () => resolver();
          pedido.onerror = () => rechazar(pedido.error);
        });
      }
      avisarCambio();
    };
    if (self.navigator && self.navigator.locks) return self.navigator.locks.request(BASE + "-cola", hacer);
    return hacer();
  }

  const llaveUsuario = () => new URL("/__dm-sc/usuario", self.location.origin).href;
  async function usuarioActual() {
    if (!self.caches) return "";
    try {
      const r = await caches.match(llaveUsuario(), { cacheName: CACHE_SESION });
      return r ? await r.text() : "";
    } catch (e) {
      return "";
    }
  }
  async function fijarUsuario(usuario) {
    if (!self.caches) return;
    const cache = await caches.open(CACHE_SESION);
    if (usuario) await cache.put(llaveUsuario(), new Response(String(usuario)));
    else await cache.delete(llaveUsuario());
  }

  function nuevaClave() {
    if (self.crypto && self.crypto.randomUUID) return self.crypto.randomUUID();
    const b = self.crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
    return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
  }

  // FormData → campos guardables (IndexedDB guarda Blob tal cual) y de regreso, con el token CSRF de ahora: el
  // guardado pudo rotar al volver a entrar, y Django lee el del cuerpo antes que la cabecera.
  function campos(datos) {
    const lista = [];
    for (const [nombre, valor] of datos.entries()) {
      if (typeof valor === "string") lista.push([nombre, valor]);
      else if (valor.size || valor.name) lista.push([nombre, valor, valor.name || "archivo"]);
      else lista.push([nombre, valor, ""]); // un input file vacío viaja vacío, como en un envío normal
    }
    return lista;
  }
  function armar(envio, csrf) {
    const datos = new FormData();
    envio.campos.forEach(([nombre, valor, archivo]) => {
      if (nombre === "csrfmiddlewaretoken" && csrf) return;
      if (typeof valor === "string") datos.append(nombre, valor);
      else datos.append(nombre, valor, archivo || "");
    });
    if (csrf) datos.append("csrfmiddlewaretoken", csrf);
    return datos;
  }
  function bytes(envio) {
    return envio.campos.reduce((suma, [nombre, valor]) => suma + nombre.length + (typeof valor === "string" ? valor.length * 2 : valor.size), 0);
  }

  // Lo que se puede guardar en caché: 200 propio, sin redirección y sin no-store. Nunca un POST (nadie lo pide aquí).
  function guardable(resp) {
    return Boolean(resp) && resp.status === 200 && resp.type === "basic" && !resp.redirected
      && !/no-store/i.test(resp.headers.get("Cache-Control") || "");
  }
  async function copia(cache, url, resp, usuario) {
    const cabeceras = new Headers(resp.headers);
    cabeceras.set(MARCA, new Date().toISOString());
    if (usuario) cabeceras.set(DUENO, String(usuario));
    const cuerpo = await resp.blob();
    await cache.put(url, new Response(cuerpo, { status: resp.status, statusText: resp.statusText, headers: cabeceras }));
  }

  /* enviar(envio, { csrf, login, recargar }) → { tipo, estado, datos, mensaje, motivo? }. tipo: hecho | red | sesion |
     rechazado | error. Con X-DM-Clave el servidor (@idempotente) corre la vista una sola vez aunque esto se repita, y
     marca el éxito con X-DM-Envio: sin esa marca no hay «hecho». Un 3xx de la vista llega como 200 JSON con
     `datos.redirigir` (fetch seguiría la redirección y perdería la marca). */
  async function enviar(envio, op) {
    op = op || {};
    const cabeceras = { "X-DM-Clave": envio.clave, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json" };
    if (envio.usuario) cabeceras["X-DM-Usuario"] = envio.usuario;
    if (op.csrf) cabeceras["X-CSRFToken"] = op.csrf;
    if (op.recargar) cabeceras["X-CRM-Recargar"] = "1";
    let r;
    try {
      r = await fetch(envio.url, { method: "POST", body: armar(envio, op.csrf), headers: cabeceras, credentials: "same-origin" });
    } catch (e) {
      return { tipo: "red", estado: 0, datos: {}, mensaje: "Sin señal." };
    }
    let datos = null;
    if ((r.headers.get("Content-Type") || "").includes("application/json")) {
      try { datos = await r.json(); } catch (e) { datos = null; }
    }
    datos = datos || {};
    const motivo = r.headers.get("X-DM-Envio") || "";
    let alLogin = false;
    if (op.login && r.redirected) {
      try { alLogin = new URL(r.url).pathname === new URL(op.login, self.location.href).pathname; } catch (e) { alLogin = false; }
    }
    const csrfVencido = r.status === 403 && r.headers.get("X-CRM-Error") === "csrf";
    if (r.status === 401 || alLogin || csrfVencido) {
      return { tipo: "sesion", estado: r.status, datos, mensaje: "Tu sesión terminó: entra para subirlo." };
    }
    // Contraseña temporal, subiendo desde la página de cambio (djangom.web.CambioDeContrasenaMiddleware): no es un
    // rechazo del envío. Espera como con la sesión vencida y sube al cambiarla.
    if (r.status === 403 && r.headers.get("X-CRM-Error") === "contrasena") {
      return { tipo: "sesion", estado: r.status, datos, mensaje: datos.error || "Cambia tu contraseña para subirlo." };
    }
    if (motivo === "otra-persona") return { tipo: "sesion", otra: true, estado: r.status, datos, mensaje: datos.error || "Es de otra persona: que entre ella para subirlo." };
    // Solo @idempotente confirma (X-DM-Envio: hecho | repetido). Un 2xx sin la marca (portal cautivo, login que no es
    // op.login, una vista que vuelve a pintar el form) no borra el pendiente: se reintenta y se ve en Pendientes.
    if (r.ok && (motivo === "hecho" || motivo === "repetido")) return { tipo: "hecho", estado: r.status, datos, mensaje: datos.mensaje || "" };
    if (r.ok) return { tipo: "error", estado: r.status, datos, mensaje: "El servidor no confirmó el envío; se reintenta solo." };
    if (r.status >= 500 || r.status === 408 || r.status === 429) {
      return { tipo: "error", estado: r.status, datos, mensaje: datos.error || "El servidor falló; se reintenta solo." };
    }
    return { tipo: "rechazado", estado: r.status, motivo, datos, mensaje: datos.error || `El servidor no lo aceptó (${r.status}).` };
  }

  // 5 s, 10 s, 20 s… hasta 15 min.
  const espera = (intentos) => Math.min(5000 * 2 ** Math.max(0, intentos - 1), 15 * 60 * 1000);

  /* subir({ usuario, csrf, login, forzar, esperar, alCambiar }) → { subidos, reintentar, sesion, ocupado }. Solo los de
     `usuario` (sin usuario no sube nada: teléfono compartido). En orden de captura y uno a la vez; para en el primero
     que no pudo (red, 5xx, sesión) para no adelantar a los de después. Los rechazados y los «de otra persona» no
     detienen a los demás. Un solo corredor entre pestañas y el SW: el automático se salta si hay otro corriendo
     (`ocupado`); con `esperar` (un «Subir ahora» o «Reintentar») espera a que termine y corre después. */
  async function subir(op) {
    op = op || {};
    if (!op.usuario) return { subidos: 0, reintentar: false, sesion: false };
    const correr = async () => {
      const res = { subidos: 0, reintentar: false, sesion: false };
      const lista = (await todas()).filter((e) => e.usuario === op.usuario);
      for (const e of lista) {
        if (e.estado === "rechazado") continue;
        if (e.estado === "error" && e.siguiente > Date.now() && !op.forzar) { res.reintentar = true; break; }
        if (op.alCambiar) op.alCambiar({ subiendo: e.clave });
        const r = await enviar(e, op);
        if (r.tipo === "hecho") {
          await borrar(e.clave);
          res.subidos++;
          continue;
        }
        if (r.tipo === "red") {
          if (e.estado !== "pendiente") await guardar({ ...e, estado: "pendiente", mensaje: "" });
          res.reintentar = true;
          break;
        }
        if (r.tipo === "sesion") {
          await guardar({ ...e, estado: "sesion", mensaje: r.mensaje });
          res.sesion = true;
          if (r.otra) continue; // la sesión es de otra persona: este espera a su autor, los demás siguen
          break;
        }
        if (r.tipo === "rechazado") {
          await guardar({ ...e, estado: "rechazado", mensaje: r.mensaje, errores: r.datos.errores || {} });
          continue;
        }
        const intentos = (e.intentos || 0) + 1;
        await guardar({ ...e, estado: "error", intentos, siguiente: Date.now() + espera(intentos), mensaje: r.mensaje });
        res.reintentar = true;
        break;
      }
      if (op.alCambiar) op.alCambiar({ subiendo: null });
      return res;
    };
    if (self.navigator && self.navigator.locks) {
      const modo = op.esperar ? {} : { ifAvailable: true };
      return self.navigator.locks.request(BASE + "-cola", modo, (candado) => (candado ? correr() : { ocupado: true }));
    }
    return correr();
  }

  self.djangomCola = {
    MARCA, DUENO, CACHE_SESION, ETIQUETA_SYNC, canal, todas, leer, guardar, borrar, vaciar, nuevaClave, campos, armar,
    bytes, guardable, copia, enviar, subir, espera, usuarioActual, fijarUsuario,
  };

  if (typeof document !== "undefined") {
    const html = document.documentElement;
    const hechos = (html.getAttribute("data-dm-listo") || "").split(" ").filter(Boolean);
    if (!hechos.includes("sinconexion/cola")) html.setAttribute("data-dm-listo", hechos.concat("sinconexion/cola").join(" "));
  }
})();
