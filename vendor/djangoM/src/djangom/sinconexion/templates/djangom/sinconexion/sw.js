{% autoescape off %}/* Service worker de djangom.sinconexion, servido por la vista service_worker con su configuración.
   Uno por alcance: si el CRM también manda Web Push, el de djangom.bandeja entra aquí con SINCONEXION_PUSH
   (importScripts) en vez de registrarse aparte, porque el segundo registro en el mismo alcance reemplaza al primero. */
"use strict";
const CONFIG = {{ config }};
// Solo del propio origen (el system check djangom_sinconexion.E001/E002 ya lo pide al arrancar Django).
const propia = (url) => new URL(url, self.location.href).origin === self.location.origin;
if (CONFIG.push) {
  if (propia(CONFIG.push)) importScripts(CONFIG.push);
  else console.error("djangom sinconexion: SINCONEXION_PUSH es de otro origen; no se importa:", CONFIG.push);
}
if (!propia(CONFIG.cola)) throw new Error("djangom sinconexion: cola.js es de otro origen (STATIC_URL); no se importa.");
importScripts(CONFIG.cola);
const cola = self.djangomCola;

self.addEventListener("install", (ev) => {
  ev.waitUntil((async () => {
    const cache = await caches.open(CONFIG.cascaron);
    // Uno por uno: un estático que falle no deja sin cascarón al resto (addAll fallaría entero).
    await Promise.allSettled(CONFIG.precarga.map(async (url) => {
      const resp = await fetch(url, { cache: "no-cache", credentials: "same-origin" });
      if (cola.guardable(resp)) await cache.put(url, resp);
    }));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (ev) => {
  ev.waitUntil((async () => {
    const vigentes = [CONFIG.cascaron, CONFIG.paginas, CONFIG.estaticosDia, cola.CACHE_SESION];
    for (const nombre of await caches.keys()) {
      if (nombre.startsWith("dm-sc-") && !vigentes.includes(nombre)) await caches.delete(nombre);
    }
    await self.clients.claim();
  })());
});

// La copia guardada lleva una <meta> con su hora: sinconexion.js la convierte en el aviso «copia de las HH:MM».
async function conAviso(copia) {
  const hora = copia.headers.get(cola.MARCA) || "";
  const html = await copia.text();
  const meta = '<meta name="dm-sinconexion-copia" content="' + hora.replace(/[^0-9TZ:.+-]/g, "") + '">';
  const cuerpo = html.includes("</head>") ? html.replace("</head>", meta + "</head>") : meta + html;
  // El cuerpo cambió (y text() ya lo descomprimió): la longitud y la codificación de la original ya no valen.
  const cabeceras = new Headers(copia.headers);
  cabeceras.delete("Content-Length");
  cabeceras.delete("Content-Encoding");
  return new Response(cuerpo, { status: 200, headers: cabeceras });
}

// caches.match con cacheName no crea la caché: tras salir, navegar no debe revivir la de páginas vacía.
const guardada = (url) => caches.match(url, { cacheName: CONFIG.paginas, ignoreVary: true });
// Una copia del día (página o estático) solo se le sirve a quien la descargó (teléfono compartido): el último usuario
// que abrió una ventana. Una página sin sesión lo deja vacío, y entonces no se sirve ninguna.
async function deSuDueno(copia) {
  if (!copia) return null;
  const usuario = await cola.usuarioActual();
  return usuario && copia.headers.get(cola.DUENO) === usuario ? copia : null;
}
const guardadaMia = async (url) => deSuDueno(await guardada(url));
const estaticoDelDia = async (url) => deSuDueno(await caches.match(url, { cacheName: CONFIG.estaticosDia, ignoreVary: true }));

async function navegar(req) {
  try {
    const resp = await fetch(req);
    // Solo se refresca lo que ya se guardó («descargar mi día»): visitar no llena la caché con todo lo que se abre.
    if (cola.guardable(resp) && await guardada(req.url)) {
      const cache = await caches.open(CONFIG.paginas);
      if (await guardadaMia(req.url)) await cola.copia(cache, req.url, resp.clone(), await cola.usuarioActual());
      else await cache.delete(req.url); // la copia era de otra persona
    }
    return resp;
  } catch (e) {
    const copia = await guardadaMia(req.url);
    if (copia) return conAviso(copia);
    const sin = await caches.match(CONFIG.sinSenal, { ignoreVary: true });
    if (sin) return sin;
    return new Response("<!doctype html><meta charset=utf-8><title>Sin señal</title><p>Sin señal.</p>",
      { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
  }
}

// Estáticos: llevan hash en el nombre en producción, así que lo guardado vale hasta la siguiente versión. Sin red, lo
// que no está en el cascarón sale de los subrecursos que guardó «descargar mi día» (estáticos propios del CRM).
async function estatico(req) {
  const cache = await caches.open(CONFIG.cascaron);
  const guardado = await cache.match(req, { ignoreVary: true });
  if (guardado) return guardado;
  let resp;
  try {
    resp = await fetch(req);
  } catch (e) {
    const delDia = await estaticoDelDia(req.url);
    if (delDia) return delDia;
    throw e;
  }
  if (cola.guardable(resp)) await cache.put(req, resp.clone());
  return resp;
}

async function otra(req) {
  try {
    return await fetch(req);
  } catch (e) {
    const copia = (await caches.match(req.url, { cacheName: CONFIG.cascaron, ignoreVary: true }))
      || (await estaticoDelDia(req.url)) || (await guardadaMia(req.url));
    if (copia) return copia;
    throw e;
  }
}

self.addEventListener("fetch", (ev) => {
  const req = ev.request;
  if (req.method !== "GET") return; // un POST nunca se guarda ni se contesta desde aquí: lo lleva la cola
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (req.mode === "navigate") ev.respondWith(navegar(req));
  else if (CONFIG.estaticos && url.pathname.startsWith(CONFIG.estaticos)) ev.respondWith(estatico(req));
  else ev.respondWith(otra(req));
});

// Background Sync (Chrome y Android): sube la cola sin la app abierta. En iPhone no existe: sube al abrir la app.
// Solo los pendientes del último usuario que abrió una ventana (el servidor además rechaza con «otra-persona» si la
// sesión es de alguien más); sin ese dato no sube nada.
async function subirSinVentana() {
  const usuario = await cola.usuarioActual();
  if (!usuario) return;
  let csrf = "";
  try {
    const galleta = self.cookieStore ? await self.cookieStore.get(CONFIG.csrfGalleta) : null;
    csrf = galleta ? galleta.value : "";
  } catch (e) { csrf = ""; }
  const r = await cola.subir({ usuario, csrf, login: CONFIG.login });
  const ventanas = await self.clients.matchAll({ type: "window" });
  ventanas.forEach((v) => v.postMessage({ tipo: "dm-sc-cola" }));
  if (r.reintentar) throw new Error("quedan pendientes"); // el navegador lo reintenta más tarde
}

self.addEventListener("sync", (ev) => {
  if (ev.tag === cola.ETIQUETA_SYNC) ev.waitUntil(subirSinVentana());
});
{% endautoescape %}