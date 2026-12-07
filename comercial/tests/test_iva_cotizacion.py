"""Cotización con o sin IVA (spec 1-comercial: switch `aplica_iva` y porcentaje): totales, copias, remisión que
hereda el IVA y costo de venta sobre la misma base."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse

from comercial import servicios as s
from comercial.models import Cotizacion, EstadoCotizacion
from finanzas.models import CostoVenta

from .test_servicios import Escenario

E = EstadoCotizacion


class IvaDeLaCotizacion(Escenario):
    def test_por_defecto_aplica_16(self):
        cot = self.cotizacion()
        self.assertEqual((cot.aplica_iva, cot.tasa_iva), (True, D("16")))
        self.assertEqual((cot.venta.subtotal, cot.venta.traslados, cot.venta.total),
                         (D("7750.00"), D("1240.00"), D("8990.00")))  # fmt: skip

    def test_sin_iva_y_tasa_8(self):
        sin = self.cotizacion(aplica_iva=False)
        self.assertEqual((sin.venta.traslados, sin.venta.total), (D("0.00"), D("7750.00")))
        self.assertTrue(all(p.fiscal["objeto_impuesto"] == "01" for p in sin.venta.partidas.all()))
        ocho = self.cotizacion(tasa_iva=D("8"))
        self.assertEqual(ocho.venta.total, D("8370.00"))

    def test_reeditar_cambia_el_iva(self):
        cot = self.cotizacion()
        cot = s.guardar_cotizacion(cot, self.u, partidas=s._partidas_de(cot.venta), datos={"aplica_iva": False})
        cot.venta.refresh_from_db()
        self.assertEqual(cot.venta.total, D("7750.00"))

    def test_tasa_no_soportada(self):
        with self.assertRaises(ValidationError) as error:
            self.cotizacion(tasa_iva=D("15"))
        self.assertIn("tasa_iva", error.exception.message_dict)

    def test_version_y_duplicado_copian_el_iva(self):
        cot = s.cambiar_estado(self.cotizacion(aplica_iva=False), self.u, E.ENVIADA)
        nueva = s.nueva_version(cot, self.u, confirmar=True)
        copia = s.duplicar_cotizacion(cot, self.u)
        for c in (nueva, copia):
            self.assertFalse(c.aplica_iva)
            self.assertEqual(c.venta.total, D("7750.00"))

    def test_remision_hereda_y_costo_sobre_la_misma_base(self):
        cot = s.cambiar_estado(self.cotizacion(aplica_iva=False), self.u, E.ENVIADA)
        partida = cot.venta.partidas.get(orden=1)
        r = s.convertir(cot, self.u, oc_cliente="OC-1",
                        acciones=[{"partida": partida, "accion": "remision", "cantidad": 2}])  # fmt: skip
        self.assertFalse(r["remision"].aplica_iva)
        self.assertEqual((r["remision"].iva, r["remision"].total), (D("0.00"), D("2000.00")))
        self.assertEqual(CostoVenta.objects.get(cotizacion=cot).ingreso, D("7750.00"))

    def test_remision_hereda_tasa_8(self):
        cot = s.cambiar_estado(self.cotizacion(tasa_iva=D("8")), self.u, E.ENVIADA)
        partida = cot.venta.partidas.get(orden=1)
        r = s.convertir(cot, self.u, oc_cliente="OC-2",
                        acciones=[{"partida": partida, "accion": "remision", "cantidad": 2}])  # fmt: skip
        self.assertEqual((r["remision"].tasa_iva, r["remision"].iva), (D("8"), D("160.00")))


class IvaEnPantallas(Escenario):
    def datos(self, **extra):
        base = {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB, Guadalajara", "vendedor": self.u.pk, "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0",
            "partidas-0-producto": self.bomba.pk, "partidas-0-cantidad": "3", "partidas-0-precio_unitario": "1000",
            "partidas-0-ORDER": "1",
        }  # fmt: skip
        return {**base, **extra}

    def test_editor_sin_iva_y_su_pdf(self):
        self.client.force_login(self.u)
        r = self.client.get(reverse("comercial:cotizacion_nueva"))
        self.assertContains(r, 'name="aplica_iva"')
        self.assertContains(r, 'name="tasa_iva"')
        self.assertIn("3,000.00", self.client.post(reverse("comercial:cotizacion_calcular"), self.datos()).json()["totales"])
        con = self.client.post(reverse("comercial:cotizacion_calcular"), self.datos(aplica_iva="on")).json()
        self.assertIn("3,480.00", con["totales"])
        self.client.post(reverse("comercial:cotizacion_nueva"), self.datos())
        cot = Cotizacion.objects.get()
        self.assertEqual((cot.aplica_iva, cot.venta.total), (False, D("3000.00")))
        r = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk]))
        self.assertNotContains(r, 'name="aplica_iva" checked')
        html = self.client.get(reverse("comercial:cotizacion_pdf", args=[cot.pk]) + "?html=1").content.decode()
        self.assertIn("No incluido", html)
        self.assertContains(self.client.get(reverse("comercial:cotizacion_detalle", args=[cot.pk])), "Sin IVA")
        r = self.client.get(reverse("comercial:cotizacion_editar", args=[cot.pk]))
        self.assertContains(r, '<option value="16" selected>')

    def test_tasa_invalida_no_calcula_con_16(self):
        self.client.force_login(self.u)
        r = self.client.post(reverse("comercial:cotizacion_calcular"), self.datos(aplica_iva="on", tasa_iva="15")).json()
        self.assertNotIn("3,480.00", r["totales"])
        self.assertTrue(r["error"])
