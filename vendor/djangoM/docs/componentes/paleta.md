# Paleta ⌘K

## Qué es y de dónde vino

Paleta de comandos: buscar o ejecutar desde el teclado los comandos de la página, los destinos del menú y lo que respondan las fuentes del servidor.
Nació en djangoM (`djangom.paleta`), con los atajos `g` + letra de fina; no tiene proyecto de origen con una versión mejor.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/paleta/static/djangom/paleta/paleta.js` | Abrir, filtrar, buscar en el servidor, flechas, ejecutar, atajos, ayuda «?» |
| `src/djangom/paleta/static/djangom/paleta/paleta.css` | Diálogo, lista, grupos, teclas y disparador |
| `src/djangom/paleta/templates/djangom/paleta/paleta.html`, `disparador.html` | `{% paleta %}` y `{% paleta_disparador %}` |
| `src/djangom/paleta/urls.py`, `vistas.py`, `_registro.py` | Búsqueda en el servidor por fuentes registradas |
| `tests/componentes/paleta.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/paleta.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `{% paleta %}`, `{% paleta_disparador %}` | plantilla | El diálogo (una vez por página) y el botón de la barra |
| `path("paleta/", include("djangom.paleta.urls"))` | URL | Sin ella, la paleta busca solo en la página |
| `data-dm-comando="Texto"` | atributo | Botón o enlace de la página que sale en «En esta página»; deshabilitado no sale |
| `data-dm-ir="Texto"` | atributo | Enlace dentro de `.dm-riel` o `[data-dm-riel]` que sale en «Ir a» |
| `data-dm-atajo="c"` | atributo | «g» y luego la letra le hace clic |
| `data-dm-paleta-contexto` | atributo | Etiqueta junto al campo (dónde está la persona) |
| `djangomPaleta.abrir()`, `.cerrar()`, `.ayuda()` | función | Desde el código del proyecto |
| `paleta.registrar_fuente(clave, titulo, funcion, icono=...)` | Python | Una fuente de resultados del servidor |
| `--dm-paleta-ancho` (640 px), `--dm-superficie`, `--dm-tinta`, `--dm-sombra-3`, `--dm-fuente` | token | Ancho, colores, sombra y letra |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Solo el disparador con «⌘ K» o «Ctrl K» | Carga |
| Hover | Fondo en la opción bajo el puntero | Ratón |
| Foco | El foco queda en el campo (combobox); la opción activa la marca `aria-activedescendant` | ⌘K, Ctrl+K, «/» |
| Activo | Abierta a 12 vh del borde de arriba, con fondo velado | Disparador, atajo o `abrir()` |
| Deshabilitado | Un comando deshabilitado no sale | `disabled` o `aria-disabled="true"` |
| Cargando | «Buscando…» mientras responde el servidor | Consulta con el mínimo de caracteres |
| Error | Una fuente que falla no tumba a las demás; sin red, quedan los resultados de la página | Fuente o red caída |
| Vacío | «Sin resultados para «…».» o «Nada que ofrecer en esta página.» | Consulta sin coincidencias |
| Caso largo | El comando de 93 caracteres cabe en la opción a 320 px | Página del catálogo |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| Ninguna: abre y cierra en seco | | 0 | Igual |

Cambio del 2026-11-17: antes entraba con keyframes `scale(.98)` + opacidad en 150 ms y salía en 100 ms `ease-out` (por eso el inventario la comparaba con los 150 ms del diálogo).
No se igualó con el diálogo: se quitó la animación.
La skill `movimiento` dice que lo que se usa más de 100 veces al día o se abre con un atajo de teclado (pone de ejemplo la paleta de comandos) nunca se anima: cualquier entrada se siente como demora.
Además usaba keyframes, que la skill no quiere en lo que se dispara seguido, y su cierre esperaba `animationend` con un respaldo de 200 ms.
paleta.js cierra ahora con `dialog.close()` directo; se quitaron `quieto()` y la clase `dm-paleta-saliendo`.

Verificación 2026-11-17, en Chromium con Playwright (`PaletaCatalogoTests`).
En el mismo cuadro en que se abre (ratón, ⌘K o toque): `open`, opacidad 1, `transform: none`, `getAnimations()` vacío y `transition-duration: 0s`; al cerrar (fondo, Esc, ejecutar), ya no está `open` sin esperar.
Igual con `reduced_motion="reduce"` (`test_teclado_y_movimiento_reducido`): sin animación no hay nada que reducir.
Captura: `componentes/paleta-abierta.png` bajo `DJANGOM_CAPTURAS`.
Las opciones no llevan transición de hover (cambio de color instantáneo), lo previsto para navegar una lista con las flechas.

## Qué copia cada CRM y qué viste

Copia: los atributos, las teclas, el combobox accesible, la búsqueda por fuentes con permiso y que no se anima.
Viste: ancho, radio, sombra, tipografía, íconos de las fuentes y el texto del disparador.

## Pruebas

`tests/componentes/paleta.py`, clase `PaletaCatalogoTests`: ratón, teclado y movimiento reducido, vacío y caso largo a 320/390/1200, toque que ejecuta, capturas, y el margen de 12 px a 320 (`test_margen_a_320_px_igual_al_del_dialogo`).
`tests/test_paleta.py::PaletaEnNavegadorTests`: el recorrido completo (filtrar, servidor, flechas, ejecutar, atajos, ayuda); `ContratoJsTests.test_sin_animacion_al_abrir_ni_al_cerrar` revisa que el CSS no traiga `animation`, `@keyframes` ni `transition`.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run python runtests.py tests.componentes.paleta tests.test_paleta
```

## Límites

A 320 px la paleta deja 12 px por lado y 12 px arriba, como el diálogo: el 8 px de antes venía de su `@media (max-width: 600px)` (`100vw - 16px`), no del diálogo nativo; ahora usa `100vw - 24px`.
Sin sesión (como en el catálogo) no pregunta al servidor; la búsqueda en el servidor la cubre `PaletaEnNavegadorTests`.
No se verificó en un teclado de iPad real (⌘K con teclado físico).
