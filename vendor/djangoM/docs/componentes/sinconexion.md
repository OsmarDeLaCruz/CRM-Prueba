# Indicador sin conexión y cola

## Qué es y de dónde vino

Una píldora fija abajo a la izquierda que dice si hay señal, cuántos envíos esperan en la cola y si alguno hay que corregir; late mientras sube.
Es la cara visible de `djangom.sinconexion` (service worker, cola en IndexedDB con fotos, envíos idempotentes con `X-DM-Clave`).
En línea y sin pendientes no se ve: fijo abajo tapaba botones y títulos en el teléfono (MaxiFum, 2026-11-15).
La página del catálogo trae el indicador vivo y una copia quieta de cada estado.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/sinconexion/static/djangom/sinconexion/sinconexion.js` | Registra el service worker, crea y pinta el indicador, cola de formularios, pendientes |
| `src/djangom/sinconexion/static/djangom/sinconexion/cola.js` | IndexedDB, reenvío, estados de cada pendiente |
| `src/djangom/sinconexion/static/djangom/sinconexion/sinconexion.css` | Indicador, punto por estado, latido, pendientes, página sin señal |
| `src/djangom/sinconexion/templates/djangom/sinconexion/sw.js` | Service worker |
| `src/djangom/sinconexion/templatetags/djangom_sinconexion.py` | `{% sinconexion_cabecera %}`: manifiesto, CSS, JS y configuración |
| `tests/componentes/sinconexion.py` | Página del catálogo, `RAIZ` con las rutas de `tests/sinconexion_urls.py` y pruebas |
| `tests/templates/componentes/sinconexion.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `[data-dm-sc-indicador]` | atributo | El indicador que crea el JS al final de `<body>`, con `role="status"` |
| `data-estado` en el indicador | atributo | `bien` (oculto), `sin`, `aviso`, `error`, `subiendo` |
| `.dm-sc-punto`, `.dm-sc-texto` | clase | Punto de color y texto |
| `form[data-dm-sinconexion="Título"]` | atributo | Formulario que, sin red, queda en la cola y sube solo |
| `[data-dm-sc-pendientes]`, `[data-dm-sc-descargar]`, `form[data-dm-salir]` | atributo | Lista de pendientes, bajar el día, vaciar al salir (contrato completo en `sinconexion.js`) |
| `--dm-bien-tinta`, `--dm-apagado`, `--dm-aviso-tinta`, `--dm-error-tinta`, `--dm-primario` | token | Color del punto por estado |
| `--dm-superficie`, `--dm-tinta`, `--dm-sombra-2`, `--dm-fuente`, `--dm-texto-sm` | token | La píldora |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo (`bien`) | No se ve; la región viva sigue para anunciar el cambio | En línea y sin pendientes |
| Hover | Sin cambio | |
| Foco | Anillo de 2 px en la píldora (es un enlace a pendientes) | Tab, cuando se ve |
| Activo | Lleva a la página de pendientes | Clic o Enter |
| Deshabilitado | No aplica | |
| Cargando (`subiendo`) | Punto del color primario que late; «Subiendo…» | La cola se está vaciando |
| Error (`error`) | Punto rojo; «N por corregir» | El servidor rechazó un envío (400) |
| Aviso (`aviso`) | Punto ámbar; «Entra para subir N pendientes» o «N pendientes» | Sesión vencida, o pendientes con red |
| Sin señal (`sin`) | Punto gris; «Sin señal» o «Sin señal · N pendientes» | `navigator.onLine` falso |
| Vacío | Igual que reposo | |
| Caso largo | «Sin señal · 128 pendientes» cabe a 320 px en una línea | Muchos pendientes |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| `opacity` del punto en `subiendo` (`dm-sc-latido`, de 1 a .35) | `ease-in-out` | 1 s, `alternate`, en bucle | No late (la animación vive dentro de `prefers-reduced-motion: no-preference`) |

Verificación 2026-11-17, en Chromium con Playwright (`SinConexionTests.test_movimiento_del_latido`), sobre la copia quieta de «subiendo».
Doce muestras a 90 ms a lo largo de un ciclo: la opacidad pasa por valores intermedios y nunca baja de .35; la caja de la píldora (x, y, ancho, alto) no cambia.
Con movimiento reducido `animation-name` es `none` y la opacidad queda en 1: el estado lo dicen el color y el texto.
Captura durante el latido: `componentes/sinconexion-latido-medio.png` bajo `DJANGOM_CAPTURAS`.
No se alargó la duración: es un bucle, y muestrear el ciclo entero cumple el papel de la media transición.
Contra la skill `movimiento`: el latido es movimiento constante (indicador de progreso) y la skill pide `linear`; con `ease-in-out` y `alternate` se lee como pulso y no como salto, y se deja así.
La aparición y desaparición de la píldora no se anima (pasa de `display: none` a visible); no se verificó el «subiendo» vivo, que dura lo que tarda el servidor local.

## Qué copia cada CRM y qué viste

Copia: `{% sinconexion_cabecera %}` en su base, `form[data-dm-sinconexion]` en las capturas de campo, vistas `@idempotente`, la regla de no mostrar nada en línea y sin pendientes, y los textos de cada estado.
Viste: colores del punto, sombra, letra y la esquina por tokens o con su CSS sobre `.dm-sc-indicador`; si su pantalla tiene algo fijo abajo a la izquierda, mueve la píldora.

## Pruebas

`tests/componentes/sinconexion.py::SinConexionTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_quietos`: los cinco estados con su texto y un color de punto distinto cada uno; `bien` oculto en el marcado real.
- `test_vivo_sin_red_cola_y_de_vuelta`: con el service worker instalado, en línea no se ve; sin red dice «Sin señal», el envío queda en la cola («· 1 pendiente»), Tab llega a la píldora con anillo, y al volver la red sube y se oculta.
- `test_movimiento_del_latido`: ver «Movimiento».
- `test_caso_largo_no_se_sale`: a 320, 390 y 1200 px la píldora larga no se sale ni desborda la página.
- `test_texto_propio_muy_largo_se_parte_y_no_se_sale`: un texto de 100 caracteres a 320 y 390 px se parte en renglones, no se sale ni da scroll horizontal.
- `test_capturas`: 320, 390 y 1200 px en `componentes/sinconexion-<ancho>.png`.

Además, sin repetir aquí: `tests/test_sinconexion_navegador.py` (fotos, 400 por corregir, sesión vencida, reenvíos sin duplicar, salir, día descargado) y `tests/test_sinconexion.py` (servidor).

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.sinconexion
```

## Límites

Las copias quietas usan el marcado de `crearIndicador()` escrito a mano: si el JS cambia su marcado, la página del catálogo se queda atrás (la prueba viva sí usa el real).
Un texto propio muy largo se parte en renglones y la píldora deja de ser una cápsula de una línea (radio de 16 px, no 999 px); no se verificó con un texto de varias líneas en un teléfono real.
El «subiendo» vivo no se probó en el catálogo.
