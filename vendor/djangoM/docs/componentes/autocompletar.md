# Autocompletar

## Qué es y de dónde vino

Un campo de texto que busca en un endpoint JSON mientras se escribe y guarda el id elegido en un hidden: el combobox de ARIA.
Reemplaza al `<select>` que con cientos de contactos o productos ya no se podía recorrer.
Nació en djangoM con los endpoints `buscar/` de contactos y catálogo; la captura de documentos lo usa en sus partidas.
Con el catálogo (2026-11-17) el error de búsqueda (sin red o error del servidor) se muestra en la lista; antes solo iba a la región viva oculta.
El mismo día subió de Creativo (`crm/static/crm/combobox.js`) el alta al vuelo («Agregar «X»») y Alt+↓ para abrir la lista.
En Creativo el alta quedaba pendiente hasta guardar el form; aquí va por un endpoint propio y queda elegida en el acto.

## Archivos

| Archivo | Qué trae |
|---|---|
| `src/djangom/ui/static/djangom/ui/autocompletar.js` | Búsqueda con pausa, lista, teclado, elegir, alta al vuelo, error y reinicio del form |
| `src/djangom/ui/static/djangom/ui/app.css` | `.dm-autocompletar*`: lista flotante, opción activa, vacío, error, 44 px táctiles, alto contraste |
| `src/djangom/ui/widgets.py` | `Autocompletar(url, attrs=None, placeholder=…, crear=None)`: widget de Django para un `ChoiceField` o `ModelChoiceField` |
| `src/djangom/ui/templates/djangom/ui/autocompletar.html` | Campo, hidden con el id, lista y región viva |
| `tests/componentes/autocompletar.py` | Página del catálogo, endpoints de prueba y pruebas en navegador |
| `tests/templates/componentes/autocompletar.html` | Plantilla de la página |

## Contrato

| Pieza | Tipo | Para qué |
|---|---|---|
| `input[data-dm-autocompletar="/url/"]` | atributo | El campo; busca con `?q=` tras 250 ms y espera `{"resultados": [{id, nombre, detalle?}], "mas": bool}` |
| `data-dm-autocompletar-valor="<id>"` | atributo | El id del hidden que viaja con el form |
| `data-dm-autocompletar-crear="/url/"` | atributo | Opcional (`crear=` del widget): sin coincidencia exacta la lista termina con «Agregar «texto»», que hace POST con `nombre` y espera `{id, nombre, detalle?}`; sin el atributo no hay alta |
| Alt+↓ / Alt+↑ | teclado | Abre la lista (también vacía: el endpoint decide qué ofrece sin texto) sin mover la opción activa; cierra |
| `.dm-autocompletar-crear[aria-disabled]` | clase | La opción de alta; `aria-disabled` mientras va el POST («Agregando…») |
| `role="combobox"`, `aria-controls`, `aria-expanded`, `aria-activedescendant` | ARIA | Los pinta el widget y los mueve el JS; el foco no deja el campo |
| `[data-dm-inicial]` | atributo | En el hidden: su valor al reiniciar el form |
| `[data-dm-autocompletar-estado]` | atributo | Región viva: «N resultados.», «Sin resultados.», «Elegido: …» o el error |
| `.dm-autocompletar-lista[aria-busy=true]` | ARIA | Pasados 300 ms sin respuesta: la lista se atenúa (opacidad .55) y, si estaba cerrada, muestra «Buscando…»; la región viva dice «Buscando…» |
| `.dm-autocompletar-opcion[aria-selected]` | clase | La opción activa del teclado: fondo y barra a la izquierda |
| `.dm-autocompletar-vacio[data-tono="error"]` | clase | Mensaje de error en la lista |
| `{"error": "…"}` en una respuesta con error | JSON | El texto que se muestra; sin él, el genérico de `enviarJSON` |
| `--dm-superficie`, `--dm-sombra-2`, `--dm-radio`, `--dm-radio-chico` | token | Lista flotante |
| `--dm-seleccion`, `--dm-primario`, `--dm-hover`, `--dm-tenue`, `--dm-error-tinta` | token | Opción activa, hover, vacío y error |

## Estados

| Estado | Cómo se ve | Cómo se llega |
|---|---|---|
| Reposo | Campo de texto con «Escribe para buscar»; con valor, el nombre del elegido | Al cargar |
| Hover | La opción toma `--dm-hover` | Ratón sobre la lista |
| Foco | Anillo del campo de `djangom.ui` | Clic o Tab |
| Activo | Lista abierta; la opción activa con fondo y barra del primario | Escribir; flechas para recorrer (dan la vuelta) |
| Deshabilitado | Campo gris sin escribir | `attrs={"disabled": True}` |
| Cargando | Sin indicador: la lista anterior se queda hasta que llega la nueva (250 ms de pausa) | Escribir |
| Error | La lista muestra el mensaje en `--dm-error-tinta` y la región viva lo anuncia | El endpoint responde con error o no hay red |
| Vacío | «Sin resultados.» en la lista y en la región viva | Nada coincide |
| Alta | Última opción «Agregar «texto»» en el primario; al elegirla, «Agregando…» en tenue y luego queda elegido lo creado | `crear=`, sin coincidencia exacta (sin acentos ni mayúsculas) |
| Error de alta | El mensaje del endpoint (o el de red) en la lista con `--dm-error-tinta`; nada queda elegido | Sin permiso (403), validación (400) o sin red |
| Caso largo | Nombre y detalle se parten dentro de la opción; «Hay más: escribe algo más preciso.» al final | Razón social y dirección largas, `mas: true` |

