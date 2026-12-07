"""djangom.texto: normalización, teléfonos de México, parámetros enteros y búsqueda sin acentos.

Pruebas portadas de Creativo (test_telefonos_disenos, test_reglas, test_marco), cimejal (test_nucleo, test_listados) y
gardenia (TelefonoTests), más las de la unión.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings

from djangom.texto import (
    buscar,
    digitos_de_telefono,
    entero_param,
    llamada_de,
    marcadores,
    normalizar,
    numero,
    palabras_de,
    parece_telefono,
    partes_resaltadas,
    rellenar,
    solo_digitos,
    telefono_con_pais,
    telefono_de_mexico,
    telefono_legible,
    telefono_nacional,
    telefono_valido,
    validar_telefono,
    whatsapp_de,
)
from djangom.texto.busqueda import _CON_ACENTO, _SIN_ACENTO, SinAcentos
from tests.app_prueba.models import Nota

# --- Normalización ---------------------------------------------------------------------------------------------


class NormalizarTest(SimpleTestCase):
    def test_minusculas_sin_acentos_y_espacios_simples(self):
        self.assertEqual(normalizar("  José   Pérez\tÑANDÚ "), "jose perez nandu")
        self.assertEqual(normalizar(None), "")

    def test_lo_que_no_se_descompone_se_queda(self):
        """Igual que SinAcentos: quitar «ß» o «ø» en Python y no en la base haría que una búsqueda no se encontrara."""
        self.assertEqual(normalizar("Straße Ø"), "straße ø")

    def test_solo_digitos_ascii(self):
        self.assertEqual(solo_digitos("(378) 555-0100"), "3785550100")
        self.assertEqual(solo_digitos("²٣"), "")
        self.assertEqual(solo_digitos(None), "")


class EnteroParamTest(SimpleTestCase):
    def test_entero_param(self):
        """cimejal #27 / #60: '²' y números enormes daban 500."""
        self.assertIsNone(entero_param("²"))
        self.assertIsNone(entero_param("9" * 30))
        self.assertEqual(entero_param(" 42 "), 42)

    def test_lo_demas_no_es_id(self):
        for valor in (None, "", "-1", "1.5", "1e3", "0x10", "٣"):
            with self.subTest(valor=valor):
                self.assertIsNone(entero_param(valor))
        self.assertEqual(entero_param(7), 7)
        self.assertEqual(entero_param("9" * 9), 999_999_999)


class PartesResaltadasTest(SimpleTestCase):
    def test_partes_resaltadas(self):
        """cimejal M10: qué parte del texto coincidió, con sus acentos."""
        self.assertEqual(partes_resaltadas("Sesión mensual", ["sesion"]), ["", "Sesión", " mensual"])
        self.assertEqual(
            partes_resaltadas("Galardón Papelero 2026", ["papel", "2026"]), ["Galardón ", "Papel", "ero ", "2026", ""]
        )
        self.assertEqual(partes_resaltadas("PÉREZ y pérez", ["perez"]), ["", "PÉREZ", " y ", "pérez", ""])
        self.assertEqual(partes_resaltadas("aaaa", ["aa", "aaa"]), ["", "aaaa", ""])  # tramos encimados, uno solo
        self.assertEqual(partes_resaltadas("Sin coincidencia", ["zz"]), ["Sin coincidencia"])
        self.assertEqual(partes_resaltadas("", ["a"]), [""])

    def test_con_las_palabras_de_una_busqueda(self):
        self.assertEqual(partes_resaltadas("Ébano Fino", palabras_de("ÉBANO")), ["", "Ébano", " Fino"])


