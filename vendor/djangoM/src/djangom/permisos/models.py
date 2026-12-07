"""Ancla de los permisos de módulo: un modelo sin tabla al que se cuelgan los auth.Permission declarados.

Un auth.Permission necesita un ContentType. Con un ContentType sin modelo, `remove_stale_contenttypes` lo tomaría por
huérfano y lo borraría en cascada con sus permisos y con lo que cada grupo tenía asignado. Con este modelo (sin tabla:
`managed = False`, nunca se consulta) el ContentType es legítimo y el admin muestra «djangom_permisos | módulo | Ver
Ventas».
"""

from django.conf import settings
from django.db import models

from ._registro import NIVELES


class ModuloAncla(models.Model):
    class Meta:
        managed = False
        default_permissions = ()
        verbose_name = "módulo"
        verbose_name_plural = "módulos"

    def __str__(self) -> str:
        return "módulo"


class AjusteDePermisos(models.Model):
    """El nivel de una cuenta en un módulo, en lugar del que le da su rol: más (dar) o menos (quitar, «ninguno» lo
    esconde). Solo se guarda lo que difiere del rol; lo escribe `cuentas.guardar_ajustes`. `puede` lo lee en su misma
    consulta única, y manda también sobre los permisos sueltos de ese módulo (un permiso del admin no devuelve lo que
    el ajuste quitó). No aplica a un superusuario ni a un rol `todo` (coebsa 095fe22, `nucleo/ajustes.py`)."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ajustes_de_permisos")
    modulo = models.CharField(max_length=60)
    nivel = models.CharField(max_length=20, choices=[(n, n) for n in NIVELES])

    class Meta:
        # Sus auth.Permission se mezclarían con los de módulo (misma app): lo gestiona `cuentas`, no el admin.
        default_permissions = ()
        verbose_name = "ajuste de permisos"
        verbose_name_plural = "ajustes de permisos"
        constraints = [models.UniqueConstraint(fields=["usuario", "modulo"], name="djangom_permisos_ajuste_unico")]

    def __str__(self) -> str:
        return f"{self.modulo}: {self.nivel}"
