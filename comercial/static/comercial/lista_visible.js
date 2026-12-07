/* El desplegable de productos (la lista del buscador de «Producto» o de «Código») se abre debajo del campo y, con la partida
   cerca del borde de abajo de la ventana, quedaba cortado: parecía que no había desplegable. Al abrirse, si no cabe, la página
   se desplaza lo justo para verlo completo (sin sacar el campo de la pantalla). captura.js (djangoM) abre y cierra la lista con
   el atributo `hidden`; aquí solo se vigila. */
(function () {
  "use strict";
  const MARGEN = 12;      // aire bajo la lista
  const ARRIBA_MIN = 72;  // el campo no sube más allá de esto (la barra superior)

  function mostrar(lista) {
    if (lista.hidden || !lista.children.length) return;
    const caja = lista.getBoundingClientRect();
    const falta = caja.bottom - (window.innerHeight - MARGEN);
    if (falta <= 0) return;
    const campo = (lista.closest(".dm-documento-combo") || lista.parentElement).getBoundingClientRect();
    const sube = Math.min(falta, Math.max(0, campo.top - ARRIBA_MIN));
    if (sube > 0) window.scrollBy({ top: sube, behavior: "auto" });
  }

  const vistas = new WeakSet();
  function vigilar(lista) {
    if (vistas.has(lista)) return;
    vistas.add(lista);
    new MutationObserver(() => mostrar(lista)).observe(lista, { attributes: true, attributeFilter: ["hidden"], childList: true });
  }

  const listas = () => document.querySelectorAll('.dm-documento-combo [role="listbox"]');
  listas().forEach(vigilar);
  // Las partidas y piezas que se agregan después traen su propia lista.
  new MutationObserver(() => listas().forEach(vigilar)).observe(document.body, { childList: true, subtree: true });
})();
