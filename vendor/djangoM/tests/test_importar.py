"""djangom.importar: lector de xlsx, columnas, validación, llave, aplicación atómica, comando y vista.

Portado de las rondas E2E de los importadores de cimejal (`importar_empresas`: n 1, 14, 15, 36; r 3, 7; t 11 y la
revisión de candados en la simulación) y de Creativo (`importar_excel`: H34, H112, H114, la clave repetida, el
encabezado en la fila 2, el CP como número, el precio con «$», los varios teléfonos en una celda y las hojas
faltantes). Los xlsx se arman en memoria con openpyxl.
"""

import io
import re
import time
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import openpyxl
from django.contrib.messages import get_messages
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from djangom.importar import (
    ErrorAlAplicar,
    ErrorDeArchivo,
    ErrorDeFila,
    Importacion,
    ImportacionInvalida,
    LibroXlsx,
)
from djangom.importar import columnas as col
from djangom.importar.columnas import ErrorDeCelda, normalizar_encabezado, texto_de_celda
from djangom.importar.lector import FIRMA_OLE
from djangom.importar.vistas import CARPETA, SESION, limpiar_vencidos
from tests.app_prueba.importaciones import ImportarRegistros, ImportarSinLlave
from tests.app_prueba.models import Registro

ENC = ["Clave", "Nombre", "Cantidad", "Precio", "Fecha", "Activo", "Teléfono", "Tipo", "Notas"]


def libro(filas=(), encabezados=ENC, *, hoja="Datos", antes=(), otras=None, arreglar=None) -> bytes:
    """Un .xlsx en bytes: `antes` son filas arriba del encabezado, `otras` hojas previas {nombre: filas}, y
    `arreglar(ws)` toca la hoja antes de guardar (combinar celdas, fórmulas)."""
    wb = openpyxl.Workbook()
    primera = wb.active
    for nombre, renglones in (otras or {}).items():
        ws = wb.create_sheet(nombre)
        for r in renglones:
            ws.append(list(r))
    ws = wb.create_sheet(hoja)
    wb.remove(primera)
    for r in antes:
        ws.append(list(r))
    if encabezados is not None:
        ws.append(list(encabezados))
    for r in filas:
        ws.append(list(r))
    if arreglar:
        arreglar(ws)
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


def reescribir_hoja(datos: bytes, cambio) -> bytes:
    """Cambia el XML de las hojas del libro: para lo que openpyxl no escribe (valor guardado de una fórmula)."""
    entrada, salida = zipfile.ZipFile(io.BytesIO(datos)), io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as nuevo:
        for info in entrada.infolist():
            contenido = entrada.read(info.filename)
            if info.filename.startswith("xl/worksheets/sheet"):
                contenido = cambio(contenido.decode()).encode()
            nuevo.writestr(info, contenido)
    return salida.getvalue()


def fila(clave, nombre, cantidad=None, precio=None, fecha=None, activo=None, telefono=None, tipo=None, notas=None):
    return [clave, nombre, cantidad, precio, fecha, activo, telefono, tipo, notas]


def validar(datos, importacion=ImportarRegistros):
    return importacion().validar(datos)


# --- Lector --------------------------------------------------------------------------------------------------------


