"""djangom.ui.peor_caso: los datos de peor caso que un CRM siembra antes de capturar a 320, 390 y 1200 px.

T3-09 de la auditoría de CRM (2026-11-08): pulido visual tras «terminado» (cimejal 1befcaa, 13caf35; fina 83617c2,
2618014, 9fe9a11). La cabecera de ficha pintaba «None» en una clave vacía.
"""

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from djangom.ui import peor_caso


class PeorCasoTest(SimpleTestCase):
    def test_sembrar_arma_los_valores_por_campo(self):
        datos = peor_caso.sembrar({"nombre": "razon_social", "tel": "telefono", "total": "cifra", "nota": "vacio"})
        self.assertEqual(datos["nombre"], peor_caso.RAZON_SOCIAL)
        self.assertIn("ext.", datos["tel"])
        self.assertEqual(len(str(int(datos["total"]))), 9)
        self.assertIsNone(datos["nota"])

    def test_la_cabecera_pinta_todo_y_lo_vacio_como_raya(self):
        html = render_to_string("djangom/ui/_cabecera_registro.html", {"cab": peor_caso.cabecera()})
        self.assertNotIn("None", html)
        self.assertIn(peor_caso.RAZON_SOCIAL, html)
        self.assertIn("987,654,321.99", html)
        self.assertIn(peor_caso.TELEFONO, html)
        self.assertEqual(html.count("<dd>—</dd>"), 2)

    def test_un_cero_no_es_vacio(self):
        from djangom.ui.registro import Cabecera, Clave

        html = render_to_string("djangom/ui/_cabecera_registro.html", {"cab": Cabecera("X", claves=[Clave("N", 0)])})
        self.assertIn("<dd>0</dd>", html)
