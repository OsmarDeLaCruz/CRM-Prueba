# Ficha de registro y línea de tiempo

## Qué es y de dónde vino

La pantalla de detalle de un registro: cabecera con ícono, título, estado, acciones y franja de claves; barra de etapas; actividad agrupada por día; y tarjetas de registros relacionados en la columna lateral.
Sigue el patrón de Salesforce (highlights panel y Path), Attio (línea de tiempo por día) y las related lists.
Los datos los arma el proyecto con `djangom.ui.registro` y se pintan con los tags de `djangom_registro`; el peor caso sale de `djangom.ui.peor_caso`.
Con el catálogo (2026-11-17) se corrigieron los puntos de las etapas compactas en el teléfono, que eran óvalos de 44 px y se salían de la cabecera.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/registro.py` | `Cabecera`, `Clave`, `Etapa`, `Evento`, `Relacionado`, `agrupar_por_dia`, `eventos_de_historial` y `ejemplo()` |
| `src/djangom/ui/templatetags/djangom_registro.py` | `{% cabecera_registro %}…{% endcabecera_registro %}`, `{% etapas %}`, `{% linea_tiempo %}`, `{% relacionados %}` |
| `src/djangom/ui/templates/djangom/ui/_cabecera_registro.html`, `_etapas.html`, `_linea_tiempo.html`, `_relacionados.html` | El marcado de cada pieza |
| `src/djangom/ui/static/djangom/ui/registro.css` | `.dm-ficha` y todas las piezas, con container queries en la cabecera |
| `src/djangom/ui/peor_caso.py` | Datos de peor caso y `cabecera()` al límite |
| `tests/componentes/registro.py` | Página del catálogo (`/muestra/c/registro/` y `largo/`) y pruebas en navegador |
| `tests/templates/componentes/registro.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `.dm-ficha` > `.dm-ficha-principal` + `.dm-ficha-lado` | clase | Dos columnas (la lateral de 360 px); una sola bajo 1024 px |
| `Cabecera(titulo, subtitulo, estado, estado_tono, icono, claves, etapas, nivel)` | datos | La cabecera; `nivel` del encabezado (2 si la página ya pinta un h1) |
| `Clave(etiqueta, valor, nota, tono)` | datos | Un dato de la franja; vacío o `None` se pinta «—» |
| `Etapa(nombre, estado)` | datos | `hecho`, `actual`, `alerta`, `perdida` o `pendiente`; la en curso lleva `aria-current="step"` |
| `Evento(cuando, titulo, detalle, icono, tono, autor, url)` | datos | Un renglón de la actividad; con hora si `cuando` es datetime |
| `Relacionado(titulo, filas, icono, cuenta, ver_todas, texto_ver_todas, vacio, limite)` | datos | Tarjeta lateral; `cuenta` es el total real |
| Tonos `bien`, `aviso`, `error`, `info`, `neutro` | valor | Los de `.dm-estado`; otro valor levanta `ValueError` |
| `.dm-etapas-compactas` | clase | La pone la plantilla con más de cinco etapas |
| `--dm-superficie`, `--dm-sombra-1`, `--dm-radio`, `--dm-linea`, `--dm-tinta`, `--dm-tenue` | token | Tarjetas y texto |
| `--dm-primario`, `--dm-primario-tinta`, `--dm-info-fondo`, `--dm-aviso-*`, `--dm-error-*`, `--dm-seleccion` | token | Colores de etapas, íconos y notas |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Ficha completa en dos columnas | `ejemplo()` o los datos del proyecto |
| Hover | Folio relacionado subrayado; «Ver todas» toma `--dm-hover` | Ratón, solo con `(hover: hover)` |
| Foco | Anillo de 2 px hacia adentro en folios, «Ver todas» y enlaces de la actividad | Teclado |
| Activo | Etapa en curso en `--dm-primario` (o aviso, o error si se perdió) | `Etapa(…, "actual" | "alerta" | "perdida")` |
| Deshabilitado | No aplica | |
| Cargando | No aplica: se pinta en el servidor | |
| Error | No aplica | |
| Vacío | Clave «—»; actividad «Sin actividad todavía.» (o el texto dado); relacionado con su frase de vacío y cuenta 0 | Datos vacíos |
| Caso largo | Título y subtítulo se parten entre palabras (el folio entero si cabe), claves y actividad dentro de su tarjeta, etapas en puntos en el teléfono | `/muestra/c/registro/largo/` con `peor_caso` |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| Ninguna | | | |

La ficha no se anima: el hover cambia color y fondo sin transición.
Verificación 2026-11-17, en Chromium con Playwright (`RegistroTests.test_sin_movimiento` y `test_teclado_y_hover`): `transition-duration` 0 s en etapas, «Ver todas» y eventos, y la caja de «Ver todas» idéntica antes y después del hover.

## Qué copia cada CRM y qué viste

Copia: armar los datos con `djangom.ui.registro` en su vista (o `eventos_de_historial` desde la auditoría), los tags de `djangom_registro` y el acomodo `.dm-ficha`.
Viste: colores por tokens, los íconos de cada evento y de cada relacionado, las acciones de la cabecera y los textos de vacío.

## Pruebas

`tests/componentes/registro.py::RegistroTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_y_estructura`: estados en la página, un solo título, una etapa en curso por barra, rótulos de día con `<time datetime>`, vacío, cuenta real y «Ver todos».
- `test_etapas_en_telefono_solo_nombra_la_en_curso`: a 390 px solo la en curso dice su nombre; las demás lo guardan para el lector.
- `test_etapas_compactas_en_escritorio`: con siete etapas la en curso no se corta y las pendientes llevan su número.
- `test_teclado_y_hover`: anillo en el folio con Tab; el hover de «Ver todas» no mueve nada.
- `test_caso_largo_no_desborda`: a 320, 390 y 1200 px sin desborde de página ni de tarjeta, «—» en vacíos y nunca «None», puntos de 10 px en el teléfono y el folio entero desde 390 px.
- `test_claves_con_correo_largo_caben_en_escritorio`: con un correo sin cortes y siete claves, cada clave queda dentro de la tarjeta a 900 y 1200 px.
- `test_claves_cortas_siguen_en_una_fila`: en el caso común la fila no se parte.
- `test_sin_movimiento`: ver «Movimiento».
- `test_capturas`: 320, 390 y 1200 px de la ficha normal y de la larga.

Además: `tests/test_ui_registro.py` (datos, rótulos de día, agrupar y HTML) y `tests/test_ui_peor_caso.py`.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.registro
```

## Límites

Desde 600 px de cabecera las claves van en una fila de columnas iguales (`flex: 1 1 0` con piso `min-content`).
Si la suma de lo que no se parte (una cifra, un correo) no cabe, la fila se reparte en varias, en vez de recortar las últimas claves.
Se eligió repartir en filas y no cortar con «…»: un correo cortado deja de servir para copiarlo, y una cifra nunca debe perder dígitos.
Con claves cortas la geometría es idéntica a la anterior (medida a 320, 390, 700, 900 y 1200 px).
La cabecera lleva `id="dm-cabreg-titulo"` fijo: una por página.
Bajo 260 px de tarjeta (teléfono de 320) el folio del título se parte a propósito antes que desbordar.
