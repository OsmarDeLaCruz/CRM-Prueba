/* Selector de periodo de djangom.periodo (templates/djangom/periodo/filtro.html). Portado de cimejal.
   - Cambiar el tipo envía el form con el mes, trimestre o año que el servidor ya preseleccionó; Rango espera a
     que se cambie una de sus dos fechas.
   - [data-autosubmit] (mes, trimestre, año) envía su form al cambiar.
   - Rango: cualquiera de las dos fechas aplica el filtro (con solo «Hasta», mover el inicio no hacía nada).
     Chrome lanza change a cada tecla en cuanto la fecha está completa, también a media escritura del año
     (0002-03-01): se envía solo una fecha válida (entre su min y su max) y tras una pausa sin cambios.
   Se carga una vez por página, con defer, desde {% static 'djangom/periodo/periodo.js' %}. */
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
  if (window.djangomPeriodo) return;
  window.djangomPeriodo = true;
  const FECHA_DE_RANGO = "[data-periodo] input[type=date]";
  const PAUSA_RANGO_MS = 700;
  let esperaRango = null;

  function enviar(form) {
    if (form.requestSubmit) form.requestSubmit();
    else form.submit();
  }

  document.addEventListener("change", (ev) => {
    const tipo = ev.target.closest && ev.target.closest("[data-periodo] [data-periodo-tipo]");
    if (tipo) {
      const modo = tipo.value;
      // Un atajo (este mes, año pasado...) no muestra controles: se envía y el servidor lo resuelve.
      tipo.closest("[data-periodo]").dataset.actual = ["mes", "trimestre", "anio", "rango"].includes(modo) ? modo : "";
      if (modo !== "rango" && tipo.form) enviar(tipo.form);
      return;
    }
    const campo = ev.target.closest && ev.target.closest(FECHA_DE_RANGO);
    if (campo) {
      clearTimeout(esperaRango);
      if (!campo.form || !campo.value || !campo.validity.valid) return;
      const form = campo.form;
      esperaRango = setTimeout(() => enviar(form), PAUSA_RANGO_MS);
      return;
    }
    const auto = ev.target.closest && ev.target.closest("[data-periodo] [data-autosubmit]");
    if (auto && auto.form) enviar(auto.form);
  });
  // El menú es un <details> nativo y sirve sin JS; esto solo le suma el cierre con Escape y fuera de él.
  const MENU_ABIERTO = "details.dm-periodo-menu[open]";
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    // Con varias barras en la página puede quedar abierto más de un menú (el teclado abre uno sin cerrar el otro):
    // Escape cierra todos y el foco vuelve al summary del que lo tenía, o al único abierto.
    const abiertos = [...document.querySelectorAll(MENU_ABIERTO)];
    if (!abiertos.length) return;
    const conFoco = abiertos.find((menu) => menu.contains(document.activeElement));
    abiertos.forEach((menu) => { menu.open = false; });
    const destino = conFoco || (abiertos.length === 1 ? abiertos[0] : null);
    const resumen = destino && destino.querySelector("summary");
    if (resumen) resumen.focus();
  });
  document.addEventListener("pointerdown", (ev) => {
    document.querySelectorAll(MENU_ABIERTO).forEach((menu) => {
      if (!menu.contains(ev.target)) menu.open = false;
    });
  });
  arrancar("periodo/periodo", document.documentElement);
})();
