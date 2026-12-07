# Formularios

## Qué es y de dónde vino

El campo de captura de djangom.ui: caja con etiqueta, control, ayuda y error, en una rejilla que se acomoda sola; más el comportamiento de envío.
El envío por fetch con errores por campo y resumen con foco viene de cimejal D2 y Creativo H09.
El un solo envío viene de Creativo (auditoría 2026-10-09: el doble clic duplicaba altas).
El borrador con la sesión vencida viene de cimejal n=20, t=23 y t=24, y de Creativo H37.
El catálogo (2026-11-17) encontró y arregló que el movimiento reducido no apagaba la transición del campo (ver «Movimiento»).

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/ui.css` | `.dm-form`, `.dm-campo`, `.dm-ayuda`, `.dm-errores`, foco, deshabilitado, error, 16 px y 44 px en táctil, movimiento reducido |
| `src/djangom/ui/static/djangom/ui/app.css` | `.dm-con-error`, `ul.dm-errores[data-dm-error]`, `.dm-resumen-errores`, `.dm-aviso-borrador` |
| `src/djangom/ui/templates/djangom/ui/_campo.html` | El campo de Django con sus clases y sus `aria-describedby` |
| `src/djangom/ui/static/djangom/ui/formularios.js` | Envío por fetch, errores por campo, resumen, un solo envío, `data-confirmar` |
| `src/djangom/ui/static/djangom/ui/borradores.js` | Borrador en sessionStorage cuando la sesión vence |
| `src/djangom/web/vistas.py` | `responder` y `errores_de`: el JSON que el JS entiende |
| `tests/componentes/formularios.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/formularios.html` | Plantilla de la página (`?estado=servidor` para el resumen del servidor) |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `{% include "djangom/ui/_campo.html" with campo=form.x %}` | plantilla | Etiqueta, control, ayuda y error con sus ids; `ancho="completo"` lo pone en un renglón |
| `.dm-form` | clase | Rejilla de columnas de 15rem; lo que no es campo toma el renglón entero |
| `.dm-campo`, `[data-dm-campo]` | clase, atributo | Caja de un campo: ahí va su error |
| `.dm-ayuda`, `.dm-errores` | clase | Ayuda y error bajo el control |
| `form[data-dm-form="recargar\|cerrar\|quedar"]` | atributo | Envío por fetch; con 400 o 422 pinta errores y resumen; con éxito recarga, cierra su diálogo o solo avisa; dispara `dm:guardado` |
| `[data-dm-errores-aqui]` | atributo | Dónde va el resumen (por defecto, al inicio del form) |
| `[data-dm-resumen-errores]` | atributo | Resumen pintado por el servidor (`role="alert" tabindex="-1"`): toma el foco al cargar y sus enlaces enfocan el campo |
| `input[type=hidden][data-dm-control="id"]` | atributo | El error de ese hidden va junto al control visible con ese id |
| `form[data-dm-sin-guardia]` | atributo | Apaga el un solo envío |
| `form[data-dm-borrador]`, `[data-dm-no-borrador]`, `body[data-entrar]`, `form[data-dm-salir]` | atributo | Borrador de formularios sin fetch, campo excluido, rutas del login, salir borra los borradores |
| `body[data-usuario]` | atributo | De quién es el borrador; sin él no se guarda |
| `--dm-linea-fuerte`, `--dm-primario` | token | Borde en reposo y en foco (con el anillo al 22 %) |
| `--dm-error-tinta`, `--dm-error-fondo` | token | Borde y texto del error, fondo del resumen y anillo del campo con error |
| `--dm-aviso-fondo`, `--dm-aviso-tinta` | token | Aviso de borrador recuperado |
| `--dm-control`, `--dm-rapido`, `--dm-curva` | token | Alto del control y transición del borde |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Borde `--dm-linea-fuerte`, sombra leve, etiqueta arriba y ayuda tenue abajo | Sección «Reposo» |
| Hover | Borde un poco más oscuro, solo con `(hover: hover)` y si no tiene foco ni está deshabilitado | Ratón encima |
| Foco | Borde `--dm-primario` y anillo de 3 px; contorno transparente que se ve en alto contraste | Tab o clic (sección «Foco») |
| Activo | No aplica: un campo no tiene estado presionado | |
| Deshabilitado | Fondo `--dm-fondo`, texto tenue, sin sombra, `cursor: not-allowed` | `disabled` |
| Cargando | El form lleva `aria-busy="true"` y el botón de envío `.dm-ocupado`; un segundo envío se descarta | Guardar con el POST en camino |
| Error | Borde de error, `aria-invalid`, texto bajo el control ligado por `aria-describedby`, resumen arriba con foco y enlaces; corregir un campo quita su error y su renglón | Guardar vacío (JS), sección «Error» (servidor) o `?estado=servidor` (resumen del servidor) |
| Vacío | No aplica: el campo vacío es el reposo; el «Elige…» del select es la opción vacía | |
| Caso largo | Etiqueta, ayuda y error se parten en renglones; el valor largo se desplaza dentro del control sin estirar la caja | Sección «Caso largo» (razón social de `peor_caso`) |
| Borrador | Aviso ámbar «Recuperamos lo que escribiste…» y los campos llenos, menos contraseñas | Sesión vencida (401) al guardar y volver a la página como la misma persona |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| `border-color`, `box-shadow` (hover y foco) | `--dm-curva` | `--dm-rapido` (150 ms) | Sin transición |

Verificación 2026-11-17, en Chromium con Playwright (`FormulariosTests.test_movimiento_a_media_transicion_y_reducido`).
Foco con Tab y la transición alargada a 2 s con una hoja inyectada: a 250 ms el borde está entre reposo y destino, y la caja del campo (x, y, ancho, alto) es idéntica antes y después.
Captura a media transición: `componentes/formularios-foco-medio.png` bajo `DJANGOM_CAPTURAS`.
Defecto encontrado y arreglado: la transición vivía dentro de la regla base del campo, de especificidad (0,2,1), y le ganaba al `transition: none` del bloque de movimiento reducido, de (0,1,1); con movimiento reducido el campo seguía animando.
Ahora la transición va en su propia regla `:is(.dm-campo, .dm-filtros) :is(input, select, textarea)`, de la misma especificidad que el bloque, que va después y gana; la prueba lo reproduce (duraciones de 0 s con `reduced_motion="reduce"`).
Efecto de lado: las casillas y radios de un `.dm-campo` también llevan la transición de borde y sombra, que en ellas no se ve (pintan con `accent-color`).
Nota contra la skill `movimiento`: el cambio de color usa `--dm-curva` (ease-out) y la skill pide `ease` para color; en 150 ms no se nota y no se cambió.
Sin verificar a ojo: el foco en Safari de iPhone (solo se comprueba la letra de 16 px que evita el acercamiento).

## Qué copia cada CRM y qué viste

Copia: `_campo.html` (o su marcado con los mismos ids y `aria-describedby`), `data-dm-form` con `responder` y `errores_de` en la vista, el resumen con foco, el un solo envío, el borrador con `data-usuario`, los 16 px y 44 px táctiles y el movimiento reducido.
Viste: bordes, radios, anillo, colores de error y aviso por tokens `--dm-*`; el orden y la rejilla del formulario son de cada pantalla.

## Pruebas

`tests/componentes/formularios.py::FormulariosTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_presentes_y_contrato`: cada estado en la página, ayuda ligada, error del servidor marcado y con borde de error, deshabilitado sin cursor de texto.
- `test_teclado_foco_visible`: Tab da borde del primario y anillo.
- `test_errores_por_campo_y_resumen`: guardar vacío pinta tres errores y el resumen con foco; el enlace enfoca el campo; corregir quita el error y baja la cuenta; Enter guarda una vez.
- `test_un_solo_envio`: doble clic y `requestSubmit` con el POST retenido mandan uno; `aria-busy` mientras va.
- `test_resumen_del_servidor_recibe_el_foco`: con `?estado=servidor` el resumen toma el foco y su enlace lleva al campo.
- `test_borrador_vuelve_tras_la_sesion_vencida`: el 401 guarda lo escrito sin la contraseña, vuelve al regresar y el borrador se consume.
- `test_caso_largo_no_se_sale`: a 320, 390 y 1200 px nada se desborda; etiqueta, ayuda y error largos se parten.
- `test_movimiento_a_media_transicion_y_reducido`: ver «Movimiento».
- `test_toque_letra_de_16_y_casilla_de_44`: con toque, letra de 16 px y renglón de casilla de 44 px que se marca al tocarlo.
- `test_capturas`: 320, 390 y 1200 px en `componentes/formularios-<ancho>.png` y `formularios-estado=servidor-<ancho>.png`.

Además: `tests/test_ui_js.py` (errores por campo, doble clic, confirmar, borrador para otra persona) y `tests/test_ui.py::CampoTest`.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.formularios
```

## Límites

`data-confirmar` vive en formularios.js pero no está en esta página: su prueba es `tests/test_ui_js.py` y su lugar natural es el catálogo de diálogos.
El borrador de un `form[data-dm-borrador]` (envío sin fetch) solo vuelve si se llega desde las rutas de `body[data-entrar]`; aquí se prueba el camino del 401 por fetch.
El campo de archivo, el autocompletar y la contraseña con ojo (cimejal) no están en esta página.
Un navegador cae en la red sin respuesta: el form se libera a los 20 s (`liberarDespues`), no antes.
