"""Modelos de djangom.acciones: la bitácora de ejecuciones, el outbox de eventos, las cuentas de servicio, los tokens
de agente y las confirmaciones (fase 2)."""

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Resultado(models.TextChoices):
    OK = "ok", "Hecha"
    EN_CURSO = "en_curso", "En curso"
    SIMULADA = "simulada", "Simulada"
    INVALIDA = "invalida", "Entrada inválida"
    NEGADA = "negada", "Negada"
    NO_ENCONTRADO = "no_encontrado", "No encontrado"
    RECHAZADA = "rechazada", "Rechazada por regla de negocio"
    CONFIRMACION = "confirmacion", "Espera confirmación"
    ERROR = "error", "Error"


class Ejecucion(models.Model):
    """Una llamada al ejecutor, también las negadas y las fallidas: lo que hizo (o intentó) cada vía y cada token.

    La de resultado `ok` se escribe dentro de la transacción de la acción, así que existe si y solo si el cambio
    existe; con `clave_idempotencia` es la que devuelve el resultado guardado al repetir. Con clave, la fila nace
    antes como `en_curso` (la reserva) y la acción la cierra: una segunda llamada simultánea con la misma clave choca
    con la restricción única y no corre la función. Las demás se escriben después de revertir.
    """

    accion = models.CharField(max_length=80)
    version = models.PositiveSmallIntegerField(default=1)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    via = models.CharField(max_length=15)
    token_id = models.CharField(max_length=64, blank=True)
    contaminado = models.BooleanField(default=False)
    resultado = models.CharField(max_length=15, choices=Resultado.choices)
    motivo = models.TextField(blank=True)
    datos = models.JSONField(default=dict, blank=True)
    salida = models.JSONField(null=True, blank=True)
    content_type = models.ForeignKey(ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    object_id = models.CharField(max_length=64, blank=True)
    clave_idempotencia = models.CharField(max_length=100, blank=True)
    lote = models.CharField(max_length=32, blank=True)
    duracion_ms = models.PositiveIntegerField(default=0)
    # Lo que declara `@accion(monto=...)` en una acción de dinero: los topes por día suman esta columna.
    monto = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "ejecución de acción"
        verbose_name_plural = "ejecuciones de acciones"
        indexes = [
            models.Index(fields=["accion", "fecha"], name="dm_acciones_accion"),
            models.Index(fields=["usuario", "fecha"], name="dm_acciones_usuario"),
            models.Index(fields=["content_type", "object_id", "fecha"], name="dm_acciones_objeto"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "accion", "clave_idempotencia"],
                condition=Q(resultado__in=["ok", "en_curso"]) & ~Q(clave_idempotencia=""),
                name="dm_acciones_idempotencia",
            ),
        ]

    def __str__(self):
        return f"{self.accion} ({self.get_resultado_display()})"


class Evento(models.Model):
    """Outbox: lo que pasó, escrito en la misma transacción que el cambio. Lo leen las automatizaciones, los agentes
    que esperan un evento y los webhooks de salida."""

    nombre = models.CharField(max_length=80)
    ejecucion = models.ForeignKey(Ejecucion, null=True, blank=True, on_delete=models.SET_NULL, related_name="eventos")
    content_type = models.ForeignKey(ContentType, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    object_id = models.CharField(max_length=64, blank=True)
    datos = models.JSONField(default=dict, blank=True)
    # La llamada que lo emitió ya había leído texto de terceros: la regla que dispare corre contaminada.
    contaminado = models.BooleanField(default=False)
    fecha = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["fecha", "pk"]
        indexes = [
            models.Index(fields=["nombre", "fecha"], name="dm_acciones_evento"),
            # El repaso del margen y la purga del outbox filtran solo por fecha (banco de carga 2026-10-31).
            models.Index(fields=["fecha"], name="dm_acciones_evento_fecha"),
        ]

    def __str__(self):
        return self.nombre


class CuentaDeServicio(models.Model):
    """Un usuario sin contraseña utilizable para automatizaciones e integraciones: tiene rol propio y no depende de
    que siga activa la persona que la creó."""

    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cuenta_de_servicio"
    )
    descripcion = models.CharField(max_length=200, blank=True)
    creada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creada = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "cuenta de servicio"
        verbose_name_plural = "cuentas de servicio"

    def __str__(self):
        return self.usuario.get_username()


