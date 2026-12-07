/* djangoM hoja — elegir filas y cambiar un campo en todas a la vez (djangom.hoja, vistas.masivo). Estado: en incubación.
   Va después de hoja.js (usa window.djangomHoja) y de los JS de djangom/ui (enviarJSON, confirmar, avisar y la
   selección de seleccion.js, que hoja.html también carga por si la base del proyecto no la trae).
   Origen: el cliente de Creativo lo pidió a la semana de usar su CRM («edición masiva», «gestión masiva de pedidos
   terminados»); gardenia solo editaba de una en una.

   - Una casilla por fila; Mayús+clic (o Mayús+espacio) marca o desmarca el rango desde la última que se tocó; la del
     encabezado, todas las de la página (a medias si van algunas); Esc quita la selección. La fila elegida lleva
     aria-selected="true". Todo eso es de djangom/ui/seleccion.js: aquí se registra el tipo y se pinta la barra.
   - Barra: «N filas elegidas · Cambiar <columna> a <valor> · Aplicar · Quitar selección», con el mismo editor que la
     celda. Aplicar pregunta primero al servidor (previa=1) y confirma con djangomUi.confirmar cuántas cambian y cuáles
     no se pueden por permisos. Con «Sí» es todo o nada: si una fila no acepta el valor no cambia ninguna, y el aviso
     nombra las que fallaron. Lo que cambió se pinta en su celda (djangomHoja.actualizarCelda) y la selección se limpia.

   Convenciones (atributos data-*), dentro de [data-dm-hoja] (ver hoja.js):
   - [data-dm-hoja-todas]        casilla del encabezado.
   - [data-dm-hoja-marca]        casilla de cada fila.
   - [data-dm-hoja-barra]        la barra, hidden mientras no haya filas elegidas. Dentro: [data-dm-hoja-conteo] (el
     data-dm-hoja-conteo         texto «N filas elegidas»), [data-dm-hoja-campo] (select de columnas),
     data-dm-hoja-campo          [data-dm-hoja-valor] (donde va el editor del valor), [data-dm-hoja-aplicar] y
     data-dm-hoja-valor          [data-dm-hoja-quitar].
     data-dm-hoja-aplicar
     data-dm-hoja-quitar
*/
(function () {
  "use strict";
  const ui = window.djangomUi;
  const H = window.djangomHoja;
  if (!ui || !H || !ui.seleccion) { console.error("djangom/hoja/masivo.js va después de hoja.js y de los JS de djangom/ui"); return; }
  if (H.masivo) return;
  H.masivo = true;

  const valores = new WeakMap(); // hoja → editor del valor en la barra

  const hojaDe = (el) => el.closest("[data-dm-hoja]");
  const plural = (n, una, varias) => (n === 1 ? una : varias);

  function refrescar(hoja, n) {
    const barra = hoja.querySelector("[data-dm-hoja-barra]");
    if (!barra) return;
    const abierta = !barra.hidden;
    barra.hidden = n === 0;
    barra.querySelector("[data-dm-hoja-conteo]").textContent = `${n} ${plural(n, "fila elegida", "filas elegidas")}`;
    if (n && !abierta) prepararValor(hoja);
  }

  function prepararValor(hoja) {
    const barra = hoja.querySelector("[data-dm-hoja-barra]");
    const campo = barra.querySelector("[data-dm-hoja-campo]").value;
    const conf = H.editores(hoja)[campo];
    const lugar = barra.querySelector("[data-dm-hoja-valor]");
    lugar.replaceChildren();
    valores.delete(hoja);
    if (!conf) return;
    const editor = H.crearEditor(conf, {
      valor: "",
      texto: "",
      urlOpciones: hoja.dataset.urlOpciones.replace("__campo__", encodeURIComponent(campo)),
      etiqueta: `Nuevo valor de ${conf.titulo}`,
    });
    lugar.append(editor.el);
    valores.set(hoja, editor);
  }

  function formulario(campo, valor, ids, previa) {
    const datos = new FormData();
    datos.append("campo", campo);
    datos.append("valor", valor);
    ids.forEach((pk) => datos.append("ids", pk));
    if (previa) datos.append("previa", "1");
    return datos;
  }

  function nombres(filas) {
    const lista = filas.slice(0, 5).map((f) => `«${f.titulo}»`).join(", ");
    return filas.length > 5 ? `${lista} y ${filas.length - 5} más` : lista;
  }

  async function aplicar(hoja, boton) {
    const barra = hoja.querySelector("[data-dm-hoja-barra]");
    const campo = barra.querySelector("[data-dm-hoja-campo]").value;
    const conf = H.editores(hoja)[campo];
    const editor = valores.get(hoja);
    if (!conf || !editor) return;
    const valor = editor.valor();
    if (valor === undefined) {
      ui.avisar(`Elige una opción de la lista para «${conf.titulo}».`, "error");
      editor.enfocar(true);
      return;
    }
    const ids = ui.seleccion.marcadas(hoja).map((m) => m.closest("tr").dataset.pk);
    const maximo = Number(hoja.dataset.maxMasivo || 0);
    if (maximo && ids.length > maximo) {
      ui.avisar(`Son demasiadas filas: hasta ${maximo} a la vez.`, "error");
      return;
    }
    boton.disabled = true;
    boton.classList.add("dm-ocupado");
    try {
      const previa = await ui.enviarJSON(hoja.dataset.urlMasivo, { datos: formulario(campo, valor, ids, true) });
      const n = previa.cambiarian;
      const sin = previa.sin_permiso || [];
      if (!n) {
        ui.avisar("Ninguna de las filas elegidas se puede cambiar: no tienes permiso sobre ese campo en ellas.", "aviso");
        return;
      }
      const detalle = ["Se cambian juntas: si una no acepta el valor, no cambia ninguna."];
      if (sin.length) detalle.push(`${sin.length} no se ${plural(sin.length, "puede", "pueden")} por permisos y se quedan como están: ${nombres(sin)}.`);
      if (previa.no_encontradas) detalle.push(`${previa.no_encontradas} ya no ${plural(previa.no_encontradas, "está disponible", "están disponibles")}.`);
      const texto = editor.texto() || "vacío";
      const si = await ui.confirmar({
        titulo: `¿Cambiar ${conf.titulo} a «${texto}» en ${n} ${plural(n, "fila", "filas")}?`,
        detalle: detalle.join(" "),
        boton: `Sí, cambiar ${n}`,
        abridor: boton,
      });
      if (!si) return;
      const r = await ui.enviarJSON(hoja.dataset.urlMasivo, { datos: formulario(campo, valor, ids, false) });
      (r.cambiadas || []).forEach((c) => H.actualizarCelda(hoja, c.pk, campo, c.valor, c.texto));
      ui.avisar(r.mensaje, (r.sin_permiso || []).length || r.no_encontradas ? "aviso" : "bien");
      H.anunciar(hoja, r.mensaje);
      ui.seleccion.limpiar(hoja);
    } catch (e) {
      ui.avisar(e.message, "error");
    } finally {
      boton.disabled = false;
      boton.classList.remove("dm-ocupado");
    }
  }

  document.addEventListener("click", (ev) => {
    const objetivo = ev.target;
    if (!objetivo.closest || !hojaDe(objetivo)) return;
    const hoja = hojaDe(objetivo);
    const boton = objetivo.closest("[data-dm-hoja-aplicar]");
    if (boton) { aplicar(hoja, boton); return; }
    if (objetivo.closest("[data-dm-hoja-quitar]")) ui.seleccion.limpiar(hoja);
  });

  document.addEventListener("change", (ev) => {
    const campo = ev.target.closest && ev.target.closest("[data-dm-hoja-campo]");
    if (campo) prepararValor(hojaDe(campo));
  });

  // Enter en el valor de la barra aplica (en la lista de una FK, primero elige).
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Enter" || !ev.target.closest || !ev.target.closest("[data-dm-hoja-valor]")) return;
    const hoja = hojaDe(ev.target);
    const editor = valores.get(hoja);
    ev.preventDefault();
    if (editor && editor.elegirActiva()) return;
    aplicar(hoja, hoja.querySelector("[data-dm-hoja-aplicar]"));
  });

  // Registrar pinta la barra con lo que ya esté marcado; al volver con «Atrás» lo repinta seleccion.js.
  ui.seleccion.registrar({
    raiz: "[data-dm-hoja]",
    marca: "[data-dm-hoja-marca]",
    todas: "[data-dm-hoja-todas]",
    alCambiar: refrescar,
  });
  ui._.arrancar("hoja/masivo", document.documentElement);
})();
