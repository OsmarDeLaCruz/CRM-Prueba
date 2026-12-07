"""Modelos de djangom.bandeja. La llave de una persona en un canal es `IdentidadDeCanal`, nunca el teléfono: hay canales
y cuentas que mandan mensajes sin teléfono. Las restricciones únicas son la red contra duplicados; el código solo evita
el trabajo inútil."""

import uuid

from django.conf import settings
from django.db import models, router
from django.db.models import Q
from django.utils import timezone

from djangom.texto import CampoBusqueda


def base() -> str:
    """La base donde escribe la bandeja: las transacciones y on_commit van a esa, no a la «default»."""
    return router.db_for_write(Mensaje)


class Bandeja(models.Model):
    """Una cuenta de un canal (un número, un bot, una dirección). `canal` es el slug registrado en `canales`.

    `config` no lleva secretos: `credencial` nombra los de DJANGOM["BANDEJA_CREDENCIALES"]. `clave` va en la URL del
    webhook. `bot_id` es un Bot de djangom.automatizaciones sin llave foránea: esa app es opcional. Sin bot, contestan
    personas."""

    nombre = models.CharField(max_length=120)
    canal = models.CharField(max_length=40)
    activa = models.BooleanField(default=True)
    clave = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    config = models.JSONField(default=dict, blank=True)
    credencial = models.CharField(max_length=80, blank=True)
    bot_id = models.PositiveBigIntegerField(null=True, blank=True)
    agentes = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="+")
    creada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["nombre", "pk"]
        verbose_name = "bandeja"
        verbose_name_plural = "bandejas"

    def __str__(self):
        return self.nombre


class IdentidadDeCanal(models.Model):
    """Una persona en una bandeja. `contacto` queda nulo hasta que empata con uno, o alguien lo liga. `nombre_visible`
    lo escribe el tercero: es texto contaminado."""

    bandeja = models.ForeignKey(Bandeja, on_delete=models.PROTECT, related_name="identidades")
    id_externo = models.CharField(max_length=255)
    contacto = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.SET_NULL, related_name="identidades_canal"
    )
    nombre_visible = models.CharField(max_length=200, blank=True)
    telefono = models.CharField("teléfono", max_length=20, blank=True)
    correo = models.EmailField(blank=True)
    creada = models.DateTimeField(default=timezone.now)
    busqueda = CampoBusqueda("nombre_visible", "id_externo", "correo")

    class Meta:
        ordering = ["pk"]
        verbose_name = "identidad de canal"
        verbose_name_plural = "identidades de canal"
        constraints = [
            models.UniqueConstraint(fields=["bandeja", "id_externo"], name="dm_bandeja_identidad_unica"),
        ]

    def __str__(self):
        return self.nombre_visible or self.id_externo


class EstadoConversacion(models.TextChoices):
    ABIERTA = "abierta", "Abierta"
    PENDIENTE = "pendiente", "Pendiente"
    RESUELTA = "resuelta", "Resuelta"


class Conversacion(models.Model):
    """Un hilo con una identidad. `hilo_externo` queda vacío en canales sin hilos, y entonces hay una sola conversación
    por identidad, que se reabre al recibir. `con_bot`: la atiende el bot y no una persona."""

    bandeja = models.ForeignKey(Bandeja, on_delete=models.PROTECT, related_name="conversaciones")
    identidad = models.ForeignKey(IdentidadDeCanal, on_delete=models.PROTECT, related_name="conversaciones")
    hilo_externo = models.CharField(max_length=255, blank=True)
    estado = models.CharField(max_length=10, choices=EstadoConversacion.choices, default=EstadoConversacion.ABIERTA)
    asignado_a = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    con_bot = models.BooleanField(default=False)
    sin_leer = models.PositiveIntegerField(default=0)
    ultimo_entrante_en = models.DateTimeField(null=True, blank=True)
    # El saliente más nuevo que no falló: uno fallido no le contestó a nadie. Lo mantiene `salida.refrescar_saliente`.
    ultimo_saliente_en = models.DateTimeField(null=True, blank=True)
    ultima_actividad_en = models.DateTimeField(default=timezone.now)
    creada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-ultima_actividad_en", "-pk"]
        verbose_name = "conversación"
        verbose_name_plural = "conversaciones"
        constraints = [
            models.UniqueConstraint(fields=["identidad", "hilo_externo"], name="dm_bandeja_conversacion_unica"),
        ]
        indexes = [
            models.Index(fields=["bandeja", "estado", "-ultima_actividad_en"], name="dm_bandeja_conv_lista"),
            models.Index(fields=["asignado_a", "estado"], name="dm_bandeja_conv_asignado"),
        ]

    def __str__(self):
        return f"Conversación {self.pk}"


