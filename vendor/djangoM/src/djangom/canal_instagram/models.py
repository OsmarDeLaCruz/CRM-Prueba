"""Un comentario es su propia conversación, con hilo `comentario:<id>`: se distingue de los DM de la misma persona y tiene
su propia regla de respuesta."""

from datetime import timedelta

from django.db import models
from django.utils import timezone

PREFIJO_HILO = "comentario:"
VENTANA_DIAS = 7


def hilo_de(id_comentario: str) -> str:
    return f"{PREFIJO_HILO}{id_comentario}"


class ComentarioInstagram(models.Model):
    """Lo que el `Mensaje` no guarda de un comentario. `respuesta` es el candado de «una sola respuesta privada»: se toma con
    un UPDATE condicional antes de llamar a Meta, y solo se suelta si Meta dijo que no con certeza. `comentado_en` es
    `entry.time`, porque el webhook no da la hora del comentario: es la del primer aviso, unos segundos después."""

    bandeja = models.ForeignKey("djangom_bandeja.Bandeja", on_delete=models.PROTECT, related_name="+")
    id_externo = models.CharField(max_length=64)
    autor = models.CharField(max_length=255)
    media_id = models.CharField(max_length=64, blank=True)
    producto = models.CharField(max_length=30, blank=True)
    padre_id = models.CharField(max_length=64, blank=True)
    en_vivo = models.BooleanField(default=False)
    mencion = models.BooleanField(default=False)
    comentado_en = models.DateTimeField(default=timezone.now)
    respuesta = models.ForeignKey(
        "djangom_bandeja.Mensaje", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-comentado_en", "-pk"]
        verbose_name = "comentario de Instagram"
        verbose_name_plural = "comentarios de Instagram"
        constraints = [
            models.UniqueConstraint(fields=["bandeja", "id_externo"], name="dm_ig_comentario_unico"),
        ]
        indexes = [models.Index(fields=["bandeja", "-comentado_en"], name="dm_ig_comentario_lista")]

    def __str__(self):
        return f"Comentario {self.id_externo}"

    @property
    def cierra_en(self):
        return self.comentado_en + timedelta(days=VENTANA_DIAS)


def comentario_de(conversacion) -> ComentarioInstagram | None:
    hilo = conversacion.hilo_externo
    if not hilo.startswith(PREFIJO_HILO):
        return None
    return ComentarioInstagram.objects.filter(bandeja_id=conversacion.bandeja_id, id_externo=hilo[len(PREFIJO_HILO) :]).first()
