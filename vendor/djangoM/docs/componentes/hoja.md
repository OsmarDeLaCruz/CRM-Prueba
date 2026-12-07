# Hoja de edición por celda

## Qué es y de dónde vino

Una tabla que se edita celda por celda con el teclado de una hoja de cálculo, con guardado optimista y cambio masivo de varias filas.
Viene de la hoja de contactos de gardenia (Esc deshace, salir de la celda guarda, clic edita); el teclado de hoja de cálculo y el masivo son de djangoM.
La hoja viva está en `/muestra/c/hoja/viva/`, sobre el modelo `Cuenta` de las pruebas del módulo y sin módulo de permisos: edita quien tiene sesión.
No lleva el marco del catálogo porque `hoja.html` no tiene gancho de plantilla; la página del catálogo la presenta y enlaza.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/hoja/hoja.py`, `columnas.py` | `Hoja`, `Columna`, `Filtro`: declaración, permisos por fila y campo |
| `src/djangom/hoja/vistas.py`, `operaciones.py` | Página, guardado de celda, opciones, masivo y exportar |
| `src/djangom/hoja/templates/djangom/hoja/hoja.html` | Filtros, tabla, barra de masivo |
| `src/djangom/hoja/static/djangom/hoja/hoja.js` | Teclado, editores, guardado optimista, error, 409, destello |
| `src/djangom/hoja/static/djangom/hoja/masivo.js` | Casillas, rango con Mayús, barra y confirmación |
| `src/djangom/hoja/static/djangom/hoja/hoja.css` | Celda activa, editando, guardando, error, destello, teléfono |
| `tests/componentes/hoja.py` | Página del catálogo, hoja viva en `viva/` y pruebas en navegador |
| `tests/templates/componentes/hoja.html` | Página del catálogo (enlace a la hoja viva) |

## Contrato

El contrato completo está en el comentario inicial de `hoja.js`.

| Pieza | Tipo | Para qué |
|---|---|---|
| `[data-dm-hoja]` | atributo | Raíz; `data-url-celda`, `data-url-opciones`, `data-url-masivo`, `data-max-masivo`, `data-editores` |
| `tr[data-pk][data-titulo]` | atributo | Una fila y su nombre en avisos |
| `td[data-campo][data-original]` | atributo | Celda de datos y su valor crudo (detecta el conflicto); `aria-readonly="false"` si se edita |
| `[data-dm-hoja-anuncio]` | atributo | Región viva de lo guardado |
| `[data-dm-hoja-marca]`, `[data-dm-hoja-barra]` | atributo | Casilla de fila y barra de masivo |
| `.dm-hoja-editando`, `-guardando`, `-guardado`, `-error`, `.dm-hoja-error-texto` | clase | Estados que pone el JS |
| `Columna.ancho` | declaración | Ancho en caracteres, en pantalla y en Excel |
| `--dm-primario` | token | Anillo de celda activa y giro de guardando |
| `--dm-bien-fondo` | token | Color del destello |
| `--dm-error-tinta`, `--dm-error-fondo`, `--dm-error-linea` | token | Anillo y texto del error |
| `--dm-linea`, `--dm-superficie`, `--dm-radio` | token | Marco y celdas |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Tabla de layout fijo con encabezado pegajoso | Al cargar |
| Hover | El encabezado ordenable se subraya; una celda con error muestra su texto | Ratón |
| Foco | Celda activa con anillo por dentro; la tabla es una sola parada de Tab | Tab, flechas, clic |
| Activo (editando) | Editor sobre la celda (texto, número, dinero, lista, fecha, FK con búsqueda) | Enter, F2, espacio, una tecla o clic |
| Deshabilitado | Solo lectura: `aria-readonly="true"`, no abre editor | Columna `solo_lectura`, sin permiso o regla por fila |
| Cargando | Valor nuevo al 60 % con un giro a la derecha | Mientras va el guardado |
| Error | Anillo rojo, lo tecleado en cursiva y el motivo debajo con foco o puntero; Esc vuelve a lo guardado | 400 del servidor o sin red; 409 trae el valor de la otra persona |
| Vacío | Sin filas: el mensaje de la tabla | Filtros sin resultado |
| Caso largo | Lo que no cabe en `Columna.ancho` se corta con «…» y lleva el valor completo en `title`; la fila no crece | Nombre de 60 caracteres, cifra de 12 dígitos |
| Teléfono | Tarjetas de solo lectura (`data-etiqueta`), sin casillas ni barra | 640 px o menos |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| `background` del destello `dm-hoja-destello` (verde que se va) | `ease-out` | 1.4 s, una vez | Sin destello |
| Giro de `.dm-hoja-guardando::after` | `linear` | 0.8 s en bucle | Giro detenido |

Verificación 2026-11-17, en Chromium con Playwright (`HojaTests.test_movimiento_del_destello`).
Destello alargado a 8 s con una hoja inyectada: a 100 ms y a 900 ms el fondo es distinto entre sí y del de reposo; la celda conserva x y ancho mientras dura.
Al quitar la clase (1.5 s en `hoja.js`) el fondo vuelve exacto al de reposo.
Con movimiento reducido no hay animación (`animation-name: none`).
Captura a media animación: `componentes/hoja-destello-medio.png` bajo `DJANGOM_CAPTURAS`.
Contra la skill `movimiento`: el destello dura 1.4 s y anima `background`; se deja así porque confirma un guardado (retroalimentación) y no es una transición de estado.
Con movimiento reducido el destello desaparece del todo; la skill pide «menos, no cero», y lo que queda es el anuncio en la región viva y el valor confirmado.
El JS corta la clase a 1.5 s con un `setTimeout` que repite la duración del CSS (con 100 ms de margen).
Sin verificar: el giro de guardando a media vuelta (solo se comprobó su `animation-name`).

## Qué copia cada CRM y qué viste

Copia: la declaración `Hoja` (columnas, filtros, `puede_editar` por fila), el teclado, el guardado optimista con su error y su 409, el masivo con confirmación y el teléfono de solo lectura.
Viste: colores por tokens, `Columna.ancho` a la medida de sus datos y las acciones de la página.

## Pruebas

`tests/componentes/hoja.py::HojaTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_raton_guardando_y_destello`: clic edita, Enter guarda; con el POST retenido la celda está atenuada y gira; al responder, el valor del servidor y el destello.
- `test_error_de_celda_con_su_texto`: lista elegida con el ratón que el modelo niega, texto visible y Esc; valor que no pasa por teclado, anillo y texto con el puntero.
- `test_masivo_con_teclado`: Inicio a la casilla, espacio y Mayús+espacio, barra con conteo, confirmación con Enter.
- `test_caso_largo_y_telefono`: siete dígitos caben; nombre y cifra largos con «…» y `title`; a 320 y 390 px no se edita y la página no se desborda.
- `test_movimiento_del_destello`: ver «Movimiento».
- `test_capturas`: 320, 390 y 1200 px en `componentes/hoja-viva-<ancho>.png`.

Además, sin repetir aquí: `tests/test_hoja_js.py::HojaEnNavegadorTests` (recorrido de teclado, conflicto 409, FK con búsqueda, masivo con Mayús+clic), `tests/test_hoja.py` y `tests/test_hoja_acciones.py` (servidor).

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.hoja
```

## Límites

La página no lleva el marco del catálogo: `hoja.html` no tiene gancho de plantilla (`Hoja.plantilla` sería el cambio).
Una cifra más ancha que su columna se corta con «…»; el CRM ajusta `Columna.ancho` a sus montos.
La duración del destello vive en CSS y en JS.
La prueba del destello retiene el `setTimeout` de 1.5 s de `hoja.js` (lo reemplaza por una cola que suelta a mano) para que un runner lento no lo dispare antes de leer el fondo a media animación; la prueba no cubre que el temporizador exista con ese valor exacto más allá de que, soltado, quita la clase.
