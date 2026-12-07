# Pestañas y vistas guardadas

## Qué es y de dónde vino

Dos barras de pestañas que son navegación, no `tablist`: cada una es un enlace que recarga la página, y la actual lleva `aria-current="page"`.
`_pestanas.html` (djangom.ui) separa las secciones de una ficha; `_vistas.html` (djangom.vistas) muestra las vistas guardadas de una lista, con las predefinidas, las propias y las compartidas.
En el teléfono las dos se desplazan de lado; dejar la actual a la vista y el degradado del lado con más pestañas viene de hatch-crm (2026-10-27) y lo hace una sola función para las dos barras.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/pestanas.py` | `elegir(request, opciones)`: actual y enlaces que conservan los demás parámetros y quitan la página |
| `src/djangom/ui/templates/djangom/ui/_pestanas.html` | La barra de secciones |
| `src/djangom/ui/static/djangom/ui/ui.css` | `.dm-pestanas`, subrayado de la actual, 44 px, foco hacia adentro y el degradado de 40 px por `data-dm-mas` (de las dos barras) |
| `src/djangom/ui/static/djangom/ui/navegacion.js` | Centra la actual y marca `data-dm-mas` en `.dm-pestanas` y en `[data-dm-vistas]` al cargar (y otra vez al cargar la tipografía), al desplazar y al cambiar el ancho |
| `src/djangom/vistas/templates/djangom/vistas/_vistas.html`, `vistas.css` | La barra de vistas (`{% vistas request %}`) y sus diálogos; el nombre largo se corta con «…» |
| `tests/componentes/pestanas.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/pestanas.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `actual, pestanas = elegir(request, [(clave, título[, cuenta])], parametro="pestana")` | función | La actual (o la primera) y los enlaces |
| `{% include "djangom/ui/_pestanas.html" with pestanas=… etiqueta=… %}` | plantilla | `nav.dm-pestanas` con `aria-label` |
| `aria-current="page"` | atributo | La actual: subrayado de 2 px del primario |
| `.dm-cuenta` | clase | Cuenta junto al rótulo; `None` no la pinta, `0` sí |
| `data-dm-mas="inicio\|fin\|ambos"` | atributo (lo pone navegacion.js) | Degradado del lado con pestañas fuera, en las dos barras |
| `{% vistas request %}` | etiqueta | Barra de vistas guardadas; `nav[data-dm-vistas]` |
| `--dm-primario`, `--dm-linea`, `--dm-linea-fuerte`, `--dm-tenue`, `--dm-tinta` | token | Subrayado, línea base, hover y texto |
| `--dm-rapido`, `--dm-curva` | token | Transición del hover en `.dm-pestanas` |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Rótulos tenues sobre una línea; la actual en tinta con subrayado del primario | Página |
| Hover | Rótulo en tinta y subrayado gris (`.dm-pestanas`, solo con `(hover: hover)`); fondo leve en las vistas | Ratón encima |
| Foco | Anillo hacia adentro (`outline-offset: -2px`), porque el desplazamiento de la barra recortaría uno por fuera | Tab |
| Activo | La pestaña actual (`aria-current`) | `?pestana=<clave>` o `?vista=<clave>` |
| Deshabilitado | No aplica: una sección sin permiso no se pinta | |
| Cargando | No aplica: cada pestaña es una navegación | |
| Error | No aplica: una clave desconocida cae en la primera pestaña | |
| Vacío | Sin opciones `elegir` da `("", [])` y la barra no tiene enlaces; una sola pestaña no desborda | Sección «Una sola pestaña» |
| Caso largo | Rótulos y cuentas de 3 y 4 dígitos no se parten: la barra se desplaza; una vista más ancha que la barra la llena y se corta con «…» (el `title` trae el nombre entero) | `?pestana=facturas`, vista «Clientes de Occidente con saldo vencido» |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| `color`, `box-shadow` del hover (`.dm-pestanas a`) | `--dm-curva` | `--dm-rapido` (150 ms) | Sin transición |

La barra de vistas no se anima (vistas.css no declara transición), y el desplazamiento hasta la actual es inmediato: cambiar de pestaña se hace muchas veces al día y la skill `movimiento` pide no animarlo.
Verificación 2026-11-17, en Chromium con Playwright (`PestanasTests.test_movimiento_del_hover_y_reducido`).
Hover alargado a 2 s con una hoja inyectada: a 250 ms el color está entre reposo y destino, y la caja de la pestaña es idéntica antes y después.
Con `reduced_motion="reduce"` la duración es 0 s.
Captura a media transición: `componentes/pestanas-hover-medio.png` bajo `DJANGOM_CAPTURAS`.
Nota contra la skill: el hover de color usa `--dm-curva` y la skill pide `ease`; en 150 ms no se nota y no se cambió.

## Qué copia cada CRM y qué viste

Copia: `elegir` en la vista (o enlaces con `aria-current`), la barra como `nav` y no como `tablist`, el desplazamiento con la actual a la vista y el degradado, el foco hacia adentro, los 44 px.
Viste: subrayado, colores, letra y cuenta por tokens `--dm-*`; los nombres de las secciones y vistas son del CRM.

## Pruebas

`tests/componentes/pestanas.py::PestanasTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_actual_y_cuenta`: actual marcada, sin `role`, cuentas (0 sí, `None` no), subrayado distinto y 44 px.
- `test_navega_y_conserva_los_demas_parametros`: el enlace lleva la pestaña, conserva `periodo` y quita `pagina`.
- `test_desborde_en_el_telefono`: a 390 px las dos barras dejan la actual a la vista y marcan los dos lados con `data-dm-mas`; al desplazar cambia el lado; a 1200 px no hay degradado.
- `test_una_sola_marca_de_desborde`: ningún `data-desborde`, ningún `vistas.js` y el mismo degradado de 40 px en las dos barras.
- `test_nombre_de_vista_largo_se_corta_y_se_lee_el_principio`: a 320 y 390 px la vista larga llena la barra, corta con «…» y no se sale por ningún lado; a 1200 px va entera.
- `test_teclado_foco_hacia_adentro`: Tab llega a la actual con anillo hacia adentro; Enter navega.
- `test_toque_desplaza_y_navega`: con toque, la barra marca «fin», la página no se desborda y tocar navega.
- `test_caso_largo_no_se_sale`: a 320, 390 y 1200 px ni la página se desborda ni una pestaña se parte.
- `test_movimiento_del_hover_y_reducido`: ver «Movimiento».
- `test_capturas`: `componentes/pestanas-pestana=documentos&vista=occidente-<ancho>.png`.

Además: `tests/test_ui.py::PestanasTest` y `tests/test_vistas.py` (servidor).

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.pestanas
```

## Límites

El desborde es una sola función (navegacion.js) y un solo CSS (ui.css): `vistas.js` y `data-desborde` se borraron en 0.15.
Por eso la barra de vistas ya no se desplaza ni marca el degradado sin `djangom.ui` (`base.html` o sus scripts); antes `vistas.js` bastaba.
La barra de vistas de esta página se arma con datos de mentira (sin modelo ni usuario): guardar, editar y borrar una vista se prueban en `tests/test_vistas.py`, no aquí.
El nombre cortado con «…» solo se lee entero en el `title` (ratón); en el teléfono no hay forma de verlo completo sin abrir la vista.
