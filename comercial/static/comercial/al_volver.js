/* Cotización, su editor y su acoplamiento: al volver con «Atrás» o «Adelante» el navegador puede devolver la página
   tal como estaba (caché de ida y vuelta) y los cambios guardados después no se ven hasta refrescar. Si la página
   viene de esa caché, se recarga para mostrar lo vigente. */
(function () {
  "use strict";
  window.addEventListener("pageshow", (ev) => { if (ev.persisted) window.location.reload(); });
})();
