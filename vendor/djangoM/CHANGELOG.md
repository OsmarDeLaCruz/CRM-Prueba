# Cambios

Versiones de `djangom` por etiqueta de git (`uv add "djangom @ git+…@vX"`).

## 0.15.2 (2026-11-27)

Bug de coebsa (2026-11-26), reproducido en navegador con v0.8.1 y con el código igual en v0.15.1.

**Migraciones al subir:** ninguna.
**Al subir:** nada que cambiar en el CRM. El parche que coebsa puso en su plantilla (PR #6, la campanita no se pinta en la página de cambio) puede quedarse o quitarse.

- `CambioDeContrasenaMiddleware`: con una contraseña temporal, lo que el marco de la página de cambio pedía al cargar (una campanita con `hx-trigger="load"`, un sondeo, un fetch) recibía la orden de ir a esa misma página.
  - Con htmx, `HX-Redirect`: en Chromium con htmx 2, 174 recargas en 2.5 s y el `next` anidado en cada vuelta (`/cuenta/contrasena/?next=/cuenta/contrasena/%3Fnext%3D…`), sin dejar escribir la contraseña nueva.
  - Con el JS de `djangom.ui`, un 401 que `sesionVencida` seguía al `login` a los 1.5 s.
  - Ahora, si la página de origen (`HX-Current-URL` o `Referer`) es una vista de `WEB_VISTAS_SIN_CAMBIO`, no se manda a ningún lado. Un GET de htmx recibe 204 sin `HX-Redirect` y no pinta nada; lo demás, 403 JSON con el aviso y `X-CRM-Error: contrasena`.
  - Se reconoce también con el sitio bajo un prefijo (`SCRIPT_NAME`). Desde cualquier otra página sigue igual: `HX-Redirect` o 401 a la página de cambio con `next`.
- `djangom.sinconexion`: la cola trata ese 403 como sesión, no como rechazo. Un pendiente que intenta subir desde la página de cambio espera y sube al cambiar la contraseña, en vez de quedar «por corregir».
- Límite: un fetch que salga sin `Referer` (un proyecto con `Referrer-Policy: no-referrer` en todo el sitio, o `referrerPolicy` en la llamada) no deja ver la página de origen y sigue recibiendo el 401 que recarga; htmx no, porque siempre manda `HX-Current-URL`. `djangom.despliegue` fija `same-origin`.
  Un POST de htmx desde una página permitida recibe el 403 JSON: con `djangom.ui` sale el aviso; sin él, htmx no pinta nada.
- No probado: htmx 1.x (la prueba con htmx real fue con el 2 de coebsa, fuera del repo, porque djangoM no trae htmx; la de `tests/test_web.py` cuida el contrato del servidor) y Safari.

## 0.15.1 (2026-11-26)

Decisiones del usuario (2026-11-26): los archivos de la capa 1 de respaldos se cifran como el volcado, y el destino es B2 con bloqueo de objetos.

**Migraciones al subir:** ninguna.
**Al subir:** las copias en claro que dejó 0.15.0 en `<remoto>/archivos/<nombre>/` (si alguien activó `RESPALDO_ARCHIVOS`) siguen en el bucket y se borran a mano; la retención del bucket debe guardar al menos dos ciclos de completos.
El manifiesto `.json` de cada pieza de archivos ya no trae la lista de rutas (los nombres de archivo pueden ser datos personales): va cifrada en `<pieza>.rutas.age`, y el manifiesto lleva `rutas_archivo`, `rutas_tamano_bytes` y `rutas_sha256`; la lectura de la llave de B2 tiene que alcanzar los tres objetos.

- `herramientas/respaldo-vps`: `RESPALDO_ARCHIVOS` deja de copiarse en claro. Cada par sube a `<remoto>/archivos/<nombre>/` un `<base>-<AAAAMMDDTHHMMSSZ>-completo.tar.age` o `-incremental.tar.age`, cifrado con las mismas llaves públicas que el volcado, con su lista de rutas cifrada (`.rutas.age`) y su manifiesto `.json` en claro sin nombres de archivo (tipo, creado, desde, archivos, tamaño y sha256 del tar y de la lista).
  - El completo toca cada `RESPALDO_ARCHIVOS_COMPLETO_DIAS` días (7 por defecto); el incremental trae lo modificado desde la última corrida buena, con una hora de margen por relojes.
  - El estado solo avanza tras subir y verificar tamaño y hash; un incremental sin cambios no sube nada ni mueve el estado, así el `desde` de cada incremental es el `creado` de la pieza anterior menos el margen.
  - Un `.ultima` en el futuro fuerza un completo; un par sin nombre (`=origen`) o sin llaves de age sale con 2 y `/fail` sin correr `age`; el árbol en claro se borra antes de subir.
  - Antes de bajar se comprueba el espacio libre del disco temporal y, si no cabe, falla con `/fail`.
- `restaurar.sh <cliente> --archivos NOMBRE [--hasta AAAAMMDDTHHMMSSZ] [--destino CARPETA]` reconstruye el árbol con el último completo y sus incrementales: verifica cada parte (tamaño y sha256 del tar y de su lista, y que el tar traiga justo esas rutas y tamaños), rechaza rutas absolutas, `..` y enlaces, extrae con permisos saneados (sin setuid; también con el Python 3.9 de la Mac, sin `filter="data"`) y compara el árbol final.
  - Una pieza rota que el bloqueo de objetos no deja borrar se salta con aviso si el incremental siguiente la cubre (su `desde` no pasa del `creado` de la pieza válida previa menos una hora); un hueco en la cadena falla, y si las rotas son las últimas (nada las cubre) el árbol se deja pero `restaurar.sh` sale con 6 diciendo hasta cuándo llega.
  - Un choque al extraer (volumen APFS sin mayúsculas, ruta que fue archivo y luego carpeta) falla cerrado; el README dice cómo restaurar en un volumen que distinga mayúsculas.
- `ejemplo.env` trae un remoto de B2 como ejemplo.
- Sin probar contra B2 ni un S3 real: un archivo que el origen reporte con fecha de modificación vieja no entra hasta el siguiente completo.

## 0.15.0 (2026-11-26)

Respaldos automáticos en dos capas ([`docs/respaldos.md`](docs/respaldos.md)), aviso de sesión vencida en la bandeja y los defectos que las fichas del catálogo de componentes tenían abiertos en «Límites».

**Migraciones al subir:** ninguna.
**Cambios incompatibles al subir:**
- `respaldar_base` ya no tiene `--dias`, `--probar-restauracion` ni `--destino`, y exige `RESPALDO_AGE_DESTINATARIOS` y el storage `respaldos`.
  Una tarea programada de Coolify con las opciones viejas falla por opción desconocida: revisarla en cada panel.
- Plantillas de despliegue: `djangom_desplegar_plantillas` no sobrescribe, así que un CRM ya desplegado recopia a mano `Dockerfile` (trae `age`) y `entrypoint.sh` (respalda antes de migrar).
  Con el entrypoint nuevo y sin las variables `RESPALDO_*`, el despliegue con migraciones pendientes se detiene a propósito; el primero puede saltarlo una sola vez con `RESPALDO_ANTES_DE_MIGRAR=0`.
- Vistas guardadas: se borró `vistas.js` y su atributo `data-desborde` («izquierda/derecha»).
  La barra de vistas usa `data-dm-mas` («inicio/fin/ambos») de `navegacion.js` y `ui.css` de `djangom.ui`, que deben cargar en la página de la lista; un CRM que copió `_vistas.html` quita el `<script>` de `vistas.js` y la llave `script` del contexto.

**Cambios visibles al subir** (revisar en un CRM que use el CSS o JS de djangoM):
- `.dm-chip` y `.dm-estado` pasan de `inline-flex` a `inline-block` para cortar con «…»; un chip con un ícono o un hijo flex propio deja de cortar.
- La cabecera de registro reparte sus claves en varias filas cuando no caben; con claves cortas queda igual.
- La selección masiva muestra «Elegir todas» en el teléfono.
- El menú de periodo se cierra con Escape y con clic o toque fuera.
- En un `.dm-btn` con `a[data-descarga]` ocupado, «Generando PDF…» se ve en una nota bajo el botón, y ese botón ya no se atenúa (la nota no podría escapar de su opacidad); el giro y la nota dicen que está ocupado.

Respaldos (plan del 2026-11-25, deliberado con cinco asesores):
- Capa 1, nueva, en [`herramientas/respaldo-vps/`](herramientas/respaldo-vps/README.md), para toda base en producción con o sin Django:
  - `respaldar.sh` hace `pg_dump -Fc` dentro de `postgres:17`, con un manifiesto JSON cuyos conteos salen de la misma instantánea (`pg_export_snapshot` y `--snapshot`).
  - Valida con `pg_restore --list`, cifra con `age` para llaves públicas (la VPS no puede descifrar) y sube con rclone `copyto`, verificando tamaño y hash; nunca borra nada remoto.
  - Archivos con `rclone copy` y volúmenes como tar cifrado; candado; Healthchecks (`/start`, éxito tras verificar, `/fail` con el motivo) y alarma si el tamaño cae de golpe.
  - `respaldo@.service` y `respaldo@.timer` (una instancia por cliente, nocturno, usuario propio, unidad endurecida); `instalar.sh <cliente> <host>` desde la Mac, idempotente; configuraciones reales en `~/.config/hatch-respaldos/` (600), fuera de git.
  - `restaurar.sh` en la Mac baja, verifica hashes, descifra con la llave privada, restaura en una base local nueva y compara los conteos del manifiesto.
    Los nombres de tabla del manifiesto pasan como literal y se citan con `format('%I.%I')`: un manifiesto alterado ya no corre SQL en la Mac.
  - El destino (B2 con bloqueo de objetos o Drive) sigue siendo decisión del usuario: el script sirve para los dos.
  - Del consejo (2026-11-26): el manifiesto no cuenta tablas temporales de otras sesiones; cada consulta de la sesión tiene tope `RESPALDO_CONSULTA_SEG` (1800 s) también en el servidor y una sesión colgada se mata de verdad (`docker rm -f`); la configuración se lee como datos, sin expandir ni ejecutar nada; SIGTERM, SIGINT y SIGHUP avisan `/fail` y los temporales de una corrida matada se barren; `restaurar.sh --tolerar-errores` lista las tablas que no se restauraron en vez de fallar siempre.
  - Del segundo consejo: la sesión que sostiene la instantánea apaga `idle_in_transaction_session_timeout` (con el de un rol de Supabase, `pg_dump` fallaba con «snapshot does not exist»); el contenedor de la sesión lleva pid y marca de tiempo, y los que deja una corrida matada se borran al tomar el candado; `restaurar.sh --tolerar-errores` solo perdona tablas faltantes de esquemas gestionados por Supabase (`RESTAURAR_ESQUEMAS_TOLERADOS`), y una de `public` u otro esquema falla.
  - `RESPALDO_ARCHIVOS` copia los archivos sin cifrar: cómo cifrarlos queda como decisión del usuario (README, «Pendiente»); no se activa con datos personales hasta entonces.
- Capa 2, `respaldar_base` (`djangom.despliegue`), con los siete arreglos del plan:
  - Cifra con `age` para llaves públicas y sube `<base>-<AAAAMMDDTHHMMSSZ>.dump.age` con su manifiesto `.json` (mismo formato que la capa 1); valida con `pg_restore --list` antes de cifrar.
  - Exige el storage `respaldos` (ya no cae al bucket de archivos de la app) y no borra nada: la retención es del bucket.
  - Se quitó la restauración de prueba en el servidor de producción; la restauración se hace en la Mac.
  - Avisa a Healthchecks con `RESPALDO_PING_URL`.
  - `respaldar_base --antes-de-migrar` respalda solo si hay migraciones pendientes y, si el respaldo falla, sale con error y no se migra (`RESPALDO_ANTES_DE_MIGRAR=0` lo salta); lo llaman el `entrypoint.sh` de la plantilla y `desplegar.sh` (VPS sin Coolify), que además instala `age` y el cliente de Postgres 17.
  - El storage `respaldos` nunca hereda `S3_ACCESS_KEY_ID` ni `S3_SECRET_ACCESS_KEY` del bucket de archivos (que puede borrar): sin `RESPALDO_S3_ACCESS_KEY_ID` y `RESPALDO_S3_SECRET_ACCESS_KEY` no existe y `respaldar_base` dice cuál falta; el endpoint y la región sí se heredan.
  - El stderr de psql va a un archivo temporal: muchos avisos ya no cuelgan el respaldo.
  - Del consejo (2026-11-26): la sesión de la instantánea apaga `idle_in_transaction_session_timeout` y lleva `statement_timeout` finito (`RESPALDO_CONSULTA_SEG`, 1800 s: un conteo detenido por un candado falla con `/fail` en vez de colgar el respaldo) (Postgres la mataba a media corrida de `pg_dump`); si psql muere, el error dice lo que psql escribió; un `RESPALDO_PING_URL` mal escrito o una respuesta rota de Healthchecks ya no tumba el respaldo ni el despliegue.
- Probado en la Mac con Postgres 17, `age`, rclone y `pg_dump` reales; el CI instala `age`, rclone y el cliente de Postgres 17 para correr estas pruebas en la pata de Postgres.
  Sin probar: VPS, docker, systemd, B2, Drive, R2, Healthchecks reales y el piloto con Supabase (anotado en `docs/pruebas-punta-a-punta.md`).

Bandeja (decisión del usuario, 2026-11-26):
- Con la sesión vencida, la conversación muestra un aviso persistente («Tu sesión venció…») con un enlace para entrar en otra pestaña, con `next` de vuelta.
  Sale una sola vez, lo anuncia el lector de pantalla sin tomar el foco, no toca la región ni lo escrito en el compositor, y se quita solo cuando la sesión vuelve.
  Lo detectan el SSE (también cuando el stream se reconecta ya sin sesión), el sondeo y el volver a la pestaña.

Arreglos del catálogo de componentes (lo que cada ficha tenía en «Límites», cada uno con prueba en Chromium):
- Selección: «Elegir todas» en el teléfono (la misma casilla del encabezado); «todas» salta las casillas deshabilitadas; al limpiar desde la barra, el foco vuelve a la última casilla tocada.
- Tabla: en la tarjeta con etiquetas una cifra ya no se parte; cede la etiqueta.
- Chips: un chip cortado lleva «…» y `title` con el texto completo, sin tocar plantillas.
- Registro: un correo largo ya no recorta las claves de la cabecera desde 600 px (era la falla esperada de la ficha).
- Firmas: a 390 px «Borrar firma» ya no queda solo en otro renglón; con error del servidor el marco del lienzo toma el color de error y lo pierde al volver a firmar.
- Gráficas: una gráfica de columnas con todo por venir y sin meta pinta la franja «Por venir» en vez del eje «$0, $1, $2».
- Periodo: el hover va dentro de `(hover: hover)` y ya no queda pegado en táctil, ni pisa al modo o mes activo.
- Periodo: el menú se cierra con Escape (todos los abiertos; el foco vuelve al summary del que lo tenía) y con clic o toque fuera, sin dejar de ser un `<details>` que sirve sin JS.
- Pestañas: un solo desborde (`navegacion.js`, 40 px) para `.dm-pestanas` y la barra de vistas; un nombre de vista más ancho que la barra se corta con «…» y se lee desde el principio; la pestaña actual se vuelve a centrar al cargar la tipografía.
- Riel: el rótulo cortado lleva `title`.
- Avisos: la × se toca en 44 px sin cambiar su aspecto de 28 px.
- Botones: un `<button>` sin `.dm-btn` que recibe `.dm-ocupado` lleva el giro encima y ya no crece; `.dm-ocupado` ya no pisa el `position: fixed` o `absolute` de un botón del CRM; la nota «Generando PDF…» da más de 4.5:1 de contraste.
- Sin conexión: la píldora parte un texto largo en renglones y cabe a 320 px.
- Paleta: a 320 px deja 12 px por lado, como el diálogo.
- Autocompletar: pasados 300 ms sin respuesta, la lista lleva `aria-busy`, atenúa los resultados viejos y, si estaba cerrada, abre con «Buscando…»; con un servidor rápido no cambia nada.
- Hoja: la prueba del destello ya no depende del temporizador de 1.5 s.
- Pruebas: las capturas de la bandeja y la hoja del catálogo pasan también en Postgres; la de «Elegir todas» en el teléfono falla en segundos con un mensaje claro si el toque no llega.

## 0.14.0 (2026-11-17)

Catálogo de componentes de referencia (decisión del usuario, 2026-11-17): comportamiento probado y documentado que cada CRM copia y viste con su marca; no es interfaz impuesta.
Páginas vivas en `/muestra/c/` (urlconf de pruebas `tests/componentes_urls.py`), una ficha por componente en `docs/componentes/` (cómo agregar uno: `docs/componentes/README.md`) y pruebas en Chromium con capturas a 320, 390 y 1200 px; las animaciones se verificaron a media transición y con movimiento reducido.
Componentes: botones, avisos, diálogos y confirmar, riel y cajón, paleta ⌘K, formularios, filtros, periodo, chips, pestañas y vistas guardadas, tabla y compacta, selección masiva y esqueleto, autocompletar, ficha de registro y línea de tiempo, gráficas SVG, tablero kanban, hoja, pad de firma e indicador sin conexión.

**Migraciones al subir:** ninguna. Las identidades de la bandeja creadas antes de 0.14.0 no se migran a la forma normalizada (ningún CRM usa la bandeja todavía).
**Cambios visibles al subir** (revisar en un CRM que use el CSS o JS de djangoM):
- `.dm-btn`: un rótulo que no cabe se parte en dos renglones balanceados en vez de salirse (relleno 6px 14px; un renglón sigue en 36 px). Nuevo `.dm-btn-icono` (solo ícono).
  Además lleva `flex-shrink: 0`: en una fila flex sin `flex-wrap` ni desplazamiento los botones ya no se aprietan y pueden desbordar. Revisar las barras de acciones de cada CRM al subir.
- `djangom_ui:fijar_riel` solo fija con `fija=1`; cualquier otro valor, o ninguno, suelta el menú. Revisar si un CRM tiene su propia vista o form con el mismo contrato.
- La paleta ⌘K abre y cierra sin animación (se abre con atajo decenas de veces al día).
- `app.css` usa los tokens `--dm-curva`, `--dm-rapido` y `--dm-normal`; la entrada de avisos y diálogos y el cajón duran 220 ms. Si un CRM sube `--dm-rapido` por encima de 150 ms, debe subir también `SALIDA_AVISO_MS` de nucleo.js.

Subido de los CRM (cada uno con prueba en navegador):
- Tablero: «Deshacer» en el aviso tras mover una tarjeta, y Ctrl+Z o ⌘Z; regresa por el mismo endpoint de mover, con los mismos permisos y el mismo 409; solo el último movimiento (de cimejal M6).
- Autocompletar: `Autocompletar(..., crear=url)` ofrece «Agregar «X»» cuando no hay coincidencia exacta; el alta va por POST (en un CRM, una acción del catálogo), el error se ve en la lista; Alt+↓ / Alt+↑ abren y cierran la lista (de Creativo).
- Riel: menú fijo desde 1200 px con `fijar=` en `_riel.html`, guardado por persona en la preferencia `ui.riel_fijo` (sin migración); vista `djangom_ui:fijar_riel` (incluir `djangom.ui.urls`), ajuste `RIEL_FIJO` (default False) e íconos `pin` y `pin-off` (de coebsa).
- Botones: un `.dm-btn` ocupado ya no cambia de ancho: el giro va al centro sobre el rótulo transparente (que sigue siendo el nombre accesible); `a[data-descarga]` fija su caja mientras dice «Generando…».

Arreglos encontrados al catalogar (cada uno con prueba):
- Con movimiento reducido: el riel conserva su pausa al abrir y cerrar; los campos de formulario y filtros ya no animan el borde.
- Un rótulo largo del riel termina en «…»; el título de la tabla compacta ya no lo aprieta un estado largo; la casilla de selección ya no queda pegada al borde de la tarjeta en el teléfono; los puntos de etapas en el teléfono ya no se salen de la cabecera.
- El error de búsqueda del autocompletar (sin red o del servidor) se ve en la lista y se anuncia.
- Del consejo (2026-11-25): en el tablero, Ctrl+Z devuelve el foco a la tarjeta y un «Deshacer» que ya no aplica avisa por qué; en el autocompletar, un alta sin `id` o fallida no deja la opción en «Agregando…», elegir o agregar no reabre la lista por una búsqueda pendiente, y ↓ o Alt+↓ reintentan tras un error; `a[data-descarga]` fija su caja sin la escala de `:active`; el menú fijo solo sale con sesión, un POST sin `fija` no fija y los clics rápidos van en fila y guardan el último. Segunda ronda: un `id` vacío del alta es error, ↓ mantenida no repite la búsqueda, el alta no pisa lo elegido mientras iba y el POST de fijar tiene tope de 10 s.
- Un `close` rezagado de `<dialog>` (llega en otra tarea, con el diálogo ya reabierto) ya no rompe al que se reabrió: en el tablero, Esc y Enter rápidos en «Mover a…» dejaban el menú abierto sin mover la tarjeta; en `dialogos.js` el foco ya no volvía al abridor; en la paleta se cancelaba la búsqueda.

Bandeja (los tres límites que anotaba `PROJECT_STATUS.md`, con dos rondas de consejo):
- `bandeja.iniciar` normaliza la identidad con el canal: método nuevo `Canal.normalizar_identidad(id_externo, bandeja)` (por defecto, `strip()`), implementado en SMS (`validar_telefono`), correo (`cabeceras.normalizar_direccion`) y WhatsApp (`identidades.destino_de`, que también usa `iniciar_con_plantilla`).
  El número o correo escrito a mano ya no abre otra identidad: la respuesta del webhook cae en la misma conversación.
  Lo inválido se rechaza con `ValidationError({"id_externo": …})`.
- Salida en orden: un saliente no se reclama mientras haya uno más viejo de su conversación en cola o en reintento; al salir o fallar para siempre el del frente, `avanzar` despacha al siguiente, y `barrer` solo recoge la cabeza de cada conversación.
  Notas internas y entrantes no cuentan.
  `crear_saliente` bloquea la conversación antes del INSERT, para que en Postgres un saliente con `pk` menor que confirma tarde no lo rebase el siguiente.
  `_reclamar`, el relevo y `barrer` comparten un solo predicado (`salida.reclamables`), y el relevo ya no despacha lo que el reclamo rechazaría.
  Invariante: «en cola» con `proximo_intento` nulo o con `id_externo` es lo ligado por eco (el proveedor ya lo tiene, falta el acuse): no se reclama ni frena a los de atrás.
  En línea, el relevo es un bucle: 300 en cola tras una caída del canal ya no cortan la cadena en RecursionError.
- WhatsApp: `identidades.destino_de` acepta de 8 a 15 dígitos sin 0 inicial (E.164).
- `bandeja.reintentar` rota `clave_envio` (un acuse tardío del intento fallido ya no liga ni avanza el mensaje reintentado) y solo actúa si la base sigue diciendo «fallido» (un doble clic ya no manda dos veces).
- `bandeja.js`: prueba en Chromium (SSE, sondeo, lo escrito que sobrevive al repintado y cortes de red); una falla de red ya no deja promesas sin atrapar, pinta solo una respuesta más nueva que la ya pintada, reintenta un repintado fallido, ignora un 200 sin `cambios` y no encima sondeos; con la sesión vencida (204 con `HX-Redirect` o redirección) no vacía la región, y los reintentos esperan 3, 6, 12… hasta 60 s; solo el repintado más nuevo los cancela.
  Probado solo en Chromium.

Pruebas en navegador (`djangom.pruebas.navegador`, la usan también los CRM): toda navegación (la carga inicial, un clic o un envío que navega) y el arranque de los scripts esperan hasta 30 s (`EnNavegador.carga_ms`); las demás esperas de la interfaz siguen con 5 s (`espera_ms`). Con la máquina cargada, `goto` vencía a los 5 s; a cambio, una navegación colgada tarda 30 s en fallar.
Las pruebas del catálogo se endurecieron para el CI Linux (fuente DejaVu, runner lento): sin esperas fijas de reloj (queda el temporizador de 1.5 s del destello de la hoja, que no se congela), sin leer la base mientras el servidor escribe, animaciones congeladas por elemento a media marcha real (`tests/navegador_util.py`: `congelar`, `congelar_en`, `terminar`, `movimiento_reducido`, `congelar_reloj`).
Gráficas: el rótulo recortado de las barras reserva margen para fuentes más anchas que Inter (con DejaVu o Verdana se salía del lienzo a 320 px). Hoja: tras un error del servidor, el editor reabierto ya no despliega su lista sola (en Linux el primer Escape cerraba la lista y no el editor).

**Límites conocidos** (anotados en cada ficha): las claves de la ficha con un correo largo recortan las últimas en escritorio (prueba marcada como falla esperada); los chips no cortan con «…»; en el teléfono la selección no tiene «todas» al tacto; «Borrar firma» baja solo a 390 px; dos implementaciones del desborde de pestañas.

## 0.13.0 (2026-11-15)

Arreglos de la auditoría de seguridad run-1 (estática, sobre `v0.12.1`), cada uno con una prueba que fallaba antes.
5157 pruebas verdes en SQLite (17 saltadas) y en Postgres 17 (10 saltadas) con `DJANGOM_NAVEGADOR=1`.

**Migraciones al subir:** `djangom_acciones` 0006 (`Evento.contaminado`, booleano con default; sin reescritura de datos).
**Dependencia nueva:** `defusedxml>=0.7` (dura).
**Incompatible al subir** (revisar en cada CRM antes de subir):
- **Bots sin `alcance`** ya no leen ni escriben en el CRM: solo `pasar_a_humano` y `buscar_conocimiento`. Darles un `alcance` explícito; `migrate` avisa con `djangom_automatizaciones.W001` por cada bot activo sin alcance.
- **Reglas de automatización**: crear, editar, activar y rotar el webhook pasan por `servicios.revisar_autoridad` (antes `_excede`, que ya no existe; `rotar_webhook` acepta `usuario=`). Un disparador por evento pide `ver` del módulo del evento; `*`, comodín en el prefijo o prefijo desconocido, solo administración. Un no administrador acotado por fila en un modelo que la regla toca solo la arma si la cuenta de servicio tiene exactamente su mismo alcance («solo lo mío» incluido): esas reglas las arma una persona administradora. Una regla por mensaje pide `ver` del módulo de cada evento de mensaje y, con la bandeja instalada, ver la bandeja elegida (o todas si no se elige). Al crear o editar un bot, las acciones que abre su `alcance` entran a la misma revisión de alcance por fila.
- **Conversaciones de bot que vienen de una bandeja**: solo las ven y atienden agentes de esa bandeja (o `bandeja.administrar`), también por las acciones del chatbot.
- **`permisos.visibles` compone** alcance propio, heredado y restricción (antes el propio ganaba). Solo lo nota un CRM que combine `registrar_alcance` y `heredar_alcance` en el mismo modelo.
- **Pagos**: listados, saldos, anticipos y `pagos.cuenta` pasan por `visibles(Pago)`; con 2+ organizaciones activas quien no tiene membresía deja de ver lo ajeno. El estado de cuenta, `saldo_al` y el saldo de la pestaña dan la misma cifra con `VENTAS_ALCANCE_POR_VENDEDOR`: cuentan los documentos que el usuario ve más su saldo a favor, y un pago ligado a un documento que no ve ni cuenta ni se lista; de un anticipo aplicado a un documento fuera de la vista se muestra la mitad visible. Las funciones de `pagos.saldos` aceptan `usuario=` opcional (sin él, modo servicio).
- **Fuentes de pagos propias**: `Fuente.acreditaciones` tiene que aceptar `usuario=`; si no, el check `djangom_pagos.E002` falla en `check` y `migrate`, y el estado de cuenta con usuario lanza `ImproperlyConfigured` en vez de listar sin filtro.
- **Hoja con `modulo`**: celdas FK, edición masiva y filtros FK solo aceptan y listan filas visibles.
- **Web Push**: al suscribir se rechazan endpoints locales, con IP no pública o con credenciales; al enviar se conecta a la IP revisada sin redirecciones (`push.DestinoRechazado`).
- **CFDI recibido**: siempre con `defusedxml` y `forbid_dtd`; un XML con bytes NUL (UTF-16/32) se rechaza.
- **Importar Excel**: topes nuevos `IMPORTAR_MAX_COMBINADAS` (5000 rangos por hoja) e `IMPORTAR_MAX_CELDAS_COMBINADAS` (100 000 celdas).
- **Plantilla VPS**: Redis arranca con `requirepass` leído de stdin (`redis-server -`, nunca en argv); la clave se genera una vez en `entorno-redis` y llega al CRM como `REDIS_PASSWORD` (`cache()` la mete en la URL). Hay que volver a copiar la plantilla (`djangom_desplegar_plantillas --vps`) y redesplegar; la caché de Redis se vacía (las sesiones `cached_db` se conservan). `verificar_produccion` avisa «Redis sin contraseña» (con `--estricto` falla).

Además:
- **POS**: el detalle de turno y de venta muestra solo el historial de ese objeto.
- **Contaminación del agente**: el `Evento` que emite una llamada contaminada lleva la marca y la regla que dispara corre contaminada; las lecturas `automatizaciones.ejecucion`, `ejecuciones`, `avisos` y `aprobaciones` contaminan.
- `djangom.red`: revisor de destinos con IP fijada, compartido por webhooks salientes y Web Push.
- Prueba de guardia: `de_organizacion(` sin `visibles` en la misma consulta falla (lista blanca con su porqué en `tests/test_permisos_guardia.py`).

**No cerrado en esta versión** (pendiente):
- Un bot con alcance explícito de lectura ve registros de todos los clientes, no solo del contacto de la conversación (requiere restricción por fila en el contexto del agente).
- Facturas de proveedor, costo en la búsqueda del catálogo y siguiente actividad del embudo esperan decisión de producto (`alcance-auditoria-producto`).
- `portal/referencia.py` llama `saldos.cuentas_de` sin usuario (es la cuenta del propio cliente); la jerarquía de cuentas con permisos directos, el tope por IP de CIMD y el nombre de contacto en la bandeja quedan para la siguiente tanda.

## 0.12.1 (2026-11-15)

Ocho hallazgos de MaxiFum al construir su CRM sobre 0.12.0, cada uno con su prueba.
5119 pruebas verdes en SQLite con `DJANGOM_NAVEGADOR=1` y WeasyPrint (17 saltadas, 5bdde7b); las de firmas (55) también en Postgres 17.

**Migraciones al subir:** ninguna.
**Incompatible al subir:** nada.

- `djangom.firmas`: llave nueva `FIRMAS_PUEDE_FIRMAR` (función o ruta punteada, `(usuario, objeto, rol) -> bool`; sin ella, siempre se puede).
  Se aplica en `servicios.firmar` bajo el candado y con el registro releído, así que cubre la vista, la acción `firmas.firmar` y cualquier otra entrada; el rechazo es `ValidationError` «no_admite» («Este registro ya no admite firmas.»), 422 en la vista y nunca 500.
  La vista oculta el formulario y muestra el aviso (`aviso_firmas` en el contexto de `del_objeto.html`); sin rol fijo, el formulario solo ofrece los roles que el gancho deja firmar. Antes, un administrador reemplazaba firmas de un servicio ya cerrado.
  En SQLite el candado no bloquea: una firma simultánea al cierre del registro puede pasar el gancho; en Postgres espera.
  Check nuevo `djangom_firmas.E001`: `FIRMAS_PUEDE_FIRMAR` o `FIRMAS_CONTENIDO` que no sea función ni ruta que se importe a una falla en `manage.py check` y `migrate` (el paso de despliegue), no con un 500 al firmar; gunicorn por sí solo no corre los checks.
- `{% firma_pdf %}`: la URL de verificación va en su propio bloque y parte en cualquier punto (`overflow-wrap: anywhere`); con dos firmas lado a lado se metía debajo del QR.
- Riel (`riel.css`): el `:hover` que lo abre va bajo `(hover: hover) and (pointer: fine)`; en una tableta de más de 900 px el toque lo dejaba abierto. El teclado (`:focus-visible`) lo abre siempre; con ratón, igual que antes.
- `djangom.sinconexion`: el indicador fijo se oculta en línea y sin pendientes (`data-estado="bien"`), y el hueco de abajo del `body` solo queda cuando se ve; sin señal, con pendientes, por corregir o subiendo, se ve siempre.
- Tabla compacta (`ui.css` y `navegacion.js`): el «·» entre `[data-movil="meta"]` ya no queda suelto al inicio de un renglón, ni con una meta que solo trae los espacios de un `{% if %}` ni cuando las meta envuelven (marcas `data-dm-vacia`, `data-dm-inicio` y `data-dm-reserva`); la que guarda su «·» lo guarda al final, sin sangrar el renglón).
- `djangom.pagos`: el docstring dice que el recibo y el estado de cuenta en PDF exigen `djangom.documentos` en `INSTALLED_APPS`; check nuevo `djangom_pagos.W001` si falta.
- `permisos.crear_usuario`: el docstring dice que devuelve la cuenta como datos (`id`, `usuario`, …) y que el objeto sale de `User.objects.get(pk=hecho.valor["id"])`; el retorno no cambia.
- `docs/dominio.md#interfaz`: cómo sobrescribir una plantilla de djangoM (la app del CRM antes en `INSTALLED_APPS`, o `TEMPLATES["DIRS"]`).

