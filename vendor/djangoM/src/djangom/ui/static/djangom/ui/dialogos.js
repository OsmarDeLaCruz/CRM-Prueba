/* djangoM ui — diálogos (<dialog>): abrir, llenar, foco y cierre.
   Va después de formularios.js (ver el comentario inicial de nucleo.js). Publica en window.djangomUi abrirDialogo.

   Convenciones (atributos data-*), con el hallazgo de origen:
   - data-dm-abrir="id"          abre <dialog id="id"> como modal. data-dm-llenar='{"campo": "valor", "action": "/x/"}'
     data-dm-llenar              rellena su form y el texto de sus [data-dm-hueco="campo"]; abrirlo para otro registro reinicia el form antes, reabrir el mismo
                                 conserva lo escrito (cimejal data-dialog/data-fill). Desde un menú <details>, el
                                 menú se cierra y al cerrar el diálogo el foco vuelve a su botón (cimejal, Safari).
   - data-dm-cerrar              cierra el <dialog> que lo contiene. El clic en el fondo también, si la pulsación
                                 empezó en el fondo (soltar ahí al seleccionar texto no lo cierra), salvo
                                 dialog[data-dm-fijo] (cimejal).
     <dialog>                    foco atrapado con centinelas (Tab y Mayús+Tab dan la vuelta dentro), foco al primer
                                 campo inválido, [autofocus] u opción marcada, nunca la X (Creativo). Al cerrar, el foco
                                 vuelve a quien lo abrió aunque Safari no se lo haya dado al pulsarlo (cimejal). Enter
                                 sobre una opción no envía (Creativo H13). En iOS se ajusta al teclado (Creativo).
                                 htmx: un intercambio cuyo destino es un <dialog> lo abre (Creativo #dialogo; htmx.js).
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  if (!ui || !ui._) { console.error("djangom/ui/dialogos.js se carga después de nucleo.js"); return; }
  if (ui._.cargados.has("dialogos")) return;
  ui._.cargados.add("dialogos");
  const { propia, nuevoId, dialogoArriba, contenedorAvisos, controlDe, limpiarErrores, reiniciarForm } = ui._;

  // Diálogos.
  const abridores = new WeakMap(); // dialog → elemento que lo abrió

  function centinela(lado) {
    const s = document.createElement("span");
    s.tabIndex = 0;
    s.className = "dm-centinela";
    s.dataset.dmCentinela = lado;
    return s;
  }

  // Nombre accesible desde su título y centinelas al principio y al final: el foco que llega a uno da la vuelta.
  function prepararDialogo(dlg) {
    if (!dlg.hasAttribute("aria-labelledby") && !dlg.hasAttribute("aria-label")) {
      const titulo = dlg.querySelector("h1, h2, h3");
      if (titulo) {
        if (!titulo.id) titulo.id = (dlg.id || "dm-dialogo-" + nuevoId()) + "-titulo";
        dlg.setAttribute("aria-labelledby", titulo.id);
      }
    }
    if (!dlg.querySelector(":scope > [data-dm-centinela='inicio']")) dlg.prepend(centinela("inicio"));
    if (!dlg.querySelector(":scope > [data-dm-centinela='fin']")) dlg.append(centinela("fin"));
  }

  const ENFOCABLES = "a[href], button, input:not([type=hidden]), select, textarea, summary, [tabindex]";
  function enfocables(dlg) {
    const vistos = new Set();
    return [...dlg.querySelectorAll(ENFOCABLES)].filter((el) => {
      if (el.matches("[data-dm-centinela], :disabled, [tabindex='-1'], [inert] *, [hidden] *")) return false;
      if (!el.getClientRects().length) return false;
      if (el.type === "radio" && el.name) {
        // Un grupo de opciones es una sola parada de Tab: la marcada o la primera.
        const clave = (el.form ? "" : "-") + el.name;
        if (vistos.has(clave)) return false;
        const marcada = dlg.querySelector(`input[type=radio][name="${CSS.escape(el.name)}"]:checked`);
        if (marcada && marcada !== el) return false;
        vistos.add(clave);
      }
      return true;
    });
  }

  // Foco al abrir: el primer campo inválido si volvió con error; si no, [autofocus], la opción marcada o el primer
  // campo; nunca la X (un Enter de más lo cerraba, Creativo). Solo lo que se puede usar.
  function enfocarDialogo(dlg) {
    let campo = dlg.querySelector("[aria-invalid='true']:not(:disabled)");
    if (campo && campo.type === "radio") campo = dlg.querySelector(`input[type=radio][name="${CSS.escape(campo.name)}"]:checked:not(:disabled)`) || campo;
    campo = campo || dlg.querySelector("[autofocus]:not(:disabled)")
      || dlg.querySelector("input[type=radio]:checked:not(:disabled)")
      || dlg.querySelector(":is(input:not([type=hidden]), select, textarea):not(:disabled)");
    const resumen = dlg.querySelector("[data-dm-resumen-errores]");
    (resumen || campo || enfocables(dlg)[0] || dlg).focus();
  }

  function cerrarMenu(menu) {
    menu.removeAttribute("open");
  }

  /* abrirDialogo(dlg, { abridor, llenar: '{"campo": "valor"}' }). */
  function abrirDialogo(dlg, opciones) {
    opciones = opciones || {};
    prepararDialogo(dlg);
    const form = opciones.sinForm ? null : dlg.querySelector("form");
    dlg.querySelectorAll("form[data-dm-form]").forEach(limpiarErrores);
    // Abierto para otro registro: el form vuelve a sus valores iniciales antes de llenarse, así lo escrito para A no se
    // guarda en B. Reabrirlo para el mismo registro, o sin data-dm-llenar, conserva lo escrito (cimejal).
    const clave = opciones.llenar || "";
    if (form && (dlg.dataset.dmAbiertoCon || "") !== clave) reiniciarForm(form);
    dlg.dataset.dmAbiertoCon = clave;
    if (clave && form) {
      try {
        Object.entries(JSON.parse(clave)).forEach(([nombre, valor]) => {
          if (nombre === "action") { const u = propia(valor); if (u) form.action = u.href; return; }
          dlg.querySelectorAll(`[data-dm-hueco="${CSS.escape(nombre)}"]`).forEach((n) => { n.textContent = valor; });
          const campo = controlDe(form, nombre);
          if (!campo) return;
          if (campo.type === "checkbox") campo.checked = Boolean(valor);
          else campo.value = valor;
          campo.dispatchEvent(new Event("change", { bubbles: true }));
        });
      } catch (e) { console.error("data-dm-llenar inválido", e); }
    }
    // Desde un menú: se cierra aquí (en Safari el ítem pulsado no toma el foco y el menú quedaba abierto detrás).
    const abridor = opciones.abridor || null;
    const menu = abridor && abridor.closest("details[open]");
    if (menu) cerrarMenu(menu);
    abridores.set(dlg, abridor);
    if (!dlg.open) dlg.showModal();
    if (!opciones.sinForm) enfocarDialogo(dlg);
  }

  // Al cerrar, el foco vuelve a quien lo abrió si quedó perdido (en body, dentro del diálogo o en un ancestro): Safari
  // no enfoca un botón al pulsarlo y el navegador no tenía a dónde devolverlo (cimejal). Si el abridor quedó dentro de
  // un menú cerrado, va al botón del menú. Los avisos que quedaron dentro vuelven a la página.
  // El evento close llega en una tarea aparte: si el diálogo ya se volvió a abrir, es el cierre de antes y no toca al
  // de ahora (le quitaba el abridor y le sacaba el foco; djangoM tablero, Esc y Enter seguidos en «Mover a…»).
  document.addEventListener("close", (ev) => {
    const dlg = ev.target;
    if (!(dlg instanceof HTMLDialogElement) || dlg.open) return;
    dlg.style.maxHeight = "";
    const dentro = dlg.querySelector(":scope > .dm-toasts");
    if (dentro) {
      const avisos = [...dentro.children];
      dentro.remove();
      if (avisos.length) contenedorAvisos().append(...avisos);
    }
    const abridor = abridores.get(dlg);
    abridores.delete(dlg);
    if (!abridor || !abridor.isConnected) return;
    const activo = document.activeElement;
    if (activo && activo !== document.body && !dlg.contains(activo) && !activo.contains(abridor)) return;
    const menu = abridor.closest("details:not([open])");
    const destino = menu ? menu.querySelector(":scope > summary") : abridor;
    if (destino) destino.focus();
  }, true);

  // Foco atrapado: un centinela que recibe el foco lo pasa al otro extremo. focus en captura y no focusin: Safari no
  // dispara focusin al entrar con Tab hacia adelante a ciertos campos (cimejal t=1).
  document.addEventListener("focus", (ev) => {
    const s = ev.target;
    if (!(s instanceof Element) || !s.matches("[data-dm-centinela]")) return;
    const dlg = s.closest("dialog");
    if (!dlg) return;
    const lista = enfocables(dlg);
    const destino = s.dataset.dmCentinela === "inicio" ? lista[lista.length - 1] : lista[0];
    (destino || dlg).focus();
  }, true);

  // Fondo del diálogo: el target es el propio <dialog> y el punto queda fuera de su recuadro. Al seleccionar texto y
  // soltar sobre el fondo, el click llega al <dialog> con el punto de soltar: solo cierra si también empezó ahí.
  function enFondo(ev) {
    const d = ev.target;
    if (!(d instanceof HTMLDialogElement) || d.hasAttribute("data-dm-fijo")) return false;
    const r = d.getBoundingClientRect();
    return ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom;
  }
  let fondoPulsado = null;
  document.addEventListener("pointerdown", (ev) => { fondoPulsado = enFondo(ev) ? ev.target : null; });

  document.addEventListener("click", (ev) => {
    if (!ev.target.closest) return;
    const abridor = ev.target.closest("[data-dm-abrir]");
    if (abridor) {
      const dlg = document.getElementById(abridor.dataset.dmAbrir);
      if (!(dlg instanceof HTMLDialogElement)) return;
      ev.preventDefault();
      abrirDialogo(dlg, { abridor, llenar: abridor.dataset.dmLlenar || "" });
      return;
    }
    if (ev.target.closest("[data-dm-cerrar]")) {
      const dlg = ev.target.closest("dialog");
      if (dlg) { ev.preventDefault(); dlg.close(); }
      return;
    }
    if (enFondo(ev) && fondoPulsado === ev.target) ev.target.close();
    fondoPulsado = null;
  });

  // Con el foco en una opción, Chrome envía el form con Enter: el Enter de más tras abrir el diálogo con Enter
  // registraba los valores por defecto (Creativo H13). En un diálogo, Enter sobre una opción no hace nada.
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && ev.target.matches && ev.target.matches("dialog :is(input[type=radio], input[type=checkbox])")) ev.preventDefault();
  });

  // iOS no descuenta el teclado de 100dvh: el diálogo se ajusta al área visible para que «Guardar» no se oculte (Creativo).
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", () => {
      const d = dialogoArriba();
      if (d) d.style.maxHeight = Math.max(260, window.visualViewport.height - 24) + "px";
    });
  }

  ui.abrirDialogo = abrirDialogo;
  Object.assign(ui._, { abridores, prepararDialogo, enfocarDialogo, abrirDialogo });
  ui._.arrancar("ui/dialogos", document.documentElement);
})();
