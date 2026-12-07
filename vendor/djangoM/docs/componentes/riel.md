# Riel y cajón

## Qué es y de dónde vino

El menú de todo CRM: en escritorio, riel de íconos de 72 px que se abre a 240 px con rótulos encima del contenido; en el teléfono, barra con «Menú» que abre un cajón desde la izquierda.
Sacado de fina y Versa; regla de `~/Chamba/AGENTS.md` («Menú de todo CRM: colapsado por default»), secciones y pie de coebsa, iPad de MaxiFum 2026-11-15, salto de ancho de cimejal 2026-11-13.
El botón para dejarlo fijo y abierto desde 1200 px subió de coebsa (`nucleo/_barra_fija.html`, 2026-11-13) el 2026-11-17; allá se guardaba en una columna de su ficha de usuario, aquí en `djangom.ui.preferencias` (sin migración).

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/riel.css` | Riel de escritorio (solo CSS), cajón del teléfono y barra superior |
| `src/djangom/ui/static/djangom/ui/riel.js` | El cajón: abrir, foco, Esc, clic fuera, velo; fijar o soltar el menú al instante; `title` del rótulo cortado |
| `src/djangom/ui/preferencias.py` (`riel_fijo`, `RIEL_FIJO`), `vistas.py`, `urls.py` | La preferencia por persona y su POST (`djangom_ui:fijar_riel`) |
| `src/djangom/ui/templates/djangom/ui/_riel.html`, `_riel_entrada.html`, `_barra_superior.html` | Plantillas |
| `src/djangom/ui/menu.py`, `templatetags/djangom_menu.py` | `Entrada`, `Seccion`, `Marca`, `marcar_activa`, `barra_superior` |
| `tests/componentes/riel.py` | Página del catálogo y pruebas de movimiento, caso largo y cajón |
| `tests/templates/componentes/riel.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `{% include "djangom/ui/_riel.html" with menu=... pie=... marca=... rol=... %}` | plantilla | En el bloque `navegacion` |
| `[data-dm-riel]` | atributo | Contenedor; su valor opcional es la media query del cajón |
| `[data-dm-riel-boton]`, `[data-dm-riel-velo]` | atributo | Botón «Menú» (`aria-expanded`, `aria-controls`) y velo |
| `[data-dm-riel-abierto]` | atributo | Lo pone riel.js con el cajón abierto |
| `[data-dm-ir]`, `[data-dm-atajo]` | atributo | En cada enlace; los lee la paleta |
| `aria-current="page"` | atributo | La activa (raya al borde con el riel cerrado) |
| `--dm-riel-fondo`, `--dm-riel-tinta`, `--dm-riel-activo` | token | Colores |
| `--dm-riel-ancho` (240 px), `--dm-riel-cerrado` (72 px), `--dm-barra-alto` (56 px) | token | Medidas |
| `--dm-curva`, `--dm-rapido`, `--dm-normal` | token | Movimiento |
| `fijar=<url>` en el include | plantilla | Opcional: el botón «Menú fijo» (`form[data-dm-riel-fijar]`, `button[name=fija][aria-pressed]`); la URL es `{% url 'djangom_ui:fijar_riel' %}` con `path("ui/", include("djangom.ui.urls"))`. Sale solo con sesión y exige el procesador `django.template.context_processors.request` (sin él no hay `request.user` y el botón no sale) |
| `[data-dm-riel-fijo]` | atributo | En el riel: abierto con rótulos y contenido recorrido desde 1200 px; lo pinta el servidor (sin parpadeo) y riel.js lo cambia |
| `POST fija=1\|0` → `{"fijo": bool}` | JSON | Contrato de la vista; htmx recibe 204 y sin JS vuelve a `next` local |
| `DJANGOM["RIEL_FIJO"]` | ajuste | Defecto de quien no ha elegido (False: colapsado, la regla de todo CRM; coebsa lo pone en True) |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | 72 px de íconos; la activa con raya; secciones como rayas finas | Carga en 900 px o más |
| Hover | Abre a 240 px recortando, con sombra y rótulos | Ratón encima 80 ms (solo `hover: hover` y `pointer: fine`) |
| Foco | Abre igual que con hover; anillo en el enlace | Tab (`:focus-visible`; un clic no lo deja abierto) |
| Activo | Cajón abierto con velo; foco en el primer enlace | «Menú» en menos de 900 px |
| Fijo | Desde 1200 px, abierto a 240 px con rótulos, sin sombra, contenido recorrido; el pin del botón en `--dm-riel-activo` | «Menú fijo» o Enter/Espacio sobre él; queda guardado por persona |
| Deshabilitado | No aplica: una entrada sin permiso no se pinta (la filtra el proyecto) | |
| Cargando | No aplica | |
| Error | Si el POST de fijar falla, el riel vuelve a como estaba y sale un aviso de error | Sin red o sesión vencida |
| Vacío | Sin `menu`, solo marca y usuario | `menu` vacío |
| Caso largo | 22 entradas en 7 secciones, pie, logo, usuario de 39 caracteres; rótulo o sección más largo que 240 px termina en «…» | Página del catálogo |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| Riel: `clip-path` (abre recortando, sin cambiar ancho ni lugar) | `--dm-curva` | `--dm-normal` (220 ms), pausa 80 ms al abrir y 180 ms al cerrar | Sin animación, con la misma pausa |
| Riel: `box-shadow` | `ease` | `--dm-normal` | Sin animación, con la misma pausa |
| Rótulos, marca, usuario, títulos de sección: `opacity` | `ease` | `--dm-rapido` (150 ms), retraso 120 ms al abrir | Igual (se funden) |
| Cajón: `transform: translateX(-100%)`→0, `visibility` | `--dm-curva` | `--dm-normal` (220 ms) | Sin deslizarse: `opacity` 150 ms `ease` en su lugar |
| Velo: `opacity` | `--dm-curva` | `--dm-normal` | Igual |