## 0.12.0 (2026-11-15)

Cuatro piezas: pruebas en navegador real (Playwright), operar un CRM por SSH, firmas en pantalla (`djangom.firmas`) y PWA sin señal (`djangom.sinconexion`); las dos últimas, en incubación con MaxiFum de primer consumidor.
5102 pruebas verdes en SQLite y en Postgres 17 con `DJANGOM_NAVEGADOR=1` (89c1767).

**Migraciones al subir:** `djangom_firmas` 0001 y `djangom_sinconexion` 0001, solo si se instalan esas apps. Nada más cambia de esquema.
**Incompatible al subir:** un CRM que sobreescriba `djangom/pagos/cobrar.html` cambia `data-previa` por `data-dm-cobro-previa`; un CSS o JS propio que leyera `data-dm-listo="1"` de adjuntos o de la paleta deja de verlo.

### Pruebas en navegador

Pruebas en navegador real: lo que tiene JavaScript se prueba ejecutando el JavaScript (Creativo, 2026-11-12: 1626 pruebas de servidor en verde y el tablero sin arrastre).

**Para un CRM:**

- Extra opcional `navegador` (Playwright): `uv add --dev "djangom[navegador] @ git+…"` y `uv run playwright install chromium`.
  Las pruebas corren con `DJANGOM_NAVEGADOR=1`; sin eso, o sin Chromium, se saltan con su motivo.
