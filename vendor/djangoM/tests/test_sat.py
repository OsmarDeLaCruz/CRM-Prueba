"""djangom.sat: catálogos del CFDI 4.0 generados del catCFDI oficial, validadores y el generador.

Módulo en incubación, sin proyecto de origen (docs/dominio.md). Los catálogos se comprueban contra claves conocidas
del Anexo 20; el generador, con hojas armadas a mano en la forma del Excel del SAT. Con DJANGOM_SAT_XLS apuntando al
.xls oficial se comprueba además que el `catalogos.py` versionado sale tal cual de esa fuente.
"""

import os
import sys
import tempfile
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import skipUnless

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from djangom.sat import (
    CLAVE_PROD_SERV_GENERICA,
    CLAVE_PROD_SERV_GENERICA_DESCRIPCION,
    FUENTE,
    MONEDA_DECIMALES,
    PERSONA_FISICA,
    PERSONA_MORAL,
    RFC_GENERICO_EXTRANJERO,
    RFC_GENERICO_NACIONAL,
    VERSIONES,
    ClaveUnidad,
    Exportacion,
    FormaPago,
    Impuesto,
    Meses,
    MetodoPago,
    Moneda,
    MotivoCancelacion,
    ObjetoImp,
    Periodicidad,
    RegimenFiscal,
    TipoDeComprobante,
    TipoFactor,
    UsoCFDI,
    es_rfc_generico,
    normalizar_rfc,
    regimenes_para,
    rfc_valido,
    tipo_persona,
    usos_para,
    validar_clave_prod_serv,
    validar_clave_unidad,
    validar_cp,
    validar_rfc,
)
from djangom.sat.fuente import fecha_excel, leer_hoja, numero_como_texto

RAIZ = Path(__file__).resolve().parent.parent
CATALOGOS = RAIZ / "src" / "djangom" / "sat" / "catalogos.py"
TODOS = (
    RegimenFiscal,
    UsoCFDI,
    FormaPago,
    MetodoPago,
    ObjetoImp,
    Impuesto,
    TipoFactor,
    TipoDeComprobante,
    Exportacion,
    Periodicidad,
    Meses,
    Moneda,
    ClaveUnidad,
    MotivoCancelacion,
)


def _generador():
    spec = spec_from_file_location("generar_sat", RAIZ / "herramientas" / "generar_sat.py")
    modulo = module_from_spec(spec)
    sys.modules[spec.name] = modulo
    spec.loader.exec_module(modulo)
    return modulo


# --- Catálogos -------------------------------------------------------------------------------------------------


