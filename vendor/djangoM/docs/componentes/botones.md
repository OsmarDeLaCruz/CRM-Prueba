# Botones

## Qué es y de dónde vino

La acción de una pantalla: primario, secundario, peligro y fantasma, en tamaño normal o chico, con ícono o solo ícono.
Nació con el marco de `djangom.ui` (commit `14293b9`), de los botones de cimejal y Creativo.
El estado ocupado y el un solo envío vienen de Creativo (auditoría 2026-10-09: el doble clic duplicaba altas).
El botón de solo ícono (`.dm-btn-icono`) y el arreglo del rótulo largo se agregaron con el catálogo (2026-11-17).
El cargando sin cambio de ancho, también del 2026-11-17: antes el giro se sumaba al lado del rótulo y el botón crecía unos 20 px.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/ui.css` | `.dm-btn` y variantes, foco, deshabilitado, 44 px táctiles, movimiento reducido y alto contraste |
| `src/djangom/ui/static/djangom/ui/app.css` | `.dm-ocupado` (giro de cargando) |
| `src/djangom/ui/static/djangom/ui/formularios.js` | Un solo envío: marca el botón ocupado mientras va el POST |
| `src/djangom/ui/static/djangom/ui/navegacion.js` | `a[data-descarga]`: el botón ocupado mientras se genera el archivo, con su caja fija mientras cambia el texto |
| `tests/componentes/botones.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/botones.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `.dm-btn` | clase | Botón secundario; sirve en `<button>` y en `<a>` |
| `.dm-btn-primario` | clase | La acción principal, una por zona |
| `.dm-btn-peligro` | clase | Borrar, cancelar algo con dinero; el anillo de foco va en su tinta |
| `.dm-btn-fantasma` | clase | Acción terciaria, sin fondo hasta el hover |
| `.dm-btn-chico` | clase | Tablas y barras (30 px; 44 px en táctil) |
| `.dm-btn-icono` | clase | Solo ícono, cuadrado del alto del control; exige `aria-label` (y `title` si se quiere el nombre al pasar el ratón) |
| `.dm-ocupado` | clase | Cargando: giro y `cursor: progress`; formularios.js y navegacion.js la ponen y la quitan |
| `disabled` / `aria-disabled="true"` | atributo | Deshabilitado; en `<a>` va `aria-disabled` y `tabindex="-1"` |
| `form[data-dm-sin-guardia]` | atributo | Apaga el un solo envío (por defecto todo form POST manda un POST) |
| `--dm-primario`, `--dm-primario-oscuro`, `--dm-primario-tinta` | token | Color del primario, su hover y su texto |
| `--dm-error-tinta`, `--dm-error-linea` | token | Color del de peligro |
| `--dm-control`, `--dm-control-chico` | token | Alto (y ancho del de solo ícono) |
| `--dm-sombra-1`, `--dm-superficie`, `--dm-hover`, `--dm-fuente` | token | Superficie, sombra y letra |
| `--dm-curva`, `--dm-rapido` | token | Curva y duración del hover |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Secundario: superficie con sombra en capas; primario: fondo de marca con brillo interior de 1 px | Al cargar |
| Hover | Fondo un tono más claro (secundario) u oscuro (primario); el de peligro se rellena con su tinta | Ratón, solo con `(hover: hover)`: en táctil no queda pegado |
| Foco | Anillo de 2 px a 2 px de distancia, en `--dm-primario` (o la tinta de peligro) | Teclado (`:focus-visible`) |
| Activo | Encoge a 97 % desde el centro | Presionar con ratón o dedo |
| Deshabilitado | Opacidad .5, `cursor: not-allowed`, sin eventos | `disabled` o `aria-disabled="true"` |
| Cargando | Opacidad .7 (.5 con `aria-disabled`), el giro al centro y el rótulo transparente sin dejar su lugar: ni el botón ni sus vecinos se mueven (también en un `<button>` sin `.dm-btn`); una descarga muestra su rótulo en una nota bajo el botón y, para que la nota no herede la opacidad y baje de 4.5:1, ese botón va sin ella (opacidad 1: el giro y la nota dicen que está ocupado); el `position: relative` que ancla el giro no tiene especificidad (`:where`) y un botón del CRM con `position: absolute` o `fixed` conserva la suya; el de solo ícono cambia el ícono por el giro | `.dm-ocupado`, que pone el JS al enviar |
| Error | No aplica: el error va en el formulario o en el aviso, no en el botón | |
| Vacío | No aplica | |
| Caso largo | El rótulo se parte en renglones balanceados dentro del botón, centrado; nunca se sale | Un rótulo más ancho que su caja |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| `background-color`, `box-shadow`, `color` (hover) | `--dm-curva` | `--dm-rapido` (150 ms) | Sin transición |
| `transform: scale(.97)` (presión) | `--dm-curva` | 100 ms | Sin encoger |
| Giro de `.dm-ocupado::after` | `linear` | 0.8 s en bucle | Giro detenido (queda el arco quieto) |

