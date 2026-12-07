"""Bandeja multicanal: conversaciones de cualquier canal sobre una sola interfaz (`Canal`). En incubación.

App de Django (`djangom.bandeja`, label `djangom_bandeja`); contrato en docs/plataforma.md («`bandeja` y canales»).
Sin proyecto de origen. El núcleo no conoce ningún canal: cada uno es una clase que se registra en `ready()`.

    from djangom.bandeja import canales

    class MiCanal(canales.Canal):
        slug = "mi_canal"
        capacidades = canales.Capacidades(tipos={"texto": 4096}, ventana_horas=None)
        def verificar_webhook(self, request, bandeja): ...
        def normalizar(self, payload, bandeja): ...      # [EntranteNormalizado | EstadoNormalizado]
        def enviar(self, mensaje): ...                   # ResultadoEnvio
        def descargar_adjunto(self, adjunto): ...        # bytes
        def ping(self, bandeja): ...                     # Salud

    class MiConfig(AppConfig):
        def ready(self):
            canales.registrar(MiCanal)

    path("bandeja/", include("djangom.bandeja.urls"))    # pantallas de referencia, SSE y POST webhook/<clave>/

Entrada: el webhook verifica, guarda el crudo (`EventoEntrante`, único por bandeja e id de evento), responde 200 y
procesa después (`entrada.procesar`). Un canal con webhook propio (`meta`) llama a `entrada.recibir`. El contacto nunca
se ata por teléfono: la llave es `IdentidadDeCanal` (bandeja, id externo), y se liga a `contactos` solo si empata con
exactamente uno (`entrada.empatar`, o DJANGOM["BANDEJA_EMPATAR"]).

Salida: todo saliente nace `en_cola` y lo manda `salida.enviar` fuera de cualquier transacción, con reintentos. Los
acuses solo avanzan (`salida.avanzar`). Lo atascado lo recoge `mantenimiento.barrer` (`manage.py bandeja_barrer`, o el
periódico de Procrastinate).

Automatizaciones (opcional, `puente_bot.py`): cada entrante publica `bandeja.mensaje_recibido` en el outbox, que leen
las reglas de disparador «mensaje», y si la bandeja tiene `bot_id` el bot contesta por el canal.

El texto de terceros (mensajes, nombres visibles) sale de las lecturas con `contexto.contaminar()`.

Ajustes (`DJANGOM`): BANDEJA_NOMBRE, BANDEJA_EN_LINEA (por defecto, en línea salvo en Postgres), BANDEJA_CREDENCIALES
({credencial: {...}} o función(bandeja) → dict: los secretos no van en la base), BANDEJA_EMPATAR,
BANDEJA_WEBHOOK_MAX_KB (1024), BANDEJA_SALIDA_INTENTOS (6), BANDEJA_ENTRADA_INTENTOS (6), BANDEJA_ADJUNTO_INTENTOS (5),
BANDEJA_SSE (True), BANDEJA_SSE_SEGUNDOS (2), BANDEJA_SSE_MAX_SEGUNDOS (55), BANDEJA_SONDEO_SEGUNDOS (15),
BANDEJA_RETENCION_DIAS (30), BANDEJA_CRON ("* * * * *"), BANDEJA_VAPID_PUBLICA, BANDEJA_VAPID_PRIVADA, BANDEJA_VAPID_SUB,
BANDEJA_PUSH_EMISOR. Web Push es el extra `push` (pywebpush, MPL-2.0). Los adjuntos pasan por `djangom.adjuntos`: el CRM
agrega "djangom_bandeja.mensaje" a ADJUNTOS_MODELOS y las extensiones que su canal reciba a ADJUNTOS_EXTENSIONES (de
fábrica no trae audio ni video; una nota de voz de WhatsApp o Telegram pide `ogg`).
"""
