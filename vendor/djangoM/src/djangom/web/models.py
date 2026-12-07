"""Modelos de djangom.web: solo la marca de contraseña temporal."""

from django.conf import settings
from django.db import models
from django.utils import timezone


class ContrasenaTemporal(models.Model):
    """Marca de contraseña temporal (cimejal M17): quien administra la asignó al dar de alta la cuenta o al
    restablecerla. Mientras exista, la cuenta solo puede cambiar su contraseña
    (djangom.web.middleware.CambioDeContrasenaMiddleware); se borra al cambiarla."""

    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="contrasena_temporal"
    )
    asignada_en = models.DateTimeField(default=timezone.now)
    asignada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        verbose_name = "contraseña temporal"
        verbose_name_plural = "contraseñas temporales"

    def __str__(self):
        return f"Contraseña temporal de {self.usuario}"
