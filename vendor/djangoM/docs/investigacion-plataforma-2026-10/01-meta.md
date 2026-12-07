# 01 - Canales de Meta para `djangom.canal_whatsapp`, `canal_instagram`, `canal_messenger`

Fecha de consulta: 2026-10-29 (todas las fuentes).
Leyenda: **[oficial]** developers.facebook.com; **[tercero]** blog, agregador, foro; **[codigo]** repo publico leido por API de GitHub.
Precios en USD sin IVA. Horas siempre de trabajo conjunto (dev + agente), formato `~N h`.
Lo que no se pudo verificar se marca "sin dato"; nada inventado.

Complementa (no repite) [03-whatsapp-correo.md](file:///Users/v01/Chamba/cimejal/docs/investigacion-telefonia-embudo-2026-10/03-whatsapp-correo.md) de Cimejal: aquel cubre la decision Meta-directo vs BSP; este cubre el modelo de datos, los tres canales y la multi-tenencia.

## 0. Hallazgos que cambian el diseno (leer primero)

1. **BSUID y nombres de usuario de WhatsApp (2026).** Meta empezo a mandar `user_id` (BSUID, ej. `MX.1349...`) en los webhooks en abril de 2026; los usuarios que adopten un nombre de usuario pueden llegar **sin `wa_id` ni `from`** (telefono omitido) salvo que hubo contacto en los ultimos 30 dias o el usuario esta en la libreta. Envio por BSUID desde julio de 2026. Meta advierte que sin soporte BSUID se pierden mensajes de usuarios con username. [oficial] https://developers.facebook.com/documentation/business-messaging/whatsapp/business-scoped-user-ids
   - Consecuencia: el `Contacto` de `djangom.bandeja` **no puede asumir telefono como llave**. Necesita identidades por canal (`canal`, `id_externo`, `telefono_opcional`), con BSUID como identidad valida. El empate por "ultimos 10 digitos" del estudio de Cimejal sirve solo como heuristica de fusion, no como llave.
   - El BSUID esta acotado al portafolio de negocio: un Tech Provider debe confirmar la propiedad de los activos o los BSUID de otro portafolio fallan.
2. **Embedded Signup v2 y v3 se deprecan el 2026-10-15** (hace dos semanas); solo v4. [oficial] https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/overview
3. **Desde 2026-10-01 los mensajes de servicio pasan de gratis a cobrados** tras 1,000 gratis por numero al mes; los utility dentro de ventana tambien se cobran. Exencion para gobierno/ONG hasta 2027-12-31. [oficial] https://developers.facebook.com/docs/whatsapp/pricing
4. **Tres etiquetas de Messenger murieron el 2026-04-27** (`CONFIRMED_EVENT_UPDATE`, `ACCOUNT_UPDATE`, `POST_PURCHASE_UPDATE`, error 100); la salida es plantillas utility o Marketing Messages API. El Handover Protocol de Instagram se discontinuo 2025-10-23 y se migro a Conversation Routing. [oficial] https://developers.facebook.com/docs/messenger-platform/changelog
5. **Graph API vigente: v26.0** (2026-07-29, expiracion por definir). v20 expira 2026-09-24 (ya vencida); v21 expira 2027-01-21; v22 2027-05-20; v23 2027-10-08; v24 2028-02-18; v25 2028-07-29. Ciclo de vida ~2.3-2.5 anos. [oficial] https://developers.facebook.com/docs/graph-api/changelog/versions
6. **Tarifas de Mexico: las fuentes chocan** (ver 1.1). No cotizar a cliente sin bajar el CSV oficial.

## 1. WhatsApp Cloud API

### 1.1 Precios (posible: si)

- Cobro **por mensaje entregado** desde 2025-07-01, segun categoria y pais del destinatario. Los mensajes de usuario a negocio no se cobran. [oficial] https://developers.facebook.com/docs/whatsapp/pricing
- Categorias con plantilla (en cualquier momento): marketing, utility, authentication. Sin plantilla (solo en ventana de 24 h): service y **Meta Business Agent** (nuevo 2026-07-01, cobrado por token, US$2.00 por millon de tokens, unos 4-5 centavos por mensaje). Cada mensaje tiene una categoria y un cobro.
- 1,000 mensajes de servicio gratis por numero y mes, sin acumulacion, reinicio a las 00:00 en la zona de la cuenta. Excedente cobrado desde 2026-10-01 (el `type` del webhook de estado cambia de `free_customer_service` a `regular`).
- Ventana de punto de entrada gratis (anuncios Click-to-WhatsApp): hasta 7 dias, todas las categorias gratis (no Business Agent). Solo usuarios en app movil. La pagina no menciona 72 h.
- Descuento por volumen: solo utility y authentication, por mercado y categoria, agregado por portafolio, se reinicia cada mes.
- Mexico es mercado propio; su tarifa de marketing subio el 2026-10-01. **La pagina oficial no da la cifra** (vive en CSV por moneda, incluido MXN desde 2026-01-01).
- Cifras de Mexico por terceros, **en conflicto** (consulta 2026-10-29):

| Fuente [tercero] | Marketing | Utility / service | Nota |
|---|---|---|---|
| Gallabox, rate card "efectiva 2026-10-01" https://docs.gallabox.com/pricing-and-billing/whatsapp-pricing/rate-card.md | 0.0457 | 0.0098 | Dice que antes de oct era 0.0351 |
| Teramont / Kanal / wespeak | 0.0397 | 0.0085 | Citados por la busqueda |
| Message Central (sin fecha) https://www.messagecentral.com/blog/whatsapp-business-api-pricing-2026 | 0.0378 | 0.0040 | Probablemente previo |

  Para planear: **marketing ~US$0.04-0.046, utility/servicio ~US$0.0085-0.0098**. Sin dato oficial hasta bajar el CSV.
- Facturacion: se cobra por cuenta de mensajeria; el cliente pone su tarjeta (Tech Provider) o el socio comparte linea de credito (Solution Partner).

### 1.2 Plantillas y ventana de 24 h

- Revision automatica al crear o editar, "hasta 24 h". Estados: en revision, aprobada, pausada, deshabilitada. Calidad: pendiente, alta, media, baja; media y baja pueden pausarse o deshabilitarse por retroalimentacion negativa o baja lectura. [oficial] https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/overview
- Limite: 250 plantillas por cuenta si el portafolio no esta verificado, **6,000 si esta verificado** y con nombre de visualizacion aprobado; maximo 100 creadas por hora.
- Solo las plantillas pueden iniciar fuera de ventana; ventana de 24 h desde el ultimo mensaje del usuario. La categoria la decide Meta; webhook `template_category_update` avisa recategorizaciones. El Cloud API tambien tiene limites de marketing por usuario.
- Modelo de datos: `Plantilla(canal, nombre, idioma, categoria, estado, calidad, componentes JSON)` sincronizada por webhook `message_template_status_update`; y `ventana_hasta` calculado por conversacion para bloquear el campo libre cuando se cierra.

### 1.3 Coexistencia con la app WhatsApp Business (posible: con condiciones)

Fuente: https://developers.facebook.com/docs/whatsapp/embedded-signup/custom-flows/onboarding-business-app-users [oficial]

- Requisitos: app Business >= 2.24.17; el integrador debe ser Solution Partner o Tech Provider; alta por Embedded Signup con registro de sesion.
- Rendimiento fijo de 20 mensajes/s en numeros en coexistencia.
- **Paises: la pagina no los lista; Mexico no confirmado.** Hay que probarlo en un alta real antes de venderlo.
- Se sincronizan contactos (los que tienen WhatsApp) e historial de hasta **180 dias** en tres fases (0-1, 1-90, 90-180 dias). Hay 24 h tras el alta para pedir contactos e historial, una sola vez cada uno; si se pasa, hay que desconectar y repetir. Los IDs de medios solo llegan para mensajes de los ultimos 14 dias. Si el negocio rechaza compartir historial llega error 2593109.
- Webhooks: `smb_message_echoes` (lo que el negocio escribe en el celular), `history`, `smb_app_state_sync` (contactos), `account_update` (incluye `PARTNER_REMOVED`), `account_offboarded`, `account_reconnected`.
- Soportado: chats 1:1 (con editar/revocar), contactos. **No soportado**: grupos, mensajes temporales, ver una vez, ubicacion en vivo, listas de difusion (quedan de solo lectura), llamadas de voz y video, herramientas de negocio y de mensajeria, perfil de negocio, canales.
- Edicion de mensaje: 15 min; revocar: 2 dias.
- Mensajes desde la app: gratis y no abren ventana de Cloud API; los de API pagan tarifa Cloud API. La ventana de 24 h aplica solo a Cloud API y se abre cuando un usuario escribe a un numero ya vinculado.
- Problemas abiertos en Chatwoot (señal de trampas): plantillas no se pueden enviar tras 24 h en inbox coexistente (#14800), respuestas citadas se pierden en echoes (#15325), sync de historial (#12149, #15713) [codigo/foro] https://github.com/chatwoot/chatwoot/issues/14800

### 1.4 Verificacion del negocio y limites de envio

- Verificar el portafolio es camino para pasar de 250 a 2,000 destinatarios unicos por 24 h moviles fuera de ventana; la otra via es 2,000 entregas de alta calidad en 30 dias. Sobre 2,000: escalado automatico (10k, 100k, ilimitado) si calidad alta y se usa >= la mitad del limite en 7 dias; sube en <= 6 h. El limite es **por portafolio**, compartido entre todos los numeros del portafolio. [oficial] https://developers.facebook.com/docs/whatsapp/messaging-limits
- Rendimiento por segundo (80 / 1,000) y limite por par: sin dato en las paginas leidas.

### 1.5 Webhooks

Fuente: https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview [oficial]

- Cualquier respuesta distinta de 200 reintenta "con frecuencia decreciente hasta 7 dias"; sin intervalos publicados. Los reintentos llegan a todas las apps suscritas -> duplicados: deduplicar por `wamid`.
- Tamano maximo 3 MB. Se recomienda mTLS sobre listas de IP (las IP cambian).
- Orden de estados: **la pagina no lo garantiza**. Diseno: nunca retroceder un estado (`read` no vuelve a `delivered`), guardar timestamp del evento.
- Firma `X-Hub-Signature-256`: no esta en estas paginas; es el esquema general de webhooks de Meta (HMAC-SHA256 del cuerpo crudo con el secreto de la app). Sin cita oficial leida en esta pasada; validar con el codigo de pywa o Chatwoot.
- Campos relevantes: `messages`, `history`, `smb_message_echoes`, `smb_app_state_sync`, `account_update`, `account_alerts`, `message_template_status_update`, `message_template_quality_update`, `template_category_update`, `phone_number_quality_update`, `user_preferences`, `calls`, `partner_solutions`.
- Se puede sobrescribir la URL de callback por cuenta de mensajeria o por numero.

### 1.6 Medios

Fuente: https://developers.facebook.com/documentation/business-messaging/whatsapp/business-phone-numbers/media [oficial]

- Descarga en dos pasos: `GET /MEDIA_ID` da una URL que **caduca en 5 min**, luego GET con token. 404 -> pedir URL nueva.
- Retencion: subidos por API, 30 dias; IDs de medios de webhooks caducan a los **7 dias**. Conclusion: descargar y guardar en `djangom.adjuntos` al recibir el webhook, no bajo demanda.
- Limites: audio 16 MB, documento 100 MB, imagen 5 MB, video 16 MB, sticker 100/500 KB. Entrante > 100 MB da error 131052.
- Tipos de mensaje: texto, imagen, video, audio, documento, sticker, ubicacion, contactos, botones/listas interactivas, reacciones, Flows, plantillas con cabecera/botones.

### 1.7 Llamadas (WhatsApp Business Calling API)

- Llamadas de usuario a negocio: gratis. Cobro por segmentos de 6 s segun pais y tramo mensual; tarifas MXN existen desde 2026-01-01; cifra de Mexico sin dato. Requiere metodo de pago. [oficial] https://developers.facebook.com/documentation/business-messaging/whatsapp/calling/pricing/
- Coexistencia **no** soporta llamadas. Business-initiated: disponible en mercados Cloud API salvo US, CA, EG, VN, NG (y TR segun 360dialog) [tercero] https://docs.360dialog.com/docs/waba-basics/calling-api. Necesita un componente VoIP/SIP propio para el audio; la API sola no basta [tercero].
- Recomendacion: fuera del alcance de `canal_whatsapp` v1; solo registrar el evento `calls`. Pywa ya expone eventos de llamada.

### 1.8 Tech Provider vs BSP vs "sin nada" (clave para Hatch)

Fuente: https://developers.facebook.com/docs/whatsapp/solution-providers/get-started-for-tech-providers y Embedded Signup overview [oficial]

- **Tech Provider**: presta servicio de mensajeria a sus clientes con su propia app. Requisitos: app Meta con caso de uso WhatsApp + portafolio; **Business Verification antes de App Review**; ajustes de app (icono, politica de privacidad, categoria); dos videos (mensaje enviado y recibido, creacion de plantilla); **acceso avanzado** a `whatsapp_business_messaging` y `whatsapp_business_management`; Embedded Signup; webhooks configurados. Se usan **business tokens por cliente** (no system user). El **cliente pone su tarjeta** en su cuenta de mensajeria; Hatch no necesita linea de credito.
- **Solution Partner / Tech Partner**: via de socio con linea de credito compartida; fuera del alcance de Hatch hoy. No se encontro en la pagina costo del programa ni fecha limite (sin dato).
- Tope por defecto de onboarding: **10 clientes nuevos por 7 dias moviles**; con Business Verification + App Review + Access Verification sube a **200**; mas requiere ser Meta Business Partner.
- Aprobacion de app: tipicamente ~5 dias habiles [tercero, sin fecha] https://plivo.com/docs/messaging/concepts/whatsapp/resellers; Twilio avisa que Meta cambio el proceso en 2024-11 y exige 2FA en el business manager [tercero]. Motivos de rechazo comunes: sin dato fiable en esta pasada.
- Alternativa que evita todo lo anterior: **la app de Meta es del cliente** (o Hatch es administrador en el portafolio del cliente). Meta indica que acceso estandar basta si solo se atienden cuentas propias; App Review no se exige para tus propias paginas. [oficial] https://developers.facebook.com/docs/messenger-platform/overview y https://developers.facebook.com/docs/instagram-platform/overview. Para coexistencia el integrador debe ser Tech Provider/Partner, asi que **coexistencia obliga a Hatch a ser Tech Provider** (o a usar un BSP).

## 2. Instagram

Fuente base: https://developers.facebook.com/docs/instagram-platform/overview [oficial]

### 2.1 Dos caminos

| | Instagram API with Instagram Login | Messenger API for Instagram (Facebook Login) |
|---|---|---|
| Host | `graph.instagram.com` | `graph.facebook.com` |
| Requiere Pagina de Facebook | No | Si; el usuario debe poder hacer tareas de admin en la Pagina |
| Permiso de mensajes | `instagram_business_manage_messages` | `instagram_manage_messages` + `pages_show_list` + `pages_read_engagement` |
| Comentarios | `instagram_business_manage_comments` | `instagram_manage_comments` |
| Token | usuario IG, larga duracion **60 dias**, renovable si >= 24 h de edad y no vencido | token de Pagina |

- Cuenta **profesional** (negocio o creador) obligatoria en ambos.
- Scopes viejos sin prefijo `instagram_` murieron el 2025-01-27. [oficial] https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/business-login
- Refresh: `GET graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token`. Token que vence sin renovar **no se recupera**: hay que reautorizar. Tarea periodica obligatoria + alerta de reautorizacion (Chatwoot guarda `expires_at` y un contador de errores de autorizacion).
- Recomendacion: **Instagram Login** para clientes pymes (no exige Pagina de Facebook ligada, menos friccion). Messenger API for Instagram solo si el cliente ya opera Pagina y quiere mensajes de Messenger + IG con un mismo token.

### 2.2 App Review y acceso

- Acceso estandar: personas con rol en la app, desarrollo, pruebas; basta si Hatch solo gestiona cuentas propias o dadas de alta en el dashboard de la app.
- **Acceso avanzado** (App Review + Business Verification) si la app sirve cuentas profesionales ajenas. Si el revisor no puede probar la app, solo se puede pedir `instagram_basic` y `instagram_manage_comments`, **no mensajes**: la app debe ser demostrable.
- Historial de rechazos por almacenar o no almacenar medios: Chatwoot #8583 "approval rejected via handling of media CDN URLs" y #8512. [codigo] https://github.com/chatwoot/chatwoot/issues/8583 -> probar el flujo exacto que ve el revisor.
- Tiempo y costo de revision: sin dato oficial. Costo: US$0.

### 2.3 Ventanas, etiquetas, que se puede y que no

Fuente: https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/messaging-api [oficial]

- Ventana estandar **24 h** desde la accion del usuario; tras un anuncio Click-to-Instagram-Direct hasta 7 dias.
- **Human Agent**: ventana separada de **7 dias** para respuesta humana; la pagina no da el valor de la etiqueta. Por la referencia de Send API, `HUMAN_AGENT` es la etiqueta para Instagram. Necesita la funcion "Human Agent" aprobada en App Review.
- **No se puede iniciar conversacion**: solo responder a un usuario que escribio primero. Sin mensajes grupales.
- Endpoint: `POST graph.instagram.com/v26.0/<IG_ID>/messages` con `recipient.id` (IGSID) y `message`. Respuestas con `reply_to.mid`; reacciones con `sender_action`.
- Tipos: texto <= 1,000 bytes, imagen PNG/JPEG <= 8 MB (hasta 10 por mensaje, multi-imagen en beta), audio <= 25 MB, video <= 25 MB, PDF <= 25 MB, sticker corazon, reacciones, publicaciones propias (`MEDIA_SHARE`), plantillas (generic, quick replies). Acepta IDs de adjunto desde 2026-03-13; PDF y replies via Graph desde 2025-12-19; indicadores de escribiendo y leido desde 2025-09-23. [oficial] https://developers.facebook.com/docs/messenger-platform/changelog
- Webhooks: `messages`, `messaging_optins`, `messaging_postbacks`, `messaging_reactions`, `messaging_referrals`, `messaging_seen`, `message_edit` (desde 2025-09-10), `comments`, `live_comments`.
- Cambio de webhook: el adjunto `share` de publicaciones compartidas se retira gradualmente desde 2026-04-27; usar `ig_post`.
- API de moderacion de conversaciones: bloquear/desbloquear y mandar a spam (desde 2025-10-21).
- Media de DM: las URL son CDN con caducidad; descargar al recibir (mismo problema que #8583 de Chatwoot).

### 2.4 Comentarios, menciones y respuestas privadas

Fuente: https://developers.facebook.com/docs/instagram-platform/private-replies [oficial]

- Respuesta privada a un comentario: `POST .../<IG_ID>/messages` con `recipient.comment_id`. Solo **dentro de 7 dias** del comentario; **un solo mensaje por comentarista**; seguimiento solo si el usuario responde, dentro de 24 h. En Live, solo mientras dura la transmision.
- Permisos: `instagram_business_basic` + `instagram_business_manage_comments` (Instagram Login); en Facebook Login ademas `instagram_manage_messages`.
- Menciones en historias: llegan como mensaje (Chatwoot lo trata, issue #6473). Detalle del webhook de menciones no leido en esta pasada.

### 2.5 Limites de tasa

Fuente: https://developers.facebook.com/documentation/business-messaging/messenger-platform/overview/rate-limiting [oficial, actualizada 2026-03-23 segun busqueda]

- Send API por cuenta profesional: **300/s** texto, enlace, reaccion, sticker; **10/s** audio y video.
- Conversations API: 2/s.
- Respuestas privadas: 750/hora (publicaciones y reels); 100/s en Live.
- Hay quien cita 100/s para el camino de Instagram Login [tercero]; no confirmado. Usar 100/s como techo prudente.
- Demasiados mensajes a un mismo hilo pueden limitarse (sin umbral publicado).

## 3. Messenger Platform

Fuente base: https://developers.facebook.com/docs/messenger-platform/overview [oficial]

- Permiso: `pages_messaging` (via Facebook Login for Business), depende de `business_management` (mencionarlo en App Review). El usuario que pide el token de Pagina debe poder hacer las tareas `MESSAGING` y `MODERATE`.
- Acceso estandar: usuarios con rol. Avanzado: App Review. **App Review no hace falta para tu propia Pagina.** Business Verification si usuarios sin rol usan la app.
- Ventana: 24 h; tras anuncio Click-to-Messenger hasta 7 dias; ventana de control de hilo de 24 h ampliable a 30 dias para anuncios (desde 2025-07-22).
- Etiquetas: `CONFIRMED_EVENT_UPDATE`, `ACCOUNT_UPDATE`, `POST_PURCHASE_UPDATE` **dejaron de funcionar el 2026-04-27**; migrar a plantillas utility (con parametros nombrados desde 2026-03-06, imagenes desde 2025-09-29) o Marketing Messages API. `HUMAN_AGENT` (7 dias): descrito por terceros y por la referencia de Send API para Instagram; la pagina oficial de etiquetas de Messenger **no se pudo leer** (la referencia devolvio solo navegacion). Tratar como vigente pero verificar en la app de prueba. [tercero] https://singhamandeep.com/?p=1586
- **Handover Protocol**: Meta ya no lo soporta en Instagram (2025-10-23); Conversation Routing lo reemplaza y es "mayormente compatible". Para una bandeja propia: la app es propietaria del hilo; el bot (n8n/IA) puede ser app secundaria. `is_owner` en Conversations API desde 2025-10-13. [oficial] https://developers.facebook.com/docs/messenger-platform/conversation-routing
- Limites (por Pagina): 300/s texto y similares, 10/s audio y video, Conversations API 2/s, tope general 200 llamadas por 24 h por usuario comprometido; respuestas privadas a comentarios de IG 750/h.
- Novedades 2026: Calling API de Messenger disponible con `pages_messaging` (2026-02-11); datos de citas y compartidos en webhooks.
- Estado 2025-2026: la plataforma sigue activa con deprecaciones puntuales (etiquetas, handover, `share`). No se encontro anuncio de cierre.

## 4. Lo comun y la multi-tenencia de Hatch

### 4.1 Una app de Meta para los tres canales (posible: si)

- Una app tipo Business puede llevar WhatsApp, Instagram y Messenger como casos de uso/productos. Un solo `app_id`/`app_secret`, un solo endpoint de webhook con tres `object` (`whatsapp_business_account`, `instagram`, `page`) que se enrutan por el campo `object`. [razon: documentacion de webhooks de cada producto; no hay una pagina unica que lo afirme, sin cita directa]
- Dos tipos de inicio de sesion distintos: Embedded Signup (FB Login for Business + SDK JS) para WhatsApp; OAuth de Instagram Login para IG; Facebook Login for Business para Paginas.
- Business Verification: unica por portafolio de Hatch, necesaria antes de acceso avanzado en cualquiera de los tres. Documentos y plazo: la pagina oficial no los lista (sin dato). Costo US$0. Solo un administrador del negocio puede terminarla. [oficial] https://developers.facebook.com/docs/development/release/business-verification
- Secreto de la app compartido entre todos los clientes: una fuga afecta a todos. Guardar en variable de entorno, nunca en BD.

### 4.2 Modelos de multi-tenencia

| Modelo | Como | Pros | Contras | Costo | Veredicto |
|---|---|---|---|---|---|
| A. **Una app de Hatch** (Tech Provider) con Embedded Signup y OAuth por cliente | Un webhook, tokens por cliente guardados cifrados | Alta del cliente en minutos con un boton; una sola revision; coexistencia posible; actualizar una vez para todos | Hatch carga la responsabilidad de la app; limite de 10 altas/semana hasta verificar a 200; si Meta suspende la app, caen todos los clientes; tope de limites compartidos? No: limites de envio van por portafolio del cliente | US$0 Meta; ~horas de revision | **Recomendado a partir del 3er cliente** |
| B. **App por cliente** (en el portafolio del cliente) | Hatch es admin; token del sistema del cliente | Aislamiento total; sin App Review para cuentas propias; sin responsabilidad de plataforma; el cliente es dueno | Una app y un webhook por cliente; sin Embedded Signup; **no sirve para coexistencia**; mas trabajo de alta manual (~1-2 h por cliente) | US$0 | Bueno para 1-2 clientes pilotos (gardenia, cimejal) |
| C. BSP (Twilio, 360dialog) | API del BSP | Sin app review propia; soporte | Sobrecosto (Twilio US$0.005/msg; 360dialog EUR49/numero/mes segun estudio previo [oficial]); no cubre IG/Messenger igual | US$10-55/mes por cliente | Plan B solo para WhatsApp |

- Mi recomendacion: **empezar en B** con cimejal y gardenia (sin esperar revision) y **tramitar A en paralelo** (Business Verification + App Review de Tech Provider) porque su espera no consume horas de trabajo. Coexistencia exige A o BSP, asi que si un cliente la pide (Gardenia: "proveedor de coexistencia por elegir"), A es el camino.
- Riesgo operativo de A: Meta puede revocar o limitar la app; mitigacion: cada cliente conserva su portafolio y sus numeros; se pueden migrar a otro Tech Provider.
- Costos de Meta para Hatch: US$0 por app, verificacion, revision y Tech Provider. El cliente paga mensajes. Los costos de Hatch son los de infraestructura.

## 5. Como lo ha hecho otra gente

### 5.1 Chatwoot (canal por tabla)

Fuente: codigo en https://github.com/chatwoot/chatwoot (38,539 estrellas, licencia NOASSERTION por el modelo de codigo mixto con carpeta enterprise, ultima version v4.19.1 del 2026-10-24) [codigo]

- Un modelo por canal en `app/models/channel/`: `whatsapp.rb`, `instagram.rb`, `facebook_page.rb` (ademas email, sms, telegram, line, tiktok, twitter_profile, web_widget, api). Cada uno incluye `Channelable` (relacion 1:1 con `Inbox`) y `Reauthorizable` (marca la cuenta como "requiere reautorizar" tras errores).
- `Channel::Whatsapp`: tabla `channel_whatsapp` con `phone_number` unico, `provider` (`default` = 360dialog, `whatsapp_cloud`), `provider_config` jsonb, `business_management_token` cifrado, `message_templates` jsonb + fecha de sincronizacion, `phone_number_health` jsonb. Crea webhooks al crear (`setup_webhooks`) y los desmonta al borrar. Servicios en `app/services/whatsapp/`: `embedded_signup_service`, `token_exchange_service`, `incoming_message_whatsapp_cloud_service`, `message_dedup_lock`, `media_upload_service`, `health_service`, `user_id_rotation_service`, `identifier_sync_service`, `identity_source_id_orderer`, `phone_normalizers`, `send_on_whatsapp_service`. Nombres de `user_id_rotation` e `identity_source_id_orderer` muestran que ya manejan BSUID.
- `Channel::Instagram`: `instagram_id` unico, `access_token` cifrado, `expires_at`; suscribe `messages message_reactions messaging_seen` a `subscribed_apps`; servicios `refresh_oauth_token_service`, `read_status_service`, `send_on_instagram_service`.
- `Channel::FacebookPage`: `page_id` + `page_access_token` y `user_access_token` cifrados; suscribe `messages message_deliveries message_echoes message_reads standby messaging_handovers messaging_postbacks` (aun incluye `messaging_handovers`, por lo que su suscripcion no esta al dia con Conversation Routing).
- Contacto por canal: `ContactInbox(source_id = id externo)` -> contacto; es el mismo patron que propongo (identidad por canal).
- Hilos de problemas comunes (todos [foro/codigo]):
  - "WhatsApp Cloud API Issues" #11725 (36 comentarios, abierto) https://github.com/chatwoot/chatwoot/issues/11725
  - Mensajes entrantes perdidos o con horas de retraso en v4.10.1 autoalojado #13556; Chatwoot no recibe mensajes de WhatsApp Cloud #13097 -> cola, reintentos y `ActionCable` mal dimensionados.
  - Error 131053 (HTTP 429) al enviar medios por limitacion de ASN en el proxy #13540 -> subir medios con `media_id` en vez de URL.
  - Instagram: mensajes no enviados #8930, retraso de mensajes #9728, nombre y foto de perfil #8878, imagenes por URL CDN #8512.
  - Coexistencia aun en PRs abiertos: #12149, #15695 (QR), #15713 (historial).
- Leccion: Chatwoot tarda en convergir con cambios de Meta; no copiar su codigo (Ruby, licencia mixta), copiar su **decomposicion** y sus listas de eventos.

### 5.2 Librerias Python

| Libreria | Estrellas | Licencia | Ultima version / push | Cubre | Veredicto |
|---|---|---|---|---|---|
| **pywa** https://github.com/david-lev/pywa | 599 | MIT | 4.5.0 (2026-09-24), push 2026-10-26 | WhatsApp Cloud: mensajes, webhooks, plantillas, Flows, llamadas, async, FastAPI/Flask; `pywa[server]` | La mas viva. Python >= 3.10. Verificar soporte BSUID y coexistencia (la busqueda de codigo da 42 coincidencias con "bsuid" y 3 con "coexistence"); es dependencia opcional, no obligatoria |
| heyoo https://github.com/Neurotech-HQ/heyoo | 511 | MIT | 0.1.2, ultima release v0.4 de 2024-03; push 2025-01-17 | Cliente basico | Abandonada; descartar |
| whatsapp-python (filipporomani) | 161 | AGPL-3.0 | push 2026-05-11 | Cliente | AGPL: incompatible con un producto cerrado; descartar |
| python-whatsapp-bot, otros | <= 33 | MIT | varios | Ejemplos | Sin valor |

- Instagram y Messenger: **no hay libreria Python mantenida y popular** encontrada en esta pasada (sin dato). Son llamadas REST simples a `graph.instagram.com` / `graph.facebook.com`; mas barato escribir un cliente `httpx` fino de ~150 lineas que depender de una libreria.
- Recomendacion: **cliente propio fino con `httpx`** compartido por los tres canales (`djangom.meta`), usando pywa solo como referencia de payloads y, si conviene, para parsear tipos. Razon: el contrato cambia cada trimestre y un cliente de 150 lineas con pruebas se actualiza en una tarde; una dependencia externa agrega retraso (heyoo ya murio).

## 6. Arquitectura propuesta y horas

### 6.1 Nucleo compartido `djangom.meta` (no canal; lo usan los tres)

Piezas:
- Modelo `AppMeta` (app_id, secreto por ajuste/entorno, version de Graph pineada, `config_id` de Embedded Signup) y `CuentaMeta` (cliente, tipo `whatsapp|instagram|messenger`, id externo, token cifrado, `expira_en`, estado `activa|requiere_reautorizar`).
- Endpoint de webhook unico: GET de verificacion; POST con **HMAC-SHA256 sobre el cuerpo crudo** (`X-Hub-Signature-256`), responder 200 en < pocos segundos, guardar el evento crudo en `EventoMeta(object, id_evento, payload, estado)` con unicidad por id y procesar en segundo plano (el estudio de Chatwoot muestra perdida de mensajes cuando se procesa en linea). Enrutar por `object`.
- Cliente Graph `httpx` con version pineada, mapeo de errores (190 token, 80002 limite, 131xxx WhatsApp), reintento con espera, adaptador de medios que descarga y guarda en `adjuntos` de inmediato.
- Embedded Signup v4 (JS SDK + intercambio de `code` por business token + suscripcion de webhooks + registro de numero), OAuth de Instagram Login, Facebook Login for Business para Paginas.
- Tarea periodica: renovar tokens de IG (< 60 d), revisar salud de numeros y plantillas, detectar `PARTNER_REMOVED`/`account_update`.
- Pruebas con payloads reales (herramienta de prueba de webhooks del dashboard de la app).
- Tramites no tecnicos: Business Verification, App Review (videos, politica de privacidad, 2FA del business manager), Access Verification. **Horas de trabajo**: ~6-8 h (grabar videos, preparar ajustes y revisar rechazos); la espera de Meta es calendario, no horas.

### 6.2 Horas sobre un `djangom.bandeja` ya existente (conversacion, mensaje, contacto, asignacion)

El nucleo de bandeja debe ofrecer un contrato de canal: `identidad externa`, `recibir(evento)`, `enviar(mensaje)`, `ventana_hasta`, `estado_entrega`, `adjuntos`. Si no existe, anadir ~6-10 h al plan de bandeja.

| Pieza | Horas | Notas |
|---|---|---|
| `djangom.meta` (app, webhook, firma, eventos, cliente Graph, tokens, tareas) | ~14-18 h | Sin Embedded Signup |
| Embedded Signup v4 + OAuth IG + FB Login + pantalla de alta de canal | ~10-14 h | Dos dias de trabajo conjunto con depuracion de SDK |
| Tramites de Meta (BV, App Review, videos) | ~6-8 h | Mas espera calendario |
| **Subtotal nucleo Meta** | **~30-40 h** | |
| `canal_whatsapp` | ~32-44 h | Envio texto y medios, plantillas (sincronizacion, creacion basica, envio con variables), ventana de 24 h, estados con regla de no-retroceso, descarga de medios, BSUID/identidad, consentimiento por categoria, coexistencia (echoes, historial, estado de app), calidad y limites de numero. Sin llamadas |
| `canal_instagram` | ~18-26 h | Login y renovacion de token, DM (texto, medios, IG share, reacciones), 24 h + 7 d, comentarios + respuesta privada, mencion en historia, `message_edit` |
| `canal_messenger` | ~12-18 h | Token de Pagina, webhooks, envio, plantillas utility en lugar de etiquetas, etiqueta HUMAN_AGENT, Conversation Routing minimo |
| **Subtotal canales** | **~62-88 h** | |
| Pruebas E2E con cuentas de prueba, documentacion, observabilidad | ~10-14 h | |
| **Total** | **~102-142 h** | WhatsApp solo con nucleo: ~64-90 h |

- Estas horas **no incluyen** la bandeja misma (el estimado previo de ~85-120 h para la bandeja con WhatsApp). Si el nucleo de bandeja ya existe con un contrato de canal limpio, el calculo aplica tal cual.
- Corte por sesiones: ~4-6 h por sesion -> 20-28 sesiones. Orden sugerido: nucleo Meta + WhatsApp (sesiones 1-12), Instagram (13-18), Messenger (19-22), pruebas (23+).
- Referencia etiquetada de un dev humano solo: ~1.8-2.5x esas cifras [estimacion propia, no medida].

## 7. Riesgos

- Cifras de Mexico sin verificar (rango 0.038-0.046 marketing); un cambio de plantilla utility -> marketing sube el costo ~4-5x.
- BSUID: sin soporte, se pierden mensajes de usuarios con username. Mitigacion: identidad por canal desde el dia 1.
- Coexistencia no confirmada para Mexico; desvincula WhatsApp Web y companeros; sin llamadas.
- Aprobacion de la app de Hatch: plazo y causas de rechazo sin dato fiable; si se rechaza, la ruta B (app por cliente) sigue disponible.
- Token de Instagram vencido sin renovar: reautorizacion manual del cliente.
- Dependencia de documentacion de Meta que se mueve (`/docs/...` -> `/documentation/business-messaging/...`; enlaces rotos) y de cambios trimestrales.
- No verificado en esta pasada: etiqueta `HUMAN_AGENT` en la pagina oficial de Messenger; firma `X-Hub-Signature-256` en pagina oficial; limite de mensajes por segundo de WhatsApp; costo/plazo de Business Verification; documentos aceptados para persona moral mexicana.

## 8. Tabla resumen

| punto | posible | recomendacion | costo unico | costo mensual | horas |
|---|---|---|---|---|---|
| WhatsApp Cloud API (envio, plantillas, ventana) | si | Cliente propio `httpx`, modulo `canal_whatsapp` | US$0 | marketing ~US$0.04-0.046/msg, utility ~US$0.0085-0.0098 (sin verificar) | ~32-44 h |
| Coexistencia con app WhatsApp Business | con condiciones (Tech Provider o BSP; Mexico sin confirmar) | Solo con app de Hatch (modelo A) | US$0 | 0 | incluido en el anterior |
| Instagram DM + comentarios | con condiciones (profesional, acceso avanzado para cuentas ajenas, no inicia conversacion) | Instagram Login, token 60 d con renovacion | US$0 | 0 | ~18-26 h |
| Messenger | si (sin etiquetas muertas; usar plantillas utility) | `canal_messenger` simple | US$0 | 0 | ~12-18 h |
| Una app de Meta para los tres | si | Sola app, webhook unico enrutado por `object` | US$0 | 0 | ~30-40 h (nucleo Meta) |
| Multi-cliente: app de Hatch con Embedded Signup | con condiciones (BV + App Review + Tech Provider; 10 altas/semana al inicio, 200 verificada) | Empezar con app por cliente, tramitar la de Hatch en paralelo | US$0 | 0 (cliente paga mensajes) | ~6-8 h de tramite |
| Llamadas WhatsApp | con condiciones (no en coexistencia, requiere VoIP) | Fuera de v1; registrar evento | US$0 | cobro por minuto, sin dato Mexico | fuera de alcance |
| Libreria Python | si | Cliente propio; pywa solo de referencia; heyoo/AGPL descartadas | US$0 | 0 | incluido |
| **Total** | | | **US$0** | **solo mensajes de WhatsApp** | **~102-142 h** |

Lo que no se hizo ni reviso: tarifa oficial de Mexico (CSV), pagina oficial de firma de webhooks, pagina oficial de etiquetas de Messenger, tiempos reales de App Review, soporte BSUID/coexistencia en el codigo de pywa. Riesgo: las cifras de precio y el estado de pywa pueden moverse el dia de cotizar.
