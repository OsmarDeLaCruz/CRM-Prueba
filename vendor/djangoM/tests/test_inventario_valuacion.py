"""djangom.inventario: valuación al corte y liberación parcial de una reserva.

T2-17, coebsa 8070371 y 9347db8: el valor del inventario es uno solo, con costo promedio al corte rehecho del libro
(un reporte usaba la última entrada); el unitario sale de la suma sin redondear. coebsa 26c54b3: el candado de la
reserva va con `djangom.candados.bloquear` (FOR UPDATE OF self). Casos dorados calculados a mano en cada prueba.
"""

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.utils import timezone

from djangom.catalogo.models import Categoria
from djangom.inventario import servicios
from djangom.inventario.models import Movimiento, Reserva
from djangom.inventario.servicios import Valuacion

from .test_inventario import Base, candados, producto

D = Decimal


def atrasar(movimiento: Movimiento, dias: int) -> None:
    # El manager del libro no deja editar; aquí solo se simula un movimiento capturado hace días.
    QuerySet(Movimiento).filter(pk=movimiento.pk).update(fecha=timezone.now() - timedelta(days=dias))


class ValuarTests(Base):
    def test_costo_promedio_no_la_ultima_entrada(self):
        servicios.entrada(self.tornillo, self.central, 10, D("100"))
        servicios.entrada(self.tornillo, self.central, 5, D("80"))
        # (1000 + 400) / 15 = 93.3333; 15 × 93.3333 = 1399.9995 → 1400.00.
        esperado = Valuacion(D("15"), D("93.3333"), D("1400.00"))
        self.assertEqual(servicios.valuar()[self.tornillo.pk], esperado)
        self.assertEqual(servicios.valuar(corte=timezone.localdate())[self.tornillo.pk], esperado)

    def test_corte_a_mitad_de_los_movimientos(self):
        atrasar(servicios.entrada(self.tornillo, self.central, 10, D("100")), 40)
        atrasar(servicios.salida(self.tornillo, self.central, 4), 30)
        atrasar(servicios.entrada(self.tornillo, self.central, 10, D("200")), 20)
        servicios.entrada(self.tornillo, self.central, 20, D("300"))
        hoy = timezone.localdate()
        casos = {
            hoy - timedelta(days=45): None,
            hoy - timedelta(days=40): Valuacion(D("10"), D("100"), D("1000.00")),  # el día del corte cuenta
            hoy - timedelta(days=25): Valuacion(D("6"), D("100"), D("600.00")),
            # 600 + 2000 = 2600 entre 16.
            hoy - timedelta(days=10): Valuacion(D("16"), D("162.5"), D("2600.00")),
            # 2600 + 6000 = 8600 entre 36 = 238.8889 guardado; 36 × 238.8889 = 8600.0004.
            hoy: Valuacion(D("36"), D("238.8889"), D("8600.00")),
        }
        for corte, esperado in casos.items():
            with self.subTest(corte=corte):
                self.assertEqual(servicios.valuar(corte=corte).get(self.tornillo.pk), esperado)
        self.assertEqual(servicios.valuar()[self.tornillo.pk], casos[hoy])

    def test_corte_sin_zona_es_error(self):
        """Revisión 2b: un datetime sin zona solo daba un RuntimeWarning de Django y se leía en UTC o en la zona activa."""
        from datetime import datetime

        with self.assertRaisesMessage(ValueError, "zona horaria"):
            servicios.valuar(corte=datetime(2026, 11, 1, 12, 0))
        self.assertEqual(servicios.valuar(corte=timezone.now()), {})

    def test_por_almacen_y_en_todos(self):
        servicios.entrada(self.tornillo, self.central, 10, D("100"))
        servicios.traspaso(self.tornillo, self.central, self.tienda, 4)
        servicios.entrada(self.tornillo, self.tienda, 4, D("50"))
        tienda = Valuacion(D("8"), D("75"), D("600.00"))  # 4 a 100 + 4 a 50
        # Central 6 × 100 + tienda 8 × 75 = 1200 entre 14 = 85.7143.
        todos = Valuacion(D("14"), D("85.7143"), D("1200.00"))
        for corte in (None, timezone.localdate()):
            with self.subTest(corte=corte):
                self.assertEqual(servicios.valuar(corte, almacen=self.tienda)[self.tornillo.pk], tienda)
                self.assertEqual(servicios.valuar(corte)[self.tornillo.pk], todos)

    def test_productos_y_existencia_en_cero(self):
        clavo = producto("CLA-1")
        servicios.entrada(self.tornillo, self.central, 2, D("10"))
        servicios.entrada(clavo, self.central, 3, D("1.5"))
        servicios.salida(self.tornillo, self.central, 2)
        for corte in (None, timezone.localdate()):
            with self.subTest(corte=corte):
                self.assertEqual(list(servicios.valuar(corte)), [clavo.pk])
                self.assertEqual(servicios.valuar(corte, productos=[self.tornillo]), {})
                self.assertEqual(
                    servicios.valuar(corte, productos=[clavo.pk])[clavo.pk], Valuacion(D("3"), D("1.5"), D("4.50"))
                )

    def test_libro_y_saldo_vivo_coinciden(self):
        servicios.entrada(self.tornillo, self.central, 10, D("100"))
        servicios.salida(self.tornillo, self.central, 3)
        servicios.entrada(self.tornillo, self.central, 4, D("70"))
        servicios.traspaso(self.tornillo, self.central, self.tienda, 5)
        movimiento = servicios.entrada(self.tornillo, self.tienda, 1, D("33.3333"))
        servicios.revertir(movimiento, self.usuario, "Doble")
        self.assertEqual(servicios.valuar(), servicios.valuar(corte=timezone.localdate()))
        self.assertEqual(servicios.valuar(corte=timezone.now()), servicios.valuar())


