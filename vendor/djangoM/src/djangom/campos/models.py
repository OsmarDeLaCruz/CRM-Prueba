"""La definición de un campo personalizado. Los valores viven en el `extra` de cada registro, no aquí."""

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

PREFIJO = "campo_"
# Cabe en un lookup de JSON sin escapar y, con el prefijo, ninguna clave coincide con un lookup de Django («in», «gt»).
validar_clave = RegexValidator(r"^[a-z][a-z0-9_]*\Z", "Usa minúsculas, números y guion bajo; empieza con una letra.")
# El tipo fija cómo se guardó cada valor: cambiarlo dejaría en `extra` valores que su tipo nuevo no sabe leer.
INMUTABLES = ("modelo", "clave", "tipo")


class Tipo(models.TextChoices):
    TEXTO = "texto", "Texto"
    NUMERO = "numero", "Número entero"
    DECIMAL = "decimal", "Decimal"
    FECHA = "fecha", "Fecha"
    BOOLEANO = "booleano", "Sí o no"
    OPCION = "opcion", "Opción"
    OPCION_MULTIPLE = "opcion_multiple", "Opción múltiple"
    USUARIO = "usuario", "Usuario"


CON_OPCIONES = (Tipo.OPCION, Tipo.OPCION_MULTIPLE)


class CampoPersonalizado(models.Model):
    modelo = models.CharField(max_length=100, help_text="«app_label.modelo» del registro destino.")
    clave = models.CharField(max_length=60, validators=[validar_clave])
    etiqueta = models.CharField(max_length=120)
    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    # [{"valor": "alta", "etiqueta": "Alta", "activa": true}]; una opción retirada sigue aquí con activa=false.
    opciones = models.JSONField(default=list, blank=True)
    requerido = models.BooleanField(default=False)
    orden = models.PositiveIntegerField(default=0)
    activo = models.BooleanField(default=True)
    ayuda = models.CharField(max_length=300, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "campo personalizado"
        verbose_name_plural = "campos personalizados"
        ordering = ("modelo", "orden", "pk")
        constraints = [models.UniqueConstraint(fields=("modelo", "clave"), name="djangom_campos_clave_por_modelo")]

    def __str__(self) -> str:
        return f"{self.etiqueta} ({self.modelo})"

    def save(self, *args, **kwargs):
        # Aquí y no solo en el servicio: un script o el admin de un proyecto tampoco deben dejar valores huérfanos.
        if self.pk is not None:
            filtro = {nombre: getattr(self, nombre) for nombre in INMUTABLES}
            guardado = type(self)._base_manager.filter(pk=self.pk)
            if guardado.exists() and not guardado.filter(**filtro).exists():
                raise ValidationError("La clave, el modelo y el tipo de un campo no cambian tras crearse.")
        super().save(*args, **kwargs)

    @property
    def llave(self) -> str:
        """La llave en `extra`, y el nombre del campo en formularios, exportes e importaciones."""
        return f"{PREFIJO}{self.clave}"

    @property
    def con_opciones(self) -> bool:
        return self.tipo in CON_OPCIONES

    def opciones_vigentes(self) -> list[dict]:
        return [o for o in self.opciones if o.get("activa", True)]
