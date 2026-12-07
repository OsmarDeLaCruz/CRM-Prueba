# Periodo

## Qué es y de dónde vino

El filtro de fechas de una lista o un tablero: un mes específico, un trimestre, un año, un rango (también abierto) o un atajo de calendario («Este mes», «Mes pasado», «Este año», «Año pasado»).
Regla de la casa: nunca una ventana que se mueve sola («últimos 90 días», «3/6/12 meses»); la prueba falla si una opción lo parece.
Une el filtro de cimejal (trimestre, barra, tope de rango) y el de Creativo (prefijo, rangos abiertos, avisos de fecha ignorada).
Dos formas: el selector `filtro.html` dentro de unos filtros, y la barra `barra.html` con flechas, menú de meses y segmentado.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/periodo/` (`_base.py`, `_lectura.py`, `_barra.py`, `_limites.py`) | `periodo_de`, `Periodo`, `barra_periodo`, límites |
| `src/djangom/periodo/templates/djangom/periodo/filtro.html` | Selector: tipo, mes, trimestre, año y rango |
| `src/djangom/periodo/templates/djangom/periodo/barra.html` | Barra: flechas, menú, segmentado, estado y aviso |
| `src/djangom/periodo/static/djangom/periodo/periodo.css` | Modo visible por `data-actual`, barra, menú, teléfono |
| `src/djangom/periodo/static/djangom/periodo/periodo.js` | Envío al cambiar; rango con fecha válida y pausa |
| `tests/componentes/periodo.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/periodo.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `periodo_de(request.GET, hoy, prefijo="", defecto="este_mes")` | función | Lee el periodo; nunca falla, lo inválido va a `periodo.aviso` |
| `{% include "djangom/periodo/filtro.html" %}` | plantilla | Dentro de un `<form method="get">`; `etiqueta_periodo` cambia el título |
| `{% include "djangom/periodo/barra.html" %}` | plantilla | Con `periodo` en el contexto (y `barra` o `acciones` opcionales) |
| `[data-periodo][data-actual="mes\|trimestre\|anio\|rango"]` | atributo | Qué controles se ven; el JS lo cambia al elegir tipo |
| `[data-periodo-tipo]` | atributo | Select del tipo: cambiarlo envía (Rango espera una fecha) |
| `[data-periodo] [data-autosubmit]` | atributo | Mes, trimestre y año envían al cambiar |
| `[data-periodo-anterior]`, `[data-periodo-siguiente]` | atributo | Flechas de la barra; apagada con `aria-disabled` si el periodo aún no empieza |
| `.dm-periodo-aviso` | clase | `role="status"`: qué se ignoró |
| Parámetros | GET | `periodo=mes&mes=M&anio=Y`, `periodo=trimestre&t=N&anio=Y`, `periodo=anio&anio=Y`, `periodo=rango&desde=…&hasta=…`, `periodo=<atajo>`; con prefijo, `<p>_periodo`… |
| `PERIODO_ANIO_MIN`, `PERIODO_ANIOS_ADELANTE`, `PERIODO_MAX_ANIOS_RANGO` | ajuste `DJANGOM` | Límites |
| `--dm-activo-fondo`, `--dm-activo-tinta`, `--dm-linea`, `--dm-aviso-tinta` | token | Elegido, bordes y aviso |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Selector: tipo y su valor (mes y año juntos); barra: flechas, «Noviembre 2026», segmentado | Página sin parámetros (atajo «Este mes») |
| Hover | Flecha con borde más fuerte; summary del menú con fondo; mes del menú con fondo (lo activo conserva su fondo y su tinta); solo con `(hover: hover)`, en táctil no existe | Ratón encima (sin transición) |
| Foco | Anillo del navegador; dentro del menú y del segmentado, hacia adentro | Tab |
| Activo | Mes o modo elegido con `--dm-activo-fondo` y `aria-current`; menú abierto, que se cierra con Escape (cierra todos los abiertos, también con varias barras en la página, y el foco vuelve al summary del que lo tenía) y con clic o toque fuera | Clic o Enter en el summary |
| Deshabilitado | Flecha siguiente apagada y meses futuros rayados, sin enlace | El periodo de hoy |
| Cargando | No aplica: cada cambio es una navegación GET | |
| Error | Aviso ámbar «Se ignoró…» en su propio renglón | `?periodo=mes&mes=99&anio=2026` |
| Vacío | No aplica: siempre hay periodo (con `defecto=None` puede no haber, y la lista va sin filtro) | |
| Caso largo | En el teléfono, el rango baja a su renglón y la flecha siguiente se queda dentro | `?periodo=rango&…` a 320 px |