Por qué dos curvas (lo que el inventario marcó como inconsistencia): el recorte es lo que se mueve y lleva la curva de entrada y salida; los rótulos solo se funden, y la skill `movimiento` pide `ease` para lo que cambia de color u opacidad sin moverse.
Se deja así a propósito.
Cambios del 2026-11-17: los literales 220, 200 y 150 ms pasan a `--dm-normal` y `--dm-rapido` (con respaldo); el cajón y el velo suben de 200 a 220 ms, dentro de los 200-500 ms de la skill para cajones.
Defecto corregido: con movimiento reducido el riel llevaba `transition: none !important` en todo, y eso quitaba también las pausas: cruzar el riel con el ratón lo abría y lo cerraba de golpe, y los rótulos aparecían en seco.
Ahora `transition-duration: 0s` solo en el riel: el recorte cambia sin animarse tras la misma pausa, y los rótulos se siguen fundiendo (la skill pide «menos y más suave, no cero»).
Prueba que lo reproduce: `RielCatalogoTests.test_movimiento_reducido_conserva_la_pausa`; `RielTests.test_con_teclado_abre_siempre` ahora espera la pausa en vez de leer el recorte en el acto.

Verificación 2026-11-17, en Chromium con Playwright (`tests/componentes/riel.py`).
Riel alargado a 2 s: a 700 ms el recorte va entre cerrado y abierto, y la caja del primer ícono, la del riel y la `x` del contenido son idénticas antes, a media transición y al final.
Cajón alargado a 2 s en 390 px con toque: a 600 ms su `x` va entre -300 y 0, y la `x` del contenido no cambia.
Cajón con movimiento reducido: a media transición `transform: none`, `x` 0 y opacidad a medias; Esc cierra y el foco vuelve a «Menú».
Capturas: `componentes/riel-abrir-medio.png`, `riel-cajon-medio.png` y `riel-largo-abierto.png` bajo `DJANGOM_CAPTURAS`.
Teclado y tableta táctil (iPad que dejaba el riel abierto): `tests/test_ui_navegador.py::RielTests`, que no se duplican aquí.

Fijar y soltar: el cambio es de golpe (`transition: none` en el riel fijo), a propósito y como en coebsa: es un cambio de disposición que se pide una vez, y deslizar el contenido 168 px sería más estorbo que ayuda.
Al soltarlo con el ratón encima, el riel sigue abierto por el hover y cierra con su pausa al salir.
Verificación 2026-11-17 (`RielFijoTests`, Chromium): `padding-left` del cuerpo 72 px → 240 px al fijar y de vuelta al soltar, `clip-path: none` y rótulos en opacidad 1 con el ratón fuera; a 1000 y 390 px la preferencia no aplica y el botón no sale.
No se verificó con movimiento reducido porque no hay animación que reducir.

## Qué copia cada CRM y qué viste

Copia: el riel colapsado que abre recortando, las pausas, `:focus-visible` y no `:focus-within`, el hover solo con ratón fino, el cajón con velo, foco y Esc, y el movimiento.
Si el cliente pide el menú fijo: `fijar=` en el include y las URLs de `djangom.ui`; con `DJANGOM["RIEL_FIJO"] = True` si lo quiere fijo de entrada (excepción a la regla, anotada en su `AGENTS.md`, como coebsa).
Viste: colores por `--dm-riel-*`, la marca (logo o monograma), los íconos, el orden de las secciones y la barra superior.

## Pruebas

`tests/componentes/riel.py`, clase `RielCatalogoTests`: movimiento a media transición, reducido con pausa, caso largo, cajón con toque y con teclado, capturas.
Clase `RielFijoTests` (Chromium): sin sesión no hay botón; fijar y soltar con ratón, guardado y la página recargada ya sale fija; teclado (Enter y Espacio); sin red revierte y avisa; dos o tres clics rápidos van en fila, el intermedio no se manda y queda guardado el último; a 1000 y 390 px no hay botón ni queda fijo; capturas `riel-fijo-<ancho>.png`.
Clase `FijarRielVistaTests`: sin sesión no guarda, GET da 405, JSON, htmx (204) y sin JS con `next` local, defecto por ajuste y por persona, y el HTML del servidor ya fijo.
`tests/test_ui_navegador.py::RielTests`: ratón sin mover nada, teclado, tableta táctil, capturas; `tests/test_ui_menu.py`: el HTML del servidor.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run python runtests.py tests.componentes.riel tests.test_ui_navegador.RielTests
```

## Límites

El `title` del rótulo cortado se pone al pasar el ratón, no al cargar: sin ratón (teclado, toque) no hay globo, y el nombre completo sigue en el texto para el lector de pantalla y la paleta.
El menú fijo solo existe desde 1200 px; de 900 a 1199 px dejaría menos de 960 px al contenido.
La preferencia es por persona, no por dispositivo: quien la fija en su escritorio ancho la ve igual en la laptop si pasa de 1200 px.
El cajón no se cierra arrastrando; no se verificó en un teléfono real.
