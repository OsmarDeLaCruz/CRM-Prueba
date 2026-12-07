"""El cobro de una venta: filas en la tabla de pagos, cobros parciales, saldo y lo registrado antes de tener filas."""

from datetime import timedelta
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from djangom.pagos.models import Pago, Tipo

from comercial import servicios as comercial
from finanzas import servicios as s
from finanzas.models import Comision, CostoVenta, EsquemaComision, Momento, TipoEsquema
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion.models import Remision


class Escenario(Base):
    def setUp(self):
        self.d = self.usuario("direccion", "direccion@prueba.mx")
        self.u = self.usuario("ventas")
        self.p = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=5)
        cot = comercial.guardar_cotizacion(None, self.u, razon_social=fabrica.razon(),
                                           datos={"cliente": fabrica.cliente(), "vendedor": self.u},
                                           partidas=[{"producto": self.p, "cantidad": 2}])  # fmt: skip
        cot = comercial.cambiar_estado(cot, self.u, "enviada")
        comercial.convertir(cot, self.u, oc_cliente="OC-5", acciones=[])
        self.costo = CostoVenta.objects.get(cotizacion_raiz=cot.raiz)
        self.hoy = timezone.localdate()

    def confirmar(self):
        return s.confirmar_costos(self.costo, self.d, {p.pk: ("600", "") for p in self.costo.partidas.all()})

    def cobrar(self, monto, **extra):
        return s.registrar_cobro(self.costo, self.d, monto=monto, fecha=extra.pop("fecha", self.hoy),
                                 forma_pago=extra.pop("forma_pago", "03"), **extra)  # fmt: skip

    def estado(self):
        self.costo = CostoVenta.objects.get(pk=self.costo.pk)
        return s.estados_de_cobro([self.costo])[self.costo.pk]


class Servicio(Escenario):
    def test_el_saldo_parte_del_total_con_iva(self):
        estado = self.estado()
        self.assertEqual(estado.total, self.costo.cotizacion.venta.total)
        self.assertGreater(estado.total, self.costo.ingreso)
        self.assertEqual((estado.pagado, estado.saldo, estado.cobrada), (D("0"), estado.total, False))

    def test_cobros_parciales_son_filas_y_saldo_cero_es_cobrado(self):
        self.confirmar()
        total = self.costo.total
        self.cobrar("1000", referencia="SPEI-1")
        estado = self.estado()
        self.assertEqual((estado.pagado, estado.saldo), (D("1000"), total - 1000))
        self.assertTrue(estado.parcial)
        self.assertFalse(estado.cobrada)
        self.assertIsNone(self.costo.cobrada_en)
        self.cobrar(total - 1000, forma_pago="01")
        estado = self.estado()
        self.assertEqual(estado.saldo, 0)
        self.assertTrue(estado.cobrada)
        self.assertIsNotNone(self.costo.cobrada_en)
        filas = list(Pago.objects.order_by("pk"))
        self.assertEqual([f.tipo for f in filas], [Tipo.ABONO, Tipo.LIQUIDACION])
        self.assertEqual((filas[0].forma_pago, filas[0].referencia, filas[0].contacto), ("03", "SPEI-1", self.costo.cliente))

    def test_un_monto_mayor_al_saldo_se_rechaza_y_no_deja_fila(self):
        self.confirmar()
        with self.assertRaises(ValidationError):
            self.cobrar(self.costo.total + D("0.01"))
        self.cobrar("1000")
        with self.assertRaises(ValidationError):
            self.cobrar(self.costo.total - 999)
        self.assertEqual(Pago.objects.count(), 1)

    def test_pide_fecha_y_forma_de_pago_validas(self):
        self.confirmar()
        for extra in ({"fecha": None}, {"forma_pago": ""}, {"forma_pago": "ZZ"},
                      {"fecha": self.hoy + timedelta(days=1)}):  # fmt: skip
            with self.subTest(extra), self.assertRaises(ValidationError):
                self.cobrar("100", **extra)
        with self.assertRaises(ValidationError):
            self.cobrar("0")
        self.assertFalse(Pago.objects.exists())

    def test_no_se_cobra_sin_confirmar_si_viene_de_cotizacion(self):
        with self.assertRaisesMessage(ValidationError, "Confirma los costos"):
            self.cobrar("100")

    def test_el_mismo_formulario_reenviado_no_cobra_dos_veces(self):
        import uuid

        self.confirmar()
        grupo = uuid.uuid4()
        self.cobrar("100", grupo=grupo)
        self.cobrar("100", grupo=grupo)
        self.assertEqual(self.estado().pagado, D("100"))

    def test_cobro_anterior_sin_filas_sigue_cobrado(self):
        self.confirmar()
        CostoVenta.objects.filter(pk=self.costo.pk).update(cobrada_en=timezone.now())
        estado = self.estado()
        self.assertTrue(estado.cobrada)
        self.assertTrue(estado.sin_filas)
        self.assertEqual(estado.saldo, 0)
        with self.assertRaisesMessage(ValidationError, "ya estaba registrado"):
            self.cobrar("100")

    def test_la_comision_al_cobrar_nace_con_el_ultimo_cobro(self):
        EsquemaComision.objects.create(nombre="Al cobrar", tipo=TipoEsquema.VENTA, porcentaje=D("2"),
                                       momento=Momento.COBRAR)  # fmt: skip
        self.confirmar()
        self.cobrar("1000")
        self.assertFalse(Comision.objects.exists())
        self.cobrar(self.costo.total - 1000)
        self.assertEqual(Comision.objects.get().monto_comision, D("40.00"))

    def test_una_remision_de_venta_se_cobra_antes_de_confirmar(self):
        remision = Remision.objects.create(razon_social=self.costo.razon_social, cliente=self.costo.cliente,
                                           folio="REM-1", total=D("500"), subtotal=D("400"))  # fmt: skip
        costo = CostoVenta.objects.create(razon_social=self.costo.razon_social, remision=remision, documento_folio="REM-1",
                                          cliente=self.costo.cliente, ingreso=D("400"))  # fmt: skip
        s.registrar_cobro(costo, self.d, monto="500", fecha=self.hoy, forma_pago="03")
        self.assertTrue(s.estados_de_cobro([CostoVenta.objects.get(pk=costo.pk)])[costo.pk].cobrada)


