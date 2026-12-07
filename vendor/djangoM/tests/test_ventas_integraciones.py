"""djangom.ventas.integraciones: la cotización que «Crear cotización» del embudo arma y enlaza.

La crea `ventas.crear` por el ejecutor: quien la pide necesita `ventas.editar` además de `embudo.editar` (el rol
«vendedor» de embudo_base solo trae el embudo; sin ventas es el caso negado de test_embudo_seguridad).
"""

from djangom import permisos
from djangom.embudo import servicios as embudo
from djangom.embudo.models import Oportunidad
from djangom.permisos import registro
from djangom.ventas.models import Estado, Venta
from tests.embudo_base import AJUSTES, Base

RUTA = "djangom.ventas.integraciones.cotizacion_de"


class CotizacionDesdeEmbudoTest(Base):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol(
            "cotizador", "Cotizador", {"embudo": "editar", "contactos": "editar", "ventas": "editar"}
        )
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Quien crea la cotización aquí tiene ventas.editar.
        cls.vendedor = cls.usuario("cotizador", "cotizador", "Dora", "Cotiza")

    def test_crea_borrador_del_cliente_y_lo_enlaza(self):
        o = self.crear()
        with self.settings(DJANGOM={**AJUSTES, "EMBUDO_CREAR_DOCUMENTO": RUTA}):
            venta = embudo.crear_documento(o, self.vendedor)
        self.assertIsInstance(venta, Venta)
        self.assertEqual((venta.cliente, venta.estado), (o.contacto, Estado.BORRADOR))
        self.assertEqual(venta.vendedor, self.vendedor, "sin responsable, vende quien la crea")
        self.assertFalse(venta.partidas.exists())
        self.assertIn(o.titulo, venta.notas_internas)
        self.assertEqual(Oportunidad.objects.get(pk=o.pk).documento, venta)

    def test_el_responsable_de_la_oportunidad_queda_de_vendedor(self):
        o = self.crear(responsable=self.jefe)
        with self.settings(DJANGOM={**AJUSTES, "EMBUDO_CREAR_DOCUMENTO": RUTA}):
            venta = embudo.crear_documento(o, self.vendedor)
        self.assertEqual(venta.vendedor, self.jefe)
