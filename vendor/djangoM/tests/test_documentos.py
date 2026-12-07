"""API común de djangom.documentos: importe con letra, emisor con su compatibilidad, decimales capturados, folio de una
serie que se crea sola, destinatarios de correo y el bloque de totales.

Las pruebas de letras vienen de tests/test_ventas.py (ventas.letras se mudó aquí); el resto lo cubren además, por
su uso real, las pruebas de ventas, compras y pagos.
"""

from decimal import Decimal as D
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.db import transaction
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings

from djangom import color
from djangom.documentos import correo, servicios
from djangom.documentos.letras import importe_con_letra, numero_a_letras
from djangom.documentos.pdf import CAMPOS_EMISOR, acentos, css, emisor
from djangom.documentos.vistas import totales
from djangom.folios.models import Serie


class LetrasTest(SimpleTestCase):
    def test_numeros(self):
        casos = {
            0: "cero", 1: "uno", 15: "quince", 21: "veintiuno", 30: "treinta", 31: "treinta y uno", 100: "cien",
            101: "ciento uno", 500: "quinientos", 999: "novecientos noventa y nueve", 1000: "mil", 1001: "mil uno",
            2021: "dos mil veintiuno", 21000: "veintiún mil", 31000: "treinta y un mil", 101000: "ciento un mil",
            1_000_000: "un millón", 2_500_000: "dos millones quinientos mil", 21_000_000: "veintiún millones",
            1_000_000_000: "mil millones", 10**12: "un billón",
        }  # fmt: skip
        for n, texto in casos.items():
            with self.subTest(n=n):
                self.assertEqual(numero_a_letras(n), texto)

    def test_importes(self):
        casos = [
            ("1", "MXN", "UN PESO 00/100 M.N."), ("21.5", "MXN", "VEINTIÚN PESOS 50/100 M.N."),
            ("1234.56", "MXN", "MIL DOSCIENTOS TREINTA Y CUATRO PESOS 56/100 M.N."),
            ("1000000", "MXN", "UN MILLÓN DE PESOS 00/100 M.N."), ("1000100", "MXN", "UN MILLÓN CIEN PESOS 00/100 M.N."),
            ("0.995", "MXN", "UN PESO 00/100 M.N."), ("9533.33", "USD", "NUEVE MIL QUINIENTOS TREINTA Y TRES DÓLARES 33/100 USD"),
        ]  # fmt: skip
        for monto, moneda, texto in casos:
            with self.subTest(monto=monto):
                self.assertEqual(importe_con_letra(D(monto), moneda), texto)

    def test_fuera_de_rango(self):
        for valor in (-1, 10**18):
            with self.subTest(valor=valor), self.assertRaises(ValueError):
                numero_a_letras(valor)
        with self.assertRaises(TypeError):
            numero_a_letras(1.5)


def emisor_de(documento):
    return {"nombre": f"Razón {documento.razon}", "rfc": f"RFC-{documento.razon}"} if documento.razon else None


class EmisorTest(SimpleTestCase):
    def test_todas_las_llaves_aunque_no_se_den(self):
        with override_settings(DJANGOM={}):
            self.assertEqual(emisor(), dict.fromkeys(CAMPOS_EMISOR, ""))

    def test_documentos_emisor_y_compatibilidad_con_ventas_emisor(self):
        with override_settings(DJANGOM={"VENTAS_EMISOR": {"nombre": "Viejo"}}):
            self.assertEqual(emisor()["nombre"], "Viejo")
        with override_settings(
            DJANGOM={"VENTAS_EMISOR": {"nombre": "Viejo"}, "DOCUMENTOS_EMISOR": {"nombre": "Nuevo"}}
        ):
            self.assertEqual(emisor()["nombre"], "Nuevo")

    def test_la_llave_propia_va_primero(self):
        ajustes = {"VENTAS_EMISOR": {"nombre": "Ventas"}, "PAGOS_EMISOR": {"nombre": "Tesorería"}}
        with override_settings(DJANGOM=ajustes):
            self.assertEqual(emisor("PAGOS_EMISOR")["nombre"], "Tesorería")
        with override_settings(DJANGOM={"VENTAS_EMISOR": {"nombre": "Ventas"}, "PAGOS_EMISOR": {}}):
            self.assertEqual(emisor("PAGOS_EMISOR")["nombre"], "Ventas")

    def test_emisor_por_documento(self):
        """Hallazgo de coebsa: varias razones sociales; cada documento sale con la suya y, sin respuesta, con el global."""
        ajustes = {"DOCUMENTOS_EMISOR": {"nombre": "Global"}, "DOCUMENTOS_EMISOR_DE": "tests.test_documentos.emisor_de"}
        with override_settings(DJANGOM=ajustes):
            self.assertEqual(emisor(documento=SimpleNamespace(razon="A"))["nombre"], "Razón A")
            self.assertEqual(emisor(documento=SimpleNamespace(razon=None))["nombre"], "Global")
            self.assertEqual(emisor("PAGOS_EMISOR", documento=SimpleNamespace(razon="B"))["rfc"], "RFC-B")
            self.assertEqual(emisor()["nombre"], "Global")
        with override_settings(DJANGOM={"DOCUMENTOS_EMISOR": {"nombre": "Global"}}):
            self.assertEqual(emisor(documento=SimpleNamespace(razon="A"))["nombre"], "Global")

    def test_color_del_emisor_en_el_pdf(self):
        """Hallazgo de coebsa: cada razón social con su color en los acentos del PDF; sin color, el HTML de siempre."""
        base = {**dict.fromkeys(CAMPOS_EMISOR, ""), "nombre": "Razón A", "rfc": "RFC-A"}
        sin_color = render_to_string("djangom/documentos/_emisor_pdf.html", {"emisor": base})
        # Lo mismo que pintaba antes de existir el color: el comentario y el {% load %} no dejan nada.
        self.assertTrue(sin_color.startswith('\n<div class="dm-doc-emisor">\n  \n  <div>\n'))
        self.assertNotIn("<style", sin_color)
        self.assertEqual(acentos("rojo"), "")
        con_color = render_to_string("djangom/documentos/_emisor_pdf.html", {"emisor": {**base, "color": "#9A3412"}})
        self.assertIn("--dm-primario: #9a3412;", con_color)
        self.assertIn(".dm-doc-tabla th { background: #9a3412; color: #fff;", con_color)
        # Amarillo: el blanco no se lee encima; la cabecera va sobre la variante oscurecida, y la línea con el original.
        claro = acentos("#FACC15")
        oscuro = color.oscurecer_hasta("#facc15")
        self.assertNotEqual(oscuro, "#facc15")
        self.assertIn(f".dm-doc-tabla th {{ background: {oscuro}; color: #fff;", claro)
        self.assertIn(".dm-doc-cabeza { border-bottom-color: #facc15; }", claro)

    def test_css_en_linea(self):
        self.assertIn(".dm-doc-tabla", css())
        self.assertIn(".dm-doc-firma", css())


