"""djangom.importar: reglas del importador de cimejal (T2-16 de la auditoría 2026-11-08).

- La hoja de otro reporte del CRM se rechaza por sus encabezados (cimejal 98079e5 t 5 y 9, 51aadb4).
- La simulación corre lo mismo que aplicar y lo deshace al final: los mismos conteos, sin select_for_update (cimejal 98079e5 t 11, 65019d4).
- Ida y vuelta: lo que exporta `djangom.exportar` se vuelve a importar con los mismos datos.
"""

import tempfile
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.test import TestCase, override_settings

from djangom.exportar import Columna, Metadatos, Tabla, generar_excel
from djangom.importar import ErrorAlAplicar, ErrorDeFila, Importacion, ImportacionInvalida, ImportarCommand
from djangom.importar import columnas as col
from tests.app_prueba.importaciones import ImportarRegistros
from tests.app_prueba.models import Registro
from tests.test_importar import fila, libro

CONTACTOS = Tabla(
    "Contactos por empresa",
    [Columna("clave", "Clave"), Columna("nombre", "Nombre"), Columna("tel", "Teléfono"), Columna("ev", "Eventos 2025")],
)


class ImportarConOtrosReportes(ImportarRegistros):
    titulo = "Directorio de registros"

    def otras_tablas(self):
        return [
            CONTACTOS,
            ("Pagos del mes", ["Folio", "Monto", "Fecha de pago"]),
            ("Directorio de registros (el propio)", ["Clave", "Nombre", "Precio"]),
        ]


class HojaDeOtroReporteTests(TestCase):
    def test_la_hoja_de_otro_reporte_se_rechaza_aunque_traiga_las_obligatorias(self):
        """cimejal 51aadb4: le borraron el título, pero su encabezado es el de una tabla de otro reporte. «Nombre» y
        «Teléfono» ahí son los de un contacto: importarla sobrescribiría los registros. El año no cuenta."""
        datos = libro([["A-1", "Ana", "3312345678", 4]], encabezados=["Clave", "Nombre", "Teléfono", "Eventos 2026"])
        self.assertTrue(ImportarRegistros().validar(datos).valido)

        resultado = ImportarConOtrosReportes().validar(datos)
        self.assertEqual(
            resultado.errores,
            [
                "La hoja «Datos» trae los encabezados de «Contactos por empresa», otro reporte del CRM; se esperaban "
                "los de «Directorio de registros». Sus columnas no son las de esta importación y sobrescribirían datos."
            ],
        )
        self.assertEqual(resultado.filas, [])
        with self.assertRaises(ImportacionInvalida):
            ImportarConOtrosReportes().aplicar(resultado)
        self.assertFalse(Registro.objects.exists())

    def test_sin_columnas_propias_dice_de_que_reporte_es(self):
        """En vez de «No encontré la fila de encabezados», qué hoja es y cuál se esperaba (cimejal 98079e5 t 9)."""
        datos = libro([["F-1", 100, "01/10/2026"]], encabezados=["Folio", "Monto", "Fecha de pago"], antes=[["Pagos"]])
        error = ImportarConOtrosReportes().validar(datos).errores[0]
        self.assertTrue(error.startswith("La hoja «Datos» trae los encabezados de «Pagos del mes»"), error)

        class SinTitulo(ImportarConOtrosReportes):
            titulo = ""

        self.assertIn("se esperaban columnas como «Clave», «Nombre».", SinTitulo().validar(datos).errores[0])

    def test_el_archivo_esperado_y_una_tabla_con_las_mismas_columnas_si_entran(self):
        """Una tabla cuyas columnas son todas también de esta importación no la distingue: no se rechaza."""
        datos = libro([fila("A-1", "Ana", 3, "10.50")], encabezados=["Clave", "Nombre", "Cantidad", "Precio"])
        resultado = ImportarConOtrosReportes().validar(datos)
        self.assertTrue(resultado.valido, resultado.errores)
        self.assertEqual(resultado.conteo["nuevos"], 1)