class LectorTests(TestCase):
    """Lo que sea que se suba termina en filas o en un ErrorDeArchivo con un texto claro, nunca en una excepción."""

    def error(self, datos) -> str:
        resultado = validar(datos)
        self.assertEqual(resultado.filas, [])
        self.assertFalse(resultado.valido)
        return " ".join(resultado.errores)

    def test_un_csv_no_es_xlsx(self):
        self.assertIn("No es un archivo de Excel (.xlsx)", self.error(b"Clave,Nombre\nA-1,Uno\n"))

    def test_un_xls_viejo_o_con_contrasena(self):
        self.assertIn("Excel viejo (.xls) o un libro protegido", self.error(FIRMA_OLE + b"\x00" * 600))

    def test_un_archivo_vacio(self):
        self.assertIn("vacío", self.error(b""))

    def test_un_zip_danado(self):
        self.assertIn("dañado", self.error(b"PK\x03\x04" + b"basura" * 50))

    def test_un_zip_que_no_es_excel(self):
        salida = io.BytesIO()
        with zipfile.ZipFile(salida, "w") as z:
            z.writestr("hola.txt", "no soy un libro")
        self.assertIn("No pude leerlo como Excel", self.error(salida.getvalue()))

    def test_un_docx_tampoco(self):
        """Otro formato de Office es un zip sano sin libro dentro."""
        salida = io.BytesIO()
        with zipfile.ZipFile(salida, "w") as z:
            z.writestr("[Content_Types].xml", "<Types/>")
            z.writestr("word/document.xml", "<document/>")
        self.assertIn("No pude leerlo como Excel", self.error(salida.getvalue()))

    def test_una_hoja_con_xml_danado(self):
        datos = reescribir_hoja(libro([fila("A-1", "Uno")]), lambda xml: xml.replace("<sheetData>", "<sheetData><row"))
        self.assertIn("dañad", self.error(datos))

    def test_una_ruta_que_no_existe(self):
        self.assertIn("No pude abrir el archivo", self.error("/no/existe/archivo.xlsx"))

    @override_settings(DJANGOM={"IMPORTAR_MAX_BYTES": 2000})
    def test_limite_de_tamano(self):
        self.assertIn("pesa más de", self.error(libro([fila(f"A-{i}", "x" * 50) for i in range(200)])))

    @override_settings(DJANGOM={"IMPORTAR_MAX_BYTES_DESCOMPRIMIDO": 5000})
    def test_un_zip_que_se_infla_al_abrirlo(self):
        self.assertIn("demasiado grande por dentro", self.error(libro([fila(f"A-{i}", "x" * 50) for i in range(200)])))

    def test_lee_de_ruta_bytes_y_archivo_subido(self):
        datos = libro([fila("A-1", "Uno")])
        with TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "registros.xlsx"
            ruta.write_bytes(datos)
            for origen in (datos, ruta, str(ruta), SimpleUploadedFile("r.xlsx", datos), io.BytesIO(datos)):
                with self.subTest(origen=type(origen).__name__):
                    self.assertEqual(validar(origen).conteo["nuevos"], 1)

    def test_celdas_combinadas_copian_su_valor(self):
        """En read_only openpyxl no ve las combinadas: el valor de la esquina va a todo el rango."""

        def combinar(ws):
            ws.merge_cells("B2:B3")

        resultado = validar(libro([fila("A-1", "Compartido"), fila("A-2", None)], arreglar=combinar))
        self.assertEqual([f.valores["nombre"] for f in resultado.filas], ["Compartido", "Compartido"])
        self.assertTrue(resultado.valido)

    def test_celdas_combinadas_con_tope_agregado(self):
        """Auditoría de seguridad run-1, 2026-11-15, importar.lector.mergecell-aggregate-amplification: muchos rangos
        combinados, cada uno bajo el tope por rango, inflaban el mapa de celdas sin límite desde un .xlsx de pocos KB."""

        def combinadas(rangos):
            refs = "".join(f'<mergeCell ref="{r}"/>' for r in rangos)
            return lambda x: x.replace("</sheetData>", f'</sheetData><mergeCells count="{len(rangos)}">{refs}</mergeCells>')

        def leer(datos):
            with LibroXlsx(datos) as lector:
                return list(lector.filas(lector.hoja("Datos")))

        base = libro([fila("A-1", "Uno")])
        muchos = reescribir_hoja(base, combinadas([f"A{n}:A{n + 1}" for n in range(10, 30, 2)]))
        anchos = reescribir_hoja(base, combinadas(["A10:J19", "A20:J29"]))
        with override_settings(DJANGOM={"IMPORTAR_MAX_COMBINADAS": 5}):
            with self.assertRaisesMessage(ErrorDeArchivo, "rangos de celdas combinadas"):
                leer(muchos)
            self.assertEqual(len(leer(anchos)), 2)
        with override_settings(DJANGOM={"IMPORTAR_MAX_CELDAS_COMBINADAS": 150}):
            with self.assertRaisesMessage(ErrorDeArchivo, "celdas combinadas"):
                leer(anchos)
            self.assertEqual(len(leer(muchos)), 2)

    def test_dimensiones_que_mienten(self):
        """Un generador declara «A1» como tamaño de la hoja: con read_only se perdían todas las filas de datos."""
        datos = reescribir_hoja(
            libro([fila("A-1", "Uno"), fila("A-2", "Dos")]),
            lambda x: re.sub(r'<dimension ref="[^"]+"', '<dimension ref="A1"', x),
        )
        self.assertEqual(validar(datos).conteo["nuevos"], 2)

    def test_una_formula_con_valor_guardado_usa_el_valor(self):
        def formula(ws):
            ws["C2"] = "=1+1"

        datos = reescribir_hoja(
            libro([fila("A-1", "Uno")], arreglar=formula), lambda x: x.replace("<f>1+1</f><v />", "<f>1+1</f><v>2</v>")
        )
        self.assertEqual(validar(datos).filas[0].valores["cantidad"], 2)

    def test_un_error_de_excel_no_es_un_dato(self):
        resultado = validar(libro([fila("A-1", "Uno", cantidad="#N/A"), fila("A-2", "Dos", precio="#DIV/0!")]))
        self.assertEqual(
            resultado.filas[0].errores["cantidad"],
            ["Trae un error de Excel (#N/A): corrige la fórmula o escribe el valor."],
        )
        self.assertIn("#DIV/0!", resultado.filas[1].errores["precio"][0])

    def test_libro_se_cierra(self):
        with LibroXlsx(libro([fila("A-1", "Uno")])) as abierto:
            self.assertEqual(abierto.hojas, ["Datos"])
            with self.assertRaisesMessage(ErrorDeArchivo, "no tiene la hoja «Otra». Trae: «Datos»."):
                abierto.hoja("Otra")


class InyeccionDeFormulasTests(TestCase):
    """Nada del archivo se evalúa: una fórmula sin valor guardado es error de la celda, no se calcula ni se toma
    como vacía; un texto que empieza con «=» se guarda como el texto que es."""

    def test_formula_sin_valor_guardado_es_error_y_no_se_ejecuta(self):
        def formula(ws):
            ws["B2"] = "=cmd|' /C calc'!A0"
            ws["C3"] = "=SUM(1,2)"

        resultado = validar(libro([fila("A-1", None), fila("A-2", "Dos")], arreglar=formula))
        self.assertIn("fórmula sin resultado guardado (=cmd|' /C calc'!A0)", resultado.filas[0].errores["nombre"][0])
        self.assertIn("=SUM(1,2)", resultado.filas[1].errores["cantidad"][0])
        with self.assertRaises(ImportacionInvalida):
            ImportarRegistros().aplicar(resultado)
        self.assertFalse(Registro.objects.exists())

    def test_texto_que_parece_formula_se_guarda_literal(self):
        def como_texto(ws):
            ws["B2"] = '=HYPERLINK("http://x","y")'
            ws["B2"].data_type = "s"

        importacion = ImportarRegistros()
        resultado = importacion.validar(libro([fila("A-1", "x")], arreglar=como_texto))
        importacion.aplicar(resultado)
        self.assertEqual(Registro.objects.get().nombre, '=HYPERLINK("http://x","y")')


# --- Columnas ------------------------------------------------------------------------------------------------------


