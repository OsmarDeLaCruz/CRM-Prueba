"""Lo que comparten los modelos de documentos (ventas, compras). Sin modelos propios ni migraciones."""

from decimal import Decimal

from django.db import models

# Los montos del documento y de sus partidas: los escribe solo el recálculo (djangom.impuestos).
DINERO = {"max_digits": 14, "decimal_places": 2, "default": Decimal("0.00"), "editable": False}
# Precio unitario y cantidad con 4 decimales (docs/dominio.md; Creativo H151: el precio por pieza de un millar).
CUATRO = {"max_digits": 14, "decimal_places": 4}


class Condicion(models.TextChoices):
    CONTADO = "contado", "Contado"
    CREDITO = "credito", "Crédito"