class SimulacionTests(TestCase):
    def setUp(self):
        Registro.objects.create(clave="A-1", nombre="Uno")
        Registro.objects.create(clave="A-2", nombre="Dos")

    def datos(self):
        return libro([fila("A-1", "Uno"), fila("A-2", "Dos cambiado"), fila("A-3", "Tres"), fila("A-4", "Cuatro", "x")])

    def estado(self):
        return list(Registro.objects.order_by("clave").values_list("clave", "nombre"))

    def test_da_los_conteos_de_la_corrida_real_y_no_deja_nada(self):
        """cimejal 98079e5 t 11: la simulación corre la importación entera y la deshace."""
        imp = ImportarRegistros()
        resultado = imp.validar(self.datos())
        antes = self.estado()
        simulado = imp.simular(resultado, saltar_errores=True)
        self.assertEqual(simulado, {"nuevos": 1, "actualizados": 1, "sin_cambios": 1})
        self.assertEqual(self.estado(), antes)
        self.assertFalse(imp.simulando)
        self.assertEqual(imp.aplicar(resultado, saltar_errores=True), simulado)
        self.assertEqual(self.estado(), [("A-1", "Uno"), ("A-2", "Dos cambiado"), ("A-3", "Tres")])

    def test_una_fila_ve_lo_que_cambio_la_anterior(self):
        """Revisión 2b: la simulación deshacía cada registro existente al terminar su fila, así que la siguiente no veía
        sus cambios. Aquí la fila 1 le cambia la clave X a Z a «Uno» y la fila 2 da de alta X: aplicar pasa y
        simular chocaba con la X que en la corrida real ya no existe."""

        class PorNombre(Importacion):
            modelo = Registro
            llave = "nombre"
            validar_modelo = False  # la vista previa ya no ve la X que libera la fila 1: lo decide la base al guardar
            columnas = [col.Texto("nombre", "Nombre", requerida=True), col.Texto("clave", "Clave", requerida=True)]

        Registro.objects.all().delete()
        Registro.objects.create(clave="X", nombre="Uno")
        datos = libro([["Uno", "Z"], ["Nuevo", "X"]], encabezados=["Nombre", "Clave"])
        imp = PorNombre()
        resultado = imp.validar(datos)
        self.assertTrue(resultado.valido, resultado.filas)
        simulado = imp.simular(resultado)
        self.assertEqual(simulado, {"nuevos": 1, "actualizados": 1, "sin_cambios": 0})
        self.assertEqual(list(Registro.objects.values_list("clave", "nombre")), [("X", "Uno")])
        self.assertEqual(imp.aplicar(resultado), simulado)
        self.assertEqual(sorted(Registro.objects.values_list("clave", "nombre")), [("X", "Nuevo"), ("Z", "Uno")])

    def test_ve_lo_que_cambio_desde_la_vista_previa(self):
        """Entre la previa y la simulación alguien dio de alta A-3: la simulación ya cuenta lo que hará aplicar."""
        imp = ImportarRegistros()
        resultado = imp.validar(self.datos())
        self.assertEqual(resultado.conteo["nuevos"], 1)
        Registro.objects.create(clave="A-3", nombre="De otra pestaña")
        simulado = imp.simular(resultado, saltar_errores=True)
        self.assertEqual(simulado, {"nuevos": 0, "actualizados": 2, "sin_cambios": 1})
        self.assertEqual(imp.aplicar(resultado, saltar_errores=True), simulado)

    def test_lo_que_solo_falla_al_guardar_tambien_falla_en_la_simulacion(self):
        """La vista previa no corre guardar(): la simulación sí, y da el mismo error que la corrida real."""

        class Choca(ImportarRegistros):
            def guardar(self, fila, existente):
                objeto = super().guardar(fila, existente)
                if fila["clave"] == "A-3":
                    Registro.objects.create(clave="A-1", nombre="Duplicado")
                return objeto

        imp = Choca()
        resultado = imp.validar(self.datos())
        with self.assertRaises(ErrorAlAplicar) as simulado:
            imp.simular(resultado, saltar_errores=True)
        self.assertIsInstance(simulado.exception.__cause__, IntegrityError)
        self.assertEqual(self.estado(), [("A-1", "Uno"), ("A-2", "Dos")])
        with self.assertRaises(ErrorAlAplicar) as real:
            imp.aplicar(resultado, saltar_errores=True)
        self.assertEqual(str(simulado.exception), str(real.exception))
        with self.assertRaises(ImportacionInvalida):
            imp.simular(resultado)

    def test_sin_candados_y_el_proyecto_sabe_que_simula(self):
        """cimejal 65019d4: la simulación no pide select_for_update; guardar() ve `simulando` para saltar lo externo."""
        vistos = []

        class Avisa(ImportarRegistros):
            def guardar(self, fila, existente):
                vistos.append((fila["clave"], self.simulando))
                return super().guardar(fila, existente)

        imp = Avisa()
        resultado = imp.validar(self.datos())
        with mock.patch.object(
            Avisa, "buscar_existentes", autospec=True, side_effect=ImportarRegistros.buscar_existentes
        ) as buscar:
            imp.simular(resultado, saltar_errores=True)
            self.assertEqual(buscar.call_args.kwargs, {"bloquear": False})
            imp.aplicar(resultado, saltar_errores=True)
            self.assertEqual(buscar.call_args.kwargs, {"bloquear": True})
        self.assertEqual(vistos, [("A-2", True), ("A-3", True), ("A-2", False), ("A-3", False)])

    def test_un_error_de_fila_al_guardar_se_deshace_igual(self):
        class Falla(ImportarRegistros):
            def guardar(self, fila, existente):
                if fila["clave"] == "A-3":
                    raise ErrorDeFila("el servicio externo no respondió.")
                return super().guardar(fila, existente)

        with self.assertRaises(ErrorAlAplicar):
            Falla().simular(Falla().validar(self.datos()), saltar_errores=True)
        self.assertEqual(self.estado(), [("A-1", "Uno"), ("A-2", "Dos")])

    def test_comando_con_simular(self):
        class Command(ImportarCommand):
            importacion = ImportarRegistros

        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "registros.xlsx"
            ruta.write_bytes(self.datos())
            salida = StringIO()
            call_command(Command(), str(ruta), "--simular", "--saltar-errores", stdout=salida)
            self.assertIn(
                "Simulación: 1 nuevos · 1 actualizados · 1 sin cambios · 1 con error, saltadas", salida.getvalue()
            )
            self.assertIn("no se guardó nada", salida.getvalue())
            self.assertEqual(self.estado(), [("A-1", "Uno"), ("A-2", "Dos")])
            with self.assertRaises(CommandError):
                call_command(Command(), str(ruta), "--simular", stdout=StringIO())