class PlantillasTest(SimpleTestCase):
    def test_marcadores_en_orden_y_sin_repetir(self):
        self.assertEqual(
            marcadores("Hola, {nombre} ({nombre}). Tu {pedido} vence {fecha}."), ["nombre", "pedido", "fecha"]
        )
        self.assertEqual(marcadores(""), [])

    def test_rellenar_solo_lo_conocido(self):
        self.assertEqual(rellenar("Hola, {nombre}. {desconocido}", {"nombre": "Ana"}), "Hola, Ana. {desconocido}")

    def test_rellenar_no_evalua_lo_que_escribe_el_usuario(self):
        """No es str.format: «{0}» o «{nombre.__class__}» no se evalúan ni tumban la pantalla."""
        self.assertEqual(rellenar("{0} {nombre.__class__} {", {"nombre": "Ana"}), "{0} {nombre.__class__} {")

    def test_un_valor_con_llaves_no_se_vuelve_a_sustituir(self):
        self.assertEqual(rellenar("{a} {b}", {"a": "{b}", "b": "x"}), "{b} x")


class NumeroTest(SimpleTestCase):
    def test_texto_de_cantidades(self):
        """Creativo: pantalla, PDF y Excel escriben igual cada cantidad."""
        self.assertEqual(
            [numero(Decimal("1.00")), numero(Decimal("1000.00")), numero(Decimal("2.50"))], ["1", "1,000", "2.50"]
        )

    def test_numero_igual_que_el_excel(self):
        """Creativo H129: separador de miles."""
        self.assertEqual(numero(1337), "1,337")
        self.assertEqual(numero("2.50"), "2.50")

    def test_vacio_y_flotantes(self):
        self.assertEqual((numero(None), numero("")), ("—", "—"))
        self.assertEqual(numero(0.1), "0.10")
        self.assertEqual(numero(0), "0")


# --- Teléfonos -------------------------------------------------------------------------------------------------


