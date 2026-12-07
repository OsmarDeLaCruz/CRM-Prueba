"""Modelo de djangom.firmas: una firma autógrafa sobre cualquier registro, inmutable."""

import secrets

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils import timezone


class FirmaInmutable(Exception):
    """Una firma no se edita ni se borra: firmar otra vez en el mismo rol la reemplaza."""


def nuevo_token() -> str:
    """43 caracteres de `secrets.token_urlsafe(32)`: 256 bits, no se adivinan ni se recorren."""
    return secrets.token_urlsafe(32)


class FirmasQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise FirmaInmutable("Las firmas no se editan.")

    def delete(self):
        raise FirmaInmutable("Las firmas no se borran.")

    def vigentes(self):
        """Las que ninguna firma posterior del mismo rol reemplazó."""
        return self.filter(reemplazada_por__isnull=True)


class Firma(models.Model):
    """Quién firmó qué, cuándo y con qué trazo.

    `object_id` es texto, como en djangom.adjuntos: cabe una pk entera o un UUID. `sha256` es la huella del contenido
    firmable del registro al firmar (servicios.contenido_de): si el registro cambia después, la verificación lo dice.
    Firmar otra vez en el mismo rol crea otra fila con `reemplaza` apuntando a la vigente; la anterior no se toca
    (ni siquiera para marcarla), así que una firma guardada nunca cambia. «Reemplazada» es tener `reemplazada_por`.
    """

    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+")
    object_id = models.CharField(max_length=64)
    objeto = GenericForeignKey("content_type", "object_id")
    rol = models.CharField(max_length=40)
    nombre = models.CharField("nombre de quien firma", max_length=160)
    trazo = models.JSONField()
    capturada_en = models.DateTimeField("hora del teléfono", null=True, blank=True)
    recibida_en = models.DateTimeField("hora del servidor", default=timezone.now)
    latitud = models.FloatField(null=True, blank=True)
    longitud = models.FloatField(null=True, blank=True)
    precision_m = models.FloatField("precisión (m)", null=True, blank=True)
    user_agent = models.CharField(max_length=400, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    capturada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    sha256 = models.CharField(max_length=64)
    token = models.CharField(max_length=64, unique=True, default=nuevo_token, editable=False)
    reemplaza = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reemplazada_por"
    )

    objects = FirmasQuerySet.as_manager()

    class Meta:
        ordering = ["-recibida_en", "-pk"]
        verbose_name = "firma"
        verbose_name_plural = "firmas"
        indexes = [models.Index(fields=["content_type", "object_id", "rol"], name="dm_firmas_objeto")]
        # Cada cadena de un rol empieza en una sola firma que no reemplaza a nadie; con `reemplaza` único, dos firmas
        # simultáneas no quedan vigentes las dos aunque la base no tenga candados de fila (SQLite).
        constraints = [
            models.UniqueConstraint(
                fields=["content_type", "object_id", "rol"],
                condition=models.Q(reemplaza__isnull=True),
                name="dm_firmas_primera_por_rol",
            )
        ]

    def __str__(self) -> str:
        return f"{self.nombre} ({self.rol})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise FirmaInmutable("Las firmas no se editan: firma otra vez para reemplazarla.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise FirmaInmutable("Las firmas no se borran.")

    @property
    def reemplazada(self) -> bool:
        try:
            return self.reemplazada_por is not None
        except Firma.DoesNotExist:
            return False
