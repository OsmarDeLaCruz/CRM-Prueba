/* djangom.automatizaciones: el formulario de reglas sin recargar.
   - form[data-autom-regla] button[data-autom-op="subir|bajar|quitar"]   mueve o quita su paso
   - button[data-autom-agregar]                                          clona <template data-autom-plantilla="<tipo>">
   - button[data-autom-op="fila|quitar_fila"]                            agrega o quita una condición
   - select[data-autom-refrescar]                                        al cambiar (cuenta, acción, registro) envía
                                                                         `_op=refrescar`: el servidor pinta los campos
   Los nombres de los campos llevan una clave y no el orden, así que nada se renumera. Sin JS, cada botón manda su
   `_op` al servidor, que hace lo mismo y devuelve la página sin guardar. */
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
  var LLAVE_VUELTA = "dm-autom-vuelta";

  function clave() {
    return (Math.random().toString(36).slice(2) + Date.now().toString(36)).replace(/[^a-z0-9]/g, "").slice(0, 12);
  }

  function clonar(plantilla, cambios) {
    var html = plantilla.innerHTML;
    cambios.forEach(function (par) { html = html.split(par[0]).join(par[1]); });
    var caja = document.createElement("template");
    caja.innerHTML = html.trim();
    return caja.content.firstElementChild;
  }

  function enfocar(el) {
    var control = el && el.querySelector("select, input:not([type=hidden]), textarea");
    if (control) control.focus();
  }

  function renumerar(form) {
    var pasos = form.querySelectorAll("[data-autom-pasos] > [data-autom-paso]");
    pasos.forEach(function (paso, i) {
      var numero = paso.querySelector("[data-autom-numero]");
      if (numero) numero.textContent = String(i + 1);
      var subir = paso.querySelector('[data-autom-op="subir"]');
      var bajar = paso.querySelector('[data-autom-op="bajar"]');
      if (subir) subir.disabled = i === 0;
      if (bajar) bajar.disabled = i === pasos.length - 1;
    });
  }

  function operar(form, boton) {
    var op = boton.getAttribute("data-autom-op");
    if (boton.hasAttribute("data-autom-agregar")) {
      var tipo = form.querySelector('[name="nuevo_tipo"]').value;
      var plantilla = form.querySelector('template[data-autom-plantilla="' + tipo + '"]');
      if (!plantilla) return false;
      var nuevo = clonar(plantilla, [["__k__", clave()], ["__c__", clave()]]);
      form.querySelector("[data-autom-pasos]").appendChild(nuevo);
      renumerar(form);
      enfocar(nuevo);
      return true;
    }
    var paso = boton.closest("[data-autom-paso]");
    if (op === "subir" && paso && paso.previousElementSibling) {
      paso.parentNode.insertBefore(paso, paso.previousElementSibling);
    } else if (op === "bajar" && paso && paso.nextElementSibling) {
      paso.parentNode.insertBefore(paso.nextElementSibling, paso);
    } else if (op === "quitar" && paso) {
      var vecino = paso.nextElementSibling || paso.previousElementSibling;
      paso.remove();
      if (vecino) vecino.focus(); else form.querySelector('[name="nuevo_tipo"]').focus();
    } else if (op === "fila") {
      var lista = boton.closest("[data-autom-lista]");
      var fila = clonar(form.querySelector("template[data-autom-plantilla-fila]"),
        [["__pre__", lista.getAttribute("data-autom-lista")], ["__c__", clave()]]);
      lista.querySelector("[data-autom-filas]").appendChild(fila);
      enfocar(fila);
      return true;
    } else if (op === "quitar_fila") {
      var actual = boton.closest("[data-autom-fila]");
      var lista2 = actual.closest("[data-autom-lista]");
      actual.remove();
      enfocar(lista2);
      return true;
    } else {
      return op === "subir" || op === "bajar";
    }
    renumerar(form);
    if (op !== "quitar") boton.focus();
    return true;
  }

  document.addEventListener("click", function (ev) {
    var boton = ev.target.closest && ev.target.closest("button[data-autom-op], button[data-autom-agregar]");
    var form = boton && boton.closest("form[data-autom-regla]");
    if (form && operar(form, boton)) ev.preventDefault();
  });

  // Al refrescar, la página vuelve donde estaba y con el foco en el control que cambió.
  document.addEventListener("change", function (ev) {
    var el = ev.target.closest && ev.target.closest("[data-autom-refrescar]");
    var form = el && el.closest("form[data-autom-regla]");
    var boton = form && form.querySelector('button[name="_op"][value="refrescar"]');
    if (!boton || !form.requestSubmit) return;
    try { sessionStorage.setItem(LLAVE_VUELTA, JSON.stringify({ y: window.scrollY, id: el.id, ruta: location.pathname })); } catch (e) { /* sin almacenamiento: solo no vuelve */ }
    form.requestSubmit(boton);
  });

  document.querySelectorAll("form[data-autom-regla]").forEach(function (f) {
    arrancar("automatizaciones/automatizaciones", f, function (form) {
      form.classList.add("dm-autom-js");
      renumerar(form);
    });
  });
  try {
    var vuelta = JSON.parse(sessionStorage.getItem(LLAVE_VUELTA) || "null");
    sessionStorage.removeItem(LLAVE_VUELTA);
    if (vuelta && vuelta.ruta === location.pathname) {
      window.scrollTo(0, vuelta.y);
      var control = vuelta.id && document.getElementById(vuelta.id);
      if (control) control.focus({ preventScroll: true });
    }
  } catch (e) { /* nada que restaurar */ }
  arrancar("automatizaciones/automatizaciones", document.documentElement);
})();
