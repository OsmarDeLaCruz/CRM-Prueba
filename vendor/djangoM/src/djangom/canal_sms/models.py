from django.db import models
from django.utils import timezone


class BajaSms(models.Model):
    """Un número que pidió no recibir más SMS de una bandeja (STOP) o al que se dio de baja a mano. `telefono` va
    normalizado, sin «+». Mientras exista la fila, `enviar` no le manda nada."""

    bandeja = models.ForeignKey("djangom_bandeja.Bandeja", on_delete=models.CASCADE, related_name="bajas_sms")
    telefono = models.CharField("teléfono", max_length=20)
    motivo = models.CharField(max_length=20, default="manual")
    desde = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-desde", "-pk"]
        verbose_name = "baja de SMS"
        verbose_name_plural = "bajas de SMS"
        constraints = [models.UniqueConstraint(fields=["bandeja", "telefono"], name="dm_canal_sms_baja_unica")]

    def __str__(self):
        return f"{self.telefono} ({self.motivo})"