class Pantalla(Escenario):
    def ficha(self):
        return self.client.get(reverse("finanzas:costo_detalle", args=[self.costo.pk]))

    def etapas(self, r):
        return [(e.nombre, e.estado) for e in r.context["cab"].etapas]

    def enviar(self, **cambios):
        datos = {"monto": "1000", "fecha": self.hoy.isoformat(), "forma_pago": "03", "referencia": "",
                 "grupo": "2f1b7c3e-8a51-4d6f-9a0e-1c2d3e4f5a6b", **cambios}  # fmt: skip
        return self.client.post(reverse("finanzas:costo_cobro", args=[self.costo.pk]), datos)

    def test_confirmado_sin_cobrar_no_dice_cobrado(self):
        self.client.force_login(self.d)
        self.confirmar()
        r = self.ficha()
        self.assertEqual(self.etapas(r)[2:], [("Confirmado", "actual"), ("Cobrado", "pendiente")])
        self.assertEqual(r.context["cab"].estado, "Confirmado")

    def test_cobro_parcial_y_total_en_la_ficha_y_la_lista(self):
        self.client.force_login(self.d)
        self.confirmar()
        self.enviar()
        r = self.ficha()
        self.assertEqual(self.etapas(r)[2:], [("Confirmado", "actual"), ("Cobrado", "pendiente")])
        self.assertEqual(r.context["cab"].estado, "Confirmado")
        self.assertContains(r, "Registrar cobro")
        self.assertContains(r, Pago.objects.get().folio)
        lista = self.client.get(reverse("finanzas:costos") + "?revision=todas")
        self.assertContains(lista, "Cobro parcial")
        self.enviar(monto=str(self.costo.total - 1000), grupo="3f1b7c3e-8a51-4d6f-9a0e-1c2d3e4f5a6b")
        r = self.ficha()
        self.assertTrue(all(estado == "hecho" for _, estado in self.etapas(r)))
        self.assertEqual(r.context["cab"].estado, "Cobrado")
        self.assertNotContains(r, 'data-dm-abrir="fi-dlg-cobro"')
        lista = self.client.get(reverse("finanzas:costos") + "?revision=todas")
        self.assertContains(lista, ">Cobrada<")

    def test_el_formulario_exige_los_datos_y_no_cobra_de_mas(self):
        self.client.force_login(self.d)
        self.confirmar()
        for cambios in ({"fecha": ""}, {"forma_pago": ""}, {"monto": ""}, {"monto": str(self.costo.total + 1)}):
            with self.subTest(cambios):
                self.enviar(**cambios)
                self.assertFalse(Pago.objects.exists())

    def test_el_dialogo_lleva_fecha_monto_y_forma_de_pago(self):
        self.client.force_login(self.d)
        self.confirmar()
        r = self.ficha()
        for campo in ('name="monto"', 'name="fecha"', 'name="forma_pago"'):
            self.assertContains(r, campo)

    def test_cobro_anterior_se_ve_cobrado(self):
        self.client.force_login(self.d)
        self.confirmar()
        CostoVenta.objects.filter(pk=self.costo.pk).update(cobrada_en=timezone.now())
        r = self.ficha()
        self.assertEqual(r.context["cab"].estado, "Cobrado")
        self.assertTrue(all(estado == "hecho" for _, estado in self.etapas(r)))
        self.assertContains(self.client.get(reverse("finanzas:costos") + "?revision=todas"), ">Cobrada<")

    def test_quien_no_edita_no_puede_cobrar(self):
        self.entrar("compras")
        self.confirmar()
        self.assertEqual(self.enviar().status_code, 403)
        self.assertFalse(Pago.objects.exists())

    def test_cuentas_por_cobrar_muestra_el_saldo_hasta_quedar_en_cero(self):
        self.client.force_login(self.d)
        self.confirmar()
        self.enviar()
        r = self.client.get(reverse("reportes:reporte", args=["cobranza"]))
        fila = next(f for f in r.context["resultado"].filas if f["folio"] == self.costo.documento_folio)
        self.assertEqual((fila["cobrado"], fila["saldo"]), (D("1000"), self.costo.total - 1000))
        self.enviar(monto=str(self.costo.total - 1000), grupo="3f1b7c3e-8a51-4d6f-9a0e-1c2d3e4f5a6b")
        r = self.client.get(reverse("reportes:reporte", args=["cobranza"]))
        self.assertFalse([f for f in r.context["resultado"].filas if f["folio"] == self.costo.documento_folio])
