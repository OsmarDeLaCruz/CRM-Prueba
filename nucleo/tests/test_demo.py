"""La demo de negocio se siembra completa y otra corrida no duplica nada."""

import io

from django.core.management import call_command

from comercial.models import Cotizacion
from finanzas.models import CostoVenta
from nucleo.tests.base import Base
from operacion.models import Remision


class Demo(Base):
    def test_idempotente_y_completa(self):
        call_command("sembrar_demo", stdout=io.StringIO())
        conteos = (Cotizacion.objects.count(), Remision.objects.count(), CostoVenta.objects.count())
        self.assertGreaterEqual(conteos[0], 25)
        self.assertEqual(set(Remision.objects.values_list("tipo", flat=True)), {"venta", "prestamo", "prueba", "traslado"})
        self.assertTrue(Cotizacion.objects.filter(version=2).exists())
        # Una venta, una fila de costo, aunque haya V2 y remisiones facturadas de la misma venta.
        self.assertEqual(CostoVenta.objects.count(), Cotizacion.objects.filter(convertida_en__isnull=False).count())
        call_command("sembrar_demo", stdout=io.StringIO())
        self.assertEqual(conteos, (Cotizacion.objects.count(), Remision.objects.count(), CostoVenta.objects.count()))
