/* Widget de chat de djangom.canal_web, sin dependencias y sin marca.

   <script src="https://crm/static/djangom/canal_web/widget.js" data-api="https://crm/canal-web/<clave>/" defer></script>

   Funciona bajo una CSP estricta del sitio, con solo el origen del CRM en script-src y connect-src: nada de eval ni de
   estilos en línea. El CSS entra por una hoja construida (adoptedStyleSheets), que CSP no bloquea, y los colores por
   style.setProperty. Dentro de un Shadow DOM cerrado, para que el CSS del sitio y el de aquí no se pisen.

   Todo texto se pinta con textContent: lo que escribe un visitante o un agente nunca se interpreta como HTML. */
(function () {
  "use strict";

  var guion = document.currentScript;
  if (!guion || !guion.dataset.api) return;
  var dat = guion.dataset;
  var API = dat.api.replace(/\/?$/, "/");
  var LLAVE = "dm-canal-web:" + API;

  var CSS = [
    ":host{all:initial;--dm-cw-acento:#1f2937;--dm-cw-sobre-acento:#fff;--dm-cw-fondo:#fff;--dm-cw-texto:#111827;",
    "--dm-cw-tenue:#4b5563;--dm-cw-borde:#d1d5db;--dm-cw-burbuja:#f3f4f6}",
    "*{box-sizing:border-box;font:14px/1.45 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}",
    "[hidden]{display:none!important}",
    "button,input,textarea{color:inherit}",
    ":focus-visible{outline:2px solid var(--dm-cw-acento);outline-offset:2px}",
    ".lanzador{position:fixed;bottom:16px;right:16px;z-index:2147483000;min-height:44px;padding:0 18px;border:0;",
    "border-radius:22px;background:var(--dm-cw-acento);color:var(--dm-cw-sobre-acento);cursor:pointer;",
    "box-shadow:0 2px 10px rgba(0,0,0,.25)}",
    ".panel{position:fixed;bottom:72px;right:16px;z-index:2147483000;display:flex;flex-direction:column;width:360px;",
    "height:min(560px,calc(100vh - 88px));background:var(--dm-cw-fondo);color:var(--dm-cw-texto);",
    "border:1px solid var(--dm-cw-borde);border-radius:12px;overflow:hidden;box-shadow:0 8px 30px rgba(0,0,0,.2)}",
    ":host([data-posicion=izquierda]) .lanzador,:host([data-posicion=izquierda]) .panel{right:auto;left:16px}",
    ".cabeza{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 8px 8px 14px;",
    "background:var(--dm-cw-acento);color:var(--dm-cw-sobre-acento)}",
    ".titulo{font-weight:600;overflow-wrap:anywhere}",
    ".cerrar{flex:none;min-height:44px;min-width:44px;padding:0 10px;border:0;background:none;color:inherit;cursor:pointer}",
    ".log{flex:1;min-height:0;overflow-y:auto;display:flex;flex-direction:column;gap:8px;margin:0;padding:12px;list-style:none}",
    ".burbuja{max-width:85%;padding:8px 10px;border-radius:10px;background:var(--dm-cw-burbuja);align-self:flex-start;",
    "white-space:pre-wrap;overflow-wrap:anywhere}",
    ".burbuja[data-de=visitante]{align-self:flex-end;background:var(--dm-cw-acento);color:var(--dm-cw-sobre-acento)}",
    ".archivo{display:block;min-height:44px;width:100%;margin-top:4px;padding:4px 8px;text-align:left;cursor:pointer;",
    "overflow-wrap:anywhere;background:var(--dm-cw-fondo);color:var(--dm-cw-texto);border:1px solid var(--dm-cw-borde);border-radius:8px}",
    ".aviso{margin:0;padding:6px 12px;color:var(--dm-cw-tenue)}",
    ".form{display:flex;flex-direction:column;gap:6px;padding:8px;border-top:1px solid var(--dm-cw-borde)}",
    ".campo{width:100%;padding:8px;border:1px solid var(--dm-cw-borde);border-radius:8px;background:var(--dm-cw-fondo);",
    "color:var(--dm-cw-texto);font-size:16px}",
    "textarea.campo{resize:none;height:64px}",
    ".fila{display:flex;gap:6px;justify-content:flex-end}",
    ".boton{min-height:44px;padding:0 14px;border:1px solid var(--dm-cw-borde);border-radius:8px;cursor:pointer;",
    "background:var(--dm-cw-fondo);color:var(--dm-cw-texto)}",
    ".boton.primario{border-color:var(--dm-cw-acento);background:var(--dm-cw-acento);color:var(--dm-cw-sobre-acento)}",
    ".boton:disabled{opacity:.6;cursor:default}",
    ".oculta{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}",
    "@media (max-width:480px){.panel{inset:0;width:100%;height:100%;border:0;border-radius:0}",
    ":host([data-abierto]) .lanzador{display:none}}",
  ].join("");

  function el(etiqueta, propiedades) {
    var nodo = document.createElement(etiqueta);
    Object.keys(propiedades || {}).forEach(function (k) {
      nodo[k] = propiedades[k];
    });
    for (var i = 2; i < arguments.length; i++) nodo.appendChild(arguments[i]);
    return nodo;
  }

  function nuevaClave() {
    return (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + String(Math.random()).slice(2)).replace(/\./g, "");
  }

  function guardada() {
    try {
      return localStorage.getItem(LLAVE) || "";
    } catch (_) {
      return "";
    }
  }

  function guardar(valor) {
    try {
      if (valor) localStorage.setItem(LLAVE, valor);
      else localStorage.removeItem(LLAVE);
    } catch (_) {
      /* Sin almacenamiento la conversación dura lo que dure la página. */
    }
  }

  var ficha = guardada();
  var opciones = null;
  var cursor = 0;
  var pintados = {};
  var abierto = false;
  var temporizador = null;
  var pausaHasta = 0;
  var enviando = false;
  var claveEnCurso = "";
  var textoEnCurso = null;
  var avisoDeLectura = false;
  var sesionEnCurso = null;

  var ERROR_GENERAL = dat.textoError || "No se pudo completar. Intenta de nuevo.";

  var host = el("div", {});
  host.setAttribute("data-dm-canal-web", "");
  if (dat.posicion === "izquierda") host.setAttribute("data-posicion", "izquierda");
  if (dat.color) host.style.setProperty("--dm-cw-acento", dat.color);
  if (dat.colorTexto) host.style.setProperty("--dm-cw-sobre-acento", dat.colorTexto);
  var raiz = host.attachShadow({ mode: "closed" });
  var hoja = new CSSStyleSheet();
  hoja.replaceSync(CSS);
  raiz.adoptedStyleSheets = [hoja];

  var titulo = dat.titulo || "Chat";
  var lanzador = el("button", { type: "button", className: "lanzador", textContent: dat.textoBoton || "Chat" });
  lanzador.setAttribute("aria-expanded", "false");
  var cerrar = el("button", { type: "button", className: "cerrar", textContent: dat.textoCerrar || "Cerrar" });
  var cabeza = el("div", { className: "cabeza" }, el("div", { className: "titulo", textContent: titulo }), cerrar);
  var log = el("ol", { className: "log" });
  log.setAttribute("role", "log");
  log.setAttribute("aria-live", "polite");
  var aviso = el("p", { className: "aviso", hidden: true });
  aviso.setAttribute("role", "status");

  var ETIQUETA_MENSAJE = dat.textoMensaje || "Escribe tu mensaje";
  var ETIQUETA_CORREO = dat.textoCorreo || "Tu correo (opcional)";
  var entradaTexto = el("textarea", { className: "campo", placeholder: ETIQUETA_MENSAJE });
  entradaTexto.setAttribute("aria-label", ETIQUETA_MENSAJE);
  var entradaCorreo = el("input", {
    type: "email", className: "campo", placeholder: ETIQUETA_CORREO, autocomplete: "email",
    hidden: !("pideCorreo" in dat),
  });
  entradaCorreo.setAttribute("aria-label", ETIQUETA_CORREO);
  var entradaArchivo = el("input", { type: "file", className: "oculta", tabIndex: -1 });
  entradaArchivo.setAttribute("aria-hidden", "true");
  var botonArchivo = el("button", {
    type: "button", className: "boton", textContent: dat.textoArchivo || "Archivo", hidden: true,
  });
  var botonEnviar = el("button", { type: "submit", className: "boton primario", textContent: dat.textoEnviar || "Enviar" });
  var form = el("form", { className: "form" }, entradaCorreo, entradaTexto, entradaArchivo,
    el("div", { className: "fila" }, botonArchivo, botonEnviar));
  var panel = el("div", { className: "panel", hidden: true }, cabeza, log, aviso, form);
  panel.setAttribute("role", "dialog");
  panel.setAttribute("aria-label", titulo);
  raiz.appendChild(lanzador);
  raiz.appendChild(panel);
  (document.body || document.documentElement).appendChild(host);

  if (dat.bienvenida) {
    log.appendChild(el("li", { className: "burbuja", textContent: dat.bienvenida }));
  }

  /* Un sondeo bueno solo borra el aviso de una lectura fallida: el de un envío se queda hasta el siguiente envío. */
  function avisar(texto, deLectura) {
    aviso.textContent = texto || "";
    aviso.hidden = !texto;
    avisoDeLectura = Boolean(texto && deLectura);
  }

  function descargar(archivo) {
    pedir("archivo/" + encodeURIComponent(archivo.id) + "/", {}).then(function (r) {
      if (!r.ok) throw new Error(String(r.status));
      return r.blob();
    }).then(function (datos) {
      var url = URL.createObjectURL(datos);
      var enlace = el("a", { href: url, download: archivo.nombre });
      enlace.click();
      setTimeout(function () { URL.revokeObjectURL(url); }, 10000);
    }).catch(function () {
      avisar(ERROR_GENERAL);
    });
  }

  function pintar(mensaje) {
    cursor = Math.max(cursor, mensaje.id);
    if (pintados[mensaje.id]) return;
    pintados[mensaje.id] = true;
    var burbuja = el("li", { className: "burbuja" });
    burbuja.dataset.de = mensaje.de === "visitante" ? "visitante" : "equipo";
    if (mensaje.cuerpo) burbuja.appendChild(document.createTextNode(mensaje.cuerpo));
    (mensaje.archivos || []).forEach(function (archivo) {
      var boton = el("button", { type: "button", className: "archivo", textContent: archivo.nombre });
      boton.addEventListener("click", function () { descargar(archivo); });
      burbuja.appendChild(boton);
    });
    var alFondo = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    log.appendChild(burbuja);
    if (alFondo || mensaje.de === "visitante") log.scrollTop = log.scrollHeight;
  }

  function pedir(ruta, config) {
    var encabezados = Object.assign({}, config.headers || {});
    if (ficha) encabezados.Authorization = "Bearer " + ficha;
    return fetch(API + ruta, {
      method: config.method || "GET", body: config.body, headers: encabezados, mode: "cors", credentials: "omit",
      cache: "no-store", referrerPolicy: "no-referrer",
    }).then(function (respuesta) {
      if (respuesta.status === 429) {
        pausaHasta = Date.now() + (Number(respuesta.headers.get("Retry-After")) || 30) * 1000;
      }
      return respuesta;
    });
  }

  /* Sin ficha es otro visitante: lo que se ve de la conversación anterior ya no es suyo. */
  function olvidarSesion() {
    ficha = "";
    guardar("");
    opciones = null;
    cursor = 0;
    pintados = {};
    log.querySelectorAll("[data-de]").forEach(function (nodo) { nodo.remove(); });
  }

  /* Una sola a la vez: el sondeo y un envío que arrancan juntos pedirían dos fichas, dos visitantes distintos, y el
     mensaje quedaría con la ficha que se pierde. */
  function abrirSesion() {
    if (!sesionEnCurso) {
      sesionEnCurso = pedirSesion().finally(function () { sesionEnCurso = null; });
    }
    return sesionEnCurso;
  }

  function pedirSesion() {
    ficha = ficha || guardada();
    return pedir("abrir/", { method: "POST" }).then(function (r) {
      if (r.status === 401 && ficha) {
        olvidarSesion();
        return pedirSesion();
      }
      if (!r.ok) throw r;
      return r.json().then(function (datos) {
        ficha = datos.token;
        guardar(ficha);
        opciones = datos.opciones;
        botonArchivo.hidden = !opciones.adjuntos;
        entradaArchivo.accept = (opciones.extensiones || []).map(function (e) { return "." + e; }).join(",");
        entradaTexto.maxLength = opciones.max_caracteres;
      });
    });
  }

  /* Una ficha que venció a media página: la sesión se vuelve a abrir una vez y la petición se repite. */
  function conSesion(hacer) {
    return (opciones ? Promise.resolve() : abrirSesion()).then(hacer).then(function (r) {
      if (r.status !== 401) return r;
      olvidarSesion();
      return abrirSesion().then(hacer);
    });
  }

  function leer() {
    return conSesion(function () {
      return pedir("mensajes/?desde=" + cursor, {});
    }).then(function (r) {
      if (!r.ok) throw r;
      return r.json();
    }).then(function (datos) {
      datos.mensajes.forEach(pintar);
      if (avisoDeLectura) avisar("");
    });
  }

  function programar() {
    clearTimeout(temporizador);
    if (!abierto || document.visibilityState !== "visible") return;
    var espera = Math.max(((opciones && opciones.sondeo_segundos) || 4) * 1000, pausaHasta - Date.now());
    temporizador = setTimeout(function () {
      leer().catch(function () { /* El siguiente sondeo vuelve a intentar. */ }).then(programar);
    }, espera);
  }

  function mostrarFalla(respuesta, deLectura) {
    if (respuesta && respuesta.status === 403) {
      avisar(dat.textoNoDisponible || "El chat no está disponible en este sitio.", deLectura);
      return Promise.resolve();
    }
    if (respuesta && typeof respuesta.json === "function") {
      return respuesta.json().then(function (datos) {
        avisar(datos.mensaje || ERROR_GENERAL, deLectura);
      }, function () {
        avisar(ERROR_GENERAL, deLectura);
      });
    }
    avisar(ERROR_GENERAL, deLectura);
    return Promise.resolve();
  }

  function alternar(valor) {
    abierto = valor;
    panel.hidden = !valor;
    lanzador.setAttribute("aria-expanded", String(valor));
    if (valor) host.setAttribute("data-abierto", "");
    else host.removeAttribute("data-abierto");
    if (!valor) {
      clearTimeout(temporizador);
      lanzador.focus();
      return;
    }
    entradaTexto.focus();
    leer().catch(function (r) { return mostrarFalla(r, true); }).then(programar);
  }

  function terminarEnvio(respuesta) {
    if (!respuesta.ok) throw respuesta;
    return respuesta.json().then(function (datos) {
      pintar(datos.mensaje);
      avisar("");
    });
  }

  function mandarTexto() {
    var texto = entradaTexto.value.trim();
    if (!texto || enviando) return;
    /* La misma clave mientras el texto no cambie: si se perdió la respuesta, reintentar no lo duplica. */
    if (texto !== textoEnCurso) {
      textoEnCurso = texto;
      claveEnCurso = nuevaClave();
    }
    enviando = true;
    botonEnviar.disabled = true;
    conSesion(function () {
      return pedir("enviar/", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ texto: texto, correo: entradaCorreo.hidden ? "" : entradaCorreo.value, clave: claveEnCurso }),
      });
    }).then(terminarEnvio).then(function () {
      entradaTexto.value = "";
      textoEnCurso = null;
      if (entradaCorreo.value) entradaCorreo.hidden = true;
    }).catch(mostrarFalla).then(function () {
      enviando = false;
      botonEnviar.disabled = false;
    });
  }

  function mandarArchivo() {
    var archivo = entradaArchivo.files[0];
    if (!archivo || enviando) return;
    entradaArchivo.value = "";
    if (opciones && archivo.size > opciones.max_bytes_archivo) {
      avisar(ERROR_GENERAL);
      return;
    }
    enviando = true;
    botonArchivo.disabled = true;
    var clave = nuevaClave();
    conSesion(function () {
      var datos = new FormData();
      datos.append("archivo", archivo);
      datos.append("clave", clave);
      return pedir("archivo/", { method: "POST", body: datos });
    }).then(terminarEnvio).catch(mostrarFalla).then(function () {
      enviando = false;
      botonArchivo.disabled = false;
    });
  }

  lanzador.addEventListener("click", function () { alternar(!abierto); });
  cerrar.addEventListener("click", function () { alternar(false); });
  panel.addEventListener("keydown", function (e) {
    if (e.key === "Escape") alternar(false);
  });
  botonArchivo.addEventListener("click", function () { entradaArchivo.click(); });
  entradaArchivo.addEventListener("change", mandarArchivo);
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    mandarTexto();
  });
  entradaTexto.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      mandarTexto();
    }
  });
  document.addEventListener("visibilitychange", programar);
})();
