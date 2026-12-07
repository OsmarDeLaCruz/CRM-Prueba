// Alta y edición de producto (catalogos/productos/form.html): el desplegable de marcas termina en «+ Agregar marca»; al
// elegirla sale el campo para escribir el nombre de la marca nueva (se crea al guardar). Sin JavaScript el campo se ve
// siempre y sirve igual: escribir una marca nueva con otra opción elegida también la usa.
(function () {
  "use strict";
  var selector = document.getElementById("id_ficha-marca");
  var nueva = document.getElementById("id_ficha-marca_nueva");
  if (!selector || !nueva) return;
  var caja = nueva.closest(".dm-campo") || nueva.parentElement;
  function mostrar() {
    var ver = selector.value === "+nueva" || nueva.value.trim() !== "";
    caja.hidden = !ver;
    if (selector.value === "+nueva") nueva.focus();
  }
  selector.addEventListener("change", mostrar);
  caja.hidden = true;
  mostrar();
})();