class LiberarParcialTests(Base):
    def setUp(self):
        servicios.entrada(self.tornillo, self.central, 10, D("5"))
        self.pedido = Categoria.objects.create(nombre="Pedido 1")

    def test_libera_una_parte_y_luego_el_resto(self):
        reserva = servicios.reservar(self.tornillo, None, 5, referencia=self.pedido)
        self.assertEqual(servicios.liberar(reserva, cantidad=2, usuario=self.usuario), D("2"))
        reserva.refresh_from_db()
        self.assertEqual((reserva.cantidad, reserva.activa, self.ex().reservado), (D("3"), True, D("3")))
        self.assertEqual(servicios.disponible(self.tornillo), D("7"))
        self.assertEqual(servicios.liberar(reserva, cantidad="3"), D("3"))
        reserva.refresh_from_db()
        self.assertEqual((reserva.cantidad, reserva.activa, self.ex().reservado), (D("0"), False, D("0")))
        self.sin_diferencias()

    def test_no_libera_mas_de_lo_apartado_ni_deja_negativos(self):
        reserva = servicios.reservar(self.tornillo, None, 3, referencia=self.pedido)
        for cantidad in (4, 0, -1):
            with self.subTest(cantidad=cantidad), self.assertRaises(ValidationError):
                servicios.liberar(reserva, cantidad=cantidad)
        reserva.refresh_from_db()
        self.assertEqual((reserva.cantidad, reserva.activa, self.ex().reservado), (D("3"), True, D("3")))

    def test_una_reserva_entera_no_toca_las_otras_del_documento(self):
        una = servicios.reservar(self.tornillo, None, 2, referencia=self.pedido)
        otra = servicios.reservar(self.tornillo, None, 1, referencia=self.pedido)
        self.assertEqual(servicios.liberar(una), D("2"))
        self.assertEqual(list(Reserva.objects.filter(activa=True)), [otra])
        self.assertEqual(servicios.liberar(una), D("0"))
        with self.assertRaisesMessage(ValidationError, "ya está cerrada"):
            servicios.liberar(una, cantidad=1)
        self.assertEqual(self.ex().reservado, D("1"))

    def test_cantidad_es_de_una_reserva_no_del_documento(self):
        servicios.reservar(self.tornillo, None, 2, referencia=self.pedido)
        with self.assertRaises(ValueError):
            servicios.liberar(self.pedido, cantidad=1)

    def test_candados_existencia_antes_que_la_reserva(self):
        reserva = servicios.reservar(self.tornillo, None, 2, referencia=self.pedido)
        with candados() as pedidos:
            servicios.liberar(reserva, cantidad=1)
        self.assertEqual([modelo for modelo, _ in pedidos], ["existencia", "reserva"])
