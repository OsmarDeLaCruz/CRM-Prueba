"""El descuento del proveedor no se compone: `Producto.costo` queda neto y la siguiente orden parte del bruto."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse
from djangom.catalogo import servicios as catalogo
from djangom.catalogo.models import Producto
from djangom.compras import servicios as compras
from djangom.compras.models import OrdenCompra

from abasto import servicios as s
from abasto.tests.test_pendientes_compras import Comun
from almacen.models import FichaProducto


class CostoParaOrden(Comun):
    def setUp(self):
        super().setUp()
        self.descuento_fijo("10")

    def comprar(self):
        orden = self.enviada()
        partida = orden.partidas.get()
        s.recibir_oc(orden, self.compras, {partida.pk: D("2")})
        self.motor.refresh_from_db()
        return partida

    def precio_del_buscador(self):
        respuesta = self.client.get(reverse("compras:orden_productos"), {"q": self.motor.codigo})
        return D(respuesta.json()["resultados"][0]["precio"])

    def test_dos_compras_con_descuento_no_lo_componen(self):
        for _ in range(2):
            self.assertEqual(self.comprar().costo_unitario, D("3000"))
            self.assertEqual(self.motor.costo, D("2700"))
        self.assertEqual(s.costo_para_orden(self.motor), D("3000"))

    def test_el_buscador_de_la_captura_da_el_bruto(self):
        self.comprar()
        self.assertEqual(self.precio_del_buscador(), D("3000"))

    def test_el_costo_editado_a_mano_se_respeta(self):
        self.comprar()
        catalogo.actualizar_producto(self.motor, {"costo": D("2800")}, self.compras)
        self.motor.refresh_from_db()
        self.assertEqual(s.costo_para_orden(self.motor), D("2800"))
        self.assertEqual(self.orden().partidas.get().costo_unitario, D("2800"))
        self.assertEqual(self.precio_del_buscador(), D("2800"))

    def test_sin_descuento_no_cambia(self):
        self.descuento_fijo("0")
        self.comprar()
        self.assertEqual(self.motor.costo, D("3000"))
        self.assertEqual(s.costo_para_orden(self.motor), D("3000"))

    def test_nunca_comprado_da_el_del_catalogo(self):
        self.assertEqual(s.costo_para_orden(self.motor), D("3000"))

    def test_captura_con_costo_en_blanco_parte_del_bruto(self):
        self.comprar()
        self.client.post(reverse("compras:orden_nueva"), self.captura(**{"partidas-0-precio_unitario": ""}))
        partida = OrdenCompra.objects.latest("pk").partidas.get()
        self.assertEqual((partida.costo_unitario, partida.descuento_porcentaje), (D("3000"), D("10")))

    def test_la_previa_con_costo_en_blanco_parte_del_bruto(self):
        self.comprar()
        respuesta = self.client.post(reverse("compras:orden_calcular"), self.captura(**{"partidas-0-precio_unitario": ""}))
        self.assertEqual(D(respuesta.json()["renglones"]["partidas-0"]["sugerido"].replace(",", "")), D("3000"))

    def test_guardar_oc_con_costo_en_blanco_parte_del_bruto(self):
        self.comprar()
        orden = s.guardar_oc(None, self.compras, {"proveedor": self.proveedor},
                             [compras.DatosPartida(producto=self.motor, cantidad=D("1"), descuento_porcentaje=D("10"))],
                             {"razon_social": self.coe})  # fmt: skip
        self.assertEqual(orden.partidas.get().costo_unitario, D("3000"))

    def test_editar_con_costo_en_blanco_parte_del_bruto(self):
        self.comprar()
        orden = self.orden()
        partida = orden.partidas.get()
        self.client.post(reverse("compras:orden_editar", args=[orden.pk]), self.captura(**{
            "partidas-INITIAL_FORMS": "1", "partidas-0-id": partida.pk, "partidas-0-producto": self.motor.pk,
            "partidas-0-precio_unitario": "", "partidas-0-descuento_porcentaje": "10"}))  # fmt: skip
        self.assertEqual(orden.partidas.get().costo_unitario, D("3000"))

    def test_en_otra_moneda_sigue_el_error_de_djangom(self):
        self.comprar()
        datos = self.captura(**{"partidas-0-precio_unitario": "", "moneda": "USD", "tipo_cambio": "20"})
        previa = self.client.post(reverse("compras:orden_calcular"), datos).json()
        self.assertIn("es en pesos", " ".join(previa["renglones"]["partidas-0"]["errores"]))
        antes = OrdenCompra.objects.count()
        self.assertContains(self.client.post(reverse("compras:orden_nueva"), datos), "es en pesos", status_code=422)
        self.assertEqual(OrdenCompra.objects.count(), antes)


class CompraPreviaEnDolares(Comun):
    def comprar_en_dolares(self):
        orden = s.guardar_oc(
            None, self.compras, {"proveedor": self.proveedor, "moneda": "USD", "tipo_cambio": D("18")},
            [compras.DatosPartida(producto=self.motor, descripcion="Motor", cantidad=D("2"), costo_unitario=D("100"),
                                  descuento_porcentaje=D("10"))],
            {"razon_social": self.coe},
        )  # fmt: skip
        s.autorizar_oc(orden, self.jefe)
        orden = s.enviar_oc(orden, self.compras)
        partida = orden.partidas.get()
        s.recibir_oc(orden, self.compras, {partida.pk: D("2")})
        self.motor.refresh_from_db()
        return partida

    def test_el_costo_del_producto_queda_en_pesos_y_la_ficha_en_dolares(self):
        self.comprar_en_dolares()
        self.assertEqual(self.motor.costo, D("1620"))
        ficha = FichaProducto.objects.get(producto=self.motor)
        self.assertEqual((ficha.costo_ultimo, ficha.moneda_costo), (D("100"), "USD"))

    def test_la_siguiente_orden_en_pesos_parte_del_bruto_en_pesos(self):
        self.comprar_en_dolares()
        self.assertEqual(s.costo_para_orden(self.motor), D("1800"))
        self.assertEqual(self.orden().partidas.get().costo_unitario, D("1800"))

    def test_la_siguiente_orden_en_dolares_no_toma_el_costo_en_pesos(self):
        self.comprar_en_dolares()
        datos = compras.DatosPartida(producto=self.motor, descripcion="Motor", cantidad=D("1"))
        s.llenar_costos_en_blanco([datos], "USD")
        self.assertIsNone(datos.costo_unitario)

    def test_la_factura_corregida_en_dolares_tambien_entra_en_pesos(self):
        orden = s.guardar_oc(
            None, self.compras, {"proveedor": self.proveedor, "moneda": "USD", "tipo_cambio": D("18")},
            [compras.DatosPartida(producto=self.motor, descripcion="Motor", cantidad=D("2"), costo_unitario=D("100"))],
            {"razon_social": self.coe},
        )  # fmt: skip
        s.autorizar_oc(orden, self.jefe)
        orden = s.enviar_oc(orden, self.compras)
        partida = orden.partidas.get()
        s.recibir_oc(orden, self.compras, {partida.pk: D("2")}, costos={partida.pk: "110"})
        self.motor.refresh_from_db()
        partida.refresh_from_db()
        self.assertEqual(self.motor.costo, D("1980"))
        self.assertEqual(partida.costo_unitario, D("100"))


class SinCostoDeCatalogo(Comun):
    """COE-OC-2026-0001 salió en $0 con último costo 250 en la ficha."""

    def setUp(self):
        super().setUp()
        self.motor.costo = D("0")
        self.motor.save(update_fields=["costo"])

    def ficha(self, costo="250", moneda="MXN"):
        FichaProducto.objects.update_or_create(producto=self.motor, defaults={"costo_ultimo": D(costo), "moneda_costo": moneda})

    def test_toma_el_ultimo_de_la_ficha_en_pesos(self):
        self.ficha()
        self.assertEqual(s.costo_para_orden(self.motor), D("250"))
        self.assertEqual(self.orden().partidas.get().costo_unitario, D("250"))

    def test_producto_sin_costo_alguno_tambien(self):
        Producto.objects.filter(pk=self.motor.pk).update(costo=None)
        self.motor.refresh_from_db()
        self.ficha()
        self.assertEqual(s.costo_para_orden(self.motor), D("250"))

    def test_en_otra_moneda_no_se_toma(self):
        self.ficha("100", "USD")
        self.assertEqual(self.orden().partidas.get().costo_unitario, D("0"))

    def test_sin_ficha_da_cero_y_la_firma_sigue_bloqueada(self):
        orden = self.orden()
        self.assertEqual(orden.partidas.get().costo_unitario, D("0"))
        with self.assertRaises(ValidationError):
            s.autorizar_oc(orden, self.jefe)

    def test_el_buscador_de_la_captura_lo_da(self):
        Producto.objects.filter(pk=self.motor.pk).update(costo=None)
        self.ficha()
        resultado = self.client.get(reverse("compras:orden_productos"), {"q": self.motor.codigo}).json()["resultados"][0]
        self.assertEqual(D(resultado["precio"]), D("250"))
        self.assertFalse(resultado["sin_precio"])