class ColumnasTests(SimpleTestCase):
    def limpiar(self, columna, valor):
        return columna.limpiar(valor)

    def falla(self, columna, valor) -> str:
        with self.assertRaises(ErrorDeCelda) as error:
            columna.limpiar(valor)
        return str(error.exception)

    def test_encabezados_sin_acentos_ni_signos(self):
        """cimejal: «Cumpleaños (contacto)» es «cumpleanos contacto»."""
        self.assertEqual(normalizar_encabezado("  Cumpleaños (contacto) "), "cumpleanos contacto")
        self.assertEqual(normalizar_encabezado("¿Activo?"), "activo")
        self.assertEqual(normalizar_encabezado("Precio U. $"), "precio u")

    def test_texto_de_celda(self):
        """Creativo: un CP 47600 llega como 47600.0; las fechas se leen como en la hoja; espacios simples."""
        self.assertEqual(texto_de_celda(47600.0), "47600")
        self.assertEqual(texto_de_celda(3312345678.0), "3312345678")
        self.assertEqual(texto_de_celda("  Ana   López "), "Ana López")
        self.assertEqual(texto_de_celda(datetime(2026, 1, 26)), "26/01/2026")
        self.assertEqual(texto_de_celda(None), "")

    def test_texto_con_largo_del_campo(self):
        columna = col.Texto("nombre", max_largo=5)
        self.assertEqual(self.limpiar(columna, "  abc "), "abc")
        self.assertEqual(self.falla(columna, "abcdefg"), "tiene 7 caracteres y caben 5.")
        self.assertIsNone(self.limpiar(columna, "   "))

    def test_entero(self):
        """Creativo: 2.0 es 2; lo que no es entero o no cabe no se adivina."""
        columna = col.Entero("n", minimo=0, maximo=32767)
        for valor, esperado in ((2.0, 2), ("1,200", 1200), (" 12 ", 12), ("12.0", 12), (7, 7)):
            self.assertEqual(self.limpiar(columna, valor), esperado)
        self.assertIn("no es un número entero", self.falla(columna, 12.5))
        self.assertIn("no es un número entero", self.falla(columna, "doce"))
        self.assertIn("no es un número entero", self.falla(columna, True))
        self.assertIn("mayor que 32,767", self.falla(columna, 40000))
        self.assertIn("menor que 0", self.falla(columna, -1))

    def test_decimal(self):
        """Creativo: el precio llega como «$1,985.98»; la coma es de miles."""
        columna = col.Decimal("precio", decimales=2)
        self.assertEqual(self.limpiar(columna, "$1,985.98"), Decimal("1985.98"))
        self.assertEqual(self.limpiar(columna, 0.1), Decimal("0.10"))
        self.assertEqual(self.limpiar(columna, 2.675), Decimal("2.68"))
        self.assertEqual(self.limpiar(columna, "(12)"), Decimal("-12.00"))
        self.assertIn("no es una cantidad", self.falla(columna, "doce"))
        self.assertIn("no es una cantidad", self.falla(columna, "NaN"))
        columna.digitos = 5
        self.assertIn("no cabe", self.falla(columna, 1000))

    def test_fechas(self):
        """cimejal (`leer_fecha`): dd/mm/aaaa, aaaa-mm-dd y «15 de marzo de 2001»; Creativo: la fecha con hora."""
        columna = col.Fecha("f")
        for valor in (
            "15/03/2001", "15-03-2001", "2001-03-15", "15/03/01", "15 de marzo de 2001", "15-mar-2001", "15 Mar. 2001",
            datetime(2001, 3, 15, 10, 30), date(2001, 3, 15), "2001-03-15 00:00:00", 36965, 36965.0,
        ):  # fmt: skip
            with self.subTest(valor=valor):
                self.assertEqual(self.limpiar(columna, valor), date(2001, 3, 15))
        self.assertIn("no reconozco la fecha «31/02/2001»", self.falla(columna, "31/02/2001"))
        self.assertIn("no reconozco la fecha «ayer»", self.falla(columna, "ayer"))
        self.assertIn("no es una fecha", self.falla(columna, -5))

    def test_anio_antes_de_1900(self):
        """cimejal n 36: «1890» o «0026» tecleados son error de la fila, como en la app."""
        columna = col.Fecha("f")
        self.assertEqual(self.falla(columna, "01/01/1890"), "el año 1890 no es posible (vino «01/01/1890»).")
        self.assertEqual(self.falla(columna, "15/09/0026"), "el año 26 no es posible (vino «15/09/0026»).")

    def test_fecha_futura(self):
        """Creativo H34 y H112: una fecha de 2099 era un año mal capturado; con futura=False es error."""
        hoy = timezone.localdate()
        self.assertEqual(col.Fecha("f").limpiar(datetime(2099, 5, 15)), date(2099, 5, 15))
        self.assertEqual(
            self.falla(col.Fecha("f", futura=False), datetime(2099, 5, 15)), "15/05/2099 es futura: revisa el año."
        )
        self.assertEqual(col.Fecha("f", futura=False).limpiar(hoy), hoy)

    def test_booleano(self):
        """cimejal: «usa Sí o No»; Creativo: la casilla de Sheets llega como True."""
        columna = col.Booleano("b")
        for valor in (True, "Sí", "si", "SI", "x", "1", 1, "Verdadero"):
            self.assertIs(self.limpiar(columna, valor), True)
        for valor in (False, "No", "n", "0", 0, "FALSO"):
            self.assertIs(self.limpiar(columna, valor), False)
        self.assertEqual(self.falla(columna, "quizá"), "usa Sí o No (vino «quizá»).")

    def test_telefono(self):
        columna = col.Telefono("t")
        self.assertEqual(self.limpiar(columna, "+52 1 (33) 1234-5678"), "523312345678")
        self.assertEqual(self.limpiar(columna, 3785550100.0), "523785550100")
        self.assertIn("no es un teléfono válido", self.falla(columna, "555 0100"))
        self.assertEqual(col.Telefono("t", formato="nacional").limpiar("+52 33 1234 5678"), "3312345678")
        self.assertEqual(col.Telefono("t", formato="legible").limpiar("3312345678"), "+52 33 1234 5678")
        self.assertEqual(col.Telefono("t", formato="original").limpiar(" 33 1234 5678 "), "33 1234 5678")
        with self.assertRaises(ValueError):
            col.Telefono("t", formato="raro")

    def test_varios_telefonos_en_una_celda(self):
        """Creativo: «378 555 0100 / 33 1234 5678»; por defecto es error, con varios="primero" vale el primero."""
        celda = "378 555 0100 / 33 1234 5678"
        self.assertEqual(
            self.falla(col.Telefono("t"), celda), f"trae 2 números («{celda}»): deja uno solo en la celda."
        )
        self.assertEqual(col.Telefono("t", varios="primero").limpiar(celda), "523785550100")
        self.assertEqual(col.Telefono("t", varios="primero").limpiar("33 1234 5678 y 378 555 0100"), "523312345678")

    def test_opcion_por_etiqueta_o_codigo(self):
        """cimejal (`_por_etiqueta`): el código o la etiqueta, sin acentos ni mayúsculas; el principio de una sola."""
        columna = col.Opcion(
            "tipo", opciones=[("alta", "Alta prioridad"), ("normal", "Normal"), ("baja", "Baja prioridad")]
        )
        for valor, codigo in (
            ("Alta prioridad", "alta"),
            ("ALTA PRIORIDAD", "alta"),
            ("normal", "normal"),
            ("baja", "baja"),
            ("Alta", "alta"),
        ):
            self.assertEqual(self.limpiar(columna, valor), codigo)

    def test_opcion_desconocida_no_se_vuelve_otra(self):
        """Creativo H114: un medio «Fax» no se volvía «Llamada»: lo desconocido es error, no se adivina."""
        columna = col.Opcion(
            "medio", opciones=[("llamada", "Llamada"), ("whatsapp", "WhatsApp"), ("llamada_v", "Llamada de voz")]
        )
        self.assertEqual(
            self.falla(columna, "Fax"),
            "«Fax» no es una opción válida. Usa una de: «Llamada», «WhatsApp», «Llamada de voz».",
        )
        self.assertEqual(self.limpiar(columna, "llamada"), "llamada")  # la exacta gana a «Llamada de voz»
        columna = col.Opcion("x", opciones=[("a", "Pago parcial"), ("b", "Pago total")])
        self.assertIn("no es una opción válida", self.falla(columna, "pago"))  # ambiguo: no escoge

    def test_validar_extra(self):
        def par(valor):
            if valor % 2:
                from django.core.exceptions import ValidationError

                raise ValidationError("Debe ser par.")

        columna = col.Entero("n", validar=par)
        self.assertEqual(self.limpiar(columna, 4), 4)
        self.assertEqual(self.falla(columna, 3), "Debe ser par.")

    def test_definicion_con_encabezados_repetidos_falla_al_crearla(self):
        class Mala(Importacion):
            columnas = [col.Texto("a", encabezados=["Nombre"]), col.Texto("nombre")]

        with self.assertRaisesMessage(ImproperlyConfigured, "el encabezado «nombre» es de a y de nombre"):
            Mala()

        class SinLaLlave(Importacion):
            llave = "clave"
            columnas = [col.Texto("nombre")]

        with self.assertRaises(ImproperlyConfigured):
            SinLaLlave()

    def test_la_columna_toma_lo_del_modelo(self):
        importacion = ImportarRegistros()
        por_campo = {c.campo: c for c in importacion.columnas}
        self.assertEqual(por_campo["nombre"].max_largo, 60)
        self.assertEqual(por_campo["precio"].decimales, 2)
        self.assertEqual(por_campo["tipo"].opciones[0], ("alta", "Alta prioridad"))
        self.assertTrue(por_campo["clave"].requerida)  # la llave siempre es obligatoria
        # La definición de la clase no se toca.
        self.assertIsNone(next(c for c in ImportarRegistros.columnas if c.campo == "nombre").max_largo)


