"""Documentos: las piezas que comparten los módulos que emiten un documento con partidas, PDF y correo (ventas, compras,
pagos), para que ninguno dependa de los internos de otro.

Estado: en incubación (docs/dominio.md). Lo que hay aquí ya lo usaban dos o más módulos; lo de uno solo se queda en su
módulo. App de Django (`djangom.documentos`, label `djangom_documentos`) porque trae plantillas y estáticos; no tiene
modelos ni migraciones. Depende de djangom.auditoria, djangom.catalogo, djangom.folios, djangom.formato,
djangom.impuestos y djangom.periodo; el PDF, de djangom.exportar (extra `pdf`).

    INSTALLED_APPS = [..., "djangom.documentos", "djangom.ventas"]
    DJANGOM = {"DOCUMENTOS_EMISOR": {"nombre": "…", "rfc": "…", "regimen": "601", "cp": "…", "direccion": "…"}}

API:

- `letras.importe_con_letra(monto, moneda)` y `letras.numero_a_letras(n)`.
- `pdf.emisor(*propios)`: los datos de la empresa para el encabezado del PDF, de DJANGOM["DOCUMENTOS_EMISOR"]. Un
  módulo puede anteponer su llave propia (pagos pide `emisor("PAGOS_EMISOR")`). Compatibilidad: sin
  DOCUMENTOS_EMISOR se lee VENTAS_EMISOR, la llave que usaban ventas, compras y pagos antes de este módulo. Llaves:
  nombre, razon_social, rfc, regimen, cp, direccion, telefono, correo, sitio, logo (`data:`, el PDF no pide nada a la
  red), leyenda y color («#rrggbb» de la marca, opcional).
  `emisor(..., documento=x)` con DJANGOM["DOCUMENTOS_EMISOR_DE"] (ruta punteada a `f(documento) -> dict | None`) toma el
  emisor del propio documento (varias razones sociales); si devuelve algo vacío o no está el ajuste, cae al global.
  Ventas y compras pasan la venta u orden; pagos, el primer pago del recibo o el estado de cuenta.
- `pdf.acentos(color)`: el `<style>` que `_emisor_pdf.html` agrega cuando el emisor trae `color` (filtro
  `acentos_pdf` de `djangom_documentos`); sin color no agrega nada.
- `pdf.css()`: la hoja `pdf.css` lista para ir en línea en el HTML del PDF; `pdf.desglose(calculado)`: los impuestos
  agrupados del DocumentoCalculado para la tabla de totales.
- `correo.destinatarios(para, copia)` revisa los correos escritos; `correo.enviar_pdf(...)` manda el PDF adjunto y lo
  anota en la bitácora (djangom.auditoria). La transición del documento la hace quien llama, en la misma transacción.
- `servicios`: `folio` (el siguiente de una serie que se crea sola), `decimal_de` (un número capturado con sus
  decimales), `texto_fiscal`, `aplicar_montos` (los del DocumentoCalculado en el documento y sus partidas),
  `limites_fecha`, `llamar_inventario` y las constantes `TOPE`, `FISCAL_LIBRE`.
- `models`: `Condicion` (contado o crédito) y los argumentos de campo `DINERO` y `CUATRO`. Sin modelos.
- `forms`: el renglón de la captura (`PartidaForm`, `producto_de`, `renglones`, `repartir`), `MotivoForm`,
  `CorreoForm`, `UsuarioField`, `nombre_de_usuario` y el widget `FECHA`.
- `vistas.totales(documento, calculado)`: el bloque de totales ya pintado, para la captura.

Plantillas: `djangom/documentos/_partida.html` (el renglón de la captura), `_totales.html` (contexto `documento`,
`desglose`, `con_letra`) y `_emisor_pdf.html` (encabezado del PDF). Los campos sueltos van con `djangom/ui/_campo.html`.
Estáticos: `documentos.css` (clases `dm-documento-*` del listado, el detalle y la captura), `captura.js` (renglones,
autocompletar del producto y recálculo en el servidor, con `data-dm-documento-*`) y `pdf.css` (clases `dm-doc-*`).
"""
