"""Etapas de la ficha del costo de venta (finanzas.fichas): funciones puras."""

from django.test import SimpleTestCase

from finanzas.fichas import etapas_de_costo, siguiente_costo


def estados(lista):
    return [(e.nombre, e.estado) for e in lista]


class EtapasCosto(SimpleTestCase):
    def test_pendiente_y_confirmado(self):
        self.assertEqual(estados(etapas_de_costo("pendiente", cobrada=False))[0], ("Pendiente", "actual"))
        self.assertEqual(estados(etapas_de_costo("confirmado", cobrada=False))[2:],
                         [("Confirmado", "actual"), ("Cobrado", "pendiente")])  # fmt: skip
        self.assertTrue(all(e.estado == "hecho" for e in etapas_de_costo("confirmado", cobrada=True)))

    def test_cobrada_antes_de_confirmar(self):
        lista = estados(etapas_de_costo("en_revision", cobrada=True))
        self.assertEqual((lista[1], lista[3]), (("En revisión", "actual"), ("Cobrado", "hecho")))

    def test_cancelada_es_perdida(self):
        self.assertEqual(estados(etapas_de_costo("pendiente", cobrada=False, cancelada=True)),
                         [("Pendiente", "hecho"), ("Cancelada", "perdida")])

    def test_siguiente(self):
        self.assertEqual(siguiente_costo(puede_confirmar=True, puede_cobrar=True), "confirmar")
        self.assertEqual(siguiente_costo(puede_confirmar=False, puede_cobrar=True), "cobrar")
        self.assertEqual(siguiente_costo(puede_confirmar=False, puede_cobrar=False), "")
