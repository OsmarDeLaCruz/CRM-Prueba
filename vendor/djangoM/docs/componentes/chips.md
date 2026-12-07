# Chips, estado, cuenta, tecla y fecha relativa

## Qué es y de dónde vino

Piezas chicas que dicen un dato de un vistazo: el estado de un registro con su tono, un contador, una tecla de atajo y una fecha relativa que se colorea por urgencia.
`.dm-estado` (punto de 6 px y texto sobre su tinte, al estilo de Attio y Linear) nació con el marco de djangom.ui; `.dm-chip` es el nombre viejo y se ve igual, para que las plantillas que ya lo usan no cambien.
`|cuando` y `|hace` salen de `djangom.formato.relativa`.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/ui.css` | `.dm-estado`, `.dm-chip`, `.dm-cuenta`, `.dm-kbd` y `kbd`, `.dm-cuando`, alto contraste |
| `src/djangom/ui/templatetags/djangom_formato.py` | Filtros `cuando` (con `data-urgencia`) y `hace` (sin ella) |
| `src/djangom/formato.py` | `relativa`: texto y urgencia contra hoy en la hora local |
| `src/djangom/ui/static/djangom/ui/navegacion.js` | `title` del chip cortado |
| `tests/componentes/chips.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/chips.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `.dm-estado[data-tono="bien\|aviso\|error\|info\|neutro"]` | clase y atributo | Estado con su tono; sin tono, neutro |
| `.dm-chip` | clase | Alias de `.dm-estado`; su tono `activo` es el `info` |
| `a.dm-estado` | marcado | Estado que lleva a algo: hover con contorno interior y foco visible |
| `title` | atributo | El texto completo cuando se corta con «…» |
| `.dm-cuenta` | clase | Contador junto a un título o una pestaña, cifras tabulares |
| `.dm-kbd`, `kbd` dentro de `.dm-cuerpo` o `.dm-pagina` | clase, elemento | Tecla de atajo |
| `{{ fecha\|cuando }}` | filtro | `<time class="dm-cuando" datetime title data-urgencia="vencido\|hoy\|pronto\|lejos">`; vacío si no es fecha |
| `{{ fecha\|hace }}` | filtro | Lo mismo sin urgencia, para actividad pasada |
| `--dm-bien-*`, `--dm-aviso-*`, `--dm-error-*`, `--dm-info-*`, `--dm-neutro-fondo` | token | Fondo y tinta de cada tono |
| `--dm-radio-chico`, `--dm-tenue`, `--dm-fondo`, `--dm-linea-fuerte` | token | Forma del chip, cuenta y tecla |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Tinte del tono con su punto; cuenta gris en píldora; tecla con borde interior | Secciones «Estado por tono», «Cuenta», «Tecla» |
| Hover | Solo si es enlace y con `(hover: hover)`: contorno interior del color del texto; el chip no se mueve | Ratón sobre `a.dm-estado` |
| Foco | Anillo de 2 px del primario a 2 px del borde | Tab a `a.dm-estado` |
| Activo | No aplica: el chip no es un botón; el tono `activo` de `.dm-chip` es un color, no un estado de interacción | |
| Deshabilitado | No aplica: un estado no se deshabilita, se pone en tono `neutro` | |
| Cargando | No aplica | |
| Error | Tono `error`; fecha vencida o de hoy en tinta de error | `data-tono="error"`, `data-urgencia="vencido\|hoy"` |
| Vacío | `\|cuando` de algo que no es fecha no pinta nada; la plantilla pone «—» con `default` | Sección «Vacío» |
| Caso largo | El chip no pasa del ancho de su caja y corta con «…»; la cuenta crece a lo ancho sin cambiar de alto | Sección «Caso largo» (razón social) y cuenta de 424 y 1250 |

## Movimiento

No se anima: el hover del chip enlace cambia su contorno de golpe (`transition-duration` de 0 s, comprobado en la prueba).
Es retroalimentación de un elemento chico que se recorre seguido; la skill `movimiento` pide nada o casi nada.
Verificado 2026-11-17 en Chromium (`ChipsTests.test_enlace_hover_y_foco_sin_moverse`): la caja (x, y, ancho, alto) es idéntica antes y después del hover.
No hay nada que apagar con movimiento reducido.

## Qué copia cada CRM y qué viste

Copia: las clases y `data-tono`, el mapeo de su estado de negocio a un tono (en su modelo o su plantilla), `|cuando` para vencimientos y `|hace` para actividad, `title` en lo que pueda cortarse.
Viste: los colores de cada tono y la forma (radio, punto) por tokens `--dm-*`; qué estado lleva qué tono es del CRM.

## Pruebas

`tests/componentes/chips.py::ChipsTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_y_tonos`: cinco tonos distintos, `.dm-chip` igual que `.dm-estado`, `activo` igual a `info`, punto de 6 px del color del texto.
- `test_enlace_hover_y_foco_sin_moverse`: hover visible solo en el enlace, sin transición ni movimiento; Tab da anillo de 2 px.
- `test_cuenta_de_varios_digitos`: mismo alto de 0 a 1250, mínimo 20 px de ancho, cifras tabulares.
- `test_fecha_relativa_por_urgencia`: vencido y hoy en tinta de error, pronto en la de aviso, lejos tenue; `title` y `datetime` siempre; `|hace` sin urgencia; vacío sin «None».
- `test_caso_largo_corta_con_elipsis`: a 320, 390 y 1200 px corta con «…» dentro de su caja; se mide en píxeles que el texto no llega al relleno derecho.
- `test_chip_cortado_con_el_marcado_de_los_crm`: el chip como lo escriben las plantillas (texto suelto, a veces con un enlace) corta con «…» y recibe `title` con el texto completo; si cabe, no lleva `title`; el `title` de la plantilla no se pisa.
- `test_toque_sin_hover_pegado_y_alto_contraste`: tras tocar, sin contorno pegado; con `forced-colors` el chip lleva borde.
- `test_capturas`: `componentes/chips-<ancho>.png`.

Además: `tests/test_ui.py::test_tonos_del_chip` y las pruebas de `djangom.formato`.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.chips
```

## Límites

`|cuando` calcula contra la fecha local del servidor: una página que se queda abierta pasada la medianoche dice «Hoy» de ayer hasta recargar.
Los chips de filtros activos (`.dm-chip-filtro`, con su ×) son de `djangom.vistas` y viven en la página de Filtros.
El chip es `inline-block` y no `inline-flex`: el texto suelto de un flex es un ítem anónimo al que `text-overflow` no llega, así que cortaba sin «…».
El punto es un `::before` en línea; un chip con un ícono o un hijo `display: flex` propio deja de cortarse con «…».
`navegacion.js` pone `title` (y `data-dm-rotulo`, para saber que es suyo) al chip cortado al cargar, con htmx y al pasar el puntero; uno que ya trae `title` no se toca.
Un chip cortado solo se lee completo con `title`, que no llega en táctil; si el texto importa entero, el CRM no lo mete en un chip.
