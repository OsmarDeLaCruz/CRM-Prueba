/* djangoM pagos — vista previa en vivo del reparto al registrar un cobro (djangom/pagos/cobrar.html). Estado: en incubación.
   Vanilla, sin dependencias; usa window.djangomUi.avisar si está.

   - form[data-dm-cobro-previa]  la URL de vistas_cobro.previa. Al cambiar el monto, una caja «Aplicar», la moneda o
                                 la casilla de anticipo, manda el form ahí (con una pausa al teclear) y pinta en
                                 #dm-pagos-reparto el fragmento que vuelve (_reparto.html). Aquí no se reparte nada:
                                 el reparto es el de servicios.repartir, el mismo que guarda el registro.
   - Sin monto no pregunta y limpia la vista previa. Una respuesta vieja que llega tarde se descarta.
   - Sin JS, el botón «Vista previa» hace lo mismo con un POST normal; este archivo solo lo ahorra.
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
  arrancar("pagos/cobro", document.documentElement);
  const form = document.querySelector("form[data-dm-cobro-previa]");
  if (!form || form.dataset.dmPagosPrevia) return;
  form.dataset.dmPagosPrevia = "1";

  const url = form.dataset.dmCobroPrevia;
  const caja = document.getElementById("dm-pagos-reparto");
  const monto = form.querySelector('[name="monto"]');
  const PAUSA_MS = 350;
  const CAMPOS = /^(monto|moneda|anticipo|aplicar-.+)$/;
  let turno = 0;
  let espera = null;

  function avisar(texto) {
    if (window.djangomUi && window.djangomUi.avisar) window.djangomUi.avisar(texto, "error");
  }

  function pedir() {
    const mio = ++turno;
    if (!monto || !monto.value.trim()) { caja.innerHTML = ""; return; }
    const datos = new FormData(form);
    datos.delete("accion");
    fetch(url, {
      method: "POST", body: datos, credentials: "same-origin",
      // Sin X-Requested-With: con él la vista contesta JSON (web.vistas.quiere_json) y aquí se quiere el fragmento.
      headers: { Accept: "text/html" },
    })
      .then((r) => r.text().then((html) => ({ ok: r.ok && !r.redirected, html })))
      .then(({ ok, html }) => {
        if (mio !== turno) return;
        // Un redirect seguido es el login de una sesión vencida, no el reparto.
        if (!ok) { avisar("No se pudo calcular la vista previa. Si tu sesión venció, recarga la página."); return; }
        caja.innerHTML = html;
      })
      .catch(() => { if (mio === turno) avisar("No se pudo calcular la vista previa: revisa tu conexión."); });
  }

  function programar(ev) {
    if (!ev.target.name || !CAMPOS.test(ev.target.name)) return;
    clearTimeout(espera);
    espera = setTimeout(pedir, ev.type === "input" ? PAUSA_MS : 0);
  }

  if (!url || !caja) return;
  form.addEventListener("input", programar);
  form.addEventListener("change", programar);
  arrancar("pagos/cobro", form);
})();
