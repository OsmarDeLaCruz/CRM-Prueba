/* Lienzo de firma de djangom.firmas (templates/djangom/firmas/widget.html). Dibuja con pointer events (dedo, pluma y
   mouse) y escribe en el campo oculto el JSON del trazo normalizado al lienzo y la hora del teléfono (ver trazo.py).
   No hace fetch: el formulario se envía como cualquier otro, así que un módulo que encola envíos sin conexión lo manda
   cuando vuelva la señal, y sin señal el lienzo sigue funcionando.
   Se carga con defer desde {% firma_campo %}; cargarlo dos veces no hace nada. Para raíces que llegan después (htmx),
   window.djangomFirma.todas().
   Valida antes de enviar lo mismo que el servidor (trazo.py): mínimo y máximo de puntos (data-dm-firma-min y -max) y
   máximo de trazos (data-dm-firma-max-trazos), porque una firma encolada sin señal que el servidor rechaza al subir ya
   no tiene quien la corrija. Si otro módulo escribe el campo oculto (djangom.sinconexion al corregir un pendiente) y
   despacha `change` o `input`, el lienzo se redibuja desde ese valor. */
(function () {
  var NOMBRE = "firmas/firma";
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
  if (window.djangomFirma) return;

  var T_MAXIMO = 30 * 60 * 1000;

  function redondo(n) {
    return Math.round(Math.min(1, Math.max(0, n)) * 10000) / 10000;
  }

  function preparar(raiz) {
    if (raiz.dmFirma) return;
    var lienzo = raiz.querySelector("canvas[data-dm-firma-lienzo]");
    var valor = raiz.querySelector("input[data-dm-firma-valor]");
    var estado = raiz.querySelector("[data-dm-firma-estado]");
    var deshacer = raiz.querySelector("button[data-dm-firma-deshacer]");
    var borrar = raiz.querySelector("button[data-dm-firma-borrar]");
    if (!lienzo || !valor || !deshacer || !borrar) throw new Error("widget de firma incompleto");
    var maximo = parseInt(raiz.getAttribute("data-dm-firma-max"), 10) || 4000;
    var minimo = parseInt(raiz.getAttribute("data-dm-firma-min"), 10) || 5;
    var maxTrazos = parseInt(raiz.getAttribute("data-dm-firma-max-trazos"), 10) || 100;
    var campo = raiz.closest(".dm-firma-campo");
    var ctx = lienzo.getContext("2d");
    var trazos = [];
    var proporcion = null;
    var capturada = null;
    var ubicacion = null;
    var pidioUbicacion = false;
    var actual = null;
    // Un solo puntero dibuja a la vez: una palma o un segundo dedo mezclarían sus puntos en el trazo activo y
    // levantarlos lo cortaría. Los demás se ignoran hasta que el activo se levanta o se cancela.
    var activo = null;
    var inicio = 0;
    var escrito = null; // lo último que escribió el lienzo: su propio `change` no lo vuelve a leer

    // El estado sale del campo oculto: al arrancar (el formulario vuelve del servidor con el trazo) y cuando otro módulo
    // lo rellena después. Un valor que no se entiende deja el lienzo en blanco.
    function leer() {
      trazos = [];
      proporcion = capturada = ubicacion = null;
      if (!valor.value) return;
      try {
        var previo = JSON.parse(valor.value);
        if (previo && Array.isArray(previo.trazos)) {
          trazos = previo.trazos.filter(function (t) { return Array.isArray(t) && t.length; });
          proporcion = previo.proporcion || null;
          capturada = previo.capturada_en || null;
          ubicacion = previo.ubicacion || null;
          return;
        }
      } catch (e) {}
      valor.value = "";
    }
    leer();

    function total() {
      return trazos.reduce(function (n, t) { return n + t.length; }, 0);
    }

    function estilo() {
      var escala = window.devicePixelRatio || 1;
      ctx.lineWidth = 2.5 * escala;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.strokeStyle = getComputedStyle(lienzo).color;
    }

    function dibujar() {
      var w = lienzo.width, h = lienzo.height;
      ctx.clearRect(0, 0, w, h);
      estilo();
      trazos.forEach(function (t) {
        ctx.beginPath();
        ctx.moveTo(t[0][0] * w, t[0][1] * h);
        if (t.length === 1) ctx.lineTo(t[0][0] * w + 0.1, t[0][1] * h);
        for (var i = 1; i < t.length; i++) ctx.lineTo(t[i][0] * w, t[i][1] * h);
        ctx.stroke();
      });
    }

    function medir() {
      var r = lienzo.getBoundingClientRect();
      var escala = window.devicePixelRatio || 1;
      var w = Math.max(1, Math.round(r.width * escala)), h = Math.max(1, Math.round(r.height * escala));
      if (lienzo.width !== w || lienzo.height !== h) {
        lienzo.width = w;
        lienzo.height = h;
      }
      dibujar();
    }

    function reflejar() {
      var hay = trazos.length > 0;
      deshacer.disabled = !hay;
      borrar.disabled = !hay;
      raiz.classList.toggle("dm-firmado", hay);
      estado.textContent = hay ? "Firma capturada." : "Sin firma.";
    }

    function escribir() {
      if (!trazos.length) {
        valor.value = "";
      } else {
        var datos = { v: 1, proporcion: proporcion, trazos: trazos, capturada_en: capturada };
        if (ubicacion) datos.ubicacion = ubicacion;
        valor.value = JSON.stringify(datos);
      }
      escrito = valor.value;
      reflejar();
      valor.dispatchEvent(new Event("change", { bubbles: true }));
    }

    function desdeFuera() {
      if (valor.value === escrito) return;
      actual = null;
      activo = null;
      leer();
      escrito = valor.value;
      dibujar();
      reflejar();
    }
    valor.addEventListener("change", desdeFuera);
    valor.addEventListener("input", desdeFuera);

    function pedirUbicacion() {
      if (pidioUbicacion || !raiz.hasAttribute("data-dm-firma-ubicacion") || !navigator.geolocation) return;
      pidioUbicacion = true;
      navigator.geolocation.getCurrentPosition(
        function (p) {
          ubicacion = { lat: p.coords.latitude, lng: p.coords.longitude, precision: p.coords.accuracy };
          if (trazos.length) escribir();
        },
        function () {},
        { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 }
      );
    }

    function punto(e) {
      var r = lienzo.getBoundingClientRect();
      var t = Math.min(T_MAXIMO, Math.max(0, Math.round(performance.now() - inicio)));
      return [redondo((e.clientX - r.left) / r.width), redondo((e.clientY - r.top) / r.height), t];
    }

    function segmento(a, b) {
      var w = lienzo.width, h = lienzo.height;
      estilo();
      ctx.beginPath();
      ctx.moveTo(a[0] * w, a[1] * h);
      ctx.lineTo(b[0] * w + (a === b ? 0.1 : 0), b[1] * h);
      ctx.stroke();
    }

    lienzo.addEventListener("pointerdown", function (e) {
      if (actual) {
        if (e.pointerId !== activo) e.preventDefault();
        return;
      }
      if (e.pointerType === "mouse" && e.button !== 0) return;
      if (total() >= maximo || trazos.length >= maxTrazos) {
        estado.textContent = "La firma ya no admite más trazos: bórrala o deshaz el último.";
        return;
      }
      e.preventDefault();
      if (lienzo.setPointerCapture) lienzo.setPointerCapture(e.pointerId);
      if (!trazos.length) {
        var r = lienzo.getBoundingClientRect();
        inicio = performance.now();
        proporcion = Math.round(Math.min(10, Math.max(0.2, r.width / r.height)) * 10000) / 10000;
      }
      activo = e.pointerId;
      // El marco rojo del error del servidor dura hasta que se vuelve a firmar.
      if (campo) campo.removeAttribute("data-error");
      actual = [punto(e)];
      trazos.push(actual);
      segmento(actual[0], actual[0]);
      pedirUbicacion();
    });

    lienzo.addEventListener("pointermove", function (e) {
      if (!actual || e.pointerId !== activo) return;
      e.preventDefault();
      var eventos = e.getCoalescedEvents ? e.getCoalescedEvents() : [];
      if (!eventos.length) eventos = [e];
      eventos.forEach(function (ev) {
        if (total() >= maximo) return;
        var nuevo = punto(ev);
        segmento(actual[actual.length - 1], nuevo);
        actual.push(nuevo);
      });
    });

    function terminar(e) {
      if (!actual || e.pointerId !== activo) return;
      actual = null;
      activo = null;
      capturada = new Date().toISOString();
      escribir();
    }
    lienzo.addEventListener("pointerup", terminar);
    lienzo.addEventListener("pointercancel", terminar);
    lienzo.addEventListener("lostpointercapture", terminar);

    deshacer.addEventListener("click", function () {
      trazos.pop();
      if (!trazos.length) proporcion = null;
      dibujar();
      escribir();
    });
    borrar.addEventListener("click", function () {
      trazos = [];
      proporcion = null;
      dibujar();
      escribir();
      lienzo.focus();
    });
    lienzo.addEventListener("keydown", function (e) {
      if ((e.ctrlKey || e.metaKey) && (e.key === "z" || e.key === "Z") && trazos.length) {
        e.preventDefault();
        deshacer.click();
      }
    });

    var form = valor.form;
    if (form) {
      // Una firma que el servidor rechazaría no sale: el aviso queda junto al lienzo. `submit` cubre el envío normal y
      // el de data-dm-form; `djangom:validar` el de djangom.sinconexion, que corta el submit en window antes de llegar
      // aquí. Las reglas son las de trazo.py: vacía solo si no es obligatoria, de `minimo` a `maximo` puntos y hasta
      // `maxTrazos` trazos.
      var validar = function (e) {
        var n = total(), aviso = null;
        if (!trazos.length) {
          if (valor.required) aviso = "Falta la firma: dibújala en el recuadro.";
        } else if (n < minimo) {
          aviso = "La firma es muy corta: dibújala completa en el recuadro.";
        } else if (n > maximo || trazos.length > maxTrazos) {
          aviso = "La firma tiene demasiados trazos: bórrala y vuelve a firmar.";
        }
        if (aviso) {
          e.preventDefault();
          estado.textContent = aviso;
          lienzo.focus();
        }
      };
      form.addEventListener("submit", validar, true);
      form.addEventListener("djangom:validar", validar);
      form.addEventListener("reset", function () {
        trazos = [];
        proporcion = null;
        setTimeout(function () { dibujar(); escribir(); }, 0);
      });
    }

    if (window.ResizeObserver) new ResizeObserver(medir).observe(lienzo);
    else window.addEventListener("resize", medir);
    medir();
    escribir();
    raiz.dmFirma = true;
  }

  function todas() {
    document.querySelectorAll("[data-dm-firma]").forEach(function (raiz) { arrancar(NOMBRE, raiz, preparar); });
    arrancar(NOMBRE, document.documentElement);
  }

  window.djangomFirma = { todas: todas };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", todas);
  else todas();
})();
