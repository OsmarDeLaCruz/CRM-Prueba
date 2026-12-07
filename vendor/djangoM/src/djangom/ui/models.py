"""Modelos de djangom.ui: solo las preferencias de cada persona."""

from django.conf import settings
from django.db import models


class Preferencia(models.Model):
    """Lo que una persona eligió para su propia pantalla (modo de vista de una lista, un aviso pospuesto), por clave.

    `vence` vacío es para siempre; vencida cuenta como si no existiera (djangom.ui.preferencias). Una fila por
    usuario y clave, con restricción en la base: dos pestañas que guardan a la vez no dejan dos valores.
    """

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    clave = models.CharField(max_length=120)
    valor = models.JSONField(null=True, blank=True)
    vence = models.DateTimeField(null=True, blank=True)
    actualizada = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "preferencia"
        verbose_name_plural = "preferencias"
        constraints = [models.UniqueConstraint(fields=["usuario", "clave"], name="djangom_ui_preferencia_unica")]

    def __str__(self):
        return f"{self.usuario} · {self.clave}"
