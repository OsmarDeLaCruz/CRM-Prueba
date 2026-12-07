"""djangom.inventario: kardex, existencias, recálculo y conteo con consultas que no crecen con los datos.

Banco de carga 2026-10-31 (5 mil productos, 157 mil movimientos, 1 vCPU): el kardex leía todos los movimientos del
producto y buscaba sus reversos con un IN de instancias; la lista de existencias ejecutaba la agrupación con sus Sum
y su HAVING para contar, para la página y para los totales; recalcular con `corregir` bloqueaba todas las
existencias mientras rehacía el libro; y aplicar un conteo hacía una docena de consultas por partida.
"""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from djangom.auditoria import historial
from djangom.catalogo.models import Producto
from djangom.inventario import servicios
from djangom.inventario.models import Existencia, Movimiento
from tests.test_inventario import Base, candados, producto
from tests.test_inventario_vistas import Base as BaseVistas
from tests.test_inventario_vistas import url

D = Decimal


def kardex_anterior(producto, almacen=None, desde=None, hasta=None):
    """El kardex como se calculaba antes, en Python y en orden de pk: la referencia de los mismos números."""
    almacen_id = almacen.pk if almacen is not None else None
    entra, sale = servicios._en(almacen_id)
    qs = Movimiento.objects.filter(producto=producto).filter(entra | sale)
    saldo = D("0")
    if desde is not None:
        saldo = sum((m.signo_en(almacen_id) for m in qs.filter(fecha__lt=servicios._inicio(desde))), D("0"))
        qs = qs.filter(fecha__gte=servicios._inicio(desde))
    if hasta is not None:
        qs = qs.filter(fecha__lt=servicios._inicio(hasta + timedelta(days=1)))
    inicial, filas = saldo, []
    for m in qs.order_by("pk"):
        neto = m.signo_en(almacen_id)
        traspaso = almacen_id is None and m.origen_id and m.destino_id
        saldo += neto
        filas.append((m.pk, m.cantidad if traspaso else max(neto, 0), m.cantidad if traspaso else max(-neto, 0),
                      saldo, Movimiento.objects.filter(revierte=m).exists()))  # fmt: skip
    return inicial, filas


def consultas(funcion) -> int:
    with CaptureQueriesContext(connection) as capturadas:
        funcion()
    return len(capturadas)


class KardexTests(Base):
    def mover(self, veces: int):
        for _ in range(veces):
            servicios.entrada(self.tornillo, self.central, 10, D("4.5"))
            servicios.traspaso(self.tornillo, self.central, self.tienda, D("2.25"))
            salida = servicios.salida(self.tornillo, self.central, 3)
            servicios.revertir(salida, self.usuario, "Devolución")
            servicios.salida(self.tornillo, self.tienda, D("0.5"))

    def test_mismos_numeros_con_reversos_traspasos_y_fecha_atrasada(self):
        self.mover(3)
        hoy = timezone.localdate()
        # Un movimiento con fecha atrasada (una importación, un reloj): pk alto, fecha de hace diez días.
        tardio = Movimiento.objects.filter(producto=self.tornillo).order_by("-pk")[1]
        with connection.cursor() as cursor:  # el modelo no deja editar movimientos ni con update()
            cursor.execute(
                f"UPDATE {Movimiento._meta.db_table} SET fecha = %s WHERE id = %s",
                [timezone.now() - timedelta(days=10), tardio.pk],
            )
        for almacen in (None, self.central, self.tienda):
            for desde, hasta in ((None, None), (hoy - timedelta(days=3), hoy), (None, hoy - timedelta(days=3)),
                                 (hoy - timedelta(days=30), None)):  # fmt: skip
                with self.subTest(almacen=almacen, desde=desde, hasta=hasta):
                    k = servicios.kardex_del_periodo(self.tornillo, almacen, desde, hasta)
                    filas = [(m.pk, m.entra, m.sale, m.saldo, m.revertido) for m in k.movimientos]
                    self.assertEqual((k.inicial, filas), kardex_anterior(self.tornillo, almacen, desde, hasta))
                    self.assertEqual(k.cantidad, len(filas))
                    self.assertEqual(k.final, filas[-1][3] if filas else k.inicial)

    def test_consultas_fijas(self):
        hoy = timezone.localdate()
        self.mover(2)
        con_n = consultas(lambda: servicios.kardex(self.tornillo, self.central, hoy - timedelta(days=1), hoy))
        self.mover(4)
        con_3n = consultas(lambda: servicios.kardex(self.tornillo, self.central, hoy - timedelta(days=1), hoy))
        self.assertEqual(con_n, con_3n)
        self.assertEqual(con_3n, 2)  # el agregado (inicial, final, cuántos) y los renglones


