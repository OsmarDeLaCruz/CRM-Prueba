# Filtros

## Qué es y de dónde vino

La barra de filtros de una lista: un `form method="get"` que se envía solo al cambiar un select o una fecha, plegable tras un botón en el teléfono, con «Más filtros» para lo secundario y chips para quitar cada filtro activo.
El envío automático viene de cimejal y Creativo (Chrome lanza `change` a media escritura de una fecha).
El plegable y la cuenta de activos vienen de COEBSA (2026-10-29).
Los chips de filtros activos son de `djangom.vistas` (`{% chips_filtros form %}`).

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/ui.css` | `.dm-filtros`, `.dm-filtros-plegable`, `.dm-filtros-mas`, sus cuerpos, la marca que gira, 44 px en el teléfono, movimiento reducido |
| `src/djangom/ui/static/djangom/ui/navegacion.js` | `[data-autosubmit]`, plegable por ancho, `[data-filtros-activos]` |
| `src/djangom/vistas/templates/djangom/vistas/_chips.html`, `vistas.css`, `templatetags/djangom_vistas.py` | Chips de filtros activos con su × |
| `tests/componentes/filtros.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/filtros.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `form.dm-filtros` | clase | La barra; los campos son `.dm-campo` (por ejemplo con `_campo.html`) |
| `<details class="dm-filtros-plegable"><summary>Filtros <span data-filtros-activos></span></summary><div class="dm-filtros-cuerpo">` | marcado | Abierto en escritorio (más de 640 px, también al cruzar el corte), cerrado en el teléfono; sin JS, cerrado y con su summary visible |
| `<details class="dm-filtros-mas"><summary>Más filtros <span data-filtros-activos></span></summary><div class="dm-filtros-mas-cuerpo">` | marcado | Filtros secundarios dentro del cuerpo |
| `[data-filtros-activos]` | atributo | El JS escribe « (n activos)» en el plegable y « (n)» en «Más filtros»; vacío sin filtros; el periodo no cuenta |
| `[data-autosubmit]` | atributo | En select o input: envía el form al cambiar; una fecha solo completa, válida y tras 700 ms sin cambios |
| `{% chips_filtros form %}` | etiqueta | Un chip por filtro con valor; su × es la URL sin ese filtro; «Quitar todo» con dos o más |
| `--dm-superficie`, `--dm-sombra-1`, `--dm-radio` | token | Tarjeta de la barra y botón del plegable |
| `--dm-control`, `--dm-normal`, `--dm-rapido`, `--dm-curva` | token | Alto del summary, giro de la marca y fondo del hover |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Escritorio: campos en un renglón, «Más filtros» como botón y «Filtrar»; teléfono: un botón «Filtros» a todo lo ancho | Sección «Barra de filtros» |
| Hover | El summary aclara su fondo, solo con `(hover: hover)` | Ratón encima |
| Foco | Anillo de 2 px del primario en el summary; los campos, como en Formularios | Tab |
| Activo | Plegable o «Más filtros» abierto: la marca gira hacia arriba; en escritorio el cuerpo de «Más filtros» baja a su renglón tras «Filtrar» y el summary se queda en su lugar | Clic, Enter o Espacio |
| Deshabilitado | No aplica a la barra; un campo deshabilitado no cuenta como activo | |
| Cargando | No aplica aquí: el envío es una navegación GET; la capa de espera es del esqueleto de `seleccion.js` | |
| Error | No aplica: una fecha inválida o a medias simplemente no se envía | |
| Vacío | Sin filtros: cuentas vacías y sin chips; sin resultados, el `.dm-vacio` de la lista | Página sin parámetros, o filtros sin coincidencias |
| Caso largo | La opción larga baja el campo a otro renglón; el chip corta su valor con «…» y deja la × adentro | `?vendedor=largo&ciudad=…` y la sección «Caso largo» |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| `transform` de la marca del summary (`::after`, gira y baja 4 px) | `--dm-curva` | `--dm-normal` (220 ms) | Sin transición: salta al destino |
| `background-color` del summary (hover) | `--dm-curva` | `--dm-rapido` (150 ms) | Sin transición |

El cuerpo del `<details>` no se anima: aparece de golpe (es un filtro que se usa decenas de veces al día; la skill `movimiento` pide nada o casi nada).
Verificación 2026-11-17, en Chromium con Playwright (`FiltrosTests.test_movimiento_de_la_marca_y_nada_brinca`).
Marca alargada a 2 s con una hoja inyectada: a 300 ms el `transform` está entre reposo y destino.
Al abrir «Más filtros» a 1200 px, la caja (x, y, ancho, alto) del summary y del botón «Filtrar» es idéntica antes y después: nada brinca.
Con `reduced_motion="reduce"` la duración es 0 s.
Captura a media transición: `componentes/filtros-marca-medio.png` bajo `DJANGOM_CAPTURAS`.
Sin verificar: en el teléfono, abrir «Más filtros» lo pone a todo lo ancho (es su diseño, no se midió como salto); a ojo en Safari, donde `::details-content` existe desde 18.4 y antes baja el details entero con su summary.
Nota contra la skill: el fondo del hover usa `--dm-curva` y la skill pide `ease` para color; en 150 ms no se nota y no se cambió.

## Qué copia cada CRM y qué viste

Copia: el marcado de los dos `<details>`, `data-filtros-activos`, `data-autosubmit` en selects y fechas (no en búsquedas de texto, que se envían con Enter), `chips_filtros` y el corte de 640 px.
Viste: tarjeta, botón del plegable, chips y marca por tokens `--dm-*`; qué filtros son secundarios lo decide cada lista.

## Pruebas

`tests/componentes/filtros.py::FiltrosTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_presentes_y_cuenta_de_activos`: sin filtros no hay cuenta ni chips; con tres, « (3 activos)» y « (2)»; escribir o marcar recuenta sin enviar.
- `test_plegable_por_ancho`: abierto y sin summary a 1200 px; cerrado y de 44 px a 390; se reabre al volver a 1200.
- `test_envio_automatico_del_select`: cambiar el select navega con el filtro; la × del chip lo quita.
- `test_fecha_solo_completa_y_tras_la_pausa`: un año a medias no envía; una fecha válida espera la pausa y luego envía.
- `test_teclado_en_el_telefono`: foco visible, Enter abre, Tab entra al primer campo, Enter envía.
- `test_toque_abre_el_plegable`: con toque abren el plegable y «Más filtros».
- `test_caso_largo_no_se_sale`: a 320, 390 y 1200 px ni la página ni un chip ni su × se salen.
- `test_movimiento_de_la_marca_y_nada_brinca`: ver «Movimiento».
- `test_capturas`: `componentes/filtros-<ancho>.png` y, con filtros y todo abierto, `filtros-estado=pagado&vendedor=largo&ciudad=Gua-<ancho>.png`.

Además: `tests/test_ui.py` (CSS) y `tests/test_vistas.py` (chips del lado del servidor).

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.filtros
```

## Límites

Una búsqueda de texto no se envía mientras se escribe (cimejal lo tiene en `app.js:745`; no está aquí).
Los atajos de fecha de cimejal (`data-atajos-fecha`) no están; el periodo tiene los suyos (ver Periodo).
Sin JS el plegable queda cerrado también en escritorio, con su summary visible para abrirlo.
El catálogo encontró que su propio marco (`componentes/_base.html`) dejaba que un contenido largo ensanchara la tarjeta de un estado a 669 px en una pantalla de 320; ahora la columna es `minmax(0, 1fr)`.
