"""djangom.importar con volumen: las consultas de validar y aplicar no crecen con la tabla ni con el archivo.

Banco de carga 2026-10-31 (20 mil contactos, 1 vCPU): buscar_existentes recorría la tabla entera y normalizaba cada
llave en Python, y full_clean hacía una consulta por fila para el campo único; la vista valida dos veces y aplica.
"""

from unittest import mock

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from djangom.importar import ErrorAlAplicar, Importacion, LibroXlsx
from djangom.importar import columnas as col
from djangom.importar.validacion import Precarga
from tests.app_prueba.importaciones import ImportarRegistros, ImportarSinLlave
from tests.app_prueba.models import Registro
from tests.test_importar import fila, libro


def consultas(funcion) -> int:
    with CaptureQueriesContext(connection) as capturadas:
        funcion()
    return len(capturadas)


class ConsultasTests(TestCase):
    def preparar(self, n: int) -> bytes:
        Registro.objects.all().delete()
        Registro.objects.bulk_create(Registro(clave=f"C-{i}", nombre=f"Viejo {i}") for i in range(n * 4))
        filas = [fila(f"c-{i}", f"Nuevo {i}") for i in range(n)] + [fila(f"N-{i}", f"Otro {i}") for i in range(n)]
        return libro(filas)

    def test_validar_no_crece_con_los_datos(self):
        """Banco de carga 2026-10-31: validar con N filas y con 3N hace las mismas consultas."""
        chico = self.preparar(5)
        n_chico = consultas(lambda: ImportarRegistros().validar(chico))
        grande = self.preparar(15)
        n_grande = consultas(lambda: ImportarRegistros().validar(grande))
        self.assertEqual(n_chico, n_grande)
        self.assertLessEqual(n_grande, 3)

    def test_aplicar_no_crece_con_los_datos(self):
        """Banco de carga 2026-10-31: aplicar solo suma las escrituras (una por fila), no las de full_clean."""
        datos = self.preparar(5)
        imp = ImportarRegistros()
        resultado = imp.validar(datos)
        n_chico = consultas(lambda: imp.aplicar(resultado))
        datos = self.preparar(15)
        resultado = imp.validar(datos)
        n_grande = consultas(lambda: imp.aplicar(resultado))
        self.assertEqual(n_grande - n_chico, 2 * (15 - 5))

    def test_buscar_existentes_va_a_la_base_por_los_candidatos(self):
        """Banco de carga 2026-10-31: dos consultas, las mismas con 10 que con 30 claves."""
        Registro.objects.bulk_create(Registro(clave=f"C-{i}", nombre="x") for i in range(40))
        imp = ImportarRegistros()
        for n in (10, 30):
            with self.assertNumQueries(2):
                encontrados = imp.buscar_existentes({f"c-{i}" for i in range(n)})
            self.assertEqual(len(encontrados), n)

    def test_mismos_empates_con_acentos_mayusculas_y_espacios(self):
        """Banco de carga 2026-10-31: el filtro en la base no pierde lo que normalizar empataba en Python."""
        uno = Registro.objects.create(clave="Ñandú-1", nombre="a")
        dos = Registro.objects.create(clave="  ab   2 ", nombre="b")
        tres = Registro.objects.create(clave="ÁRBOL\t3", nombre="c")
        Registro.objects.create(clave="otro", nombre="d")
        encontrados = ImportarRegistros().buscar_existentes({"nandu-1", "ab 2", "arbol 3", "nada"})
        self.assertEqual(encontrados, {"nandu-1": [uno], "ab 2": [dos], "arbol 3": [tres]})

    def test_clave_propia_revisa_todo(self):
        """Banco de carga 2026-10-31: con clave() del proyecto no se filtra en la base (no se sabe qué compara)."""

        class SinGuiones(ImportarRegistros):
            def clave(self, valor):
                return super().clave(valor).replace("-", "") if isinstance(valor, str) else valor

        registro = Registro.objects.create(clave="A-B-1", nombre="a")
        self.assertEqual(SinGuiones().buscar_existentes({"ab1"}), {"ab1": [registro]})

    def test_el_unico_ocupado_da_el_error_de_django(self):
        """Banco de carga 2026-10-31: la precarga del campo único da el mismo mensaje que full_clean."""
        Registro.objects.create(clave="A-1", nombre="a")
        esperado = None
        try:
            Registro(clave="A-1", nombre="b").full_clean()
        except Exception as error:  # noqa: BLE001
            esperado = error.message_dict["clave"]
        resultado = ImportarSinLlave().validar(libro([["A-1", "b"], ["A-2", "c"]], encabezados=["Clave", "Nombre"]))
        self.assertEqual(resultado.filas[0].errores, {"clave": esperado})
        self.assertFalse(resultado.filas[1].errores)

    def test_repetido_en_el_archivo_lo_atrapa_full_clean_al_aplicar(self):
        """Banco de carga 2026-10-31: la precarga se pone al día con lo que se guarda en el mismo aplicar."""
        imp = ImportarSinLlave()
        resultado = imp.validar(libro([["A-1", "b"], ["A-1", "c"]], encabezados=["Clave", "Nombre"]))
        self.assertTrue(resultado.valido)
        with self.assertRaises(ErrorAlAplicar) as error:
            imp.aplicar(resultado)
        self.assertEqual(error.exception.numero, 3)
        self.assertIn("Clave", error.exception.mensaje)
        self.assertFalse(Registro.objects.exists())

    def test_la_hoja_no_se_carga_entera_antes_del_tope(self):
        """Banco de carga 2026-10-31: el tope de filas corta mientras lee, sin juntar la hoja en una lista."""

        class Corta(Importacion):
            modelo = Registro
            columnas = [col.Texto("clave", requerida=True), col.Texto("nombre", requerida=True)]
            max_filas = 3

        leidas = []
        original = LibroXlsx.filas

        def contando(self, nombre):
            for numero, celdas in original(self, nombre):
                leidas.append(numero)
                yield numero, celdas

        with mock.patch("djangom.importar.lector.LibroXlsx.filas", contando):
            resultado = Corta().validar(libro([[f"A-{i}", "x"] for i in range(300)], encabezados=["Clave", "Nombre"]))
        self.assertTrue(resultado.errores)
        self.assertLess(len(leidas), 30)  # las 20 donde se busca el encabezado y las del tope


