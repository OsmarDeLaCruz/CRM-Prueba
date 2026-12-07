# Nombre del componente

Copiar este archivo a `docs/componentes/<nombre>.md`, con el mismo `<nombre>` que `tests/componentes/<nombre>.py`.
Las ocho secciones `##` son fijas: `tests/test_componentes.py` falla si falta una, y las toma de este archivo.
Una oración por línea.

## Qué es y de dónde vino

Qué resuelve, en una o dos oraciones.
Proyecto y hallazgo de origen (cimejal D2, Creativo H09, MaxiFum 2026-11-15…).

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/<modulo>/static/djangom/<modulo>/<archivo>.css` | |
| `src/djangom/<modulo>/static/djangom/<modulo>/<archivo>.js` | |
| `tests/componentes/<nombre>.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/<nombre>.html` | Plantilla de la página |

## Contrato

Lo que el CRM pone en su HTML para que el componente funcione, y lo que puede cambiar sin romperlo.

| Pieza | Tipo | Para qué |
|---|---|---|
| `.dm-...` | clase | |
| `data-...` | atributo | |
| `--dm-...` | token que el CRM puede cambiar | |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | | |
| Hover | | |
| Foco | | |
| Activo | | |
| Deshabilitado | | |
| Cargando | | |
| Error | | |
| Vacío | | |
| Caso largo | | |

Un estado que no aplica se deja con «no aplica» y el porqué.

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| | | | |

Verificación: fecha, método (prueba, captura a media transición alargada, medida de `x` antes y después) y qué quedó sin verificar.
Si no se anima: decirlo y por qué.

## Qué copia cada CRM y qué viste

Copia: comportamiento, atributos, JS y pruebas.
Viste: colores, radios, sombras, tipografía y textos, por tokens `--dm-*` o con su propio CSS.

## Pruebas

Clase y archivo de cada prueba, y cómo correrlas.

## Límites

Lo que no hace, lo que no se verificó y su riesgo.
