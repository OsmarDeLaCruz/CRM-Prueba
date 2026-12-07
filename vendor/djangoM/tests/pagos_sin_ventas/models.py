"""El pedido propio del CRM (va por la FK `Pago.venta`, PAGOS_MODELO_VENTA) y una orden que va por la referencia
genérica: los dos caminos de `fuentes` sin djangom.ventas."""

from decimal import Decimal

from django.db import models


class Pedido(models.Model):
    folio = models.CharField(max_length=20)
    cliente = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="+")
    fecha = models.DateField()
    dias_credito = models.PositiveIntegerField(default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    moneda = models.CharField(max_length=3, default="MXN")

    def __str__(self) -> str:
        return self.folio


class Orden(models.Model):
    folio = models.CharField(max_length=20)
    cliente = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="+")
    fecha = models.DateField()
    total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    moneda = models.CharField(max_length=3, default="MXN")

    def __str__(self) -> str:
        return self.folio
