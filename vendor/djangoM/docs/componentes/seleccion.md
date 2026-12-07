# Selección masiva y esqueleto

## Qué es y de dónde vino

Casillas por fila para actuar sobre varios registros a la vez, con una barra flotante de acciones abajo al centro, y el esqueleto que cubre los resultados mientras llegan.
La selección nació del cambio masivo de la hoja: Creativo pidió «edición masiva» a la semana de usar su CRM.
La barra flotante y el esqueleto vienen de la maqueta «premium» de djangoM (2026-11-01); el renglón único de la barra en el teléfono, de coebsa.
Con el catálogo (2026-11-17) se corrigió la casilla pegada al borde de la tarjeta en el teléfono.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/seleccion.js` | Casillas, rango con Mayús, «todas», Esc, barra, esqueleto y la API `djangomUi.seleccion` |
| `src/djangom/ui/static/djangom/ui/seleccion.css` | Fila elegida, barra flotante y su movimiento, teléfono, esqueleto |
| `src/djangom/ui/templates/djangom/ui/_barra_seleccion.html` | La barra: un `<form>` real con conteo, botones del proyecto, quitar y región viva |
| `src/djangom/ui/templatetags/djangom_seleccion.py` | `{% barra_seleccion "<id>" accion=… etiqueta=… %}…{% endbarra_seleccion %}` |
| `tests/componentes/seleccion.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/seleccion.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `table[data-dm-seleccion="<id>"]` | atributo | La lista; `<id>` es el del form de la barra |
| `tbody input[type=checkbox][name=ids][value=<pk>][form=<id>]` | marcado | La casilla de cada fila |
| `thead input[type=checkbox]` sin `name` | marcado | «Todas las de esta página»; a medias (`indeterminate`) si van algunas |
| `.dm-seleccion-marca` | clase | La celda de la casilla: un clic en ella marca y no abre la fila enlace |
| `tr[aria-selected]` | atributo | Lo pone el JS: la fila elegida toma `--dm-seleccion` |
| `[data-dm-barra-seleccion="<id>"]` y `data-dm-estado="visible|oculta"` | atributo | La barra y su estado (lo pone el JS) |
| `[data-dm-seleccion-conteo]`, `[data-dm-seleccion-limpiar]`, `[data-dm-seleccion-anuncio]` | atributo | Conteo, quitar la selección y región viva |
| `[data-dm-resultados["<id>"]]` | atributo | Contenedor que se cubre con el esqueleto al enviar el form de filtros `<id>` por GET o mientras htmx lo carga |
| `.dm-esqueleto-capa`, `.dm-esqueleto-fila`, `.dm-esqueleto` | clase | La capa y sus bloques; el JS la arma, o la plantilla la pinta fija |
| `djangomUi.seleccion.registrar/limpiar/marcadas/ocupar/liberar` | API | Otro tipo de lista (la hoja) o un ocupado a mano |
| `--dm-tinta`, `--dm-sombra-3`, `--dm-seleccion`, `--dm-curva`, `--dm-rapido`, `--dm-radio` | token | Fondo de la barra, sombra, fila elegida, curva y duración del esqueleto |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Casillas sin marcar; la barra oculta (deja su hueco en el flujo) | Al cargar |
| Hover | La fila toma `--dm-hover` (de la tabla) | Ratón |
| Foco | Anillo nativo en la casilla; anillo blanco en los botones de la barra | Teclado |
| Activo | Filas elegidas con `--dm-seleccion`; barra visible con «N seleccionadas» | Clic, Mayús+clic, espacio o Mayús+espacio, «todas» |
| Deshabilitado | No aplica | |
| Cargando | Contenido atenuado al 40 % y capa de esqueleto con pulso, sin cambiar el alto | Form de filtros por GET o petición de htmx |
| Error | No aplica: el error del envío va en el aviso de formularios.js | |
| Vacío | Sin filas no hay casillas y la barra no aparece | |
| Caso largo | 120 filas: «120 elegidas» en un renglón a 320 px con cuatro acciones (solo íconos, se desplazan de lado si no caben) | «Todas» en una lista larga |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| Barra: `opacity` y `transform: translateY(8px)` a `none` | `--dm-curva` | Entra 180 ms, sale 120 ms (literales) | Solo opacidad, sin desplazamiento |
| Barra: `visibility` | | Cambia al final de la salida | Igual |
| Capa de esqueleto: `opacity` de 0 a 1 | `linear` | `--dm-rapido` (150 ms) tras 120 ms de espera | Sin animación |
| Contenido debajo: `opacity` a .4 | `linear` | `--dm-rapido` tras 120 ms | Igual (es color) |
| Bloques: pulso de `opacity` 1 → .5 | `ease-in-out` | 1.6 s en bucle | Sin pulso |