- `djangom.pruebas.navegador.EnNavegador`: `abrir(ruta, usuario)` entra sin formulario, espera el arranque y falla con la consola pegada ante un `pageerror`, un `console.error` o un estático 4xx/5xx.
- `djangom.pruebas.navegador.Barrido`: recorre todas las pantallas del URLconf del CRM con su siembra.
  Se hereda con `usuario()` y `sembrar()`; `excluir` (ruta o nombre → motivo) y `objetos` (nombre → parámetros) cuando haga falta.
- Señal de arranque `data-dm-listo`: cada script de djangoM pone su nombre («modulo/archivo») en `<html>` y en cada raíz que inicializa, y arranca cada raíz en su try (el error de una sale por `console.error` y no apaga a las demás).
  Un CSS o JS del CRM que leyera `data-dm-listo="1"` de la zona de adjuntos o de la paleta deja de verlo: esas guardas internas se renombraron.
- Las pruebas en navegador de djangoM (paleta, tablero, hoja, selección, chat, reglas, widget, alta de WhatsApp, capturas) corren todas sobre `EnNavegador` con mouse y teclado de Playwright; se retiró el arnés viejo de Chrome por subprocess con guion inyectado (`DJANGOM_E2E`, `DJANGOM_CHROME`), que no reportaba en el CI.
- `djangom/pagos/cobrar.html`: el formulario pasa de `data-previa` (atributo suelto) a `data-dm-cobro-previa`. Un CRM que sobreescriba esa plantilla cambia el atributo.

### Firmas en pantalla (`djangom.firmas`, nuevo, en incubación)

- App `djangom.firmas` (label `djangom_firmas`): `Firma` sobre cualquier registro, inmutable; firmar otra vez en el mismo rol la reemplaza sin borrar la anterior.
  Guarda rol, nombre escrito, trazo vectorial, hora del teléfono y del servidor, ubicación opcional, IP, user agent, quién capturó, SHA-256 del contenido firmable y un token de verificación.
- `CampoFirma` / `{% firma_campo form.campo %}` con `firmas/firma.js`: lienzo con pointer events, deshacer y borrar, campo oculto con el JSON del trazo; sin fetch propio, así que un envío en cola sin conexión lo manda igual.
- Acciones `firmas.firmar` (solo personas), `firmas.listar` y `firmas.verificar`; vista `firmas/de/<ct>/<oid>/`.
- Verificación pública sin sesión en `firmas/verificar/<token>/`, con tope por IP.
- `{% firma_pdf firma %}` con el SVG del trazo y un QR a la verificación; extra opcional `firmas` (segno). Sin el extra, el PDF sale sin QR y avisa en el log.
- Llaves nuevas de `DJANGOM`: `FIRMAS_MODELOS`, `FIRMAS_ROLES`, `FIRMAS_CONTENIDO`, `FIRMAS_UBICACION`, `FIRMAS_URL_BASE`, `FIRMAS_VERIFICAR_POR_MINUTO`, `FIRMAS_MODULO`, `FIRMAS_MODULO_POR_MODELO`, `FIRMAS_NOMBRE`, `FIRMAS_REGISTRAR_MODULO`, `FIRMAS_MAX_KB`, `FIRMAS_MAX_PUNTOS`, `FIRMAS_MAX_TRAZOS`, `FIRMAS_MIN_PUNTOS`.
- `djangom.pruebas.navegador.RAICES` suma `firmas/firma`.

- Revisión antes de publicar: una fecha imposible o un número enorme en el trazo se rechazan (antes, 500); el widget valida en el cliente el mínimo y el máximo de puntos y de trazos (`FIRMAS_MIN_PUNTOS`…) y redibuja si otro módulo escribe su campo; `?rol=` fija el único rol aceptado; `firmas.verificar` con el registro borrado da `coincide: null` y solo a un administrador; la huella va en JSON canónico y es la del momento en que el servidor **recibe** la firma.
- Consejo de 0.12: el lienzo sigue a un solo puntero (una palma o un segundo dedo ya no mezclan ni cortan el trazo); firmar un modelo proxy calcula la huella con el modelo concreto y verifica; la verificación pública lleva `Referrer-Policy: no-referrer` y `X-Robots-Tag: noindex` también en la 404 y la 429; un trazo que no se serializa es «malformado» y no un 500; la restricción `dm_firmas_primera_por_rol` (migración 0002) impide dos firmas vigentes del mismo rol también en SQLite, y la que choca reintenta una vez o responde «concurrente».
- Check `djangom_firmas.W001`: caché local con `DEBUG=False` deja el tope por IP de la verificación por proceso. Detrás de un proxy, `WEB_PROXIES_DE_CONFIANZA` y `TRUST_X_FORWARDED_FOR` deben estar puestos o un cliente agota el tope para todos.

**Migraciones:** `djangom_firmas` 0001_initial (solo quien instale la app). Fuera de `firmas`, sin migraciones.

### Operar un CRM por SSH

Desde la terminal, solo por la puerta de las acciones y los arreglos (encargo del 2026-11-14; ver [`docs/operacion-por-ssh.md`](docs/operacion-por-ssh.md)).

**Comandos nuevos:**

- `cuenta_agente --rol <rol> [--nombre agente]`: cuenta de servicio sin contraseña utilizable ni superusuario, idempotente.
- `arreglo <comando> [args]` y `arreglo --lista`: corre solo comandos que heredan de `Arreglo`.
- `djangom_estado`: versión de djangom y migraciones pendientes, solo lectura.

**También:**

- `djangom.acciones.arreglos.Arreglo`: base de los arreglos en masa del CRM; simula por default, `--de-verdad` sin DEBUG exige `--respaldo`, conteo antes y después con muestra, fila en `Ejecucion` (`arreglo.<comando>`, vía `cli`) e idempotencia por `--clave`.
- `herramientas/crm`: envoltorio local `crm <cliente> <orden>` por SSH (modos `systemd`, `coolify` y `local`), con config en `~/Chamba/<cliente>/despliegue/crm.toml`, simular por default y bitácora en `.agents/operaciones.log`.
- `accion ejecutar --usuario <cuenta de servicio>` ya contaba como agente (vía `cli`); ahora lo cubre una prueba.
- Un `Arreglo` declara `permiso` (sin él no carga), corre solo como cuenta de servicio (una persona solo con DEBUG), no acepta opciones abreviadas, rechaza `--clave` de más de 100 caracteres y, con `externo = True`, no se simula; al simular, el correo va al backend en memoria. No pasa por `ACCIONES_AGENTES`: tabla de compuertas en la doc.

Sin migraciones ni llaves nuevas de `DJANGOM`.

### PWA sin señal (`djangom.sinconexion`, nuevo, en incubación)

Un CRM de djangoM como PWA instalable que sigue capturando sin señal y sube lo pendiente después, sin duplicar ni perder nada.

**Para un CRM:**

- `INSTALLED_APPS += ["djangom.sinconexion"]`, `path("sinconexion/", include("djangom.sinconexion.urls"))` y `{% load djangom_sinconexion %}{% sinconexion_cabecera %}` en el `{% block cabeza %}` de la plantilla base.
- Formularios con `data-dm-sinconexion="Título"` (y `data-dm-sinconexion-fotos="1600"` para reducir fotos); la vista con `@idempotente` (o el mixin `Idempotente`) y `clave_de(request)` hacia `clave_idempotencia` si ejecuta una acción.
- `SINCONEXION_PAGINAS(usuario)` para «descargar mi día»; ajustes del manifiesto, alcance, versión, push y tamaño de la cola en el docstring del módulo.
- Si el CRM ya registraba el `sw.js` de Web Push de bandeja en el mismo alcance, deja de registrarlo y pone `SINCONEXION_PUSH: True`: un solo service worker por alcance.
- Validación en el cliente: un widget que valida en el cliente escucha `djangom:validar` en su form (evento cancelable, sin burbujeo, antes de enviar o encolar); si lo cancela, no se envía ni se encola.
  El `submit` en el form no llega en estos formularios. `firmas/firma.js` ya lo escucha: un formulario sin conexión con firma obligatoria vacía no sale.
