"""djangom.exportar con volumen: tope de filas con aviso y libro de solo escritura que se ve igual que el normal.

Banco de carga 2026-10-31 (3 años de datos, 1 vCPU): la tabla se leía entera sin tope, cada celda de openpyxl vivía
en memoria y el texto de cada celda se calculaba dos veces (para la celda y para el ancho).
"""

from datetime import date, datetime
from decimal import Decimal
from itertools import count
from unittest import mock
from zoneinfo import ZoneInfo

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from djangom.exportar import Columna, Metadatos, Tabla, generar_excel, html_pdf
from djangom.exportar import tabla as modulo_tabla
from tests.test_exportar import COLUMNAS, MALICIOSOS, libro


def ajustes(**cambios):
    return override_settings(DJANGOM={**getattr(settings, "DJANGOM", {}), **cambios})


def filas(n: int) -> list[dict]:
    return [
        {
            "nombre": MALICIOSOS[i % len(MALICIOSOS)] if i % 3 == 0 else f"Cliente {i}",
            "pedidos": i,
            "total": Decimal(i) / 3,
            "avance": i / 100,
            "alta": date(2026, 1, 1 + i % 28),
            "ultimo": datetime(2026, 9, 2, 20, i % 60, tzinfo=ZoneInfo("UTC")) if i % 2 else None,
        }
        for i in range(n)
    ]


def foto(contenido: bytes) -> dict:
    """Todo lo que se ve de un libro: valores, estilos, anchos, alturas, congelado, filtro y página."""
    resultado = {}
    for ws in libro(contenido).worksheets:
        celdas = [
            (c.coordinate, c.value, c.number_format, c.font.b, c.font.sz, c.font.color and c.font.color.rgb,
             c.fill.fgColor.rgb, c.border.top and c.border.top.style, c.border.bottom and c.border.bottom.style, c.alignment.horizontal,
             c.alignment.vertical, c.alignment.wrap_text, c.quotePrefix, c.data_type)
            for fila in ws.iter_rows() for c in fila
        ]  # fmt: skip
        resultado[ws.title] = {
            "celdas": celdas,
            "max": (ws.max_row, ws.max_column),
            "anchos": {k: d.width for k, d in ws.column_dimensions.items()},
            "alturas": {k: d.height for k, d in ws.row_dimensions.items() if d.height},
            "congelado": ws.freeze_panes,
            "filtro": ws.auto_filter.ref,
            "titulos": ws.print_title_rows,
            "pagina": (ws.page_setup.orientation, ws.page_setup.paperSize, ws.sheet_properties.pageSetUpPr.fitToPage),
        }
    return resultado


class SoloEscrituraTests(SimpleTestCase):
    def generar(self, umbral: int, **opciones) -> dict:
        t = [
            Tabla("Clientes", [*COLUMNAS, Columna("n", "Notas", envolver=True, alineacion="centro")], filas(40),
                  totales={"nombre": "Total", "pedidos": 780, "total": Decimal("260")}, nota="Una nota.",
                  subtitulo="Septiembre"),
            Tabla("Vacía", COLUMNAS[:2], [], vacio="Nada."),
        ]  # fmt: skip
        with ajustes(EXPORTAR_EXCEL_SOLO_ESCRITURA=umbral):
            return foto(generar_excel(t, metadatos=Metadatos(por="Ana", filtros={"Estado": "Activo"}), **opciones))

    def test_el_libro_de_solo_escritura_se_ve_igual(self):
        """Banco de carga 2026-10-31: con muchas filas el libro va en modo de solo escritura y sale idéntico."""
        with mock.patch("django.utils.timezone.now", return_value=datetime(2026, 10, 31, 12, tzinfo=ZoneInfo("UTC"))):
            self.assertEqual(self.generar(0), self.generar(10_000))
            self.assertEqual(self.generar(0, cabecera=False), self.generar(10_000, cabecera=False))

    def test_el_texto_de_cada_celda_se_calcula_una_vez(self):
        """Banco de carga 2026-10-31: normalizar una vez por celda (antes, una para la celda y otra para el ancho)."""
        llamadas = count()
        original = modulo_tabla.normalizar

        def contando(valor, columna):
            next(llamadas)
            return original(valor, columna)

        t = Tabla("T", COLUMNAS, filas(10))
        with (
            mock.patch("djangom.exportar.excel.normalizar", contando),
            mock.patch.object(modulo_tabla, "normalizar", contando),
        ):
            generar_excel(t)
        self.assertEqual(next(llamadas), 10 * len(COLUMNAS))


class TopeTests(SimpleTestCase):
    def test_tope_con_aviso_en_el_excel_y_el_pdf(self):
        """Banco de carga 2026-10-31: más filas que el tope llevan las primeras y un aviso claro."""
        leidas = []

        def generador():
            for fila in filas(100):
                leidas.append(fila)
                yield fila

        t = Tabla("Clientes", COLUMNAS, generador(), max_filas=5, nota="Una nota.")
        self.assertTrue(t.cortada)
        self.assertEqual((len(t.filas), len(leidas)), (5, 6))  # lee una de más para saber que hay más
        aviso = "Solo van las primeras 5 filas: acota los filtros o el periodo para exportar el resto."
        self.assertEqual(t.aviso_de_corte, aviso)
        contenido = generar_excel(t, metadatos=Metadatos(por="Ana"))
        ws = libro(contenido)["Clientes"]
        self.assertEqual(ws["A4"].value, f"{aviso} Una nota.")
        self.assertEqual(ws.max_row, 5 + 5)
        meta = [[c.value for c in f] for f in libro(contenido)["Metadatos"].iter_rows()]
        self.assertIn(["Aviso", aviso], meta)
        self.assertIn(aviso, html_pdf(t))

    def test_el_tope_se_configura_y_sin_pasarlo_no_hay_aviso(self):
        """Banco de carga 2026-10-31: EXPORTAR_MAX_FILAS manda si la tabla no trae el suyo."""
        with ajustes(EXPORTAR_MAX_FILAS=3):
            self.assertTrue(Tabla("T", COLUMNAS, filas(4)).cortada)
            exacta = Tabla("T", COLUMNAS, filas(3))
        self.assertFalse(exacta.cortada)
        self.assertEqual(exacta.aviso_de_corte, "")
        self.assertNotIn("Solo van", html_pdf(exacta))
