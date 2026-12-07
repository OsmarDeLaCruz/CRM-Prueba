// El botón de Embedded Signup: abre la ventana de Meta, junta lo que devuelve y lo manda al servidor. Meta entrega el código
// y los ids por dos caminos sin orden fijo, y el código dura 30 segundos: se espera poco al que falte. Nada de esto se escribe
// en la consola, y el servidor no le cree al navegador: lo comprueba con Meta.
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
  arrancar("meta/alta", document.documentElement);
  var raiz = document.querySelector("[data-meta-alta]");
  if (!raiz) return;
  var form = raiz.querySelector("form");
  var boton = raiz.querySelector("[data-meta-alta-boton]");
  var aviso = raiz.querySelector("[data-meta-alta-aviso]");
  var ESPERA_MS = 8000;
  var codigo = "";
  var sesion = null;
  var enviado = false;
  var espera = null;

  function decir(texto) { aviso.textContent = texto; }

  // El ejemplo de Meta usa endsWith("facebook.com"), que también deja pasar «otrofacebook.com».
  function esDeMeta(origen) {
    try {
      var url = new URL(origen);
      return url.protocol === "https:" && (url.hostname === "facebook.com" || url.hostname.slice(-13) === ".facebook.com");
    } catch (error) {
      return false;
    }
  }

  function enviar() {
    if (enviado || !codigo || !sesion) return;
    enviado = true;
    clearTimeout(espera);
    decir("Conectando el número…");
    form.elements.code.value = codigo;
    form.elements.waba_id.value = sesion.waba_id || "";
    form.elements.phone_number_id.value = sesion.phone_number_id || "";
    form.elements.business_id.value = sesion.business_id || "";
    form.elements.evento.value = sesion.evento;
    form.submit();
  }

  window.addEventListener("message", function (evento) {
    if (!esDeMeta(evento.origin)) return;
    var datos;
    try {
      datos = JSON.parse(evento.data);
    } catch (error) {
      return;
    }
    if (!datos || datos.type !== "WA_EMBEDDED_SIGNUP") return;
    var detalle = datos.data || {};
    if (datos.event === "CANCEL") {
      decir("Se canceló el flujo de Meta.");
    } else if (datos.event === "ERROR") {
      decir("Meta reportó un error: " + (detalle.error_message || "sin detalle") + (detalle.session_id ? " (sesión " + detalle.session_id + ")" : ""));
    } else if (String(datos.event).indexOf("FINISH") === 0) {
      sesion = { waba_id: detalle.waba_id, phone_number_id: detalle.phone_number_id, business_id: detalle.business_id, evento: datos.event };
      enviar();
    }
  });

  function alVolver(respuesta) {
    var dado = respuesta && respuesta.authResponse && respuesta.authResponse.code;
    if (!dado) {
      decir(sesion ? "Meta solo entrega el código con «Finish». Vuelve a abrir el flujo y termina con ese botón." : "No se completó el flujo de Meta.");
      return;
    }
    codigo = dado;
    decir("Esperando los datos de Meta…");
    espera = setTimeout(function () {
      if (!enviado) decir("Meta no mandó el número y la cuenta. Vuelve a abrir el flujo.");
    }, ESPERA_MS);
    enviar();
  }

  boton.addEventListener("click", function () {
    decir("Sigue los pasos en la ventana de Meta.");
    window.FB.login(alVolver, {
      config_id: raiz.dataset.config,
      response_type: "code",
      override_default_response_type: true,
      extras: { setup: {} }
    });
  });

  // Enter en el campo del PIN no debe mandar el formulario sin código.
  form.addEventListener("submit", function (evento) { evento.preventDefault(); });

  // Se carga aquí y no con una etiqueta en la plantilla: `fbAsyncInit` tiene que existir antes de que corra el SDK.
  window.fbAsyncInit = function () {
    window.FB.init({ appId: raiz.dataset.app, autoLogAppEvents: true, xfbml: true, version: raiz.dataset.version });
    boton.disabled = false;
    decir("");
  };
  var sdk = document.createElement("script");
  sdk.src = raiz.dataset.sdk;
  sdk.async = true;
  sdk.defer = true;
  sdk.crossOrigin = "anonymous";
  sdk.addEventListener("error", function () { decir("No se pudo cargar el SDK de Facebook. Revisa si algo lo bloquea."); });
  document.head.appendChild(sdk);
  arrancar("meta/alta", raiz);
}());
