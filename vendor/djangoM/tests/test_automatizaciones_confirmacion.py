"""djangom.automatizaciones: reintentar con una confirmación ya aprobada solo la usa si ampara este paso. Una caducada o de
otros datos dejaba la ejecución atascada para siempre en ConfirmacionInvalida. El mismo camino en reglas y en flujos."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone

from djangom.acciones import confirmaciones
from djangom.acciones.models import Confirmacion, EstadoConfirmacion
from djangom.automatizaciones import flujos, motor
from djangom.automatizaciones import servicios as servicios_regla
from djangom.automatizaciones.models import Estado, Regla
from tests.app_prueba import flujos as flujos_prueba
from tests.app_prueba.models import Ficha
from tests.test_automatizaciones import Motor

CONFIRMA = {"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "confirmar": ["fichas.crear"]}}
TITULO = "Con permiso"
FLUJO = "pruebas.con_confirmacion"


class Casos:
    """Lo mismo por los dos caminos: `disparo()` da la ejecución de una regla de pasos o de un flujo."""

    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser("raiz", password="x")

    def pendiente_de_aprobar(self):
        ejecucion = motor.correr(self.disparo())
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("necesita que una persona", ejecucion.error)
        return ejecucion, Confirmacion.objects.filter(accion="fichas.crear").latest("pk")

    def reintentar(self, ejecucion):
        with self.captureOnCommitCallbacks(execute=True):
            servicios_regla.reintentar(ejecucion)
        ejecucion.refresh_from_db()
        return ejecucion

    def assertPideOtra(self, ejecucion, inservible):
        """Termina pidiendo una confirmación nueva y, aprobada esa, se aplica."""
        ejecucion = self.reintentar(ejecucion)
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("necesita que una persona", ejecucion.error)
        self.assertFalse(Ficha.objects.filter(titulo=TITULO).exists())
        nueva = Confirmacion.objects.filter(accion="fichas.crear").latest("pk")
        self.assertNotEqual(nueva.pk, inservible.pk)
        self.assertEqual(nueva.estado, EstadoConfirmacion.PENDIENTE)
        confirmaciones.aprobar(self.admin, nueva.pk)
        ejecucion = self.reintentar(ejecucion)
        self.assertEqual(ejecucion.estado, Estado.HECHA, ejecucion.error)
        self.assertEqual(Ficha.objects.filter(titulo=TITULO).count(), 1)
        self.assertEqual(Confirmacion.objects.get(pk=nueva.pk).estado, EstadoConfirmacion.USADA)
        self.assertEqual(Confirmacion.objects.get(pk=inservible.pk).estado, EstadoConfirmacion.APROBADA)

    def test_la_vigente_con_los_mismos_datos_se_usa(self):
        ejecucion, confirmacion = self.pendiente_de_aprobar()
        confirmaciones.aprobar(self.admin, confirmacion.pk)
        self.assertEqual(self.reintentar(ejecucion).estado, Estado.HECHA)
        self.assertEqual(Confirmacion.objects.get(pk=confirmacion.pk).estado, EstadoConfirmacion.USADA)

    def test_una_caducada_no_atasca(self):
        ejecucion, confirmacion = self.pendiente_de_aprobar()
        confirmaciones.aprobar(self.admin, confirmacion.pk)
        Confirmacion.objects.filter(pk=confirmacion.pk).update(caduca_en=timezone.now() - timedelta(minutes=1))
        self.assertPideOtra(ejecucion, confirmacion)

    def test_una_de_otros_datos_no_atasca(self):
        ejecucion, confirmacion = self.pendiente_de_aprobar()
        confirmaciones.aprobar(self.admin, confirmacion.pk)
        Confirmacion.objects.filter(pk=confirmacion.pk).update(datos={"titulo": "Otra cosa"})
        self.assertPideOtra(ejecucion, confirmacion)

    def test_una_de_otros_secretos_no_atasca(self):
        ejecucion, confirmacion = self.pendiente_de_aprobar()
        confirmaciones.aprobar(self.admin, confirmacion.pk)
        Confirmacion.objects.filter(pk=confirmacion.pk).update(huella_secretos="otra")
        self.assertPideOtra(ejecucion, confirmacion)

    def test_una_inservible_mas_nueva_no_tapa_a_la_buena(self):
        ejecucion, buena = self.pendiente_de_aprobar()
        confirmaciones.aprobar(self.admin, buena.pk)
        copia = Confirmacion.objects.get(pk=buena.pk)
        copia.pk = None
        copia.datos = {"titulo": "Otra cosa"}
        copia.save()
        self.assertEqual(self.reintentar(ejecucion).estado, Estado.HECHA)
        self.assertEqual(Confirmacion.objects.get(pk=buena.pk).estado, EstadoConfirmacion.USADA)


@override_settings(DJANGOM=CONFIRMA)
class ReglaTests(Casos, Motor):
    def disparo(self):
        return motor.crear_disparo_de(self.regla(pasos=[self.paso_crear(TITULO)]), "c1", {})


@override_settings(DJANGOM=CONFIRMA)
class FlujoTests(Casos, Motor):
    def setUp(self):
        super().setUp()
        linea = self.linea.pk

        def con_confirmacion(ctx):
            ctx.accion("fichas.crear", {"titulo": TITULO, "linea_id": linea})

        self.addCleanup(flujos.quitar, FLUJO)
        flujos.registrar(FLUJO, con_confirmacion, disparador={"evento": "x.y"}, cuenta=flujos_prueba.CUENTA)

    def disparo(self):
        from djangom import acciones

        acciones.crear_cuenta_de_servicio("flujo", "robot")
        flujos.sincronizar()
        Regla.objects.filter(flujo=FLUJO).update(activa=True)
        return motor.crear_disparo_de(Regla.objects.get(flujo=FLUJO), "c1", {})