class ViaDeToken(models.TextChoices):
    REST = "rest", "REST"
    CLI = "cli", "Línea de comandos"
    MCP = "mcp", "MCP"


class Token(models.Model):
    """Un token de agente: actúa como su usuario (persona o cuenta de servicio), solo por su vía y dentro de su
    alcance propio, que se intersecta con el global. Se guarda el sha256 del valor; el valor se muestra una sola vez,
    al crearlo. `prefijo` es lo que se ve en las pantallas para reconocerlo. Siempre caduca."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tokens_de_agente")
    nombre = models.CharField(max_length=100)
    prefijo = models.CharField(max_length=16)
    hash = models.CharField(max_length=64, unique=True)
    via = models.CharField(max_length=10, choices=ViaDeToken.choices)
    alcance = models.JSONField(null=True, blank=True)
    caduca_en = models.DateTimeField()
    revocado_en = models.DateTimeField(null=True, blank=True)
    revocado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    ultimo_uso = models.DateTimeField(null=True, blank=True)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    creado = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-creado", "-pk"]
        verbose_name = "token de agente"
        verbose_name_plural = "tokens de agente"

    def __str__(self):
        return f"{self.nombre} ({self.prefijo}…)"

    @property
    def vigente(self) -> bool:
        return self.revocado_en is None and self.caduca_en > timezone.now()


class EstadoConfirmacion(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    APROBADA = "aprobada", "Aprobada"
    RECHAZADA = "rechazada", "Rechazada"
    USADA = "usada", "Usada"


class Confirmacion(models.Model):
    """Una llamada de agente que el alcance manda confirmar: una persona la aprueba o la rechaza en el CRM, y una vez
    aprobada ampara una sola ejecución de la misma acción, con los mismos datos, del mismo usuario y token. La
    caducada no cambia de estado: deja de servir al pasar `caduca_en`."""

    accion = models.CharField(max_length=80)
    version = models.PositiveSmallIntegerField(default=1)
    datos = models.JSONField(default=dict, blank=True)
    # HMAC de los campos Secreto de la entrada (en `datos` van como "***"): la aprobación ampara esos valores, no otros.
    huella_secretos = models.CharField(max_length=64, blank=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    via = models.CharField(max_length=15)
    token = models.ForeignKey(Token, null=True, blank=True, on_delete=models.SET_NULL, related_name="confirmaciones")
    # El token_id del contexto (el de un Token, o el de otra credencial como una concesión OAuth): lo que se compara.
    token_ref = models.CharField(max_length=64, blank=True)
    contaminado = models.BooleanField(default=False)
    # Lo que devolvió la misma llamada con simular=True; vacío si la acción es externa y no se simula.
    resumen = models.JSONField(null=True, blank=True)
    simulada = models.BooleanField(default=False)
    estado = models.CharField(max_length=10, choices=EstadoConfirmacion.choices, default=EstadoConfirmacion.PENDIENTE)
    caduca_en = models.DateTimeField()
    decidida_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decidida_en = models.DateTimeField(null=True, blank=True)
    motivo = models.CharField(max_length=1000, blank=True)
    ejecucion = models.ForeignKey(Ejecucion, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    creada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-creada", "-pk"]
        verbose_name = "confirmación de acción"
        verbose_name_plural = "confirmaciones de acciones"
        indexes = [models.Index(fields=["estado", "caduca_en"], name="dm_acciones_confirmacion")]

    def __str__(self):
        return f"{self.accion} ({self.get_estado_display()})"
