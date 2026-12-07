"""PWA instalable que sigue capturando sin señal y sube lo pendiente después, sin duplicar ni perder nada.

Estado: nuevo, en incubación (sin proyecto de origen todavía; el primer consumidor captura en campo con fotos y firmas).

Montaje en un CRM:

    INSTALLED_APPS += ["djangom.sinconexion"]          # trae el modelo Envio: `migrate`
    urlpatterns += [path("sinconexion/", include("djangom.sinconexion.urls"))]

    {# en la plantilla base, dentro de {% block cabeza %}, después de los scripts de djangom/ui #}
    {% load djangom_sinconexion %}{% sinconexion_cabecera %}

    {# un formulario que debe sobrevivir sin señal (responde con djangom.web.responder, JSON a fetch) #}
    <form method="post" action="…" data-dm-sinconexion="Servicio" data-dm-form="quedar" data-dm-sinconexion-fotos="1600">

    from djangom.sinconexion import idempotente, clave_de

    @idempotente
    def alta(request):                                 # o class Alta(Idempotente, View)
        ...
        ejecutar("servicio.crear", request.user, datos, clave_idempotencia=clave_de(request))

`{% sinconexion_cabecera %}` pone el manifiesto, la meta de iOS, el CSS y los scripts (registro del service worker,
indicador fijo de estado y cola). `{% sinconexion_descargar %}` es el botón de «descargar mi día»; la página
`djangom_sinconexion:pendientes` lista la cola con reintentar, corregir y descartar. Al cerrar sesión con un
`form[data-dm-salir]` se borran la cola y las páginas guardadas de la persona; si tiene pendientes, se pregunta antes.

Teléfono compartido: cada copia del día (página o estático) lleva el pk de quien la descargó y el service worker solo
se la sirve a esa persona; al cargar una página con otro `data-usuario`, se borra lo descargado por la anterior. Una
página sin sesión (`data-usuario` vacío) deja al service worker sin usuario: no sirve ninguna copia del día ni sube
nada, y las copias esperan a su dueño (si entra otra persona, se borran). La subida en segundo plano (Background Sync)
sube solo los pendientes del último usuario que abrió una ventana, y sin ese dato no sube nada; un pendiente «de otra
persona» se salta sin detener a los demás, y la página nunca cuenta, lista ni abre para corregir lo de otra persona.

Cómo viaja un formulario `data-dm-sinconexion`: el JS lo manda siempre por fetch con `X-DM-Clave` (UUID) y
`X-DM-Usuario`. Sin red, o si la red falla, el FormData completo (archivos como Blob, fotos ya reducidas) queda en
IndexedDB y sube en orden y uno a la vez al volver la señal (`online`), al abrir la app, al volver a la pestaña y,
donde existe, con Background Sync. Un 4xx de validación lo deja «por corregir» con sus errores por campo; sin sesión o
con el CSRF vencido espera a que su autor entre; un 5xx se reintenta con espera creciente (5 s, 10 s… hasta 15 min).
Nada se borra de la cola sin subirse, salvo que la persona lo descarte y lo confirme, o salga y confirme que se
borren los suyos (al salir se espera a que termine la subida en curso). El formulario reusa su clave solo para
reenviar los mismos datos; con otros datos estrena una (y, si corregía un pendiente, ese sale de la cola).

Validación en el cliente: el manejador de sinconexion corta el `submit` en `window` (captura), así que un listener de
`submit` en el form no corre. Antes de armar el envío se despacha sobre el form `djangom:validar` (CustomEvent
cancelable, sin burbujeo, `detail.submitter`): un widget que valida en el cliente escucha `djangom:validar` en su form
y llama `preventDefault()`; entonces no se envía ni se encola y el formulario se queda como está (firmas/firma.js).

`@idempotente` (o el mixin `Idempotente`): la misma clave con el mismo usuario devuelve la respuesta guardada sin
volver a correr la vista; con otros datos (huella de la ruta, el query string, los campos y archivos sin el token
CSRF, o el cuerpo si es JSON) o de otra persona, 409.
La fila se reserva en su propia transacción con la clave única antes de correr la vista, y la vista corre en la misma
transacción que la marca de «hecho»: dos envíos simultáneos corren la vista una vez (el segundo recibe 503 con
Retry-After y repite). La marca solo toca la reserva propia: si la vista tardó más que SINCONEXION_RESERVA_MINUTOS y
otro proceso ya la retomó, lo de esta corrida se revierte y responde 503 (el reintento recibe la respuesta del otro).
Un 3xx de la vista se le responde a la cola como 200 JSON `{"ok": true, "redirigir": url}` (fetch seguiría la
redirección y perdería la marca) y el formulario abierto navega a esa URL. Solo se guardan respuestas 2xx (los 3xx ya
convertidos); un 4xx o 5xx, aunque la vista no lance excepción, revierte lo que la vista escribió y suelta la clave
para el reintento. Sin la cabecera o sin sesión, la vista corre como siempre.

El éxito lo confirma solo `@idempotente`, con `X-DM-Envio: hecho` (o `repetido` al devolver la respuesta guardada): el
cliente borra un pendiente únicamente con esa marca. Un 2xx sin ella (un portal cautivo que responde 200 en HTML, una
redirección a un login que no es LOGIN_URL, una vista que vuelve a pintar el formulario) se reintenta y queda en
Pendientes como «el servidor no confirmó». Por eso **toda vista que reciba un `form[data-dm-sinconexion]` lleva
`@idempotente` (o el mixin)** y responde JSON con `djangom.web.responder` (o redirige). `purgar(dias=90)` o
`manage.py sinconexion_purgar [--dias N]` borra los envíos viejos: ponlo en DJANGOM["TAREAS_PERIODICAS"], por ejemplo
`{"nombre": "sinconexion-purgar", "comando": "sinconexion_purgar", "cuando": "*-*-* 04:00:00"}`. Los días nunca deben
ser menos de lo que un pendiente puede tardar en subir: purgada su fila, el reintento se volvería a ejecutar.

Ajustes (`DJANGOM`):
- SINCONEXION_NOMBRE ("CRM"), SINCONEXION_NOMBRE_CORTO (el nombre), SINCONEXION_COLOR_TEMA ("#374151"),
  SINCONEXION_COLOR_FONDO ("#ffffff"), SINCONEXION_IDIOMA ("es"): el manifiesto.
- SINCONEXION_ICONOS: lista de {"src", "sizes", "type", "purpose"} (estático o ruta); por defecto, íconos neutros.
  SINCONEXION_ICONO_IOS: el apple-touch-icon (180 px).
- SINCONEXION_START_URL ("/") y SINCONEXION_ALCANCE ("/"): el inicio de la app y el alcance del service worker (va
  con `Service-Worker-Allowed`).
- SINCONEXION_PAGINAS: función (o su ruta con puntos) `paginas(usuario) -> [urls]` de «descargar mi día»; la página
  de pendientes se suma sola. Solo rutas del propio sitio.
- SINCONEXION_ESTATICOS (("djangom/",)): prefijos de los estáticos del cascarón, tomados del manifiesto de
  ManifestStaticFilesStorage o de los finders. SINCONEXION_CASCARON_EXTRA: URLs de más. Los estáticos propios del CRM
  no hace falta listarlos: «descargar mi día» guarda los `<script src>`, `<link rel=stylesheet>` e `<img>` del mismo
  origen que referencia cada página descargada (caché `dm-sc-estaticos-*`, que se borra al salir).
- SINCONEXION_VERSION: versión del cascarón; por defecto una huella del paquete y de los estáticos, así que un
  despliegue con estáticos nuevos estrena caché y borra la vieja al activarse.
- SINCONEXION_PUSH (False): True importa el sw.js de Web Push de djangom.bandeja dentro de este service worker
  (`importScripts`), o la URL de un script propio. Solo hay un service worker por alcance: no registres el de push
  aparte en el mismo alcance, porque uno reemplaza al otro. Tiene que ser del propio sitio, igual que STATIC_URL (de
  ahí sale cola.js): una URL de otro origen la rechaza el system check (E001, E002) y el service worker no la importa.
- SINCONEXION_COLA_MAX (200 envíos) y SINCONEXION_COLA_MB (300 MB): tamaño máximo de la cola por teléfono; además se
  respeta la cuota del navegador (`navigator.storage.estimate`). Lleno, el formulario avisa y no se pierde lo escrito.
- SINCONEXION_RESERVA_MINUTOS (10): una reserva `en_curso` más vieja es de un proceso que murió y se retoma.
- SINCONEXION_RESPUESTA_MAX (64 KB): el cuerpo guardado para repetirlo; más grande, se repite solo el código. Se
  guarda en claro en la base del CRM, y solo si es JSON (lo único que el cliente lee: lo pasa a `dm:guardado`).

Límites en iPhone (Safari e instalada):
- No hay subida en segundo plano (sin Background Sync): lo pendiente sube al abrir la app o al volver la señal con
  la app abierta.
- Safari puede borrar el almacenamiento (cola incluida) si la app no está instalada en la pantalla de inicio o no se
  abre en semanas; `navigator.storage.persist()` se pide, pero iOS decide. Instalarla y abrirla seguido.
- La instalación es manual: Compartir > Agregar a inicio (no hay aviso de instalar).

Lo que no protege: los pendientes, con sus fotos y archivos, y las copias del día quedan sin cifrar en IndexedDB y
Cache Storage del navegador. Cifrarlos con una llave que vive en el mismo navegador no protege a un teléfono
comprometido o desbloqueado (quien lee el almacenamiento lee la llave), y una llave del servidor no sirve sin señal.
Lo que sí hay: se borran al salir y al entrar otra persona, y el bloqueo del teléfono y su cifrado de disco son la
barrera. Si una captura no puede quedar en el teléfono ni un rato, ese formulario no lleva `data-dm-sinconexion`.

Lo que no hace: no sincroniza ediciones concurrentes ni resuelve conflictos; cada captura es de su autor y se manda
tal cual. No guarda en caché lo que no sea GET del mismo origen ni respuestas con `Cache-Control: no-store`; las
páginas guardadas son las del día declarado (visitar otras no las guarda).
"""

__all__ = ["Idempotente", "clave_de", "idempotente", "purgar"]


def __getattr__(nombre):
    # Perezoso: importar el paquete no debe cargar modelos antes de que Django arranque.
    if nombre in __all__:
        from . import idempotencia

        return getattr(idempotencia, nombre)
    raise AttributeError(nombre)
