"""Núcleo común de Meta, sin interfaz: un webhook único enrutado por `object`, cliente de Graph y tokens cifrados. Lo usan
los canales (hoy `djangom.canal_whatsapp` y `djangom.canal_instagram`). Estado: en incubación; sin proyecto de origen.

Una app de Meta por cliente, en los ajustes del CRM. Ese camino no cambia. Con la app como Tech Provider hay además alta
con un botón, apagada por defecto (META_EMBEDDED_SIGNUP): ver `djangom.meta.alta`.

    INSTALLED_APPS = [..., "djangom.bandeja", "djangom.meta", "djangom.canal_whatsapp"]
    path("meta/", include("djangom.meta.urls"))  # el webhook queda en meta/webhook/
    DJANGOM = {
        "META_APP_ID": "...",
        "META_APP_SECRET": env("META_APP_SECRET"),       # firma del webhook
        "META_VERIFY_TOKEN": env("META_VERIFY_TOKEN"),   # handshake del webhook
        "META_LLAVES_TOKENS": [env("META_LLAVE")],       # Fernet; la primera cifra, todas descifran
        "META_GRAPH_VERSION": "v26.0",
    }

Otros ajustes: META_GRAPH_INTENTOS (3), META_GRAPH_ESPERA_MAX (5 s, dentro del proceso), META_GRAPH_TRANSPORTE (para
pruebas), META_WEBHOOK_MAX_KB (3072), META_SECRETOS_WEBHOOK (otros secretos que firman), META_RENOVAR_DIAS (7),
META_RETENCION_DIAS (30), META_HOSTS_MEDIOS, META_CRON.

Comprobado en la documentación oficial el 2026-11-04 (developers.facebook.com):
- `docs/graph-api/changelog/versions`: la última versión en la tabla es v26.0 (29 de julio de 2026), sin fecha de
  caducidad. Algunos ejemplos de la documentación de WhatsApp ya dicen v27.0, sin fila en esa tabla: por eso la versión
  es un ajuste y sigue en v26.0.
- `docs/graph-api/webhooks/getting-started`: `hub.mode`, `hub.verify_token`, `hub.challenge` y `X-Hub-Signature-256`
  como `sha256=<hmac>` del cuerpo con el secreto de la app.
- `documentation/business-messaging/whatsapp/webhooks/overview`: hasta 3 MB; lo que no responde 200 se reintenta hasta
  por 7 días, con frecuencia decreciente.
- `documentation/business-messaging/whatsapp/support/error-codes`: 190 token, 4 / 80007 / 130429 / 131056 límites de
  tasa, 1 / 2 / 131000 / 131016 / 131057 / 133004 transitorios.
- `documentation/business-messaging/whatsapp/access-tokens` y `docs/facebook-login/guides/access-tokens/get-long-lived`:
  el token de usuario de sistema se genera a mano y puede no vencer: no hay intercambio documentado en esas páginas, así
  que su renovación es `manual` y solo avisa. `fb_exchange_token` es de tokens de usuario.
"""
