"""Etapas de la ficha (operacion.fichas): funciones puras del estado, sin base de datos."""

from django.test import SimpleTestCase

from operacion.fichas import etapas_de_acta, etapas_de_ot, etapas_de_remision, siguiente_unica, tono_dm


def estados(lista):
    return [(e.nombre, e.estado) for e in lista]


class EtapasOT(SimpleTestCase):
    def test_abierta_y_en_proceso(self):
        self.assertEqual(estados(etapas_de_ot("abierta"))[:2], [("Abierta", "actual"), ("En proceso", "pendiente")])
        self.assertEqual(estados(etapas_de_ot("en_proceso"))[:3],
                         [("Abierta", "hecho"), ("En proceso", "actual"), ("Terminada", "pendiente")])

    def test_esperando_material_es_alerta_en_proceso(self):
        self.assertEqual(estados(etapas_de_ot("esperando_material"))[1], ("Esperando material", "alerta"))

    def test_cerrada_todo_hecho(self):
        self.assertTrue(all(e.estado == "hecho" for e in etapas_de_ot("cerrada")))

    def test_cancelada_es_perdida_despues_de_lo_alcanzado(self):
        self.assertEqual(estados(etapas_de_ot("cancelada")), [("Abierta", "hecho"), ("Cancelada", "perdida")])
        self.assertEqual(estados(etapas_de_ot("cancelada", en_proceso_antes=True)),
                         [("Abierta", "hecho"), ("En proceso", "hecho"), ("Cancelada", "perdida")])


class EtapasActa(SimpleTestCase):
    def test_flujo(self):
        self.assertEqual(estados(etapas_de_acta("borrador"))[0], ("Borrador", "actual"))
        self.assertEqual(estados(etapas_de_acta("validado"))[1], ("Validada", "actual"))
        self.assertTrue(all(e.estado == "hecho" for e in etapas_de_acta("entregado")))


class EtapasRemision(SimpleTestCase):
    def test_venta_abierta_sin_y_con_salida(self):
        self.assertEqual(estados(etapas_de_remision("abierta", "venta", salida=False)),
                         [("Abierta", "hecho"), ("Salida de almacén", "actual"), ("Facturada", "pendiente")])
        self.assertEqual(estados(etapas_de_remision("abierta", "venta", salida=True))[2], ("Facturada", "actual"))

    def test_prestamo_termina_en_devuelta_y_vencida_es_alerta(self):
        self.assertEqual(estados(etapas_de_remision("vencida", "prestamo", salida=True))[2], ("Devuelta", "alerta"))
        self.assertTrue(all(e.estado == "hecho" for e in etapas_de_remision("devuelta", "prestamo", salida=True)))
        self.assertEqual(estados(etapas_de_remision("facturada", "prestamo", salida=True))[2], ("Facturada", "hecho"))

    def test_cancelada_es_perdida(self):
        self.assertEqual(estados(etapas_de_remision("cancelada", "venta", salida=False)),
                         [("Abierta", "hecho"), ("Cancelada", "perdida")])


class Ayudantes(SimpleTestCase):
    def test_tono_activo_es_info(self):
        self.assertEqual((tono_dm("activo"), tono_dm(None), tono_dm("bien")), ("info", "neutro", "bien"))

    def test_siguiente_unica_toma_la_primera_permitida(self):
        self.assertEqual(siguiente_unica({"a": False, "b": True, "c": True}, ("a", "b", "c")), "b")
        self.assertEqual(siguiente_unica({"a": False}, ("a",)), "")

    def test_siguiente_de_la_ot(self):
        from operacion.vistas_ot import siguiente_ot

        base = dict.fromkeys(("iniciar", "reanudar", "terminar", "entregar", "cerrar"), False)
        self.assertEqual(siguiente_ot({**base, "terminar": True, "cerrar": True}, ""), "terminar")
        self.assertEqual(siguiente_ot({**base, "cerrar": True}, "/remisiones/nueva/?ot=1"), "remisionar")
        self.assertEqual(siguiente_ot(base, ""), "")

    def test_siguiente_de_la_remision(self):
        orden = ("salida", "devolver", "facturar")
        self.assertEqual(siguiente_unica({"salida": True, "facturar": True}, orden), "salida")
        self.assertEqual(siguiente_unica({"salida": False, "devolver": True, "facturar": True}, orden), "devolver")

    def test_siguiente_del_acta(self):
        from operacion.fichas import siguiente_acta

        self.assertEqual(siguiente_acta(puede_editar=True, estado="borrador", faltantes=["Firma"]), "guardar")
        self.assertEqual(siguiente_acta(puede_editar=True, estado="validado", faltantes=[]), "entregar")
        self.assertEqual(siguiente_acta(puede_editar=True, estado="entregado", faltantes=[]), "")
        self.assertEqual(siguiente_acta(puede_editar=False, estado="borrador", faltantes=[]), "")
