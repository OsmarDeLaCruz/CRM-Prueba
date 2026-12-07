# 02 - Telegram, correo, otros canales y modelo de datos multi-canal para `djangom.bandeja`

Fecha de consulta de todas las fuentes: 2026-10-29.
Precios en USD sin IVA salvo que se diga.
Leyenda: **[oficial]** documentacion del proveedor; **[tercero]** blog, foro, reseña; **[estimacion]** juicio propio, sin fuente.
No se cubre WhatsApp, Instagram ni Messenger (otro agente).
Del correo ya investigado en cimejal ([03-whatsapp-correo.md](file:///Users/v01/Chamba/cimejal/docs/investigacion-telefonia-embudo-2026-10/03-whatsapp-correo.md)) solo se reutiliza lo vigente; aqui se agrega lo que faltaba (bandeja de entrada completa, Gmail/Graph, hilos).

---

## 1. Telegram

**Posible: si.** Es el canal mas barato y facil de construir; el riesgo es de adopcion, no tecnico.

### 1.1 Bot API

- Version vigente: Bot API 10.3, publicada 2026-08-24 [oficial] (https://core.telegram.org/bots/api).
- Dos modos mutuamente excluyentes: `getUpdates` (long polling) y webhook HTTPS. Con webhook puesto, `getUpdates` no funciona. Las actualizaciones no entregadas se guardan maximo 24 h [oficial, misma URL].
- Webhook: puertos 443, 80, 88 y 8443 [oficial] (https://core.telegram.org/bots/faq). `secret_token` (1-256 caracteres) llega en la cabecera `X-Telegram-Bot-Api-Secret-Token`: es la verificacion de origen (no hay firma HMAC del cuerpo). `max_connections` 1-100, por defecto 40 [oficial, API].
- Tipos de mensaje: texto, foto, documento, audio, video, nota de voz, video-nota, sticker, animacion, contacto, ubicacion, venue, encuesta, dado, factura, mensajes de servicio (alta/baja de miembros, eventos de foro) [oficial, API].
- Archivos: descarga por `getFile` hasta **20 MB**; subida hasta **50 MB** (la FAQ dice que puede cambiar) [oficial, FAQ]. Mayores solo con servidor Bot API local (no verificado aqui).
- Limites de tasa [oficial, FAQ]: ~1 mensaje/s por chat; 20 mensajes/min en un grupo; ~30 mensajes/s en envio masivo; responde 429 al excederse. "Broadcast pagado" hasta 1,000/s exige 100,000 Stars y 100,000 usuarios activos: irrelevante para PyMEs.
- Grupos: modo privacidad activo por defecto (el bot solo ve comandos, respuestas a el y menciones); desactivarlo exige volver a agregar el bot. Supergrupos con temas (`is_forum`, `message_thread_id`) [oficial] (https://core.telegram.org/bots/features).
- Un bot no puede iniciar chat con alguien que no le escribio primero (comportamiento conocido de la plataforma; la pagina de features no lo declara de forma explicita, **no verificado literalmente**). Implicacion: no hay "plantilla fuera de ventana" como en WhatsApp; la ventana es "el usuario inicio el chat y no lo bloqueo".

### 1.2 Costo

- **Gratis** por defecto: enviar a usuarios no cuesta, sujeto a los limites de tasa [oficial, FAQ].
- Unico cargo: broadcast pagado (0.1 Stars por mensaje sobre 30/s). No aplica.

### 1.3 Telegram Business (cuenta personal/de negocio conectada a un bot)

- El dueño de una cuenta conecta un bot en Ajustes > Telegram Business > Chatbots; el bot debe tener "Business mode" activo en BotFather [tercero, guias de SendPulse y otros] (https://sendpulse.com/en/knowledge-base/chatbot/telegram/telegram-business).
- Un solo bot por cuenta; se puede limitar a que chats accede o pausar por chat [oficial] (https://core.telegram.org/api/bots/connected-business-bots).
- El bot recibe `business_connection`, `business_message`, `edited_business_message`, `deleted_business_messages`; responde con `business_connection_id` y las ordenes salen **a nombre del usuario** [oficial, API]. Permisos en `rights` (p. ej. `can_reply`).
- Solo puede responder en chats activos en las ultimas 24 h [tercero, mismo SendPulse].
- Premium: **fuentes en conflicto**. Guias antiguas dicen que la cuenta necesita Telegram Premium; una pagina reciente de SendPulse dice que desde 2026-05-08 ya no se exige [tercero]. No confirmado en Telegram. Verificar con una cuenta real antes de prometerlo.
- Veredicto: util para "la ejecutiva atiende desde su Telegram y el CRM registra y responde" (equivalente a coexistencia de WhatsApp). Es un modo opcional del mismo modulo, no un canal aparte.

### 1.4 Uso real en PyMEs mexicanas

- **Sin dato actual.** El unico dato mexicano encontrado es de 2021: Telegram tenia cerca de una decima parte de las cuentas de WhatsApp entre internautas mexicanos (estudio AIMX citado por Xataka) [tercero] (https://www.xataka.com.mx/aplicaciones/mexicanos-apps-telegram-tiene-decimo-usuarios-whatsapp-tiktok-se-acerca-a-twitter-snapchat-no-muere).
- Statista (via tercero) da a WhatsApp 93 % de uso activo en Mexico, sin año [tercero] (https://americaretail-malls.com/paises/mexico/redes-sociales-mas-influyentes-en-mexico/).
- Lectura: para clientes finales de salones, aseguradoras o distribuidoras, Telegram es marginal. Su valor real es **interno**: alertas a equipo, bot de notificaciones, canal con proveedores tecnicos. Cliente que lo pida expresamente: se activa; no es default.

### 1.5 Librerias Python

| Libreria | Estrellas | Licencia | Ultimo push | Nota |
|---|---|---|---|---|
| python-telegram-bot | 29,533 | GPL-3.0 | 2026-10-19 | GPL: contamina si se distribuye el CRM; riesgo de licencia para producto a medida entregado |
| aiogram | 5,911 | MIT | 2026-10-28 | Async, MIT |

Fuente: API de GitHub, consultada 2026-10-29.
Recomendacion: **no usar ninguna como framework**. El modulo solo necesita 4 llamadas HTTP (`setWebhook`, `sendMessage`, `sendDocument/Photo`, `getFile`) y parsear JSON; con `httpx` son ~150 lineas y cero dependencia GPL. Si se quiere libreria, aiogram (MIT), usando solo sus tipos.

### 1.6 Alternativas (Telegram)

| Opcion | Pros | Contras |
|---|---|---|
| Bot API directo con httpx (recomendada) | Sin dependencias, sin GPL, control de idempotencia | Escribir 4 llamadas |
| aiogram solo para tipos/parseo | MIT, modelos tipados | Dependencia grande para poco uso |
| Business Bot sobre cuenta personal | Responder desde la cuenta real | Premium incierto; 24 h; un bot por cuenta |

Costo unico: US$0. Mensual: US$0. Horas: ver seccion 7.
Riesgos: adopcion minima en clientes finales; cambios de API (Bot API versiona cada 1-2 meses); `secret_token` es el unico control de origen (validar siempre).

---

## 2. Correo como canal de bandeja

**Posible: si, con condiciones.** Es el canal mas complejo de los no-Meta (hilos, HTML, rebotes, OAuth) y el mas pedido por aseguradoras y B2B.

### 2.1 Entrada

| Variante | Como recibe | Costo | Pros | Contras |
|---|---|---|---|---|
| **A. Inbound parse de proveedor** (Resend, Postmark, Mailgun, SES) | MX/subdominio dedicado -> webhook con JSON y adjuntos | Resend US$0-20; Postmark Pro US$16.50; Mailgun desde US$15; SES centavos | Sin credenciales del buzon del cliente; sin OAuth; robusto | Solo ve lo que llega a la direccion dedicada (`atencion@avisos.cliente.mx`), no el buzon real |
| **B. IMAP polling/IDLE** al buzon del cliente | Conexion persistente o sondeo cada N min | US$0 | Ve el buzon real, incluido lo no originado por el CRM | Gmail y M365 ya exigen OAuth (abajo); worker largo con reconexion; guarda credencial |
| **C. Gmail API + push (Pub/Sub)** | `users.watch` -> Pub/Sub -> webhook -> `history.list` | Pub/Sub tiene precio propio (sin dato) | Tiempo casi real, API completa | Alcances restringidos -> verificacion + CASA; watch caduca cada 7 d (renovar diario) |
| **D. Microsoft Graph con suscripciones** | Webhook de cambios en `/me/mailFolders('inbox')/messages` | Incluido en M365 | Casi real (latencia media < 1 min, max 3 min) | Suscripcion de mensajes dura < 7 dias (renovar); permisos admin del tenant; app en Entra |

Datos de soporte:
- Resend: inbound en **todos** los planes (cuenta contra la cuota), 3 buzones incluidos, Free = 3,000/mes pero 100/dia; Pro US$20 = 50k/mes sin tope diario [oficial] (https://resend.com/pricing).
- Postmark: inbound solo en Pro (US$16.50, 10k/mes) y Platform [oficial] (https://postmarkapp.com/pricing).
- Mailgun: Free 100/dia con 1 ruta inbound; Basic desde US$15 (10k, 5 rutas) [oficial] (https://www.mailgun.com/pricing/).
- SES inbound: entrega a S3 (hasta 40 MB) o SNS (150 KB); **sin IMAP/POP**; solo en ciertas regiones AWS; reglas por destinatario del sobre; entrega SPF/DKIM/DMARC y veredictos de spam/virus [oficial] (https://docs.aws.amazon.com/ses/latest/dg/receiving-email-concepts.html).
- Gmail push: `watch` hay que renovarlo al menos cada 7 dias (se recomienda diario); 1 notificacion/s por usuario, las extra se pierden; si no llegan notificaciones, hacer `history.list` periodico de respaldo [oficial] (https://developers.google.com/workspace/gmail/api/guides/push).
- Graph: mensajes de Outlook, expiracion maxima 10,080 min (< 7 d), 1,440 min si es notificacion con datos; maximo 1,000 suscripciones activas por buzon; hay notificaciones de ciclo de vida para renovar [oficial] (https://learn.microsoft.com/en-us/graph/change-notifications-overview).

### 2.2 Autenticacion y verificacion de Google/Microsoft

- Google: `gmail.readonly`, `gmail.modify` y `gmail.metadata` son **restringidos**; `gmail.send` es **sensible** [oficial] (https://developers.google.com/workspace/gmail/api/auth/scopes). Una app que guarda datos restringidos en servidor requiere ademas evaluacion de seguridad (CASA).
- Costo de CASA Tier 2: **sin precio oficial 2026 confirmado**. Cifras de terceros: ~US$540-1,000/año por vias de autoservicio de laboratorio, US$15k-75k por la via heredada; una pagina de Google (de otra API) da US$500-4,500 por el evaluador y 2-3 semanas [tercero] (https://www.unipile.com/integrating-google-oauth-2-0-user-authentication-into-your-app/, https://groups.google.com/g/google-apps-script-community/c/XgsHT2Fr7u8). Se renueva cada año. **Pendiente**: cotizar con un evaluador autorizado antes de comprometerse.
- Salida del problema: si cada cliente de Hatch usa **su propio proyecto de Google Cloud** en modo "Interno" (Workspace del cliente), no hay verificacion publica ni CASA; el cliente solo autoriza dentro de su dominio. Esto encaja con el modelo "un CRM a medida por cliente" [estimacion, apoyada en la distincion Interno/Externo descrita por terceros] (https://singhamandeep.com/google-oauth-internal-vs-external-user-type/). Verificar con Google antes de prometerlo.
- IMAP/SMTP con contraseña en Gmail: desde 2025-03-14 Workspace exige OAuth para terceros; las contraseñas de aplicacion son la excepcion [oficial] (https://knowledge.workspace.google.com/admin/sync/transition-from-less-secure-apps-to-oauth).
- Microsoft: Basic Auth de SMTP AUTH sigue igual hasta dic-2026, luego deshabilitado por defecto en tenants existentes (re-habilitable), sin fecha final hasta 2H-2027; tenants nuevos sin Basic Auth [tercero, espejo del Message Center MC786329] (https://mc.merill.net/message/MC786329?from=1&to=4). Disenar para OAuth2 desde el inicio.

### 2.3 Salida

| Opcion | Pros | Contras |
|---|---|---|
| Proveedor transaccional con dominio del cliente (Resend, Postmark, SES) + `django-anymail` | Entregabilidad, rebotes y quejas por webhook; sin credenciales de buzon | Lo enviado no aparece en la carpeta Enviados de la ejecutiva |
| SMTP/API del buzon del cliente (Workspace o M365) | El mensaje sale desde el buzon real y queda en Enviados | Limite de 2,000/dia por usuario en Workspace (tomado de 03-whatsapp-correo); OAuth; sin metricas |

`django-anymail` soporta 14 ESPs; con tracking webhooks en 13 e inbound en 11 (SES, Brevo, MailerSend, Mailgun, Mailjet, Mandrill, Postal, Postmark, Resend, SendGrid, SparkPost); Resend con soporte "Full" (tracking e inbound, sin `track_opens`/`track_clicks`/plantillas) [oficial] (https://anymail.dev/en/stable/esps/). Normaliza eventos entrantes y de estado a un mismo objeto: reduce el modulo de correo a poco codigo propio.

### 2.4 Hilos, cuerpo, adjuntos, rebotes

- **Hilos**: cabeceras `Message-ID`, `In-Reply-To` y `References` (RFC 5322). Algoritmo: (1) buscar `In-Reply-To`/cada id de `References` en `Mensaje.id_externo`; (2) si no, direccion de respuesta con etiqueta (`r+<conversacion_id>@avisos...`, patron de Reply-To del documento 03); (3) si no, asunto normalizado + remitente en ventana de dias; (4) conversacion nueva. Guardar siempre el `Message-ID` saliente para que las respuestas empaten. Gmail y Outlook agrupan por su cuenta; no confiar en su id de hilo para el CRM.
- **HTML**: sanitizar al mostrar (lista blanca, p. ej. `nh3` o `bleach`, quitar `script`, `style` remoto, `iframe`, eventos; bloquear imagenes remotas por defecto = pixeles de rastreo), mostrar dentro de `<iframe sandbox>` con CSP. Guardar el original crudo (`.eml`) y el texto plano. [estimacion; practica estandar, no se consulto una sola fuente]
- **Firmas y citas**: no se pueden quitar de forma fiable; heuristica sobre `> `, `On ... wrote:`, `El ... escribio:`, `<blockquote>`, `gmail_quote`. Mostrar texto nuevo y "ver citado" plegado; nunca borrar del original. Libreria candidata: no se evaluo (sin dato).
- **Adjuntos**: del inbound (Resend/Postmark entregan contenido parseado); a la tabla `Adjunto` con hash SHA-256, tipo MIME validado por contenido y limite de tamaño; nunca servir inline sin `Content-Disposition`. Imagenes inline (`cid:`) se reescriben a URLs internas.
- **Rebotes y quejas**: webhook del proveedor -> estado `fallido` en `Mensaje`, supresion automatica de la direccion tras rebote duro o queja, visible en la ficha del contacto. Autorrespuestas (`Auto-Submitted`, `Precedence: bulk`): no abrir conversacion ni disparar bot.
- **SPF/DKIM/DMARC**: los requisitos de Google a remitentes masivos y la recomendacion de subdominio de envio ya estan en 03-whatsapp-correo.md seccion 2.2 (fuente https://support.google.com/a/answer/81126). Para inbound, usar el veredicto de autenticacion del proveedor (SES lo entrega en `Authentication-Results`) para marcar remitentes falsificados.

### 2.5 Recomendacion por tipo de cliente

| Cliente | Entrada | Salida |
|---|---|---|
| Correo del hosting (cPanel/IMAP clasico, sin OAuth) | **B**: IMAP con contraseña de buzon dedicado, o mejor reenvio a direccion A | SMTP del hosting o proveedor transaccional |
| Google Workspace | **A** (direccion dedicada) como base; **C** solo si piden ver su buzon real, con proyecto Interno del cliente | Proveedor transaccional; Gmail API `gmail.send` (sensible, sin CASA) solo si exigen Enviados |
| Microsoft 365 | **A** como base; **D** Graph si piden buzon real (app en el tenant del cliente, consentimiento de admin) | Proveedor transaccional; Graph `sendMail` si exigen Enviados |

Regla: **empezar siempre por A**. Una direccion dedicada de atencion, con Reply-To por conversacion, cubre el 80 % del valor sin OAuth, sin CASA y sin guardar credenciales. B/C/D se agregan por cliente cuando de verdad necesiten el buzon completo.

Proveedor para A: **Resend** (Free: 3,000/mes pero 100/dia; Pro US$20/mes) por simplicidad y por tener inbound en todos los planes; **SES** si el volumen o el costo importan (inbound limitado a regiones SES, sin IMAP, y mas configuracion). Postmark: mejor entregabilidad pero inbound solo desde US$16.50.

Costo unico: US$0 (A) / US$0 de licencia (B-D; en C el CASA si se va a Externo, US$500-75k segun fuente, sin confirmar).
Costo mensual: US$0-20 (A, Resend); Pub/Sub de C sin dato.
Riesgos: HTML malicioso (XSS), mal empate de hilos, bucles de autorrespuesta, caducidad silenciosa de watch/suscripciones (necesita tarea de renovacion y reconciliacion por `history.list`/delta), Basic Auth muriendo en M365 y Gmail.

---

## 3. Otros canales en Mexico (una linea cada uno)

- **SMS**: posible pero caro y unidireccional en la practica. Twilio Mexico: US$0.1819 por segmento saliente, US$0.02 entrante, numero US$6.50/mes (local) o US$15/mes (movil) al 2026-10 [oficial] (https://www.twilio.com/en-us/sms/pricing/mx). Otros proveedores (Infobip, Labsmobile, Telcel): sin precio publicado hallado. Veredicto: solo como respaldo para avisos criticos (cita, codigo) donde no hay WhatsApp; no como bandeja. Un SMS cuesta ~4.5x un marketing de WhatsApp (~US$0.04 segun 03).
- **Widget de chat web propio**: posible, util y barato; es el unico canal bajo control total (sin terceros ni ventana de 24 h). Chatwoot lo tiene como `channel_web_widgets` [oficial, schema] (https://raw.githubusercontent.com/chatwoot/chatwoot/develop/db/schema.rb). Veredicto: construir; es ademas el canal que mejor prueba el nucleo.
- **TikTok Business Messaging**: en beta abierta; el cliente debe escribir primero; no disponible en EE. UU., EEA, Suiza y Reino Unido; Mexico no aparece ni como permitido ni como excluido en lo hallado [tercero] (https://respond.io/help/tiktok/tiktok-overview, https://www.infobip.com/docs/tiktok.md). Chatwoot ya trae `channel_tiktok`. Veredicto: no ahora; revisar cuando un cliente venda por TikTok. Pertenece a la familia de integraciones de plataforma social (OAuth y revision de app), no al bloque Telegram/correo.
- **Google Business Messages**: **cerrado** el 2024-07-31 [oficial] (https://developers.google.com/business-communications/business-messages/resources/release-notes/update-on-gbm). Veredicto: descartado.
- **Llamadas/VoIP**: solo mencionar; se registra la llamada como `Mensaje` de tipo `llamada` (ya existe endpoint de llamadas en cimejal); no es bandeja. Veredicto: fuera de alcance de `bandeja`.

---

## 4. Modelo de datos y arquitectura

### 4.1 Como lo modelan otros

**Chatwoot** (schema.rb de develop, consultado 2026-10-29; 38,538 estrellas; licencia GitHub "NOASSERTION", MIT en el nucleo con carpeta `enterprise/` aparte, **no verificado aqui**) [oficial] (https://raw.githubusercontent.com/chatwoot/chatwoot/develop/db/schema.rb):
- `inboxes`: `channel_id` + `channel_type` (polimorfico) + config comun (horario, auto-asignacion, saludo, CSAT, `timezone`).
- Una tabla por canal: `channel_api, channel_email, channel_facebook_pages, channel_instagram, channel_line, channel_sms, channel_telegram, channel_tiktok, channel_twilio_sms, channel_twitter_profiles, channel_web_widgets, channel_whatsapp`. Cada una con sus credenciales y flags.
- `contact_inboxes`: `contact_id`, `inbox_id`, `source_id` (id del contacto en ese canal: telefono, chat_id, email), `pubsub_token`; indice unico (inbox_id, source_id). Es la **identidad de canal**.
- `conversations`: `inbox_id`, `contact_id`, `contact_inbox_id`, `status`, `assignee_id`, `team_id`, `display_id`, `priority`, `sla_policy_id`, `waiting_since`, `snoozed_until`, `last_activity_at`, `additional_attributes`, `custom_attributes` (jsonb).
- `messages`: `conversation_id`, `message_type` (entrante/saliente/actividad/plantilla), `content_type`, `status`, `content`, `source_id` (id externo), `private` (nota interna), `sender_type/sender_id` (polimorfico), `content_attributes` (json), `external_source_ids`.
- **Hallazgo**: `messages.source_id` tiene indice **no unico**. Chatwoot deduplica en codigo, no en base. Nosotros debemos poner restriccion unica.
- `attachments`: `message_id`, `file_type`, `external_url`, `extension`, coordenadas, `meta`.
- `conversation_participants` para seguidores.

**Twenty CRM** (60,049 estrellas, licencia "Other" [oficial] GitHub API): `MessageThread` (solo `subject`) -> muchos `Message`; `MessageThreadTarget` asocia el hilo a cualquier registro del CRM (persona, empresa, oportunidad). Es correo/calendario sincronizado, no bandeja multicanal; sirve de idea para "asociar hilos a objetos de negocio" (https://raw.githubusercontent.com/twentyhq/twenty/main/packages/twenty-server/src/modules/messaging/common/standard-objects/message-thread.workspace-entity.ts).

**Zammad** (6,052 estrellas, AGPL-3.0): ticket + articulos, con canal por articulo; la pagina de canales no se pudo leer (404), el resto es conocimiento general no verificado aqui.
**FreeScout** (4,622 estrellas, AGPL-3.0): conversaciones + hilos (threads) sobre correo, canales extra por modulos de pago [conocimiento general, no verificado aqui].
**Odoo** (Discuss/Livechat): en Odoo 18, `im_livechat` extiende `discuss.channel` con un tipo `livechat`, con operador obligatorio [tercero, codigo en Debian] (https://sources.debian.org/src/odoo/18.0.0%2Bdfsg-2/addons/im_livechat/models/discuss_channel.py). Conclusion util: chat y bandeja comparten una sola tabla de "canal de conversacion" con un campo `tipo`; WhatsApp en Odoo viene de modulos Enterprise/terceros (fuentes de vendedor, no oficiales).

Licencias AGPL (Zammad, FreeScout): sirven para **leer ideas**, no para copiar codigo a un CRM propietario entregado a clientes. Solo patrones, nada de codigo.

### 4.2 Propuesta para `djangom.bandeja`

Modulo `src/djangom/bandeja`, label `djangom_bandeja`. Un modulo por canal como subpaquete (`djangom.bandeja.canales.telegram`, `.correo`, `.web`, `.sms`, ...) que se registra al arrancar. El nucleo no conoce nada especifico de ningun canal.

**Entidades del nucleo**

| Modelo | Campos clave | Nota |
|---|---|---|
| `Bandeja` | nombre, `canal` (slug del registro), `config` (JSON cifrado en credenciales), activa, horario, zona horaria, `asignacion_auto` | Equivale a `Inbox`. Una por cuenta/numero/bot/direccion. Credenciales **no** en JSON plano: campo cifrado o referencia a secreto |
| `IdentidadDeCanal` | `contacto` (FK a `djangom.contactos`, nulo hasta empatar), `bandeja`, `id_externo`, `nombre_visible`, `consentimiento`, `bloqueada` | Equivale a `ContactInbox`. **Unica** (`bandeja`, `id_externo`). Un contacto con varias identidades = persona con WhatsApp, Telegram y correo |
| `Conversacion` | `bandeja`, `identidad`, `estado` (abierta/pendiente/resuelta/pospuesta), `asignado_a`, `equipo`, `prioridad`, `ultimo_entrante_en`, `ultima_actividad_en`, `sin_leer_agente`, `hilo_externo` (id de hilo del canal, p. ej. raiz de References) | `ultimo_entrante_en` alimenta la ventana de respuesta |
| `Mensaje` | `conversacion`, `direccion` (entrante/saliente/nota/sistema), `tipo` (texto/imagen/documento/audio/ubicacion/plantilla/...), `cuerpo`, `cuerpo_html`, `id_externo`, `id_respuesta_a`, `estado` (en_cola/enviado/entregado/leido/fallido), `error`, `enviado_por` (usuario o bot), `momento_canal` (hora segun el canal), `creado_en`, `crudo` (JSON/eml) | Unica (`bandeja`, `id_externo`) donde `id_externo` no es nulo |
| `Adjunto` | `mensaje`, archivo (reusar `djangom.adjuntos`), `tipo_mime`, `bytes`, `sha256`, `url_externa`, `descargado` | Descarga diferida: Telegram da `file_id`, WhatsApp un id de media con URL de vida corta |
| `Asignacion` | `conversacion`, `de`, `a`, `por`, `motivo`, `en` | Historial; la actual vive en `Conversacion.asignado_a` |
| `EventoEntrante` | `bandeja`, `id_evento`, `payload`, `recibido_en`, `procesado_en`, `error` | Bandeja de entrada de webhooks (ver 4.4) |

Reutilizar `djangom.auditoria` (bitacora generica) para cambios de estado y asignaciones, `djangom.permisos` (alcance por fila: un agente solo ve las bandejas que le tocan) y `djangom.adjuntos`. Etiquetas y respuestas rapidas: fase 2.

**Interfaz del canal** (clase base que cada modulo implementa y registra por slug):

```
class Canal:
    slug: str
    capacidades: Capacidades        # ver abajo
    def verificar_webhook(request, bandeja) -> bool
    def normalizar(payload, bandeja) -> list[EntranteNormalizado | EstadoNormalizado]
    def enviar(mensaje) -> ResultadoEnvio   # id_externo, o error reintentable/definitivo
    def descargar_adjunto(adjunto) -> bytes
    def ventana(conversacion) -> Ventana    # abierta, cierra_en, requiere_plantilla
    def ping(bandeja) -> Salud              # credenciales vivas, webhook registrado
```

`Capacidades`: tipos de contenido admitidos con limites de bytes, plantillas (si/no), ventana de respuesta (horas o ninguna), respuesta a mensaje, edicion/borrado, acuses de lectura, grupos, HTML, hilos por cabecera, iniciar conversacion saliente (Telegram no; correo si; SMS si), limite de tasa. La UI consulta capacidades: oculta el boton de adjuntar video si el canal no lo admite, o muestra "selecciona plantilla" cuando la ventana esta cerrada.

Dos normalizados comunes: `EntranteNormalizado(id_externo, id_identidad, nombre, tipo, cuerpo, adjuntos, momento, id_respuesta_a, crudo)` y `EstadoNormalizado(id_externo, estado, momento, error)`.

### 4.3 Ventana de respuesta generalizada

`Canal.ventana(conversacion)` devuelve estado y cierre; el nucleo nunca codifica "24 h".

| Canal | Regla |
|---|---|
| WhatsApp | 24 h desde el ultimo entrante; fuera: solo plantilla (otro agente lo cubre) |
| Telegram bot | Sin plazo mientras el usuario no bloquee; no se puede iniciar chat |
| Telegram Business | Solo chats activos en las ultimas 24 h [tercero] |
| Correo | Sin ventana |
| Widget web | Sin ventana propia; el visitante debe seguir conectado o dejar email |
| SMS | Sin ventana; costo por mensaje |
| TikTok | El cliente escribe primero [tercero] |

### 4.4 Idempotencia, orden, reintentos

- **Idempotencia entrante**: persistir primero el evento crudo en `EventoEntrante` con restriccion unica (`bandeja`, `id_evento`) y responder 200 de inmediato; procesar despues. `Mensaje` con restriccion unica (`bandeja`, `id_externo`) como segunda red (contraste: Chatwoot solo indexa, no hace unico). Es el mismo patron del endpoint `POST /api/conector/mensajes/` de gardenia, generalizado.
- **Orden**: ordenar por `momento_canal` y luego por `id` propio; los webhooks llegan desordenados (estado `read` antes de `delivered`): los estados solo avanzan (`en_cola < enviado < entregado < leido`), `fallido` gana si llega antes de entrega. Un estado que llega antes que su mensaje se guarda y se aplica cuando aparece el mensaje.
- **Reintentos de envio**: `Mensaje` saliente nace `en_cola`; tarea en segundo plano llama `canal.enviar`; errores reintentables con espera exponencial y tope, errores definitivos a `fallido` con motivo visible. Clave de idempotencia = id local del mensaje enviado al proveedor cuando lo admita. Respetar 429 del canal (Telegram ~1 msg/s por chat, 30/s global).
- **Tareas en segundo plano**: el framework de tareas de Django 6 **no trae worker** y solo trae backends inmediato y ficticio; reintentos y retraso no estan documentados como funcion del framework, dependen del backend [oficial] (https://docs.djangoproject.com/en/dev/topics/tasks/). Hace falta un backend de terceros con cola persistente (decision del orquestador; ver otros informes) o una tabla de salida en Postgres con un proceso que la sondea.
- **Reconciliacion**: tarea periodica por canal que revisa mensajes `en_cola` atascados, renueva `watch`/suscripciones de correo y vuelve a pedir lo perdido (`history.list`, delta de Graph).

### 4.5 Tiempo real

| Opcion | Pros | Contras |
|---|---|---|
| **SSE sobre ASGI** (recomendada) | Unidireccional, sencillo, pasa proxies, reconecta con `Last-Event-ID`; encaja con htmx (`sse` extension) | Una conexion abierta por agente; con varios procesos hay que repartir eventos (LISTEN/NOTIFY de Postgres o Redis) |
| Django Channels | WebSocket bidireccional, grupos | Capa extra (daemon ASGI, channel layer con Redis); no hace falta bidireccional: el agente envia por POST |
| Sondeo htmx cada N s | Cero infraestructura | Latencia y carga; aceptable como respaldo |

Recomendacion: SSE con `LISTEN/NOTIFY` de Postgres para despertar a los procesos, sin agregar Redis si no hay otra razon. `Last-Event-ID` + recarga de la lista al reconectar cubre eventos perdidos.

### 4.6 Notificaciones push a agentes

- **Web Push (PWA)**: estandar (Push API, Notifications, Service Workers). En iPhone/iPad funciona desde iOS/iPadOS 16.4 **solo si la app esta instalada en la pantalla de inicio** (manifest `display: standalone/fullscreen`) y el permiso se pide tras un gesto del usuario; no requiere cuenta de desarrollador Apple; permitir `*.push.apple.com` en salida [oficial] (https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/).
- Implementacion Django: claves VAPID, tabla de suscripciones por usuario/dispositivo, envio desde la misma tarea que procesa el entrante; borrar suscripciones que responden 404/410. Libreria candidata `pywebpush` (no evaluada aqui: sin dato de estrellas/licencia).
- Respaldo: correo o Telegram interno al agente asignado (un bot de Telegram de notificaciones propio, gratis).

### 4.7 Busqueda

- Postgres full-text (`SearchVector` + indice GIN, configuracion `spanish`) sobre `cuerpo` y nombre de contacto, mas `pg_trgm` para telefonos y nombres parciales. Sin motor externo. Suficiente para decenas de miles de mensajes por cliente [estimacion]. Cuando haya cientos de miles, evaluar columna `tsvector` generada.

---

## 5. Como lo ha hecho otra gente

- Chatwoot: patron Inbox + Channel polimorfico + ContactInbox + Conversation + Message; 12 tablas de canal; nuestra propuesta lo reproduce con una clase `Canal` en lugar de tablas por canal (la config va en `Bandeja.config`; menos migraciones por canal nuevo).
- `django-anymail` (inbound/tracking normalizados para 11-13 ESPs) es la forma establecida en Django de no escribir parseo propio por proveedor [oficial].
- Twenty: hilos de correo asociados a registros arbitrarios del CRM (idea aprovechable para ligar conversacion a oportunidad/pedido).
- Hilo/foro/blog: no se consulto ninguno de arquitecturas de bandeja en Django; sin dato.

---

## 6. Veredicto por punto (formato requerido)

Para cada punto: posible, recomendacion, alternativas, costos, horas, riesgos.
Alternativas y riesgos detallados en las secciones 1-4.

---

## 7. Horas de trabajo conjunto (dev + agente en vivo) [estimacion]

Base: el informe de contexto estimo WhatsApp-only en ~85-120 h para todo (nucleo + canal + UI). Aqui se separa y se suma lo multi-canal. Las cifras son estimacion mia, no medidas; incluyen pruebas con el estandar de djangoM (1445 pruebas existentes) y migraciones, no incluyen espera de terceros (verificaciones de Google/Meta).

| Pieza | Horas | Que incluye |
|---|---|---|
| **Nucleo bandeja multi-canal (sin canales)** | ~40-55 h | Modelos de 4.2, interfaz `Canal` + registro + capacidades, `EventoEntrante` idempotente, cola de salida con reintentos y estados monotonos, asignacion (manual + reparto simple), permisos por bandeja, vista de lista y conversacion con htmx, SSE, notas internas, empate con `contactos` y cola de "sin empatar", busqueda Postgres, auditoria, canal de prueba falso para pruebas |
| Web Push PWA (agentes) | ~6-9 h | VAPID, suscripciones, service worker, manifest, iOS 16.4+ |
| **Modulo Telegram** | ~8-12 h | Webhook + `secret_token`, normalizar tipos, envio de texto y archivos, descarga con limite de 20 MB, grupos basicos; +4-6 h si incluye Business Bot |
| **Modulo correo - A (inbound parse + salida transaccional)** | ~16-22 h | anymail, direccion con Reply-To por conversacion, algoritmo de hilos, sanitizado HTML, citas plegadas, adjuntos, rebotes/supresion, DNS SPF/DKIM/DMARC por cliente |
| Correo - B (IMAP IDLE/polling + OAuth) | ~+14-20 h sobre A | Worker con reconexion, OAuth Google/Microsoft para IMAP, dedupe contra lo ya enviado |
| Correo - C (Gmail API + Pub/Sub) | ~+16-24 h sobre A | OAuth, `watch` y renovacion diaria, `history.list`, reconciliacion; +espera/costo de CASA si app Externa |
| Correo - D (Microsoft Graph) | ~+14-20 h sobre A | App en Entra, consentimiento de admin, suscripciones y renovacion (< 7 d), delta |
| **Widget web propio** | ~18-26 h | JS embebible, sesion de visitante anonimo, captura de email/telefono, empate con contacto, SSE hacia el visitante, limite de tasa y anti-abuso (CAPTCHA/origen permitido), personalizacion de marca |
| **SMS (Twilio)** | ~6-9 h | Webhook entrante, envio, estados, baja (STOP), segmentacion |

Totales orientativos: nucleo + Telegram + correo A + widget + SMS + push = ~100-145 h. Por clientes, lo normal en la primera entrega seria nucleo + correo A + (WhatsApp, otro informe) = ~56-77 h sin WhatsApp.
Sumar al total de WhatsApp-only citado (~85-120 h) no es aritmetica directa: el nucleo se comparte; el WhatsApp-only ya incluye su propio nucleo de una sola via.
Por sesion: nucleo en 3-4 sesiones de ~12-15 h [estimacion]; cada canal de 1-2 sesiones.
Referencia de un dev humano solo (etiquetada, no cifra principal): 2-3 veces estas horas [estimacion sin fuente].

---

## 8. Tabla resumen

| punto | posible | recomendacion | costo unico | costo mensual | horas |
|---|---|---|---|---|---|
| Nucleo `bandeja` multi-canal | si | Interfaz `Canal` + identidad de canal unica + idempotencia en base; SSE | US$0 | US$0 | ~40-55 h |
| Web Push a agentes | si (iOS 16.4+ con PWA instalada) | pywebpush (por evaluar) + VAPID; respaldo Telegram interno | US$0 | US$0 | ~6-9 h |
| Telegram (bot) | si | httpx directo; evitar python-telegram-bot (GPL-3.0); aiogram (MIT) solo si hace falta | US$0 | US$0 | ~8-12 h |
| Telegram Business | con condiciones (Premium incierto) | Modo opcional del mismo modulo | US$0 | US$0 | ~4-6 h |
| Correo - entrada A (inbound parse) | si | Resend o SES con direccion dedicada; empezar por aqui | US$0 | US$0-20 | ~16-22 h |
| Correo - IMAP (B) | con condiciones (OAuth exigido en Google y M365) | Solo hosting clasico o si piden ver el buzon | US$0 | US$0 | ~+14-20 h |
| Correo - Gmail API push (C) | con condiciones (scopes restringidos; CASA si app Externa; proyecto Interno del cliente lo evita) | Solo bajo demanda, por cliente | US$0 (CASA: US$500-75k segun fuente, sin confirmar) | Pub/Sub sin dato | ~+16-24 h |
| Correo - Microsoft Graph (D) | con condiciones (consentimiento de admin del tenant) | Solo bajo demanda, por cliente | US$0 | US$0 | ~+14-20 h |
| Correo - salida | si | Proveedor transaccional con anymail; API del buzon solo si exigen Enviados | US$0 | US$0-20 | incluido en A |
| Widget de chat web | si | Construir propio | US$0 | US$0 | ~18-26 h |
| SMS | si (caro) | Twilio solo como respaldo; US$0.1819/seg MX | US$0 | ~US$7-15 por numero + uso | ~6-9 h |
| TikTok Business Messaging | no por ahora (beta, Mexico sin confirmar) | Revisar cuando un cliente lo pida | - | - | sin estimar |
| Google Business Messages | no (cerrado 2024-07-31) | Descartado | - | - | - |
| Llamadas/VoIP | fuera de `bandeja` | Registrar como `Mensaje` tipo llamada | - | - | - |

## 9. Pendientes y huecos de esta investigacion

- Premium para Telegram Business: confirmar con una cuenta real.
- Precio de CASA Tier 2 vigente: cotizar con evaluador autorizado; no hay cifra oficial.
- Precio de Pub/Sub para Gmail push, y de Mailgun/Postmark inbound por volumen: sin calculo.
- Zammad y FreeScout: modelo de datos no leido (404 / no consultado); solo estrellas y licencia verificadas.
- pywebpush, nh3/bleach: no se evaluaron estrellas ni licencia.
- Precios de SMS en Mexico de Infobip, Labsmobile y Telcel: sin dato.
- Estado de TikTok Business Messaging en Mexico: sin dato.
- Licencia exacta de Chatwoot: GitHub devuelve NOASSERTION; revisar el archivo LICENSE antes de citar.
- Las horas son estimaciones propias sin medicion previa en este repo.
