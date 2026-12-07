# Contrato de los módulos de dominio

Fecha: 2026-10-16.
Aplica a los módulos de la capa 1 (dominio ERP) y a `ui`, `sat`, `actividades` y `adjuntos`.
Lo decidió el usuario el 2026-10-16: se construyen ya, **en incubación**, aunque no haya código probado de origen.

## En incubación

- Un módulo de dominio entra con sus pruebas, pero sin uso real todavía.
- Lo dice su docstring (`Estado: en incubación`) y su fila en `PROJECT_STATUS.md`.
- Sale de incubación cuando un CRM en producción lo usa; ese proyecto queda anotado como origen.
- Mientras esté en incubación, su esquema puede cambiar sin migración de compatibilidad.

## Orden de construcción

| Oleada | Módulos | Depende de |
|---|---|---|
| 1 | `ui`, `sat`, `actividades`, `adjuntos` | capa 0 |
| 2 | `contactos`, `catalogo`, `impuestos` | `ui`, `sat` |
| 3 | `ventas`, `inventario`, `embudo` | `contactos`, `catalogo`, `impuestos`, `folios` |
| 4 | `pagos` (cobros y pagos a proveedores, una sola tabla) | `contactos`; `ventas` opcional (`PAGOS_MODELO_VENTA`) |
| 5 | `compras` | `inventario`, `pagos` |

`impuestos` es puro (sin modelos): calcula una partida y un documento (IVA trasladado, IEPS, retenciones de IVA e ISR, redondeo del SAT) y lo usan ventas, compras y cfdi.

`cfdi` se construye cuando un cliente elija su PAC.

## Modelos

- App con label `djangom_<modulo>`, modelos concretos y migraciones propias.
- Campos de un cliente: `extra = models.JSONField(default=dict, blank=True)` para lo ligero; para lo serio, el proyecto agrega un modelo `OneToOne` en su app. Nunca editar el modelo de djangoM para un cliente.
- Dinero: importes y totales `DecimalField(max_digits=14, decimal_places=2)`; precios unitarios y cantidades con 4 decimales (Creativo H151: el precio por pieza de un millar no cabe en centavos); moneda `CharField(3)` con «MXN» por defecto.
- Nada se borra si tiene historia: `activo` o estado «cancelado/archivado».
- Toda FK a usuarios por `settings.AUTH_USER_MODEL`, con `on_delete=PROTECT` o `SET_NULL`.
- Pagos en una sola tabla (regla de Chamba): anticipo, abono, liquidación y devolución son filas de la misma tabla; saldos salen solo de ahí.

## Escritura

- Toda escritura pasa por `servicios.py`, dentro de `transaction.atomic`.
- Cada cambio relevante se registra con `djangom.auditoria.registrar` (estado con `estado=`).
- Un modelo auditado (hereda de `Auditado` o está en `AUDITORIA_MODELOS`) no se edita desde el admin de Django: su `ModelAdmin` niega alta, cambio y borrado, porque ahí el cambio salta el servicio y la bitácora (hatch-crm `749b757`, `af5069b`).
  El system check `djangom_auditoria.W001` avisa si alguno lo permite; patrón en `djangom/comisiones/admin.py`.
- Los documentos numerados toman su folio con `djangom.folios.siguiente` dentro de la misma transacción.
- Un candado de fila con `select_related` va con `djangom.candados.bloquear(qs)`, que pone `select_for_update(of=("self",))`.
  Sin `of`, Postgres rechaza el FOR UPDATE sobre una FK nula y con una obligatoria bloquea también la fila relacionada; SQLite ignora las dos cosas y la suite local sale verde.
  `tests/test_candados.py` falla si un `select_for_update()` sin `of` va en la misma expresión que un `select_related`.
- Lo que toca candados o dinero se prueba también en Postgres (`DJANGOM_PG`, ver `runtests.py`); el workflow `.github/workflows/pruebas.yml` corre las dos bases.
- Montos calculados (subtotal, impuestos, total, saldo) en una sola función de Python por concepto, con pruebas de casos dorados; nunca recalculados en la plantilla ni en JS.
- Ningún envío externo (correo, SMS, API, webhook) ocurre dentro de `transaction.atomic`: retendría el candado de escritura todo lo que tarde el servidor ajeno.
  El envío se aparta antes en una transacción corta, como fila con restricción única («apartado»), sale fuera de ella y luego se marca enviado o se suelta al fallar.
  La fila de envío es la que lo hace idempotente: dos procesos a la vez chocan con la restricción y solo uno manda.
  Si lo dispara una escritura, va en `transaction.on_commit`.
  Modelos: `actividades` (`RecordatorioEnviado`) y `bandeja.salida` (`_reclamar`).

