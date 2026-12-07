"""El acumulado de cobros por venta (pagos.AcumuladoVenta) y las columnas guardadas de la venta (dia_pedido y vence).

Banco de carga (2026-10-31): la bandeja de cobranza tardaba 200 ms en local (p50 6.7 s en el VPS) porque sumaba los pagos
de las 22 mil ventas abiertas por subconsulta y convertía la zona horaria de cada fila en cada una de sus tres
consultas. Ahora lee lo cobrado del acumulado, el día y el vencimiento de columnas guardadas, y cuenta con el mismo
GROUP BY del resumen. Estas pruebas cuidan que dé lo mismo que la tabla de pagos y que el cálculo en Python.
"""

from datetime import timedelta
from unittest import mock

from django.db import connection
from django.db.models import Max, Sum
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.fuentes import fuente_de
from djangom.pagos.models import AcumuladoVenta, Direccion, Pago, Tipo, recalcular_acumulados
from djangom.ventas.models import Venta

from .pagos_base import Base, D, momento


def _firma(p) -> tuple:
    return (p.documento.pk, p.total, p.pagado, p.saldo, p.fecha, p.vence, p.dias_vencido, p.tramo)


class AcumuladoTest(Base):
    def setUp(self):
        self.hoy = hoy = timezone.localdate()
        self.parcial = self.pedido_de(20, hoy - timedelta(days=100), 30)
        pagos.registrar_cobro(self.cliente, "100", documentos=[(self.parcial, "100")], fecha=hoy - timedelta(days=10))
        pagos.registrar_cobro(self.cliente, "50", documentos=[(self.parcial, "50")], fecha=hoy - timedelta(days=2))
        self.revertido = self.pedido_de(8, hoy - timedelta(days=95))
        cobro = pagos.registrar_cobro(
            self.cliente, "400", documentos=[(self.revertido, None)], fecha=hoy - timedelta(9)
        )
        pagos.revertir(cobro[0], "Cheque sin fondos", self.tesorero, fecha=hoy - timedelta(days=8))
        self.aplicado = self.pedido_de(10, hoy - timedelta(days=3))
        anticipo = pagos.registrar_cobro(self.cliente, "150", documentos=[], anticipo=True, fecha=hoy - timedelta(4))
        pagos.aplicar_anticipo(anticipo[0], self.aplicado, "120", fecha=hoy - timedelta(days=1))
        self.sin_pagos = self.pedido_de(3, hoy - timedelta(days=40), 15)

    def esperado(self) -> dict:
        filas = (
            Pago.objects.filter(direccion=Direccion.COBRO, venta__isnull=False)
            .order_by().values("venta_id").annotate(c=Sum("monto"), h=Max("fecha"))
        )  # fmt: skip
        return {f["venta_id"]: (f["c"], f["h"]) for f in filas}

    def actual(self) -> dict:
        return {a.venta_id: (a.cobrado, a.hasta) for a in AcumuladoVenta.objects.all()}

    def test_loaddata_rehace_el_acumulado(self):
        """Consejo (2026-10-31): loaddata guarda con raw=True sin pasar por Pago.save; una restauración desde fixtures
        dejaba la venta sin acumulado y la bandeja la mostraba sin cobros."""
        from django.core import serializers

        datos = serializers.serialize("json", Pago.objects.filter(venta=self.parcial))
        AcumuladoVenta.objects.filter(venta=self.parcial).delete()
        for objeto in serializers.deserialize("json", datos):
            objeto.save()
        self.assertEqual(self.actual(), self.esperado())

    def test_una_pagina_omite_lo_que_se_saldo_entre_las_dos_lecturas(self):
        """Consejo (2026-10-31): la página lee los pks y luego los documentos; uno que se saldó en medio daba KeyError."""
        lista = saldos.Pendientes(Direccion.COBRO, positivos=True)
        completa = [p.documento.pk for p in lista[0:10]]
        leer = saldos.Pendientes._leer

        def sin_el_primero(self, fuente, qs):
            return [p for p in leer(self, fuente, qs) if p.documento.pk != completa[0]]

        with mock.patch.object(saldos.Pendientes, "_leer", sin_el_primero):
            self.assertEqual([p.documento.pk for p in lista[0:10]], completa[1:])

    def test_recalcular_por_comando(self):
        """Tras desplegar la 0003 con cobros entrando, `recalcular_acumulados` deja el acumulado igual a los pagos."""
        from django.core.management import call_command

        AcumuladoVenta.objects.all().delete()
        call_command("recalcular_acumulados", stdout=__import__("io").StringIO())
        self.assertEqual(self.actual(), self.esperado())

    def test_recalcular_bloquea_el_acumulado_antes_de_sumar(self):
        """Consejo 2026-10-31: el upsert sin candado pisaba un Pago.save simultáneo, que suma con UPDATE F(). Cada lote
        bloquea sus filas del acumulado (FOR UPDATE) antes de sumar los pagos; en SQLite no hay FOR UPDATE y basta
        que quede igual a la tabla de pagos."""
        AcumuladoVenta.objects.filter(venta=self.parcial).update(cobrado=D("0"))
        with CaptureQueriesContext(connection) as capturadas:
            recalcular_acumulados()
        self.assertEqual(self.actual(), self.esperado())
        if connection.features.has_select_for_update:
            sql = [q["sql"] for q in capturadas]
            candado = next(i for i, q in enumerate(sql) if "FOR UPDATE" in q and "acumuladoventa" in q.lower())
            suma = next(i for i, q in enumerate(sql) if "SUM(" in q.upper() and "pago" in q.lower())
            self.assertLess(candado, suma)

    def test_igual_a_la_tabla_de_pagos(self):
        """Banco de carga (2026-10-31): cobros, reversos y anticipos aplicados dejan el acumulado igual a la suma."""
        self.assertEqual(self.actual(), self.esperado())
        self.assertNotIn(self.sin_pagos.pk, self.actual())
        self.assertEqual(self.actual()[self.revertido.pk][0], D("0"))

    def test_bulk_create_y_recalcular(self):
        """Banco de carga (2026-10-31): una carga masiva (la siembra) rehace el acumulado de sus ventas."""
        Pago.objects.bulk_create([
            Pago(folio="CARGA-1", direccion=Direccion.COBRO, tipo=Tipo.ABONO, contacto=self.cliente, venta=v,
                 monto=D("7.5"), fecha=self.hoy)
            for v in (self.sin_pagos, self.parcial)
        ])  # fmt: skip
        self.assertEqual(self.actual(), self.esperado())
        AcumuladoVenta.objects.all().delete()
        recalcular_acumulados()
        self.assertEqual(self.actual(), self.esperado())

    def test_a_una_fecha_anterior_al_ultimo_pago(self):
        """Banco de carga (2026-10-31): antes del último pago, el acumulado no sirve y se suman los pagos hasta `al`."""
        for dias in (0, 2, 5, 9, 30):
            al = self.hoy - timedelta(days=dias)
            python = saldos._pendientes_en_python(Direccion.COBRO, al=al)
            base = saldos.Pendientes(Direccion.COBRO, al=al)
            self.assertEqual([_firma(p) for p in base], [_firma(p) for p in python], al)
            self.assertEqual([_firma(p) for p in base[0:100]], [_firma(p) for p in python], al)

    def test_el_resumen_trae_el_conteo(self):
        """Banco de carga (2026-10-31): agrupar parte todo el conjunto; el count() del Paginator ya no consulta."""
        lista = saldos.Pendientes(Direccion.COBRO, positivos=True)
        n = sum(g["n"] for g in lista.agrupar("tramo"))
        with CaptureQueriesContext(connection) as consultas:
            self.assertEqual(lista.count(), n)
        self.assertEqual(len(consultas), 0)
        self.assertEqual(n, len([p for p in saldos._pendientes_en_python(Direccion.COBRO, al=self.hoy) if p.saldo > 0]))


class ColumnasGuardadasTest(Base):
    def test_dia_pedido_y_vence_como_en_python(self):
        """Banco de carga (2026-10-31): las columnas guardadas dan el día y el vencimiento de la fuente, también cerca de
        la medianoche local y al cambiar la fecha de aceptación."""
        hoy = timezone.localdate()
        ventas = [self.pedido_de(1, hoy - timedelta(days=d), c) for d, c in ((0, 0), (10, 30), (400, 7))]
        cotizacion = self.pedido_de(1)
        Venta.objects.filter(pk=cotizacion.pk).update(aceptada_el=None)
        tarde = self.pedido_de(1)
        Venta.objects.filter(pk=tarde.pk).update(aceptada_el=momento(hoy) + timedelta(hours=11, minutes=59))
        fuente = fuente_de(ventas[0])
        for v in Venta.objects.filter(pk__in=[*(v.pk for v in ventas), cotizacion.pk, tarde.pk]):
            self.assertEqual(v.dia_pedido, fuente.fecha(v), v.pk)
            self.assertEqual(v.vence, fuente.vencimiento(v), v.pk)
        self.assertIsNone(Venta.objects.get(pk=cotizacion.pk).vence)
