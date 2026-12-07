"""djangom.pagos bajo volumen: los saldos se filtran, ordenan, paginan y suman en la base, y dan lo mismo que el cálculo
en Python (saldos._pendientes_en_python, el de antes).

Banco de carga 2026-10-31 (30 mil ventas, 55 mil pagos, 1 vCPU): la bandeja, su Excel, la antigüedad, «Registrar
cobro» sin cliente, el filtro «Con saldo por cobrar» de ventas, el estado de cuenta y la pestaña «Cuenta» leían cada
documento abierto y sus pagos en Python en cada petición. Aquí cada ruta corre con N y con 3N documentos y el número de
consultas tiene que ser el mismo.
"""

from datetime import date, timedelta

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.apps import _con_saldo
from djangom.pagos.models import Direccion
from djangom.pagos.vistas_cobro import clientes_con_saldo
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Venta

from .pagos_base import FETCH, Base, D, momento


def _firma(p) -> tuple:
    return (type(p.documento), p.documento.pk, p.total, p.pagado, p.saldo, p.fecha, p.vence, p.dias_vencido, p.tramo)


class EquivalenciaTest(Base):
    """Banco de carga 2026-10-31: saldos.Pendientes (en la base) contra el cálculo en Python, caso por caso."""

    def setUp(self):
        hoy = timezone.localdate()
        self.hoy = hoy
        self.exacto = self.pedido_de(4, hoy - timedelta(days=40))  # 200, pagado justo: saldo 0
        pagos.registrar_cobro(self.cliente, "200", documentos=[(self.exacto, None)], fecha=hoy - timedelta(days=39))
        self.parcial = self.pedido_de(20, hoy - timedelta(days=100), 30)  # vence hace 70 días: 61-90
        pagos.registrar_cobro(self.cliente, "333.33", documentos=[(self.parcial, "333.33")], fecha=hoy - timedelta(10))
        self.credito = self.pedido_de(2, hoy - timedelta(days=20), 30)  # por vencer por los días de crédito
        self.vencido = self.pedido_de(2, hoy - timedelta(days=31))  # contado: 31-60
        self.cancelado = self.pedido_de(6, hoy - timedelta(days=15))  # cobrado y cancelado: saldo negativo
        pagos.registrar_cobro(self.cliente, "300", documentos=[(self.cancelado, None)], fecha=hoy - timedelta(days=14))
        ventas.cancelar(self.cancelado, self.vendedor, "Se canceló")
        Venta.objects.filter(pk=self.cancelado.pk).update(cancelada_el=momento(hoy - timedelta(days=5)))
        self.revertido = self.pedido_de(8, hoy - timedelta(days=95))  # su cobro se revirtió: debe todo, más de 90
        cobro = pagos.registrar_cobro(
            self.cliente, "400", documentos=[(self.revertido, None)], fecha=hoy - timedelta(9)
        )
        pagos.revertir(cobro[0], "Cheque sin fondos", self.tesorero, fecha=hoy - timedelta(days=8))
        self.aplicado = self.pedido_de(10, hoy - timedelta(days=3))  # 500 con anticipo aplicado de 120
        anticipo = pagos.registrar_cobro(self.cliente, "150", documentos=[], anticipo=True, fecha=hoy - timedelta(4))
        pagos.aplicar_anticipo(anticipo[0], self.aplicado, "120", fecha=hoy - timedelta(days=2))
        self.dolares = self.pedido_de(3, hoy - timedelta(days=12), moneda="USD", tipo_cambio=D("17"), precio="10")
        self.futuro = self.pedido_de(1, hoy + timedelta(days=3))  # exigible después de hoy
        self.otro = self.pedido_de(5, hoy - timedelta(days=61), cliente=self.otro_cliente)

    def comparar(self, al, **filtros):
        python = saldos._pendientes_en_python(Direccion.COBRO, al=al, **filtros)
        base = saldos.Pendientes(Direccion.COBRO, al=al, **filtros)
        self.assertFalse(base.en_python)
        self.assertEqual([_firma(p) for p in base], [_firma(p) for p in python])
        self.assertEqual([_firma(p) for p in base[0:100]], [_firma(p) for p in python])
        self.assertEqual(base.count(), len(python))
        return python

    def test_mismos_pendientes_a_cada_corte(self):
        for dias in (-3, 0, 6, 9, 13, 40, 41, 96, 120):
            al = self.hoy - timedelta(days=dias)
            for moneda in (None, "MXN", "USD"):
                with self.subTest(al=al, moneda=moneda):
                    self.comparar(al, moneda=moneda)
                    self.comparar(al, moneda=moneda, con_saldo=False)
                    self.comparar(al, moneda=moneda, contacto=self.cliente)

    def test_bordes_de_saldo(self):
        lista = {p.documento.pk: p for p in self.comparar(self.hoy)}
        self.assertNotIn(self.exacto.pk, lista)  # saldo exacto cero
        self.assertNotIn(self.futuro.pk, lista)  # todavía no exigible
        self.assertEqual(lista[self.parcial.pk].saldo, D("666.67"))
        self.assertEqual(lista[self.cancelado.pk].saldo, D("-300.00"))  # pagado de más
        self.assertEqual(lista[self.revertido.pk].saldo, D("400.00"))
        self.assertEqual(lista[self.aplicado.pk].saldo, D("380.00"))
        self.assertEqual(lista[self.dolares.pk].moneda, "USD")
        self.assertEqual(lista[self.credito.pk].tramo, "por_vencer")
        self.assertEqual(lista[self.vencido.pk].tramo, "31_60")
        self.assertEqual(lista[self.parcial.pk].tramo, "61_90")
        self.assertEqual(lista[self.revertido.pk].tramo, "mas_90")
        # Fecha de corte: el día del cobro el pedido estaba saldado; el del reverso vuelve a deber todo.
        self.assertNotIn(self.revertido.pk, {p.documento.pk for p in self.comparar(self.hoy - timedelta(days=9))})
        al_reverso = {p.documento.pk: p for p in self.comparar(self.hoy - timedelta(days=8))}
        self.assertEqual(al_reverso[self.revertido.pk].saldo, D("400.00"))

    def test_filtros_de_la_bandeja_y_sumas(self):
        python = saldos._pendientes_en_python(Direccion.COBRO, al=self.hoy)
        claves = ["", "vencidos", *saldos.DIAS_TRAMO]
        for vencimiento in claves:
            for desde, hasta in ((None, None), (self.hoy - timedelta(days=60), self.hoy - timedelta(days=10))):
                with self.subTest(vencimiento=vencimiento, desde=desde):
                    base = saldos.Pendientes(Direccion.COBRO, al=self.hoy, positivos=True, vencimiento=vencimiento,
                                             desde=desde, hasta=hasta)  # fmt: skip
                    esperado = [
                        p for p in python
                        if p.saldo > 0 and (desde is None or desde <= p.fecha <= hasta)
                        and (not vencimiento or (p.vencido if vencimiento == "vencidos" else p.tramo == vencimiento))
                    ]  # fmt: skip
                    self.assertEqual([_firma(p) for p in base], [_firma(p) for p in esperado])
        grupos = saldos.Pendientes(Direccion.COBRO, al=self.hoy).agrupar("contacto", "moneda", "tramo")
        esperado: dict = {}
        for p in python:
            g = esperado.setdefault((p.documento.cliente_id, p.moneda, p.tramo), [0, D("0")])
            g[0] += 1
            g[1] += p.saldo
        self.assertEqual({(g["contacto"], g["moneda"], g["tramo"]): [g["n"], g["saldo"]] for g in grupos}, esperado)

    def test_saldo_de_contacto_y_cuentas(self):
        python = saldos._pendientes_en_python(Direccion.COBRO, al=self.hoy, contacto=self.cliente, moneda="MXN")
        s = saldos.saldo_de_contacto(self.cliente)
        self.assertEqual(s.por_cobrar, sum((p.saldo for p in python if p.saldo > 0), D("0")))
        self.assertEqual(s.vencido, sum((p.saldo for p in python if p.saldo > 0 and p.vencido), D("0")))
        self.assertEqual(s.a_favor, D("30.00") + D("300.00"))  # lo que queda del anticipo y lo pagado de más
        cuentas = {(c["direccion"], c["moneda"]): c["saldo"] for c in saldos.cuentas_de(self.cliente)}
        self.assertEqual(cuentas[("cobro", "MXN")], s)
        self.assertEqual(set(cuentas), {("cobro", "MXN")})  # USD sin pagos: no sale, como antes

    def test_varias_fuentes_en_un_mismo_lado(self):
        """La unión de varias fuentes ordena y corta igual que el cálculo en Python (las ventas partidas en dos)."""
        from dataclasses import replace

        from djangom.pagos.fuentes import fuente_de

        f = fuente_de(self.parcial)
        uno = replace(f, abiertos=lambda qs: qs.filter(aceptada_el__isnull=False, cliente=self.cliente))
        dos = replace(f, abiertos=lambda qs: qs.filter(aceptada_el__isnull=False).exclude(cliente=self.cliente))
        base = saldos.Pendientes(Direccion.COBRO, al=self.hoy)
        base.fuentes = [uno, dos]
        esperado = [_firma(p) for p in saldos._pendientes_en_python(Direccion.COBRO, al=self.hoy)]
        self.assertEqual(base.count(), len(esperado))
        self.assertEqual([_firma(p) for p in base], esperado)
        self.assertEqual([_firma(p) for p in base[0:3]], esperado[0:3])
        self.assertEqual([_firma(p) for p in base[2:100]], esperado[2:])


