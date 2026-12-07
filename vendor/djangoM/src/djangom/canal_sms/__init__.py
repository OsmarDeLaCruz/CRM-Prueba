"""Canal de SMS por Twilio sobre `djangom.bandeja`. En incubación.

App de Django (`djangom.canal_sms`, label `djangom_canal_sms`); contrato en docs/plataforma.md (fila `canal_sms`).
Sin proyecto de origen. Respaldo de los otros canales: cada SMS cuesta, así que el módulo pone tope y respeta las bajas.

Alta: `bandeja.crear_bandeja` con `canal="sms"`, `credencial` y `config`:

    config = {"numero": "+15551234567"}            # o {"servicio_mensajeria": "MG..."}; uno de los dos
    config = {..., "url_publica": "https://crm.example.com", "tope_diario": 5}

Los secretos van en DJANGOM["BANDEJA_CREDENCIALES"]: {"twilio": {"account_sid": "AC...", "auth_token": "..."}}.
En la consola de Twilio, el webhook de mensajes entrantes es la URL de la bandeja (`bandeja.bandeja` la devuelve en
`webhook`); el mismo URL recibe los estados, porque se manda como StatusCallback.

Detrás de un proxy la firma de Twilio cubre el URL público, no el interno: `config["url_publica"]` o
DJANGOM["CANAL_SMS_URL_PUBLICA"] (solo origen: esquema y host) lo reemplaza; sin él se usa el que ve Django.

Ajustes (`DJANGOM`): CANAL_SMS_URL_PUBLICA, CANAL_SMS_TOPE_DIARIO (5 SMS por conversación y día local; None, sin tope; la
config de la bandeja manda), CANAL_SMS_SEGMENTOS_MAX (10), CANAL_SMS_API ("https://api.twilio.com").

Reglas: la identidad es el teléfono normalizado (`djangom.texto.telefono_con_pais`), a diferencia de otros canales. Un
STOP entrante da de baja el número y no se le vuelve a enviar hasta un START. El texto entrante llega contaminado (lo
marca `bandeja`). Sin MMS, sin voz, sin verificación de números. Cliente propio con `httpx` (extra `sms`), sin el SDK.
"""