# --- Validar -------------------------------------------------------------------------------------------------------


class ValidarTests(TestCase):
    def test_encabezado_bajo_un_titulo_y_tras_otra_hoja(self):
        """cimejal: el export del CRM trae «Resumen» antes y el título arriba; Creativo: Clientes trae el encabezado
        en la fila 2. Se toma la primera hoja con encabezados reconocidos y los números de fila son los de Excel."""
        datos = libro(
            [fila("A-1", "Uno"), fila("A-2", "Dos")],
            antes=[["Reporte de registros"], [], ["Generado el 01/10/2026"]],
            otras={"Resumen": [["Total", 2], ["Clave del mes", "x"]]},
        )
        resultado = validar(datos)
        self.assertEqual((resultado.hoja, resultado.fila_encabezado), ("Datos", 4))
        self.assertEqual([f.numero for f in resultado.filas], [5, 6])

    def test_la_hoja_pedida(self):
        """Creativo: si falta la hoja, el error dice cuáles trae el libro."""
        datos = libro([fila("A-1", "Uno")], otras={"Otra": [ENC, fila("B-1", "Otro")]})

        class DeLaHojaDatos(ImportarRegistros):
            hoja = "Datos"

        self.assertEqual(validar(datos, DeLaHojaDatos).filas[0].valores["clave"], "A-1")

        class DeUnaHojaQueNoEsta(ImportarRegistros):
            hoja = "Clientes"

        self.assertEqual(
            validar(datos, DeUnaHojaQueNoEsta).errores, ["El libro no tiene la hoja «Clientes». Trae: «Otra», «Datos»."]
        )

    def test_sin_encabezados(self):
        resultado = validar(libro([["a", "b"], [1, 2]], encabezados=None))
        self.assertEqual(
            resultado.errores,
            ["No encontré la fila de encabezados en ninguna hoja. Se esperan columnas como «Clave», «Nombre»."],
        )

    def test_falta_una_columna_obligatoria(self):
        resultado = validar(libro([["A-1", 3]], encabezados=["Clave", "Cantidad"]))
        self.assertEqual(resultado.errores, ["Falta la columna «Nombre» (es obligatoria)."])
        self.assertEqual(resultado.filas, [])

    def test_alias_columnas_ignoradas_y_repetidas(self):
        """Creativo: la primera columna de las hojas mensuales no tiene encabezado (" "); no se lista como ignorada."""
        datos = libro(
            [["A-1", "Uno", "5", "x", "Otro nombre", None]],
            encabezados=["Código", "Descripción", "Cantidad", "Color", "Nombre", " "],
        )
        resultado = validar(datos)
        self.assertEqual([c.campo for c in resultado.columnas], ["clave", "nombre", "cantidad"])
        self.assertEqual(resultado.ignorados, ["Color"])
        self.assertEqual(resultado.avisos, ["La columna «Nombre» viene dos veces: se usa la primera."])
        self.assertEqual(resultado.filas[0].valores, {"clave": "A-1", "nombre": "Uno", "cantidad": 5})

    def test_filas_vacias(self):
        """Las vacías entre datos se cuentan; las del final (formato hasta abajo) no."""
        resultado = validar(
            libro([fila("A-1", "Uno"), [None] * 9, ["", "  "], fila("A-2", "Dos"), [None] * 9, [None] * 9])
        )
        self.assertEqual(resultado.conteo["nuevos"], 2)
        self.assertEqual(resultado.vacias, 2)
        self.assertIn("2 filas vacías", resultado.resumen())

    @override_settings(DJANGOM={"IMPORTAR_VACIAS_SEGUIDAS": 3})
    def test_tras_muchas_vacias_seguidas_deja_de_leer(self):
        resultado = validar(libro([fila("A-1", "Uno"), *([[None] * 9] * 5), fila("A-2", "Dos")]))
        self.assertEqual([f.valores["clave"] for f in resultado.filas], ["A-1"])

    def test_fila_de_totales(self):
        """cimejal r 3: una fila «TOTAL» al pie no es un registro: se omite con aviso y no cuenta como error."""
        resultado = validar(
            libro([fila("A-1", "Uno", 10), fila("A-2", "Dos", 5), fila("TOTAL", None, 15), [None, "Gran total", 15]])
        )
        self.assertEqual(resultado.resumen(), "2 nuevos · 0 actualizados · 0 sin cambios · 0 con error · 2 omitidas")
        self.assertEqual(resultado.filas[2].avisos, ["«TOTAL» es una fila de totales, no un registro: no se importó."])
        self.assertTrue(resultado.valido)
        # Con una llave aparte, «Total» es un nombre como cualquiera.
        self.assertEqual(validar(libro([fila("T-1", "Total")])).conteo["nuevos"], 1)

    def test_clave_repetida_en_el_archivo(self):
        """Creativo: la clave repetida en Clientes se reportaba; aquí la segunda es error (aun escrita distinto)."""
        resultado = validar(libro([fila("A-1", "Uno"), fila("B-1", "Dos"), fila("a-1 ", "Tres")]))
        self.assertEqual(resultado.lista_de_errores(), ["Fila 4, Clave: «a-1» ya viene en la fila 2: deja una sola."])

    def test_errores_por_fila_y_columna(self):
        resultado = validar(libro([
            fila("A-1", "Uno", cantidad="tres", fecha="ayer"),
            fila("A-2", None, tipo="Urgente"),
            fila("A-3", "Tres", cantidad=0, tipo="Alta"),
        ]))  # fmt: skip
        self.assertEqual(
            resultado.lista_de_errores(),
            [
                "Fila 2, Cantidad: «tres» no es un número entero.",
                "Fila 2, Fecha: No reconozco la fecha «ayer»: escríbela como dd/mm/aaaa.",
                "Fila 3, Nombre: Está vacía y es obligatoria.",
                "Fila 3, Tipo: «Urgente» no es una opción válida. Usa una de: «Alta prioridad», «Normal», «Baja prioridad».",
                "Fila 4: Un registro de alta prioridad no puede tener cantidad 0.",
            ],
        )
        self.assertEqual(resultado.conteo["con_error"], 3)
        self.assertEqual(resultado.filas[0].celdas["cantidad"], "tres")

    def test_errores_del_modelo_van_a_su_columna(self):
        """full_clean() en la vista previa: lo que el modelo rechaza sale antes de confirmar."""

        class SinLargo(Importacion):
            modelo = Registro
            llave = "clave"
            columnas = [col.Texto("clave", max_largo=0), col.Texto("nombre", max_largo=0)]

        resultado = validar(libro([["A-1", "x" * 70]], encabezados=["Clave", "Nombre"]), SinLargo)
        self.assertIn("nombre", resultado.filas[0].errores)
        self.assertIn("60", resultado.filas[0].errores["nombre"][0])

    def test_validar_no_escribe_ni_bloquea(self):
        """cimejal (revisión de la tercera ronda): la simulación dejaba candados sobre los registros existentes."""
        Registro.objects.create(clave="A-1", nombre="Uno")
        with mock.patch(
            "django.db.models.QuerySet.select_for_update", side_effect=AssertionError("candado al validar")
        ):
            resultado = validar(libro([fila("A-1", "Uno cambiado"), fila("A-2", "Dos")]))
        self.assertEqual((resultado.conteo["actualizados"], resultado.conteo["nuevos"]), (1, 1))
        self.assertEqual(list(Registro.objects.values_list("nombre", flat=True)), ["Uno"])

    @override_settings(DJANGOM={"IMPORTAR_MAX_FILAS": 3})
    def test_limite_de_filas(self):
        resultado = validar(libro([fila(f"A-{i}", "x") for i in range(4)]))
        self.assertEqual(
            resultado.errores, ["El archivo trae más de 3 filas con datos: divídelo en varios y súbelos por separado."]
        )
        self.assertEqual(resultado.filas, [])
        self.assertEqual(validar(libro([fila(f"A-{i}", "x") for i in range(3)])).conteo["nuevos"], 3)

    def test_limite_de_filas_de_la_clase(self):
        class Corta(ImportarRegistros):
            max_filas = 1

        self.assertIn("más de 1 filas", validar(libro([fila("A-1", "x"), fila("A-2", "y")]), Corta).errores[0])


