"""Apartados con su reserva, sin existencias negativas, y mínimos."""

from datetime import timedelta
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.utils import timezone
from djangom.inventario import servicios as inventario

from almacen import servicios as s
from almacen.models import Apartado, EstadoApartado, Etapa, Origen
from comercial import servicios as comercial
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Apartados(Base):
    def setUp(self):
        self.u = self.usuario("almacen")
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.p = fabrica.producto("00-1030-55", existencia=5)
        cot = comercial.guardar_cotizacion(None, self.u, razon_social=self.coe, datos={"cliente": self.cliente},
                                           partidas=[{"producto": self.p, "cantidad": 1}])  # fmt: skip
        self.base = {"origen": Origen.COTIZACION, "razon_social": self.coe, "usuario": self.u, "cotizacion": cot,
                     "cliente": self.cliente}  # fmt: skip

    def test_soltar_parte_conserva_etapa_creado_y_fecha_limite(self):
        limite = timezone.localdate() + timedelta(days=9)
        original = s.apartar(self.p, 3, fecha_limite=limite, **self.base)
        original = s.avanzar_etapa(original, self.u)
        creado = timezone.now() - timedelta(days=20)
        Apartado.objects.filter(pk=original.pk).update(creado=creado)
        s.soltar_de_cotizacion(self.base["cotizacion"], self.p, 1, self.coe, self.u, "Remisión")
        nuevo = Apartado.objects.get(estado=EstadoApartado.ACTIVO)
        self.assertNotEqual(nuevo.pk, original.pk)
        self.assertEqual(nuevo.cantidad, 2)
        self.assertEqual((nuevo.etapa, nuevo.creado, nuevo.fecha_limite), (original.etapa, creado, limite))

    def test_apartar_baja_disponible_sin_negativos(self):
        a = s.apartar(self.p, 3, **self.base)
        self.assertEqual(inventario.disponible(self.p), 2)
        with self.assertRaises(ValidationError):
            s.apartar(self.p, 3, **self.base)
        with self.assertRaises(ValidationError):
            inventario.salida(self.p, None, 3)  # lo apartado para otro no se toma
        with self.assertRaises(ValidationError):
            inventario.ajuste(self.p, None, D("-6"), motivo="Conteo")
        s.consumir(a, self.u, 1)
        a.refresh_from_db()
        self.assertEqual((a.consumido, a.estado), (D("1"), EstadoApartado.ACTIVO))
        s.consumir(a, self.u)
        a.refresh_from_db()
        self.assertEqual(a.estado, EstadoApartado.CONSUMIDO)
        self.assertEqual(inventario.existencia(self.p), 2)

    def test_liberar_exige_motivo_y_etapas(self):
        a = s.apartar(self.p, 2, **self.base)
        s.avanzar_etapa(a, self.u)
        a = s.avanzar_etapa(a, self.u)
        self.assertEqual(a.etapa, Etapa.LISTO_ENVIO)
        with self.assertRaises(ValidationError):
            s.liberar(a, self.u, "")
        s.liberar(a, self.u, "El cliente no lo tomó")
        self.assertEqual(inventario.disponible(self.p), 5)
        with self.assertRaises(ValidationError):
            s.liberar(a, self.u, "otra vez")

    def test_vencidos(self):
        s.apartar(self.p, 2, fecha_limite=timezone.localdate() - timedelta(days=1), **self.base)
        self.assertEqual(s.marcar_vencidos(), 1)
        self.assertEqual(inventario.disponible(self.p), 5)

    def test_minimo_cero_no_es_bajo_minimo(self):
        otro = fabrica.producto("00-1030-56")
        s.fijar_minimo(otro, 0)
        s.fijar_minimo(self.p, 10)
        self.assertEqual(list(s.bajo_minimo()), [self.p])
        s.fijar_minimo(self.p, 0)
        self.assertEqual(list(s.bajo_minimo()), [])
