"""La orden desde solicitud no sale en cero si el costo se conoce: promedio del almacén de su empresa o costo capturado
en el acoplamiento. En otra moneda no se convierte a ciegas: queda en blanco y la orden avisa."""

from decimal import Decimal as D

from django.urls import reverse

from abasto import servicios as abasto
from abasto.tests.test_pendientes_compras import Comun
from almacen.models import FichaProducto
from nucleo.tests import fabrica
from operacion.tests.test_material_comprado import DatosAcoplamiento


class CostoDelComponente(DatosAcoplamiento):
    def test_el_costo_del_componente_libre_llega_a_la_orden(self):
        _, solicitud = self.aceptada()
        orden = self.orden(solicitud)
        self.assertEqual(orden.partidas.get().costo_unitario, D("500"))
        self.assertFalse(abasto.partidas_sin_costo(orden).exists())

    def test_componente_en_otra_moneda_queda_en_blanco_y_avisa(self):
        _, solicitud = self.aceptada(moneda="USD")
        orden = self.orden(solicitud)
        self.assertEqual(orden.partidas.get().costo_unitario, D("0"))
        self.assertTrue(abasto.partidas_sin_costo(orden).exists())


class CostoPromedioEnOrden(Comun):
    """Pieza con promedio por ajuste y sin `Producto.costo`: la orden no sale en cero."""

    def setUp(self):
        super().setUp()
        self.pieza = fabrica.producto("PAR", costo="0")
        self.ifb = fabrica.razon("IFB")
        fabrica.existencia(self.pieza, self.coe, 2, costo="100")

    def de_pieza(self, razon):
        return self.orden(self.solicitud(razon=razon, partidas=[{"producto": self.pieza, "cantidad": 1}]), razon=razon)

    def test_toma_el_promedio_del_almacen_de_su_empresa(self):
        self.assertEqual(self.de_pieza(self.coe).partidas.get().costo_unitario, D("100"))

    def test_el_promedio_de_otra_empresa_no_cuenta(self):
        self.assertEqual(self.de_pieza(self.ifb).partidas.get().costo_unitario, D("0"))

    def test_la_captura_en_blanco_tambien(self):
        orden = abasto.guardar_oc(
            None, self.compras, {"proveedor": self.proveedor},
            [abasto.compras.DatosPartida(producto=self.pieza, descripcion="Pieza", cantidad=D("1"))],
            {"razon_social": self.coe},
        )  # fmt: skip
        self.assertEqual(orden.partidas.get().costo_unitario, D("100"))

    def test_la_vista_previa_coincide_con_lo_que_se_guarda(self):
        captura = self.captura(**{"partidas-0-buscar": self.pieza.codigo, "partidas-0-precio_unitario": ""})
        respuesta = self.client.post(reverse("compras:orden_calcular"), captura)
        self.assertIn("$100.00", respuesta.json()["totales"])

    def test_la_edicion_toma_la_empresa_de_la_orden(self):
        orden = self.de_pieza(self.coe)
        orden = abasto.guardar_oc(
            orden, self.compras, {},
            [abasto.compras.DatosPartida(producto=self.pieza, descripcion="Pieza", cantidad=D("3"))], {},
        )  # fmt: skip
        self.assertEqual(orden.partidas.get().costo_unitario, D("100"))

    def test_en_otra_moneda_queda_en_blanco(self):
        datos = abasto.compras.DatosPartida(producto=self.pieza, descripcion="Pieza", cantidad=D("1"))
        abasto.llenar_costos_en_blanco([datos], "USD", self.coe)
        self.assertIsNone(datos.costo_unitario)

    def test_la_ficha_gana_al_promedio(self):
        FichaProducto.objects.create(producto=self.pieza, costo_ultimo=D("130"))
        self.assertEqual(self.de_pieza(self.coe).partidas.get().costo_unitario, D("130"))