## Movimiento

| Propiedad | Curva | Duración | Movimiento reducido |
|---|---|---|---|
| Ninguna | | | |

La lista aparece y se va sin animación, como pide la skill `movimiento` para lo que se usa decenas de veces al día y se maneja con teclado.
Verificación 2026-11-17, en Chromium con Playwright (`AutocompletarTests.test_sin_movimiento`): lista y opción con `transition-duration` 0 s y sin animación.

## Qué copia cada CRM y qué viste

Copia: el widget en el form (`forms.ModelChoiceField(queryset, widget=Autocompletar(reverse_lazy("…:buscar")))`), un endpoint con el JSON del contrato que filtre por permisos, y el `{"error": …}` en sus respuestas de error.
Para el alta, `crear=reverse_lazy("…")` y una vista POST que en un CRM **es una acción del catálogo**: `acciones.ejecutar("contactos.crear", request.user, {"nombre": …})`, con su permiso, auditoría y la misma regla que siguen los agentes; nunca un `Modelo.objects.create` suelto.
Esa vista no duplica: si ya hay uno con ese nombre lo devuelve, porque con `"mas": true` la lista no ve todos los resultados.
Sin el permiso de alta, el CRM no pasa `crear=` (la opción ni aparece); el 403 de la vista es la segunda barrera.
Viste: la lista, la opción activa y el error por tokens; el texto de «Escribe para buscar» con `placeholder`.

## Pruebas

`tests/componentes/autocompletar.py::AutocompletarTests` (Chromium, `DJANGOM_NAVEGADOR=1`):

- `test_arranque_y_aria`: `ui/autocompletar` arrancado, ARIA del combobox y valor inicial.
- `test_teclado_completo`: escribir, «N resultados.», flechas con vuelta, Enter elige sin enviar, reescribir borra el id, Esc cierra, flecha reabre y Tab sale sin elegir.
- `test_raton_elige_y_envia`: el clic elige sin quitar el foco y el form envía el id.
- `test_reiniciar_devuelve_el_valor_inicial`: `form.reset()` devuelve texto e id.
- `test_sin_resultados`: «Sin resultados.» en la lista y la región viva; Enter no hace nada; sin `crear=` no hay «Agregar».
- `test_alt_flecha_abre_y_cierra`: Alt+↓ abre con el campo vacío sin opción activa; Alt+↑ cierra sin elegir.
- `test_agregar_al_vuelo_con_teclado`: «Agregar «X»» con espacios limpios, región viva, ↓ + Enter crea y elige sin enviar el form; lo creado se encuentra después sin acentos ni mayúsculas.
- `test_agregar_solo_sin_coincidencia_exacta`: con coincidencia parcial se ofrece, con la exacta (sin acentos ni mayúsculas) no; el clic crea sin quitar el foco.
- `test_alta_sin_permiso_muestra_el_error`: la vista exige permiso; el 403 se ve en la lista y nada queda elegido.
- `test_alta_sin_red_y_doble_enter`: «Agregando…» mientras va el POST, un segundo Enter no manda otra alta, y sin red el error se ve en la lista.
- `test_error_del_servidor_se_ve` y `test_error_de_red_se_ve`: el mensaje en la lista y la región viva; al volver la red se busca normal.
- `test_respuesta_vieja_no_tapa_a_la_nueva`: con la primera respuesta retenida, la que llega tarde no reemplaza a la última.
- `test_deshabilitado`: campo deshabilitado y sin lista.
- `test_toque_elige`: con toque, opción de 44 px si el puntero es grueso y el toque elige.
- `test_caso_largo_dentro_de_la_pantalla`: a 320, 390 y 1200 px la lista mide lo que el campo y nada se sale.
- `test_sin_movimiento`: ver «Movimiento».
- `test_capturas`: 320, 390 y 1200 px con la lista del caso largo abierta.

Además: `tests/test_navegador_recorridos.py::test_captura_con_autocompletar_partida_y_totales` (dentro de un diálogo: Esc cierra la lista y no el diálogo) y `tests/test_ui.py::AutocompletarApagadoTest`.

```sh
DJANGOM_NAVEGADOR=1 DJANGOM_CAPTURAS=/tmp/capturas uv run --extra navegador python runtests.py tests.componentes.autocompletar
```

## Límites

El indicador de «buscando» sale a los 300 ms: con un servidor más rápido no hay señal, y con uno lento la lista anterior sigue a la vista, atenuada, hasta que llega la nueva; con la lista cerrada se abre con «Buscando…». Un fallo de red lo reemplaza por el error.
El alta solo manda `nombre`: lo que pida más datos (RFC, tipo) va en un diálogo, no aquí.
Una búsqueda vacía con Alt+↓ depende del endpoint: los `buscar/` de contactos y catálogo dan lista vacía sin texto.
Si la sesión vence durante una búsqueda, `enviarJSON` lleva al login; la lista no lo explica.
