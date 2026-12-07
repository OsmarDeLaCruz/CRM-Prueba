"""Etapas y acción siguiente de la ficha del conteo (almacen.fichas): funciones puras."""

from django.test import SimpleTestCase

from almacen.fichas import etapas_de_conteo, siguiente_conteo


def estados(lista):
    return [(e.nombre, e.estado) for e in lista]


class EtapasConteo(SimpleTestCase):
    def test_flujo(self):
        self.assertEqual(estados(etapas_de_conteo("abierto")), [("Contando", "actual"), ("Cerrado", "pendiente")])
        self.assertEqual(estados(etapas_de_conteo("aplicado")), [("Contando", "hecho"), ("Cerrado", "hecho")])

    def test_cancelado_es_perdida(self):
        self.assertEqual(estados(etapas_de_conteo("cancelado")), [("Cancelado", "perdida")])

    def test_siguiente(self):
        self.assertEqual(siguiente_conteo(abierto=True, puede_editar=True, contadas=3, partidas=10), "registrar")
        self.assertEqual(siguiente_conteo(abierto=True, puede_editar=True, contadas=10, partidas=10), "cerrar")
        self.assertEqual(siguiente_conteo(abierto=False, puede_editar=True, contadas=1, partidas=10), "")
