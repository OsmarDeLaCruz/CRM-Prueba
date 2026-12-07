"""Etapas de la ficha de compras (abasto.fichas): funciones puras del estado."""

from django.test import SimpleTestCase

from abasto.fichas import etapas_de_oc, etapas_de_solicitud


def estados(lista):
    return [(e.nombre, e.estado) for e in lista]


class EtapasOC(SimpleTestCase):
    def test_borrador_y_autorizada(self):
        self.assertEqual(estados(etapas_de_oc("borrador"))[0], ("Borrador", "actual"))
        self.assertEqual(estados(etapas_de_oc("autorizada"))[:2], [("Borrador", "hecho"), ("Autorizada", "actual")])

    def test_recibida_en_parte_y_recibida(self):
        self.assertEqual(estados(etapas_de_oc("recibida_parcial"))[3], ("Recibida en parte", "actual"))
        self.assertTrue(all(e.estado == "hecho" for e in etapas_de_oc("recibida")))

    def test_cancelada_es_perdida(self):
        self.assertEqual(estados(etapas_de_oc("cancelada")), [("Borrador", "hecho"), ("Cancelada", "perdida")])
        self.assertEqual(estados(etapas_de_oc("cancelada", enviada=True))[-2:],
                         [("Enviada", "hecho"), ("Cancelada", "perdida")])


class EtapasSolicitud(SimpleTestCase):
    def test_en_cotizacion_y_ordenada(self):
        self.assertEqual(estados(etapas_de_solicitud("en_cotizacion"))[0], ("En cotización", "actual"))
        self.assertEqual(estados(etapas_de_solicitud("ordenada"))[2], ("Ordenada", "actual"))
        self.assertTrue(all(e.estado == "hecho" for e in etapas_de_solicitud("surtida")))

    def test_rechazada_y_cancelada_son_perdidas(self):
        self.assertEqual(estados(etapas_de_solicitud("rechazada")), [("Pendiente", "hecho"), ("Rechazada", "perdida")])
        self.assertEqual(estados(etapas_de_solicitud("cancelada")), [("Pendiente", "hecho"), ("Cancelada", "perdida")])
