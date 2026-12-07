# Catálogo de componentes

Una página viva por componente de interfaz en `/muestra/c/<nombre>/`, con todos sus estados, su documentación aquí y su prueba en navegador real.

## Qué es y qué no es

Decisión del usuario (2026-11-17): el catálogo es una **referencia probada de comportamiento**, no una interfaz impuesta.
La regla de siempre sigue: de djangoM se usa el código, y la interfaz de cada CRM se hace a su medida.
Un CRM o un módulo nuevo copia del catálogo el comportamiento (estados, contrato `data-*`, JS, movimiento y pruebas) y lo viste con su marca.
Nada aquí se uniforma entre clientes.

## Dónde vive cada pieza

| Pieza | Ruta |
|---|---|
| Vista, rutas y pruebas del componente | `tests/componentes/<nombre>.py` |
| Plantilla de su página | `tests/templates/componentes/<nombre>.html` (extiende `componentes/_base.html`) |
| Documentación | `docs/componentes/<nombre>.md` (copia de `_plantilla.md`) |
| Descubrimiento y clase base `Pagina` | `tests/componentes/__init__.py` |
| URLconf del catálogo | `tests/componentes_urls.py` (índice `/muestra/c/` y cada componente) |
| Prueba de contrato | `tests/test_componentes.py` |

El paquete se llama `componentes` y no `catalogo` porque `djangom.catalogo` (productos) y `tests/catalogo_urls.py` ya existen.

## Cómo se descubre

`tests/componentes_urls.py` recorre los módulos de `tests/componentes/` (los que no empiezan con «_») y monta cada uno en `/muestra/c/<nombre>/` con `include(modulo.urlpatterns)`.
No hay lista central: agregar un componente es agregar archivos, sin editar ninguno de otro.
`tests/test_componentes.py` carga con `load_tests` las clases de prueba de cada módulo, así que corren con la suite.

## Cómo agregar un componente

1. Crear `tests/componentes/<nombre>.py` (nombre en minúsculas, con guion bajo si hace falta).
   Debe definir `TITULO`, `RESUMEN` (una oración), `urlpatterns` con la ruta `""` (la página) y al menos una subclase de `Pagina` con `componente = "<nombre>"`.
   Las rutas se nombran `<nombre>` y `<nombre>_<algo>`: el catálogo monta todo sin espacio de nombres.
2. Crear `tests/templates/componentes/<nombre>.html`, que extiende `componentes/_base.html` y llena `{% block muestra %}` con una `<section class="cat-estado" data-estado="<estado>">` por estado (reposo, hover, foco, activo, deshabilitado, cargando, error, vacío, caso largo; el que no aplique se omite y se dice en el doc).
   La vista le pasa `titulo` y `resumen`.
   Los casos que la prueba toca llevan `data-caso="..."`, que es del catálogo y no del contrato del componente.
   CSS o JS propios del componente van en `{% block cabeza %}` o `{% block final %}`, desde sus estáticos del paquete.
3. Copiar `docs/componentes/_plantilla.md` a `docs/componentes/<nombre>.md` y llenar las ocho secciones.
4. Correr el contrato y la prueba del componente (abajo).

Un componente con datos o endpoints propios (tablero, hoja, paleta, firmas, sin conexión):

- Suma a su `urlpatterns` las rutas de su urlconf de pruebas: `urlpatterns = [path("", pagina, name="tablero"), *tablero_urls.urlpatterns]`, o `include(...)` con el prefijo que su JS espere.
- Si su JS o su service worker piden rutas absolutas, las pone en `RAIZ` (lista de `path`), que va a la raíz del sitio.
- Los datos se siembran en el `setUp` de su prueba (o en `setUpTestData` de una clase `TestCase` aparte); la página no siembra.
- Si necesita usuario, `self.abrir_pagina(usuario=...)` entra con su sesión.

## Cómo se prueba

```sh
# Contrato (sin navegador): doc por componente, secciones fijas, página que responde, índice.
uv run python runtests.py tests.test_componentes.ContratoTests

# Un componente en Chromium, con capturas a 320, 390 y 1200 px en <carpeta>/componentes/.
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run python runtests.py tests.componentes.<nombre>
```

La clase base `Pagina` (sobre `djangom.pruebas.navegador.EnNavegador`) trae:

- `abrir_pagina(sufijo="", usuario=None, pagina=None)`: carga `/muestra/c/<nombre>/<sufijo>`, espera el arranque de los scripts (`data-dm-listo`) y falla con cualquier error de JS o estático roto.
- `caja(selector)`: x, y, ancho y alto redondeados, para comparar antes y después de una interacción (que nada brinque ni cambie de ancho).
- `capturas(sufijo="", preparar=None)`: con `DJANGOM_CAPTURAS`, la página completa a 320, 390 y 1200 px.

Lo mínimo de cada prueba en navegador: sin errores de JS, componente arrancado, la interacción de verdad con ratón y teclado (y toque si aplica), el caso largo sin desbordar y las capturas.
Si el componente se anima, se carga la skill `movimiento` y se verifica en el navegador: reposo y destino, media transición alargada (`add_style_tag` con `transition-duration` largo), `x` antes y después, teclado, toque y movimiento reducido (`emulate_media(reduced_motion="reduce")`).
`docs/componentes/botones.md` y `tests/componentes/botones.py` son el patrón.

## Componentes

La lista vive en el índice `/muestra/c/`, que sale de los módulos de `tests/componentes/`: aquí no se lleva una tabla que cada agente tenga que editar.
