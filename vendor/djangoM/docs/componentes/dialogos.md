# Diálogos

## Qué es y de dónde vino

Diálogo modal sobre `<dialog>` nativo con foco atrapado y retorno de foco, y confirmación en un diálogo propio en vez de `confirm()`.
Origen: cimejal (app.js:150-284: `data-dialog`, `data-fill`, retorno de foco en Safari, cierre por fondo) y Creativo (foco al primer inválido y nunca a la X, H13 Enter sobre una opción, ajuste al teclado de iOS, confirmar de Pedidos y Producción).

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/dialogos.js` | Abrir, llenar, foco atrapado con centinelas, cierre por fondo, retorno de foco, iOS |
| `src/djangom/ui/static/djangom/ui/formularios.js` | `djangomUi.confirmar` y `data-confirmar` |
| `src/djangom/ui/static/djangom/ui/app.css` | `dialog.dm-dialogo`, `dialog.dm-confirmar`, fondo, centinelas y movimiento |
| `tests/componentes/dialogos.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/dialogos.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `dialog.dm-dialogo` | clase | Diálogo modal; su primer `h1-h3` le da nombre (`aria-labelledby`) |
| `data-dm-abrir="id"` | atributo | En el botón: abre `<dialog id>` como modal |
| `data-dm-llenar='{"campo": "valor", "action": "/x/"}'` | atributo | Llena el form y los `[data-dm-hueco]`; otro registro reinicia el form, el mismo conserva lo escrito |
| `data-dm-cerrar` | atributo | Cierra el diálogo que lo contiene |
| `data-dm-fijo` | atributo | El clic en el fondo no cierra (Esc sí) |
| `data-confirmar`, `-detalle`, `-boton`, `-peligro` | atributo | En un form o su botón: pregunta antes de enviar |
| `djangomUi.confirmar({titulo, detalle, boton, peligro})` | función | Promesa con `true` o `false` |
| `djangomUi.abrirDialogo(dlg, {abridor, llenar})` | función | Abrir desde código |
| `--dm-superficie`, `--dm-tinta`, `--dm-radio-grande`, `--dm-sombra-3` | token | Fondo, texto, radio y sombra |
| `--dm-curva`, `--dm-rapido`, `--dm-normal` | token | Movimiento |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Cerrado, nada en pantalla | |
| Hover | No aplica al diálogo; sus botones llevan el hover de botones | |
| Foco | Al abrir: primer inválido, `[autofocus]`, opción marcada o primer campo; nunca la X. En confirmar, «Volver» | Abrir |
| Activo | Abierto, modal, fondo velado, Tab da la vuelta dentro | `data-dm-abrir`, `confirmar()` |
| Deshabilitado | No aplica | |
| Cargando | Lo lleva el botón de envío (`.dm-ocupado`), ver botones | Envío del form |
| Error | Errores por campo y foco al primero inválido | Respuesta 400 con `errores` |
| Vacío | No aplica | |
| Caso largo | Título y detalle envuelven; contenido más alto que la pantalla desplaza por dentro con 12 px de margen | Confirmar de 110 caracteres, 18 partidas |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| Abrir: `opacity` 0→1 y `transform: scale(.96)`→1 (`@starting-style`) | `--dm-curva` | `--dm-normal` (220 ms) | Solo opacidad |
| Cerrar: lo mismo al revés, con `overlay` y `display` `allow-discrete` | `--dm-curva` | `--dm-rapido` (150 ms) | Solo opacidad |
| Fondo (`::backdrop`): `opacity` | `--dm-curva` | Igual que el diálogo | Igual |

El modal escala desde el centro (la skill exime a los modales del origen en el disparador) y entra desde `.96`, nunca desde 0.
Cierra más rápido que abre: la salida es la respuesta a una decisión del usuario.
Cambio del 2026-11-17: los literales `.2s` y `.15s` pasan a `--dm-normal` y `--dm-rapido`; la apertura sube de 200 a 220 ms, dentro de los 200-500 ms de la skill para modales.
No se iguala con la paleta (que ya no se anima, ver paleta.md): son componentes distintos, el diálogo se abre unas veces al día y la paleta decenas.

Verificación 2026-11-17, en Chromium con Playwright (`DialogosTests.test_movimiento_a_media_transicion` y `test_movimiento_reducido`).
Apertura alargada a 2 s: a 300 ms opacidad entre 0 y 1, escala entre .96 y 1 y el centro horizontal igual al del destino.
Cierre alargado: a 300 ms ya no está `open` y la opacidad va a medias (sale desvaneciéndose, no de golpe).
Movimiento reducido alargado: opacidad a medias y `transform: none`.
Capturas: `componentes/dialogos-abrir-medio.png` y `dialogos-cerrar-medio.png` bajo `DJANGOM_CAPTURAS`.
Sin verificar: Safari antes de 17.4 (sin `@starting-style` ni `allow-discrete`) abre y cierra sin animar, que es lo previsto.

## Qué copia cada CRM y qué viste

Copia: los atributos, el foco (al abrir, atrapado y de regreso), el cierre por fondo que empieza en el fondo, `data-confirmar` con «Volver» enfocado y el movimiento.
Viste: anchos (560 y 420 px), radio, sombra, color del fondo velado, tipografía del título y orden de los botones del pie.

## Pruebas

`tests/componentes/dialogos.py`, clase `DialogosTests`: teclado (foco, Tab atrapado, Esc, retorno), ratón (fondo, fijo), error al abrir, confirmar (Esc no envía, «Sí» envía una vez), caso largo a 320/390/1200, movimiento, movimiento reducido, toque y capturas.
Además: `tests/test_ui_js.py::test_confirmar_con_dialogo_propio` y `tests/test_navegador_recorridos.py::test_dialogo_abre_con_foco_y_cierra_con_esc`.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run python runtests.py tests.componentes.dialogos
```

## Límites

No hay confirmación en dos pasos con previa del servidor (Creativo `mover.js`); un CRM que la necesite la arma sobre `confirmar`.
El ajuste al teclado de iOS (`visualViewport`) no se verificó en un iPhone real.
