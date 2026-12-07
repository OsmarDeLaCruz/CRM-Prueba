"""La concesión: lo que una persona autorizó a un cliente de IA (Claude, ChatGPT) al consentir, con su alcance.

Se liga a la familia de refresh tokens de django-oauth-toolkit, que sobrevive a la rotación: cada access token que sale
de esa familia corre con `token_id="oauth:<concesión>"` y con este alcance. Una concesión sin familia es un
consentimiento cuyo código nunca se canjeó: no da acceso a nada.
"""

from django.conf import settings
from django.db import models
from oauth2_provider.settings import oauth2_settings


class Concesion(models.Model):
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="concesiones_mcp")
    aplicacion = models.ForeignKey(oauth2_settings.APPLICATION_MODEL, on_delete=models.CASCADE, related_name="+")
    cliente = models.CharField(max_length=300, blank=True)  # host del client_id o del redirect: lo que vio la persona
    recurso = models.CharField(max_length=500)
    alcance = models.JSONField()
    codigo = models.CharField(max_length=64, blank=True, db_index=True)  # sha256 del código de autorización
    familia = models.UUIDField(null=True, blank=True, unique=True)
    creada = models.DateTimeField(auto_now_add=True)
    ultimo_uso = models.DateTimeField(null=True, blank=True)
    revocada_en = models.DateTimeField(null=True, blank=True)
    revocada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        verbose_name = "concesión MCP"
        verbose_name_plural = "concesiones MCP"
        ordering = ["-creada", "-pk"]

    def __str__(self):
        return f"{self.cliente or self.aplicacion_id} → {self.usuario_id}"
