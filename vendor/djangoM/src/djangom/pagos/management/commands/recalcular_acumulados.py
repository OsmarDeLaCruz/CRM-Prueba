"""Rehace pagos.AcumuladoVenta desde la tabla de pagos: `manage.py recalcular_acumulados`.

Correrlo una vez después de desplegar la migración 0003 si el sistema siguió cobrando durante el despliegue: los workers
con el código anterior registran pagos sin sumar al acumulado, y la bandeja mostraría esas ventas sin el cobro. También
sirve tras escribir pagos por SQL. Es idempotente: la tabla de pagos es la única fuente.

Es seguro correrlo con cobros en curso (consejo 2026-10-31): va por lotes de ventas y cada lote bloquea sus filas del
acumulado antes de sumar, así que un Pago.save simultáneo espera y suma encima, o ya entró en la suma.
"""

from django.core.management.base import BaseCommand
from django.db import DEFAULT_DB_ALIAS

from djangom.pagos.models import recalcular_acumulados


class Command(BaseCommand):
    help = "Rehace el acumulado de cobros por venta desde la tabla de pagos."

    def add_arguments(self, parser):
        parser.add_argument("--database", default=DEFAULT_DB_ALIAS)

    def handle(self, *args, database, **opciones):
        recalcular_acumulados(using=database)
        self.stdout.write("Acumulado de cobros rehecho desde la tabla de pagos.")
