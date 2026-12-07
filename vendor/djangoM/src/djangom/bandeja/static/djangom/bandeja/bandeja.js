// Pantallas de referencia: al cambiar algo, repinta la región marcada con data-bandeja-region sin tocar lo que se escribe.
// EventSource si la página lo permite; si no, o si falla seguido, sondeo.
(function () {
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
  arrancar("bandeja/bandeja", document.documentElement);
  const raiz = document.querySelector("[data-bandeja-cambios]");
  if (!raiz) return;
  const region = document.querySelector("[data-bandeja-region]");
  arrancar("bandeja/bandeja", raiz);
  const conversacion = raiz.dataset.bandejaConversacion;
  let cursor = Number(raiz.dataset.bandejaCursor || 0);

  // Dos cambios seguidos lanzan dos repintados: se pinta la respuesta si es de un pedido más nuevo que lo ya pintado,
  // para que uno lento no deje lo viejo encima. Si falla el más nuevo, el cursor ya avanzó y ningún cambio lo volvería a
  // pedir: se reintenta, con un solo reintento pendiente a la vez y espera que se duplica (3 s, 6, 12… hasta 60 s).
  // Con la sesión vencida no se pinta nada: djangoM responde 204 con HX-Redirect y otro login redirige a su página de
  // entrada. No se navega solo, para no perder lo que se está escribiendo: se avisa una vez, fuera de la región, con un
  // enlace que abre el login en pestaña nueva (con next de vuelta aquí). Esta pestaña conserva el compositor intacto; el
  // aviso se quita cuando un repintado sale bien (el reintento con backoff, el SSE, el sondeo o volver a esta pestaña).
  const REINTENTO_MS = 3000;
  const REINTENTO_TOPE_MS = 60000;
  let pedido = 0;
  let pintado = 0;
  let reintento = null;
  let fallasRepintado = 0;
  let aviso = null;

  function sinSesion(respuesta) {
    return respuesta.redirected || respuesta.status === 204 || respuesta.headers.has("HX-Redirect");
  }

  function urlDeEntrada(respuesta) {
    const cabecera = respuesta.headers.get("HX-Redirect");
    let url = null;
    try {
      url = new URL(cabecera || (respuesta.redirected ? respuesta.url : "/"), location.href);
    } catch (error) {
      url = null;
    }
    if (!url || url.origin !== location.origin) url = new URL("/", location.href);
    if (!url.searchParams.has("next")) url.searchParams.set("next", location.pathname + location.search);
    return url.href;
  }

  // El contenedor role="status" entra vacío y el texto un momento después: una región viva que ya trae texto al
  // insertarse no se anuncia. No toma el foco.
  function avisarSinSesion(respuesta) {
    if (aviso) return;
    aviso = document.createElement("div");
    aviso.className = "dm-bandeja-aviso";
    aviso.setAttribute("role", "status");
    const lugar = region.closest("section") || region;
    lugar.parentNode.insertBefore(aviso, lugar);
    const enlace = document.createElement("a");
    enlace.href = urlDeEntrada(respuesta);
    enlace.target = "_blank";
    enlace.rel = "noopener";
    enlace.textContent = "Entrar en otra pestaña";
    setTimeout(() => {
      if (!aviso) return;
      aviso.append("Tu sesión venció y la conversación dejó de actualizarse. Lo que escribiste sigue aquí. ", enlace, ".");
    }, 100);
  }

  function quitarAviso() {
    if (!aviso) return;
    aviso.remove();
    aviso = null;
  }
  // Al volver de entrar en la otra pestaña no se espera al reintento.
  window.addEventListener("focus", () => {
    if (aviso) repintar();
  });

  async function repintar() {
    if (!region) return;
    const este = ++pedido;
    try {
      const respuesta = await fetch(location.href, { headers: { "HX-Request": "true" } });
      const vencida = sinSesion(respuesta);
      if (vencida) avisarSinSesion(respuesta);
      if (!respuesta.ok || vencida) throw new Error(`HTTP ${respuesta.status}`);
      const html = await respuesta.text();
      // Solo la respuesta del pedido más nuevo cancela el reintento: una vieja que llega bien después de que el más
      // nuevo falló trae un estado anterior a ese cambio.
      if (este === pedido) {
        fallasRepintado = 0;
        if (reintento !== null) {
          clearTimeout(reintento);
          reintento = null;
        }
      }
      if (este > pintado) {
        pintado = este;
        region.innerHTML = html;
        quitarAviso();
      }
    } catch (error) {
      if (este === pedido && reintento === null) {
        const espera = Math.min(REINTENTO_MS * 2 ** fallasRepintado, REINTENTO_TOPE_MS);
        fallasRepintado += 1;
        reintento = setTimeout(() => {
          reintento = null;
          repintar();
        }, espera);
      }
    }
  }

  function importa(cambio) {
    cursor = Math.max(cursor, cambio.id);
    return !conversacion || String(cambio.conversacion) === conversacion;
  }

  function sondear() {
    const segundos = Number(raiz.dataset.bandejaSondeo || 15);
    let enVuelo = false;
    setInterval(async () => {
      if (enVuelo) return; // un sondeo lento no se encima con el siguiente
      enVuelo = true;
      let hay = false;
      try {
        const respuesta = await fetch(`${raiz.dataset.bandejaCambios}?desde=${cursor}`);
        // Sin sesión el sondeo no ve cambios: que el repintado lo compruebe y avise.
        if (sinSesion(respuesta)) {
          hay = true;
        } else {
          if (!respuesta.ok) return;
          const datos = await respuesta.json();
          // Un 200 que no es la respuesta del sondeo (un proxy) se ignora.
          if (!datos || !Array.isArray(datos.cambios)) return;
          hay = datos.cambios.map(importa).some(Boolean);
        }
      } catch (error) {
        return; // sin red: el siguiente sondeo lo intenta otra vez con el mismo cursor
      } finally {
        enVuelo = false;
      }
      if (hay) repintar();
    }, segundos * 1000);
  }

  if (!raiz.dataset.bandejaSse || !window.EventSource) {
    sondear();
    return;
  }
  const fuente = new EventSource(`${raiz.dataset.bandejaSse}?desde=${cursor}`);
  let fallas = 0;
  fuente.addEventListener("cambio", (evento) => {
    fallas = 0;
    if (importa(JSON.parse(evento.data))) repintar();
  });
  fuente.onerror = () => {
    fallas += 1;
    // Con la sesión vencida el servidor contesta HTML al reconectar: el navegador cierra el stream para siempre
    // (CLOSED) y no vuelve a llamar a onerror, así que el conteo de fallas nunca llegaría a 3.
    if (fallas > 3 || fuente.readyState === EventSource.CLOSED) {
      fuente.close();
      sondear();
      repintar();
    }
  };
})();
