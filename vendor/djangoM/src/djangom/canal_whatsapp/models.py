"""Las plantillas son de la cuenta de WhatsApp (WABA), no del número: varias bandejas pueden compartirlas."""

from django.db import models
from django.utils import timezone

APROBADA = "APPROVED"


class PlantillaWhatsapp(models.Model):
    """Copia local de una plantilla. `estado` y `categoria` son los valores de Meta, tal cual: puede sumar otros y solo
    importa si es APPROVED. `sincronizada_en` nula: se supo de ella por webhook y falta traer sus componentes."""

    waba_id = models.CharField(max_length=64)
    id_externo = models.CharField(max_length=64, blank=True)
    nombre = models.CharField(max_length=200)
    idioma = models.CharField(max_length=20)
    categoria = models.CharField(max_length=30, blank=True)
    estado = models.CharField(max_length=30, blank=True)
    calidad = models.CharField(max_length=20, blank=True)
    formato_parametros = models.CharField(max_length=20, blank=True)
    motivo = models.TextField(blank=True)
    componentes = models.JSONField(default=list, blank=True)
    sincronizada_en = models.DateTimeField(null=True, blank=True)
    creada = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["nombre", "idioma"]
        verbose_name = "plantilla de WhatsApp"
        verbose_name_plural = "plantillas de WhatsApp"
        constraints = [
            models.UniqueConstraint(fields=["waba_id", "nombre", "idioma"], name="dm_wa_plantilla_unica"),
        ]
        indexes = [models.Index(fields=["waba_id", "estado"], name="dm_wa_plantilla_estado")]

    def __str__(self):
        return f"{self.nombre} ({self.idioma})"