# --- Llave ---------------------------------------------------------------------------------------------------------


class LlaveTests(TestCase):
    def aplicar(self, datos, importacion=ImportarRegistros, **opciones):
        imp = importacion()
        resultado = imp.validar(datos)
        return resultado, imp.aplicar(resultado, **opciones)

    def test_la_llave_actualiza_en_vez_de_duplicar(self):
        Registro.objects.create(clave="A-1", nombre="Uno", cantidad=1)
        resultado, conteo = self.aplicar(libro([fila("A-1", "Uno", 5), fila("A-2", "Dos", 2)]))
        self.assertEqual(resultado.filas[0].cambios, ["cantidad"])
        self.assertEqual(conteo, {"nuevos": 1, "actualizados": 1, "sin_cambios": 0})
        self.assertEqual(dict(Registro.objects.values_list("clave", "cantidad")), {"A-1": 5, "A-2": 2})

    def test_reimportar_lo_mismo_no_cambia_nada(self):
        """cimejal n 1: exportar y volver a importar da todo «sin cambios»."""
        datos = libro([fila("A-1", "Uno", 3, "10.50", "05/01/2024", "Sí", "33 1234 5678", "Normal")])
        self.aplicar(datos)
        resultado, conteo = self.aplicar(datos)
        self.assertEqual(resultado.resumen(), "0 nuevos · 0 actualizados · 1 sin cambios · 0 con error")
        self.assertEqual(conteo, {"nuevos": 0, "actualizados": 0, "sin_cambios": 1})

    def test_una_celda_vacia_no_borra_lo_capturado(self):
        """cimejal n 15: lo que el archivo no trae no se pierde."""
        Registro.objects.create(clave="A-1", nombre="Uno", cantidad=7, notas="Capturado a mano")
        self.aplicar(libro([fila("A-1", "Uno", None, "3")]))
        registro = Registro.objects.get()
        self.assertEqual((registro.cantidad, registro.notas, registro.precio), (7, "Capturado a mano", Decimal("3.00")))

        class Borrando(ImportarRegistros):
            vacio_borra = True

        self.aplicar(libro([fila("A-1", "Uno", None, "3")]), Borrando)
        registro.refresh_from_db()
        self.assertEqual((registro.cantidad, registro.notas), (None, ""))

    def test_na_y_guion_cuentan_como_vacio(self):
        """T1-05, cimejal 0adaa12 y 9821dc5: «N/A», «NA», «-» o «no aplica» no pisan lo capturado ni son fecha o número."""
        Registro.objects.create(clave="A-1", nombre="Uno", cantidad=7, precio=Decimal("5.00"))
        resultado, _ = self.aplicar(libro([fila("A-1", "Uno", " n / a ", "-", "No  Aplica")]))
        self.assertEqual(resultado.lista_de_errores(), [])
        registro = Registro.objects.get()
        self.assertEqual((registro.cantidad, registro.precio), (7, Decimal("5.00")))
        for valor in ("N/A", "na", " - ", "NO APLICA"):
            self.assertIsNone(col.Fecha("alta").limpiar(valor), valor)
            self.assertIsNone(col.Decimal("precio").limpiar(valor), valor)
        with override_settings(DJANGOM={"IMPORTAR_VACIOS": ["s/d"]}):
            self.assertIsNone(col.Entero("n").limpiar("S/D"))
            with self.assertRaises(ErrorDeCelda):
                col.Entero("n").limpiar("N/A")

    def test_la_llave_sin_acentos_ni_mayusculas(self):
        """cimejal n 14: «TAPICERIA» empata con «Tapicería» capturada; no se crea otra."""
        Registro.objects.create(clave="Ñandú-1", nombre="Uno")
        _, conteo = self.aplicar(libro([fila("ÑANDU-1 ", "Uno nuevo")]))
        self.assertEqual(conteo["actualizados"], 1)
        self.assertEqual(list(Registro.objects.values_list("clave", "nombre")), [("Ñandú-1", "Uno nuevo")])

    def test_llave_que_empata_con_dos_no_toca_ninguno(self):
        """cimejal r 7: si la llave puede ser dos registros, la fila es error en vez de escoger uno."""
        Registro.objects.create(clave="AB-1", nombre="Uno")
        Registro.objects.create(clave="ÁB-1", nombre="Otro")
        resultado = validar(libro([fila("ab-1", "Cambiado")]))
        self.assertEqual(
            resultado.lista_de_errores(),
            ["Fila 2: «ab-1» empata con 2 registros («Uno» y «Otro»): no se tocó ninguno."],
        )
        self.assertEqual(set(Registro.objects.values_list("nombre", flat=True)), {"Uno", "Otro"})

    def test_sin_llave_todas_son_nuevas(self):
        _, conteo = self.aplicar(
            libro([["A-1", "Uno"], ["A-2", "Dos"]], encabezados=["Clave", "Nombre"]), ImportarSinLlave
        )
        self.assertEqual(conteo["nuevos"], 2)
        # Sin llave, la base rechaza la clave repetida: se ve en la vista previa (full_clean), no al aplicar.
        resultado = validar(libro([["A-1", "Uno"]], encabezados=["Clave", "Nombre"]), ImportarSinLlave)
        self.assertIn("clave", resultado.filas[0].errores)


