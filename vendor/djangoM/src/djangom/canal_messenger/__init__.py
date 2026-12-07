"""Messenger sobre `djangom.bandeja` y `djangom.meta`. Estado: en incubación; sin proyecto de origen.

    INSTALLED_APPS = [..., "djangom.bandeja", "djangom.meta", "djangom.canal_messenger"]
    DJANGOM = {"ADJUNTOS_MODELOS": ["djangom_bandeja.mensaje"], "META_APP_ID": "...", ...}  # más lo de djangom.meta

Una bandeja de este canal lleva en `config` `page_id` y, si la app tiene el permiso de Meta, `agente_humano`; en `credencial`,
la clave de una `CuentaMeta` con el token de Página. `canal_messenger.conectar` valida y escribe eso, y
`canal_messenger.suscribir` suscribe la Página a los campos del webhook.

Ajustes: CANAL_MESSENGER_ESPERA_AMBIGUA (120 s), CANAL_MESSENGER_MEDIO_MAX_MB (25), CANAL_MESSENGER_PLANTILLAS_HORAS (6).

Comprobado el 2026-11-04 en developers.facebook.com/documentation/business-messaging/messenger-platform:
- `send-messages`: `POST /<PAGE_ID>/messages`; `messaging_type`; ventana de 24 h, hasta 7 días tras un anuncio; la etiqueta
  Human Agent es para que una persona responda a mano en un plazo de 7 días; `reply_to.mid`; errores 10, 100, 190, 551, 613
  y 1545041. Las etiquetas de eventos, cuenta y compra dan error 100 desde el 27 de abril de 2026.
- `changelog`: el permiso «Human Agent» se pide en el panel de la app, por eso la bandeja lo declara.
- `send-messages/saving-assets`: `filedata` en un formulario, con `is_reusable`; hasta 25 MB, y 8 MB las imágenes por URL.
- `webhooks` y `webhooks/webhook-events/{messages,message-echoes,message-deliveries,message-reads,standby,
  messaging_handovers}`: forma de cada evento. `timestamp` y `watermark` en milisegundos; `delivery.mids` puede faltar y
  `watermark` no; `metadata` y `app_id` vuelven en el eco; el sticker trae `sticker_id` y `url`; `admin_text` llega sin `mid`.
- `conversation-routing`: `standby` significa que el hilo es de otra app y no se responde; `thread_owner`; el error 10 con
  subcódigo 2018300 es enviar a un hilo de Meta Business AI.
- `send-messages/utility-messages`: `message.template` con `page_utility_messaging`, y la lista en `GET
  /<PAGE_ID>/message_templates`. Su ejemplo de la lista trae `body` plano, sin `components` ni `status`: se aceptan las dos
  formas, y una plantilla sin `status` cuenta como aprobada porque esa página las llama «already approved».

Sin comprobar, porque `reference/send-api` sale sin contenido para un cliente sin JavaScript: el literal `HUMAN_AGENT` con
`messaging_type=MESSAGE_TAG`, `metadata` dentro de `message` y el tope de 2000 caracteres. Vienen de la investigación en
`docs/investigacion-plataforma-2026-10/01-meta.md` y de versiones anteriores de esa referencia; hay que probarlos contra
Meta. El curl de las plantillas no manda `messaging_type`, aunque otra lista de la misma página pida `UTILITY`: sigue al curl.

Tampoco está documentado un modo de pedir de nuevo un medio entrante: su enlace llega solo en el webhook, por eso se baja al
recibir, sin el token, y si caduca queda como descarga fallida. Las páginas no publican llave de idempotencia: `clave_envio`
viaja en `metadata`, y el eco liga el `mid` a un mensaje cuyo proceso murió sin ver la respuesta.

HUMAN_AGENT es una acción aparte, porque una persona debe pedirlo: `bandeja.responder` nunca etiqueta, y una vía de agente
recibe rechazo aunque la cuenta sea de una persona. Lo que otra app escribe o recibe mientras tiene el hilo se guarda sin
avisar al bot, a las reglas ni a nadie: no se pelea. Fuera: publicar en la Página, comentarios, tomar o pedir el hilo,
reacciones, ediciones y el perfil de la persona, que llega solo como PSID.
"""