- Límites de iPhone: sin subida en segundo plano, almacenamiento que Safari puede borrar si la app no está instalada o no se usa, instalación manual desde Compartir.
- Un envío solo se da por subido si el servidor lo confirma con `X-DM-Envio: hecho` (o `repetido`), que pone `@idempotente`: un portal cautivo o una vista sin el decorador no borran el pendiente. Toda vista de un `form[data-dm-sinconexion]` lleva `@idempotente` y responde JSON.
- `@idempotente` revierte lo escrito si la vista responde ≥ 400 sin excepción, renderiza un `TemplateResponse` y su huella incluye el query string y un cuerpo JSON.
- «Descargar mi día» guarda también los scripts, hojas e imágenes de cada página; `SINCONEXION_ESTATICOS` pasa a `("djangom/",)`.
- Teléfono compartido: cada copia del día lleva su dueño y no se sirve a otro usuario; la subida en segundo plano solo sube lo del último usuario de la ventana y salta lo de otra persona sin detener la cola.
- `manage.py sinconexion_purgar [--dias 90]`; el CRM lo agrega a `DJANGOM["TAREAS_PERIODICAS"]`. Nunca menos días de lo que puede tardar en subir un pendiente.
- Checks `djangom_sinconexion.E001` (`SINCONEXION_PUSH` fuera del sitio) y `E002` (`STATIC_URL` de otro origen: el service worker importaría `cola.js` de ahí).
- Revisión del consejo: un 3xx de `@idempotente` llega a la cola como 200 JSON `{"redirigir": url}` y el formulario navega ahí; una reserva vencida y retomada por otro proceso revierte a la vista lenta (503); solo se guarda el cuerpo JSON; sin sesión el SW no sirve copias del día, y los estáticos del día llevan dueño; la página no cuenta ni abre pendientes ajenos; salir espera a la subida en curso; otros datos estrenan clave; una descarga parcial no borra estáticos. La cola queda sin cifrar en el navegador, documentado como límite.

**Migraciones:** `djangom_sinconexion.0001_initial` (modelo `Envio`). Las demás apps, sin migraciones.

## 0.11.0 (2026-11-15)

Tanda 2b de la auditoría de los CRM consumidores: reporte semanal de proyectos, versiones de cotización, alcance por persona, cuenta propia, demo y media, y prevención de errores de prueba.
Incluye también T1-14, T3-03 y T3-14.
4943 pruebas verdes en SQLite y en Postgres 17 (78fe23b, rama de T3-14).

**Migraciones:**

- `ventas` 0008_versiones.
- `proyectos` 0002_reporte_semanal (`Proyecto.reporte_semanal`, `Proyecto.correo_reporte`, `EnvioReporte`).
- `djangom_ui` 0001_initial (`Preferencia`).

**Llaves nuevas de `DJANGOM`:**

- `PROYECTOS_ZONA`.
- `PROYECTOS_REPORTE_APARTADO_VENCE_MIN` (30).
- `PROYECTOS_REPORTE_FIRMA`.
- `DEMO_SEMBRADORES`, `DEMO_MODELOS` y `DEMO_PERMITIDA`.
- `WEB_CUENTA_INTENTOS` y `WEB_CUENTA_PAUSA_MINUTOS`.

**Comandos nuevos:**

- `reporte_semanal` (proyectos), pensado para un cron diario.
- `sembrar_demo [--reiniciar]` y `limpiar_demo [--confirmar]`.
- `--simular` en el comando base de `importar`.
- `djangom_nuevo_crm <destino> <etiqueta> [--paquete] [--app djangom.X ...]`: esqueleto de un CRM nuevo con `periodo`, `permisos`, `folios`, `hoja`, `despliegue`, `cuenta/` y `media/` cableados, y lo mínimo de Chamba (T3-14).

**También:**

- `documentos`: en teléfono, con el rótulo visible, la lista del combo de productos ya no tapa el campo ni se sale de la pantalla (T1-14, coebsa f709e43).
- `herramientas/actualizar-djangom.sh` revisa `makemigrations --check` y `migrate --plan` del CRM al subir la etiqueta (T3-03).

**Checks nuevos:**

- `djangom_auditoria.W001`: modelo auditado que el admin no registra con el mixin de historial.
- `djangom_web.E001` y `djangom_web.W001`: configuración de los intentos y la pausa de «Mi cuenta» y la caché que exigen.

**Capacidades nuevas:**

- `proyectos`: reporte semanal por correo por proyecto, con apartado en transacción corta y firma configurable; exige que el envío caiga en lunes.
- `ventas`: nueva versión de una cotización enviada (`ventas.nueva_version`, evento `ventas.version_nueva`); la anterior pasa a `reemplazada`.
- `inventario`: `valuar(corte=, almacen=, productos=)` (el corte exige fecha con zona), `liberar(reserva, cantidad=)` parcial y `saldos_del_libro(hasta=, almacen=)`.
- `importar`: `Importacion.titulo`, `otras_tablas()` que rechaza una hoja ajena por sus encabezados, `simular(resultado, saltar_errores=)` en una sola transacción y `simulando`; prueba de ida y vuelta con `exportar`.
- `permisos`: `filtro_por` y `visibles_por` (la ruta es obligatoria) y `CamposPorPermiso`; `organizacion.clave_con_alcance`.
- `permisos.pruebas.presupuesto_de_consultas`; `ui.peor_caso`.
- `contexto.ahora`, `hoy` y `reloj`; `automatizaciones` migrado a ellos.
- Mi cuenta: preferencias por persona (`Preferencia`), cambio de contraseña con tope de intentos y pausa, ruta opcional `cuenta/`; `acciones.CUENTA_PROPIA`, `web.guardar_mis_datos` y `web.cambiar_contrasena` como acciones solo para personas; `web.unicidad`.
- `adjuntos.media`: `servir_media(reglas)`, `servir_archivo` y `regla_adjuntos`.
- Demo: `sembrar_demo` y `limpiar_demo` sobre los modelos de `DEMO_MODELOS`; `limpiar_demo` se niega si la cascada alcanza filas sin marca de demo.

**Lo que cambia para un CRM:**

- Las cotizaciones ganan el estado `reemplazada`. Un CRM con estados escritos a mano debe agregarlo.
- `organizacion.clave_con_alcance` ahora va por persona: un alcance «solo lo mío» ya no comparte caché entre cuentas del mismo rol.
- `crear_usuario` niega un correo repetido con error; antes lo aceptaba.
- «Mi cuenta» pide `djangom.acciones` en `INSTALLED_APPS` y una caché compartida entre workers (los intentos se cuentan ahí); los checks `djangom_web.E001` y `W001` lo avisan.
- Un formulario que use la unicidad de usuario pasa `usuario` a `super().__init__()`.
- Quien use `proyectos` agrega el cron diario de `reporte_semanal`.
- La ruta `media/` sale por `servir_media`; el servidor web debe dejar de servir `/media/` por su cuenta.
- El importador lista `otras_tablas()`: una hoja ajena se rechaza en lugar de leerse.
- Los modelos auditados deben registrarse en el admin con el mixin de historial, o `djangom_auditoria.W001` avisa.
- `sembrar_demo` y `limpiar_demo` pueden chocar con un comando del mismo nombre que ya tenga un CRM.
- La ruta `cuenta/` y el nombre `cambiar_contrasena` pueden chocar con las del CRM.

**No probado:**

- `reporte_semanal`: el HTML no se vio en un cliente de correo real; no hay «mandar ahora» ni vista previa; las horas van en decimal.
- `valuar` supone que la fecha del corte avanza junto con el libro; no hay pantalla de inventario.
- Nueva versión de cotización: sin prueba de hilos concurrentes; el pago ligado a la versión anterior quedó descartado con prueba, no movido.
- `importar`: la vista web y las acciones siguen con `validar`; un efecto fuera de la base dentro de `guardar()` no se deshace en `simular` (hay que mirar `simulando`).
- `limpiar_demo` no borra archivos de storage.
- El reloj de prueba es global de proceso; el aviso `djangom_auditoria.W001` puede dar falsos avisos con un admin que decide por request.
- Los intentos de «Mi cuenta» sin caché compartida en producción.

## 0.10.0 (2026-11-15)

Mejoras que salieron de auditar los CRM que ya usan djangoM (cimejal, coebsa, Creativo, hatch-crm, fina, gardenia, Versa).
Criterio: lo que se corrigió a mano en dos o más CRM, o un bug de djangoM que un CRM ya había arreglado en su copia.

**Incompatible al subir:**

- `adjuntos` exige el permiso del módulo dueño del registro: ver y descargar piden «ver», subir y archivar piden «editar»; sin módulo resoluble, 404 (el administrador entra). Los módulos de djangoM ya declaran sus modelos; un CRM declara los suyos con `permisos.registrar_modulo(..., modelos=[...])`, `permisos.declarar_modelos` o `ADJUNTOS_MODULO_POR_MODELO`.
- `actividades`: el responsable debe ver el módulo y la fila del objeto; la acción rechaza al resto y `ActividadForm(objeto=)` ya no lo ofrece.
- `permisos.asignar_rol`, `crear_usuario`, `activar` y `desactivar` son solo para personas; ningún agente asigna roles, crea, activa ni desactiva cuentas. Nadie se asigna rol a sí mismo, nadie gestiona a quien tiene más, y siempre queda una cuenta activa que administra usuarios.
- `ventas.calculo(..., venta=)`: un CRM que llame al cálculo por su cuenta pasa la venta, o no verá el descuento ni el IVA de documento.
- Acciones a v2: `ventas.crear`, `ventas.editar`, `ventas.vista_previa`, `compras.recibir`.
- 16 candados con `select_related` pasan a `djangom.candados.bloquear`, que solo bloquea la fila propia (y las relaciones que se nombren); antes Postgres bloqueaba también la relacionada.
- Migraciones: `permisos` 0002, `actividades` 0002, `bandeja` 0002 (con backfill), `contactos` 0006 (un teléfono principal por cada `Contacto.telefono`), `ventas` 0007.

**Seguridad y robustez:**

- `web.SinNulosMiddleware`: 400 a un NUL en ruta, consulta o formulario (en Postgres daba 500). Va justo después de `SecurityMiddleware`.
- `web.leer_cuerpo(request)`: lee cuerpos `Transfer-Encoding: chunked` (bajo gunicorn llegaban vacíos); lo usan REST, MCP, webhooks y canales.
- Sesión absoluta: `WEB_SESION_ABSOLUTA_HORAS` con `SesionAbsolutaMiddleware`; `WEB_FORMULARIOS_SESION` nombra el formulario perdido al vencer.
- Recordatorios de `actividades`: el envío se aparta en transacción corta y el correo sale fuera de ella; una marca huérfana se reintenta tras `ACTIVIDADES_APARTADO_VENCE_MIN` (30). Regla en `docs/dominio.md`.
- `djangom.candados.bloquear(qs, *relaciones)` y prueba que vigila `select_for_update` sin `of` junto a `select_related`.
- CI en GitHub Actions con SQLite y Postgres 17; plantilla igual para cada CRM con `djangom_desplegar_plantillas`.

**Capacidades nuevas:**

- `permisos`: ajuste por cuenta sobre el rol (`AjusteDePermisos`, `guardar_ajustes`, `cambiar_rol`, `cambiar_activa`), en la misma consulta única de `puede`; `alcance_de` y `modulo_del_modelo` públicos; `djangom.permisos.pruebas` con matriz rol por ruta, centinelas en HTML, Excel y PDF, y `recorrer_como(rol)`.
- `pagos` sin `ventas`: `PAGOS_MODELO_VENTA` apunta `Pago.venta` al pedido propio del CRM (se fija antes del primer `migrate`); check `djangom_pagos.E001`.
- `ventas`: descuento de documento (porcentaje o monto, repartido al centavo) e IVA de documento que pisa el de las partidas solo al calcular.
- `compras.recibir(..., costos={partida: costo})`: recepción al costo real de la factura.
- `bandeja`: `ultimo_saliente_en`, `esperando_respuesta` y `sin_actividad`.
- `contactos`: teléfonos múltiples (`TelefonoDeContacto`) con principal sincronizado a `Contacto.telefono`; duplicados busca en todos.
- `embudo.senales.oportunidad_ganada`, emitida en `on_commit` por cualquier camino.
- `graficas.lineas()` y `Serie`: varias series, meta punteada, negativos y huecos.
- `formato.dinero_compacto` y filtro `|dinero_compacto`.
- `importar`: «N/A», «NA», «-» y «no aplica» cuentan como vacío (`IMPORTAR_VACIOS`).
- `despliegue`: `desplegar.sh` para VPS (`--vps`) y units de systemd desde `DJANGOM["TAREAS_PERIODICAS"]` (`--systemd`); `manage.py djangom_check` dice qué llaves y middleware faltan, según declara cada AppConfig (`djangom_requiere`, `djangom_middleware`).
- `ui.css`: `.dm-sr-only`, `summary` accesible en Safari; los CSS de módulo ya no redefinen `--dm-*` sobre la marca del CRM.
- Formularios de referencia con `autocomplete="off"`; opción vacía de select en español (`djangom.web` en `INSTALLED_APPS`).

**Sin probar contra lo real:** `desplegar.sh` en un VPS, el workflow en GitHub Actions, la lectura chunked bajo gunicorn real.

## 0.9.0 (2026-11-15)

Módulos que faltaban, todos en incubación y con paridad de acciones: `organizacion`, `campos`, `reportes`, `proyectos`, `servicio`, `comisiones`, `gastos`, `pos`, `produccion`, `portal`, `bandeja`, `meta`, `canal_whatsapp`, `canal_instagram`, `canal_messenger`, `canal_correo`, `canal_telegram`, `canal_web` y `canal_sms`.
`cfdi` no entra: el PAC lo decide cada cliente.
Docstring de cada módulo: ajustes y lo que un CRM agrega.

**Incompatible al subir:**

- `ventas`, `compras` y `pagos` exigen `"djangom.organizacion"` en `INSTALLED_APPS`; sin ella, el system check da `djangom_organizacion.E001`.
- Migraciones en módulos existentes: `ventas` 0005, `compras` 0003, `pagos` 0004 (FK nullable a organización), más `djangom_organizacion` 0001.
- El `resumen` de ventas, compras y pagos trae la llave `organizacion`.
- `automatizaciones.crear` y `.editar` suben a v3: el disparador «mensaje» acepta `bandeja` y `canal`.
- `Pago.contacto` pasa a nullable: un pago saliente puede tener de beneficiario a una persona (`Pago.persona`). Código propio que lea `pago.contacto` debe aceptar `None`.
- Migraciones aditivas en módulos existentes: `pagos` 0005, `ventas` 0006.
- `gastos.reembolsar` y `comisiones.marcar_pagadas` ahora crean fila en `pagos`: el CRM agrega `djangom.pagos` a `INSTALLED_APPS` si usa comisiones, y `pagos.administrar` a los roles que reembolsan o pagan.
- `portal.atender_solicitud` y `portal.revisar_documento` por agente exigen en `ACCIONES_AGENTES`: `"contaminado": {"confirmar": ["portal.atender_solicitud", "portal.revisar_documento"]}`. Sin esa línea se niegan.
- Saldo, cobranza y estado de cuenta descuentan las notas de crédito vigentes. Una venta con notas vigentes ya no se cancela ni revierte sus entregas.

**Decisiones del 2026-11-06:**

