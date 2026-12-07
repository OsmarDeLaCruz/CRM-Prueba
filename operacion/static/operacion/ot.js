/* Órdenes de trabajo.
   - Vista de taller: la foto se sube al elegirla (en la tableta, al tomarla) y el filtro de tipo se aplica al elegirlo.
     Sin JS quedan los botones «Subir foto» y «Filtrar».
   - Alta: al cambiar el tipo, cada renglón muestra los campos de pieza (fabricación u otro servicio) o los de equipo.
     El grupo que no aplica queda oculto y deshabilitado, así no se envía. Sin JS, el renglón agregado sale con los del
     tipo elegido (lo decide el servidor). */
(function () {
  "use strict";
  document.documentElement.classList.add("ot-js");
  document.addEventListener("change", function (e) {
    const input = e.target.closest("[data-ot-autoenvio]");
    if (input && input.files.length) input.form.requestSubmit();
    if (e.target.matches("[data-ot-autofiltro]")) e.target.form.requestSubmit();
  });

  function aplicarTipo(form) {
    const tipo = form.elements.tipo;
    if (!tipo) return;
    const porPieza = (form.dataset.otTiposPieza || "").split(" ").includes(tipo.value);
    form.querySelectorAll("[data-ot-grupo]").forEach(function (grupo) {
      const visible = (grupo.dataset.otGrupo === "pieza") === porPieza;
      grupo.hidden = !visible;
      grupo.disabled = !visible;
    });
    form.querySelectorAll("[data-ot-nombre]").forEach(function (el) {
      el.textContent = porPieza ? el.dataset.otPieza : el.dataset.otEquipo;
    });
  }

  document.addEventListener("change", function (e) {
    const form = e.target.closest("form[data-ot-tipos-pieza]");
    if (form && e.target.name === "tipo") aplicarTipo(form);
  });
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("form[data-ot-tipos-pieza]").forEach(aplicarTipo);
  });
})();