class TelefonoTest(SimpleTestCase):
    """México: 52 + 10 dígitos. Se aceptan +52, 521, 01, 044/045, espacios, guiones y paréntesis; otro país, en E.164.

    Creativo (encargo del 2026-10-09): los enlaces wa.me deben funcionar todos.
    """

    BUENOS = [
        "378 555 0100",
        "+52 1 378 555 0100",
        "52-378-555-0100",
        "(378) 555-0100",
        "01 378 555 0100",
        "044 378 555 0100",
        "045 378 555 0100",
        "0052 378 555 0100",
        "+52 1 (378) 555-0100",
        "5213785550100",
    ]
    MALOS = ["5550100", "0378104776", "1785550100", "", None, "+52 555 0100", "+12 34", "0000000000000"]
    # De otro país: Creativo los rechazaba, gardenia los guarda (TELEFONO_SOLO_MEXICO los vuelve a rechazar).
    EXTRANJEROS = {
        "+1 212 555 0100": "12125550100",
        "12125550100": "12125550100",  # como lo manda WhatsApp: sin «+»
        "001 212 555 0100": "12125550100",
        "+44 20 7946 0958": "442079460958",
        "+34 612 345 678": "34612345678",
        "3785550100123": "3785550100123",  # 13 dígitos sin 52: se toma como de otro país
        # Con «+» o «00», el código de país manda aunque queden 10 dígitos con cara de lada mexicana.
        "+33 1234 5678": "3312345678",  # Francia, no Guadalajara
        "0033 1234 5678": "3312345678",
        "+1 212 555 010": "1212555010",
    }

    def test_enlaces_de_los_validos(self):
        for numero_ in self.BUENOS:
            with self.subTest(numero=numero_):
                self.assertEqual(telefono_nacional(numero_), "3785550100")
                self.assertTrue(telefono_valido(numero_))
                self.assertEqual(telefono_con_pais(numero_), "523785550100")
                self.assertEqual(whatsapp_de(numero_), "https://wa.me/523785550100")
                self.assertEqual(llamada_de(numero_), "tel:+523785550100")
                self.assertEqual(whatsapp_de(numero_, "Hola, Ana"), "https://wa.me/523785550100?text=Hola%2C%20Ana")
                self.assertEqual(telefono_legible(numero_), "+52 378 555 0100")

    def test_los_invalidos_no_se_enlazan(self):
        for numero_ in self.MALOS:
            with self.subTest(numero=numero_):
                self.assertFalse(telefono_valido(numero_))
                self.assertEqual(
                    (telefono_con_pais(numero_), whatsapp_de(numero_, "Hola"), llamada_de(numero_)), ("", "", "")
                )

    def test_un_numero_de_10_que_empieza_con_52_o_01_se_queda_entero(self):
        self.assertEqual(telefono_nacional("5215550100"), "5215550100")
        self.assertTrue(telefono_valido("5215550100"))
        self.assertEqual(telefono_nacional("0155501001"), "0155501001")
        self.assertFalse(telefono_valido("0155501001"))

    def test_normaliza_formatos_de_whatsapp(self):
        """gardenia: WhatsApp manda los celulares como 521…; se guardan como 52… para no repetir el número."""
        self.assertEqual(telefono_con_pais("5213312345678"), "523312345678")
        self.assertEqual(telefono_con_pais("+52 33 1234 5678"), "523312345678")
        self.assertEqual(telefono_con_pais("33 1234 5678"), "523312345678")
        self.assertEqual(telefono_legible("523312345678"), "+52 33 1234 5678")

    def test_rechaza_basura(self):
        """gardenia: un servicio no guarda un número que no sirve."""
        with self.assertRaises(ValidationError):
            validar_telefono("123")
        self.assertEqual(validar_telefono("(33) 1234-5678"), "523312345678")

    def test_de_otro_pais(self):
        """gardenia: un contacto de WhatsApp puede ser de otro país; se guarda con su código, de 8 a 15 dígitos."""
        for escrito, digitos in self.EXTRANJEROS.items():
            with self.subTest(escrito=escrito):
                self.assertTrue(telefono_valido(escrito))
                self.assertFalse(telefono_de_mexico(escrito))
                self.assertEqual(telefono_con_pais(escrito), digitos)
                self.assertEqual(validar_telefono(escrito), digitos)
                self.assertEqual(telefono_legible(escrito), f"+{digitos}")  # sin agrupar: no se inventa
                self.assertEqual(whatsapp_de(escrito, "Hola"), f"https://wa.me/{digitos}?text=Hola")
                self.assertEqual(llamada_de(escrito), f"tel:+{digitos}")

    def test_con_codigo_52_explicito_es_mexico(self):
        for escrito in ("+52 33 1234 5678", "0052 33 1234 5678", "+52 1 33 1234 5678", "00 52 1 33 1234 5678"):
            with self.subTest(escrito=escrito):
                self.assertTrue(telefono_de_mexico(escrito))
                self.assertEqual(telefono_con_pais(escrito), "523312345678")
                self.assertEqual(telefono_legible(escrito), "+52 33 1234 5678")
        self.assertFalse(telefono_valido("+52 555 0100"))  # 52 explícito pero incompleto: no se toma de otro país

    def test_de_otro_pais_fuera_de_rango(self):
        """gardenia: menos de 8 o más de 15 dígitos no es un número."""
        for escrito in ("+1 234 567", "+1 2345 6789 0123 4567", "+0 212 555 0100"):
            with self.subTest(escrito=escrito):
                self.assertEqual(telefono_con_pais(escrito), "")

    @override_settings(DJANGOM={"TELEFONO_SOLO_MEXICO": True})
    def test_solo_mexico(self):
        """Con TELEFONO_SOLO_MEXICO, lo de otro país no se guarda ni se enlaza (lo que hacía Creativo)."""
        for escrito in self.EXTRANJEROS:
            with self.subTest(escrito=escrito):
                self.assertFalse(telefono_valido(escrito))
                self.assertEqual((telefono_con_pais(escrito), whatsapp_de(escrito), llamada_de(escrito)), ("", "", ""))
                self.assertEqual(telefono_legible(escrito), " ".join(escrito.split()))
        with self.assertRaisesMessage(ValidationError, "escribe los 10 dígitos, con la lada"):
            validar_telefono("+1 212 555 0100")
        self.assertEqual(telefono_con_pais("+52 1 378 555 0100"), "523785550100")
        self.assertEqual(whatsapp_de("378 555 0100"), "https://wa.me/523785550100")

    def test_mensaje_de_error_segun_la_opcion(self):
        with self.assertRaisesMessage(ValidationError, "o el de otro país con + y su código"):
            validar_telefono("123")

    def test_legible_segun_la_lada(self):
        """Ladas de 2 dígitos (CDMX, Guadalajara, Monterrey) y de 3 se agrupan distinto."""
        casos = {"55 1234 5678": "+52 55 1234 5678", "5612345678": "+52 56 1234 5678", "8112345678": "+52 81 1234 5678"}
        for escrito, legible in casos.items():
            with self.subTest(escrito=escrito):
                self.assertEqual(telefono_legible(escrito), legible)
        self.assertEqual(telefono_legible("  555   0100 "), "555 0100")  # inválido: se ve tal cual para corregirlo
        self.assertEqual(telefono_legible(None), "")

    def test_mensaje_de_whatsapp_codificado(self):
        """Creativo: espacios como %20 (con «+» la app enseña el signo); «&», «#», «?» o un salto de línea no cortan."""
        enlace = whatsapp_de("378 555 0100", "Hola, Ana. ¿Cómo vas?")
        self.assertEqual(enlace, "https://wa.me/523785550100?text=Hola%2C%20Ana.%20%C2%BFC%C3%B3mo%20vas%3F")
        self.assertEqual(whatsapp_de("378 555 0100", "a&b#c\nd"), "https://wa.me/523785550100?text=a%26b%23c%0Ad")
        self.assertEqual(whatsapp_de("378 555 0100", "   "), "https://wa.me/523785550100")

    def test_busqueda_que_es_telefono(self):
        """Creativo y cimejal: 7 dígitos o más y casi nada más; una clave como «ABC-0246» se busca por palabras.

        cimejal pedía casi puros dígitos y «(378) 555-0100» o «+52 378 555 0100» no contaban como teléfono.
        """
        casos = {
            "+52 378 555 0100": "3785550100",
            "(378) 555-0100": "3785550100",
            "+52 1 (378) 555-0100": "3785550100",
            "33 1234 5678": "3312345678",
            "555 0100": "5550100",
        }
        for consulta, digitos in casos.items():
            with self.subTest(consulta=consulta):
                self.assertEqual(digitos_de_telefono(consulta), digitos)
                self.assertTrue(parece_telefono(consulta))
        for consulta in ("ABC-0246", "12345 ab", "Oficina 2000", "", None, "123456"):
            with self.subTest(consulta=consulta):
                self.assertEqual(digitos_de_telefono(consulta), "")
                self.assertFalse(parece_telefono(consulta))