- `pagos`: pago a una persona (`pagos.registrar_pago_a_persona`), caja con corte y Excel (`pagos.caja`). Reembolsos y comisiones pagadas son filas reales, ligadas y reversibles (`gastos.revertir_reembolso`, `comisiones.revertir_pago`). Las referencias viejas se quedan como histórico, sin fila ni dinero en caja.
- `ventas.notas`: nota de crédito por líneas (`ventas.emitir_nota`, `cancelar_nota`, `marcar_nota_timbrada`, `calcular_nota`), con prorrateo acumulado y folio `NC-` (`VENTAS_SERIE_NOTAS`, `VENTAS_PREFIJO_NOTAS`). Queda «por timbrar» para el futuro `cfdi`; no timbra nada.
- `pos.devolver_parcial` y `pos.calcular_devolucion`: reembolso en el corte de su turno y entrada de lo devuelto.
- `djangom.uuid_fiscal`: un UUID de CFDI no vive a la vez en `gastos` y `compras` de la misma organización. Candado consultivo en Postgres. Cancelar o borrar lo libera.
- `comisiones.calcular` devuelve `sin_organizacion` cuando hay cobros que no comisionan por no tener organización.
- `portal`: agentes con confirmación humana si el registro trae texto de terceros, por cualquier vía y sin estado entre llamadas (`@accion(contamina=...)`).
- `servicio`: cola por tomar (`servicio.cola`, `servicio.tomar`). Quien no administra solo escribe en lo suyo, y requiere `servicio.editar` para ver la cola. `abiertos` y `vencidos` cuentan toda la cola viva; `creados`, `resueltos` y tiempos siguen por periodo.
- `canal_correo`: solo se liga al contacto si la autenticación de Resend pasa (`dmarc=pass`, o `dmarc=gray` con `dkim=pass`) y su `from` coincide con el del MIME. Si no, va a revisión sin contacto, bot ni evento (`canal_correo.por_revisar`, `canal_correo.ligar_conversacion`). `CORREO_RECHAZAR_DMARC` pasa a `False`.
- `canal_instagram`: `responder_en_privado` es `solo_personas`; medios salientes con `CANAL_INSTAGRAM_MEDIOS_URL`, que espera storage con URL firmada (900 s por defecto).
- `organizacion`: quien es miembro de dos organizaciones abre por URL documentos de la que no tiene activa. Sin cambio de código; la activa acota listas, saldos y altas.

**Decisiones del 2026-11-08:**

- `comisiones`: una regla de monto fijo se revierte con la devolución que deja en cero lo cobrado neto de la venta: descuenta lo que pagó de fijo cada cobro que comisionó (de la misma organización y con base positiva), con la regla vigente en la fecha de cada uno (`fuentes.Base.fechas_revertidas`, `calculo.Reglas.fijo_revertido`, `calculo.monto_de(fijo_revertido=)`). La devolución parcial no lo toca, y la que se rige por porcentaje no descuenta fijos.
- `compras`: una factura cancelada libera su UUID para otra factura, como en `gastos`. Migración `compras` 0004 (restricción `dm_fprov_uuid_unico` condicional); revertirla falla si ya hay una viva y una cancelada con el mismo UUID.
- `pagos.caja`: devuelve `parcial` y `aviso_parcial` cuando el alcance de contactos deja fuera movimientos del periodo; la pantalla lo muestra. No suma lo que no se ve.
- `djangom.uuid_fiscal`: un documento sin organización se revisa contra todas, y el choque con otra organización no dice folio ni módulo. En `compras`, el UUID repetido de una factura de otra organización tampoco dice su título.
- `organizacion.asignar_huerfanos` (servicio y acción): devuelve `{"asignados", "omitidos"}` y deja sin organización el documento cuyo CFDI ya vive en ella o en otro huérfano, de cualquier módulo y sin distinguir mayúsculas, junto con sus pagos (filas que lo apuntan por documento genérico). **Incompatible**: el servicio antes devolvía solo `{modelo: filas}`.
- `pos`: un reembolso en efectivo desde mostrador no se liga al turno; se captura además como retiro de `pos`. Sin cambio de código.
- `pos`: una devolución parcial hecha por error se corrige volviendo a vender. Sin cambio de código.

**Arreglos de la revisión del 2026-11-06, con regresión:**

- `pagos`: aplicar un anticipo fallaba en Postgres (`FOR UPDATE` sobre el lado nullable de un join). Solo lo mostró la suite en Postgres.
- `pagos`: el estado de cuenta ya no mezcla notas de otra organización. `registrar_devolucion` guarda `tipo_cambio` (acción v2); las filas viejas siguen en 1.
- `ventas`: por defecto, una nota solo regresa al almacén lo que excede lo no entregado.
- `pos`: cancelar y devolver toda se rechazan si sacan más efectivo del esperado; una caja inactiva no vende; `abrir_turno` y `registrar_movimiento` declaran `monto`; `totales` de `pos.ventas` y `pos.turno` y `consultas.totales_de` son `{moneda: {...}}`, sin sumar monedas distintas.
- `automatizaciones`: reintentar usa solo una confirmación vigente y de los mismos datos (`ejecutor.confirmacion_que_ampara`); si no hay, pide otra.

**Arreglos de los bloqueos del consejo (2026-11-06), con regresión:**

- `pagos`: recibo, revertir y caja exigen membresía en la organización de cada fila, también en cobros de contacto; sin ella ya no se abre un pago por `grupo`. Un usuario con permiso directo sin rol ya no ve la caja ni recibos ajenos. El `grupo` de un pago a persona compara organización. Tipo de cambio 0 se rechaza, y la devolución siempre valida forma y moneda.
- `comisiones`: marcar y revertir bloquean también la comisión pareja; carrera reproducida en Postgres.
- `ventas`: prorrateo sin negativos tras cancelar una nota intermedia; la diferencia de cierre no cae en tasa 0 ni exentas; `notas.cancelar(reservar=)`.
- `pos`: una nota repetida no repite recibo ni bitácora.
- `acciones`: `@accion(contamina=...)` aplica todo el sub-alcance `contaminado`, también al repetir con clave; un id inexistente gasta la tasa.
- `canal_correo`: `ligar_conversacion` vale solo para esa conversación (`ligada:<id>:<dirección>`). La identidad real no recibe contacto ni conversación: antes, el correo autenticado heredaba el contacto del falso. Una respuesta autenticada del cliente abre conversación nueva, sin historia, y el bot no toma la conversación ligada. Una dirección sin autenticar de más de 230 caracteres va a `CorreoIgnorado`.
- `canal_correo`: ligar se rechaza si otra conversación ligada ya dio esa dirección a otro contacto.
- `acciones`: repetir con clave sobre un registro ya borrado cuenta como de terceros.
- `bandeja`: `reintentar` y `devolver_al_bot` rechazan un canal desinstalado.
- `servicio`: `puede_escribir` niega a quien no tiene pk.

**Existentes:**

- Regla: de djangoM se usa el código, nunca la interfaz (`docs/dominio.md`).
- `adjuntos.firmas` reconoce OGG/Opus, MP3, AAC, M4A, MP4, 3GP, WAV, WEBM, MKV y AMR por sus bytes. Se descargan como adjunto. El CRM agrega sus extensiones a `ADJUNTOS_EXTENSIONES` (`ogg` para notas de voz); el valor de fábrica no cambió.
- `permisos.registrar_restriccion`: regla por fila que se suma al alcance.
- `contexto.usar(organizacion=)` y `contexto.fijar_organizacion`; el ejecutor de acciones carga la activa del agente (1 consulta más por llamada de agente).
- `ventas`: `aceptar`, `registrar_entrega` y `revertir_entrega` aceptan `reservar=False`.
- `chatbot.registrar_gancho(origen, función)`; un evento con `datos.contaminado` corre contaminado aunque la regla sea de patrón.

**Arreglos de la revisión, con prueba de regresión:**

- `pos`: el corte refleja un reverso hecho desde `pagos`; cancelar o devolver esa venta no repite el reverso; lo posterior al cierre sale en `consultas.ajustes_fuera_de_turno`.
- `pagos`: con varias organizaciones, un pago sobre un documento sin organización nace sin ella; pendientes, saldo y estado de cuenta cuadran en cada vista.
- `comisiones`: candado del mes en `marcar_pagadas`, una base con fila vigente en un mes posterior no se toca al recalcular (`en_mes_posterior`), y el monto sale de la base redondeada.
- `canal_correo`: https y host público en cada redirección de descarga.

## 0.8.2 (2026-11-10)

Sin migraciones.

- `graficas.barras(..., maximo=)`: el valor que llena el riel (100 para porcentajes). Sin él, la barra más alta llenaba el riel y un 33 % de cumplimiento se veía lleno (comedores). Un valor arriba del máximo llena el riel sin cambiar la escala de las demás barras; un máximo de cero o negativo se ignora y acepta Decimal.

## 0.8.1 (2026-11-01)

Sin migraciones.

- Riel con secciones en escritorio: la `flex-basis: 100%` de `.dm-riel-seccion` (pensada para la fila del cajón) se volvía alto en la columna y repartía huecos irregulares entre secciones (coebsa, arriba de «Compras» y «Catálogos»). Ahora `flex: none`.

## 0.8.0 (2026-11-01)

Premium: lo que hace que un CRM se sienta caro (propuesta aprobada en fina el 2026-11-01; skill `/premium`).
Al subir un CRM: migración nueva `djangom_vistas` 0001; agregar `djangom.vistas` y `djangom.paleta` a `INSTALLED_APPS` y sus rutas solo si se usan.
Sin cambios incompatibles: el acabado nuevo de `ui.css` y `app.css` llega solo; una base propia debe enlazar `djangom/ui/fuentes/inter.css`.

- Acabado: Inter 4.1 variable servida por djangoM, tokens `--dm-*` nuevos (sombras 1/2/3, escala de texto 12-24, espacios, radios, curva), `.dm-btn-fantasma`, `.dm-estado[data-tono]`, `.dm-cuenta`, `.dm-vacio`, filtro `|cuando` con fecha relativa y urgencia (`djangom_formato`; cargar `djangom_actividades` después).
- Menú de todo CRM (`djangom.ui.menu`): riel de íconos con cajón en el teléfono, `Entrada`, `Marca`, `{% barra_superior %}` con migas; bloque `final` en la base.
- Ficha de registro (`djangom_registro`): `cabecera_registro` con claves, `etapas`, `linea_tiempo`, `relacionados`, layout `dm-ficha`.
- Ficha de registro: `eventos_de_historial(registros, tonos=None, iconos=None)` (y `evento_de_registro` para uno) pasa la bitácora de `djangom.auditoria.historial()` a eventos de la línea de tiempo: «Alta», «Pasó a «Cerrada»» con el tono de `tonos` (por valor guardado o texto visible), «Cambió monto» con «antes → después», «Cambió N campos», notas y autor, sin una consulta por registro. Lo reimplementaban dos fichas de coebsa.
- Ficha de registro: el título de la cabecera ya no parte un folio («IFB-SC-2026-» / «0002» con tres acciones, coebsa). Cada palabra va entera (`.dm-cabreg-palabra`) y, si no cabe junto a las acciones, las acciones bajan a su renglón; partir queda como último recurso en una tarjeta de menos de 260 px.
- Selección múltiple (`djangom_seleccion`): casillas con Mayús, `barra_seleccion` flotante y esqueleto `data-dm-resultados`.
- Pruebas: caché LocMem y caché de permisos apagada en las pruebas de despliegue.
- `declaradas`: una clase con nombre `_Base` es base privada y no se registra (sus hijas sí). Con 0.7 coebsa no arrancaba: `_ImportarContactos` daba la clave «__importar_contactos». `accion = None` en la base no servía: se hereda y apaga a las hijas.

Vistas guardadas (`djangom.vistas`, app `djangom_vistas`; propuesta premium 2026-11-01, fina).

- Modelo `VistaGuardada(usuario, ruta, nombre, consulta, compartida, orden, creada)`, migración `0001_initial`; nombre único por usuario y lista.
- `vistas.registrar(ruta, [Predefinida(nombre, consulta)], contar=, permiso=, ignorar=)` en el `ready()` del proyecto; `contar(request, QueryDict) -> int` corre una vez por consulta y petición.
- `vistas.normalizar(consulta)`: sin `page`/`pagina` ni valores vacíos, claves y valores en orden; con `periodo` de djangom.periodo, solo los campos de su modo.
- `{% load djangom_vistas %}{% vistas request %}`: pestañas (predefinidas, compartidas de otros, propias) con `dm-cuenta`, la activa por consulta normalizada, «Guardar vista» si hay filtros sin vista, «Editar vista» (nombre y compartir) y «Borrar» si la activa es propia. POST con sesión y CSRF a `djangom_vistas:guardar|editar|borrar`; la de otro responde 404. Ajuste VISTAS_MAXIMO (50).
- `{% chips_filtros form %}`: un chip por filtro con valor (etiqueta de la opción, «Sí», fecha corta), la × quita ese parámetro y la página; «Quitar todo» con dos o más. Excluye ocultos, `data-dm-sin-chip` y `excluir="a,b"`.

Ficha de registro: las claves de la cabecera ya no parten una cifra a la mitad («$1,860,000.0 / 0» con cinco claves en una ficha de 735 px). `overflow-wrap: break-word` y columnas `minmax(min-content, 1fr)`: la cifra ensancha su columna y los textos largos ceden.

Riel con muchas entradas (coebsa: 21 en 6 áreas no cabían a 900 px). Todo opcional; sin los parámetros nuevos el riel pinta igual.

- `Seccion(titulo, entradas)` en la lista `menu`, junto a entradas sueltas: cerrado, una raya fina entre secciones; abierto, rótulo de 12 px (tinta del riel al 70 %, AA). Con secciones, entradas de 32 px: 21 entradas en 6 secciones, marca y pie caben a 900 px. `marcar_activa` recorre las secciones.
- Solo la lista desplaza: marca, pie y usuario quedan quietos (antes desplazaba el riel entero).
- `pie=[Entrada]` en el include: entradas al fondo, fuera del desplazamiento (Configuración); llevan `data-dm-ir` y `data-dm-atajo` como las demás.
- `usuario=False` en el include omite el bloque de usuario cuando la barra superior ya trae el menú de cuenta.
- `Marca(..., imagen=url)`: el logo (alt = nombre) en lugar del monograma, de 40 px con el riel cerrado.

Otras faltas de coebsa:

- Etapas: cada paso lleva `title` con su nombre; con más de 5 (`dm-etapas-compactas`) las hechas quedan en su palomita, las pendientes en su número y la en curso con el nombre completo (con 8 en ~735 px se leía «Pri…»).
- Base: sin `encabezado` ni `acciones` no pinta `.dm-encabezado`, y sin `encabezado` no pinta `<h1>` vacío (toda ficha con `cabecera_registro` lo traía). Tag nuevo `{% load djangom_bloques %}{% capturar nombre %}…{% endcapturar %}` para preguntar si un bloque vino vacío.
- Barra de selección en el teléfono: un solo renglón (a 390 px el conteo quedaba arriba y los botones abajo). Conteo corto «N elegidas» (el lector sigue oyendo «N seleccionadas»), los botones con ícono muestran solo el ícono y, si no caben, desplazan de lado; sin `Esc`.
- Chips de filtros: el valor de un `ModelChoiceField` o `ModelMultipleChoiceField` sale de `label_from_instance` del campo (la etiqueta que el form ya define), no de `str(obj)`.
- Filtro `|hace` (`djangom_formato`): el mismo `<time class="dm-cuando">` con la fecha exacta en `title` y «Hace 3 días» / «Hoy», sin `data-urgencia` (tinta tenue). Para actividad pasada, que con `|cuando` salía en rojo como vencida.
- Pestañas: una opción de `pestanas.elegir` puede traer la cuenta como tercer elemento (`("documentos", "Documentos", 4)`); `Pestana.cuenta` se pinta como `.dm-cuenta` junto al rótulo. Sin ella, igual que antes.

Riel: el atajo ya no se pinta junto al rótulo (a 240 px pisaba «Documentos por revisar»); sigue en `data-dm-atajo` y lo enseñan la paleta y `?`. Selección en teléfono: la casilla abre el primer renglón de la tarjeta en vez de flotar en la esquina encima del estatus.

Paleta de comandos (`djangom.paleta`, propuesta premium 2026-11-01 de fina).

- App nueva `djangom.paleta` (label `djangom_paleta`): `{% load djangom_paleta %}{% paleta %}` pinta el `<dialog>`, su CSS y su JS; `{% paleta_disparador %}` el botón «Buscar o ejecutar… ⌘K» (Ctrl K fuera de Mac). Abre con ⌘K / Ctrl+K y con «/»; `?` muestra los atajos; `g` + letra navega.
- Grupos: «En esta página» (`data-dm-comando`, ↵ hace clic), las fuentes del servidor y «Ir a» (`data-dm-ir` dentro de `.dm-riel` o `[data-dm-riel]`, con `data-dm-atajo`).
- `paleta.registrar_fuente(clave, titulo, funcion, icono=, orden=, permiso=)`, `paleta.Resultado`, `paleta.limite()`; `path("paleta/", include("djangom.paleta.urls"))`. Ajustes PALETA_MAX_POR_FUENTE (5) y PALETA_MIN_CARACTERES (2).

## 0.7.1 (2026-11-01)

Sin migraciones. Rompe solo a quien llame herramientas MCP por nombre con punto: `MCP_SEPARADOR = "."` lo deja como estaba.

- `mcp`: las herramientas se llaman `ventas__enviar` de fábrica (antes `ventas.enviar`). Las API de Claude y de OpenAI solo aceptan `^[a-zA-Z0-9_-]{1,64}$` en un nombre de herramienta: con punto, un cliente que no lo traduzca falla. `MCP_SEPARADOR = "."` vuelve al punto. Dos acciones que darían la misma herramienta (`x.a__b` y `x.a.b`) o, con `__`, un nombre de más de 64 caracteres son error de configuración, como en `djangom.agente`; con `.` no se topa, porque la spec de MCP admite nombres más largos. Probado de punta a punta con el SDK oficial (`mcp` 2.3.0, OAuth completo: descubrimiento, registro dinámico, PKCE, `resource` e `iss`) y Claude real (Haiku 5.5 y Sonnet 5.5) eligiendo las herramientas.
- `asistente`: el aviso tras «Aprobar» dice que lo escribe el CRM y el sistema lo explica; contra la API real, 3 de 5 respuestas contestaban «según lo que me indicas» como si la persona lo afirmara sin pruebas, y con el cambio 0 de 5.

## 0.7.0 (2026-11-01)

Capa de plataforma, fases 1, 2 y 3 ([docs/plataforma.md](docs/plataforma.md)).
Al subir un CRM: migraciones nuevas en `djangom_acciones` (0004 y 0005), `djangom_automatizaciones` (0004 a 0007), `djangom_mcp`, `djangom_agente` y `djangom_asistente`; respaldar la base antes.
Extras nuevos: `ia` (anthropic) para el agente, el asistente, el chatbot y el paso «ia»; `mcp` (django-oauth-toolkit) para el conector. En producción, `MCP_RECURSO` es obligatorio si se instala `djangom.mcp` (`verificar_produccion` lo revisa).
Probado contra la API real de Anthropic (Haiku 5.5 y Sonnet 5.5): agente con herramientas, asistente con aprobar desde el chat, chatbot con acción, conocimiento y paso a humano, y el paso «ia» al clasificar, extraer y redactar. El conector MCP se probó con el SDK oficial (`mcp` 2.3.0), todavía no desde Claude ni ChatGPT.
Cambios incompatibles en acciones de lista (versión 2 o más): `pagina` en lugar de `saltar`, `ocultas` en lugar de `ocultos`, `total` en lugar de `total_pendientes` en `actividades.del_objeto`.

### Fase 1: paridad y núcleo de acciones

- `hoja`, `tablero`, `importar`: cada clase declarada (`Hoja` con `modulo`, `Tablero` con permiso, `Importacion` con `permiso`) gana sus acciones sin código extra (`djangom.declaradas`): `hoja.<clave>.filas/.opciones/.editar_celda/.previa_varios/.editar_varios`, `tablero.<clave>.ver/.mover`, `importar.<clave>.previa/.aplicar` (archivo en base64 con tope `IMPORTAR_MAX_BYTES`); sus vistas escriben por el ejecutor con los mismos 409.
- `permisos`: `permisos.roles`, `.usuarios`, `.asignar_rol`, `.crear_usuario`, `.activar`, `.desactivar` (módulo «usuarios»); solo se asignan roles del código y nadie da más de lo que tiene.
- `auditoria`: `auditoria.historial` por objeto con periodo y evento, solo de registros visibles; módulo «auditoria» y `AUDITORIA_MODELOS` para acotar.
- `acciones`: `permiso=` acepta una función `(usuario, objeto, datos)`; `ErrorDeAccion.original` y `.validacion` (las vistas ya no leen `__cause__`); `PeriodoIn` común en todos los módulos; `PaginaIn` y `paginar` en todas las acciones de lista (`total`, `pagina`, `limite`, `siguiente`, `ocultas`; agenda y tablero del embudo siguen acotados por grupo); instantánea del catálogo en `tests/catalogo_acciones.json` que falla si un esquema cambia sin subir `version`; `paridad.formularios_que_escriben`.
- `permisos.heredar_alcance(modelo, *campos)`: direcciones, personas de contacto y pagos se ven solo si se ve su contacto.

### Fase 2: agentes

- Tokens de agente (`Token`, `acciones.tokens/.crear_token/.revocar_token`): sha256, valor visible una vez, caducidad obligatoria (`ACCIONES_TOKEN_DIAS_MAX`), revocación, vía y alcance propio que solo angosta `ACCIONES_AGENTES`. `contexto.usar(alcance=...)`.
- Alcance de agentes: llaves `confirmar` y `topes` (`monto_operacion`, `monto_dia`, `operaciones_dia`, `por_minuto`), `@accion(monto=...)`, `Ejecucion.monto`. Sin las llaves no hay límites.
- Confirmación humana de un solo uso (`Confirmacion`, `RequiereConfirmacion`, `acciones.confirmaciones/.aprobar_confirmacion/.rechazar_confirmacion`): resumen simulado, mismos datos exactos, gana una de dos llamadas a la vez; decide solo una persona.
- REST (`djangom.acciones.urls`: `GET catalogo/`, `POST <nombre>/` con `Authorization: Bearer`, códigos 400/401/403/404/409/428/429), `manage.py accion --token/--confirmacion`, pantallas de tokens y confirmaciones (`urls_crm`), módulo de permisos «agentes». `verificar_produccion` revisa tokens.
- `djangom.mcp` (extra `mcp`, django-oauth-toolkit 3.4.1, BSD): conector MCP remoto para Claude y ChatGPT. `POST /mcp` sin estado (spec 2026-07-28, con `initialize` de 2025-11-25), una herramienta por acción visible con anotaciones por efecto, errores de negocio como `isError`, confirmación con `confirmacion=<id>`. OAuth 2.1: RFC 9728 y 8414, PKCE S256, audiencia RFC 8707 exigida, CIMD y DCR, refresh con rotación; consentimiento que angosta por módulo y «Conexiones de agentes» (`mcp.conexiones`, `mcp.revocar_conexion`).
- `@accion(solo_personas=True | "motivo")`: lo que decide una persona en el CRM; el alcance lo niega a toda vía de agente antes del esquema y el catálogo de esa vía no lo lista (tokens, confirmaciones, aprobaciones de automatizaciones, conexiones MCP, `asistente.enviar`/`.reanudar`). Cambio: `acciones.revocar_token` ya no lo ejecuta ninguna vía de agente.
- MCP: en 2026-07-28, `tools/list` y `server/discover` llevan `cacheScope` y `ttlMs` (sin ellos el SDK oficial rechazaba la respuesta); prueba de conformidad opcional con `mcp` 2.3.0 en 2026-07-28 y 2025-11-25 (`uv run --with mcp==2.3.0 python runtests.py tests.test_mcp_conformidad`).
- `verificar_produccion` falla con la auditoría instalada sin `AUDITORIA_MODELOS` y avisa con `djangom.mcp` sin `MCP_RECURSO`.
- `djangom.agente`: bucle de agente sobre el catálogo con la llave del cliente (todas las herramientas de una respuesta, errores como `is_error`, resultados delimitados y contaminación desde la bitácora, confirmación con `reintentar`, topes de pasos, tokens y gasto por hilo, usuario y CRM en `ConsumoAgente`, refusal y max_tokens, herramientas extra con `termina`).
- `djangom.asistente`: asistente del CRM para el personal: conversaciones privadas, chat en `/asistente/` que muestra cada acción usada y aprueba confirmaciones; acciones `asistente.*`; `ASISTENTE_SISTEMA`.

### Revisión de seguridad y corrección (2026-10-31)

- Campos `acciones.Secreto` enmascarados en `Ejecucion.datos` en toda ruta (antes `permisos.crear_usuario` dejaba la contraseña en claro al negarse o fallar; sube a v2). `Confirmacion.huella_secretos` (HMAC): una confirmación ya no ampara la misma llamada con otra contraseña (migración `djangom_acciones` 0005).
- Alcance: llave `contaminado` en `ACCIONES_AGENTES`, `por_via` y el alcance propio, que se aplica además cuando hay texto de terceros. `automatizaciones.conversaciones` y `.conversacion` contaminan el contexto; `agente.delimitar` neutraliza el código del hilo dentro del dato y el chatbot lo quita de lo que recibe el cliente.
- `verificar_produccion` falla sin `MCP_RECURSO` con DEBUG apagado y avisa de topes `por_minuto` con caché local. El consentimiento MCP rotula «sin verificar» a los clientes de DCR o CIMD; con `skip_authorization` o `approval_prompt=auto` muestra la pantalla y nunca sale código sin ella.
- Consejo de tres familias: secretos dentro de dicts, listas y opcionales también se enmascaran y entran en la huella; un monto NaN o Infinity es `EntradaInvalida`; un alcance propio exige `ver` y `mover` explícitos (`alcance.validar_propio`); `excluir` del agente se aplica en el ejecutor, no solo al listar; sin el SDK `anthropic`, error de configuración claro; DCR de MCP con tope por IP del cliente (la de `djangom.web.seguridad.ip_cliente`, detrás del proxy de confianza) y minuto (`MCP_DCR_POR_MINUTO`, 10).
- Chatbot: el formulario conserva y edita el filtro del disparador «mensaje»; si una persona toma la conversación mientras el bot piensa, su respuesta queda como nota interna; una respuesta vacía del modelo no entra al historial; si falla el encolado, contesta en línea.

### Pruebas en navegador

- E2E en Chrome (`DJANGOM_E2E=1`) del formulario de reglas, la consola del bot y el chat del asistente con aprobar desde el chat. La ficha lateral de una conversación del chatbot ya no parte las palabras en escritorio.

### Fase 3G: chatbot

- `Bot`, `Conocimiento`, `Conversacion` y `MensajeDeConversacion` (migración `0007_chatbot`). `chatbot.responder(conversacion, texto)` contesta con `djangom.agente` por la vía «automatizacion», con la cuenta y el alcance del bot, todo lo del cliente delimitado y contaminado.
- Herramientas `pasar_a_humano` y `buscar_conocimiento`; traspaso por regla (refusal, error, gasto, pasos, max_tokens); horario de atención; memoria de los últimos N turnos; topes por conversación y por día.
- Evento `automatizaciones.mensaje_recibido` y disparador de reglas `{"tipo": "mensaje"}`; `automatizaciones.crear` y `.editar` suben a v2.
- 15 acciones del chatbot (configurar bots y la consola: `solo_personas`); pantallas de bots con alcance por módulo, conocimiento, consola de prueba y bandeja de conversaciones (tomar, responder, devolver, cerrar). Ajuste `AUTOMATIZACIONES_BOT_CONOCIMIENTO_MAX`.

### Fase 3E: pantallas de automatizaciones

- Lista de reglas, formulario sin JSON (disparadores de evento, cron legible, fecha relativa y webhook; condiciones «todas/alguna»; los siete tipos de paso, con los datos de cada acción como campos según su esquema y el catálogo filtrado a lo que la cuenta puede), historial por estado y periodo, ejecución paso a paso con reintentar y cancelar, aprobaciones, avisos y consumo de IA. Acciones `automatizaciones.cuentas` y `automatizaciones.catalogo`.

Fase 3F: flujos en Python.

