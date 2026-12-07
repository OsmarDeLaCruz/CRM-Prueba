"""Instagram con Instagram Login sobre `djangom.bandeja` y `djangom.meta`: DM y comentarios. Estado: en incubación; sin
proyecto de origen. Sin interfaz: el CRM pone la suya y maneja todo por acciones `canal_instagram.*` y `bandeja.*`.

    INSTALLED_APPS = [..., "djangom.bandeja", "djangom.meta", "djangom.canal_instagram"]
    DJANGOM = {
        "ADJUNTOS_MODELOS": ["djangom_bandeja.mensaje"],
        "ADJUNTOS_EXTENSIONES": [..., "mp4", "m4a", "mov", "wav"],   # lo que manda la gente por DM
        "CANAL_INSTAGRAM_APP_ID": "...",                             # panel > Instagram > Business login settings
        "CANAL_INSTAGRAM_APP_SECRET": env("INSTAGRAM_APP_SECRET"),
        "META_SECRETOS_WEBHOOK": [env("INSTAGRAM_APP_SECRET")],      # si firma con ese y no con META_APP_SECRET
    }  # más lo de djangom.meta

Una bandeja de este canal lleva en `config` `ig_id` y `username`, y en `credencial` la clave de una `CuentaMeta` con vía de
renovación «instagram». Dos caminos: `canal_instagram.url_autorizacion` + `.completar_login` (OAuth; el CRM pone la página
de `redirect_uri`), o un token largo del panel de Meta con `meta.crear_cuenta` (`renovacion="instagram"` y su `expira_en`)
+ `canal_instagram.conectar`. El webhook es el único de `djangom.meta`, enrutado por `object=instagram`. Al reponer un token
con `meta.reemplazar_token`, dale su `expira_en`: sin fecha, `meta` no lo renueva.

Ajustes: CANAL_INSTAGRAM_ESPERA_AMBIGUA (120 s), CANAL_INSTAGRAM_MEDIO_MAX_MB (25), CANAL_INSTAGRAM_CAMPOS (los de
`login.CAMPOS`), CANAL_INSTAGRAM_PERFILES (True: trae el nombre de quien escribe por DM), CANAL_INSTAGRAM_MEDIOS_URL.

Comprobado en developers.facebook.com/documentation/instagram-platform el 2026-11-04:
- `instagram-api-with-instagram-login/business-login`, `reference/access_token`, `reference/refresh_access_token`: código en
  api.instagram.com/oauth/access_token (1 h), `ig_exchange_token` a 60 días, `ig_refresh_token` si tiene 24 h y no venció;
  vencido, no se recupera. App ID y secreto de Instagram son aparte de los de la app.
- `instagram-api-with-instagram-login/get-started`: `user_id` de `/me` es el `id` que llega en los webhooks; `id` es otro.
- `.../messaging-api`: `recipient.id` (IGSID), `reply_to.mid`, texto de hasta 1000 bytes, imagen png/jpeg 8 MB, audio y video
  25 MB, PDF 25 MB, ventana de 24 h, no se puede escribir primero. La respuesta trae `recipient_id` y `message_id`.
- `webhooks/examples`: forma de `messaging` y de `changes`, `is_echo`, `is_self`, `is_deleted`, `is_unsupported`, `reply_to`,
  tipos de adjunto, `read`, `reaction`, `postback`, `message_edit`; `timestamp` en milisegundos.
- `webhooks/fields`: `message_echoes` es un campo aparte en Instagram Login. `webhooks/setup`: `/subscribed_apps` por cuenta.
- `private-replies`: `recipient.comment_id`, un solo mensaje, 7 días (en Live, solo durante la transmisión), seguimiento solo
  si la persona contesta y en 24 h.
- `.../messaging-api/user-profile`: el perfil exige que la persona haya escrito; quien solo comentó da error.

Lo que la API no deja:
- Las páginas leídas no documentan llave de idempotencia ni `metadata` que vuelva en el eco: `clave_envio` no viaja. Tras una
  falla ambigua se espera al eco, que se empata por persona y contenido con lo que ya se intentó mandar; si no llega en la
  espera, se reintenta y un duplicado es posible en un DM. En una respuesta privada no: Meta admite una sola.
- Medios salientes: Instagram Login los manda por URL pública. `features/attachment-upload` (subir y mandar por id) pide
  Página y token de Página, que este camino no tiene. Por eso CANAL_INSTAGRAM_MEDIOS_URL: el CRM declara que el storage de
  `adjuntos` da URL https absoluta que Meta puede bajar, como S3 firmado. `True` firma por 900 s; un entero, esos segundos.
  Quince minutos porque Meta baja al momento, cada intento pide otra URL y el archivo suele traer datos personales; llega por
  `expire` al storage que lo acepte (S3 y Azure de django-storages), y los demás usan su vigencia, como GS_EXPIRATION. Sin el
  ajuste, o si el storage no da esa URL, el mensaje queda fallido con su motivo y no se llama a Meta. No hay vista pública propia.
  El ajuste espera un storage con URL firmada: con uno público, el archivo del cliente queda en una URL permanente, y eso es
  responsabilidad del CRM.
- Medios entrantes: el webhook trae una URL de CDN que caduca, sin id para pedir otra: se baja al recibir, y si caducó queda
  el mensaje con su adjunto fallido y el motivo.
- Texto más medio no cabe en un mensaje (sin `caption`): se rechaza con motivo, como el audio con texto en WhatsApp.
- Acuses: solo `read` (`messaging_seen`). No hay acuse de entrega.

La respuesta privada a un comentario es de personas: `canal_instagram.responder_en_privado` es `solo_personas`, y por el mismo
motivo (`Canal.solo_personas`) ni el bot contesta un comentario ni un agente lo hace por `bandeja.responder` o `bandeja.reintentar`.

Menciones. `webhooks/examples` y `webhooks/fields`: con Instagram Login, la mención en un comentario llega en `comments`, sin
campo propio; se marca `mencion` si el texto trae el @usuario de la cuenta. La mención en una historia llega como DM con
adjunto `story_mention`, y se baja porque desaparece. Una mención en un pie de foto no tiene forma documentada para este
login: lo que llega sin autor se ignora con aviso, y `/<IG_ID>/tags` queda fuera por no ser webhook.

Fuera: publicar, insights, Messenger, Unified Login, ventana de Human Agent (exige App Review) y los 7 días tras un anuncio
Click-to-Direct (Meta dice «puede durar»). Por eso esos mensajes se rechazan aquí a las 24 h.
"""
