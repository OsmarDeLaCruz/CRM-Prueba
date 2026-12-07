"""djangom.formato: el formato único de cifras y fechas, sus filtros de plantilla y el widget de número.

Revisión visual del 2026-10-16: un DecimalField de cuatro decimales se pintaba «1845999.0000» en el formulario y
«12.5000» de costo; la bitácora mostraba «1,661,399.100» (otro formato de Decimal que el de las tablas) y el kardex
«16 Oct» contra «16 oct» de la hoja.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from django import forms
from django.db import models
from django.template import Context, Template
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import formato
from djangom.auditoria._valores import legible
from djangom.catalogo.forms import ProductoForm
from djangom.catalogo.models import Producto

from . import catalogo_base, ventas_base

D = Decimal


class CifrasTest(SimpleTestCase):
    def test_cantidad_sin_ceros_de_relleno(self):
        casos = {
            D("12.5000"): "12.5",
            3: "3",
            D("0.125"): "0.125",
            D("1845999.0000"): "1,845,999",
            D("-1250.5"): "-1,250.5",
            D("0.12345"): "0.1235",
            D("-0.00001"): "0",
            2.5: "2.5",
            "7.10": "7.1",
            None: "—",
            "": "—",
            "abc": "abc",
        }
        for valor, esperado in casos.items():
            with self.subTest(valor=valor):
                self.assertEqual(formato.cantidad(valor), esperado)

    def test_precio_dos_decimales_o_hasta_cuatro(self):
        self.assertEqual(formato.precio(D("12.5")), "$12.50")
        self.assertEqual(formato.precio(D("0.4567")), "$0.4567")
        self.assertEqual(formato.precio(D("1845999.0000")), "$1,845,999.00")
        self.assertEqual(formato.precio(D("-3")), "-$3.00")
        self.assertEqual(formato.precio(5, "USD"), "$5.00 USD")
        self.assertEqual(formato.precio(None), "—")

    def test_dinero_siempre_dos_decimales(self):
        self.assertEqual(formato.dinero(D("1661399.1")), "$1,661,399.10")
        self.assertEqual(formato.dinero(D("1845999.0000")), "$1,845,999.00")
        self.assertEqual(formato.dinero(D("0.005")), "$0.01")
        self.assertEqual(formato.dinero(0), "$0.00")
        self.assertEqual(formato.dinero(D("-12.5")), "-$12.50")
        self.assertEqual(formato.dinero(D("-0.001")), "$0.00")
        self.assertEqual(formato.dinero(1250, "USD"), "$1,250.00 USD")
        self.assertEqual(formato.dinero(None), "—")

    def test_dinero_sin_centavos_para_una_tarjeta(self):
        self.assertEqual(formato.dinero(85000, centavos=False), "$85,000")
        self.assertEqual(formato.dinero(D("85000.5"), centavos=False), "$85,000.50")

    def test_porcentaje_de_una_fraccion(self):
        self.assertEqual(formato.porcentaje(D("0.16")), "16 %")
        self.assertEqual(formato.porcentaje(D("0.106667")), "10.67 %")
        self.assertEqual(formato.porcentaje(D("0.106667"), 4), "10.6667 %")
        self.assertEqual(formato.porcentaje(D("0.4237"), 0), "42 %")
        self.assertEqual(formato.porcentaje(D("-0.05")), "-5 %")
        self.assertEqual(formato.porcentaje(None), "—")

    def test_numero_campo_sin_miles_ni_ceros(self):
        self.assertEqual(formato.numero_campo(D("1845999.0000")), "1845999")
        self.assertEqual(formato.numero_campo(D("1845999.0000"), 2), "1845999.00")
        self.assertEqual(formato.numero_campo(D("0.93580"), 2), "0.9358")
        self.assertEqual(formato.numero_campo(D("0.123456")), "0.123456")
        self.assertEqual(formato.numero_campo("1,0"), "1,0")
        self.assertEqual(formato.numero_campo(None), "")


@override_settings(TIME_ZONE="America/Mexico_City", USE_TZ=True)
class DineroCompactoTest(SimpleTestCase):
    def test_millones_miles_y_signo(self):
        """T1-10, Versa, comedores y gardenia: embudo y pagos tenían cada uno su copia, con float y sin el mismo corte."""
        casos = [
            (None, "$0"), (900, "$900"), (Decimal("999.6"), "$1 mil"), (1500, "$1.5 mil"), (350_000, "$350 mil"),
            (999_960, "$1 M"), (Decimal("1234567.89"), "$1.2 M"), (-250_000, "-$250 mil"), (2_500_000_000, "$2,500 M"),
        ]  # fmt: skip
        for valor, esperado in casos:
            self.assertEqual(formato.dinero_compacto(valor), esperado, valor)
        self.assertEqual(formato.dinero_compacto(1500, "USD"), "$1.5 mil USD")
        html = Template("{% load djangom_formato %}{{ v|dinero_compacto }}").render(Context({"v": 1_200_000}))
        self.assertEqual(html, "$1.2 M")


class FechasTest(SimpleTestCase):
    def test_fecha_corta_en_minusculas_sin_depender_del_idioma(self):
        with self.settings(LANGUAGE_CODE="en"):
            self.assertEqual(formato.fecha_corta(date(2026, 10, 16)), "16 oct 2026")
        self.assertEqual(formato.fecha_corta(date(2026, 9, 1), False), "1 sep")
        self.assertEqual(formato.fecha_corta(None), "")

    def test_fecha_y_hora_locales(self):
        utc = datetime(2026, 10, 17, 3, 5, tzinfo=UTC)  # 21:05 del 16 en Guadalajara
        self.assertEqual(formato.fecha_corta(utc), "16 oct 2026")
        self.assertEqual(formato.fecha_hora(utc), "16 oct 2026 21:05")
        self.assertEqual(formato.fecha_hora(date(2026, 10, 16)), "16 oct 2026")
        self.assertEqual(formato.fecha_hora(None), "")

    def test_filtros_de_plantilla(self):
        plantilla = Template(
            "{% load djangom_formato %}{{ c|cantidad }} {{ c|precio }} {{ c|dinero:'USD' }} {{ t|porcentaje:4 }} "
            "{{ f|fecha_corta }} {{ f|fecha_corta:False }} {{ c|numero_campo:2 }}"
        )
        texto = plantilla.render(Context({"c": D("1250.5000"), "t": D("0.106667"), "f": date(2026, 10, 16)}))
        self.assertEqual(texto, "1,250.5 $1,250.50 $1,250.50 USD 10.6667 % 16 oct 2026 16 oct 1250.50")


class CampoNumeroTest(SimpleTestCase):
    def test_pinta_el_valor_sin_ceros_de_relleno(self):
        class Forma(forms.Form):
            cantidad = forms.DecimalField(decimal_places=4, widget=formato.CampoNumero())
            precio = forms.DecimalField(decimal_places=4, widget=formato.CampoNumero(minimo=2))

        html = str(Forma(initial={"cantidad": D("12.5000"), "precio": D("1845999.0000")}))
        self.assertIn('value="12.5"', html)
        self.assertIn('value="1845999.00"', html)
        self.assertIn('step="any"', html)
        self.assertIn('inputmode="decimal"', html)
        self.assertNotIn(".0000", html)

    def test_lo_tecleado_mal_se_ve_tal_cual(self):
        class Forma(forms.Form):
            cantidad = forms.DecimalField(widget=formato.CampoNumero())

        self.assertIn('value="12,5"', str(Forma(data={"cantidad": "12,5"})["cantidad"]))

    def test_formulario_de_producto(self):
        p = Producto(codigo="X", nombre="X", precio=D("1845999.0000"), costo=D("12.5000"))
        html = str(ProductoForm(instance=p)["precio"]) + str(ProductoForm(instance=p)["costo"])
        self.assertIn('value="1845999.00"', html)
        self.assertIn('value="12.50"', html)


class BitacoraTest(SimpleTestCase):
    def test_decimal_de_la_bitacora_con_el_formato_de_las_tablas(self):
        importe = models.DecimalField(max_digits=14, decimal_places=2)
        cantidad = models.DecimalField(max_digits=14, decimal_places=4)
        self.assertEqual(legible(importe, "1661399.100"), "1,661,399.10")
        self.assertEqual(legible(cantidad, "12.5000"), "12.5")
        self.assertEqual(legible(models.IntegerField(), 1500), "1,500")
        self.assertEqual(legible(models.DateField(), "2026-10-16"), "16 oct 2026")


class PlantillasDeCatalogoTest(catalogo_base.Base):
    def test_ficha_y_formulario_sin_ceros_de_relleno(self):
        p = catalogo_base.producto("EQ-1", "1845999", costo=D("12.5"))
        self.client.force_login(self.jefe)
        for url in (
            reverse("djangom_catalogo:producto", args=[p.pk]),
            reverse("djangom_catalogo:producto_editar", args=[p.pk]),
        ):
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200)
                self.assertNotContains(r, ".0000")


class PlantillasDeVentasTest(ventas_base.Base):
    def test_detalle_captura_y_pdf_sin_ceros_de_relleno(self):
        v = self.venta([ventas_base.partida(self.tornillo, "2.5"), ventas_base.partida(self.libro, "3", "1845999")])
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("djangom_ventas:detalle", args=[v.pk]))
        self.assertContains(r, "$1,845,999.00")
        self.assertContains(r, "2.5")
        self.assertNotContains(r, ".0000")
        r = self.client.get(reverse("djangom_ventas:editar", args=[v.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, ".0000")


class CuandoTest(SimpleTestCase):
    """Fecha relativa del contrato premium (2026-11-01): «Hoy», «Mañana», «En 3 días», «Hace 2 días», «Hace 1 año»,
    con la urgencia que colorea ui.css y la fecha exacta en el title."""

    HOY = date(2026, 11, 1)

    def test_textos_y_urgencia(self):
        casos = {
            0: ("Hoy", "hoy"),
            1: ("Mañana", "pronto"),
            3: ("En 3 días", "pronto"),
            7: ("En 7 días", "pronto"),
            8: ("En 8 días", "lejos"),
            45: ("En 1 mes", "lejos"),
            400: ("En 1 año", "lejos"),
            -1: ("Hace 1 día", "vencido"),
            -2: ("Hace 2 días", "vencido"),
            -29: ("Hace 29 días", "vencido"),
            -30: ("Hace 1 mes", "vencido"),
            -95: ("Hace 3 meses", "vencido"),
            -365: ("Hace 1 año", "vencido"),
            -800: ("Hace 2 años", "vencido"),
        }
        for dias, esperado in casos.items():
            with self.subTest(dias=dias):
                self.assertEqual(formato.relativa(self.HOY + timedelta(days=dias), hoy=self.HOY), esperado)

    def test_vacio_y_lo_que_no_es_fecha(self):
        for valor in (None, "", "mañana", 3):
            with self.subTest(valor=valor):
                self.assertIsNone(formato.relativa(valor, hoy=self.HOY))
                self.assertEqual(Template("{% load djangom_formato %}{{ v|cuando }}").render(Context({"v": valor})), "")

    def test_marcado_del_filtro(self):
        en_tres = timezone.localdate() + timedelta(days=3)
        html = Template("{% load djangom_formato %}{{ v|cuando }}").render(Context({"v": en_tres}))
        self.assertEqual(
            html,
            f'<time class="dm-cuando" datetime="{en_tres.isoformat()}" title="{formato.fecha_corta(en_tres)}" '
            'data-urgencia="pronto">En 3 días</time>',
        )

    def test_hace_sin_urgencia_para_actividad_pasada(self):
        """coebsa: el último contacto con |cuando salía en rojo como vencido. |hace: mismo <time>, tinta tenue."""
        hace_tres = timezone.localdate() - timedelta(days=3)
        html = Template("{% load djangom_formato %}{{ v|hace }}").render(Context({"v": hace_tres}))
        self.assertEqual(
            html,
            f'<time class="dm-cuando" datetime="{hace_tres.isoformat()}" title="{formato.fecha_corta(hace_tres)}">'
            "Hace 3 días</time>",
        )
        hoy = Template("{% load djangom_formato %}{{ v|hace }}").render(Context({"v": timezone.now()}))
        self.assertIn(">Hoy</time>", hoy)
        self.assertNotIn("data-urgencia", hoy)
        for valor in (None, "", "ayer"):
            self.assertEqual(Template("{% load djangom_formato %}{{ v|hace }}").render(Context({"v": valor})), "")

    def test_datetime_con_zona_usa_la_fecha_local(self):
        """Las 23:30 de hoy en Ciudad de México ya son mañana en UTC: se lee «Hoy», no «Mañana»."""
        hoy = timezone.localdate()
        noche = timezone.make_aware(datetime(hoy.year, hoy.month, hoy.day, 23, 30)).astimezone(UTC)
        self.assertNotEqual(noche.date(), hoy)
        self.assertEqual(formato.relativa(noche), ("Hoy", "hoy"))
        html = Template("{% load djangom_formato %}{{ v|cuando }}").render(Context({"v": noche}))
        self.assertIn(f'datetime="{hoy.isoformat()}"', html)
        self.assertIn(">Hoy</time>", html)
