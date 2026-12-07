"""WhatsApp Cloud API sobre `djangom.bandeja` y `djangom.meta`. Estado: en incubación; sin proyecto de origen.

    INSTALLED_APPS = [..., "djangom.bandeja", "djangom.meta", "djangom.canal_whatsapp"]
    DJANGOM = {"ADJUNTOS_MODELOS": ["djangom_bandeja.mensaje"], ...}  # más lo de djangom.meta

Una bandeja de este canal lleva en `config` `phone_number_id` y `waba_id`, y en `credencial` la clave de una `CuentaMeta`;
`canal_whatsapp.conectar` valida y escribe los tres. La cuenta de la app se suscribe en el panel de Meta a `messages`,
`message_template_status_update`, `message_template_quality_update` y `template_category_update`.

Ajustes: CANAL_WHATSAPP_ESPERA_AMBIGUA (120 s), CANAL_WHATSAPP_MEDIO_MAX_MB (100), CANAL_WHATSAPP_PLANTILLAS_HORAS (6).

Comprobado en developers.facebook.com/documentation/business-messaging/whatsapp el 2026-11-04:
- `business-scoped-user-ids`: `user_id` (BSUID) llega siempre en mensajes y `wa_id`/`from` pueden faltar; `from_user_id`
  y `recipient_user_id`; se envía con `recipient`; `to` gana si van los dos; la plantilla de autenticación exige teléfono;
  el BSUID cambia si la persona cambia de número.
- `webhooks/reference/messages/{text,image,status,system,errors}`: forma de los payloads, `played`,
  `biz_opaque_callback_data`, `user_changed_number` y `user_changed_user_id`.
- `webhooks/reference/{message_template_status_update,message_template_quality_update,template_category_update}`: el idioma
  llega como «en-US», mientras que la lista y el envío usan «en_US».
- `business-phone-numbers/media`: subir con `POST /<número>/media`, `GET /<medio>` da un enlace de 5 minutos, 404 significa
  pedir otro, y los ids de un webhook duran 7 días. Límites: imagen 5 MB, audio y video 16 MB, documento 100 MB.
- `messages/send-messages` y `support/error-codes`: 131047 fuera de ventana, 132000 y 132001 de plantilla.

Las páginas leídas no documentan llave de idempotencia para enviar. `clave_envio` viaja en `biz_opaque_callback_data` y el
acuse la devuelve: si el proceso murió sin ver la respuesta, el acuse liga el wamid al mensaje, que deja de estar en cola
y ya no se reenvía. Tras una falla ambigua, el reintento espera lo bastante para que ese acuse llegue primero.

Fuera, por no ser trivial: coexistencia y ecos (`smb_message_echoes`, `history`). Exigen la app como Tech Provider con
Embedded Signup, y un eco es un saliente que nace en el teléfono, sin camino en `bandeja.entrada`. Sus campos se ignoran.
"""