## Permisos

- Cada módulo se registra en `apps.ready()` con `djangom.permisos.registrar_modulo` y declara su alcance por fila con `registrar_alcance` cuando aplique (p. ej. «solo mis clientes» por responsable).
- Las vistas usan `requiere("<modulo>.ver|editar|administrar")`; lo ajeno responde 404.
- Todo agregado, conteo y JOIN sobre filas con alcance parte de `permisos.visibles`, nunca de `Modelo.objects`: totales del tablero, insignias del menú, `Sum` de un reporte, `__in` de una subconsulta y `select_related` hacia un padre con regla.
  Una consulta olvidada filtra por número lo que la lista ya esconde (cimejal `e59b72d`, `03e05f1`).
- El módulo declara en `registrar_modulo(..., modelos=)` los modelos que administra: adjuntos y actividades piden ese módulo a quien llega a un registro desde fuera (`permisos.modulo_del_modelo`).

## Vistas

- URLs con `app_name = "djangom_<modulo>"`; el proyecto las incluye donde quiera.
- Listado: búsqueda con `djangom.texto.buscar`, filtro de periodo con `djangom.periodo` donde haya fecha, paginación con `djangom.web.vistas.paginar`, exportar a Excel con `djangom.exportar`.
- Detalle: datos, relacionados y `djangom/auditoria/historial.html`.
- Alta y edición: formulario Django; responde con `djangom.web.vistas.responder` (página, htmx o JSON).
- Plantillas extienden `ajuste("PLANTILLA_BASE", "djangom/base.html")` y usan solo los componentes de `djangom.ui`; CSS propio del módulo solo para lo que ningún componente cubre.
- Documentos con partidas, PDF o correo (ventas, compras, pagos): las piezas comunes (letra, emisor, folio, PDF, correo, captura de partidas, totales) viven en `djangom.documentos`; ningún módulo importa internos de otro.
- Color del emisor en el PDF: si el emisor (`DOCUMENTOS_EMISOR` o `DOCUMENTOS_EMISOR_DE`) trae `color` («#rrggbb»), `_emisor_pdf.html` lo usa en la línea del encabezado, el tipo de documento y la cabecera de la tabla, con texto blanco solo si contrasta AA (si no, sobre la variante oscurecida de `djangom.color`).
  Sin `color`, el PDF sale igual que siempre.

## Interfaz

De djangoM se usa el código, nunca la interfaz (decisión del usuario, 2026-11-04).
La interfaz se adapta a cada usuario o empresa.

- **Lo que toma un CRM**: modelos, `servicios.py`, acciones, permisos, vistas, lógica de plantilla (filtros, etiquetas, armado de contexto) y el JS de comportamiento, que se engancha por atributos.
- **Lo que hace cada CRM**: su marco de página, plantillas, CSS y pantallas de módulo, ya sea sobrescribiendo la ruta `djangom/<modulo>/...` o con vistas propias sobre `servicios.py` y `acciones`.
- **Sobrescribir una plantilla de djangoM** (`djangom/contactos/detalle.html` u otra): Django usa la primera que encuentra, primero en `TEMPLATES["DIRS"]` y luego en las apps en el orden de `INSTALLED_APPS`.
  Si la app del CRM va después de las de djangoM, su `crm/templates/djangom/...` nunca se usa (MaxiFum, 2026-11-15).
  Dos salidas: la app del CRM antes de las de djangoM en `INSTALLED_APPS`, o la carpeta de plantillas del proyecto en `TEMPLATES[0]["DIRS"]`, que gana sobre todas las apps.
- **Para qué siguen aquí `djangom/base.html`, `ui.css`, los parciales y las pantallas de cada módulo**: probar el comportamiento, capturarlo y servir de referencia de qué datos y estados pinta una pantalla. Nunca llegan tal cual al usuario final.
- **Al construir aquí**: un módulo no puede exigir `ui.css` ni una marca para funcionar, y lo que un CRM necesite reutilizar en su propia interfaz se expone en Python, no solo dentro de una plantilla.

## Componentes de `djangom.ui`

Son la interfaz de referencia descrita en [Interfaz](#interfaz).

`djangom/base.html` con bloques `title`, `cabeza`, `encabezado`, `acciones`, `contenido`, y el CSS de `static/djangom/ui/ui.css` con tokens `--dm-*`.
Clases: `dm-pagina`, `dm-encabezado`, `dm-acciones`, `dm-btn` (`dm-btn-primario`, `dm-btn-peligro`, `dm-btn-chico`), `dm-tabla` (en teléfono cada fila es tarjeta con `data-etiqueta` en cada celda), `dm-form`, `dm-campo`, `dm-errores`, `dm-ayuda`, `dm-chip` (`data-tono="bien|aviso|error|neutro|activo"`), `dm-tarjeta`, `dm-aviso`, `dm-vacio`, `dm-filtros`, `dm-paginacion`, `dm-dl` (pares etiqueta-valor), `dm-cifra` (número tabular a la derecha), `dm-pestanas` (pestañas por enlace `?pestana=`: `djangom.ui.pestanas.elegir` y `djangom/ui/_pestanas.html`).

Tabla compacta (opt-in, COEBSA 2026-10-29): `<table class="dm-tabla" data-compacta>` y en cada `td` del cuerpo `data-movil="titulo|estado|meta|cifra|accion"`.
A 640 px o menos cada fila es una tarjeta: título (negrita, se parte) con los chips de `estado` a la derecha; abajo las `meta` en texto tenue separadas por «·» y la `cifra` a la derecha; `accion` en un renglón final a todo lo ancho.
Lo que no lleva `data-movil` se oculta y no hay etiquetas; el pie (`tfoot`) sigue como tarjeta etiquetada.
El primer enlace del título se estira sobre toda la tarjeta; botones y enlaces de las demás celdas quedan encima.
Escritorio e impresión no cambian.

Filtros plegables (opt-in): dentro de `form.dm-filtros`, `<details class="dm-filtros-plegable"><summary>Filtros <span data-filtros-activos></span></summary><div class="dm-filtros-cuerpo">…</div></details>`.
Dentro del cuerpo, opcional, `<details class="dm-filtros-mas"><summary>Más filtros <span data-filtros-activos></span></summary><div class="dm-filtros-mas-cuerpo">…</div></details>` para los secundarios.
En escritorio `navegacion.js` deja el plegable abierto y su summary no se ve; en el teléfono es un botón de 44 px, cerrado hasta que se abra.
`[data-filtros-activos]` lo llena el JS: « (n activos)» en el plegable y « (n)» en «Más filtros», contando campos con valor y casillas marcadas.
Límite: sin JS el plegable queda cerrado también en escritorio, con su summary visible para abrirlo.

Movimiento (`app.css`, curva `cubic-bezier(0.23, 1, 0.32, 1)`): `dialog.dm-dialogo` y `dialog.dm-confirmar` abren de `scale(.96)` y opacidad 0 en 200 ms y cierran en 150 ms (`@starting-style` y `allow-discrete`; sin soporte, no animan); el fondo solo cambia opacidad.
Los avisos flotantes (`.dm-toast`) entran subiendo 8 px en 200 ms y salen en 150 ms con su alto a cero, así los vecinos no saltan.
Con `prefers-reduced-motion: reduce`, solo opacidad.

## Pruebas y capturas

- `tests/test_<modulo>.py`; modelos de prueba en `tests/app_prueba` solo si el módulo no trae los suyos.
- Casos dorados para cada cálculo de dinero.
- Antes de dar por terminada una pantalla, captúrala con Chrome headless a 320, 390 y 1200 px: listado, detalle y formulario (iframe dentro de una ventana ancha para menos de 500 px).
- Esa captura se hace sembrando el peor caso de `djangom.ui.peor_caso`, no datos de demo: teléfono con extensión, razón social larga, correo largo, cifras de nueve dígitos (también negativas) y campos vacíos.
  `peor_caso.sembrar({campo: clave})` arma los valores para un modelo del CRM y `peor_caso.cabecera()` la cabecera de ficha.
  Un campo vacío se pinta «—», nunca «None» ni un hueco; una cifra no se parte entre renglones.