# --- Aplicar -------------------------------------------------------------------------------------------------------


class AplicarTests(TestCase):
    def test_con_errores_no_aplica_sin_permiso(self):
        imp = ImportarRegistros()
        resultado = imp.validar(libro([fila("A-1", "Uno"), fila("A-2", "Dos", "x")]))
        with self.assertRaisesMessage(ImportacionInvalida, "1 fila tiene errores"):
            imp.aplicar(resultado)
        self.assertFalse(Registro.objects.exists())

    def test_saltar_filas_con_error(self):
        imp = ImportarRegistros()
        resultado = imp.validar(libro([fila("A-1", "Uno"), fila("A-2", "Dos", "x"), fila("A-3", "Tres")]))
        self.assertEqual(
            imp.aplicar(resultado, saltar_errores=True), {"nuevos": 2, "actualizados": 0, "sin_cambios": 0}
        )
        self.assertEqual(sorted(Registro.objects.values_list("clave", flat=True)), ["A-1", "A-3"])

    def test_un_error_de_archivo_nunca_aplica(self):
        imp = ImportarRegistros()
        resultado = imp.validar(b"no soy excel")
        with self.assertRaises(ImportacionInvalida):
            imp.aplicar(resultado, saltar_errores=True)

    def test_un_error_a_media_aplicacion_no_deja_nada(self):
        """Atomicidad: si la tercera fila falla al guardar, las dos primeras tampoco quedan."""

        class FallaEnLaTercera(ImportarRegistros):
            def guardar(self, fila, existente):
                if fila["clave"] == "A-3":
                    raise ErrorDeFila("el servicio externo no respondió.")
                return super().guardar(fila, existente)

        Registro.objects.create(clave="A-1", nombre="Antes")
        imp = FallaEnLaTercera()
        resultado = imp.validar(
            libro([fila("A-1", "Después"), fila("A-2", "Dos"), fila("A-3", "Tres"), fila("A-4", "Cuatro")])
        )
        self.assertTrue(resultado.valido)
        with self.assertRaises(ErrorAlAplicar) as error:
            imp.aplicar(resultado)
        self.assertEqual(error.exception.numero, 4)
        self.assertEqual(str(error.exception), "Fila 4: el servicio externo no respondió. No se guardó nada.")
        self.assertEqual(list(Registro.objects.values_list("clave", "nombre")), [("A-1", "Antes")])

    def test_un_error_de_la_base_tampoco_deja_nada(self):
        class Choca(ImportarRegistros):
            def guardar(self, fila, existente):
                objeto = super().guardar(fila, existente)
                if fila["clave"] == "A-2":
                    Registro.objects.create(clave="A-1", nombre="Duplicado")  # IntegrityError
                return objeto

        imp = Choca()
        resultado = imp.validar(libro([fila("A-1", "Uno"), fila("A-2", "Dos")]))
        with self.assertRaises(ErrorAlAplicar) as error:
            imp.aplicar(resultado)
        self.assertIsInstance(error.exception.__cause__, IntegrityError)
        self.assertEqual(error.exception.numero, 3)
        self.assertFalse(Registro.objects.exists())

    def test_la_simulacion_da_los_mismos_conteos_que_la_real(self):
        """cimejal t 11: la revisión dice lo mismo que la corrida real, también con una clave repetida."""
        Registro.objects.create(clave="A-1", nombre="Uno")
        datos = libro(
            [
                fila("A-1", "Uno"),
                fila("A-2", "Dos"),
                fila("A-2", "Dos otra vez"),
                fila("A-3", "Tres", "x"),
                fila("A-4", "Cuatro"),
            ]
        )
        imp = ImportarRegistros()
        resultado = imp.validar(datos)
        previa = {k: resultado.conteo[k] for k in ("nuevos", "actualizados", "sin_cambios")}
        self.assertEqual(previa, {"nuevos": 2, "actualizados": 0, "sin_cambios": 1})
        self.assertEqual(imp.aplicar(resultado, saltar_errores=True), previa)

    def test_aplicar_vuelve_a_buscar_lo_que_existe(self):
        """Entre la vista previa y la confirmación alguien dio de alta la misma clave: se actualiza, no se duplica."""
        imp = ImportarRegistros()
        resultado = imp.validar(libro([fila("A-1", "Del archivo")]))
        self.assertEqual(resultado.conteo["nuevos"], 1)
        Registro.objects.create(clave="A-1", nombre="De otra pestaña")
        self.assertEqual(imp.aplicar(resultado)["actualizados"], 1)
        self.assertEqual(list(Registro.objects.values_list("nombre", flat=True)), ["Del archivo"])

    def test_importar_en_un_paso(self):
        resultado, conteo = ImportarRegistros().importar(libro([fila("A-1", "Uno")]), aplicar=True)
        self.assertEqual((resultado.conteo["nuevos"], conteo["nuevos"]), (1, 1))
        self.assertEqual(ImportarRegistros().importar(libro([fila("A-2", "Dos")]))[1], None)
        self.assertEqual(Registro.objects.count(), 1)

    def test_todos_los_tipos_llegan_al_modelo(self):
        ImportarRegistros().importar(
            libro([fila("A-1", "Uno", "1,200", "$99.5", 45292, "x", "+52 33 1234 5678", "baja prioridad", "  nota  ")]),
            aplicar=True,
        )
        r = Registro.objects.get()
        self.assertEqual(
            (r.cantidad, r.precio, r.fecha, r.activo, r.telefono, r.tipo, r.notas),
            (1200, Decimal("99.50"), date(2024, 1, 1), True, "523312345678", "baja", "nota"),
        )


