from django.conf import settings
from django.db import models


class VistaGuardada(models.Model):
    """Una vista de una lista: su querystring normalizado (`registro.normalizar`) con nombre. La compartida la ven todos
    los que pueden ver la lista; solo su dueño la edita o la borra."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="vistas_guardadas")
    ruta = models.CharField(max_length=200, help_text="Nombre de URL de la lista («fianzas:lista»).")
    nombre = models.CharField(max_length=80)
    consulta = models.TextField(blank=True, help_text="Querystring normalizado, sin página.")
    compartida = models.BooleanField(default=False)
    orden = models.PositiveIntegerField(default=0)
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "vista guardada"
        verbose_name_plural = "vistas guardadas"
        ordering = ("orden", "creada", "pk")
        constraints = [
            models.UniqueConstraint(fields=("usuario", "ruta", "nombre"), name="djangom_vistas_nombre_unico"),
        ]
        indexes = [models.Index(fields=("ruta", "compartida"), name="djangom_vistas_compartidas")]

    def __str__(self) -> str:
        return self.nombre