- Decorador `@flujo(nombre, disparador=..., cuenta="servicio-x", condiciones=...)` (`from djangom.automatizaciones import flujo`), en el `flujos.py` de cada app (autodiscover al arrancar). Nombre repetido, inválido o disparador mal formado: ImproperlyConfigured.
- Cada flujo es una `Regla` con `flujo` = su nombre (campo nuevo, único si no está vacío; migración `0005_flujos`) y `pasos` vacío; cualquier disparador de las fases A y B. La crean o ponen al día `manage.py automatizaciones sincronizar_flujos` y post_migrate (AUTOMATIZACIONES_FLUJOS_AL_MIGRAR), inactiva al crearse; la cuenta se busca por username de cuenta de servicio y sin una válida no se activa (una activa que la pierde se pausa, igual que la de un flujo que ya no está en el código). Disparador, condiciones y cuenta no se editan por acción.
- `ctx.accion(nombre, datos)` corre por `acciones.ejecutar(..., via="automatizacion")` como la cuenta, con clave `<token>:f<n>` y su `PasoEjecutado`; `ctx.log(texto)` deja un paso «log»; `ctx.variables` es de solo lectura. Reintentar corre la función desde el inicio y lo ya hecho devuelve su resultado guardado: el flujo debe ser determinista. Tope AUTOMATIZACIONES_FLUJO_PASOS_MAX (200).
- Un error del código deja la ejecución fallida con tipo, mensaje y un extracto del traceback (archivo:línea en función, sin locales ni rutas absolutas). `Suspender` queda como punto de extensión para `ctx.esperar` de la fase C; hoy deja la ejecución fallida.

Fase 3C: esperas y aprobación.

- Paso «esperar» (`{"tipo": "esperar", "duracion": {"dias", "horas", "minutos"}}` o `"hasta": "<ISO o {{variable}}>"`): la ejecución queda `esperando` con `reanudar_en` y `procesar_eventos` (el periódico y en línea) la retoma desde el paso siguiente. Un «hasta» ya pasado sigue de inmediato; tope AUTOMATIZACIONES_ESPERA_MAX_DIAS (365). Si la regla se pausó mientras tanto, termina cancelada.
- Paso «aprobacion» (`usuarios`, `rol`, `titulo`, `texto`, `caduca_horas` 72, `al_caducar` «rechazar» o «continuar»): modelo `Aprobacion`, un Aviso a cada aprobador con enlace AUTOMATIZACIONES_APROBACION_ENLACE; aprobar retoma, rechazar cancela con motivo, caducar aplica `al_caducar`. Variables `{{aprobacion.decision}}`, `{{aprobacion.decidida_por}}`, `{{aprobacion.motivo}}`.
- Acciones `automatizaciones.aprobaciones`, `.aprobar` y `.rechazar` (módulo «avisos»; solo un aprobador, nunca por una vía de agente ni con una cuenta de servicio; una sola decisión gana) y `.cancelar` (ejecución pendiente, en espera o en aprobación). Ninguna regla puede usar `aprobar`/`rechazar` como paso. Migración `0004_esperas`.

Fase 3D: el paso de IA con tope de gasto.

- Paso «ia» (`djangom.automatizaciones.ia`): `clasificar` (una de `opciones`, por salida JSON con esquema en `output_config.format`, sin herramientas: Sonnet 5.5 rechaza `tool_choice` forzado), `extraer` (exactamente los `campos` con tipo `texto`, `numero` o `fecha`, validados con pydantic) y `redactar` (texto con tope AUTOMATIZACIONES_IA_REDACTAR_MAX). Una salida que no cuadra es paso fallido. Queda en `{{ia.<variable>}}`.
- Contra la inyección: `instrucciones` fijas (sin variables) en el sistema y la `entrada` como dato en el mensaje del usuario, entre delimitadores con nonce. La IA no llama acciones. Su respuesta contamina la ejecución y los pasos siguientes.
- La regla elige el alias `rapido` o `potente`, nunca un id de modelo: AUTOMATIZACIONES_IA_MODELO (`claude-haiku-5-5`) y AUTOMATIZACIONES_IA_MODELO_POTENTE (`claude-sonnet-5-5`).
- Llave del cliente en `DJANGOM["ANTHROPIC_API_KEY"]`; no entra a variables, historial, bitácora ni motivos.
- Modelo `ConsumoIA` (migración `0006_ia`) con los tokens de `usage` y el costo estimado (AUTOMATIZACIONES_IA_PRECIOS). Topes AUTOMATIZACIONES_IA_TOPE_DIARIO_USD (5, por regla) y AUTOMATIZACIONES_IA_TOPE_GLOBAL_USD (50): si la llamada podría pasarlos, falla sin llamar.
- Esfuerzo `low` por defecto (AUTOMATIZACIONES_IA_ESFUERZO): Haiku 5.5 y Sonnet 5.5 piensan siempre y el pensamiento sale de `max_tokens`. Una respuesta con `stop_reason` «refusal» es paso fallido con su motivo.
- 3 intentos con espera corta ante límite de tasa, 5xx o red; un timeout (AUTOMATIZACIONES_IA_TIMEOUT, 120 s) no se reintenta porque la llamada pudo cobrarse, y otro error de la API falla en el acto. Una respuesta cortada en `max_tokens` es paso fallido en las tres tareas.
- Acción `automatizaciones.consumo_ia` (lee, `administrar`): por regla, día y modelo, con mes o rango (por defecto el mes en curso).
- Extra nuevo `ia` (`anthropic>=2.3`, Apache-2.0).

## 0.6.0 (2026-10-31)

Al subir un CRM desde una versión anterior: respaldar la base antes de migrar (índices nuevos sobre tablas grandes y el llenado de `pagos.AcumuladoVenta`) y, si se cobró mientras corría la migración, `manage.py recalcular_acumulados`. `herramientas/actualizar-djangom.sh` lista lo demás.
Incluye lo de la 0.5.0, que no tuvo etiqueta propia.

### Rendimiento con volumen (banco de carga)

Medido con el banco de [`herramientas/carga`](herramientas/carga/README.md): 13 módulos, volumen de 3 años, 1 vCPU y 2 GB. Método y cifras en [docs/rendimiento.md](docs/rendimiento.md).

- **Búsqueda**: `texto.CampoBusqueda` (columna generada con el texto ya normalizado) e `IndiceTrigrama` (GIN de pg_trgm en Postgres) en contactos, personas, productos, ventas, órdenes, facturas de proveedor y oportunidades. `buscar()` manda lo que cruza una relación a muchos como subconsulta, sin JOIN ni DISTINCT. El autocompletar de contactos pasó de 1.8 s a 5 ms con 20 mil filas. La hoja usa la columna si el modelo la tiene; si ninguna cubre exacto sus campos, `buscar()` prefiltra por la más chica que los trae (la búsqueda de la hoja pasó de 447 a 38 ms).
- **Permisos en caché compartida**: el rol y los permisos se leen una vez entre peticiones (`permisos/memoria.py`); cualquier cambio de grupos o permisos cambia una versión aleatoria y lo guardado deja de valer en todos los workers. Solo se enciende con una caché compartida (Redis, archivos); `PERMISOS_CACHE` la fuerza.
- **`despliegue.cache(env)`**: Redis con `REDIS_URL` o archivos con tope, y sesiones `cached_db`. `redis` entra al extra de producción sugerido.
- **Pagos**: saldos, bandeja, antigüedad, estado de cuenta, «con saldo» y anticipos en SQL, paginando en la base; índices de `Pago` por documento y fecha.
- **Pagos, acumulado de cobros**: `AcumuladoVenta` guarda lo cobrado y la fecha del último pago por venta; lo mantienen `Pago.save` (sumando con `F()`) y `bulk_create`, y `pagos.models.recalcular_acumulados()` lo rehace si alguien escribe pagos por SQL. La tabla de pagos sigue siendo la única fuente: las cuentas a una fecha anterior al último pago vuelven a sumar los pagos. `Venta.dia_pedido` y `Venta.vence` son columnas generadas con índice parcial de cobranza (calculadas con el `TIME_ZONE` de la migración). La bandeja pasó de 220 a 40 ms.
- **Ventas y compras**: sumas de facturas en SQL, PDF y correo fuera del candado de la fila, partidas en lote.
- **Embudo, tiempos y conversión**: el tiempo por etapa sale de una sola pasada con `LEAD` sobre la bitácora y la conversión de un solo recorrido por oportunidad, con el índice nuevo `dm_auditoria_pasos` en `Registro` (los indicadores pasaron de 290 a 74 ms). La agenda carga el objeto de cada fila una vez para los cuatro grupos.
- **Embudo e inventario**: pronóstico, conversión y tiempos por etapa en SQL; kardex paginado con saldo corrido en la base; `recalcular_existencias` bloquea solo lo que difiere; conteos y ajustes masivos en lote.
- **Importar, exportar, automatizaciones, actividades**: existentes buscados solo entre las llaves del archivo; exporte con tope (`EXPORTAR_MAX_FILAS`) y Excel en modo de solo escritura; outbox con índice por fecha y purga (`manage.py automatizaciones purgar`, `AUTOMATIZACIONES_RETENCION_DIAS`); fechas relativas con NOT EXISTS; la agenda pone tope también a vencidas y hoy.
- **Exportar a Excel**: el estilo de cada celda se arma una vez por columna y los exports recorren el queryset con `iterator(chunk_size=exportar.CHUNK_EXPORTE)`; con la caché del queryset, 30 mil ventas dejaban 193 MB vivos mientras se escribía el libro y el worker llegaba a 1 GB (export de ventas: 220 a 52 MB).
- **`despliegue`**: `DB_POOL_MAX` sale por defecto de `GUNICORN_THREADS` (con 4 conexiones y 8 hilos, bajo carga los sobrantes daban 500 al vencer `DB_POOL_TIMEOUT`); el entrypoint recicla workers con `GUNICORN_MAX_REQUESTS` (1000, con 10 % de variación).
- **`ui`**: `{% opciones_usuarios %}` pinta los select de usuarios sin instanciar modelos (con 450 cuentas costaba más que la tabla); el `<body>` lleva el token CSRF en `hx-headers` (la hoja daba 403 sin la cookie).
- **Postgres**: la suite corre también en Postgres (`DJANGOM_PG=…`, ver runtests.py); `select_for_update(of=("self",))` en ventas, inventario y adjuntos, que en Postgres fallaban con «FOR UPDATE cannot be applied to the nullable side of an outer join».

- **Revisión del consejo antes de la etiqueta** (tres familias más dos revisores con el repo; 15 bloqueos confirmados y arreglados con prueba, el resto descartado con razón):
  - La caché de permisos guarda bajo la versión vista antes de leer la base y la vuelve a subir al confirmar: un rol revocado podía seguir valiendo 300 s. La llave lleva una huella del proyecto y `despliegue.cache` pone `KEY_PREFIX` (`CACHE_PREFIJO` o `DOMINIO`), para varios CRM en un mismo Redis.
  - Ventas, compras y embudo buscan en el contacto por `Contacto.busqueda_fiscal` (nombre, comercial y RFC) y `busqueda_nombre`, como antes: con la columna entera se adivinaba el correo de un contacto ajeno.
  - `pagos`: `loaddata` rehace el acumulado, comando `recalcular_acumulados`, una página de pendientes omite lo que se saldó entre lecturas.
  - Correo de ventas y compras: se relee el estado antes del SMTP, un borrador reabierto sale con los datos fiscales de hoy y la nota de un correo que ya salió se queda en la bitácora.
  - Agenda: «hoy» sin tope y «vencidas» sin tope cuando hay periodo; avisos de automatizaciones reconectan si el SMTP se cae a media lista; `importar.Precarga` se apaga con un `clean()` propio y no ignora `""` ni valores con NUL.

### Pulido de UI (COEBSA)

- `.dm-btn svg` fija el ícono a 16 px; el buscador de `.dm-filtros` es más ancho; los hover de `ui.css` van en `@media (hover: hover)`.
- Nuevo `djangom/ui/_paginacion.html` (rango «A-B de N», Anterior, «Página X de Y», Siguiente; variables `pagina` y `consulta`). Los parciales de catálogo y compras delegan en él.
- La cabeza de `base.html` pasa de `<header class="dm-encabezado">` a `<div>`.

### Emisor por documento

- `DJANGOM["DOCUMENTOS_EMISOR_DE"]` (opcional): ruta punteada a `f(documento) -> dict | None`. `pdf.emisor(*propios, documento=None)` lo usa si devuelve algo y si no cae al emisor global; ventas, compras y pagos pasan su documento. Sin el ajuste nada cambia.
- Las plantillas de actividades, catálogo, inventario, tablero y hoja conservan el `cabeza` de la base (`{{ block.super }}`): perdían el CSS del proyecto.

Fase 3A de la capa de plataforma ([docs/automatizaciones.md](docs/automatizaciones.md)): el motor de reglas.

### Nuevo

- **`djangom.automatizaciones`**, app nueva (label `djangom_automatizaciones`, con migraciones), en incubación: `Regla`, `EjecucionDeRegla` (única por regla y disparo), `PasoEjecutado` y `Avance` (marca del outbox).
- Disparador «evento»: patrón fnmatch sobre `Evento.nombre` y filtro sobre sus datos; el procesador lee el outbox en orden desde su marca y repasa los últimos AUTOMATIZACIONES_MARGEN_SEGUNDOS (60).
- Pasos `accion` (cualquier acción del catálogo, con variables por ruta `{{evento.salida.id}}`, sin plantillas ni eval) y `condicion` (`=, !=, >, >=, <, <=, contiene, en, existe` con `todas`/`alguna`).
- Cada regla corre como su cuenta de servicio por la vía «automatizacion», con `token_id` «automatizacion:<regla>:<ejecución>»: permiso del rol, alcance de agentes, tope de cadena AUTOMATIZACIONES_PROFUNDIDAD_MAX (5) y una regla no se dispara con lo suyo salvo `se_dispara_con_lo_propio`.
- Acciones `automatizaciones.crear`, `.editar`, `.activar`, `.pausar`, `.listar`, `.detalle`, `.ejecuciones`, `.ejecucion` y `.reintentar`; módulo de permisos «automatizaciones» (se apaga con `DJANGOM["AUTOMATIZACIONES_PERMISOS"] = False`).
- Comando `manage.py automatizaciones procesar`.
- Extra `automatizaciones` (`procrastinate>=3.10`): trabajos `procesar_eventos` (periódico, AUTOMATIZACIONES_CRON) y `correr_ejecucion`; sin Postgres corre en línea (AUTOMATIZACIONES_EN_LINEA).

Fase 3B: los demás disparadores y los pasos que hablan hacia afuera.