class CatalogosTest(SimpleTestCase):
    def test_claves_esperadas(self):
        esperadas = {
            RegimenFiscal: {"601", "603", "605", "606", "612", "616", "621", "625", "626"},
            UsoCFDI: {"G01", "G03", "I04", "D01", "D10", "S01", "CP01", "CN01"},
            FormaPago: {"01", "02", "03", "04", "28", "99"},
            MetodoPago: {"PUE", "PPD"},
            ObjetoImp: {"01", "02", "03", "04"},
            Impuesto: {"001", "002", "003"},
            TipoFactor: {"Tasa", "Cuota", "Exento"},
            TipoDeComprobante: {"I", "E", "T", "N", "P"},
            Exportacion: {"01", "02", "03", "04"},
            Periodicidad: {"01", "02", "03", "04", "05"},
            Meses: {f"{n:02d}" for n in range(1, 19)},
            Moneda: {"MXN", "USD", "EUR", "XXX"},
            ClaveUnidad: {"H87", "E48", "KGM", "LTR", "MTR", "XBX", "ACT", "HUR", "DAY", "MTK", "MTQ", "SET", "PR"},
            MotivoCancelacion: {"01", "02", "03", "04"},
        }
        for catalogo, claves in esperadas.items():
            with self.subTest(catalogo=catalogo.__name__):
                self.assertLessEqual(claves, set(catalogo.values))

    def test_descripciones_oficiales(self):
        self.assertEqual(RegimenFiscal.C626.label, "Régimen Simplificado de Confianza")
        self.assertEqual(UsoCFDI.G03.label, "Gastos en general.")
        self.assertEqual(UsoCFDI.S01.label, "Sin efectos fiscales.")  # el Excel trae espacios al final
        self.assertEqual(FormaPago.C03.label, "Transferencia electrónica de fondos")
        self.assertEqual(MetodoPago.PPD.label, "Pago en parcialidades o diferido")
        self.assertEqual(ObjetoImp.C02.label, "Sí objeto de impuesto.")
        self.assertEqual(Impuesto.C002.label, "IVA")
        self.assertEqual(ClaveUnidad.H87.label, "Pieza")
        self.assertEqual(ClaveUnidad.E48.label, "Unidad de servicio")
        self.assertEqual(Moneda.MXN.label, "Peso Mexicano")
        self.assertEqual(TipoDeComprobante.INGRESO, "I")
        self.assertEqual(MotivoCancelacion.C01.label, "Comprobantes emitidos con errores con relación.")

    def test_descripciones_no_vacias_y_sin_espacios_sobrantes(self):
        for catalogo in TODOS:
            for clave, descripcion in catalogo.choices:
                with self.subTest(catalogo=catalogo.__name__, clave=clave):
                    self.assertTrue(descripcion)
                    self.assertEqual(descripcion, descripcion.strip())

    def test_claves_numericas_con_ceros_a_la_izquierda(self):
        self.assertTrue(all(len(c) == 3 for c in RegimenFiscal.values))
        self.assertTrue(all(len(c) == 2 for c in FormaPago.values))
        self.assertTrue(all(len(c) == 3 for c in Impuesto.values))

    def test_persona_de_cada_regimen(self):
        self.assertIn("612", regimenes_para(PERSONA_FISICA))
        self.assertNotIn("601", regimenes_para(PERSONA_FISICA))
        self.assertIn("601", regimenes_para(PERSONA_MORAL))
        self.assertNotIn("612", regimenes_para(PERSONA_MORAL))
        # RESICO aplica a las dos
        self.assertIn("626", regimenes_para(PERSONA_FISICA))
        self.assertIn("626", regimenes_para(PERSONA_MORAL))
        self.assertEqual(regimenes_para(PERSONA_MORAL)[0], RegimenFiscal.C601)  # orden del catálogo

    def test_usos_por_regimen(self):
        self.assertIn(UsoCFDI.G03, usos_para("626"))
        self.assertIn(UsoCFDI.G03, usos_para(RegimenFiscal.C601))
        self.assertIn(UsoCFDI.D01, usos_para("612"))
        self.assertNotIn(UsoCFDI.D01, usos_para("601"))
        # sueldos y salarios no admite gastos en general, sí nómina
        self.assertNotIn(UsoCFDI.G03, usos_para("605"))
        self.assertIn(UsoCFDI.CN01, usos_para("605"))
        # público en general (616): sin efectos fiscales
        self.assertIn(UsoCFDI.S01, usos_para("616"))
        self.assertNotIn(UsoCFDI.G03, usos_para("616"))

    def test_usos_por_regimen_y_tipo_de_persona(self):
        moral = usos_para("626", PERSONA_MORAL)
        self.assertIn(UsoCFDI.G03, moral)
        self.assertNotIn(UsoCFDI.D01, moral)
        self.assertNotIn(UsoCFDI.D01, usos_para("626", PERSONA_FISICA))  # D01 no admite RESICO como receptor

    def test_regimen_o_tipo_desconocido(self):
        with self.assertRaises(ValueError):
            usos_para("999")
        with self.assertRaises(ValueError):
            regimenes_para("empresa")
        with self.assertRaises(ValueError):
            usos_para("601", "empresa")

    def test_monedas_y_prod_serv(self):
        self.assertEqual(MONEDA_DECIMALES["MXN"], 2)
        self.assertEqual(CLAVE_PROD_SERV_GENERICA, "01010101")
        self.assertEqual(CLAVE_PROD_SERV_GENERICA_DESCRIPCION, "No existe en el catálogo")

    def test_cabecera_con_fuente_y_versiones(self):
        self.assertTrue(FUENTE["url"].startswith("http://omawww.sat.gob.mx/"))
        self.assertRegex(FUENTE["fecha"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(len(FUENTE["sha256"]), 64)
        self.assertIn("c_UsoCFDI", VERSIONES)
        texto = CATALOGOS.read_text(encoding="utf-8")
        self.assertIn(FUENTE["sha256"], texto.split('"""')[1])
        self.assertIn("ARCHIVO GENERADO", texto.split('"""')[1])


# --- RFC -------------------------------------------------------------------------------------------------------


class RfcTest(SimpleTestCase):
    def test_validos(self):
        self.assertEqual(validar_rfc("ABC010101AB1"), "ABC010101AB1")  # moral, 12
        self.assertEqual(validar_rfc("GODE561231GR8"), "GODE561231GR8")  # física, 13
        self.assertEqual(validar_rfc("ÑA&B850615XYA"), "ÑA&B850615XYA")  # Ñ, & y homoclave terminada en A
        self.assertEqual(validar_rfc(RFC_GENERICO_NACIONAL), RFC_GENERICO_NACIONAL)
        self.assertEqual(validar_rfc(RFC_GENERICO_EXTRANJERO), RFC_GENERICO_EXTRANJERO)

    def test_normaliza(self):
        self.assertEqual(validar_rfc("  gode-561231 gr8 "), "GODE561231GR8")
        self.assertEqual(normalizar_rfc("abc.010101.ab1"), "ABC010101AB1")
        self.assertEqual(normalizar_rfc(None), "")

    def test_fecha_dentro_del_rfc(self):
        self.assertTrue(rfc_valido("ABCD000229AB1"))  # 29 de febrero de 2000
        for rfc in ("ABCD010229AB1", "ABCD011301AB1", "ABC010132AB1", "ABC010100AB1"):
            with self.subTest(rfc=rfc), self.assertRaises(ValidationError) as caso:
                validar_rfc(rfc)
            self.assertEqual(caso.exception.code, "rfc_fecha")

    def test_invalidos(self):
        casos = {
            "": "rfc_vacio",
            None: "rfc_vacio",
            "ABC010101AB": "rfc_largo",
            "ABCDE010101AB1": "rfc_largo",
            "AB1010101AB1": "rfc_formato",  # moral con dígito en las letras
            "ABC1010101AB1": "rfc_formato",  # física con dígito en las letras
            "ABC010101ABB": "rfc_formato",  # el último de la homoclave es dígito o A
            "ABC010101A-1": "rfc_largo",  # el guion se quita y quedan 11
            "ABCD010101A@1": "rfc_formato",
        }
        for rfc, codigo in casos.items():
            with self.subTest(rfc=rfc), self.assertRaises(ValidationError) as caso:
                validar_rfc(rfc)
            self.assertEqual(caso.exception.code, codigo)
            self.assertFalse(rfc_valido(rfc))

    def test_mensajes_en_espanol(self):
        with self.assertRaises(ValidationError) as caso:
            validar_rfc("ABC")
        self.assertIn("12 caracteres", caso.exception.messages[0])

    def test_tipo_de_persona(self):
        self.assertEqual(tipo_persona("ABC010101AB1"), PERSONA_MORAL)
        self.assertEqual(tipo_persona("GODE561231GR8"), PERSONA_FISICA)
        self.assertEqual(tipo_persona(RFC_GENERICO_NACIONAL), PERSONA_FISICA)
        with self.assertRaises(ValidationError):
            tipo_persona("NOESRFC")

    def test_genericos(self):
        self.assertTrue(es_rfc_generico("xaxx010101000"))
        self.assertTrue(es_rfc_generico(RFC_GENERICO_EXTRANJERO))
        self.assertFalse(es_rfc_generico("GODE561231GR8"))


# --- Código postal y claves ------------------------------------------------------------------------------------


class ClavesTest(SimpleTestCase):
    def test_codigo_postal(self):
        self.assertEqual(validar_cp(" 44100 "), "44100")
        self.assertEqual(validar_cp("01000"), "01000")
        for cp in ("4410", "441000", "44 100", "4410A", "", None):
            with self.subTest(cp=cp), self.assertRaises(ValidationError) as caso:
                validar_cp(cp)
            self.assertIn("5 dígitos", caso.exception.messages[0])

    def test_clave_unidad(self):
        self.assertEqual(validar_clave_unidad("H87"), "H87")
        self.assertEqual(validar_clave_unidad("PR"), "PR")
        self.assertEqual(validar_clave_unidad("Ohm"), "Ohm")  # el catálogo distingue mayúsculas
        for clave in ("H", "H877", "H-7", ""):
            with self.subTest(clave=clave), self.assertRaises(ValidationError):
                validar_clave_unidad(clave)

    def test_clave_prod_serv(self):
        self.assertEqual(validar_clave_prod_serv("01010101"), "01010101")
        self.assertEqual(validar_clave_prod_serv(" 43211500 "), "43211500")
        for clave in ("0101010", "010101011", "0101010A", ""):
            with self.subTest(clave=clave), self.assertRaises(ValidationError):
                validar_clave_prod_serv(clave)


# --- Lectura del Excel y generador -----------------------------------------------------------------------------


def _celdas(nombre, encabezado, filas, version=(4.0, 1.0, 0.0, 45038.0, 44562.0, "")):
    """Una hoja con la forma del catCFDI: título, versión, encabezado (primera celda = nombre) y datos."""
    return [
        [f"Catálogo {nombre}.", "", ""],
        ["Versión CFDI", "Versión catálogo", "Revisión catálogo", "Fecha publicación de catálogo"],
        list(version),
        ["", "", ""],
        [nombre, *encabezado],
        *[list(f) for f in filas],
    ]


def _hojas_de_prueba(generador):
    simple = ["Descripción", "Fecha inicio de vigencia", "Fecha fin de vigencia"]
    hojas = {
        "c_RegimenFiscal": _celdas(
            "c_RegimenFiscal",
            ["Descripción", "Física", "Moral", "Fecha de inicio de vigencia", "Fecha de fin de vigencia"],
            [
                [601.0, "General de Ley Personas Morales", "No", "Sí", 44562.0, ""],
                [605.0, "Sueldos y Salarios", "Sí", "No", 44562.0, ""],
                [626.0, "Régimen Simplificado de Confianza", "Sí", "Sí", 44562.0, ""],
            ],
        ),
        "c_UsoCFDI": _celdas(
            "c_UsoCFDI",
            [
                "Descripción",
                "Aplica para tipo persona",
                "",
                "Inicio",
                "Fecha fin de vigencia",
                "Régimen Fiscal Receptor",
            ],
            [
                ["", "", "Física", "Moral", "", "", ""],  # subencabezado sin clave: se salta
                ["G03", "Gastos en general.", "Sí", "Sí", 44562.0, "", "601, 626"],
                ["CN01", "Nómina", "Sí", "No", 44562.0, "", 605.0],
            ],
        ),
        "c_FormaPago": _celdas(
            "c_FormaPago",
            simple,
            [
                [1.0, "Efectivo", 44562.0, ""],
                [7.0, "Dada de baja", 44562.0, 44600.0],
                [99.0, "Por definir", 44562.0, ""],
            ],
        ),
        "c_MetodoPago": _celdas("c_MetodoPago", simple, [["PUE", "Pago en una sola exhibición", 44562.0, ""]]),
        "c_ObjetoImp": _celdas("c_ObjetoImp", simple, [["02", "Sí objeto de impuesto.", 44562.0, ""]]),
        "c_Impuesto": _celdas("c_Impuesto", ["Descripción", "Fecha fin de vigencia"], [[2.0, "IVA", ""]]),
        "c_TipoFactor": _celdas(
            "c_TipoFactor", ["Fecha inicio de vigencia", "Fecha fin de vigencia"], [["Tasa", 1.0, ""]]
        ),
        "c_TipoDeComprobante": _celdas("c_TipoDeComprobante", simple, [["I", "Ingreso", 44562.0, ""]]),
        "c_Exportacion": _celdas("c_Exportacion", simple, [["01", "No aplica", 44562.0, ""]]),
        "c_Periodicidad": _celdas("c_Periodicidad", simple, [["04", "Mensual", 44562.0, ""]]),
        "c_Meses": _celdas("c_Meses", simple, [["01", "Enero", 44562.0, ""]]),
        "c_Moneda": _celdas(
            "c_Moneda",
            ["Descripción", "Decimales", "Porcentaje variación", "Fecha inicio de vigencia", "Fecha fin de vigencia"],
            [[c, f"Moneda {c}", "2", 5.0, 44562.0, ""] for c in generador.MONEDAS],
        ),
        "c_ClaveUnidad": _celdas(
            "c_ClaveUnidad",
            ["Nombre", "Descripción", "Nota", "Fecha de inicio de vigencia", "Fecha de fin de vigencia", "Símbolo"],
            [[c, f"Unidad {c} ", "", "", 44562.0, "", ""] for c in generador.UNIDADES],
        ),
        "c_ClaveProdServ": _celdas(
            "c_ClaveProdServ",
            ["Descripción", "IVA", "IEPS", "Complemento", "FechaInicioVigencia", "FechaFinVigencia"],
            [["01010101", "No existe en el catálogo", "Opcional", "Opcional", "", 44562.0, ""]],
        ),
    }
    return {nombre: leer_hoja(nombre, celdas) for nombre, celdas in hojas.items()}


FUENTE_DE_PRUEBA = {"archivo": "catCFDI_V_4_20260101.xls", "fecha": "2026-01-01", "sha256": "0" * 64, "url": "x"}


class FuenteTest(SimpleTestCase):
    def test_numeros_y_fechas_de_excel(self):
        self.assertEqual(numero_como_texto(601.0), "601")
        self.assertEqual(numero_como_texto(" G03 "), "G03")
        self.assertEqual(fecha_excel(45038.0).isoformat(), "2023-04-22")
        self.assertIsNone(fecha_excel(0.0))
        self.assertIsNone(fecha_excel(""))

    def test_hoja_con_version_y_vigentes(self):
        hojas = _hojas_de_prueba(_generador())
        forma = hojas["c_FormaPago"]
        self.assertEqual(forma.version(), "versión 1, revisión 0, publicada 2023-04-22")
        self.assertEqual([numero_como_texto(f[0]) for f in forma.vigentes()], ["1", "99"])
        self.assertEqual(len(hojas["c_UsoCFDI"].filas), 2)

    def test_hoja_sin_la_forma_esperada(self):
        with self.assertRaises(ValueError):
            leer_hoja("c_Otro", [["nada"], ["que ver"]])


class GeneradorTest(SimpleTestCase):
    def setUp(self):
        self.generador = _generador()
        self.hojas = _hojas_de_prueba(self.generador)

    def test_determinista(self):
        primero = self.generador.generar(self.hojas, FUENTE_DE_PRUEBA)
        segundo = self.generador.generar(dict(reversed(list(self.hojas.items()))), dict(FUENTE_DE_PRUEBA))
        self.assertEqual(primero, segundo)
        self.assertEqual(self.generador.formatear(primero), self.generador.formatear(segundo))

    def test_salida_es_python_valido_y_fiel_a_la_fuente(self):
        texto = self.generador.formatear(self.generador.generar(self.hojas, FUENTE_DE_PRUEBA))
        espacio = {}
        exec(compile(texto, "catalogos.py", "exec"), espacio)  # texto generado aquí mismo, de hojas de prueba
        self.assertEqual(espacio["FormaPago"].choices, [("01", "Efectivo"), ("99", "Por definir")])  # sin la de baja
        self.assertEqual(espacio["RegimenFiscal"].C601.label, "General de Ley Personas Morales")
        self.assertEqual(espacio["REGIMENES_PERSONA_MORAL"], frozenset({"601", "626"}))
        self.assertEqual(espacio["USO_REGIMENES_RECEPTOR"]["CN01"], frozenset({"605"}))  # 605.0 numérico
        self.assertEqual(espacio["Impuesto"].C002, "002")
        self.assertEqual(espacio["TipoDeComprobante"].INGRESO, "I")
        self.assertEqual(espacio["TipoFactor"].TASA.label, "Tasa")
        self.assertEqual(espacio["ClaveUnidad"].H87.label, "Unidad H87")
        self.assertEqual(espacio["FUENTE"], FUENTE_DE_PRUEBA)
        self.assertIn("catCFDI_V_4_20260101.xls", texto.split('"""')[1])

    def test_falta_una_clave_del_subconjunto(self):
        self.hojas["c_Moneda"] = leer_hoja(
            "c_Moneda", _celdas("c_Moneda", ["Descripción", "Fecha fin de vigencia"], [])
        )
        with self.assertRaisesRegex(ValueError, "MXN"):
            self.generador.generar(self.hojas, FUENTE_DE_PRUEBA)

    def test_falta_una_hoja(self):
        del self.hojas["c_Meses"]
        with self.assertRaisesRegex(ValueError, "c_Meses"):
            self.generador.generar(self.hojas, FUENTE_DE_PRUEBA)

    @skipUnless(os.environ.get("DJANGOM_SAT_XLS"), "DJANGOM_SAT_XLS no apunta al catCFDI oficial")
    def test_archivo_versionado_sale_de_la_fuente(self):
        """Con el .xls oficial: correr el generador dos veces da el mismo archivo, igual al versionado."""
        with tempfile.TemporaryDirectory() as carpeta:
            salidas = [Path(carpeta) / "uno.py", Path(carpeta) / "dos.py"]
            for salida in salidas:
                self.generador.main([os.environ["DJANGOM_SAT_XLS"], "--salida", str(salida)])
            self.assertEqual(salidas[0].read_bytes(), salidas[1].read_bytes())
            self.assertEqual(salidas[0].read_bytes(), CATALOGOS.read_bytes())
