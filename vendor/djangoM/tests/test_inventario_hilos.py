"""djangom.inventario con hilos de verdad: dos salidas de la última pieza no venden dos piezas.

Corre sobre el alias «hilos» de tests/settings.py (SQLite en archivo con transaction_mode IMMEDIATE, como pide
djangom.folios; en Postgres la serialización la da el select_for_update de la existencia). Un router manda todo a ese
alias para que los servicios, que escriben donde diga el router, también lo usen.
"""

import threading
import time
from decimal import Decimal
from unittest import skipUnless

from django.db import connections
from django.test import TransactionTestCase, override_settings

from djangom.catalogo.models import Producto
from djangom.folios.models import Serie
from djangom.inventario import servicios
from djangom.inventario.models import Almacen, Existencia, Movimiento
from djangom.inventario.servicios import SinExistencia
from tests.test_folios import _admite_hilos

D = Decimal


class TodoAHilos:
    def db_for_read(self, model, **hints):
        return "hilos"

    def db_for_write(self, model, **hints):
        return "hilos"

    def allow_relation(self, *args, **hints):
        return True


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"])
class ConcurrenciaTest(TransactionTestCase):
    databases = {"hilos"}

    def setUp(self):
        self.central = Almacen.objects.create(nombre="Central", clave="CEN", por_defecto=True)
        self.tienda = Almacen.objects.create(nombre="Tienda", clave="T1")
        self.pieza = Producto.objects.create(codigo="P-1", nombre="Pieza")

    def a_la_vez(self, tareas):
        """Corre cada tarea en su hilo, todas arrancando juntas; devuelve (resultados, errores)."""
        barrera = threading.Barrier(len(tareas))
        resultados, errores = [], []

        def correr(tarea):
            try:
                barrera.wait()
                resultados.append(tarea())
            except Exception as error:  # noqa: BLE001 - la prueba reporta cualquier error del hilo
                errores.append(error)
            finally:
                connections.close_all()

        hilos = [threading.Thread(target=correr, args=(t,)) for t in tareas]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join(timeout=60)
        return resultados, errores

    def vender(self, cantidad=1):
        def tarea():
            return servicios.salida(self.pieza, self.central, cantidad, motivo="venta")

        return tarea

    def test_dos_salidas_sobre_la_ultima_pieza(self):
        servicios.entrada(self.pieza, self.central, 1, D("10"))
        resultados, errores = self.a_la_vez([self.vender(), self.vender()])
        self.assertEqual(len(resultados), 1, errores)
        self.assertEqual(len(errores), 1)
        self.assertIsInstance(errores[0], SinExistencia)
        self.assertEqual(Existencia.objects.get().cantidad, D("0"))
        self.assertEqual(Movimiento.objects.filter(tipo="salida").count(), 1)
        self.assertEqual(servicios.recalcular_existencias(), [])

    def test_ocho_salidas_sobre_cinco_piezas(self):
        servicios.entrada(self.pieza, self.central, 5, D("10"))
        resultados, errores = self.a_la_vez([self.vender() for _ in range(8)])
        self.assertEqual((len(resultados), len(errores)), (5, 3), errores)
        self.assertTrue(all(isinstance(e, SinExistencia) for e in errores))
        folios = sorted(m.folio for m in resultados)
        self.assertEqual(len(set(folios)), 5)
        self.assertEqual(Existencia.objects.get().cantidad, D("0"))
        self.assertEqual(servicios.recalcular_existencias(), [])

    def test_traspasos_cruzados_no_se_traban(self):
        servicios.entrada(self.pieza, self.central, 10, D("10"))
        servicios.entrada(self.pieza, self.tienda, 10, D("20"))

        def ida():
            time.sleep(0.01)
            return servicios.traspaso(self.pieza, self.central, self.tienda, 1)

        def vuelta():
            return servicios.traspaso(self.pieza, self.tienda, self.central, 1)

        resultados, errores = self.a_la_vez([ida, vuelta, ida, vuelta])
        self.assertEqual((len(resultados), errores), (4, []))
        self.assertEqual(servicios.existencia(self.pieza), D("20"))
        self.assertEqual(servicios.recalcular_existencias(), [])

    def test_reservas_a_la_vez_no_apartan_de_mas(self):
        servicios.entrada(self.pieza, self.central, 3, D("10"))

        def apartar():
            return servicios.reservar(self.pieza, self.central, 1, referencia=self.tienda)

        resultados, errores = self.a_la_vez([apartar for _ in range(5)])
        self.assertEqual((len(resultados), len(errores)), (3, 2), errores)
        self.assertEqual(servicios.disponible(self.pieza), D("0"))
        self.assertEqual(servicios.recalcular_existencias(), [])

    def test_primeros_movimientos_a_la_vez_crean_una_sola_serie(self):
        """Consejo sobre la pieza: decía que crear la serie al vuelo daba filas duplicadas o IntegrityError. La clave
        de Serie es única y get_or_create relee la de la otra transacción."""
        tuerca = Producto.objects.create(codigo="P-2", nombre="Tuerca")

        def entrar(prod):
            return lambda: servicios.entrada(prod, self.central, 1, D("1"))

        resultados, errores = self.a_la_vez([entrar(self.pieza), entrar(tuerca), entrar(self.pieza)])
        self.assertEqual((len(resultados), errores), (3, []))
        self.assertEqual(Serie.objects.filter(clave="inventario").count(), 1)
        self.assertEqual(sorted(m.folio for m in resultados), ["INV-000001", "INV-000002", "INV-000003"])