class Direccion(models.TextChoices):
    ENTRANTE = "entrante", "Entrante"
    SALIENTE = "saliente", "Saliente"
    NOTA = "nota", "Nota interna"
    SISTEMA = "sistema", "Sistema"


class TipoMensaje(models.TextChoices):
    TEXTO = "texto", "Texto"
    IMAGEN = "imagen", "Imagen"
    VIDEO = "video", "Video"
    AUDIO = "audio", "Audio"
    DOCUMENTO = "documento", "Documento"
    PLANTILLA = "plantilla", "Plantilla"
    OTRO = "otro", "Otro"


class EstadoEntrega(models.TextChoices):
    EN_COLA = "en_cola", "En cola"
    ENVIADO = "enviado", "Enviado"
    FALLIDO = "fallido", "Falló"
    ENTREGADO = "entregado", "Entregado"
    LEIDO = "leido", "Leído"


class Mensaje(models.Model):
    """Un mensaje, en orden de `momento` (la hora del canal si la dio) y `pk`: los webhooks llegan desordenados.

    `estado` solo aplica a salientes. `clave_envio` es la llave de idempotencia para el canal que la admita: el envío es
    «al menos una vez», y un proceso que muere a media llamada reintenta. `contaminado`: el texto salió de un tercero,
    o de un bot que acababa de leer a un tercero."""

    bandeja = models.ForeignKey(Bandeja, on_delete=models.PROTECT, related_name="mensajes")
    conversacion = models.ForeignKey(Conversacion, on_delete=models.PROTECT, related_name="mensajes")
    direccion = models.CharField(max_length=10, choices=Direccion.choices)
    tipo = models.CharField(max_length=10, choices=TipoMensaje.choices, default=TipoMensaje.TEXTO)
    cuerpo = models.TextField(blank=True)
    id_externo = models.CharField(max_length=255, null=True, blank=True)  # noqa: DJ001 - nulo: la restricción única lo salta
    id_respuesta_a = models.CharField(max_length=255, blank=True)
    plantilla = models.JSONField(null=True, blank=True)
    estado = models.CharField(max_length=10, choices=EstadoEntrega.choices, blank=True)
    error = models.TextField(blank=True)
    contaminado = models.BooleanField(default=False)
    enviado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    por_bot = models.BooleanField(default=False)
    clave_envio = models.UUIDField(default=uuid.uuid4, editable=False)
    intentos = models.PositiveSmallIntegerField(default=0)
    # Saliente en cola: cuándo se puede intentar. Nulo en cola = ligado por eco, ya lo tiene el proveedor (salida.reclamables).
    proximo_intento = models.DateTimeField(null=True, blank=True)
    enviando_desde = models.DateTimeField(null=True, blank=True)
    evento = models.ForeignKey(
        "EventoEntrante", null=True, blank=True, on_delete=models.SET_NULL, related_name="mensajes"
    )
    momento = models.DateTimeField(default=timezone.now)
    creado = models.DateTimeField(default=timezone.now)
    busqueda = CampoBusqueda("cuerpo")

    class Meta:
        ordering = ["momento", "pk"]
        verbose_name = "mensaje"
        verbose_name_plural = "mensajes"
        constraints = [
            models.UniqueConstraint(
                fields=["bandeja", "id_externo"], condition=Q(id_externo__isnull=False), name="dm_bandeja_mensaje_unico"
            ),
        ]
        indexes = [
            models.Index(fields=["conversacion", "momento", "id"], name="dm_bandeja_msg_orden"),
            models.Index(fields=["proximo_intento"], condition=Q(estado="en_cola"), name="dm_bandeja_msg_cola"),
        ]

    def __str__(self):
        return f"Mensaje {self.pk}"


class EstadoAdjunto(models.TextChoices):
    PENDIENTE = "pendiente", "Por descargar"
    LISTO = "listo", "Listo"
    FALLIDO = "fallido", "Falló la descarga"
    RECHAZADO = "rechazado", "Rechazado"


