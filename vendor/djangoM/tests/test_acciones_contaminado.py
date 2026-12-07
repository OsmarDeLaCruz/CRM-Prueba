"""djangom.acciones, revisión de seguridad 2026-10-31: el alcance del agente usa la marca de contexto contaminado.

Hallazgo: docs/plataforma.md prometía que el alcance podía usar la marca (responder en la misma conversación, pedir
confirmación para exportar o mover dinero) y `alcance` no la leía. Ahora la llave `contaminado` es un sub-alcance que
se aplica además cuando hay texto de terceros en la conversación.
"""

from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from djangom import contexto
from djangom.acciones import alcance
from djangom.acciones.registro import Efecto

GLOBAL = {
    "ver": ["*"],
    "mover": ["*"],
    "topes": {"pagos.*": {"operaciones_dia": 30}},
    "contaminado": {
        "ver": ["bandeja.*", "contactos.*"],
        "mover": ["bandeja.*", "pagos.*"],
        "efectos": ["lee", "escribe", "dinero"],
        "negar": ["bandeja.borrar"],
        "confirmar": ["pagos.*"],
        "topes": {"pagos.*": {"operaciones_dia": 3}},
    },
    "por_via": {"automatizacion": {"contaminado": {"mover": ["actividades.*"]}}},
}


def _accion(nombre, efecto=Efecto.ESCRIBE):
    return SimpleNamespace(nombre=nombre, efecto=efecto, lee=efecto == Efecto.LEE, solo_personas="")


def _motivo(nombre, efecto=Efecto.ESCRIBE, via="mcp", contaminado=True, propio=None):
    with contexto.usar(via=via, alcance=propio):
        if contaminado:
            contexto.contaminar()
        return alcance.motivo_de_negacion(_accion(nombre, efecto), contexto.actual())


@override_settings(DJANGOM={"ACCIONES_AGENTES": GLOBAL})
class ContaminadoTests(SimpleTestCase):
    def test_sin_marca_rige_solo_el_alcance(self):
        for nombre, efecto in (("exportar.ventas", Efecto.LEE), ("bandeja.borrar", Efecto.DESTRUCTIVA)):
            with self.subTest(nombre):
                self.assertEqual(_motivo(nombre, efecto, contaminado=False), "")

    def test_con_marca_intersecta_ver_mover_y_efectos(self):
        self.assertEqual(_motivo("bandeja.responder"), "")
        self.assertEqual(_motivo("contactos.listado", Efecto.LEE), "")
        self.assertIn("contexto contaminado", _motivo("exportar.ventas", Efecto.LEE))
        self.assertIn("contexto contaminado", _motivo("ventas.crear"))
        self.assertIn("'configuracion'", _motivo("bandeja.ajustes", Efecto.CONFIGURACION))

    def test_con_marca_suma_negar_confirmar_y_topes(self):
        self.assertIn("negada", _motivo("bandeja.borrar", Efecto.DESTRUCTIVA))
        pago = _accion("pagos.registrar", Efecto.DINERO)
        with contexto.usar(via="mcp"):
            self.assertFalse(alcance.exige_confirmacion(pago, contexto.actual()))
            self.assertEqual(len(alcance.topes_de(pago, contexto.actual())), 1)
            contexto.contaminar()
            self.assertTrue(alcance.exige_confirmacion(pago, contexto.actual()))
            topes = alcance.topes_de(pago, contexto.actual())
        self.assertEqual(sorted(t["operaciones_dia"] for _, _, t in topes), [3, 30])

    def test_por_via_reemplaza_el_sub_alcance(self):
        self.assertEqual(_motivo("actividades.crear", via="automatizacion"), "")
        self.assertIn("contexto contaminado", _motivo("bandeja.responder", via="automatizacion"))

    def test_alcance_propio_con_su_sub_alcance(self):
        propio = {"ver": ["*"], "mover": ["*"], "contaminado": {"mover": ["bandeja.responder"]}}
        self.assertEqual(_motivo("bandeja.responder", propio=propio), "")
        self.assertIn("este token", _motivo("bandeja.archivar", propio=propio))
        self.assertEqual(_motivo("bandeja.archivar", propio=propio, contaminado=False), "")

    def test_la_pantalla_de_una_persona_no_pasa(self):
        self.assertEqual(_motivo("exportar.ventas", Efecto.LEE, via="web"), "")

    def test_valida_la_llave(self):
        malos = [
            {"contaminado": []},
            {"contaminado": {"ver": "*"}},
            {"contaminado": {"por_via": {}}},
            {"contaminado": {"contaminado": {}}},
            {"contaminado": {"efectos": ["volar"]}},
            {"contaminado": {"topes": {"pagos.*": {"por_minuto": 0}}}},
            {"por_via": {"mcp": {"contaminado": {"sobra": 1}}}},
        ]
        for malo in malos:
            with self.subTest(malo), override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], **malo}}):
                with self.assertRaises(ImproperlyConfigured):
                    alcance.configuracion()
        with self.assertRaises(ImproperlyConfigured), contexto.usar(via="mcp", alcance={"contaminado": {"ver": 1}}):
            pass