Verificación 2026-11-17, en Chromium con Playwright (`BotonesTests.test_movimiento_a_media_transicion_y_reducido` y `test_raton_hover_y_presion`).
Hover alargado a 2 s con una hoja inyectada: a 250 ms el fondo está entre reposo y destino, y la caja del botón (x, y, ancho, alto) es idéntica antes y después.
Presión: `matrix(0.97, 0, 0, 0.97, 0, 0)` con el centro quieto a 0.5 px; con movimiento reducido no encoge y las duraciones son 0 s.
Captura a media transición: `componentes/botones-hover-medio.png` bajo `DJANGOM_CAPTURAS`.
Sin verificar a ojo: la presión en táctil real (iPhone, iPad); en la prueba con toque emulado solo se revisa que el hover no quede pegado.
Nota contra la skill `movimiento`: el hover de color usa `--dm-curva` (ease-out) y la skill pide `ease` para color; la diferencia en 150 ms no se nota y no se cambió.

## Qué copia cada CRM y qué viste

Copia: las clases y su jerarquía (una primaria por zona), el un solo envío de formularios.js, `aria-label` en el de solo ícono, los 44 px táctiles, el hover solo con `(hover: hover)`, el foco visible y el movimiento reducido.
Viste: colores, radio, sombras, letra y alto por tokens `--dm-*`; si el CRM quiere otra forma (píldora, borde), la escribe en su CSS sobre `.dm-btn` sin tocar el comportamiento.

## Pruebas

`tests/componentes/botones.py::BotonesTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_presentes_y_contrato`: cada estado en la página, solo ícono cuadrado y con nombre, deshabilitado sin eventos.
- `test_raton_hover_y_presion`: hover cambia el fondo sin mover el botón; presión encoge desde el centro; reducido no encoge.
- `test_teclado_foco_visible_y_envio`: Tab da anillo de 2 px, el de peligro en su tinta, Enter envía una vez.
- `test_cargando_un_solo_envio`: doble clic y `requestSubmit` con el POST retenido mandan uno; ocupado con giro y libre al responder; la caja del botón y la de su vecino (x, y, ancho, alto) iguales en reposo, ocupado y de vuelta.
- `test_descarga_ocupada_muestra_su_rotulo_sin_cambiar_el_ancho`: con la descarga retenida el `::before` trae «Generando PDF…» con relleno opaco, bajo el botón cambian los píxeles y el nombre accesible no se duplica; al terminar no queda el atributo.
- `test_nota_de_descarga_con_contraste`: con la descarga retenida y `aria-disabled`, la nota «Generando PDF…» da al menos 4.5:1, medida con su tinta y su fondo computados, la opacidad del botón y sus ancestros, y el fondo de la página.
- `test_ocupado_respeta_la_posicion_del_crm`: un `.dm-btn` y un `<button>` con `position: fixed` del CRM siguen fijos y en su lugar al recibir `.dm-ocupado`, con el giro encima.
- `test_boton_sin_dm_btn_ocupado_no_crece`: un `<button>` sin `.dm-btn` con `.dm-ocupado` conserva su caja y la de su vecino.
- `test_descarga_cargando_no_cambia_de_ancho`: `a[data-descarga]` con la descarga retenida: dice «Generando PDF…», su caja y la del vecino no cambian, y al terminar vuelve su texto sin estilo en línea.
- `test_icono_cargando_no_cambia_de_ancho`: el de solo ícono ocupado sigue cuadrado.
- `test_caso_largo_no_se_sale`: a 320, 390 y 1200 px, ni el texto ni el botón ni la página se desbordan.
- `test_movimiento_a_media_transicion_y_reducido`: ver «Movimiento».
- `test_toque_envia_sin_hover_pegado`: con toque, 44 px si el puntero es grueso, sin hover pegado, el toque envía.
- `test_capturas`: 320, 390 y 1200 px en `componentes/botones-<ancho>.png`.

Además: `tests/test_ui.py::CssTest::test_estados_de_los_botones` y `tests/test_ui_js.py::test_doble_clic_manda_un_solo_post`.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.botones
```

## Límites

En un `.dm-btn` con `a[data-descarga]`, «Generando PDF…» no cabe en el ancho fijo del botón: se ve en una nota bajo él (`data-dm-generando`, `::before` con alt vacío para que el lector no lo lea dos veces), alineada a su borde izquierdo y sin ocupar lugar; en un botón pegado al borde derecho de la pantalla la nota puede sobresalir.
En un enlace sin `.dm-btn` el rótulo se ve en el propio enlace, con el giro al lado y crece.
El `<button>` sin `.dm-btn` ocupado ya no crece (giro encima, rótulo transparente); un `<a>` o un `<input>` sin `.dm-btn` con `.dm-ocupado` sí sigue creciendo.
Con alto contraste forzado (`forced-colors`) se revisó solo emulado en Chromium (rótulo oculto, giro visible), no en Windows real.
Un `<a class="dm-btn" aria-disabled="true">` no deja de ser enlace para un lector de pantalla si le falta `tabindex="-1"`; el CRM lo pone.
No hay variante de éxito ni de aviso: la acción no lleva tono, el resultado va en el aviso.