class RecalcularTests(Base):
    def test_corregir_bloquea_solo_lo_que_difiere(self):
        tuerca = producto("TUE-1")
        for prod in (self.tornillo, tuerca):
            servicios.entrada(prod, self.central, 10, D("3"))
            servicios.entrada(prod, self.tienda, 4, D("2"))
        Existencia.objects.filter(producto=tuerca, almacen=self.tienda).update(cantidad=D("9"))
        with candados() as pedidos:
            diferencias = servicios.recalcular_existencias(corregir=True, usuario=self.usuario)
        self.assertEqual([(d.producto_id, d.almacen_id, d.campo) for d in diferencias],
                         [(tuerca.pk, self.tienda.pk, "cantidad")])  # fmt: skip
        self.assertEqual(pedidos, [("existencia", {"producto_id": tuerca.pk, "almacen_id": self.tienda.pk})])
        self.assertEqual(self.ex(tuerca, self.tienda).cantidad, D("4"))
        self.sin_diferencias()

    def test_una_diferencia_que_ya_no_esta_bajo_candado_no_se_corrige(self):
        servicios.entrada(self.tornillo, self.central, 10, D("3"))
        Existencia.objects.filter(producto=self.tornillo).update(cantidad=D("7"))
        original = servicios._apartado

        def apartado_y_arreglo(productos=None):
            if productos is None:  # la pasada sin candado ya leyó el 7; alguien lo arregla antes del candado
                Existencia.objects.filter(producto=self.tornillo).update(cantidad=D("10"))
            return original(productos)

        with mock.patch.object(servicios, "_apartado", apartado_y_arreglo):
            self.assertEqual(servicios.recalcular_existencias(corregir=True), [])


class ConteoTests(Base):
    def aplicar(self, n: int) -> int:
        productos = [producto(f"C{n}-{i:03}") for i in range(n)]
        for prod in productos[: n // 2]:
            servicios.entrada(prod, self.central, 5, D("2"))
        conteo = servicios.crear_conteo(self.central)
        partidas = {p.producto_id: p.pk for p in conteo.partidas.all()}
        servicios.capturar_conteo(conteo, {partidas[p.pk]: str(i % 4 + 1) for i, p in enumerate(productos)})
        with CaptureQueriesContext(connection) as capturadas:
            movimientos = servicios.aplicar_conteo(conteo, self.usuario)
        self.assertEqual(len(movimientos), len({m.folio for m in movimientos}))
        self.sin_diferencias()
        return len(capturadas), len(movimientos)

    def test_consultas_por_partida(self):
        """Queda una consulta por partida a propósito: el candado de su existencia, en orden de producto_id (y su
        alta si no existía). Lo demás (folios, movimientos, saldos, bitácora) es fijo."""
        con_n, mov_n = self.aplicar(4)
        con_3n, mov_3n = self.aplicar(12)
        self.assertEqual((mov_n, mov_3n), (4, 12))
        # De las 8 partidas de más, la mitad tenía existencia (1 consulta) y la otra no (SELECT FOR UPDATE,
        # SAVEPOINT, INSERT, RELEASE): 4 × 1 + 4 × 4. Antes eran una docena por partida.
        self.assertEqual(con_3n - con_n, 4 * 1 + 4 * 4)

    def test_folios_seguidos_y_bitacora(self):
        servicios.entrada(self.tornillo, self.central, 10, D("4"))
        otro = producto("ZZZ-1")
        conteo = servicios.crear_conteo(self.central)
        partidas = {p.producto_id: p.pk for p in conteo.partidas.all()}
        servicios.capturar_conteo(conteo, {partidas[self.tornillo.pk]: "7", partidas[otro.pk]: "2"})
        movimientos = servicios.aplicar_conteo(conteo, self.usuario)
        self.assertEqual([m.folio for m in movimientos], ["INV-000002", "INV-000003"])
        self.assertEqual(servicios.entrada(otro, self.central, 1, 1).folio, "INV-000004")
        self.assertEqual(
            [historial(m).get().datos for m in movimientos], [{"producto": m.producto_id} for m in movimientos]
        )
        self.assertEqual(self.saldo(), (D("7"), D("4")))
        self.sin_diferencias()


class ExistenciasVistaTests(BaseVistas):
    def test_la_agrupacion_corre_dos_veces_sin_importar_cuantos_productos(self):
        self.client.force_login(self.consulta)

        def pedir():
            self.assertEqual(self.client.get(url("existencias")).status_code, 200)

        servicios.entrada(self.tornillo, self.central, 5, 2)
        pedir()
        con_n = consultas(pedir)
        for i in range(60):
            servicios.entrada(Producto.objects.create(codigo=f"X-{i:03}", nombre=f"X {i}"), self.central, 1, 1)
        con_3n = consultas(pedir)
        self.assertEqual(con_n, con_3n)
        with CaptureQueriesContext(connection) as capturadas:
            pedir()
        agrupadas = [q["sql"] for q in capturadas if "HAVING" in q["sql"]]
        self.assertEqual(len(agrupadas), 2, agrupadas)  # el agregado de totales y la página