- Disparador «programado» (`{"tipo": "programado", "cron": "0 8 * * 1"}`, en TIME_ZONE, con `croniter`): clave `cron:<minuto>`; si el sistema estuvo caído, dispara solo el último minuto pendiente por regla. Variable `{{disparo.fecha}}`.
- Disparador «fecha» (`{"tipo": "fecha", "modelo", "campo", "dias", "filtro"}`): objetos que la cuenta de la regla ve (`permisos.visibles`) cuya fecha + días llegó dentro de AUTOMATIZACIONES_FECHA_VENTANA_DIAS (7); clave `fecha:<pk>:<fecha>`, que vuelve a contar si la fecha cambia. Solo modelos de `DJANGOM["AUTOMATIZACIONES_MODELOS_FECHA"]` (vacía por defecto); con su módulo de permisos, quien arma la regla debe poder verlo.
- Disparador «webhook»: `POST /automatizaciones/webhook/<token>/` (`djangom.automatizaciones.urls`), token guardado con hash, firma `X-Djangom-Firma` HMAC-SHA256, topes AUTOMATIZACIONES_WEBHOOK_MAX_KB (256) y AUTOMATIZACIONES_WEBHOOK_POR_MINUTO (60), idempotencia por `X-Djangom-Id` o hash del cuerpo, respuestas 202/400/401/404/413/429 sin detalle. La ejecución queda `contaminada` y sus pasos corren con `contexto.contaminar()`. Variables `{{webhook.cuerpo.x}}`.
- Paso «webhook»: POST JSON firmado con el secreto saliente de la regla, 3 intentos, sin seguir redirecciones; solo https (AUTOMATIZACIONES_WEBHOOK_PERMITIR_HTTP para local), lista opcional AUTOMATIZACIONES_WEBHOOK_HOSTS, y rechazo de toda IP no pública (IPv4 e IPv6) conectando a la IP ya revisada. Su respuesta contamina los pasos siguientes.
- Paso «notificar»: modelo `Aviso` y correo opcional a usuarios activos por id o por rol. Acciones `automatizaciones.avisos` y `automatizaciones.marcar_leido` (solo los propios), en el módulo de permisos nuevo «avisos».
- Acción `automatizaciones.rotar_webhook`. Los secretos se muestran una vez en `Hecho.valor.secretos`, nunca en la salida que guardan la bitácora y el outbox.
- `motor.tick()` junta outbox, programados y fechas; lo corren el trabajo periódico y `manage.py automatizaciones procesar`. Migración `0002_fase_b`.
- `croniter>=6` entra al extra `automatizaciones`.

## 0.5.0 (sin etiqueta; sale en 0.6.0)

Fase 1 de la capa de plataforma ([docs/plataforma.md](docs/plataforma.md)): que un agente pueda manejar el CRM entero.

### Nuevo

- **`djangom.acciones`**, app nueva (label `djangom_acciones`, con migraciones): catálogo `@accion`, `ejecutar`, `lote`, `catalogo`, `crear_cuenta_de_servicio`, comando `accion` y `paridad` para las pruebas de cada módulo.
  Depende de `pydantic` (nueva dependencia del paquete).
- **`djangom.contexto`**: la vía (`web`, `mcp`, `rest`, `cli`, `asistente`, `automatizacion`) y el token de la operación en curso.
- **Alcance del agente** (`DJANGOM["ACCIONES_AGENTES"]`): qué pueden ver y mover las vías que no son la pantalla de una persona.
  Sin el ajuste queda abierto, y `verificar_produccion` lo marca como falla.

- **Paridad de acciones** en `actividades`, `adjuntos`, `catalogo`, `compras`, `contactos`, `documentos`, `embudo`, `folios`, `inventario`, `pagos` y `ventas`: cada uno trae `acciones.py` (escrituras y lecturas con los filtros de la UI) y sus vistas que escriben pasan por `acciones.ejecutar`, con la misma UX.
  Convención en [docs/acciones-por-modulo.md](docs/acciones-por-modulo.md).
- `folios` se registra como módulo de permisos (se apaga con `DJANGOM["FOLIOS_PERMISOS"] = False`).

### Cambios

- Con clave de idempotencia, la clave se reserva antes de correr (`Ejecucion` en `en_curso`): una llamada simultánea con la misma clave responde `EnCurso` sin correr la función. `acciones.Repetida` deja la operación en la bitácora sin evento.
- La bitácora de ejecuciones guarda un texto de más de 2000 caracteres (XML, base64) como su huella sha256.
- `actividades` y `folios` lanzan `DatoInvalido` (subclase de ValueError) como regla de negocio.
- **`auditoria.Registro`** gana `via` y `token_id` (migración `0002`), tomados de `djangom.contexto`.

### Arreglos

- `embudo.crear_documento` ya no crea la cotización con solo `embudo.editar`: `ventas.integraciones.cotizacion_de` corre `ventas.crear` por el ejecutor (permiso `ventas.editar`, alcance, formulario y su Ejecucion); sin el permiso sale «negada» y no queda nada.
- `embudo.crear_documento` rechaza una oportunidad que ya tiene documento enlazado: un reintento creaba otra cotización. Para rehacerlo se quita el enlace primero.
- `embudo.enlazar_documento` solo acepta los modelos de `DJANGOM["EMBUDO_DOCUMENTOS_MODELOS"]` (por defecto la venta de `djangom.ventas` si está instalada); antes enlazaba cualquier registro visible.
- `embudo`: el detalle solo pinta «Crear cotización» a quien tiene el permiso de `DJANGOM["EMBUDO_PERMISO_DOCUMENTO"]` (ajuste nuevo; `ventas.editar` por defecto con `djangom.ventas` instalado, vacío sin revisión extra), y `embudo.crear_documento` responde `SinPermiso` («Crear cotización» pide el permiso ventas.editar.) antes de tocar nada.
- `embudo`: botón «Quitar documento» en el detalle (con `embudo.editar`, confirmación y ruta `<pk>/documento/quitar/`, por `embudo.enlazar_documento`): rehacer la cotización ya no exige llamar la acción a mano.
- `embudo`: `EMBUDO_DOCUMENTOS_MODELOS` solo aplica al enlace manual (`enlazar_documento`); lo que crea la función de `EMBUDO_CREAR_DOCUMENTO` se enlaza sin pasar por la lista, porque es código del CRM. Un CRM con su propia función ya no se rompía al crear.
- `pagos`: un cobro, pago a proveedor, aplicación de anticipo o devolución reenviado con el mismo `grupo` ya no emite su evento otra vez; la acción devuelve `Repetida` (los servicios devuelven `servicios.Reenvio`, una lista de filas).

## 0.4.1

Lo que encontró la revisión visual de hatch-crm el 2026-10-27.

### Nuevo

- **`registrar_seccion(..., acciones="ruta/plantilla.html")`** en `djangom.contactos.secciones`: plantilla opcional que se pinta con el mismo contexto de la sección a la derecha de su título y en su renglón (`dm-contactos-titulo`), como «Agregar dirección» en Direcciones.
  Si no pinta nada, el título queda solo. `Seccion.acciones` y `SeccionPintada.acciones` son los campos nuevos.

### Arreglos

- **Pestañas en el teléfono**: al cargar, la barra `.dm-pestanas` se desplaza (solo su `scrollLeft`, sin animación) para dejar a la vista la pestaña actual, centrada si cabe; `data-dm-mas="inicio|fin|ambos"` marca el lado con pestañas fuera y `ui.css` pone un degradado en ese borde.
  Lo hace `navegacion.js`; sin JS la barra se desplaza igual. El HTML de `_pestanas.html` no cambió.
- **Tabla como tarjeta en el teléfono**: todas las tarjetas llevan línea entre renglones; antes solo la primera, porque `tbody tr + tr > * { border-top: 0 }` pesaba más que `tr > * + *`.
- **Historial**: el « · fecha» va junto (`span.dm-auditoria-fecha`, sin partirse) y no queda huérfano al inicio del renglón.
  Una FK al modelo de usuario se guarda con `get_full_name()` y, sin nombre, con el username (`bitacora.texto_de`); los registros viejos conservan el texto que tenían.

## 0.4.0

Lo que pidió hatch-crm el 2026-10-27: que todos los documentos del cliente se puedan descargar.

### Nuevo

- **Botón «Descargar»** en cada archivo del panel de adjuntos (`del_objeto.html`) y en cada requisito entregado del checklist: enlace con `?descargar=1` y `download`, con `aria-label="Descargar <nombre>"`.
  El nombre sigue abriendo PDF e imágenes en el navegador.
- **«Descargar todos (.zip)»** en la cabecera del panel cuando hay dos o más documentos vigentes.
  Vista `descargar_zip`, ruta `de/<ct>/<oid>/zip/` (name `djangom_adjuntos:zip`): mismo permiso de `ver` y mismo alcance por fila que la página del objeto (lo ajeno, 404).
  Lleva solo la versión actual de cada documento, sin archivados; los nombres van saneados y los repetidos con « (2)», « (3)» antes de la extensión.
  Se arma en un temporal (en memoria hasta 8 MB, luego en disco) leyendo cada archivo por el storage, así sirve igual con S3.
- **Ajuste `ADJUNTOS_ZIP_MAX_MB`** (200): si la suma de tamaños lo pasa, o falta un archivo en el storage, no se arma nada y vuelve al panel (o a su `next`) con un aviso de error.

## 0.3.0

Lo que pidió la ficha de cliente de hatch-crm (Datos / Pendientes / Documentos / Transcripciones): pestañas del lado del servidor.

### Nuevo

- **`djangom.ui.pestanas`**: `elegir(request, [(clave, título)], parametro="pestana")` da la clave actual y las `Pestana(clave, titulo, url, actual)`.
  La actual es la pedida en `?pestana=` si existe; si no, la primera.
  Cada URL conserva el resto del query string (periodo, filtros) y quita `pagina` y `page`.
- **`djangom/ui/_pestanas.html`** y la clase `dm-pestanas` en `ui.css`: enlaces (no `role="tablist"`), la actual con `aria-current="page"` y subrayado de acento, 44 px de alto, y en pantalla angosta se desplazan dentro del nav sin mover la página.
- **`condicion(request, contacto)`** en `registrar_seccion` de contactos: decide si la pestaña aparece para ese contacto, además de `permiso`.

### Cambia el comportamiento

- **El detalle de contacto va en pestañas.** La cabecera (nombre comercial, chips) queda arriba y el índice de anclas se fue.
  Pestañas: `datos` (datos, fiscales, direcciones, personas, el bloque `secciones_extra` y los diálogos), una por sección registrada (clave de la sección), `actividades`, `documentos` e `historial`, según lo instalado.
  Solo se calcula y pinta la activa: el `contexto` de una sección no corre si no está abierta, y el historial y los adjuntos tampoco.
- **Una sección cuya plantilla no pinta nada ya aparece** (como pestaña vacía). Lo que decida si aplica a un contacto va en `condicion`.
  `djangom.compras` («Compras», solo proveedores o con órdenes o facturas) y `djangom.pagos` («Cuenta», clientes, proveedores o con pagos) ya la usan.
- **`pintar_secciones` de contactos se quitó**: ahora son `secciones.visibles(request, contacto)` (sin pintar) y `secciones.pintar(seccion, request, contacto)`.
  `registrar_seccion` rechaza las claves `datos`, `actividades`, `documentos` e `historial`.
- **Las acciones del detalle vuelven a su pestaña**: direcciones, personas, archivar y reactivar a `?pestana=datos` (con su ancla); los adjuntos ya volvían a su `next`, que es la ruta completa con `?pestana=documentos`.

### Compatibilidad

- Un proyecto que extienda `djangom/contactos/detalle.html` y llene `secciones_extra` lo ve solo en la pestaña «Datos».
  Si su bloque necesitaba `registros`, `secciones`, `con_adjuntos` o `con_actividades`, ya no llegan: el contexto trae `pestana`, `pestanas` y, en una sección, `seccion`.
- Una sección registrada con plantilla que se ocultaba sola necesita `condicion`.
- Enlaces guardados a `#seccion-<clave>`, `#historial` o `#dm-adjuntos` ahora deben llevar `?pestana=<clave>`.

## 0.2.1

Lo que dejó la prueba de punta a punta de hatch-crm en Safari (WebKit).

### Corrige

- **Selects de `.dm-campo` y `.dm-filtros` en Safari.** WebKit pintaba el select nativo a ~26 px e ignoraba `min-height` y `padding`: en los filtros quedaba más bajo que el botón de al lado.
  Ahora llevan `appearance: none` y la flecha con gradientes en `currentColor`, que sigue el tema.
  Los `select[multiple]` quedan como estaban.
- **Título del listado de contactos con `CONTACTOS_NOMBRE`.** Decía «Contactos» a mano aunque el menú dijera otra cosa («Clientes» en hatch-crm). El contexto trae `nombre_listado`.

## 0.2.0

`djangom.permisos` con lo que cimejal tuvo que rodear al usarlo en producción (`crm/permisos.py`).

### Cambia el comportamiento

- **Dos grupos de rol: manda el más restrictivo.** `rol_de` ya no toma el primero registrado: combina los roles (`combinar`) con el nivel más bajo en cada módulo, `todo` solo si todos lo tienen, clave `"a+b"` y nombre `"A + B"`.
  Los permisos de módulo de esos grupos de rol no se suman; los sueltos y los de grupos que no son de rol sí.
  Un alcance por fila que dependa del rol debe recorrer `rol.partes` y aplicar la regla de cada una.
  Origen: una ejecutiva de AFAMJAL a la que se le sumó otro grupo veía las empresas de CIMEJAL.
- **`puede` y `nivel_de` ya no pasan por `has_perm`.** Leen rol y permisos de módulo en una consulta por objeto usuario (antes, tres) y no consultan los backends de autenticación: leen `auth.Group` y `auth.Permission` como `ModelBackend`.
  Con dos grupos de rol, `user.has_perm` de Django sigue sumando; `puede` no.
- **`sincronizar` junta todos los grupos de `antes`.** El primero se renombra si el grupo del rol no existe; los demás pasan sus usuarios y sus permisos ajenos a los módulos al grupo del rol y se borran.
  El resumen trae `grupos_unidos`.
  `Registro.validar` rechaza un `antes` que sea el nombre de un rol vigente o que reclamen dos roles.

### Nuevo

- `rol_de_cuenta(usuario)`: el rol de cualquier cuenta por sus grupos, activa o no; sin consultas con `prefetch_related("groups")`.
- `rol_de_grupos(nombres)`, `combinar(roles)`, `SEPARADOR_ROLES` y `Rol.partes` / `Rol.combina`.
- `requiere(permiso, nivel=None, *, editar=None, mensaje=None)` y `RequierePermiso.permiso_editar`: todo lo que no sea GET o HEAD pide `editar`.
- `registrar_modulo(..., mensaje_sin_permiso=, plantilla_sin_permiso=)`: el 403 del módulo, el mismo texto para la página, fetch y htmx.
  `sin_permiso(request, mensaje=None, modulo=None)` pasa `modulo` al contexto de la plantilla.

## 0.1.0

Primera etiqueta: capa 0 (núcleo transversal) y módulos de dominio ERP en incubación.
