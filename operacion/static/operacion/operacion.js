/* Operación: lienzo de firma (PNG en un campo oculto) y filas de partidas de la remisión. Sin dependencias. */
(function () {
  "use strict";

  function lienzo(form) {
    const canvas = form.querySelector(".op-lienzo");
    const campo = form.querySelector('input[type="hidden"][name$="firma"]');
    if (!canvas || !campo) return;
    const ctx = canvas.getContext("2d");
    let trazando = false, firmado = false;
    function ajustar() {
      const r = canvas.getBoundingClientRect();
      if (!r.width) return;
      canvas.width = Math.round(r.width); canvas.height = Math.round(r.height);
      ctx.lineWidth = 2; ctx.lineCap = "round"; ctx.strokeStyle = getComputedStyle(document.body).getPropertyValue("--dm-tinta").trim() || "#111";
    }
    function punto(ev) {
      const r = canvas.getBoundingClientRect();
      return [(ev.clientX - r.left) * canvas.width / r.width, (ev.clientY - r.top) * canvas.height / r.height];
    }
    ajustar();
    window.addEventListener("resize", ajustar);
    const detalles = canvas.closest("details");
    if (detalles) detalles.addEventListener("toggle", ajustar);
    canvas.addEventListener("pointerdown", (ev) => { trazando = true; canvas.setPointerCapture(ev.pointerId); ctx.beginPath(); ctx.moveTo(...punto(ev)); });
    canvas.addEventListener("pointermove", (ev) => { if (!trazando) return; ctx.lineTo(...punto(ev)); ctx.stroke(); firmado = true; });
    ["pointerup", "pointercancel"].forEach((t) => canvas.addEventListener(t, () => { trazando = false; }));
    const limpiar = form.querySelector("[data-op-limpiar]");
    if (limpiar) limpiar.addEventListener("click", () => { ctx.clearRect(0, 0, canvas.width, canvas.height); firmado = false; campo.value = ""; });
    form.addEventListener("submit", () => { campo.value = firmado ? canvas.toDataURL("image/png") : ""; });
  }

  function partidas(form) {
    const filas = form.querySelector("[data-op-filas]");
    const plantilla = form.querySelector("template[data-op-plantilla]");
    const total = form.querySelector('input[name$="-TOTAL_FORMS"]');
    const agregar = form.querySelector("[data-op-agregar]");
    if (!filas || !plantilla || !total || !agregar) return;
    agregar.addEventListener("click", () => {
      const n = parseInt(total.value, 10);
      const html = plantilla.innerHTML.replace(/__prefix__/g, String(n));
      filas.insertAdjacentHTML("beforeend", html);
      const fila = filas.lastElementChild;
      fila.firstElementChild.prepend(String(n + 1));
      total.value = String(n + 1);
      const codigo = fila.querySelector("input");
      if (codigo) codigo.focus();
    });
    const tipo = form.querySelector('select[name="tipo"]');
    const limite = form.querySelector('input[name="fecha_limite_devolucion"]');
    const moneda = form.querySelector('select[name="moneda"]');
    const tc = form.querySelector('input[name="tipo_cambio"]');
    function revisar() {
      if (tipo && limite) limite.disabled = !["prestamo", "prueba"].includes(tipo.value);
      if (moneda && tc) tc.readOnly = moneda.value === "MXN";
    }
    [tipo, moneda].forEach((s) => s && s.addEventListener("change", revisar));
    revisar();
  }

  function iniciar() {
    document.querySelectorAll("form[data-op-firma]").forEach(lienzo);
    document.querySelectorAll("form[data-op-remision]").forEach(partidas);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", iniciar); else iniciar();
})();
