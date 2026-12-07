/* djangoM ui — menú de todo CRM (_riel.html): el cajón del teléfono. El riel de escritorio es solo CSS (riel.css).
   Va después de autocompletar.js (ver el comentario inicial de nucleo.js). Sacado de fina (menu.js).

   Convenciones (atributos data-*):
   - [data-dm-riel]              contenedor del menú; su valor, si lo tiene, es la media query en la que el menú es
                                 cajón (por defecto «(max-width: 899.98px)», el corte de riel.css). Fuera de ella no
                                 se toca nada.
   - [data-dm-riel-boton]        botón «Menú»; aria-controls apunta al cajón y aria-expanded dice si está abierto.
   - [data-dm-riel-velo]         velo detrás del cajón: un clic cierra.
   - [data-dm-riel-abierto]      lo pone este archivo en el contenedor mientras el cajón está abierto (riel.css lo
                                 dibuja).
   - [data-dm-ir], [data-dm-atajo]  en cada enlace del menú: los lee la paleta de comandos, no este archivo.
   - form[data-dm-riel-fijar]    form del botón «Menú fijo» (button[name=fija][aria-pressed]); su submit lo toma este
                                 archivo: cambia al instante y guarda por fetch (COEBSA, 2026-11-13).
   - [data-dm-riel-fijo]         en el contenedor: el menú queda abierto desde 1200 px (riel.css). Lo pinta el servidor
                                 (djangom.ui.preferencias.riel_fijo) y este archivo lo cambia.
   Al abrir, el foco va al primer enlace; Esc, un clic fuera o el velo cierran y regresan el foco al botón; salir del
   cajón con Tab lo cierra sin mover el foco. Cada página arranca cerrada, también al volver con «Atrás».
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  if (!ui || !ui._) { console.error("djangom/ui/riel.js se carga después de nucleo.js"); return; }
  if (ui._.cargados.has("riel")) return;
  ui._.cargados.add("riel");

  // Un rótulo cortado con «…» lleva su nombre completo en title; se pone al pasar el ratón (el ancho de layout es el del
  // riel abierto aunque esté cerrado) y solo si se corta, para no estorbar con un globo en los que caben.
  document.addEventListener("mouseover", (ev) => {
    const t = ev.target instanceof Element && ev.target.closest(".dm-riel-rotulo, .dm-riel-seccion-titulo");
    if (t && !t.title && t.scrollWidth > t.clientWidth) t.title = t.textContent.trim();
  });

  document.querySelectorAll("[data-dm-riel]").forEach((r) => ui._.arrancar("ui/riel", r, (raiz) => {
    const boton = raiz.querySelector("[data-dm-riel-boton]");
    const cajon = boton && document.getElementById(boton.getAttribute("aria-controls"));
    if (!cajon) return;
    const velo = raiz.querySelector("[data-dm-riel-velo]");
    const angosta = window.matchMedia(raiz.getAttribute("data-dm-riel") || "(max-width: 899.98px)");

    const abierto = () => raiz.hasAttribute("data-dm-riel-abierto");

    function poner(valor, regresarFoco) {
      raiz.toggleAttribute("data-dm-riel-abierto", valor);
      boton.setAttribute("aria-expanded", String(valor));
      if (valor) {
        const primero = cajon.querySelector("a[href], button, input, select, textarea");
        if (primero) primero.focus();
      } else if (regresarFoco) {
        boton.focus();
      }
    }

    boton.addEventListener("click", () => poner(!abierto(), abierto()));
    if (velo) velo.addEventListener("click", () => poner(false, true));

    // Un <dialog> abierto se queda el Esc: el cajón no se cierra por debajo de él.
    document.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape" || ev.defaultPrevented || !abierto() || document.querySelector("dialog[open]")) return;
      poner(false, true);
    });

    // Clic fuera del cajón y del botón (la marca de la barra, por ejemplo): solo cierra; el velo cubre lo demás.
    document.addEventListener("click", (ev) => {
      if (abierto() && !cajon.contains(ev.target) && !boton.contains(ev.target) && ev.target !== velo) poner(false, true);
    });

    cajon.addEventListener("focusout", (ev) => {
      if (abierto() && ev.relatedTarget && !cajon.contains(ev.relatedTarget) && ev.relatedTarget !== boton) poner(false, false);
    });

    // Al ensanchar la ventana el cajón deja de serlo: no debe quedar marcado como abierto.
    angosta.addEventListener("change", () => { if (!angosta.matches && abierto()) poner(false, false); });
    window.addEventListener("pageshow", (ev) => { if (ev.persisted && abierto()) poner(false, false); });
  }));
  /* Fijar o soltar el menú (form[data-dm-riel-fijar] de _riel.html, COEBSA 2026-11-13): la página cambia al instante
     (data-dm-riel-fijo en el riel y aria-pressed en el botón) y el POST va por fetch; si no se guarda, vuelve a como
     estaba y avisa. Sin JS el form hace el POST normal.
     Los envíos de un form van en fila: dos clics rápidos en paralelo podían llegar desordenados y dejar guardado el
     penúltimo, y el error de uno viejo revertía la página aunque ya hubiera otro clic. Solo el último revierte, y a lo
     último que el servidor sí guardó. Un intermedio que no es el último ya no se manda (el último lleva su propio valor),
     y cada envío tiene tope: enviarJSON no lo trae y un fetch que nunca responde atascaba la fila para siempre. */
  const envios = new WeakMap(); // form → { cola, ultimo, guardado }
  const TOPE_MS = 10000;
  function conTope(promesa) {
    let reloj;
    const vence = new Promise((_, rechazar) => {
      reloj = setTimeout(() => rechazar(new Error("El servidor no respondió. No se guardó el menú.")), TOPE_MS);
    });
    return Promise.race([promesa, vence]).finally(() => clearTimeout(reloj));
  }
  function ponerFijo(riel, boton, fijo) {
    riel.toggleAttribute("data-dm-riel-fijo", fijo);
    boton.setAttribute("aria-pressed", String(fijo));
    boton.value = fijo ? "0" : "1";
    boton.title = fijo ? "Soltar el menú" : "Dejar el menú abierto";
  }
  document.addEventListener("submit", async (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement) || !form.matches("form[data-dm-riel-fijar]")) return;
    const riel = form.closest("[data-dm-riel]");
    const boton = form.querySelector("button[name=fija]");
    if (!riel || !boton) return;
    ev.preventDefault();
    const fijo = boton.value === "1";
    const datos = new FormData(form);
    datos.set("fija", boton.value);
    let fila = envios.get(form);
    if (!fila) {
      fila = { cola: Promise.resolve(), ultimo: 0, guardado: riel.hasAttribute("data-dm-riel-fijo") };
      envios.set(form, fila);
    }
    const numero = ++fila.ultimo;
    ponerFijo(riel, boton, fijo);
    fila.cola = fila.cola.then(async () => {
      if (numero !== fila.ultimo) return;
      try {
        await conTope(ui._.enviarJSON(form.action, { metodo: "POST", datos }));
        fila.guardado = fijo;
      } catch (err) {
        if (numero !== fila.ultimo) return;
        ponerFijo(riel, boton, fila.guardado);
        ui.avisar(err.message || "No se pudo guardar el menú.", "error");
      }
    });
  });
  ui._.arrancar("ui/riel", document.documentElement);
})();
