"""Acuerdos de la reunión del 13 de noviembre en comisiones: tabulador por % de utilidad, ajustable desde la pantalla."""

from decimal import Decimal as D

from django.urls import reverse

from finanzas import servicios as s
from finanzas.models import EsquemaComision, TipoEsquema, TramoComision
from nucleo.tests.base import Base


def tabulador(base="utilidad", **extra):
    esquema = EsquemaComision.objects.create(nombre="Tabulador", tipo=TipoEsquema.TABULADOR, base_tabulador=base, **extra)
    for desde, pct in (("0", "2"), ("20", "4"), ("35", "5")):
        TramoComision.objects.create(esquema=esquema, utilidad_desde=D(desde), porcentaje=D(pct))
    return esquema


class MontoConTabulador(Base):
    def test_el_porcentaje_sale_del_tramo_mas_alto_que_alcanza_la_utilidad(self):
        esquema = tabulador()
        # Utilidad ÷ venta: 40 % → tramo de 35 (5 %); 25 % → tramo de 20 (4 %); 10 % → tramo de 0 (2 %).
        self.assertEqual(s.monto_comision(esquema, D("10000"), D("4000")), ("utilidad", D("5"), D("4000.00"), D("200.00")))
        self.assertEqual(s.monto_comision(esquema, D("10000"), D("2500")), ("utilidad", D("4"), D("2500.00"), D("100.00")))
        self.assertEqual(s.monto_comision(esquema, D("10000"), D("1000")), ("utilidad", D("2"), D("1000.00"), D("20.00")))

    def test_justo_en_el_limite_del_tramo_cuenta_el_tramo(self):
        self.assertEqual(s.monto_comision(tabulador(), D("10000"), D("2000"))[1], D("4"))

    def test_por_debajo_del_primer_tramo_no_hay_comision(self):
        esquema = tabulador()
        self.assertEqual(s.monto_comision(esquema, D("10000"), D("-500")), ("utilidad", D("0"), D("-500.00"), D("0.00")))

    def test_con_base_venta_el_porcentaje_va_sobre_la_venta(self):
        esquema = tabulador(base="venta")
        self.assertEqual(s.monto_comision(esquema, D("10000"), D("4000")), ("venta", D("5"), D("10000.00"), D("500.00")))

    def test_pide_utilidad_y_venta_con_valor(self):
        esquema = tabulador()
        self.assertIsNone(s.monto_comision(esquema, D("10000"), None))
        self.assertIsNone(s.monto_comision(esquema, None, D("100")))
        self.assertIsNone(s.monto_comision(esquema, D("0"), D("0")))


class EdicionDelTabulador(Base):
    def setUp(self):
        self.entrar("direccion")

    def datos(self, tramos=(("0", "2"), ("20", "4")), **extra):
        base = {"nombre": "Tabulador", "tipo": "tabulador", "momento": "facturar", "porcentaje": "0",
                "porcentaje_utilidad": "0", "base_tabulador": "utilidad", "activo": "on", "condiciones": "",
                "tramos-TOTAL_FORMS": str(len(tramos) + 1), "tramos-INITIAL_FORMS": "0",
                "tramos-MIN_NUM_FORMS": "0", "tramos-MAX_NUM_FORMS": "1000"}  # fmt: skip
        for i, (desde, pct) in enumerate(tramos):
            base.update({f"tramos-{i}-utilidad_desde": desde, f"tramos-{i}-porcentaje": pct})
        base.update({f"tramos-{len(tramos)}-utilidad_desde": "", f"tramos-{len(tramos)}-porcentaje": ""})
        return {**base, **extra}

    def test_se_crea_el_esquema_con_sus_tramos(self):
        r = self.client.post(reverse("finanzas:esquema_nuevo"), self.datos())
        self.assertRedirects(r, reverse("finanzas:esquemas"))
        esquema = EsquemaComision.objects.get()
        self.assertEqual([(t.utilidad_desde, t.porcentaje) for t in esquema.tramos.all()], [(D("0"), D("2")), (D("20"), D("4"))])
        self.assertContains(self.client.get(reverse("finanzas:esquemas")), "desde 20 % → 4 %")

    def test_sin_tramos_no_se_guarda_un_tabulador(self):
        r = self.client.post(reverse("finanzas:esquema_nuevo"), self.datos(tramos=()))
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "Agrega al menos un tramo al tabulador.", status_code=422)
        self.assertFalse(EsquemaComision.objects.exists())

    def test_dos_tramos_iguales_no_entran(self):
        r = self.client.post(reverse("finanzas:esquema_nuevo"), self.datos(tramos=(("20", "3"), ("20", "4"))))
        self.assertContains(r, "Hay dos tramos que empiezan en el mismo % de utilidad.", status_code=422)

    def test_se_edita_y_se_quita_un_tramo(self):
        esquema = tabulador()
        ruta = reverse("finanzas:esquema_editar", args=[esquema.pk])
        tramos = list(esquema.tramos.all())
        datos = self.datos(**{"tramos-TOTAL_FORMS": "4", "tramos-INITIAL_FORMS": "3"})
        for i, t in enumerate(tramos):
            datos.update({f"tramos-{i}-id": t.pk, f"tramos-{i}-esquema": esquema.pk,
                          f"tramos-{i}-utilidad_desde": str(t.utilidad_desde), f"tramos-{i}-porcentaje": str(t.porcentaje)})
        datos["tramos-1-porcentaje"] = "4.5"
        datos["tramos-2-DELETE"] = "on"
        datos["tramos-3-utilidad_desde"] = datos["tramos-3-porcentaje"] = ""
        self.assertRedirects(self.client.post(ruta, datos), reverse("finanzas:esquemas"))
        self.assertEqual([(t.utilidad_desde, t.porcentaje) for t in esquema.tramos.all()], [(D("0"), D("2")), (D("20"), D("4.5"))])

    def test_cambiar_a_otro_tipo_borra_el_tabulador(self):
        esquema = tabulador()
        datos = self.datos(tipo="porcentaje_venta", porcentaje="3", tramos=())
        self.assertRedirects(self.client.post(reverse("finanzas:esquema_editar", args=[esquema.pk]), datos), reverse("finanzas:esquemas"))
        self.assertFalse(esquema.tramos.exists())

    def test_la_pantalla_trae_el_formulario_de_tramos_y_esta_en_configuracion(self):
        self.assertContains(self.client.get(reverse("finanzas:esquema_nuevo")), "Tabulador por % de utilidad")
        self.assertContains(self.client.get(reverse("configuracion:inicio")), "Esquemas de comisión")

    def test_quien_no_administra_no_lo_ve_en_configuracion(self):
        self.client.force_login(self.usuario("ventas"))
        self.assertEqual(self.client.get(reverse("configuracion:inicio")).status_code, 403)