class ConsultasTest(Base):
    """Banco de carga 2026-10-31: el número de consultas de cada ruta no crece con los documentos."""

    def poblar(self, n):
        hoy = timezone.localdate()
        for i in range(n):
            v = self.pedido_de(2 + i, hoy - timedelta(days=5 + 17 * i), 30 if i % 2 else 0)
            if i % 3 == 0:
                pagos.registrar_cobro(self.cliente, "10", documentos=[(v, "10")], fecha=hoy - timedelta(days=1))
            otro = self.pedido_de(1, hoy - timedelta(days=3 + i), cliente=self.otro_cliente)
            if i % 2:
                pagos.registrar_cobro(self.otro_cliente, "50", documentos=[(otro, None)], fecha=hoy)
            pagos.registrar_cobro(self.cliente, "5", documentos=[], anticipo=True, fecha=hoy)

    def consultas(self, hacer) -> int:
        with CaptureQueriesContext(connection) as c:
            hacer()
        return len(c.captured_queries)

    def medir(self, rutas: dict) -> None:
        self.poblar(3)
        for f in rutas.values():  # cachés de la primera vez (ContentType, permisos)
            f()
        antes = {k: self.consultas(f) for k, f in rutas.items()}
        self.poblar(6)
        despues = {k: self.consultas(f) for k, f in rutas.items()}
        self.assertEqual(despues, antes)

    def test_pantallas(self):
        self.client.force_login(self.tesorero)
        get = self.client.get
        rutas = {
            "bandeja": lambda: self.assertEqual(get(reverse("djangom_pagos:bandeja")).status_code, 200),
            "bandeja_json": lambda: get(reverse("djangom_pagos:bandeja"), {"vencimiento": "vencidos"}, **FETCH),
            "exportar": lambda: self.assertEqual(get(reverse("djangom_pagos:exportar")).status_code, 200),
            "antiguedad": lambda: self.assertEqual(get(reverse("djangom_pagos:antiguedad")).status_code, 200),
            "cobrar_sin_cliente": lambda: self.assertEqual(get(reverse("djangom_pagos:cobrar")).status_code, 200),
            "cuenta": lambda: self.assertEqual(get(reverse("djangom_pagos:cuenta", args=[self.cliente.pk])).status_code, 200),
        }  # fmt: skip
        # El Excel escribe una fila por documento pero sin consultas por fila; su conteo también tiene que quedarse.
        self.medir(rutas)

    def test_lecturas(self):
        al = timezone.localdate()
        rutas = {
            "con_saldo": lambda: list(_con_saldo(None, Venta.objects.all())),
            "clientes_con_saldo": lambda: clientes_con_saldo(self.tesorero),
            "antiguedad": lambda: saldos.antiguedad(al),
            "cuentas_de": lambda: saldos.cuentas_de(self.cliente),
            "estado_de_cuenta": lambda: saldos.estado_de_cuenta(self.cliente, type("P", (), {"desde": date(2020, 1, 1), "hasta": al})()),
            "anticipos": lambda: saldos.anticipos_con_disponible(self.cliente, Direccion.COBRO),
            "repartir": lambda: pagos.repartir(self.cliente, "1", documentos=[(v, "0.01") for v in Venta.objects.filter(cliente=self.cliente)[:2]], anticipo=True),
        }  # fmt: skip
        self.medir(rutas)

    def test_repartir_explicito_una_consulta_por_fuente(self):
        self.poblar(3)
        docs = list(Venta.objects.filter(cliente=self.cliente))
        uno = self.consultas(lambda: pagos.repartir(self.cliente, "1", documentos=[(docs[0], "0.01")], anticipo=True))
        todos = self.consultas(
            lambda: pagos.repartir(self.cliente, "0.03", documentos=[(d, "0.01") for d in docs], anticipo=True)
        )
        self.assertEqual(todos, uno)

    def test_con_saldo_da_lo_mismo(self):
        self.poblar(3)
        esperado = {
            p.documento.pk for p in saldos._pendientes_en_python("cobro", al=timezone.localdate()) if p.saldo > 0
        }
        self.assertEqual(set(_con_saldo(None, Venta.objects.all()).values_list("pk", flat=True)), esperado)


class PaginaEnLaBaseTest(Base):
    """Banco de carga 2026-10-31: la bandeja lee de la base solo la página, no todos los documentos con saldo."""

    def test_la_bandeja_pide_la_pagina_con_limit(self):
        for i in range(4):
            self.pedido_de(1 + i, timezone.localdate() - timedelta(days=i))
        self.client.force_login(self.tesorero)
        with CaptureQueriesContext(connection) as c:
            datos = self.client.get(reverse("djangom_pagos:bandeja"), **FETCH).json()
        self.assertEqual(datos["total"], 4)
        lecturas = [
            q["sql"] for q in c.captured_queries if "djangom_ventas_venta" in q["sql"] and "dm_pagado" in q["sql"]
        ]
        self.assertTrue(lecturas)
        self.assertTrue(all("LIMIT" in q or "COUNT(" in q or "SUM(" in q for q in lecturas), lecturas)