## Movimiento

No se anima: nada en periodo.css lleva transición y el menú abre de golpe.
Es un control que se usa decenas de veces al día y lo que cambia es una cifra que se lee; la skill `movimiento` pide no animarlo.
Verificado 2026-11-17 por lectura de periodo.css (sin `transition` ni `animation`); no hay nada que apagar con movimiento reducido.

## Qué copia cada CRM y qué viste

Copia: `periodo_de` en la vista, las dos plantillas, periodo.js, los atajos de calendario y la regla de nunca ventanas móviles, el prefijo si hay dos periodos en una página.
Viste: los tokens `--dm-*` de periodo.css en su `:root`, y el pegado de la barra bajo su barra superior (es del layout del CRM).

## Pruebas

`tests/componentes/periodo.py::PeriodoTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_regla_de_calendario_y_estados`: los cuatro tipos, ningún texto de ventana móvil, flecha siguiente apagada en el mes de hoy.
- `test_selector_envia_al_cambiar_tipo_y_mes`: tipo, año y atajo envían el form.
- `test_rango_espera_fecha_valida_y_pausa`: elegir Rango no envía; una fecha fuera de límites tampoco; una válida espera la pausa.
- `test_barra_flechas_menu_y_teclado`: flecha anterior, Tab y Enter al menú, meses futuros sin enlace, elegir mes, segmentado.
- `test_aviso_de_lo_ignorado`: el aviso con `role="status"`.
- `test_telefono_rango_no_se_sale`: a 320, 390 y 1200 px en Rango ni la página ni la flecha se salen.
- `test_toque_en_el_menu`: con toque abre el menú y la flecha navega.
- `test_menu_se_cierra_con_escape_y_fuera` y `test_toque_fuera_cierra_el_menu`: Escape devuelve el foco al summary; clic o toque fuera cierra y dentro no.
- `test_hover_solo_con_puntero_que_lo_tiene` y `test_hover_con_raton_sigue_funcionando`: con toque emulado (`hover: none`) el hover no pinta; con ratón sí.
- `test_escape_con_dos_barras_cierra_el_menu_con_foco`: con dos barras y los dos menús abiertos con el teclado, Escape cierra ambos y el foco vuelve al summary de la segunda, la que lo tenía.
- `test_hover_no_pisa_lo_activo`: con ratón, el modo activo del segmentado y el mes activo del menú no cambian de fondo ni de tinta.
- `test_capturas`: `componentes/periodo-<ancho>.png` y en Rango.

Además: `tests/test_periodo.py` (unas treinta pruebas del lado del servidor).

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.periodo
```

## Límites

periodo.js no usa el núcleo de djangom.ui: trae su propio `arrancar` y su guarda (`window.djangomPeriodo`), para servir sin el resto.
El hover va dentro de `(hover: hover)`; se verificó con toque emulado, no en un iPhone real.
El menú es un `<details>` nativo y sirve sin JS; Escape y clic fuera lo cierran solo con periodo.js (sin JS queda abierto hasta tocar el summary).
El cierre fuera escucha `pointerdown` en todo el documento, no solo en la barra.
