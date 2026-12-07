"""Lo propio de Messenger: la copia local de las plantillas y quién tiene cada hilo."""

from django.db import models
from django.utils import timezone

APROBADA = "APPROVED"
UTILITY = "UTILITY"


class PlantillaMessenger(models.Model):
    """Plantilla utility de una Página. `estado` y `categoria`, tal cual los dice Meta."""

    page_id = models.CharField(max_length=64)
    id_externo = models.CharField(max_length=64, blank=True)
    nombre = models.CharField(max_length=200)
    idioma = models.CharField(max_length=20)
    categoria = models.CharField(max_length=30, blank=True)
    estado = models.CharField(max_length=30, blank=True)
    formato_parametros = models.CharField(max_length=20, blank=True)
    componentes = models.JSONField(default=list, blank=True)
    sincronizada_en = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["nombre", "idioma"]
        verbose_name = "plantilla de Messenger"
        verbose_name_plural = "plantillas de Messenger"
        constraints = [
            models.UniqueConstraint(fields=["page_id", "nombre", "idioma"], name="dm_ms_plantilla_unica"),
        ]

    def __str__(self):
        return f"{self.nombre} ({self.idioma})"


class HiloMessenger(models.Model):
    """Quién tiene el hilo, en Conversation Routing. Sin fila, el hilo es nuestro. `app_id` vacío con `ajeno`: Meta no dijo
    de quién es. `momento` evita que un webhook atrasado regrese el estado."""

    conversacion = models.OneToOneField("djangom_bandeja.Conversacion", on_delete=models.CASCADE, related_name="+")
    ajeno = models.BooleanField(default=False)
    app_id = models.CharField(max_length=64, blank=True)
    momento = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "hilo de Messenger"
        verbose_name_plural = "hilos de Messenger"

    def __str__(self):
        return f"Hilo de la conversación {self.conversacion_id}"
