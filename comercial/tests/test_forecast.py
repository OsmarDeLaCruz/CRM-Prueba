"""Umbral del forecast por marca: la función pura y el resumen con cotizaciones reales (marca con umbral propio,
marca sin él, oportunidad sin cotización y cotización en dólares)."""

from decimal import Decimal as D

from django.test import SimpleTestCase
from django.urls import reverse
from djangom.embudo.models import Oportunidad

from comercial import crm, forecast
from comercial import servicios as s
from nucleo.models import Parametros, UmbralMarca
from nucleo.tests import fabrica

from .test_servicios import Escenario

GENERAL = D("5000")
UMBRALES = {"grundfos": D("3000")}


class MotivoDeEntrada(SimpleTestCase):
    def test_marca_con_umbral_propio(self):
        m = forecast.motivo_de_entrada(D("2000"), {"Grundfos": D("3500")}, GENERAL, UMBRALES)
        self.assertEqual((m.marca, m.umbral, m.propio), ("Grundfos", D("3000"), True))
        self.assertIn("umbral de la marca", m.texto)

    def test_marca_sin_umbral_usa_el_general(self):
        self.assertIsNone(forecast.motivo_de_entrada(D("90000"), {"Siemens": D("4999")}, GENERAL, UMBRALES))
        m = forecast.motivo_de_entrada(None, {"Siemens": D("5000")}, GENERAL, UMBRALES)
        self.assertEqual((m.marca, m.propio), ("Siemens", False))

    def test_basta_una_marca_y_se_reporta_la_mayor_que_pasa(self):
        m = forecast.motivo_de_entrada(D("0"), {"Siemens": D("4000"), "GRUNDFOS": D("3100"), "Sin marca": D("100")},
                                       GENERAL, UMBRALES)  # fmt: skip
        self.assertEqual(m.marca, "GRUNDFOS")

    def test_sin_cotizacion_monto_estimado_contra_el_general(self):
        self.assertIsNone(forecast.motivo_de_entrada(D("4999.99"), None, GENERAL, UMBRALES))
        m = forecast.motivo_de_entrada(D("5000"), {}, GENERAL, UMBRALES)
        self.assertEqual((m.marca, m.monto), (None, D("5000")))
        self.assertIn("Monto estimado", m.texto)

    def test_marca_sin_tipo_de_cambio_no_se_evalua(self):
        self.assertIsNone(forecast.motivo_de_entrada(D("100000"), {"Grundfos": None}, GENERAL, UMBRALES))


class ResumenPorMarca(Escenario):
    def setUp(self):
        super().setUp()
        self.etapa = fabrica.etapas()["Cotización enviada"]
        UmbralMarca.objects.create(marca="Grundfos", umbral=D("3000"))
        p = Parametros.actuales()
        p.tc_usd = D("18.50")
        p.save()

    def ligada(self, titulo, monto, marca, precio, moneda="MXN"):
        cot = s.guardar_cotizacion(None, self.u, razon_social=self.coe,
                                   datos={"cliente": self.cliente, "moneda": moneda, **({"tipo_cambio": D("18.50")} if moneda != "MXN" else {})},
                                   partidas=[{"descripcion": "Equipo", "cantidad": 1, "precio_unitario": precio,
                                              "marca": marca}])  # fmt: skip
        o = self.oportunidad(titulo, monto)
        s.ligar_cotizacion(o, self.u, cot)
        return o

    def oportunidad(self, titulo, monto):
        return s.crear_oportunidad(self.u, razon_social=self.coe,
                                   datos={"titulo": titulo, "contacto": self.cliente, "etapa": self.etapa,
                                          "monto": D(monto)})  # fmt: skip

    def resumen(self):
        ops = list(Oportunidad.objects.select_related("etapa", "ficha"))
        cots = crm.ligadas(ops)
        return forecast.resumen(ops, GENERAL, marcas=forecast.marcas_mxn(cots, crm.importes(cots.values())))

    def test_entra_por_marca_y_dice_por_que(self):
        self.ligada("Grundfos chica", "2000", "grundfos", "3500")
        self.ligada("Siemens chica", "2000", "Siemens", "3500")
        self.ligada("Grundfos en dólares", "2000", "Grundfos", "200", moneda="USD")
        self.oportunidad("Sin cotización grande", "6000")
        self.oportunidad("Sin cotización chica", "4000")
        r = self.resumen()
        motivos = {o.titulo: o.motivo_forecast for o in r.entran}
        self.assertEqual(set(motivos), {"Grundfos chica", "Grundfos en dólares", "Sin cotización grande"})
        self.assertEqual(motivos["Grundfos en dólares"].monto, D("3700.00"))
        self.assertTrue(motivos["Grundfos chica"].propio)
        self.assertIsNone(motivos["Sin cotización grande"].marca)
        # Al pipeline suma el monto de la oportunidad, no el de la marca.
        self.assertEqual(r.pipeline, D("10000.00"))

    def test_pantalla_muestra_umbrales_y_motivo(self):
        self.ligada("Grundfos chica", "2000", "Grundfos", "3500")
        self.entrar("direccion")
        r = self.client.get(reverse("comercial:forecast"))
        self.assertContains(r, "Grundfos desde $3,000.00")
        self.assertContains(r, "Por qué entra")
        self.assertContains(r, "Grundfos: $3,500.00")
