# Tabla

## Qué es y de dónde vino

El listado de registros: encabezado, filas de 44 px, cifras a la derecha en números tabulares y pie con totales.
Nació con el marco de `djangom.ui`, de las tablas de cimejal y Creativo.
La fila enlace (`tr[data-href]`) viene de cimejal.
En el teléfono cada fila es una tarjeta con la etiqueta de cada celda; la variante compacta (`data-compacta`) la reduce a dos renglones.
El «·» que quedaba suelto entre las meta de la compacta se corrigió en MaxiFum (2026-11-15).
Con el catálogo (2026-11-17) se corrigió el título de la compacta que un estado largo apretaba hasta partirlo a media palabra.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/ui.css` | `.dm-tabla`, hover de fila, tarjeta del teléfono con `data-etiqueta` y la compacta con `data-movil` |
| `src/djangom/ui/static/djangom/ui/navegacion.js` | Fila enlace y las marcas `data-dm-vacia`, `data-dm-inicio` y `data-dm-reserva` de las meta de la compacta |
| `tests/componentes/tabla.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/tabla.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `table.dm-tabla` | clase | La tabla; sin envoltura: en escritorio, si no cabe, se desplaza su contenedor y no la página |
| `.dm-cifra` | clase | En `th` y `td`: alineada a la derecha y sin partir en escritorio |
| `td[data-etiqueta="…"]` | atributo | Rótulo de la celda en la tarjeta del teléfono (no hay encabezado ahí) |
| `tr[data-href="/url"]` | atributo | Toda la fila lleva a la URL, menos sus controles; Cmd, Ctrl o Mayús y el clic central abren pestaña nueva |
| `table[data-compacta]` | atributo | En el teléfono, tarjeta de dos renglones según `data-movil` |
| `[data-movil="titulo"]` | atributo | Arriba a la izquierda; su primer enlace se estira sobre toda la tarjeta |
| `[data-movil="estado"]` | atributo | Arriba a la derecha; baja a su renglón si no cabe junto al título |
| `[data-movil="meta"]` | atributo | Abajo, separadas por «·»; una vacía no deja separador suelto |
| `[data-movil="cifra"]` | atributo | Abajo a la derecha, en negritas y sin partir |
| `[data-movil="accion"]` | atributo | Botones al final, de 44 px; vacía no ocupa renglón |
| `data-dm-vacia`, `data-dm-inicio`, `data-dm-reserva` | atributo | Los pone navegacion.js; el CRM no los escribe |
| `--dm-superficie`, `--dm-sombra-1`, `--dm-radio`, `--dm-linea`, `--dm-linea-fuerte` | token | Superficie, sombra, radio y líneas |
| `--dm-hover`, `--dm-tenue`, `--dm-texto-xs`, `--dm-texto-sm`, `--dm-texto-base` | token | Hover de fila, encabezados y letra |
| `--dm-primario` | token | Anillo de foco de la tarjeta compacta |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Tarjeta con sombra, encabezado tenue en chico, filas de 44 px con línea entre ellas, pie en negritas | Al cargar |
| Hover | La fila toma `--dm-hover`, sin moverse | Ratón, solo con `(hover: hover)` |
| Foco | El enlace del folio lleva el anillo; en la compacta el anillo rodea toda la tarjeta | Teclado: la fila no es enfocable, el enlace sí |
| Activo | Clic en cualquier celda de una fila enlace navega; en la compacta, tocar la tarjeta navega | Ratón, toque o Enter en el enlace |
| Deshabilitado | No aplica | |
| Cargando | No tiene estado propio: lo cubre el esqueleto de `seleccion` | `[data-dm-resultados][aria-busy]` |
| Error | No aplica: el error va en el aviso o en la página | |
| Vacío | La página pinta `.dm-vacio` en vez de la tabla: frase, explicación y acción | Sin filas |
| Caso largo | Razón social y correo se parten dentro de su celda; la cifra de nueve dígitos va en un renglón en escritorio y en la compacta | Datos de `djangom.ui.peor_caso` |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| Ninguna | | | |

La tabla no se anima: el hover de fila cambia el fondo sin transición.
Verificación 2026-11-17, en Chromium con Playwright (`TablaTests.test_hover_de_fila_sin_mover_nada`): `transition-duration` de la celda en 0 s y la caja de la fila idéntica antes y después del hover.

## Qué copia cada CRM y qué viste

Copia: el marcado (`caption`, `scope`, `data-etiqueta` en cada celda, `.dm-cifra`), la fila enlace con un enlace real en la primera celda para el teclado, y en listados largos del teléfono la compacta con `data-movil`.
Viste: colores, líneas, radio y sombras por tokens; qué columnas van en la compacta y en qué papel lo decide cada pantalla.

## Pruebas

`tests/componentes/tabla.py::TablaTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_presentes_y_arranque`: estados en la página, `ui/navegacion` arrancado, cifras a la derecha y tabulares.
- `test_hover_de_fila_sin_mover_nada`: el fondo cambia, la fila no se mueve, sin transición.
- `test_fila_enlace_con_raton`: el botón de la fila no navega, arrastrar para seleccionar no navega, Ctrl o Cmd y clic central abren pestaña, el clic navega.
- `test_fila_enlace_con_teclado`: la fila no es enfocable; el enlace sí, con anillo, y Enter navega.
- `test_telefono_tarjeta_con_etiquetas_y_compacta`: a 390 px, etiqueta por celda; compacta sin etiquetas, lo que no lleva `data-movil` oculto, acción de 44 px, celdas vacías sin hueco y clic en la tarjeta que navega.
- `test_compacta_con_toque`: con toque, la acción no navega y la tarjeta sí.
- `test_caso_largo_no_desborda_y_la_cifra_no_se_parte`: a 320, 390 y 1200 px la página no se desborda, la cifra va en un renglón (también en la tarjeta con etiquetas, dentro de ella) y el título de la compacta conserva al menos 55 % del ancho.
- `test_chip_largo_en_la_tarjeta_corta_con_elipsis`: a 320 y 390 px «Pendiente de autorización» corta con «…» sin salirse de su celda y lleva `title`.
- `test_capturas`: 320, 390 y 1200 px en `componentes/tabla-<ancho>.png`.

El «·» de las meta de la compacta lo prueba `tests/test_ui_navegador.py::TablaCompactaTests` (meta vacía, meta que envuelven, caso normal); aquí no se repite.
Además: `tests/test_ui.py::test_tabla_en_telefono_es_tarjeta_con_etiqueta`.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.tabla
```

## Límites

En la tarjeta con etiquetas una cifra nunca se parte: la columna del valor mide lo que la cifra y la etiqueta cede el resto (se parte ella).
Se eligió así y no cortar la cifra con «…» porque un importe cortado miente; una etiqueta partida en dos renglones solo estorba.
Un `.dm-chip` más ancho que su celda se corta con «…» y lleva `title` con el texto completo (ver Chips); el arreglo es de `ui.css` y `navegacion.js`, sin tocar plantillas.
La fila enlace no es enfocable con teclado por diseño: sin un enlace en la fila, el teclado no llega al detalle.