Verificación 2026-11-17, en Chromium con Playwright (`SeleccionTests.test_movimiento_de_la_barra` y `test_esqueleto_mientras_carga`).
Barra con la transición alargada a 2 s por hoja inyectada: a 300 ms la opacidad está entre 0 y 1 y el desplazamiento entre 0 y 8 px; x y ancho a media transición son los del destino, y en y solo se mueve lo que falta de los 8 px.
Cambiar el conteo (1, 2, 1) no mueve la caja.
Con movimiento reducido, durante toda la entrada `transform` es `none` y queda el fundido.
Esqueleto: la capa arranca en opacidad menor a .2, a 200 ms va subiendo y a 500 ms está en 1; los bloques pulsan; el alto de los resultados no cambia.
Captura a media transición: `componentes/seleccion-barra-medio.png` bajo `DJANGOM_CAPTURAS`.
Sin verificar a ojo en un teléfono real.
Nota contra la skill `movimiento`: la barra usa 180 y 120 ms literales y no un token; están dentro de lo que pide la skill para un popover y no se cambiaron.

## Qué copia cada CRM y qué viste

Copia: el marcado de la tabla y de la barra (con el templatetag), los botones de la barra como `<button formaction>` del form real, `data-confirmar` en las acciones peligrosas y `[data-dm-resultados]` en el contenedor de resultados.
Viste: el fondo, la sombra y el radio de la barra, y el color de la fila elegida, por tokens o sobre `.dm-barra-seleccion-caja` en su CSS.

## Pruebas

`tests/componentes/seleccion.py::SeleccionTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_arranque_y_barra_oculta`: `ui/seleccion` arrancado, barra oculta y filas sin elegir.
- `test_raton_rango_todas_y_esc`: Mayús+clic para un rango, «todas» a medias y completa, clic en la celda sin abrir la fila, Esc limpia y se anuncia.
- `test_teclado_espacio_rango_y_foco_de_vuelta`: espacio y Mayús+espacio; quitar desde la barra devuelve el foco a la última casilla tocada.
- `test_todas_salta_las_deshabilitadas`: «todas» no marca una casilla `disabled`, y el conteo y el estado a medias la ignoran.
- `test_envio_manda_las_marcadas`: el botón de la barra envía exactamente las casillas marcadas.
- `test_movimiento_de_la_barra`: ver «Movimiento».
- `test_esqueleto_mientras_carga`: con los eventos de htmx, entrada tras 120 ms, pulso, alto igual y se va al terminar.
- `test_esqueleto_reducido_sin_pulso`: sin animación con movimiento reducido.
- `test_telefono_toque_y_caso_largo`: a 320 px con toque, «120 elegidas» en un renglón dentro de la pantalla, casilla con relleno en la tarjeta, toque que desmarca y «Elegir todas» visible, de 44 px, que elige la página con el dedo.
  Si «Elegir todas» no recibe el toque (oculta o tapada) falla en el acto con ese mensaje, y su contexto táctil usa las esperas de `EnNavegador`, no los 30 s de Playwright.
- `test_capturas`: 320, 390 y 1200 px con tres filas elegidas.

Además: `tests/test_seleccion.py` (templatetag, CSS, y el esqueleto con el GET real de filtros, leído con un MutationObserver porque la página se va enseguida).

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.seleccion
```

## Límites

En el teléfono el `thead` se oculta, pero la celda de la casilla de «todas» queda a la vista como un renglón de 44 px sobre las tarjetas con el texto «Elegir todas» (CSS, dentro de `@media (scripting: enabled)`); es la misma casilla, con el mismo estado marcado o a medias.
Sin JavaScript no hay selección y el renglón no se muestra.
Una casilla `disabled` no se elige con «todas» ni con un rango y no cuenta en el conteo ni en el estado a medias; el CRM no necesita nada más.
Al quitar la selección desde la barra el foco vuelve a la última casilla tocada: `limpiar` la olvida después de pintar la barra.
