"""El mixin de un documento con organización. Sin modelos concretos: ventas, compras y pagos lo importan al cargarse, y
sin la app instalada tiene que llegar hasta el system check en vez de tronar en el import."""

from django.db import models


class PorOrganizacion(models.Model):
    """Nullable: lo anterior a la primera organización queda sin ella y se sigue viendo. PROTECT: una organización con
    historia se desactiva, no se borra. No se edita a mano: un documento no cambia de razón social."""

    organizacion = models.ForeignKey(
        "djangom_organizacion.Organizacion", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False, verbose_name="organización",
    )  # fmt: skip

    class Meta:
        abstract = True
