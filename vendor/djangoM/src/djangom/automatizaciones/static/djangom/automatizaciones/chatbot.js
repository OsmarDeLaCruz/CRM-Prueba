// Consola de prueba del chatbot (djangom.automatizaciones, fase G): envía sin recargar. El servidor devuelve el HTML de
// los mensajes nuevos (vistas_chatbot.consola_enviar); sin este archivo el formulario hace POST normal.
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

  function lista() { return document.querySelector("[data-bot-mensajes]"); }

  function avisar(texto) {
    var aviso = document.querySelector("[data-bot-error]");
    if (!aviso) return;
    aviso.textContent = texto || "";
    aviso.hidden = !texto;
  }

  function provisional(rol, quien, texto) {
    var li = document.createElement("li");
    li.className = "dm-bot-mensaje";
    li.dataset.rol = rol;
    li.dataset.pendiente = "";
    var p = document.createElement("p");
    p.className = "dm-bot-quien";
    p.textContent = quien;
    var cuerpo = document.createElement("div");
    cuerpo.className = "dm-bot-texto";
    cuerpo.appendChild(document.createElement("p")).textContent = texto;
    li.append(p, cuerpo);
    return li;
  }

  async function mandar(form) {
    var datos = new FormData(form);
    var texto = (datos.get("texto") || "").trim();
    if (!texto) return;
    var boton = form.querySelector("button[type=submit]");
    var vacio = document.querySelector("[data-bot-vacio]");
    if (vacio) vacio.remove();
    var temporales = [provisional("cliente", "Cliente", texto), provisional("bot", "Bot", "Escribiendo…")];
    temporales.forEach(function (n) { lista().appendChild(n); });
    temporales[1].scrollIntoView({ block: "nearest" });
    avisar("");
    boton.disabled = true;
    try {
      var r = await fetch(form.action, {
        method: "POST", body: datos, credentials: "same-origin",
        headers: { "X-Requested-With": "fetch", "Accept": "application/json" },
      });
      var json = await r.json().catch(function () { return { error: "El servidor respondió " + r.status + "." }; });
      temporales.forEach(function (n) { n.remove(); });
      if (!r.ok || json.error) { avisar(json.error || "No se pudo enviar."); return; }
      var plantilla = document.createElement("template");
      plantilla.innerHTML = json.html;
      lista().appendChild(plantilla.content);
      var estado = document.querySelector("[data-bot-estado]");
      if (estado && json.estado) estado.textContent = json.estado;
      if (json.pendiente) avisar("La respuesta sigue en camino: recarga en un momento.");
      form.reset();
      form.querySelector("[name=conversacion]").value = json.conversacion;
      if (location.pathname !== json.url) history.replaceState(null, "", json.url);
      lista().lastElementChild.scrollIntoView({ block: "nearest" });
    } catch (e) {
      temporales.forEach(function (n) { n.remove(); });
      avisar("Sin conexión con el CRM: revisa tu red e intenta de nuevo.");
    } finally {
      boton.disabled = false;
    }
  }

  document.addEventListener("submit", function (evento) {
    var form = evento.target.closest("form[data-bot-enviar]");
    if (!form || !window.fetch) return;
    evento.preventDefault();
    mandar(form);
  });

  document.addEventListener("keydown", function (evento) {
    var campo = evento.target;
    if (evento.key !== "Enter" || evento.shiftKey || evento.isComposing || campo.name !== "texto") return;
    var form = campo.closest("form[data-bot-enviar]");
    if (!form) return;
    evento.preventDefault();
    form.requestSubmit();
  });
  arrancar("automatizaciones/chatbot", document.documentElement);
})();
