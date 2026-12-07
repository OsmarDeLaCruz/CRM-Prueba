"""djangom.color: contraste WCAG 2 y mezclas para derivar tokens de un color de marca.

Hallazgo de coebsa: cada razón social tiene su color, y el blanco sobre algunos (amarillo, verde claro) no se lee.
"""

from django.test import SimpleTestCase

from djangom import color


class ColorTest(SimpleTestCase):
    def test_contraste_de_referencia(self):
        self.assertAlmostEqual(color.contraste("#000000", "#ffffff"), 21, places=6)
        self.assertAlmostEqual(color.contraste("#ffffff", "#ffffff"), 1, places=6)
        # El gris #767676 es el más claro que llega a 4.5:1 sobre blanco.
        self.assertGreaterEqual(color.contraste("#767676", "#ffffff"), 4.5)
        self.assertLess(color.contraste("#777777", "#ffffff"), 4.5)
        self.assertEqual(color.contraste("#1d4ed8", "#ffffff"), color.contraste("#FFFFFF", "#1D4ED8"))

    def test_normalizar(self):
        self.assertEqual(color.normalizar(" #1D4ED8 "), "#1d4ed8")
        for malo in ("1d4ed8", "#fff", "#12345g", "", None, "red"):
            with self.subTest(malo=malo), self.assertRaises(ValueError):
                color.normalizar(malo)

    def test_mezclar(self):
        self.assertEqual(color.mezclar("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(color.mezclar("#1d4ed8", "#ffffff", 1), "#1d4ed8")
        self.assertEqual(color.mezclar("#1d4ed8", "#ffffff", 0), "#ffffff")

    def test_oscurecer_hasta(self):
        self.assertEqual(color.oscurecer_hasta("#1D4ED8"), "#1d4ed8")  # ya contrasta: no se toca
        for claro in ("#facc15", "#22c55e", "#ffffff", "#7dd3fc"):
            with self.subTest(claro=claro):
                oscuro = color.oscurecer_hasta(claro)
                self.assertGreaterEqual(color.contraste(oscuro, "#ffffff"), 4.5)
                self.assertLess(color.contraste(oscuro, "#ffffff"), 5)  # lo justo: no se va al negro
        fondo = color.mezclar("#facc15", "#ffffff", 0.1)
        self.assertGreaterEqual(color.contraste(color.oscurecer_hasta("#facc15", fondo), fondo), 4.5)