# --- Comando -------------------------------------------------------------------------------------------------------


class ComandoTests(TestCase):
    def correr(self, datos, *args) -> str:
        with TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "registros.xlsx"
            ruta.write_bytes(datos)
            salida = StringIO()
            call_command("importar_registros", str(ruta), *args, stdout=salida)
            return salida.getvalue()

    def test_sin_aplicar_solo_revisa(self):
        salida = self.correr(libro([fila("A-1", "Uno"), fila("A-2", "Dos", "x")], encabezados=[*ENC[:-1], "Color"]))
        self.assertIn("Hoja «Datos» · encabezados en la fila 1", salida)
        self.assertIn("No se leen: Color", salida)
        self.assertIn("Fila 3, Cantidad: «x» no es un número entero.", salida)
        self.assertIn("Revisión: 1 nuevos · 0 actualizados · 0 sin cambios · 1 con error", salida)
        self.assertIn("No se guardó nada (usa --aplicar para guardar).", salida)
        self.assertFalse(Registro.objects.exists())

    def test_aplicar(self):
        Registro.objects.create(clave="A-1", nombre="Uno")
        salida = self.correr(libro([fila("A-1", "Uno", 4), fila("A-2", "Dos"), fila("TOTAL", None)]), "--aplicar")
        self.assertIn("Fila 4: «TOTAL» es una fila de totales", salida)
        self.assertIn("Importación terminada: 1 nuevos · 1 actualizados · 0 sin cambios", salida)
        self.assertEqual(Registro.objects.count(), 2)

    def test_aplicar_con_errores_se_niega(self):
        datos = libro([fila("A-1", "Uno"), fila("A-2", "Dos", "x")])
        with self.assertRaisesMessage(
            CommandError, "1 fila tiene errores: corrígelas o elige saltar las filas con error. No se guardó nada."
        ):
            self.correr(datos, "--aplicar")
        self.assertFalse(Registro.objects.exists())
        salida = self.correr(datos, "--aplicar", "--saltar-errores")
        self.assertIn(
            "Importación terminada: 1 nuevos · 0 actualizados · 0 sin cambios · 1 con error, saltadas", salida
        )

    def test_archivo_que_no_es_excel(self):
        with self.assertRaisesMessage(CommandError, "No es un archivo de Excel (.xlsx)."):
            self.correr(b"Clave,Nombre\n", "--aplicar")

    def test_la_hoja(self):
        datos = libro([fila("A-1", "Uno")], otras={"Otra": [ENC, fila("B-1", "Otro")]})
        self.assertIn("Hoja «Datos»", self.correr(datos, "--hoja", "Datos"))
        with self.assertRaisesMessage(CommandError, "El libro no tiene la hoja «Nada»"):
            self.correr(datos, "--hoja", "Nada")


# --- Vista ---------------------------------------------------------------------------------------------------------


