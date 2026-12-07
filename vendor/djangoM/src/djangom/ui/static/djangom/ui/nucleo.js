/* djangoM ui — comportamiento de interfaz común a los CRM, vanilla y sin dependencias.
   Estado: en incubación. Unión de lo que cimejal (crm/static/crm/app.js) y Creativo (crm/static/crm/app.js) pagaron
   en sus rondas E2E, sin marca ni vistas de un cliente. Habla con djangom.web: `responder` (JSON {ok, mensaje|error,
   errores}), el 401 JSON con `login` de `respuesta_sin_sesion` y las cabeceras X-CRM-* (vistas.py, middleware.py).
   El selector de periodo es de djangom/periodo/periodo.js: aquí nada dentro de [data-periodo].

   Son nueve archivos sin empaquetar. Se cargan una vez por página, con defer y en este orden (defer respeta el orden
   del documento; djangom/base.html ya los trae):
     nucleo.js       este: almacenamiento seguro, csrf, avisos (toasts), peticiones (enviarJSON), otra sesión en otra
                     pestaña y window.djangomUi.
     formularios.js  form[data-dm-form] por fetch, errores por campo, un solo envío por form y data-confirmar.
     dialogos.js     <dialog>: abrir y llenar, foco atrapado, cierre por el fondo, Safari e iOS.
     borradores.js   sesión vencida: lo escrito queda como borrador y vuelve para la misma persona.
     navegacion.js   [data-autosubmit], filas enlace, descargas y el foco bajo las barras pegajosas.
     htmx.js         enganche con htmx, si la página lo trae.
     autocompletar.js  input[data-dm-autocompletar]: buscar en un endpoint JSON y guardar el id elegido.
     riel.js         menú de todo CRM: el cajón del teléfono (abrir, foco, Esc, clic fuera).
     seleccion.js    selección múltiple en listas con barra de acciones, y el esqueleto de carga.
   <script src="{% static 'djangom/ui/nucleo.js' %}" defer></script>, y así cada uno.
   El orden importa: los oyentes de un mismo evento corren en el orden en que se registraron, y cada archivo toma de
   los anteriores lo que usa al cargar. Cada archivo tiene su guarda de carga doble.
   API para los scripts de cada módulo: window.djangomUi (avisar, confirmar, enviarJSON, pintarErrores,
   limpiarErrores, abrirDialogo, csrf). window.djangomUi._ son las piezas que se pasan estos archivos: no es API.

   Convenciones (atributos data-*) que lee este archivo, con el hallazgo de origen. Las demás están en el comentario
   inicial del archivo que las lee.
   - body[data-usuario]          pk de quien tiene la sesión (vacío o ausente sin sesión). Un borrador solo se
                                 recupera para quien lo escribió, y una respuesta con X-CRM-Usuario de otra persona
                                 recarga la página en vez de pintarse (cimejal n=20 y t=23; Creativo H37 y F03).
   - template#dm-avisos-servidor avisos de messages: entran a la región viva tras cargar para que se anuncien.
                                 Cada hijo con data-tono="bien|aviso|error"; los de error se quedan (cimejal, Creativo).
   - .dm-toast[data-dm-saliendo] lo pone cerrarAviso al empezar la salida: app.css lo desvanece y baja su alto a cero
                                 para que los vecinos no salten; se quita del DOM al terminar (COEBSA 2026-10-29).
*/
(function () {
  "use strict";
  if (window.djangomUi) return;

  // Lo que se pasan los archivos de djangom/ui entre sí (window.djangomUi._). Lo que vive en un archivo posterior
  // (sesionVencida, de borradores.js) se busca aquí al llamarlo, no al cargar.
  const interno = { cargados: new Set(["nucleo"]) };

  const USUARIO = (document.body && document.body.dataset.usuario) || "";
  const AVISO_CSRF = "La página se quedó vieja o tu sesión cambió (entraste o saliste en otra pestaña). Recárgala e inténtalo de nuevo.";
  const ICONO_X = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" stroke="currentColor" stroke-width="2" fill="none"/></svg>';

  function guardarSesion(clave, valor) {
    try {
      if (valor === null) window.sessionStorage.removeItem(clave);
      else window.sessionStorage.setItem(clave, valor);
      return true;
    } catch (e) { return false; /* sin almacenamiento (modo privado, bloqueado) */ }
  }
  function leerSesion(clave) {
    try { return window.sessionStorage.getItem(clave); } catch (e) { return null; }
  }
  function clavesDeSesion() {
    try {
      const claves = [];
      for (let i = 0; i < window.sessionStorage.length; i++) claves.push(window.sessionStorage.key(i));
      return claves.filter(Boolean);
    } catch (e) { return []; }
  }

  // Borradores de la pestaña (los guarda y los recupera borradores.js); aquí porque otra sesión también los poda.
  const PREFIJO_BORRADOR = "dm:borrador:";
  function podarBorradores(quitar) {
    clavesDeSesion().filter((k) => k.startsWith(PREFIJO_BORRADOR)).forEach((k) => {
      let b = null;
      try { b = JSON.parse(leerSesion(k)); } catch (e) { /* ilegible: se quita */ }
      if (quitar(k, b)) guardarSesion(k, null);
    });
  }

  function csrf() {
    const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    if (m) return decodeURIComponent(m[1]);
    const input = document.querySelector("input[name=csrfmiddlewaretoken]");
    if (input) return input.value;
    try { return JSON.parse(document.body.getAttribute("hx-headers") || "{}")["X-CSRFToken"] || ""; } catch (e) { return ""; }
  }

  function propia(url) {
    try {
      const u = new URL(url, window.location.href);
      return u.origin === window.location.origin ? u : null;
    } catch (e) { return null; }
  }

  // Ids generados (errores, títulos de diálogo): un solo contador para todos los archivos, para que no choquen.
  let ultimoId = 0;
  function nuevoId() {
    return ++ultimoId;
  }

  // Avisos (toasts).
  // Región viva única. Con un diálogo modal abierto lo de fuera queda inerte y bajo el fondo: el aviso va dentro del
  // diálogo y vuelve a la página al cerrarlo (Creativo). Éxito: se va solo (8 s o más según lo largo), en pausa con el
  // puntero o el foco encima. Error y aviso: se quedan hasta la ×.
  const temporizadores = new WeakMap();

  function dialogoArriba() {
    const abiertos = [...document.querySelectorAll("dialog[open]")];
    return abiertos[abiertos.length - 1] || null;
  }

  function contenedorAvisos() {
    const d = dialogoArriba();
    if (d) {
      let caja = d.querySelector(":scope > .dm-toasts");
      if (!caja) {
        caja = document.createElement("div");
        caja.className = "dm-toasts";
        caja.setAttribute("aria-live", "polite");
        const fin = d.querySelector(":scope > [data-dm-centinela='fin']");
        if (fin) fin.before(caja); else d.append(caja);
      }
      return caja;
    }
    let caja = document.querySelector("body > .dm-toasts");
    if (!caja) {
      caja = document.createElement("div");
      caja.className = "dm-toasts";
      caja.setAttribute("aria-live", "polite");
      document.body.append(caja);
    }
    return caja;
  }

  // Sale con la transición de app.css (data-dm-saliendo) y se quita al terminar. El alto queda fijo en línea antes de
  // marcarlo para que pueda bajar a cero; el respaldo con setTimeout cubre cuando no hay transición que termine
  // (movimiento reducido sin cambio de opacidad, pestaña oculta, CSS sin cargar).
  const SALIDA_AVISO_MS = 150;
  function cerrarAviso(aviso) {
    clearTimeout(temporizadores.get(aviso));
    if (!aviso.isConnected || aviso.hasAttribute("data-dm-saliendo")) return;
    const conFoco = aviso.contains(document.activeElement);
    const regreso = aviso.closest("dialog") || document.querySelector("main") || document.body;
    if (conFoco && regreso.focus) regreso.focus({ preventScroll: true }); // si no, el foco caía a <body>
    aviso.style.height = aviso.offsetHeight + "px";
    void aviso.offsetHeight; // aplica el alto fijo antes de la salida, si no la transición no tiene de dónde partir
    aviso.setAttribute("data-dm-saliendo", "");
    aviso.inert = true;
    let quitado = false;
    const quitar = () => { if (!quitado) { quitado = true; aviso.remove(); } };
    aviso.addEventListener("transitionend", (ev) => { if (ev.target === aviso && ev.propertyName === "opacity") quitar(); });
    setTimeout(quitar, SALIDA_AVISO_MS + 100);
  }

  function programar(aviso) {
    if (aviso.dataset.dmProgramado) return;
    aviso.dataset.dmProgramado = "1";
    aviso.classList.add("dm-toast");
    const tono = aviso.dataset.tono || "bien";
    aviso.dataset.tono = tono;
    const persiste = tono === "error" || tono === "aviso";
    if (!aviso.hasAttribute("role")) aviso.setAttribute("role", persiste ? "alert" : "status");
    if (!aviso.querySelector(".dm-toast-x")) {
      const x = document.createElement("button");
      x.type = "button";
      x.className = "dm-toast-x";
      x.setAttribute("aria-label", "Cerrar aviso");
      x.innerHTML = ICONO_X;
      aviso.append(x);
    }
    if (persiste) return;
    let restante = Math.max(8000, aviso.textContent.trim().length * 70);
    let inicio = 0;
    const correr = () => {
      if (temporizadores.get(aviso)) return;
      inicio = Date.now();
      temporizadores.set(aviso, setTimeout(() => cerrarAviso(aviso), restante));
    };
    const pausar = () => {
      const t = temporizadores.get(aviso);
      if (!t) return;
      clearTimeout(t);
      temporizadores.delete(aviso);
      restante = Math.max(1500, restante - (Date.now() - inicio));
    };
    aviso.addEventListener("mouseenter", pausar);
    aviso.addEventListener("focusin", pausar);
    aviso.addEventListener("mouseleave", () => { if (!aviso.contains(document.activeElement)) correr(); });
    aviso.addEventListener("focusout", (e) => { if (!aviso.contains(e.relatedTarget) && !aviso.matches(":hover")) correr(); });
    correr();
  }

  /* avisar(texto, tono = "bien" | "aviso" | "error", { accion: { texto, alPulsar } }) → el aviso. */
  function avisar(texto, tono, opciones) {
    const aviso = document.createElement("div");
    aviso.dataset.tono = tono || "bien";
    const span = document.createElement("span");
    span.className = "dm-toast-texto";
    span.textContent = texto;
    aviso.append(span);
    const accion = opciones && opciones.accion;
    if (accion) {
      const boton = document.createElement("button");
      boton.type = "button";
      boton.className = "dm-toast-accion";
      boton.textContent = accion.texto;
      boton.addEventListener("click", () => { cerrarAviso(aviso); if (accion.alPulsar) accion.alPulsar(); });
      aviso.append(boton);
    }
    contenedorAvisos().append(aviso);
    programar(aviso);
    return aviso;
  }

  const RECARGAR = { texto: "Recargar", alPulsar: () => window.location.reload() };

  document.addEventListener("click", (ev) => {
    const x = ev.target.closest && ev.target.closest(".dm-toast-x");
    if (x) cerrarAviso(x.closest(".dm-toast"));
  });

  // Otra sesión en otra pestaña (Creativo F03).
  // Una pestaña cargada como Ana sigue diciendo «Ana» aunque en otra ya haya entrado Sofía. Si una respuesta dice que
  // la atendió otra persona (X-CRM-Usuario), no se pinta: se borran los borradores ajenos y se recarga con la sesión
  // que sí es. El aviso se muestra ya recargada.
  const AVISO_TRAS_RECARGAR = "dm:aviso-tras-recargar";

  function otraSesion(quien) {
    return Boolean(quien && USUARIO && quien !== USUARIO);
  }

  function recargarConOtraSesion(quien, noSeGuardo) {
    podarBorradores((k) => !k.startsWith(PREFIJO_BORRADOR + quien + ":"));
    guardarSesion(AVISO_TRAS_RECARGAR, "Entró otra persona en otra pestaña: recargamos la página con su sesión."
      + (noSeGuardo ? " Lo último que hiciste no se guardó." : ""));
    window.location.reload();
  }

  // Peticiones.
  function textoError(estado, metodo, cabecera) {
    const guarda = (metodo || "get").toLowerCase() !== "get";
    if (!estado) return guarda ? "Sin conexión: no se guardó. Revisa tu red e inténtalo de nuevo." : "Sin conexión. Revisa tu red e inténtalo de nuevo.";
    if (cabecera && cabecera("X-CRM-Error") === "csrf") return AVISO_CSRF;
    if (estado === 403) return "No tienes permiso para esto.";
    if (estado === 404) return "Ya no existe: alguien más lo cambió o lo borró. Recarga la página.";
    if (estado >= 500) return guarda ? "Algo falló del lado del servidor y no se guardó. Inténtalo de nuevo en un momento." : "Algo falló del lado del servidor. Inténtalo de nuevo en un momento.";
    return guarda ? "No se pudo guardar. Inténtalo de nuevo." : "No se pudo cargar. Inténtalo de nuevo.";
  }

  const SE_VA = new Promise(() => {}); // la página se va: nadie debe pintar un error

  /* enviarJSON(url, { metodo, datos, cabeceras, form }) → el JSON del servidor. Solo acepta JSON 2xx sin redirección:
     fetch sigue un 302 al login y lo daba por bueno (cimejal D1). Lanza un Error con .estado y .datos (el JSON). Un 401
     guarda el borrador de `form` (o del diálogo abierto) y manda al login; HX-Redirect y otra sesión mueven la página. */
  async function enviarJSON(url, opciones) {
    opciones = opciones || {};
    const metodo = (opciones.metodo || "POST").toUpperCase();
    const cabeceras = {
      "X-Requested-With": "XMLHttpRequest",
      "Accept": "application/json",
      ...(metodo === "GET" ? {} : { "X-CSRFToken": csrf() }),
      ...(opciones.cabeceras || {}),
    };
    let resp;
    try {
      resp = await fetch(url, { method: metodo, headers: cabeceras, body: opciones.datos, credentials: "same-origin" });
    } catch (e) {
      throw Object.assign(new Error(textoError(0, metodo)), { estado: 0, datos: {} });
    }
    const quien = resp.headers.get("X-CRM-Usuario");
    if (otraSesion(quien)) {
      recargarConOtraSesion(quien, metodo !== "GET");
      return SE_VA;
    }
    let datos = null;
    if ((resp.headers.get("Content-Type") || "").includes("application/json")) {
      try { datos = await resp.json(); } catch (e) { datos = null; }
    }
    if (resp.status === 401) {
      interno.sesionVencida(datos || {}, opciones.form);
      return SE_VA;
    }
    const destino = resp.headers.get("HX-Redirect");
    if (destino && propia(destino)) {
      window.location.assign(destino);
      return SE_VA;
    }
    if (!resp.ok || resp.redirected || !datos) {
      const texto = (datos && datos.error) || (resp.redirected ? "El servidor respondió algo inesperado. Recarga la página e inténtalo de nuevo." : textoError(resp.status, metodo, (n) => resp.headers.get(n)));
      throw Object.assign(new Error(texto), { estado: resp.status, datos: datos || {}, csrf: resp.headers.get("X-CRM-Error") === "csrf" });
    }
    return datos;
  }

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
    const hechos = (raiz.getAttribute("data-dm-listo") || "").split(" ").filter(Boolean);
    if (hechos.indexOf(nombre) < 0) raiz.setAttribute("data-dm-listo", hechos.concat(nombre).join(" "));
  }

  // Arranque: cada archivo pone su parte con alCargar, en el orden de carga. Corre después de los scripts de cada
  // página (también defer), que pueden escuchar los change de sus campos.
  function alCargar(fn) {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", fn);
    else fn();
  }

  Object.assign(interno, {
    USUARIO, guardarSesion, leerSesion, clavesDeSesion, PREFIJO_BORRADOR, podarBorradores, csrf, propia, nuevoId,
    dialogoArriba, contenedorAvisos, programar, avisar, RECARGAR, otraSesion, recargarConOtraSesion, textoError,
    enviarJSON, alCargar, arrancar,
  });
  window.djangomUi = { avisar, enviarJSON, csrf, _: interno };

  alCargar(() => {
    const plantilla = document.getElementById("dm-avisos-servidor");
    const trasRecargar = leerSesion(AVISO_TRAS_RECARGAR);
    guardarSesion(AVISO_TRAS_RECARGAR, null);
    // Entran un momento después de cargar: una región viva que ya trae texto al cargar no se anuncia.
    setTimeout(() => {
      if (plantilla && plantilla.content) {
        [...plantilla.content.children].forEach((el) => {
          const aviso = document.importNode(el, true);
          contenedorAvisos().append(aviso);
          programar(aviso);
        });
      }
      if (trasRecargar) avisar(trasRecargar, "aviso");
    }, 250);
  });
  arrancar("ui/nucleo", document.documentElement);
})();