class PrecargaTests(TestCase):
    """Consejo 2026-10-31: casos de validacion.Precarga que ningún modelo del paquete toca hoy (Contacto, Producto)."""

    def test_un_clean_propio_va_por_django(self):
        """clean() corre después de la precarga: si normaliza el valor único, lo ocupado se consultó con el de antes
        y el duplicado pasaba."""
        Registro.objects.create(clave="ABC", nombre="Existente")

        def clean(registro):
            registro.clave = registro.clave.upper()

        with mock.patch.object(Registro, "clean", clean):
            nuevo = Registro(clave="abc", nombre="Nuevo")
            precarga = Precarga(Registro, [nuevo])
            self.assertFalse(precarga.activa)
            with self.assertRaises(ValidationError) as error:
                precarga.full_clean(nuevo)
        self.assertIn("clave", error.exception.message_dict)

    def test_el_vacio_cuenta_como_ocupado_si_la_base_no_lo_guarda_como_nulo(self):
        Registro.objects.create(clave="", nombre="Sin clave")
        campo = Registro._meta.get_field("clave")
        ocupados = Precarga(Registro, [Registro(clave="", nombre="Otro")]).unicos[campo]
        self.assertEqual("" in ocupados, not connection.features.interprets_empty_strings_as_nulls)

    def test_un_valor_con_nul_no_se_consulta(self):
        """Postgres rechaza NUL en un parámetro: la precarga tronaba antes que el error de campo de clean_fields."""
        with CaptureQueriesContext(connection) as capturadas:
            Precarga(Registro, [Registro(clave="a\x00b", nombre="Raro")])
        self.assertEqual(len(capturadas), 0)
