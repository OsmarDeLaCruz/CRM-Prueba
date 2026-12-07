/* djangoM ui — sesión vencida y borradores de lo escrito.
   Va después de dialogos.js (ver el comentario inicial de nucleo.js).

   Convenciones (atributos data-*), con el hallazgo de origen:
   - body[data-entrar="/a/ /b/"] rutas del login y de cambiar la contraseña: un borrador de un formulario enviado sin
                                 fetch solo vuelve si se llega de ahí (cimejal n=20, M17).
   - form[data-dm-borrador]      formulario de página enviado sin fetch: se guarda como borrador al enviarse (con la
                                 sesión vencida el POST va al login) y vuelve solo si se llega de entrar (cimejal n=20).
   - form[data-dm-salir]         cerrar sesión: borra los borradores de la pestaña (cimejal n=20, Creativo H37).
   - [data-dm-no-borrador]       campo que nunca va al borrador. Nunca van: contraseñas (por tipo y por nombre),
                                 archivos, botones, csrfmiddlewaretoken, next, token_alta (cimejal t=24, Creativo).
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  if (!ui || !ui._) { console.error("djangom/ui/borradores.js se carga después de nucleo.js"); return; }
  if (ui._.cargados.has("borradores")) return;
  ui._.cargados.add("borradores");
  const { USUARIO, guardarSesion, leerSesion, PREFIJO_BORRADOR, podarBorradores, propia, dialogoArriba, avisar, liberar, abrirDialogo, alCargar } = ui._;

  // Borrador con la sesión vencida (cimejal n=20, t=23, t=24; Creativo H37).
  // Antes de mandar al login, lo escrito en el form que recibió el 401 (o en el diálogo abierto, o en el
  // form[data-dm-borrador] de la página) se guarda en sessionStorage, en una clave de quien lo escribió y de esta ruta.
  // Al volver a la misma página como la misma persona, el diálogo se reabre como se dejó o el form se rellena, con un
  // aviso. Nunca para otra persona: al cargar se podan los ajenos y los de más de 6 h. Nunca contraseñas ni archivos.
  const VIGENCIA_BORRADOR_MS = 6 * 3600 * 1000;
  const RUTA = window.location.pathname + window.location.search;
  const FUERA_POR_NOMBRE = new Set(["csrfmiddlewaretoken", "next", "token_alta"]);
  const FUERA_POR_TIPO = new Set(["password", "file", "submit", "button", "reset", "image"]);
  const claveBorrador = (usuario, ruta) => PREFIJO_BORRADOR + usuario + ":" + ruta;

  const marcable = (c) => c.type === "checkbox" || c.type === "radio";
  const esClave = (c) => c.type === "password" || /password|contrase/i.test(c.name || "");

  // Vale al guardar y al restaurar: un borrador plantado no puede cambiar `next`, el token ni una contraseña.
  function fueraDelBorrador(c) {
    return FUERA_POR_NOMBRE.has(c.name) || FUERA_POR_TIPO.has(c.type) || esClave(c) || c.hasAttribute("data-dm-no-borrador");
  }

  function camposDelBorrador(form) {
    const campos = [];
    [...form.elements].forEach((c) => {
      if (!c.name || !c.matches("input, select, textarea") || fueraDelBorrador(c)) return;
      if (marcable(c)) campos.push({ n: c.name, v: c.value, c: c.checked });
      else if (c.multiple) campos.push({ n: c.name, v: [...c.selectedOptions].map((o) => o.value) });
      else campos.push({ n: c.name, v: c.value });
    });
    return campos;
  }

  function formDeBorrador() {
    const dlg = dialogoArriba();
    return (dlg && (dlg.querySelector("form[data-dm-form]") || dlg.querySelector("form"))) || document.querySelector("form[data-dm-borrador]");
  }

  function idDeForm(form) {
    return form.id ? "#" + form.id : String([...document.forms].indexOf(form));
  }

  function guardarBorrador(form, enviado) {
    if (!USUARIO || !form || !form.isConnected) return false; // sin sesión en la página no hay de quién sea
    const dlg = form.closest("dialog");
    const clave = [...form.elements].some((c) => esClave(c) && c.type !== "hidden" && Boolean(c.value));
    return guardarSesion(claveBorrador(USUARIO, RUTA), JSON.stringify({
      u: USUARIO, en: Date.now(), form: idDeForm(form), dlg: (dlg && dlg.id) || "",
      llenar: (dlg && dlg.dataset.dmAbiertoCon) || "", accion: form.getAttribute("action") || "",
      enviado: Boolean(enviado), clave, campos: camposDelBorrador(form),
    }));
  }

  function rutaAnterior() {
    const u = document.referrer ? propia(document.referrer) : null;
    return u ? u.pathname : "";
  }
  function vieneDeEntrar() {
    const previa = rutaAnterior();
    return Boolean(previa) && (document.body.dataset.entrar || "").split(/\s+/).includes(previa);
  }

  // Acción guardada: solo una ruta del propio sitio, resuelta como lo haría el navegador («//otro.sitio» no pasa).
  function accionPropia(accion) {
    if (typeof accion !== "string" || accion.charAt(0) !== "/") return "";
    const u = propia(accion);
    return u ? u.pathname + u.search : "";
  }

  function estadoDe(c) {
    if (marcable(c)) return c.checked;
    return c.multiple ? [...c.selectedOptions].map((o) => o.value).join("\n") : c.value;
  }

  // Devuelve cada valor a su campo y avisa con change a lo que dependa de él (sin enviar los data-autosubmit).
  // Regresa los campos visibles que cambiaron.
  function ponerCampos(form, campos) {
    const usados = {};
    const puestos = [];
    campos.forEach((g) => {
      if (!g || typeof g.n !== "string") return;
      const delNombre = [...form.elements].filter((c) => c.name === g.n);
      let c;
      if ("c" in g) c = delNombre.find((x) => marcable(x) && x.value === g.v);
      else {
        const k = usados[g.n] || 0;
        usados[g.n] = k + 1;
        c = delNombre.filter((x) => !marcable(x))[k];
      }
      if (!c || fueraDelBorrador(c)) return;
      const antes = estadoDe(c);
      if ("c" in g) c.checked = Boolean(g.c);
      else if (c.multiple && Array.isArray(g.v)) [...c.options].forEach((o) => { o.selected = g.v.includes(o.value); });
      else c.value = String(g.v);
      if (c.type !== "hidden" && estadoDe(c) !== antes) puestos.push(c);
      if (!c.hasAttribute("data-autosubmit")) c.dispatchEvent(new Event("change", { bubbles: true }));
    });
    return puestos;
  }

  function nombreDelEnvio(form) {
    const botones = [...form.elements].filter((c) => c.type === "submit");
    const boton = botones[botones.length - 1];
    const texto = boton ? (boton.tagName === "INPUT" ? boton.value : boton.textContent) : "";
    return texto.replace(/\s+/g, " ").trim() || "Guardar";
  }

  // Nombra el botón real y solo dice «Recuperamos» si volvió algo; si había contraseña, pide escribirla de nuevo.
  function textoDelBorrador(boton, recuperado, clave) {
    const pulsa = `pulsa «${boton}»`;
    if (recuperado && clave) return `Recuperamos lo que escribiste antes de que se cerrara tu sesión, menos las contraseñas, que por seguridad no se guardan. Vuelve a escribirlas y ${pulsa}.`;
    if (recuperado) return `Recuperamos lo que escribiste antes de que se cerrara tu sesión. Revísalo y ${pulsa}.`;
    if (clave) return `Tu sesión se cerró antes de guardar. Por seguridad las contraseñas no se guardan: vuelve a escribirlas y ${pulsa}.`;
    return `Tu sesión se cerró antes de guardar. Pulsa «${boton}» para hacerlo ahora.`;
  }

  function buscarForm(id) {
    if (typeof id !== "string") return null;
    if (id.charAt(0) === "#") {
      const f = document.getElementById(id.slice(1));
      return f instanceof HTMLFormElement ? f : null;
    }
    return document.forms[Number(id)] || null;
  }

  function recuperarBorrador() {
    if (USUARIO) {
      const propio = PREFIJO_BORRADOR + USUARIO + ":";
      podarBorradores((k, b) => !k.startsWith(propio) || !b || b.u !== USUARIO || !(Date.now() - b.en < VIGENCIA_BORRADOR_MS));
    }
    const clave = claveBorrador(USUARIO, RUTA);
    let b = null;
    try { b = JSON.parse(leerSesion(clave) || "null"); } catch (e) { b = null; }
    guardarSesion(clave, null);
    if (!b || !USUARIO || b.u !== USUARIO) return;
    if (b.enviado && !vieneDeEntrar()) return; // el envío llegó al servidor: él lo guardó o lo devolvió con errores
    const form = buscarForm(b.form);
    if (!form || form.querySelector("[aria-invalid='true'], [data-dm-resumen-errores]")) return; // manda lo del servidor
    const dlg = form.closest("dialog");
    if (dlg) {
      if (b.dlg !== dlg.id || dlg.open) return;
      const llenar = typeof b.llenar === "string" ? b.llenar : "";
      const candidatos = [...document.querySelectorAll("[data-dm-abrir]")].filter((a) => a.dataset.dmAbrir === dlg.id && (a.dataset.dmLlenar || "") === llenar);
      const abridor = candidatos.find((a) => !a.closest("details")) || candidatos[0] || null;
      if (llenar && !abridor) return; // el registro ya no está en la página: faltaría para quién era
      abrirDialogo(dlg, { abridor, llenar });
    }
    const accion = accionPropia(b.accion);
    if (accion) form.setAttribute("action", accion);
    const puestos = ponerCampos(form, Array.isArray(b.campos) ? b.campos : []);
    const nota = document.createElement("div");
    nota.className = "dm-aviso-borrador";
    nota.setAttribute("role", "status");
    nota.dataset.dmError = ""; // se quita con los errores
    nota.textContent = textoDelBorrador(nombreDelEnvio(form), puestos.length > 0, Boolean(b.clave));
    (form.querySelector("[data-dm-errores-aqui]") || form).prepend(nota);
    // Lo plegado (<details>) que recuperó algo se abre: si no, lo recuperado no se ve.
    puestos.forEach((c) => { const plegado = c.closest("details"); if (plegado) plegado.open = true; });
  }

  // La persona de la pestaña: cada página la anota y «Salir» la vacía. Una página que vuelve del bfcache con lo
  // escrito por otra sesión no se muestra: se recarga y el servidor responde con la de ahora (cimejal t=23, Creativo H36).
  guardarSesion("dm:usuario", USUARIO);
  window.addEventListener("pageshow", (ev) => {
    if (!ev.persisted) return;
    document.querySelectorAll("form[aria-busy='true']").forEach(liberar);
    const actual = leerSesion("dm:usuario");
    if (actual === null || actual === USUARIO) return;
    document.documentElement.style.visibility = "hidden";
    window.location.reload();
  });

  // Un form[data-dm-borrador] se guarda al enviarse; «Salir» borra los borradores de la pestaña.
  document.addEventListener("submit", (ev) => {
    const form = ev.target;
    if (!(form instanceof HTMLFormElement) || ev.defaultPrevented) return;
    if (form.hasAttribute("data-dm-salir")) {
      podarBorradores(() => true);
      guardarSesion("dm:usuario", "");
    } else if (form.hasAttribute("data-dm-borrador") && (form.method || "").toLowerCase() === "post") {
      guardarBorrador(form, true);
    }
  });

  // Sesión vencida (401 de djangom.web): lo escrito queda como borrador, aviso y al login (`login` ya trae next; si no,
  // vuelve a esta página). Lo que se escriba en la pausa también se guarda.
  let saliendo = false;
  function sesionVencida(datos, form) {
    if (saliendo) return;
    saliendo = true;
    const objetivo = form || formDeBorrador();
    guardarBorrador(objetivo);
    document.querySelectorAll("dialog[open]").forEach((d) => d.close());
    avisar(datos.error || "Tu sesión terminó. Vuelve a entrar.", "error");
    const login = propia(datos.login || "/") || new URL("/", window.location.href);
    if (!login.searchParams.has("next")) login.searchParams.set("next", window.location.pathname + window.location.search);
    setTimeout(() => {
      guardarBorrador(objetivo);
      window.location.assign(login.href);
    }, 1500);
  }

  // htmx con la sesión vencida (204 + HX-Redirect + X-CRM-Sesion): se guarda antes de que htmx se vaya al login.
  function guardarAlSalir(form) {
    saliendo = true;
    guardarBorrador(form || formDeBorrador());
  }

  Object.assign(ui._, { sesionVencida, guardarAlSalir });

  alCargar(recuperarBorrador);
  ui._.arrancar("ui/borradores", document.documentElement);
})();
