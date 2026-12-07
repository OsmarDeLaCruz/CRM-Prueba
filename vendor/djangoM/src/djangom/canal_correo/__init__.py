"""Canal de correo sobre `djangom.bandeja`: una dirección dedicada con inbound de Resend, hilos y rebotes. En incubación.

Contrato en docs/plataforma.md (fila `canal_correo`). Sin proyecto de origen. IMAP, Gmail y Graph quedan fuera.

    uv add "djangom[correo] @ git+…"
    INSTALLED_APPS = [..., "djangom.bandeja", "djangom.canal_correo"]
    DJANGOM = {"BANDEJA_CREDENCIALES": {"correo-ventas": {"api_key": "re_…", "secreto_webhook": "whsec_…"}}}

    bandeja.crear_bandeja(nombre="Ventas", canal="correo", credencial="correo-ventas",
                          config={"direccion": "ventas@correo.ejemplo.mx", "nombre_remitente": "Ventas"})

En Resend, un webhook por bandeja hacia `<montaje>/webhook/<clave>/` con `email.received`, `email.sent`,
`email.delivered`, `email.bounced`, `email.complained`, `email.failed` y `email.suppressed`. La llave de API necesita
acceso completo: con «sending access» no se pueden leer los correos recibidos.

Entrada: el webhook de Resend solo trae metadatos. `verificar_webhook` revisa la firma Svix (con su tolerancia de tiempo
contra repetición) y `normalizar` lee el correo por la API; `AnymailInboundMessage` lo interpreta. No se usa
`ResendInboundWebhookView` de Anymail: lee el correo dentro de la petición del webhook, sin timeout y con todos los
adjuntos en memoria, y la bandeja guarda el crudo, responde 200 y procesa después.

Como los webhooks de Resend son por cuenta, cada bandeja descarta lo que no va dirigido a su `direccion`.

Autenticación: un correo solo se liga al contacto de su dirección si la autenticación pasa. El criterio está en
`cabeceras.motivo_sin_autenticar`, y la fuente es lo que calcula el servidor receptor de Resend, nunca una cabecera del correo.
El remitente sale del MIME y Resend autentica su `from`: si no son la misma dirección, o falta el campo, tampoco pasa.
Si no pasa, entra con otra identidad (`sin-autenticar:<dirección>`): sin contacto, sin bot, sin `bandeja.mensaje_recibido` y sin
respuesta de ningún agente, solo de una persona. Un `In-Reply-To` o `References` a un hilo existente no lo mete ahí: abre o
sigue su propia conversación en revisión, y la cita queda como pista en `cita_conversacion`. `canal_correo.por_revisar` da el
motivo y `canal_correo.ligar_conversacion`, solo de personas, le da una identidad propia con ese contacto
(`ligada:<conversación>:<dirección>`). Ligar una no vale para las siguientes ni toca la identidad real: lo revisado es ese correo,
y el que falsifica escribe la misma dirección. Un correo autenticado no hereda ese contacto ni entra a esa conversación.

Hilos (`hilos.py`): `In-Reply-To` y `References` contra lo conocido de la bandeja, siempre de la misma identidad. Si cita
algo desconocido, conversación nueva. Sin cabeceras de respuesta, un «Re:» con el mismo asunto del mismo remitente dentro
de DJANGOM["CORREO_HILO_ASUNTO_DIAS"] (14), si apunta a una sola conversación.

Lo que no abre conversación ni despierta al bot queda en `CorreoIgnorado` con su motivo: autorrespuestas, listas, rebotes
que llegan como correo, la dirección propia y, si el CRM lo pide, lo que falla DMARC (DJANGOM["CORREO_RECHAZAR_DMARC"], False:
por defecto va a revisión, para que un correo mal configurado no se pierda).

Cuerpo: `Mensaje.cuerpo` es texto plano, el del correo si lo trae. El HTML sale de `saneo.html_seguro` (lista blanca, sin
imágenes remotas) y se guarda en `CorreoDeMensaje`; `servicios.html_para_mostrar` cambia los `cid:` por la descarga
protegida de `djangom.adjuntos`. Quien lo pinte lo mete en un `<iframe sandbox>`. Todo es texto contaminado.

Salida: `Message-ID` propio a partir de `Mensaje.clave_envio`, `Idempotency-Key` con la misma clave, y `In-Reply-To` y
`References` del hilo. Lo que manda un bot lleva `Auto-Submitted: auto-replied`, y más de DJANGOM["CORREO_BOT_TOPE_HORA"]
(10) respuestas de bot por hora en una conversación se cortan: una autorrespuesta sin cabeceras no arma un bucle.

Rebote duro, queja o supresión de Resend agregan la dirección a `Supresion`, y lo siguiente que se le mande falla sin
salir. Rebotes y quejas también quedan en `CorreoDeMensaje.incidencia`, que solo avanza como `Mensaje.estado`.

Ajustes (`DJANGOM`): CORREO_HILO_ASUNTO_DIAS, CORREO_RECHAZAR_DMARC, CORREO_BOT_TOPE_HORA, CORREO_CRUDO_MAX_MB (50),
CORREO_HTML_MAX_KB (2048), CORREO_TEXTO_MAX_KB (512), CORREO_RESEND_URL, CORREO_TIMEOUT_SEG (20).

shortcut: `normalizar` llama a Resend dentro de la transacción de `bandeja.entrada.procesar`, con el evento bloqueado y un
timeout corto; si estorba, el núcleo necesita un paso previo a la transacción.
"""
