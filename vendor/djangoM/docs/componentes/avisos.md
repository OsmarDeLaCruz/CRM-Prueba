# Avisos

## Qué es y de dónde vino

Avisos flotantes (toasts): la respuesta de una acción que no cambia de página, en una región viva que lee el lector de pantalla.
Vienen de cimejal y Creativo (aviso dentro del diálogo abierto, errores que se quedan) y de COEBSA 2026-10-29 (al salir uno, los vecinos se acomodan sin saltar).

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/nucleo.js` | `djangomUi.avisar`, región viva, cierre, pausa con puntero o foco, aviso dentro del diálogo |
| `src/djangom/ui/static/djangom/ui/dialogos.js` | Al cerrar un diálogo, sus avisos vuelven a la página |
| `src/djangom/ui/static/djangom/ui/app.css` | `.dm-toasts`, `.dm-toast[data-tono]`, entrada y salida |
| `tests/componentes/avisos.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/avisos.html` | Plantilla de la página |

## Contrato

`djangomUi.avisar(texto, tono, { accion: { texto, alPulsar } })` crea el aviso y lo devuelve.
Un form `data-dm-form` que responde bien saca su `mensaje` como aviso de éxito; un error de validación no es aviso, va en el form.
Los `messages` de Django salen en la base como `.dm-aviso` en línea; `template#dm-avisos-servidor` los pasa a la región viva.

| Pieza | Tipo | Para qué |
|---|---|---|
| `.dm-toasts` | clase | Región viva (`aria-live="polite"`), abajo a la derecha; la crea nucleo.js |
| `.dm-toast` | clase | Un aviso; `role="status"` (bien, info) o `role="alert"` (aviso, error) |
| `data-tono` | atributo | `bien`, `aviso`, `error`, `info`: color del punto y si se va solo |
| `.dm-toast-texto`, `.dm-toast-accion`, `.dm-toast-x` | clase | Texto, botón de acción y cierre («Cerrar aviso») |
| `data-dm-saliendo` | atributo | Lo pone nucleo.js al empezar la salida; app.css baja el alto a cero |
| `template#dm-avisos-servidor` | elemento | Avisos del servidor que entran a la región viva tras cargar |
| `--dm-superficie`, `--dm-tinta`, `--dm-sombra-3`, `--dm-radio` | token | Fondo, texto, sombra y radio |
| `--dm-bien-tinta`, `--dm-aviso-tinta`, `--dm-error-tinta`, `--dm-info-tinta` | token | Color del punto de cada tono |
| `--dm-curva`, `--dm-rapido`, `--dm-normal` | token | Curva y duraciones de entrada y salida |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Tarjeta con sombra y punto del tono, abajo a la derecha; en menos de 500 px, a lo ancho con 8 px por lado | `avisar(...)` o respuesta de un form |
| Hover | Fondo tenue en la × y en la acción; el aviso de éxito pausa su tiempo | Puntero encima |
| Foco | Anillo de foco en la × o la acción; también pausa | Tab |
| Activo | La acción corre `alPulsar` y cierra el aviso | Clic, Enter o toque |
| Deshabilitado | No aplica: un aviso no se deshabilita | |
| Cargando | No aplica: el aviso es la respuesta, no la espera (la espera la lleva el botón, ver botones) | |
| Error | Punto rojo, `role="alert"`, se queda hasta la × | `avisar(texto, "error")` |
| Vacío | No aplica: sin avisos no hay región visible | |
| Caso largo | El texto envuelve (`overflow-wrap: anywhere`) dentro de 440 px o del ancho del teléfono | Mensaje de 190 caracteres con folio y RFC |

Éxito e info se van solos tras 8 s (70 ms por carácter si es más largo); aviso y error, nunca.
Con un `<dialog>` modal abierto, el aviso va dentro del diálogo (lo de fuera queda inerte) y vuelve a la página al cerrarlo.

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| Entrada: `opacity` 0→1 y `transform: translateY(8px)`→0 (`@starting-style`) | `--dm-curva` | `--dm-normal` (220 ms) | Solo opacidad, sin subir |
| Salida: `opacity`, `height`→0, `padding`, `margin-bottom: -8px` (`data-dm-saliendo`) | `--dm-curva` | `--dm-rapido` (150 ms) | Solo opacidad; los vecinos se acomodan de golpe al final |

Transiciones y no keyframes: un aviso que se cierra mientras entra sale desde donde iba.
La salida anima `height` a propósito: es la única forma de que los vecinos se acomoden sin salto (la skill `movimiento` admite `height` en acordeones, que es el mismo caso).
Cambio del 2026-11-17: los literales `.2s`, `.15s` y la curva repetida diez veces en app.css pasan a los tokens de ui.css.
La entrada sube de 200 a 220 ms (`--dm-normal`), dentro del rango de la skill para lo ocasional; la escala de djangoM tiene dos duraciones y no se inventa una tercera.
app.css declara los tres tokens en `:where(:root)` (sin especificidad) para el proyecto que no carga ui.css.

Verificación 2026-11-17, en Chromium con Playwright (`AvisosTests.test_movimiento_a_media_transicion_y_vecinos_quietos` y `test_movimiento_reducido`).
Entrada alargada a 2 s: a 300 ms la opacidad está entre 0 y 1 y el aviso todavía viene subiendo; en reposo, opacidad 1 y `transform: none`.
Salida del aviso de en medio, alargada: a 100 ms el de arriba ya bajó una parte y al final el resto, sin salto, con su `x` idéntica antes y después.
Movimiento reducido: alargada, a media entrada la opacidad va a medias y `transform` es `none`.
Capturas a media transición: `componentes/avisos-entrada-medio.png` y `avisos-salida-medio.png` bajo `DJANGOM_CAPTURAS`.
Teclado (× con Enter) y toque (390 px, a lo ancho, × de 28 px con área de toque de 44) cubiertos en `test_teclado_cierra_y_el_foco_no_cae_a_body` y `test_toque`.
Nota contra la skill: la salida alargada se corta a los 250 ms porque nucleo.js quita el aviso a la duración real más 100 ms; con la duración real no se nota, pero un CRM que suba `--dm-rapido` por encima de 150 ms debe subir también `SALIDA_AVISO_MS`.

## Qué copia cada CRM y qué viste

Copia: `avisar`, la región viva, los tiempos (éxito se va, error se queda), la pausa con puntero y foco, el aviso dentro del diálogo y la salida sin salto.
Viste: colores del punto, fondo, sombra, radio y tipografía por tokens `--dm-*`, o la posición de `.dm-toasts` con su propio CSS.

## Pruebas

`tests/componentes/avisos.py`, clase `AvisosTests`: contrato y roles, disparador real, ratón (acción y ×), área de toque de la × (`test_x_se_toca_en_44_px_sin_cambiar_su_aspecto`), pausa con el reloj de Playwright, teclado, diálogo, caso largo a 320/390/1200, movimiento, movimiento reducido, toque y capturas.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run python runtests.py tests.componentes.avisos
```

## Límites

No hay «Deshacer» con Ctrl/Cmd+Z ni aviso con cuenta regresiva: cimejal los tiene (app.js M6) y no se han subido.
La × se ve de 28 px y se toca en 44 (un `::after` invisible de `inset: -8px -6px -8px -10px`, 2026-11-26): a la derecha solo hay 6 px hasta el borde del aviso, así que el área no es simétrica y toma 10 px del hueco a su izquierda; puede tapar un trozo de la acción vecina; no se verificó en un teléfono real.
Sin JS no hay avisos flotantes: los `messages` quedan como `.dm-aviso` en línea.
