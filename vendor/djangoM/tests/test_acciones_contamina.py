"""`@accion(contamina=...)`, consejo del 2026-11-06: la marca que viene del registro cuenta para todo el sub-alcance
`contaminado` (negar, mover y efectos también, no solo confirmar y topes), también al repetir con una clave de idempotencia, y
buscar el registro no le ahorra la tasa a quien sondea ids."""

import inspect

from django.core.cache import cache
from django.test import override_settings

from djangom import acciones
from djangom.acciones import Efecto, Entrada, FueraDeAlcance, registro
from djangom.acciones.models import Ejecucion
from djangom.portal.models import Solicitud
from tests.portal_base import AJUSTES
from tests.test_portal_acciones import AccionesBase, correr

NOMBRE = "prueba.sobre_solicitud"


def alcance_con(**contaminado):
    return {**AJUSTES, "ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "contaminado": contaminado}}


class SolicitudIn(Entrada):
    id: int


class ContaminaTests(AccionesBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.corridas = 0

        def sobre_solicitud(usuario, solicitud, datos):
            self.corridas += 1
            return {"asunto": solicitud.asunto}

        registro.accion(NOMBRE, permiso="portal.editar", efecto=Efecto.ESCRIBE, entrada=SolicitudIn, modelo=Solicitud,
                        contamina=lambda objeto: objeto.contaminado)(sobre_solicitud)  # fmt: skip
        self.addCleanup(registro._catalogo.pop, NOMBRE, None)
        self.datos = {"id": self.solicitud.pk}

    def test_el_sub_alcance_entero_aplica_si_lo_marca_el_registro(self):
        for reglas in ({"negar": [NOMBRE]}, {"mover": ["otra.*"]}, {"efectos": ["lee"]}):
            with self.subTest(reglas=reglas), override_settings(DJANGOM=alcance_con(**reglas)):
                with self.assertRaisesMessage(FueraDeAlcance, "contexto contaminado"):
                    correr(NOMBRE, self.ana, self.datos)
        self.assertEqual(self.corridas, 0)

    def test_un_registro_limpio_no_lo_activa(self):
        Solicitud.objects.filter(pk=self.solicitud.pk).update(contaminado=False)
        with override_settings(DJANGOM=alcance_con(negar=[NOMBRE])):
            correr(NOMBRE, self.ana, self.datos)
        self.assertEqual(self.corridas, 1)

    def test_la_pantalla_de_una_persona_no_pasa_por_ahi(self):
        with override_settings(DJANGOM=alcance_con(negar=[NOMBRE])):
            correr(NOMBRE, self.ana, self.datos, via="web")
        self.assertEqual(self.corridas, 1)

    def test_repetir_con_la_clave_no_entrega_lo_que_el_sub_alcance_niega(self):
        acciones.ejecutar(NOMBRE, self.ana, self.datos, clave_idempotencia="k1")
        with override_settings(DJANGOM=alcance_con(negar=[NOMBRE])), self.assertRaises(FueraDeAlcance):
            acciones.ejecutar(NOMBRE, self.ana, self.datos, clave_idempotencia="k1", via="mcp")

    def test_repetir_sobre_un_registro_borrado_cuenta_como_de_terceros(self):
        """Consejo del 2026-11-06: sin registro no se puede saber qué traía, y lo guardado no sale a quien el sub-alcance niega."""
        acciones.ejecutar(NOMBRE, self.ana, self.datos, clave_idempotencia="k3", via="web")
        Solicitud.objects.filter(pk=self.solicitud.pk).delete()
        with override_settings(DJANGOM=alcance_con(negar=[NOMBRE])), self.assertRaises(FueraDeAlcance):
            acciones.ejecutar(NOMBRE, self.ana, self.datos, clave_idempotencia="k3", via="mcp")

    def test_repetir_conserva_la_marca_en_la_ejecucion_que_lee_el_agente(self):
        """La marca de contexto no sale de `ejecutar`, ni en la primera corrida: `agente.herramientas` lee `Ejecucion.contaminado`
        de `hecho.ejecucion`, y la repetición devuelve esa misma fila."""
        primera = acciones.ejecutar(NOMBRE, self.ana, self.datos, clave_idempotencia="k2", via="mcp")
        segunda = acciones.ejecutar(NOMBRE, self.ana, self.datos, clave_idempotencia="k2", via="mcp")
        self.assertTrue(segunda.repetida)
        self.assertEqual(segunda.ejecucion, primera.ejecucion)
        self.assertTrue(Ejecucion.objects.get(pk=segunda.ejecucion).contaminado)
        self.assertEqual(self.corridas, 1)

    def test_sondear_ids_gasta_la_tasa(self):
        topes = {"ver": ["*"], "mover": ["*"], "topes": {NOMBRE: {"por_minuto": 1}}}
        with override_settings(DJANGOM={**AJUSTES, "ACCIONES_AGENTES": topes}):
            with self.assertRaises(acciones.NoEncontrado):
                correr(NOMBRE, self.ana, {"id": 999999})
            with self.assertRaises(acciones.LimiteDeTasa):
                correr(NOMBRE, self.ana, {"id": 999998})

    def test_la_firma_no_rompe_llamadas_posicionales(self):
        parametros = inspect.signature(registro.accion).parameters
        self.assertEqual(parametros["contamina"].kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertEqual([p.name for p in parametros.values() if p.kind != inspect.Parameter.KEYWORD_ONLY], ["nombre"])
