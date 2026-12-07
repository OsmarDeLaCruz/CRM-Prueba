"""Modelos de djangom.automatizaciones: las reglas, cada disparo con sus pasos, la marca de avance del outbox y los
bots de la fase G (bot, conocimiento, conversación y sus mensajes)."""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone


class TipoDisparador(models.TextChoices):
    EVENTO = "evento", "Evento del CRM"
    # Mensaje entrante (fase G): un mensaje de una conversación con un bot (`automatizaciones.mensaje_recibido`).
    PROGRAMADO = "programado", "Programado"
    FECHA = "fecha", "Fecha relativa"
    WEBHOOK = "webhook", "Webhook entrante"
    MENSAJE = "mensaje", "Mensaje entrante"


class Regla(models.Model):
    """«Cuando pase X, haz Y». Corre como `cuenta` (una cuenta de servicio) por la vía «automatizacion»: pasa por el
    permiso de su rol y por el alcance de agentes. Sin cuenta de servicio no se activa."""

    nombre = models.CharField(max_length=120)
    activa = models.BooleanField(default=False)
    # Solo los eventos desde la activación la disparan: activar no repasa lo viejo del outbox.
    activa_desde = models.DateTimeField(null=True, blank=True)
    disparador_tipo = models.CharField(max_length=15, choices=TipoDisparador.choices, default=TipoDisparador.EVENTO)
    disparador_config = models.JSONField(default=dict, blank=True)
    condiciones = models.JSONField(default=dict, blank=True)
    pasos = models.JSONField(default=list, blank=True)
    cuenta = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    version = models.PositiveIntegerField(default=1)
    se_dispara_con_lo_propio = models.BooleanField(default=False)
    # Fase F: nombre del @flujo que la representa (pasos vacío). Disparador, condiciones y cuenta salen del código.
    flujo = models.CharField(max_length=120, blank=True, default="")
    # Webhook entrante: el token de la URL se guarda solo como su sha256; el secreto de la firma HMAC tiene que
    # guardarse tal cual para poder verificarla. Ninguno sale en una acción de lectura ni en la bitácora.
    webhook_token_hash = models.CharField(max_length=64, blank=True, db_index=True)
    webhook_secreto = models.CharField(max_length=64, blank=True)
    # Webhook saliente: con este secreto se firma lo que la regla manda (X-Djangom-Firma).
    saliente_secreto = models.CharField(max_length=64, blank=True)
    # Programado: hasta qué minuto ya se revisó el cron de la regla.
    programado_hasta = models.DateTimeField(null=True, blank=True)
    creada = models.DateTimeField(default=timezone.now)
    modificada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["nombre", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["flujo"], condition=~models.Q(flujo=""), name="dm_autom_regla_flujo"),
        ]
        verbose_name = "regla de automatización"
        verbose_name_plural = "reglas de automatización"

    def __str__(self):
        return self.nombre