@override_settings(ROOT_URLCONF="tests.importar_urls")
class VistaTests(TestCase):
    def subir(self, datos, url="/importar/", nombre="registros.xlsx"):
        return self.client.post(url, {"archivo": SimpleUploadedFile(nombre, datos)})

    def temporales(self) -> list[str]:
        try:
            return default_storage.listdir(CARPETA)[1]
        except FileNotFoundError:
            return []

    def tearDown(self):
        for nombre in self.temporales():
            default_storage.delete(f"{CARPETA}/{nombre}")

    def test_pagina_de_subir(self):
        respuesta = self.client.get("/importar/")
        self.assertContains(respuesta, 'name="archivo"')
        self.assertContains(respuesta, 'Nombre <span class="dm-importar-oblig">obligatoria</span>', html=False)
        self.assertContains(respuesta, "djangom/importar/importar.css")

    def test_subir_revisar_y_confirmar(self):
        respuesta = self.subir(libro([fila("A-1", "Uno"), fila("A-2", "Dos")]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "<b>2</b> nuevos", html=False)
        self.assertContains(respuesta, "Importar 2 filas")
        self.assertFalse(Registro.objects.exists())
        token = respuesta.context["token"]
        self.assertEqual(self.temporales(), [f"{token}.xlsx"])
        respuesta = self.client.post("/importar/", {"accion": "confirmar", "token": token})
        self.assertRedirects(respuesta, "/listo/", fetch_redirect_response=False)
        self.assertEqual(
            [str(m) for m in get_messages(respuesta.wsgi_request)], ["Importación terminada: 2 nuevos, 0 actualizados."]
        )
        self.assertEqual(Registro.objects.count(), 2)
        self.assertEqual(self.temporales(), [])
        self.assertNotIn(token, self.client.session.get(SESION, {}))
        # El mismo token ya no sirve.
        self.assertEqual(self.client.post("/importar/", {"accion": "confirmar", "token": token}).status_code, 410)
        self.assertEqual(Registro.objects.count(), 2)

    def test_vista_previa_con_errores_marcados(self):
        respuesta = self.subir(libro([fila("A-1", "Uno"), fila("A-2", "Dos", "tres", tipo="Urgente")]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'aria-invalid="true"', count=2)
        self.assertContains(respuesta, "«tres» no es un número entero.")
        self.assertContains(respuesta, "Corrige las filas marcadas")
        self.assertNotContains(respuesta, 'value="confirmar"')
        # Aunque se mande a mano, no se aplica.
        respuesta = self.client.post("/importar/", {"accion": "confirmar", "token": respuesta.context["token"]})
        self.assertEqual(respuesta.status_code, 422)
        self.assertContains(respuesta, "1 fila tiene errores", status_code=422)
        self.assertFalse(Registro.objects.exists())

    def test_saltar_errores_si_la_vista_lo_permite(self):
        respuesta = self.subir(libro([fila("A-1", "Uno"), fila("A-2", "Dos", "x")]), url="/importar-saltando/")
        self.assertContains(respuesta, 'name="saltar"')
        token = respuesta.context["token"]
        respuesta = self.client.post("/importar-saltando/", {"accion": "confirmar", "token": token})
        self.assertEqual(respuesta.status_code, 422)  # sin marcar la casilla, no
        respuesta = self.client.post("/importar-saltando/", {"accion": "confirmar", "token": token, "saltar": "1"})
        self.assertRedirects(respuesta, "/importar-saltando/", fetch_redirect_response=False)
        self.assertEqual(list(Registro.objects.values_list("clave", flat=True)), ["A-1"])

    def test_archivos_que_no_sirven_no_dan_500(self):
        for nombre, datos, texto in (
            ("datos.csv", b"Clave,Nombre\nA-1,Uno\n", "No es un archivo de Excel"),
            ("viejo.xls", FIRMA_OLE + b"\x00" * 100, "Excel viejo"),
            ("roto.xlsx", b"PK\x03\x04roto", "dañado"),
            ("vacio.xlsx", b"", "vacío"),
            ("sin-titulos.xlsx", libro([[1, 2]], encabezados=None), "No encontré la fila de encabezados"),
        ):
            with self.subTest(nombre=nombre):
                respuesta = self.subir(datos, nombre=nombre)
                self.assertContains(respuesta, texto, status_code=422)
        self.assertContains(self.client.post("/importar/", {}), "Elige un archivo", status_code=422)
        self.assertEqual(self.temporales(), [])

    @override_settings(DJANGOM={"IMPORTAR_MAX_BYTES": 3000})
    def test_archivo_grande(self):
        respuesta = self.subir(libro([fila(f"A-{i}", "x" * 50) for i in range(300)]))
        self.assertContains(respuesta, "pesa más de", status_code=422)
        self.assertEqual(self.temporales(), [])

    def test_token_de_otra_sesion_inventado_o_vencido(self):
        token = self.subir(libro([fila("A-1", "Uno")])).context["token"]
        otro = self.client_class()
        self.assertContains(otro.post("/importar/", {"accion": "confirmar", "token": token}), "venció", status_code=410)
        for falso in ("../../etc/passwd", "0" * 32, ""):
            self.assertEqual(self.client.post("/importar/", {"accion": "confirmar", "token": falso}).status_code, 410)
        with mock.patch("djangom.importar.vistas.time.time", return_value=time.time() + 2 * 3600):
            self.assertEqual(self.client.post("/importar/", {"accion": "confirmar", "token": token}).status_code, 410)
        self.assertEqual(self.temporales(), [])  # el vencido se borró
        self.assertFalse(Registro.objects.exists())

    def test_cancelar_borra_el_archivo(self):
        token = self.subir(libro([fila("A-1", "Uno")])).context["token"]
        respuesta = self.client.post("/importar/", {"accion": "cancelar", "token": token})
        self.assertRedirects(respuesta, "/importar/", fetch_redirect_response=False)
        self.assertEqual(self.temporales(), [])

    def test_se_vuelve_a_validar_al_confirmar(self):
        """Entre la vista previa y la confirmación otro usuario cambió la base: se valida otra vez."""
        token = self.subir(libro([fila("A-1", "Uno", 0, tipo="Normal")])).context["token"]
        Registro.objects.create(clave="A-1", nombre="Uno", tipo="alta")
        respuesta = self.client.post("/importar/", {"accion": "confirmar", "token": token})
        self.assertRedirects(respuesta, "/listo/", fetch_redirect_response=False)
        self.assertEqual(Registro.objects.get().cantidad, 0)

    def test_un_error_al_aplicar_vuelve_a_la_vista_previa(self):
        token = self.subir(libro([fila("A-1", "Uno")])).context["token"]
        with mock.patch.object(ImportarRegistros, "guardar", side_effect=ErrorDeFila("no se pudo.")):
            respuesta = self.client.post("/importar/", {"accion": "confirmar", "token": token})
        self.assertContains(respuesta, "Fila 2: no se pudo. No se guardó nada.", status_code=422)
        self.assertEqual(self.temporales(), [f"{token}.xlsx"])  # se puede reintentar

    @override_settings(DJANGOM={"IMPORTAR_VISTA_FILAS": 3})
    def test_la_tabla_muestra_primero_los_errores(self):
        filas = [fila(f"A-{i}", "x") for i in range(10)] + [fila("B-1", "y", "mal")]
        respuesta = self.subir(libro(filas))
        self.assertEqual([f["numero"] for f in respuesta.context["filas"]], [2, 3, 12])
        self.assertContains(respuesta, "Se muestran 3 de 11 filas")

    def test_limpiar_vencidos(self):
        default_storage.save(f"{CARPETA}/{'a' * 32}.xlsx", ContentFile(b"x"))
        self.assertEqual(limpiar_vencidos(ahora=datetime.now(UTC)), 0)
        self.assertEqual(limpiar_vencidos(ahora=datetime.now(UTC) + timedelta(hours=2)), 1)
        self.assertEqual(self.temporales(), [])