class DecimalTest(SimpleTestCase):
    def test_lee_con_sus_decimales(self):
        self.assertEqual(servicios.decimal_de(" 2.50 ", 4, "La cantidad"), D("2.5000"))
        with self.assertRaisesMessage(ValidationError, "admite hasta 2 decimales"):
            servicios.decimal_de("1.234", 2, "El descuento")
        for valor in ("abc", "NaN", "Infinity"):
            with self.subTest(valor=valor), self.assertRaisesMessage(ValidationError, "no es un número"):
                servicios.decimal_de(valor, 4, "La cantidad")

    def test_numeros_enormes_son_error_y_no_500(self):
        """Revisión de corrección: «1e30» llegaba a quantize, que lanza InvalidOperation pasados 28 dígitos."""
        for valor in ("1e30", "1" + "0" * 30, "1e40", "-1e40"):
            with self.subTest(valor=valor), self.assertRaisesMessage(ValidationError, "demasiado grande"):
                servicios.decimal_de(valor, 4, "La cantidad")
        with self.assertRaisesMessage(ValidationError, "El monto es demasiado grande"):
            servicios.decimal_de("1000", 2, "El monto", maximo=D("999.99"))
        self.assertEqual(servicios.decimal_de("1,500", 2, "El monto", miles=True), D("1500.00"))
        self.assertEqual(str(servicios.decimal_de("-0", 2, "El monto")), "0.00")

    def test_texto_fiscal(self):
        self.assertEqual(servicios.texto_fiscal({"iva": D("16"), "ieps_tasa": None}), {"iva": "16", "ieps_tasa": None})

    def test_aplicar_montos_sin_calculo_deja_cero(self):
        doc = SimpleNamespace()
        servicios.aplicar_montos(doc, [], None)
        self.assertEqual((doc.subtotal, doc.descuento, doc.traslados, doc.retenciones, doc.total), (0, 0, 0, 0, 0))

    def test_llamar_inventario_traduce_el_error(self):
        def falla():
            raise LookupError("Sin existencia")

        with self.assertRaisesMessage(ValidationError, "Sin existencia"):
            servicios.llamar_inventario(falla)
        self.assertEqual(servicios.llamar_inventario(lambda x: x * 2, 3), 6)


class FolioTest(TestCase):
    def test_crea_la_serie_con_el_prefijo_del_ajuste(self):
        with override_settings(DJANGOM={"PRUEBA_PREFIJO": "PR-"}), transaction.atomic():
            primero = servicios.folio("PRUEBA_SERIE", "prueba", "PRUEBA_PREFIJO", "XX-", None)
            segundo = servicios.folio("PRUEBA_SERIE", "prueba", "PRUEBA_PREFIJO", "XX-", None)
        self.assertEqual(Serie.objects.get(clave="prueba").prefijo, "PR-")
        self.assertTrue(primero.startswith("PR-"))
        self.assertNotEqual(primero, segundo)


class CorreoTest(SimpleTestCase):
    def test_destinatarios(self):
        self.assertEqual(correo.destinatarios("a@x.mx; b@x.mx", "c@x.mx"), (["a@x.mx", "b@x.mx"], ["c@x.mx"]))
        for para, copia in (("", ""), ("no-es-correo", ""), ("a@x.mx", "mal")):
            with self.subTest(para=para, copia=copia), self.assertRaises(ValidationError) as error:
                correo.destinatarios(para, copia)
            self.assertIn("para", error.exception.message_dict)


class TotalesTest(SimpleTestCase):
    def test_pinta_el_documento(self):
        doc = SimpleNamespace(subtotal=D("100"), descuento=D("0"), total=D("116"), moneda="MXN")
        html = totales(doc, None, "Revisa la partida 2.")
        self.assertIn("CIENTO DIECISÉIS PESOS 00/100 M.N.", html)
        self.assertIn("Revisa la partida 2.", html)
        self.assertIn("dm-documento-totales", html)