CAMPOS = ("clave", "nombre", "cantidad", "precio", "fecha", "activo", "telefono", "tipo", "notas")


class IdaYVueltaTests(TestCase):
    """T2-16: el Excel que exporta el CRM con djangom.exportar (título, periodo y aviso arriba, totales al pie, hoja de
    metadatos) se vuelve a importar y deja los mismos datos; reimportarlo sobre ellos no cambia nada."""

    def setUp(self):
        Registro.objects.create(
            clave="A-1", nombre="Uno", cantidad=1200, precio=Decimal("99.50"), fecha=date(2024, 1, 1), activo=True,
            telefono="523312345678", tipo=Registro.Tipo.BAJA, notas="nota",
        )  # fmt: skip
        Registro.objects.create(
            clave="b-2", nombre="Dos, S.A. de C.V.", precio=Decimal("-0.05"), fecha=date(1999, 12, 31)
        )
        Registro.objects.create(clave="C-3", nombre="=1+1 no es fórmula", cantidad=0, tipo=Registro.Tipo.NORMAL)

    def datos(self):
        return [tuple(r) for r in Registro.objects.order_by("clave").values_list(*CAMPOS)]

    def exportar(self, **opciones) -> bytes:
        tabla = Tabla(
            "Directorio de registros",
            [
                Columna("clave", "Clave"),
                Columna("nombre", "Nombre"),
                Columna("cantidad", "Cantidad", "entero"),
                Columna("precio", "Precio", "dinero"),
                Columna("fecha", "Fecha", "fecha"),
                Columna("activo", "Activo"),
                Columna("telefono", "Teléfono"),
                Columna("tipo", "Tipo"),
                Columna("notas", "Notas"),
            ],
            [{**r, "tipo": r["tipo"] and Registro.Tipo(r["tipo"]).label} for r in Registro.objects.values(*CAMPOS)],
            subtitulo="Octubre 2026",
            totales={"clave": "Total", "cantidad": 1200, "precio": Decimal("99.45")},
        )
        return generar_excel(tabla, metadatos=Metadatos(por="Prueba"), **opciones)

    def test_exportar_e_importar_deja_los_mismos_datos(self):
        antes = self.datos()
        archivo = self.exportar()
        Registro.objects.all().delete()
        resultado = ImportarRegistros().validar(archivo)
        self.assertTrue(resultado.valido, resultado.lista_de_errores())
        self.assertEqual((resultado.hoja, resultado.fila_encabezado), ("Directorio de registros", 5))
        self.assertEqual(resultado.conteo["omitidas"], 1)  # la fila de totales
        self.assertEqual(resultado.ignorados, [])
        self.assertEqual(ImportarRegistros().aplicar(resultado), {"nuevos": 3, "actualizados": 0, "sin_cambios": 0})
        self.assertEqual(self.datos(), antes)

    def test_reimportar_lo_exportado_no_cambia_nada(self):
        antes = self.datos()
        for cabecera in (True, False):
            with self.subTest(cabecera=cabecera):
                resultado = ImportarRegistros().validar(self.exportar(cabecera=cabecera))
                self.assertEqual(resultado.conteo["sin_cambios"], 3, resultado.lista_de_errores())
                self.assertEqual(ImportarRegistros().aplicar(resultado)["sin_cambios"], 3)
                self.assertEqual(self.datos(), antes)

    @override_settings(DJANGOM={"EXPORTAR_MONEDA": "MXN "})
    def test_con_otra_moneda_tambien(self):
        antes = self.datos()
        archivo = self.exportar()
        Registro.objects.all().delete()
        ImportarRegistros().importar(archivo, aplicar=True)
        self.assertEqual(self.datos(), antes)