class AdjuntoDeMensaje(models.Model):
    """Un archivo de un mensaje. Los medios caducan en el canal, así que se bajan al recibir: esta fila sobrevive a una
    descarga fallida o a un archivo que `djangom.adjuntos` rechaza, y dice por qué. `url_externa` y `id_externo` son del
    canal; nunca se le muestran a nadie como enlace."""

    mensaje = models.ForeignKey(Mensaje, on_delete=models.CASCADE, related_name="adjuntos")
    adjunto = models.ForeignKey(
        "djangom_adjuntos.Adjunto", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    id_externo = models.CharField(max_length=255, blank=True)
    url_externa = models.TextField(blank=True)
    nombre = models.CharField(max_length=255, blank=True)
    mime = models.CharField(max_length=100, blank=True)
    estado = models.CharField(max_length=10, choices=EstadoAdjunto.choices, default=EstadoAdjunto.PENDIENTE)
    intentos = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "adjunto de mensaje"
        verbose_name_plural = "adjuntos de mensaje"
        indexes = [models.Index(fields=["estado"], name="dm_bandeja_adj_estado")]

    def __str__(self):
        return self.nombre or f"Adjunto {self.pk}"


class EventoEntrante(models.Model):
    """El webhook tal como llegó, ya verificado: se guarda antes de procesar, para no perder nada y para deduplicar."""

    bandeja = models.ForeignKey(Bandeja, on_delete=models.PROTECT, related_name="eventos")
    id_evento = models.CharField(max_length=255)
    crudo = models.BinaryField()
    recibido_en = models.DateTimeField(default=timezone.now)
    procesado_en = models.DateTimeField(null=True, blank=True)
    intentos = models.PositiveSmallIntegerField(default=0)
    proximo_intento = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-pk"]
        verbose_name = "evento entrante"
        verbose_name_plural = "eventos entrantes"
        constraints = [
            models.UniqueConstraint(fields=["bandeja", "id_evento"], name="dm_bandeja_evento_unico"),
        ]
        indexes = [
            models.Index(fields=["proximo_intento"], condition=Q(procesado_en__isnull=True), name="dm_bandeja_ev_pend"),
        ]

    def __str__(self):
        return f"Evento {self.id_evento}"


class AcuseAdelantado(models.Model):
    """Un acuse que llegó antes de conocer su mensaje (el webhook le ganó a la respuesta de `enviar`). Se aplica en cuanto
    el mensaje recibe su id externo."""

    bandeja = models.ForeignKey(Bandeja, on_delete=models.CASCADE, related_name="+")
    id_externo = models.CharField(max_length=255)
    estado = models.CharField(max_length=10, choices=EstadoEntrega.choices)
    error = models.TextField(blank=True)
    creado = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "acuse adelantado"
        verbose_name_plural = "acuses adelantados"
        constraints = [
            models.UniqueConstraint(fields=["bandeja", "id_externo", "estado"], name="dm_bandeja_acuse_unico"),
        ]

    def __str__(self):
        return f"{self.id_externo}: {self.estado}"


class Cambio(models.Model):
    """Lo que escuchan SSE y el sondeo: que algo cambió, sin el contenido. Quien escucha vuelve a pedir lo que ve.

    shortcut: en Postgres un `pk` menor puede confirmarse después que uno mayor y saltarse; el cliente lo recupera con
    el siguiente cambio o al reconectar. Cuando importe, leer con un margen de tiempo o sumar LISTEN/NOTIFY."""

    bandeja = models.ForeignKey(Bandeja, on_delete=models.CASCADE, related_name="+")
    conversacion = models.ForeignKey(Conversacion, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    tipo = models.CharField(max_length=20)
    fecha = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "cambio"
        verbose_name_plural = "cambios"

    def __str__(self):
        return f"{self.tipo} {self.conversacion_id}"

    @classmethod
    def anotar(cls, conversacion: Conversacion, tipo: str) -> "Cambio":
        return cls.objects.create(bandeja_id=conversacion.bandeja_id, conversacion=conversacion, tipo=tipo)


class SuscripcionPush(models.Model):
    """Un navegador de un agente suscrito a Web Push."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    endpoint = models.URLField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    creada = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "suscripción push"
        verbose_name_plural = "suscripciones push"

    def __str__(self):
        return f"Suscripción {self.pk}"
