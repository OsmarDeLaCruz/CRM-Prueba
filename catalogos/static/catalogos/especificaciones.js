// Especificaciones técnicas del producto (catalogos/productos/form.html): las que pide cada familia salen al elegirla
// (lo de las demás se oculta y no se envía) y «Añadir dato» agrega renglones de nombre y valor. Sin JavaScript se ven
// todas las familias y dos renglones vacíos; el servidor solo guarda lo de la familia elegida.
(function () {
  "use strict";
  var selector = document.getElementById("id_ficha-familia");
  var bloques = document.querySelectorAll("[data-co-espec]");
  if (selector && bloques.length) {
    var mostrar = function () {
      var hay = false;
      bloques.forEach(function (b) { if (b.dataset.coEspec === selector.value) hay = true; });
      var clave = hay ? selector.value : ""; // una familia sin datos propios no muestra bloque
      bloques.forEach(function (b) {
        var ver = b.dataset.coEspec === clave;
        b.hidden = !ver;
        b.querySelectorAll("input, select, textarea").forEach(function (c) { c.disabled = !ver; });
      });
    };
    selector.addEventListener("change", mostrar);
    mostrar();
  }

  var extras = document.querySelector("[data-co-extras]");
  if (!extras) return;
  var filas = extras.querySelector(".co-extras-filas");
  var anadir = extras.querySelector("[data-co-anadir-extra]");
  var MAXIMO = 20;
  function ajustar() {
    var vacias = [].filter.call(filas.children, function (f) {
      return [].every.call(f.querySelectorAll("input"), function (i) { return !i.value.trim(); });
    });
    // Con JavaScript basta un renglón vacío; el botón agrega los demás.
    vacias.slice(1).forEach(function (f) { f.remove(); });
    extras.querySelectorAll("[data-co-quitar-extra]").forEach(function (b) { b.hidden = false; });
    anadir.hidden = filas.children.length >= MAXIMO;
  }
  anadir.addEventListener("click", function () {
    var molde = filas.lastElementChild;
    if (!molde) return;
    var nueva = molde.cloneNode(true);
    nueva.querySelectorAll("input").forEach(function (i) { i.value = ""; });
    filas.appendChild(nueva);
    anadir.hidden = filas.children.length >= MAXIMO;
    nueva.querySelector("input").focus();
  });
  extras.addEventListener("click", function (evento) {
    var boton = evento.target.closest("[data-co-quitar-extra]");
    if (!boton) return;
    var fila = boton.closest(".co-extra-fila");
    if (filas.children.length > 1) fila.remove();
    else fila.querySelectorAll("input").forEach(function (i) { i.value = ""; });
    anadir.hidden = filas.children.length >= MAXIMO;
  });
  ajustar();
})();

// Ubicaciones del producto (productos/form.html): el nombre de una ubicación nueva solo se pide al elegir «Añadir
// ubicación…», y «Añadir ubicación» muestra otro renglón. Sin JavaScript se ven los renglones que ya trae la pantalla.
(function () {
  "use strict";
  var raiz = document.querySelector("[data-co-ubicaciones]");
  if (!raiz) return;
  var filas = Array.prototype.slice.call(raiz.querySelectorAll("[data-co-ubicacion]"));
  var boton = raiz.querySelector("[data-co-anadir-ubicacion]");
  function nueva(fila) {
    var select = fila.querySelector("select");
    var caja = fila.querySelector("[data-co-ubicacion-nueva]");
    if (select && caja) caja.hidden = select.value !== "nueva";
  }
  filas.forEach(function (fila) {
    var select = fila.querySelector("select");
    if (select) select.addEventListener("change", function () { nueva(fila); });
    nueva(fila);
  });
  function restantes() { return filas.filter(function (f) { return f.hidden; }); }
  if (boton) {
    boton.hidden = restantes().length === 0;
    boton.addEventListener("click", function () {
      var siguiente = restantes()[0];
      if (siguiente) { siguiente.hidden = false; var s = siguiente.querySelector("select"); if (s) s.focus(); }
      boton.hidden = restantes().length === 0;
    });
  }
})();