# --- Búsqueda sin acentos en la base ---------------------------------------------------------------------------


class SinAcentosTest(SimpleTestCase):
    def test_la_tabla_es_lo_que_hace_normalizar(self):
        self.assertEqual(len(_CON_ACENTO), len(_SIN_ACENTO))
        for con, sin in zip(_CON_ACENTO, _SIN_ACENTO, strict=True):
            self.assertEqual(normalizar(con), sin)
        for letra in "ÁÉÍÓÚÜÑáéíóúüñ":
            self.assertIn(letra, _CON_ACENTO)


class BuscarTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ebano = Nota.objects.create(texto="Papelería Ébano", detalle="Rubén Ruiz", telefono="(33) 1234-5678")
        cls.exito = Nota.objects.create(texto="ÉXITO EXPORTADOR", detalle=None, telefono="+52 1 378 555 0100")
        cls.sesion = Nota.objects.create(texto="Sesión mensual", detalle="Ñandú", telefono="")
        cls.comodin = Nota.objects.create(texto="Descuento 100%", detalle="clave_a", telefono="")

    def ids(self, consulta, campos=("texto", "detalle"), **kwargs):
        return set(buscar(Nota.objects.all(), consulta, campos, **kwargs).values_list("pk", flat=True))

    def test_nul_no_llega_a_la_base(self):
        """Revisión del lote 1: Postgres no admite NUL en un parámetro y `?q=a%00b` daba 500. SQLite sí lo acepta,
        así que aquí se prueba que la palabra ya no lo trae."""
        self.assertEqual(palabras_de("a\x00b"), ("ab",))
        self.assertEqual(list(buscar(Nota.objects.all(), "\x00", ["texto"])), list(Nota.objects.all()))

    def test_sin_acentos_ni_mayusculas(self):
        """cimejal: «PAPELERIA ebano» encuentra «Papelería Ébano»."""
        self.assertEqual(self.ids("PAPELERIA ebano"), {self.ebano.pk})
        self.assertEqual(self.ids("sesion"), {self.sesion.pk})
        self.assertEqual(self.ids("NANDU"), {self.sesion.pk})

    def test_mayusculas_acentuadas_guardadas_asi(self):
        """cimejal: SQLite no pasa «É» a minúsculas; SinAcentos sí."""
        self.assertEqual(self.ids("exito"), {self.exito.pk})
        valor = Nota.objects.annotate(n=SinAcentos("texto")).get(pk=self.exito.pk).n
        self.assertEqual(valor, normalizar(self.exito.texto))

    def test_cada_palabra_en_cualquier_campo(self):
        self.assertEqual(self.ids("ebano ruben"), {self.ebano.pk})
        self.assertEqual(self.ids("ebano ruben", campos=("texto",)), set())
        self.assertEqual(self.ids("ebano zzz"), set())

    def test_campo_nulo_no_tumba_la_busqueda(self):
        self.assertEqual(self.ids("exportador"), {self.exito.pk})

    def test_sin_comodines(self):
        """cimejal: «%%» o «__» no son comodines de LIKE, se buscan como texto."""
        for consulta in ("%%", "__", "%_"):
            with self.subTest(consulta=consulta):
                self.assertEqual(self.ids(consulta), set())
        self.assertEqual(self.ids("100%"), {self.comodin.pk})
        self.assertEqual(self.ids("clave_"), {self.comodin.pk})

    def test_vacia_devuelve_todo(self):
        self.assertEqual(self.ids("   "), set(Nota.objects.values_list("pk", flat=True)))

    def test_por_telefono(self):
        """cimejal: el teléfono se empata por dígitos, se escriba como se escriba."""
        for consulta in ("3312345678", "33 1234 5678", "+52 33 1234 5678"):
            with self.subTest(consulta=consulta):
                self.assertEqual(self.ids(consulta, campos_telefono=["telefono"]), {self.ebano.pk})
        self.assertEqual(self.ids("378 555 0100", campos_telefono=["telefono"]), {self.exito.pk})
        # Sin campos de teléfono, los dígitos se buscan como palabras.
        self.assertEqual(self.ids("3312345678"), set())

    def test_palabras_sin_repetir_y_con_tope(self):
        self.assertEqual(palabras_de("José JOSE pérez"), ("jose", "perez"))
        self.assertEqual(len(palabras_de("a b c d e f g h")), 6)

    def test_sin_campos_es_un_error_de_programacion(self):
        with self.assertRaises(ValueError):
            buscar(Nota.objects.all(), "ebano", ())


