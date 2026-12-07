from django.conf import settings
from django.db import models


class Envio(models.Model):
    """Un POST que llegó con `X-DM-Clave`: la clave queda tomada por su autor y la respuesta guardada para repetirla.

    `en_curso` mientras la vista corre (la fila se crea en su propia transacción, antes, para que un segundo envío
    con la misma clave la vea); `hecho` con el código y el resumen de la respuesta, en la misma transacción que la
    vista. Un 4xx o 5xx no deja fila: la vista no hizo nada y el mismo pendiente, corregido, vuelve con su clave."""

    class Estado(models.TextChoices):
        EN_CURSO = "en_curso", "en curso"
        HECHO = "hecho", "hecho"

    clave = models.CharField(max_length=64, unique=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    ruta = models.CharField(max_length=500)
    huella = models.CharField(max_length=64, help_text="sha256 de los campos y archivos, sin el token CSRF")
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.EN_CURSO)
    codigo = models.PositiveSmallIntegerField(null=True, blank=True)
    tipo = models.CharField(max_length=120, blank=True)
    ubicacion = models.CharField(max_length=500, blank=True)
    cuerpo = models.TextField(blank=True, help_text="la respuesta, si cabe en SINCONEXION_RESPUESTA_MAX bytes")
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "envío sin conexión"
        verbose_name_plural = "envíos sin conexión"
        indexes = [models.Index(fields=["creado"], name="dm_sc_envio_creado")]

    def __str__(self):
        return f"{self.clave} {self.ruta} {self.estado}"
