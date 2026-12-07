# Gráficas SVG

## Qué es y de dónde vino

Gráficas que el servidor dibuja en SVG: columnas, líneas, barras horizontales, embudo, divergente, apilada y semáforo.
Sin JS: se ven igual en pantalla, impresión y PDF.
El eje usa la escala modular de la casa (regla de Chamba, 2026-09-29 en 2romano): el paso sale del máximo visible con la escalera 1, 2.5 y 5 por potencia de diez, para dejar de 3 a 6 líneas contando la del 0.
Cada gráfica se dibuja en varios lienzos (`adaptable`) y la página muestra el que cabe en su panel con la letra a 11 px o más; gardenia la usó en su tablero.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/graficas/escala.py` | `escala_eje(maximo, …)`: paso e intervalos de la escalera |
| `src/djangom/graficas/svg.py` | `columnas`, `barras`, `embudo`, `divergente`, `apilada`, `semaforo`, `glifo`, `adaptable` y los lienzos |
| `src/djangom/graficas/lineas.py` | `lineas` y `Serie` |
| `src/djangom/graficas/tema.py` | `Tema` y `tema_actual()`: colores y fuente, por `DJANGOM["GRAFICAS_TEMA"]` |
| `src/djangom/graficas/static/djangom/graficas/graficas.css` | Container queries que eligen el lienzo visible |
| `src/djangom/formato.py` | `dinero_compacto` para el eje («$2.5 M», «$350 mil») y `dinero` para las cifras exactas |
| `tests/componentes/graficas.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/graficas.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `adaptable("anchos" | "medios", [(ancho, svg), …])` | función | La misma gráfica en cada lienzo de `LIENZOS_ANCHOS` o `LIENZOS_MEDIOS`, de mayor a menor |
| `graficas.css` cargada en la página | hoja | Sin ella se ven todos los lienzos apilados |
| `columnas(datos, formato, formato_eje, *, titulo, ancho, parciales, meta, texto_futuro)` | función | `None` es «por venir», no un cero; `parciales` va en el segundo color |
| `lineas(series, etiquetas, meta, formato, *, titulo, ancho, texto_hueco)` | función | `None` es un hueco que corta la línea |
| `barras(filas, *, titulo, ancho, maximo)` | función | `Fila(etiqueta, valor, texto, color, url)`; con `url` pasa a `role="group"` |
| Lista vacía | valor | Devuelve cadena vacía: la página pinta su `.dm-vacio` |
| `role="img"` y `aria-label` con todos los valores; `<title>` por barra o punto | ARIA | Lo trae el SVG |
| `text.eje`, `text.valor`, `text.cat`, `rect.por-venir` | clase | Ganchos para pruebas y CSS; el estilo va en atributos |
| `DJANGOM["GRAFICAS_TEMA"]` | ajuste | Colores de serie, rejilla, base, texto, tinta y fuente; no hay tokens `--dm-*` porque el SVG no depende de una hoja |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Columnas con eje modular, cifras sobre las barras si caben, meta con su rótulo | Datos del periodo |
| Hover | Sin estilo propio; el navegador muestra el `<title>` de la barra | Ratón |
| Foco | Solo en barras con enlace (`role="group"`): el anillo del enlace | Teclado |
| Activo | No aplica | |
| Deshabilitado | No aplica | |
| Cargando | No aplica: se dibuja en el servidor | |
| Error | No aplica | |
| Vacío | La función devuelve cadena vacía y la página pinta `.dm-vacio` | Sin datos |
| Por venir | Franja «Por venir» sin barras; con todo `None` y sin meta no hay eje, solo la franja y los meses | El año que empieza |
| Una sola serie | Línea con sus marcadores; el hueco corta la línea | `lineas([Serie(…)])` |
| Caso largo | Millones en el eje con «$2.5 M»; etiquetas largas recortadas con «…» y la cifra de nueve dígitos completa | `dinero_compacto` y `peor_caso` |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| Ninguna | | | |

Las gráficas no se animan: lo que el usuario lee o compara no se mueve por estilo (skill `movimiento`).
Verificación 2026-11-17, en Chromium con Playwright (`GraficasTests.test_sin_movimiento`): las barras sin transición ni animación.

## Qué copia cada CRM y qué viste

Copia: armar la gráfica en la vista con `adaptable` y los lienzos de su familia, `dinero_compacto` en el eje y `dinero` en las cifras, `None` para lo que no ha ocurrido, y un `.dm-vacio` propio cuando la función devuelve vacío.
Viste: colores y fuente con `DJANGOM["GRAFICAS_TEMA"]`; títulos y textos («Por venir», «Meta») por parámetro.

## Pruebas

`tests/componentes/graficas.py::GraficasTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_escala_modular_en_miles_y_millones`: pasos de 25 mil y de 2.5 M leídos del eje visible, de la escalera 1, 2.5 y 5, con 3 a 6 líneas desde el 0.
- `test_un_lienzo_por_panel_y_sin_desborde`: a 320, 390 y 1200 px un solo lienzo visible por gráfica, dentro de su panel, sin encoger por debajo de lo legible y sin desborde de página.
- `test_accesible_con_todos_los_valores`: `role="img"` y `aria-label` con el mes por venir, el parcial y el hueco.
- `test_sin_datos_y_por_venir`: vacío sin SVG con su `.dm-vacio`; todo por venir sin eje, con su franja y sus meses.
- `test_caso_largo_barras`: la cifra de nueve dígitos en la descripción y ningún texto fuera del lienzo a 320 y 1200 px.
- `test_sin_movimiento`: ver «Movimiento».
- `test_capturas`: 320, 390 y 1200 px.

Además: `tests/test_graficas.py` (incluye `test_todo_por_venir_sin_eje_inventado` y que con datos o con meta el eje no cambia) y `tests/test_graficas_lineas.py` (escala, SVG y lienzos contra `graficas.css`).

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.graficas
```

## Límites

Con todo por venir y una meta, el eje se dibuja (de 0 a la meta) porque sí significa algo; sin meta no hay eje.
Con todos los valores en 0 (no `None`) y sin meta, `columnas` sí dibuja el eje, de 0 a 2 (0, 1, 2) con barras vacías: 0 es un dato, no un hueco, y la escala mínima es la de `escala_eje`.
Sin container queries (navegadores viejos) se ve siempre el lienzo mayor, encogido.
El `<title>` de cada barra solo aparece con ratón: en táctil la cifra se lee del rótulo o de la descripción.