class FrasesTest(SimpleTestCase):
    """Revisión visual del dominio: «S.A. de C.V..» en el historial, «a-88213» con el folio en minúsculas y
    descripciones cortadas sin «…»."""

    def test_oracion_no_duplica_el_punto(self):
        from djangom.texto import oracion

        self.assertEqual(oracion("Factura A-1 de Comercial S.A. de C.V."), "Factura A-1 de Comercial S.A. de C.V.")
        self.assertEqual(oracion("Factura A-1 de Ana"), "Factura A-1 de Ana.")
        self.assertEqual(oracion("¿Seguro?"), "¿Seguro?")
        self.assertEqual(oracion(""), "")

    def test_minuscula_inicial_respeta_el_folio(self):
        from djangom.texto import minuscula_inicial

        self.assertEqual(minuscula_inicial("Factura A-88213"), "factura A-88213")
        self.assertEqual(minuscula_inicial("Pedido PED-00012"), "pedido PED-00012")
        self.assertEqual(minuscula_inicial(""), "")

    def test_abreviar_avisa_el_corte(self):
        from djangom.texto import abreviar

        self.assertEqual(abreviar("Silla", 40), "Silla")
        self.assertEqual(abreviar("x" * 50, 10), "x" * 9 + "…")
        self.assertEqual(len(abreviar("x" * 50, 10)), 10)


