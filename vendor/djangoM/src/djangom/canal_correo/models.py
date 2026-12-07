"""Lo que el correo necesita y el núcleo de la bandeja no conoce. Asunto, HTML y remitentes los escribe un tercero: son
texto contaminado."""

from django.db import models
from django.db.models import Q
from django.utils import timezone


class Incidencia(models.TextChoices):
    NINGUNA = "", "Ninguna"
    REBOTE = "rebote", "Rebote"
    QUEJA = "queja", "Queja"


class CorreoDeMensaje(models.Model):
    """Las cabeceras y el HTML de un mensaje, unidos por (bandeja, `id_externo`) y sin llave foránea: `Canal.normalizar`
    corre antes de que el núcleo cree el `Mensaje`, y el acuse de un saliente puede ganarle a la respuesta de `enviar`.

    `message_id` es el que trae el correo, o el que se pidió al mandarlo. `message_id_proveedor` es el que Resend reporta
    en sus acuses, por si reemplaza al pedido: las respuestas citan el que de verdad salió."""

    bandeja = models.ForeignKey("djangom_bandeja.Bandeja", on_delete=models.CASCADE, related_name="+")
    id_externo = models.CharField(max_length=255)
    message_id = models.CharField(max_length=255, blank=True)
    message_id_proveedor = models.CharField(max_length=255, blank=True)
    asunto = models.CharField(max_length=500, blank=True)
    asunto_llave = models.CharField(max_length=500, blank=True)
    referencias = models.TextField(blank=True)
    html = models.TextField(blank=True)
    imagenes_bloqueadas = models.PositiveIntegerField(default=0)
    cids = models.JSONField(default=dict, blank=True)
    autenticacion = models.JSONField(null=True, blank=True)
    incidencia = models.CharField(max_length=10, choices=Incidencia.choices, blank=True)
    incidencia_detalle = models.TextField(blank=True)
    creado = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["pk"]
        verbose_name = "correo de mensaje"
        verbose_name_plural = "correos de mensaje"
        constraints = [
            models.UniqueConstraint(fields=["bandeja", "id_externo"], name="dm_correo_mensaje_unico"),
        ]
        indexes = [
            models.Index(
                fields=["bandeja", "message_id"], condition=~Q(message_id=""), name="dm_correo_message_id"
            ),
            models.Index(
                fields=["bandeja", "message_id_proveedor"], condition=~Q(message_id_proveedor=""),
                name="dm_correo_message_id_prov",
            ),
            models.Index(fields=["bandeja", "asunto_llave", "creado"], name="dm_correo_asunto"),
        ]  # fmt: skip

    def __str__(self):
        return self.message_id or self.id_externo

    @property
    def id_en_el_correo(self) -> str:
        """El Message-ID con el que el destinatario conoce este mensaje."""
        return self.message_id_proveedor or self.message_id


class AsuntoDeConversacion(models.Model):
    """El asunto de una conversación que empezamos nosotros: todavía no hay correo de dónde sacarlo."""

    conversacion = models.OneToOneField("djangom_bandeja.Conversacion", on_delete=models.CASCADE, related_name="+")
    asunto = models.CharField(max_length=500)

    class Meta:
        verbose_name = "asunto de conversación"
        verbose_name_plural = "asuntos de conversación"

    def __str__(self):
        return self.asunto


class MotivoSupresion(models.TextChoices):
    REBOTE = "rebote", "Rebote duro"
    QUEJA = "queja", "Queja"
    PROVEEDOR = "proveedor", "Suprimida por el proveedor"
    MANUAL = "manual", "Manual"


class Supresion(models.Model):
    """Una dirección a la que no se le manda nada por esta bandeja. Insistir tras un rebote duro o una queja le cuesta la
    reputación al dominio."""

    bandeja = models.ForeignKey("djangom_bandeja.Bandeja", on_delete=models.CASCADE, related_name="+")
    direccion = models.EmailField()
    motivo = models.CharField(max_length=10, choices=MotivoSupresion.choices)
    detalle = models.TextField(blank=True)
    creada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-creada", "-pk"]
        verbose_name = "supresión"
        verbose_name_plural = "supresiones"
        constraints = [
            models.UniqueConstraint(fields=["bandeja", "direccion"], name="dm_correo_supresion_unica"),
        ]

    def __str__(self):
        return self.direccion


class MotivoIgnorado(models.TextChoices):
    AUTORRESPUESTA = "autorrespuesta", "Autorrespuesta o lista"
    DIRECCION_PROPIA = "propia", "Viene de la dirección propia"
    REMITENTE_INVALIDO = "remitente", "Remitente inválido"
    DMARC = "dmarc", "No pasó DMARC"


class CorreoIgnorado(models.Model):
    """Un correo que no abrió conversación. Queda a la vista para que una persona pueda revisar lo descartado.

    shortcut: no se purga con `bandeja_barrer`, porque esa rutina no conoce a los canales; si crece, sumarle un gancho."""

    bandeja = models.ForeignKey("djangom_bandeja.Bandeja", on_delete=models.CASCADE, related_name="+")
    id_proveedor = models.CharField(max_length=255)
    remitente = models.CharField(max_length=320, blank=True)
    asunto = models.CharField(max_length=500, blank=True)
    motivo = models.CharField(max_length=20, choices=MotivoIgnorado.choices)
    detalle = models.CharField(max_length=255, blank=True)
    creado = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-creado", "-pk"]
        verbose_name = "correo ignorado"
        verbose_name_plural = "correos ignorados"
        constraints = [
            models.UniqueConstraint(fields=["bandeja", "id_proveedor"], name="dm_correo_ignorado_unico"),
        ]

    def __str__(self):
        return f"{self.remitente}: {self.motivo}"
