# Pad de firma

## Qué es y de dónde vino

Un lienzo donde se firma con el dedo, una pluma o el ratón; escribe el trazo normalizado en un campo oculto y el formulario se envía como cualquier otro.
Nació con `djangom.firmas` (firmas de conformidad en campo, con QR de verificación y PDF); el un solo puntero viene del consejo de la 0.12 (la palma abría otro trazo).
Valida en el navegador lo mismo que el servidor (`trazo.py`), porque una firma encolada sin señal que el servidor rechaza ya no tiene quien la corrija.
La página del catálogo es un formulario con `CampoFirma` que se envía a sí mismo, sin modelo.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/firmas/forms.py` | `CampoFirma` y `WidgetFirma` |
| `src/djangom/firmas/trazo.py` | Validación del trazo (mínimo y máximo de puntos, trazos, hora) |
| `src/djangom/firmas/templatetags/djangom_firmas.py` | `{% firma_campo form.campo %}`: etiqueta, widget, errores, CSS y JS |
| `src/djangom/firmas/templates/djangom/firmas/widget.html`, `campo.html` | Lienzo, barra y campo oculto |
| `src/djangom/firmas/static/djangom/firmas/firma.js` | Pointer events, un solo puntero, deshacer, borrar, validación, redibujo |
| `src/djangom/firmas/static/djangom/firmas/firmas.css` | Marco, guía, barra, foco |
| `tests/componentes/firmas.py` | Página del catálogo y pruebas en navegador |
| `tests/templates/componentes/firmas.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `[data-dm-firma]` | atributo | Raíz; `data-dm-firma-min`, `-max`, `-max-trazos` (los mismos límites que el servidor), `data-dm-firma-ubicacion` |
| `canvas[data-dm-firma-lienzo]` | atributo | El lienzo; recibe foco y Ctrl+Z deshace |
| `[data-dm-firma-estado]` | atributo | Región viva: «Sin firma.», puntos, «Falta la firma» |
| `button[data-dm-firma-deshacer]`, `button[data-dm-firma-borrar]` | atributo | Apagados mientras no hay trazo |
| `input[data-dm-firma-valor]` | atributo | JSON del trazo; si otro módulo lo escribe y despacha `change`, el lienzo se redibuja |
| `window.djangomFirma.todas()` | API | Arrancar raíces que llegan después (htmx) |
| `.dm-firma-campo`, `.dm-firma-error`, `.dm-firma-ayuda` | clase | Campo con etiqueta, error y ayuda |
| `--dm-primario` | token | Anillo de foco del lienzo |
| `--dm-linea-fuerte`, `--dm-superficie`, `--dm-tenue`, `--dm-error-tinta` | token | Marco, guía y error (también el borde del marco con error) |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Marco con la guía «Firma aquí»; «Sin firma.»; deshacer y borrar apagados | Al cargar |
| Hover | Sin cambio (el lienzo no es un botón) | |
| Foco | Anillo de 2 px por dentro del lienzo | Tab |
| Activo | Tinta siguiendo al primer puntero; los demás dedos se ignoran | Dibujar |
| Deshabilitado | Deshacer y borrar apagados sin trazo | Sin firma |
| Cargando | No aplica: el pad no hace fetch | |
| Error | Texto rojo bajo el campo (servidor) o en la región viva (cliente, al enviar sin firma o con pocos puntos) | Enviar sin firma |
| Vacío | Igual que reposo | |
| Caso largo | Etiqueta y ayuda largas se parten; el lienzo ocupa el ancho del campo | Etiqueta de 95 caracteres |

## Movimiento

No hay animación ni transición: el trazo sigue al puntero cuadro a cuadro.
Verificado el 2026-11-17 en Chromium: dibujar con el dedo no desplaza la página (`scrollY` igual antes y después).

## Qué copia cada CRM y qué viste

Copia: `CampoFirma` en su formulario con `{% firma_campo %}`, los límites del trazo, el un solo puntero, el requerido en cliente y servidor y el redibujo desde el campo oculto.
Viste: marco, guía, alto del lienzo y colores por tokens; el texto de la guía y los botones si su giro lo pide.

## Pruebas

`tests/componentes/firmas.py::FirmasTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_estados_presentes`: tres pads arrancados, botones apagados sin firma, error del servidor visible.
- `test_raton_dibuja_deshace_borra_y_envia`: dos trazos, deshacer, borrar, requerido en el cliente y envío que el servidor acepta.
- `test_teclado_foco_y_deshacer`: Tab al lienzo con anillo, Ctrl+Z, Tab sigue a los botones.
- `test_dedo_dibuja_un_trazo`: con toque emulado (CDP), un trazo, sin desplazar ni desbordar la página.
- `test_caso_largo_no_se_sale`: a 320, 390 y 1200 px el campo largo no se sale.
- `test_barra_alineada_en_telefono`: a 320 y 390 px el estado va arriba y los botones llenan el ancho del marco en un renglón; a 1200 px, todo en una fila.
- `test_error_del_servidor_pinta_el_marco_hasta_volver_a_firmar`: el marco con error toma el color del texto de error y lo pierde con el primer trazo.
- `test_capturas`: 320, 390 y 1200 px en `componentes/firmas-<ancho>.png`.

Además, sin repetir aquí: `tests/test_firmas_navegador.py` (dos dedos y la palma, mínimo de puntos, redibujo desde otro módulo, regreso tras un error, sin conexión, teléfono) y `tests/test_firmas_sinconexion_navegador.py` (cola sin conexión).

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.firmas
```

## Límites

Con poco ancho (bajo 460 px de campo, por consulta de contenedor) el estado ocupa su renglón y los dos botones se reparten el de abajo.
El error del servidor pinta el marco con `--dm-error-tinta` (`data-error` en `.dm-firma-campo`); el marco lo pierde al volver a firmar.
El lienzo no se dibuja con teclado; por eso el formulario pide además el nombre escrito.
El dedo se probó con toque emulado por CDP, no en un dispositivo.