class BusquedaNormalizadaTest(TestCase):
    """Banco de carga (2026-10-31): con 20 mil contactos el autocompletar tardaba 1.8 s por tecla en Postgres con un
    núcleo. Recalculaba el texto sin acentos en cada fila y unía las personas con JOIN + DISTINCT. Ahora el texto vive
    en una columna generada (CampoBusqueda) y lo de una relación a muchos va por subconsulta."""

    @classmethod
    def setUpTestData(cls):
        from djangom.contactos.models import Contacto, PersonaDeContacto

        cls.empresa = Contacto.objects.create(tipo="empresa", nombre="Papelería Ébano")
        PersonaDeContacto.objects.create(contacto=cls.empresa, nombre="Rubén Ruiz", principal=True)
        PersonaDeContacto.objects.create(contacto=cls.empresa, nombre="Rubén Núñez")
        cls.otra = Contacto.objects.create(tipo="empresa", nombre="ÉXITO Rubén")

    def buscar(self, consulta):
        from djangom.contactos.models import Contacto

        return list(buscar(Contacto.objects.order_by("pk"), consulta, ["busqueda", "personas__busqueda"]))

    def test_la_base_guarda_el_texto_normalizado(self):
        """bulk_create no pasa por save(): la columna la llena la base, no el modelo."""
        from djangom.contactos.models import Contacto

        Contacto.objects.bulk_create([Contacto(tipo="persona", nombre="Ángel ÑANDÚ", correo="a@x.mx")])
        self.assertEqual(Contacto.objects.get(nombre="Ángel ÑANDÚ").busqueda.split(), ["angel", "nandu", "a@x.mx"])

    def test_una_fila_aunque_empaten_varias_hijas(self):
        """Dos personas con «ruben»: la empresa sale una vez, sin DISTINCT."""
        self.assertEqual(self.buscar("RUBEN"), [self.empresa, self.otra])
        self.assertEqual(self.buscar("ebano nunez"), [self.empresa])
        self.assertEqual(self.buscar("exito nunez"), [])

    def test_sin_distinct_ni_calculo_por_fila(self):
        from djangom.contactos.models import Contacto

        sql = str(buscar(Contacto.objects.all(), "ruben", ["busqueda", "personas__busqueda"]).query).upper()
        self.assertNotIn("DISTINCT", sql)
        self.assertNotIn("REPLACE(", sql)
        self.assertNotIn("JOIN", sql.split(" IN (SELECT ")[0])  # la de afuera no se une a las personas

    def test_indice_trigrama_no_hace_nada_fuera_de_postgres(self):
        from types import SimpleNamespace

        from djangom.texto import IndiceTrigrama

        def no_ejecutar(sql):
            raise AssertionError(sql)

        operacion = IndiceTrigrama("contacto", "busqueda")
        self.assertEqual(operacion.deconstruct(), ("IndiceTrigrama", ["contacto", "busqueda"], {}))
        editor = SimpleNamespace(connection=SimpleNamespace(vendor="sqlite"), execute=no_ejecutar)
        operacion.database_forwards("djangom_contactos", editor, None, None)
        operacion.database_backwards("djangom_contactos", editor, None, None)
