"""djangom.pos con hilos de verdad: el doble envío cobra una vez, la última pieza no se vende dos veces y una caja no abre
dos turnos. Corre sobre el alias «hilos», con el router de tests/test_inventario_hilos.py.
"""

import uuid
from decimal import Decimal
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TransactionTestCase, override_settings

from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen
from djangom.inventario.servicios import SinExistencia
from djangom.pagos.models import Pago
from djangom.pos import consultas
from djangom.pos import servicios as pos
from djangom.pos.corte import Recibido
from djangom.pos.models import Caja, Turno, VentaMostrador
from djangom.ventas.models import Venta
from tests import test_inventario_hilos
from tests.test_folios import _admite_hilos

from .pos_base import AJUSTES_POS

D = Decimal


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"], DJANGOM=AJUSTES_POS)
class ConcurrenciaTest(TransactionTestCase):
    databases = {"hilos"}
    a_la_vez = test_inventario_hilos.ConcurrenciaTest.a_la_vez

    def setUp(self):
        self.usuario = get_user_model().objects.create_user("cajero", password="x")
        self.tienda = Almacen.objects.create(nombre="Tienda", clave="T1")
        self.publico = Contacto.objects.create(nombre="Público en general")
        self.pieza = Producto.objects.create(codigo="P-1", nombre="Pieza", precio=D("100"), iva="0")
        inventario.entrada(self.pieza, self.tienda, 10, D("60"), usuario=self.usuario)
        self.caja = Caja.objects.create(nombre="Caja 1", almacen=self.tienda, cliente=self.publico)
        self.turno = pos.abrir_turno(self.caja, self.usuario, "0")

    def venta(self, cantidad="1", clave=None):
        clave = clave or uuid.uuid4()

        def tarea():
            return pos.vender(
                self.turno, self.usuario, [pos.Linea(self.pieza, D(cantidad))],
                [Recibido("01", D(cantidad) * 100)], clave=clave,
            )  # fmt: skip

        return tarea

    def test_doble_envio_a_la_vez_cobra_una_vez(self):
        clave = uuid.uuid4()
        resultados, errores = self.a_la_vez([self.venta("2", clave) for _ in range(4)])
        self.assertEqual((len(resultados), errores), (4, []))
        self.assertEqual({r.pk for r in resultados}, {VentaMostrador.objects.get().pk})
        self.assertEqual(sum(1 for r in resultados if not r.repetida), 1)
        self.assertEqual(Venta.objects.count(), 1)
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(inventario.existencia(self.pieza, self.tienda), D("8"))
        self.assertEqual(consultas.corte_de(self.turno).linea("01").esperado, D("200"))

    def test_la_ultima_pieza_no_se_vende_dos_veces(self):
        resultados, errores = self.a_la_vez([self.venta("6"), self.venta("6")])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertIsInstance(errores[0], SinExistencia)
        self.assertEqual(inventario.existencia(self.pieza, self.tienda), D("4"))
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(Venta.objects.count(), 1)

    def test_una_caja_no_abre_dos_turnos(self):
        pos.cerrar_turno(self.turno, self.usuario, {"01": "0"})

        def abrir():
            return pos.abrir_turno(self.caja, self.usuario, "0")

        resultados, errores = self.a_la_vez([abrir, abrir, abrir])
        self.assertEqual((len(resultados), len(errores)), (1, 2), errores)
        self.assertIsInstance(errores[0], ValidationError)
        self.assertEqual(Turno.objects.filter(caja=self.caja, estado="abierto").count(), 1)

    def test_cerrar_contra_vender_el_corte_cuadra(self):
        """Gane quien gane, una venta queda dentro del corte o no ocurre; nunca después del cierre."""

        def cerrar():
            return pos.cerrar_turno(self.turno, self.usuario, {"01": "0"})

        _, errores = self.a_la_vez([self.venta("1"), cerrar])
        for error in errores:
            self.assertIsInstance(error, pos.TurnoCerrado)
        self.turno.refresh_from_db()
        self.assertFalse(self.turno.abierto)
        arqueo = self.turno.arqueo.get(forma_pago="01")
        self.assertEqual(arqueo.esperado, consultas.corte_de(self.turno).linea("01").esperado)
        self.assertEqual(arqueo.esperado, D("100") * VentaMostrador.objects.count())
