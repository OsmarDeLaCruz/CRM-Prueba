"""Canal de Telegram para djangom.bandeja: Bot API con `httpx` propio. En incubación, sin proyecto de origen.

App de Django (`djangom.canal_telegram`, label `djangom_canal_telegram`); contrato en docs/plataforma.md. Nada de
`python-telegram-bot`: es GPL.

    INSTALLED_APPS = [..., "djangom.bandeja", "djangom.canal_telegram"]     # uv add "djangom[telegram] @ git+…"
    DJANGOM = {
        "BANDEJA_CREDENCIALES": {"mi_bot": {"token": "...", "secreto_webhook": "..."}},
        "TELEGRAM_URL_BASE": "https://crm.ejemplo.mx",
        "ADJUNTOS_MODELOS": ["djangom_bandeja.mensaje"],
    }

La bandeja se crea con `bandeja.crear_bandeja` (canal «telegram», credencial «mi_bot») y su webhook se pone con
`canal_telegram.configurar_webhook`. El webhook es el genérico de `bandeja`; lo autentica el secreto, en tiempo constante.

Lo que Telegram no permite, declarado en `capacidades`: un bot no le escribe primero a nadie, no hay plantillas ni ventana
de horas, y no hay acuses de entrega ni de lectura: un saliente llega hasta «enviado». Solo chats privados: un grupo o un
canal se ignora y queda en el registro (`logger` de este paquete). Business Bot, grupos y botones quedan fuera.

El token va en la URL de la Bot API, y httpx escribe la URL en su log INFO y en sus excepciones: por eso el cliente trabaja
con una marca en la ruta y solo el transporte pone el token (`cliente`). Los medios se bajan al recibir, por `getFile`, y
ni la URL ni el `file_path` se guardan: en la base queda el `file_id`.

`clave_envio` no se le puede dar a Telegram: la Bot API no tiene llave de idempotencia. Lo que sí se hace es no repetir
solo lo incierto: si la llamada se corta después de conectar, o el primer intento murió a media llamada, el mensaje queda
fallido con el aviso de que pudo haber llegado, y lo decide una persona con `bandeja.reintentar`, que sí puede duplicarlo.
Quedan dos huecos que pueden duplicar sin que nadie lo decida: un 5xx se reintenta solo, y un proceso que muere después de
un intento fallido no se distingue de un reintento normal.

Bloqueos: `EstadoDeChat` guarda que la persona bloqueó el bot (`my_chat_member`, o un 403 al enviar) o borró su cuenta. Con
eso `ventana` queda cerrada hasta que vuelva a escribir o lo desbloquee; se lee en `canal_telegram.chats`.

Una edición entra como mensaje nuevo que responde al original y empieza con «[Editado]»: el núcleo no cambia un mensaje ya
recibido, y así se conservan las dos versiones. Cuenta como no leído y le llega al bot como cualquier entrante.

Ajustes (`DJANGOM`): TELEGRAM_URL_BASE, y BANDEJA_CREDENCIALES con `token` y `secreto_webhook` (1-256 caracteres de A-Z,
a-z, 0-9, _ y -). Audio y video, notas de voz incluidas, pasan por `djangom.adjuntos`: el CRM agrega sus extensiones (`ogg`,
`mp3`, `mp4`, `webm`) a ADJUNTOS_EXTENSIONES. Lo que no se admite, como un sticker animado `.tgs`, que `djangom.adjuntos.firmas`
no reconoce, queda con la fila «rechazada» y su motivo, y el mensaje se conserva.
"""
