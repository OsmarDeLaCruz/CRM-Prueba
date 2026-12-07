/* djangom.actividades: formularios en <dialog> sin htmx, y autoenvío de los filtros de la agenda.
 *
 * Un enlace con data-dm-dialogo pide su URL con la cabecera HX-Request: la vista responde solo el fragmento del
 * diálogo. Al enviar, el POST va con la misma cabecera: 204 + HX-Redirect al guardar (se navega ahí), 200 con el
 * fragmento si hubo errores (se repinta), JSON con `error` en lo demás (sin permiso, sin sesión, CSRF vencido).
 * Si el proyecto ya usa htmx, el fragmento trae hx-post y este archivo no lo toca. Sin JS, los enlaces abren la
 * página del formulario. Se puede cargar varias veces en la misma página.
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
  if (window.__dmActividades) return;
  window.__dmActividades = true;

  var CABECERAS = { "HX-Request": "true" };

  function caja() {
    var d = document.querySelector("dialog[data-dm-dialogo-caja]");
    if (d) return d;
    d = document.createElement("dialog");
    d.className = "dm-actividades-dialogo";
    d.setAttribute("data-dm-dialogo-caja", "");
    d.addEventListener("click", function (e) {
      if (e.target === d) d.close(); // clic en el fondo
    });
    document.body.appendChild(d);
    return d;
  }

  function pintar(html) {
    var d = caja();
    d.innerHTML = html;
    var titulo = d.querySelector("h2[id]");
    if (titulo) d.setAttribute("aria-labelledby", titulo.id);
    if (!d.open) d.showModal();
    var primero = d.querySelector('[aria-invalid="true"], .dm-campo input:not([type=hidden]), .dm-campo select, .dm-campo textarea');
    if (primero) primero.focus();
  }

  function pedir(url, opciones) {
    var cabeceras = Object.assign({ "HX-Current-URL": location.href }, CABECERAS);
    return fetch(url, Object.assign({ credentials: "same-origin", headers: cabeceras }, opciones || {}));
  }

  function ir(destino) {
    var url = new URL(destino, location.href);
    if (url.href.split("#")[0] === location.href.split("#")[0]) location.reload();
    else location.assign(url.href);
  }

  function avisar(form, texto) {
    var p = form.querySelector(".dm-actividades-error");
    if (!p) {
      p = document.createElement("p");
      p.className = "dm-errores dm-actividades-error";
      p.setAttribute("role", "alert");
      form.insertBefore(p, form.querySelector(".dm-acciones"));
    }
    p.textContent = texto;
  }

  document.addEventListener("click", function (e) {
    var cerrar = e.target.closest("[data-dm-dialogo-cerrar]");
    if (cerrar && cerrar.closest("dialog")) {
      e.preventDefault();
      cerrar.closest("dialog").close();
      return;
    }
    var enlace = e.target.closest("a[data-dm-dialogo]");
    if (!enlace || e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    if (typeof HTMLDialogElement === "undefined") return; // navegador sin <dialog>: la página
    e.preventDefault();
    pedir(enlace.href)
      .then(function (r) {
        if (!r.ok || (r.headers.get("Content-Type") || "").indexOf("text/html") < 0) throw new Error(String(r.status));
        return r.text();
      })
      .then(pintar)
      .catch(function () {
        location.assign(enlace.href);
      });
  });

  document.addEventListener("submit", function (e) {
    var form = e.target;
    if (!form.matches("dialog[data-dm-dialogo-caja] form")) return;
    if (window.htmx && form.hasAttribute("hx-post")) return;
    e.preventDefault();
    var boton = form.querySelector('[type="submit"]');
    if (boton) boton.disabled = true;
    pedir(form.action, { method: "POST", body: new FormData(form) })
      .then(function (r) {
        var destino = r.headers.get("HX-Redirect");
        if (destino) return ir(destino);
        if (r.ok && (r.headers.get("Content-Type") || "").indexOf("text/html") >= 0) return r.text().then(pintar);
        return r
          .json()
          .catch(function () {
            return {};
          })
          .then(function (datos) {
            if (datos.recargar) return location.reload();
            avisar(form, datos.error || "No se pudo guardar. Inténtalo de nuevo.");
          });
      })
      .catch(function () {
        avisar(form, "No hay conexión. Inténtalo de nuevo.");
      })
      .finally(function () {
        if (boton && boton.isConnected) boton.disabled = false;
      });
  });

  document.addEventListener("change", function (e) {
    var control = e.target;
    if (!control.matches || !control.matches("form[data-dm-autoenvio] [data-dm-autoenvio]")) return;
    if (control.form.requestSubmit) control.form.requestSubmit();
    else control.form.submit();
  });
  arrancar("actividades/actividades", document.documentElement);
})();