class Estado(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    CORRIENDO = "corriendo", "Corriendo"
    ESPERANDO = "esperando", "Esperando"  # fase C
    APROBACION = "aprobacion", "En aprobación"  # fase C
    HECHA = "hecha", "Hecha"
    FALLIDA = "fallida", "Fallida"
    CANCELADA = "cancelada", "Cancelada"


class EjecucionDeRegla(models.Model):
    """Un disparo de una regla. Única por (regla, clave_disparo): el mismo evento nunca dispara dos veces la misma
    regla. `variables` guarda lo que leen los pasos (`evento`, `pasos`) para reintentar o reanudar sin el disparo."""

    regla = models.ForeignKey(Regla, on_delete=models.CASCADE, related_name="ejecuciones")
    version_regla = models.PositiveIntegerField(default=1)
    clave_disparo = models.CharField(max_length=120)
    evento = models.ForeignKey(
        "djangom_acciones.Evento", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # 1 si la disparó una persona; n + 1 si la disparó un evento de una ejecución de profundidad n.
    profundidad = models.PositiveSmallIntegerField(default=1)
    estado = models.CharField(max_length=15, choices=Estado.choices, default=Estado.PENDIENTE)
    # Ya leyó texto de terceros (el cuerpo de un webhook, la respuesta de uno saliente): sus pasos corren con el
    # contexto contaminado y cada Ejecucion de acción lo anota.
    contaminada = models.BooleanField(default=False)
    paso_actual = models.PositiveSmallIntegerField(default=0)
    variables = models.JSONField(default=dict, blank=True)
    reanudar_en = models.DateTimeField(null=True, blank=True)  # fase C: esperas y aprobaciones
    intentos = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)
    creada = models.DateTimeField(default=timezone.now)
    iniciada = models.DateTimeField(null=True, blank=True)
    terminada = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-creada", "-pk"]
        verbose_name = "ejecución de regla"
        verbose_name_plural = "ejecuciones de reglas"
        constraints = [
            models.UniqueConstraint(fields=["regla", "clave_disparo"], name="dm_automatizaciones_disparo"),
        ]
        indexes = [
            models.Index(fields=["estado", "reanudar_en"], name="dm_autom_estado"),
            models.Index(fields=["regla", "creada"], name="dm_autom_regla"),
            # El historial va en el orden de Meta (-creada, -pk), solo o con estado y mes: sin estos índices cada
            # página ordenaba la tabla entera. Banco de carga 2026-10-31, 90 mil ejecuciones: historial 31 ms de
            # SQL en local (seq scan + sort) y p50 1.4 s en el VPS.
            models.Index(fields=["-creada", "-id"], name="dm_autom_historial"),
            models.Index(fields=["estado", "-creada", "-id"], name="dm_autom_estado_creada"),
        ]

    def __str__(self):
        return f"{self.regla} #{self.pk} ({self.get_estado_display()})"


class PasoEjecutado(models.Model):
    """Cada paso corrido, también el que falló. `accion_ejecucion` es la Ejecucion del ejecutor cuando fue acción."""

    ejecucion = models.ForeignKey(EjecucionDeRegla, on_delete=models.CASCADE, related_name="pasos_ejecutados")
    orden = models.PositiveSmallIntegerField()
    tipo = models.CharField(max_length=20)
    entrada = models.JSONField(default=dict, blank=True)
    salida = models.JSONField(null=True, blank=True)
    error = models.TextField(blank=True)
    accion_ejecucion = models.ForeignKey(
        "djangom_acciones.Ejecucion", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["ejecucion", "orden", "pk"]
        verbose_name = "paso ejecutado"
        verbose_name_plural = "pasos ejecutados"

    def __str__(self):
        return f"{self.ejecucion_id}.{self.orden} {self.tipo}"


class Aviso(models.Model):
    """Lo que deja un paso «notificar» para una persona: la campanita del CRM (fase E) los lee de aquí."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    titulo = models.CharField(max_length=200)
    texto = models.TextField(blank=True)
    enlace = models.CharField(max_length=500, blank=True)
    leido = models.BooleanField(default=False)
    fecha = models.DateTimeField(default=timezone.now)
    ejecucion = models.ForeignKey(
        EjecucionDeRegla, null=True, blank=True, on_delete=models.SET_NULL, related_name="avisos"
    )

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "aviso"
        verbose_name_plural = "avisos"
        indexes = [models.Index(fields=["usuario", "leido", "fecha"], name="dm_autom_aviso")]

    def __str__(self):
        return self.titulo


class EstadoAprobacion(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    APROBADA = "aprobada", "Aprobada"
    RECHAZADA = "rechazada", "Rechazada"
    CADUCADA = "caducada", "Caducada"
    # La ejecución se canceló con automatizaciones.cancelar antes de que alguien decidiera.
    CANCELADA = "cancelada", "Cancelada"


class Aprobacion(models.Model):
    """Lo que deja un paso «aprobacion»: la ejecución se detiene hasta que una de las personas de `aprobadores` decida
    o llegue `caduca_en`. Una por (ejecución, paso): reanudar tras una caída no la duplica ni vuelve a avisar."""

    ejecucion = models.ForeignKey(EjecucionDeRegla, on_delete=models.CASCADE, related_name="aprobaciones")
    orden = models.PositiveSmallIntegerField()
    aprobadores = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="+")
    titulo = models.CharField(max_length=200)
    texto = models.TextField(blank=True)
    estado = models.CharField(max_length=10, choices=EstadoAprobacion.choices, default=EstadoAprobacion.PENDIENTE)
    al_caducar = models.CharField(max_length=10, default="rechazar")
    caduca_en = models.DateTimeField()
    decidida_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decidida_en = models.DateTimeField(null=True, blank=True)
    motivo = models.TextField(blank=True)
    creada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-creada", "-pk"]
        verbose_name = "aprobación"
        verbose_name_plural = "aprobaciones"
        constraints = [
            models.UniqueConstraint(fields=["ejecucion", "orden"], name="dm_autom_aprobacion_paso"),
        ]
        indexes = [models.Index(fields=["estado", "caduca_en"], name="dm_autom_aprobacion")]

    def __str__(self):
        return self.titulo


class Avance(models.Model):
    """Hasta qué Evento del outbox leyó el procesador: una fila por lector («eventos»)."""

    lector = models.CharField(max_length=40, unique=True)
    ultimo_evento = models.BigIntegerField(default=0)
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "avance del outbox"
        verbose_name_plural = "avances del outbox"

    def __str__(self):
        return f"{self.lector}: {self.ultimo_evento}"


class ConsumoIA(models.Model):
    """Una llamada del paso «ia» a la API de Anthropic, con los tokens que reportó la respuesta (`usage`) y su costo
    estimado con AUTOMATIZACIONES_IA_PRECIOS. De aquí salen los topes por regla y día y global por día. La regla se
    queda en null si se borra: su gasto del día sigue contando para el tope global."""

    regla = models.ForeignKey(Regla, null=True, blank=True, on_delete=models.SET_NULL, related_name="consumos_ia")
    ejecucion = models.ForeignKey(
        EjecucionDeRegla, null=True, blank=True, on_delete=models.SET_NULL, related_name="consumos_ia"
    )
    dia = models.DateField()
    # Alias («rapido», «potente») y el id de modelo con el que se llamó.
    alias = models.CharField(max_length=20)
    modelo = models.CharField(max_length=80)
    tokens_entrada = models.PositiveIntegerField(default=0)
    tokens_salida = models.PositiveIntegerField(default=0)
    costo_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "consumo de IA"
        verbose_name_plural = "consumos de IA"
        indexes = [
            models.Index(fields=["dia", "regla"], name="dm_autom_consumo_ia"),
        ]

    def __str__(self):
        return f"{self.regla_id} {self.dia} {self.alias} ${self.costo_usd}"


class ModeloBot(models.TextChoices):
    RAPIDO = "rapido", "Rápido"
    POTENTE = "potente", "Potente"


class Bot(models.Model):
    """Una regla conversacional (fase G, chatbot.py): responde los mensajes de sus conversaciones con el bucle de
    djangom.agente, como su `cuenta` de servicio por la vía «automatizacion». `alcance` (formato de ACCIONES_AGENTES,
    sin `por_via`) solo angosta lo que el CRM deja a esa vía; vacío, queda el del CRM. `instrucciones` las escribe
    quien configura el bot y van al sistema; lo que escribe el cliente final nunca.

    Horario: con `horario_desde` y `horario_hasta` (y los días de `horario_dias`, 0 = lunes; vacío, todos), fuera de
    esas horas el bot no llama al modelo y contesta `mensaje_fuera_horario`. Sin horas, atiende siempre."""

    nombre = models.CharField(max_length=120)
    activo = models.BooleanField(default=False)
    cuenta = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    instrucciones = models.TextField(blank=True)
    modelo = models.CharField(max_length=10, choices=ModeloBot.choices, default=ModeloBot.RAPIDO)
    alcance = models.JSONField(null=True, blank=True)
    pasos_max = models.PositiveSmallIntegerField(default=6)
    tope_conversacion_usd = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.50"))
    tope_dia_usd = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("5"))
    # Cuántos turnos del cliente (con lo que respondió el bot) se le mandan al modelo; lo más viejo se olvida.
    memoria_turnos = models.PositiveSmallIntegerField(default=20)
    horario_dias = models.JSONField(default=list, blank=True)
    horario_desde = models.TimeField(null=True, blank=True)
    horario_hasta = models.TimeField(null=True, blank=True)
    mensaje_fuera_horario = models.TextField(blank=True)
    mensaje_traspaso = models.TextField(blank=True)
    # A quién queda asignada una conversación que pasa a humano; vacío, sin asignar (la toma quien la vea primero).
    asignar_a = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creado = models.DateTimeField(default=timezone.now)
    modificado = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["nombre", "pk"]
        verbose_name = "bot"
        verbose_name_plural = "bots"

    def __str__(self):
        return self.nombre


class TipoConocimiento(models.TextChoices):
    TEXTO = "texto", "Texto"
    PREGUNTA = "pregunta", "Pregunta frecuente"


class Conocimiento(models.Model):
    """Lo que el cliente le cuenta al bot de su negocio (horarios, precios, políticas, preguntas frecuentes). Llega al
    modelo como dato delimitado, nunca como instrucción: lo escribe el personal, pero puede venir copiado de afuera."""

    bot = models.ForeignKey(Bot, on_delete=models.CASCADE, related_name="conocimientos")
    tipo = models.CharField(max_length=10, choices=TipoConocimiento.choices, default=TipoConocimiento.TEXTO)
    titulo = models.CharField(max_length=200)
    contenido = models.TextField()
    creado = models.DateTimeField(default=timezone.now)
    modificado = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["bot", "titulo", "pk"]
        verbose_name = "conocimiento del bot"
        verbose_name_plural = "conocimiento de los bots"

    def __str__(self):
        return self.titulo


class EstadoConversacion(models.TextChoices):
    BOT = "bot", "Con el bot"
    HUMANO = "humano", "Con una persona"
    CERRADA = "cerrada", "Cerrada"


class Conversacion(models.Model):
    """Una conversación de un cliente final con un bot. `origen` «consola» es la prueba desde el CRM; los canales de
    `bandeja` (fase 4) pondrán el suyo y su id en `referencia`. En «humano» o «cerrada» el bot se calla.

    `memoria` es el historial en formato de la API de Anthropic (lo que devuelve `agente.correr`), recortado a los
    últimos `Bot.memoria_turnos` turnos; lo recortado sigue en los mensajes, no en la memoria. `respondido_hasta` es
    el último mensaje del cliente que ya entró a la memoria: los que siguen son los que el bot tiene por contestar."""

    bot = models.ForeignKey(Bot, on_delete=models.CASCADE, related_name="conversaciones")
    origen = models.CharField(max_length=20, default="consola")
    referencia = models.CharField(max_length=200, blank=True)
    titulo = models.CharField(max_length=120, blank=True)
    estado = models.CharField(max_length=10, choices=EstadoConversacion.choices, default=EstadoConversacion.BOT)
    asignada_a = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    motivo_traspaso = models.CharField(max_length=300, blank=True)
    memoria = models.JSONField(default=list, blank=True)
    respondido_hasta = models.BigIntegerField(default=0)
    # Quién la abrió desde la consola de prueba (null si llegó de un canal).
    abierta_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creada = models.DateTimeField(default=timezone.now)
    actualizada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-actualizada", "-pk"]
        verbose_name = "conversación de bot"
        verbose_name_plural = "conversaciones de bots"
        indexes = [models.Index(fields=["estado", "-actualizada"], name="dm_autom_conv_estado")]

    def __str__(self):
        return self.titulo or f"Conversación {self.pk}"

    @property
    def hilo(self) -> str:
        """El hilo del agente: ata el gasto (ConsumoAgente) y los delimitadores a esta conversación y a su bot."""
        return f"chatbot:{self.bot_id}:{self.pk}"


class RolMensaje(models.TextChoices):
    CLIENTE = "cliente", "Cliente"
    BOT = "bot", "Bot"
    HUMANO = "humano", "Persona"
    SISTEMA = "sistema", "Sistema"


class MensajeDeConversacion(models.Model):
    """Un mensaje de la conversación tal como lo ve la pantalla. `pasos` son las herramientas que corrió el bot en ese
    turno (Paso.a_dict()); `motivo` cómo terminó el agente o por qué habló el sistema."""

    conversacion = models.ForeignKey(Conversacion, on_delete=models.CASCADE, related_name="mensajes")
    rol = models.CharField(max_length=10, choices=RolMensaje.choices)
    texto = models.TextField(blank=True)
    pasos = models.JSONField(default=list, blank=True)
    motivo = models.CharField(max_length=30, blank=True)
    consumo = models.JSONField(null=True, blank=True)
    autor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["pk"]
        verbose_name = "mensaje de conversación"
        verbose_name_plural = "mensajes de conversación"

    def __str__(self):
        return f"{self.rol}: {self.texto[:60]}"
