"""djangom.declaradas: bases privadas de una clase declarada (hallazgo de coebsa, 2026-11-01).

coebsa hereda `ImportarClientes` e `ImportarProveedores` de `_ImportarContactos`; con 0.7 la base exigía una clave de
acción («__importar_contactos» no sirve) y el CRM no arrancaba. Una clase `_Base` no se registra; sus hijas sí.
"""

from django.test import SimpleTestCase

from djangom.importar import Importacion
from djangom.importar.importacion import DECLARADAS


class _ImportarBasePrivada(Importacion):
    pass


class ImportarHijasDePrivada(_ImportarBasePrivada):
    pass


class _ImportarPrivadaConClave(Importacion):
    accion = "privada_con_clave"


class BasesPrivadas(SimpleTestCase):
    def test_la_base_privada_no_pide_clave(self):
        self.assertIsNone(DECLARADAS.clave_de_clase(_ImportarBasePrivada))

    def test_la_hija_de_una_base_privada_si_se_registra(self):
        self.assertEqual(DECLARADAS.clave_de_clase(ImportarHijasDePrivada), "hijas_de_privada")

    def test_una_privada_con_clave_propia_se_registra(self):
        self.assertEqual(DECLARADAS.clave_de_clase(_ImportarPrivadaConClave), "privada_con_clave")
