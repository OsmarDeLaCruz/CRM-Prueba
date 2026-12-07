// Chat de djangom.asistente: envía y aprueba sin recargar. El servidor devuelve el HTML de los mensajes nuevos
// (vistas._responder); sin este archivo, los formularios hacen POST normal y la página vuelve a la conversación.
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

  function lista() { return document.querySelector("[data-asistente-mensajes]"); }

  function avisar(texto) {
    var aviso = document.querySelector("[data-asistente-error]");
    if (!aviso) return;
    aviso.textContent = texto || "";
    aviso.hidden = !texto;
  }

  function burbuja(rol, texto, pendiente) {
    var li = document.createElement("li");
    li.className = "dm-asistente-mensaje";
    li.dataset.rol = rol;
    if (pendiente) li.dataset.pendiente = "";
    var quien = document.createElement("p");
    quien.className = "dm-asistente-quien";
    quien.textContent = rol === "usuario" ? "Persona" : "Asistente";
    var cuerpo = document.createElement("div");
    cuerpo.className = "dm-asistente-texto";
    var p = document.createElement("p");
    p.textContent = texto;
    cuerpo.appendChild(p);
    li.append(quien, cuerpo);
    return li;
  }

  function pegar(html) {
    var plantilla = document.createElement("template");
    plantilla.innerHTML = html;
    lista().appendChild(plantilla.content);
  }

  async function mandar(form) {
    var principal = form.hasAttribute("data-asistente-principal");
    var boton = form.querySelector("button[type=submit]");
    var datos = new FormData(form);
    var provisionales = [];
    avisar("");
    if (principal) {
      var texto = (datos.get("texto") || "").trim();
      if (!texto) return;
      var vacio = document.querySelector("[data-asistente-vacio]");
      if (vacio) vacio.remove();
      provisionales = [burbuja("usuario", texto), burbuja("asistente", "Pensando…", true)];
      provisionales.forEach(function (n) { lista().appendChild(n); });
      provisionales[1].scrollIntoView({ block: "nearest" });
    }
    if (boton) boton.disabled = true;
    try {
      var r = await fetch(form.action, {
        method: "POST", body: datos, credentials: "same-origin",
        headers: { "X-Requested-With": "fetch", "Accept": "application/json" },
      });
      var json = await r.json().catch(function () { return { error: "El servidor respondió " + r.status + "." }; });
      provisionales.forEach(function (n) { n.remove(); });
      if (!r.ok || json.error) { avisar(json.error || "No se pudo enviar."); return; }
      pegar(json.html);
      if (json.pendiente) avisar("La respuesta sigue en camino: recarga la página en un momento.");
      if (principal) {
        form.reset();
        form.querySelector("[name=conversacion]").value = json.conversacion;
        if (location.pathname !== json.url) history.replaceState(null, "", json.url);
      } else {
        form.remove();
      }
      lista().lastElementChild && lista().lastElementChild.scrollIntoView({ block: "nearest" });
    } catch (e) {
      provisionales.forEach(function (n) { n.remove(); });
      avisar("Sin conexión con el CRM: revisa tu red e intenta de nuevo.");
    } finally {
      if (boton && boton.isConnected) boton.disabled = false;
    }
  }

  document.addEventListener("submit", function (evento) {
    var form = evento.target.closest("form[data-asistente-enviar]");
    if (!form || !window.fetch) return;
    evento.preventDefault();
    mandar(form);
  });

  // Enter envía; Mayúsculas + Enter hace salto de línea.
  document.addEventListener("keydown", function (evento) {
    var campo = evento.target;
    if (evento.key !== "Enter" || evento.shiftKey || evento.isComposing || campo.name !== "texto") return;
    var form = campo.closest("form[data-asistente-principal]");
    if (!form) return;
    evento.preventDefault();
    form.requestSubmit();
  });
  arrancar("asistente/asistente", document.documentElement);
})();
