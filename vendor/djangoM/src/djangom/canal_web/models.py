"""Lo que el canal sabe de un visitante anónimo, además de su `IdentidadDeCanal`."""

from django.db import models
from django.utils import timezone


class VisitanteWeb(models.Model):
    """Nace con el primer mensaje: una ficha sin mensajes no escribe nada en la base. `identidad.id_externo` es el id
    aleatorio de la ficha. `correo_declarado` lo escribió el visitante y nadie lo ha verificado: es texto contaminado y
    no empata con ningún contacto. `origen` salió de la lista de la bandeja. Con `revocado_en`, sus fichas ya no sirven."""

    identidad = models.OneToOneField(
        "djangom_bandeja.IdentidadDeCanal", on_delete=models.PROTECT, related_name="visitante_web"
    )
    correo_declarado = models.EmailField(blank=True)
    origen = models.CharField(max_length=255, blank=True)
    creado = models.DateTimeField(default=timezone.now)
    revocado_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-creado", "-pk"]
        verbose_name = "visitante web"
        verbose_name_plural = "visitantes web"

    def __str__(self):
        return f"Visitante {self.pk}"
