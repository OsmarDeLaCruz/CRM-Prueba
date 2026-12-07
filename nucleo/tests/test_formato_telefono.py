from django.test import SimpleTestCase

from nucleo.templatetags.nucleo_formato import telefono_legible


class TelefonoLegible(SimpleTestCase):
    def test_formatos(self):
        self.assertEqual(telefono_legible("523312345678"), "+52 33 1234 5678")
        self.assertEqual(telefono_legible("3312345678"), "33 1234 5678")
        self.assertEqual(telefono_legible("+52 33 1234 5678"), "+52 33 1234 5678")
        self.assertEqual(telefono_legible("ext 12"), "ext 12")
        self.assertEqual(telefono_legible(""), "")
