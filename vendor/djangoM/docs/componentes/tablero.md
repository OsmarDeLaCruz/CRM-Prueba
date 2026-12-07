# Tablero kanban

## Qué es y de dónde vino

Columnas por etapa con tarjetas que se arrastran de una a otra (ratón, dedo) o se mueven con «Mover a…» (teclado, lector de pantalla).
Viene del tablero de producción de Creativo (`produccion.js`, hallazgos N13 a N15 y H26) y del de prospectos de cimejal (M6, R25, R30, D8).
El servidor decide: cada movimiento pasa por `Tablero.mover()` y, si lo niega, la tarjeta vuelve a su lugar con el motivo.
El «Deshacer» tras mover (aviso con acción y Ctrl+Z o ⌘Z) viene de cimejal (`crm/static/crm/app.js`, M6) y se subió el 2026-11-17.
cimejal deshacía por un endpoint aparte que borraba el cambio de la bitácora; aquí el regreso es otro movimiento por el mismo endpoint de mover, con los mismos permisos y el mismo 409.
La página del catálogo usa la declaración de las pruebas del módulo (`tests.tablero_urls.TableroEncargos`) con columnas propias para el caso largo.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/tablero/nucleo.py` | `Tablero`, `Columna`: declaración, columnas, conteos, permisos |
| `src/djangom/tablero/vistas.py` | La página y el endpoint de mover (JSON, htmx y formulario) |
| `src/djangom/tablero/templates/djangom/tablero/` | `tablero.html` (página), `_tablero.html` (sin marco), `_tarjeta.html`, `_filtros.html` |
| `src/djangom/tablero/static/djangom/tablero/tablero.js` | Arrastre con SortableJS, «Mover a…», recuento, regreso ante el error, resalte, «Deshacer» y Ctrl+Z |
| `src/djangom/tablero/static/djangom/tablero/tablero.css` | Columnas, tarjeta, estados del arrastre, teléfono con una columna a la vez |
| `src/djangom/tablero/static/djangom/tablero/vendor/Sortable.min.js` | SortableJS (MIT) |
| `tests/componentes/tablero.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/tablero.html` | Plantilla de la página (`Tablero.plantilla`) |

## Contrato

El contrato completo de atributos está en el comentario inicial de `tablero.js`; aquí lo que un CRM toca.

| Pieza | Tipo | Para qué |
|---|---|---|
| `[data-dm-tablero]` | atributo | Raíz; `data-dm-mover-url` es el endpoint (sin él solo se mira) |
| `[data-dm-columna="valor"]` | atributo | Una columna; `data-dm-ocultas` suma las tarjetas fuera del límite al conteo |
| `[data-dm-lista]` + `data-dm-vacia` | atributo | La lista que maneja Sortable; el texto de la columna vacía, que es también dónde soltar |
| `[data-dm-conteo]`, `[data-dm-nombre]` | atributo | Total de la columna (se recuenta en cada movimiento) y su nombre para los avisos |
| `[data-dm-tarjeta="pk"]` + `data-dm-titulo` | atributo | Una tarjeta y su nombre en avisos; `data-dm-fija` no se mueve |
| `[data-dm-mover]`, `[data-dm-menu]`, `[data-dm-destino]` | atributo | «Mover a…» y su `<dialog>` con un botón por columna |
| `[data-dm-pide="valor"]` | atributo | `<dialog>` de una columna que pide datos (`Columna.pide`) |
| `[data-dm-anuncio]` | atributo | Región viva: a dónde volvió una tarjeta que no se movió |
| `[data-dm-deshacer]`, `.dm-tablero-atajo` | atributo, clase | El «Deshacer» del aviso tras mover (con `aria-keyshortcuts`) y el `<kbd>` del atajo; los pone el JS, el atajo se oculta con el dedo |
| `.dm-tablero-enlace` | clase | El enlace de la tarjeta, que la cubre entera |
| `.dm-tablero-elegida`, `-flotante`, `-hueco`, `-guardando`, `-recien` | clase | Estados que pone el JS |
| `data-tono` en la columna | atributo | Color de la raya superior (`activo`, `aviso`, `bien`, `error`) |
| `--dm-linea`, `--dm-linea-fuerte`, `--dm-fondo`, `--dm-superficie` | token | Columnas y tarjetas |
| `--dm-sombra-1`, `--dm-sombra-2`, `--dm-sombra-3` | token | Reposo, elegida y flotante |
| `--dm-primario` | token | Anillo de foco y del resalte |
| `--dm-activo-tinta`, `--dm-aviso-tinta`, `--dm-bien-tinta`, `--dm-error-tinta` | token | Raya de la columna por tono |
| `--dm-radio`, `--dm-radio-chico` | token | Esquinas de columna y tarjeta |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Columnas con raya de color y conteo; tarjetas con sombra y `cursor: grab` | Al cargar |
| Hover | Borde de la tarjeta un tono más fuerte, sin moverla | Ratón encima |
| Foco | Anillo de 2 px alrededor de toda la tarjeta (no solo del enlace); «Mover a…» con su anillo de botón | Tab |
| Activo (arrastrando) | Elegida con sombra 2, la copia flotante con sombra 3 y `grabbing`, el hueco al 35 % | Ratón, o mantener el dedo 150 ms |
| Deshabilitado | Tarjeta fija: sin arrastre ni «Mover a…», `cursor: default`; sin permiso de mover no se carga el JS | `data-dm-fija`, `Tablero.puede_mover()` |
| Cargando | Tarjeta al 60 % con `aria-busy` y `cursor: progress`, ya en su destino | Mientras responde el servidor |
| Error | La tarjeta vuelve a su columna, aviso de error con el motivo y anuncio en la región viva | `MovimientoNegado` o `ValidationError` en `mover()` |
| Deshacer | El aviso de éxito trae «Deshacer» y el atajo (`Ctrl+Z` o `⌘Z`); al pulsarlo la tarjeta vuelve a su columna y a su lugar, se guarda y avisa «Se deshizo». Si el servidor lo niega, se queda donde estaba y el aviso de error dice por qué | Ratón o Tab en el aviso, o Ctrl+Z (⌘Z) fuera de un campo de texto y sin diálogo abierto |
| Vacío | La columna vacía muestra su texto en un recuadro punteado, que es destino para soltar | Columna sin tarjetas |
| Caso largo | Título de tarjeta y de columna se parten (`overflow-wrap: anywhere`); conteo de tres dígitos con las ocultas sumadas; «Y N más que no caben aquí» | 123 tarjetas con límite de 3, títulos largos |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| `box-shadow` del resalte `dm-tablero-recien` (anillo de 3 px que se desvanece) | `ease-out` | 1.6 s, una vez | Sin animación: anillo fijo mientras dura la clase (1.6 s) |
| Reacomodo de Sortable al pasar sobre una lista | la de Sortable | 150 ms | 0 ms (`animation: quieto() ? 0 : 150`) |
| Desplazamiento a la tarjeta movida (`scrollBy`) | del navegador | del navegador | `behavior: auto` |

Verificación 2026-11-17, en Chromium con Playwright (`TableroTests.test_movimiento_del_resalte`).
Resalte alargado a 8 s con una hoja inyectada: a 100 ms y a 1.1 s la sombra es distinta entre sí y de la de reposo (el anillo se desvanece), y la caja de la tarjeta (x, y, ancho, alto) no cambia mientras dura.
Al quitar la clase (1.6 s en `tablero.js`) la sombra vuelve exacta a la de reposo, sin brinco.
Con movimiento reducido no hay animación (`animation-name: none`) y el anillo de 3 px queda fijo; es el «menos, no cero» de la skill.
Captura a media animación: `componentes/tablero-recien-medio.png` bajo `DJANGOM_CAPTURAS`.
El resalte con movimiento reducido se dispara desde «Mover a…» (el camino del teclado); con ratón, desde el arrastre.
Con teclado y con el dedo se verificó que la tarjeta se mueve (`test_teclado_sin_raton`, `test_toque_mantener_y_arrastrar`), no el resalte en sí.
Contra la skill `movimiento`: el resalte dura 1.6 s (la interfaz pide menos de 300 ms) y anima `box-shadow`; se deja así a propósito, porque su fin es explicar dónde quedó la tarjeta tras un desplazamiento y no es una transición de estado.
El JS corta la clase a 1.6 s con un `setTimeout` que repite la duración del CSS: si un CRM cambia la duración en su CSS, cambia también ese número.
«Deshacer» no agrega movimiento propio: la tarjeta vuelve con el mismo resalte y los avisos entran y salen con su transición de `app.css` (ver `avisos.md`).
Sin verificar a ojo: el reacomodo de Sortable y el arrastre en un iPhone o iPad real (en la prueba el toque se emula con CDP).

## Qué copia cada CRM y qué viste

Copia: la declaración `Tablero` (columnas, `mover()`, permisos, `pide`), el contrato `data-dm-*`, «Mover a…» como alternativa al arrastre, la columna vacía como destino, el regreso ante el error, «Deshacer» con Ctrl+Z, el retardo de 150 ms solo con el dedo y el resalte con movimiento reducido.
Si el proyecto registra cada movimiento en su bitácora, el regreso queda como un movimiento más; si quiere borrarlo en vez de anotarlo, lo resuelve en su `mover()`.
Viste: la tarjeta (`plantilla_tarjeta`), los colores por tokens, el ancho mínimo de columna y el texto de vacío por columna; si quiere otra cabecera o pestañas, extiende `tablero.html` (bloque `barra`).

## Pruebas

`tests/componentes/tablero.py::TableroTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_y_caso_largo`: a 320, 390 y 1200 px, conteo 123 con ocultas, columna vacía con su texto punteado, la fija sin «Mover a…», ni tarjeta ni título ni página se desbordan.
- `test_raton_a_columna_vacia_y_hover`: hover cambia el borde sin mover; arrastrar a la columna vacía guarda, recuenta y resalta; la fija no se arrastra.
- `test_teclado_sin_raton`: Tab a «Mover a…», Enter abre, Esc cierra sin mover y devuelve el foco, Tab hasta la columna vacía, Enter mueve y el foco sigue a la tarjeta.
- `test_toque_mantener_y_arrastrar`: mantener el dedo y arrastrar mueve; deslizar sin mantener no; «Mover a…» con un toque.
- `test_movimiento_del_resalte`: ver «Movimiento».
- `test_deshacer_con_raton`: arrastrar a «Listos», «Deshacer» con el ratón: vuelve a su columna y a su mismo lugar (índice 1), se guarda por el endpoint de mover y no queda otro «Deshacer».
- `test_deshacer_con_ctrl_z_solo_el_ultimo`: dos movimientos con teclado, el primero pierde su «Deshacer»; Ctrl+Z dentro de un campo no mueve; Ctrl+Z regresa la segunda con el foco en ella; otro Ctrl+Z ya no hace nada.
- `test_deshacer_con_teclado_en_el_aviso`: Tab a «Deshacer» y Enter: el foco pasa a la tarjeta, no a `<main>`.
- `test_deshacer_que_niega_el_servidor`: el servidor no deja regresar: la tarjeta se queda, conteo intacto, aviso de error con el motivo.
- `test_capturas`: 320, 390 y 1200 px en `componentes/tablero-<ancho>.png`.

Además, sin repetir aquí: `tests/test_tablero.py::TableroEnNavegadorTests` (regreso ante el error con «Mover a…» y con arrastre, doble movimiento rápido sin carreras, columna que pide datos) y el resto de `tests/test_tablero.py` y `tests/test_tablero_acciones.py` (servidor, permisos, 409, estáticos).

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.tablero
```

## Límites

«Deshacer» es solo del último movimiento de la página y dura lo que dura su aviso (8 s o más, con pausa al pasar el ratón o el foco).
No se ofrece cuando la columna de origen pide datos (`Columna.pide`): volver a ella abriría su diálogo.
No hay rehacer (Ctrl+Mayús+Z).
El orden dentro de la columna lo pone el servidor: reordenar a mano no se guarda (`sort: false`).
El resalte repite su duración en CSS y en JS (ver «Movimiento»).
El toque se probó con eventos emulados por CDP, no en un dispositivo.
