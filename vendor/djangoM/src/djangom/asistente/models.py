"""Conversaciones del asistente: cada una es de una persona y nadie más la ve (ni quien administra todo)."""

from django.conf import settings
from django.db import models


class Conversacion(models.Model):
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="conversaciones_asistente"
    )
    titulo = models.CharField(max_length=120)
    # Ya leyó texto de terceros: los turnos que siguen corren contaminados.
    contaminada = models.BooleanField(default=False)
    creada = models.DateTimeField(auto_now_add=True)
    actualizada = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-actualizada", "-pk"]
        verbose_name = "conversación del asistente"
        verbose_name_plural = "conversaciones del asistente"
        indexes = [models.Index(fields=["usuario", "-actualizada"], name="dm_asistente_conv_usuario")]

    def __str__(self) -> str:
        return self.titulo

    @property
    def hilo(self) -> str:
        """El hilo del agente: ata el gasto y las confirmaciones a esta conversación."""
        return f"asistente:{self.pk}"


class Rol(models.TextChoices):
    USUARIO = "usuario", "Persona"
    ASISTENTE = "asistente", "Asistente"
    APROBACION = "aprobacion", "Aprobación"


class Mensaje(models.Model):
    conversacion = models.ForeignKey(Conversacion, on_delete=models.CASCADE, related_name="mensajes")
    rol = models.CharField(max_length=20, choices=Rol.choices)
    texto = models.TextField(blank=True)
    # Las herramientas que corrió el agente en este turno (Paso.a_dict()), para la pantalla.
    pasos = models.JSONField(default=list, blank=True)
    # Lo que este turno suma al historial de la API (mensajes con sus bloques, pensamiento incluido).
    api = models.JSONField(default=list, blank=True)
    motivo = models.CharField(max_length=20, blank=True)
    consumo = models.JSONField(null=True, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        verbose_name = "mensaje del asistente"
        verbose_name_plural = "mensajes del asistente"

    def __str__(self) -> str:
        return f"{self.rol}: {self.texto[:60]}"
