"""djangom.automatizaciones, fase F: flujos en Python con `@flujo` (docs/automatizaciones.md).

Sin proyecto de origen (incubación). Lo que cuidan las pruebas sale del diseño: un flujo es una Regla más (inactiva al
sincronizarse, con su disparador, historial y cuenta), cada `ctx.accion` corre como la cuenta por la vía
«automatizacion» con clave por orden, así que reintentar no repite lo hecho; un error del código deja la ejecución
fallida con un extracto del traceback sin locales.
"""

import io
from datetime import timedelta
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from djangom import acciones
from djangom.acciones.models import Ejecucion
from djangom.automatizaciones import flujo, flujos, motor
from djangom.automatizaciones.models import EjecucionDeRegla, Estado, Regla
from tests.app_prueba import flujos as flujos_prueba
from tests.app_prueba.models import Ficha
from tests.test_automatizaciones import Motor


class Flujos(Motor):
    def setUp(self):
        flujos_prueba.FALLAR["despues_de_crear"] = False
        self.addCleanup(flujos_prueba.FALLAR.update, despues_de_crear=False)

    def cuenta(self, rol="robot"):
        return acciones.crear_cuenta_de_servicio("flujo", rol)

    def regla_activa(self, rol="robot"):
        self.cuenta(rol)
        flujos.sincronizar()
        regla = Regla.objects.get(flujo="pruebas.seguimiento")
        acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        return regla

    def disparar(self, titulo="Ficha flujo"):
        self.crear(titulo)
        motor.procesar_eventos()


class RegistroTests(Flujos):
    def test_registro_y_sincronizacion(self):
        self.assertEqual({f.nombre for f in flujos.todos()} >= {"pruebas.seguimiento", "pruebas.resumen_semanal"}, True)
        resumen = flujos.sincronizar()
        self.assertEqual(sorted(resumen["creadas"]), ["pruebas.resumen_semanal", "pruebas.seguimiento"])
        self.assertEqual(sorted(resumen["sin_cuenta"]), ["pruebas.resumen_semanal", "pruebas.seguimiento"])
        regla = Regla.objects.get(flujo="pruebas.seguimiento")
        self.assertEqual((regla.activa, regla.pasos, regla.cuenta, regla.disparador_tipo),
                         (False, [], None, "evento"))  # fmt: skip
        self.assertEqual(regla.disparador_config["evento"], "fichas.creada")
        self.assertEqual(Regla.objects.get(flujo="pruebas.resumen_semanal").disparador_config, {"cron": "0 8 * * 1"})
        # Sin cuenta de servicio no se activa.
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Sin cuenta de servicio"):
            acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        cuenta = self.cuenta()
        resumen = flujos.sincronizar()
        self.assertIn("pruebas.seguimiento", resumen["actualizadas"])
        regla.refresh_from_db()
        self.assertEqual((regla.cuenta, regla.version, regla.activa), (cuenta, 2, False))
        self.assertEqual(flujos.sincronizar()["actualizadas"], [])  # sin cambios no sube la versión
        acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        # Disparador, condiciones y cuenta salen del código: editarlos por acción es regla de negocio.
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "se cambian en el código"):
            acciones.ejecutar("automatizaciones.editar", self.jefa,
                              {"id": regla.pk, "disparador": {"evento": "fichas.*"}})  # fmt: skip
        acciones.ejecutar("automatizaciones.editar", self.jefa, {"id": regla.pk, "nombre": "Seguimiento"})

    def test_una_persona_no_es_cuenta(self):
        self.usuario(flujos_prueba.CUENTA, "robot")
        flujos.sincronizar()
        self.assertIsNone(Regla.objects.get(flujo="pruebas.seguimiento").cuenta)

    def test_flujo_que_ya_no_esta_se_pausa(self):
        self.cuenta()
        self.addCleanup(flujos.quitar, "pruebas.temporal")
        flujos.registrar(
            "pruebas.temporal", lambda ctx: None, disparador={"evento": "x.y"}, cuenta=flujos_prueba.CUENTA
        )
        flujos.sincronizar()
        regla = Regla.objects.get(flujo="pruebas.temporal")
        acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        flujos.quitar("pruebas.temporal")
        self.assertIn("pruebas.temporal", flujos.sincronizar()["pausadas"])
        regla.refresh_from_db()
        self.assertFalse(regla.activa)

    def test_nombre_duplicado_e_invalidos(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "dos veces"):
            flujo("pruebas.seguimiento", disparador={"evento": "x.y"}, cuenta="servicio-x")(lambda ctx: None)
        with self.assertRaisesMessage(ImproperlyConfigured, "inválido"):
            flujo("Pruebas Malo", disparador={"evento": "x.y"}, cuenta="servicio-x")(lambda ctx: None)
        with self.assertRaisesMessage(ImproperlyConfigured, "disparador o condiciones"):
            flujo("pruebas.malo", disparador={"tipo": "programado", "cron": "nunca"}, cuenta="servicio-x")(print)
        self.assertIsNone(flujos.obtener("pruebas.malo"))

    def test_comando_y_post_migrate(self):
        salida = io.StringIO()
        call_command("automatizaciones", "sincronizar_flujos", stdout=salida)
        self.assertIn("creadas: pruebas.resumen_semanal, pruebas.seguimiento", salida.getvalue())
        Regla.objects.filter(flujo__startswith="pruebas.").delete()
        flujos.al_migrar()  # la suite lo apaga con AUTOMATIZACIONES_FLUJOS_AL_MIGRAR
        self.assertFalse(Regla.objects.exclude(flujo="").exists())
        with override_settings(DJANGOM={}):
            flujos.al_migrar()
        self.assertEqual(Regla.objects.exclude(flujo="").count(), 2)


class EjecucionTests(Flujos):
    def test_flujo_inactivo_no_corre(self):
        self.cuenta()
        flujos.sincronizar()
        self.disparar()
        self.assertFalse(EjecucionDeRegla.objects.exists())

    def test_disparo_acciones_y_via(self):
        regla = self.regla_activa()
        self.crear("Sin la palabra")  # el filtro del disparador la deja fuera
        self.disparar()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual((ejecucion.estado, ejecucion.error), (Estado.HECHA, ""))
        pasos = list(ejecucion.pasos_ejecutados.all())
        self.assertEqual([(p.orden, p.tipo) for p in pasos], [(0, "log"), (1, "accion"), (2, "accion")])
        self.assertEqual(pasos[0].entrada, {"texto": "Viene de Ficha flujo"})
        token = motor.token_de(ejecucion)
        for paso in pasos[1:]:
            bitacora = paso.accion_ejecucion
            self.assertEqual(
                (bitacora.via, bitacora.usuario, bitacora.token_id), ("automatizacion", regla.cuenta, token)
            )
            self.assertEqual(bitacora.clave_idempotencia, f"{token}:f{paso.orden}")
        creada = pasos[1].salida["id"]
        self.assertEqual(Ficha.objects.get(pk=creada).titulo, f"Listo {creada}")
        # La ficha que creó el flujo también dice «flujo», pero es suya: no lo vuelve a disparar.
        motor.procesar_eventos()
        self.assertEqual(EjecucionDeRegla.objects.count(), 1)

    def test_variables_de_solo_lectura(self):
        ejecucion = EjecucionDeRegla(variables={"evento": {"salida": {"tags": ["a"]}}, "pasos": []})
        ctx = flujos.Contexto(ejecucion, None, "t")
        with self.assertRaises(TypeError):
            ctx.variables["evento"]["salida"]["x"] = 1
        self.assertEqual(ctx.variables["evento"]["salida"]["tags"], ("a",))
        self.assertNotIn("pasos", ctx.variables)

    def test_error_del_codigo_y_reintento_sin_repetir(self):
        regla = self.regla_activa()
        flujos_prueba.FALLAR["despues_de_crear"] = True
        self.disparar()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertTrue(ejecucion.error.startswith("RuntimeError: se cayó a la mitad"), ejecucion.error)
        self.assertIn("app_prueba/flujos.py:", ejecucion.error)
        self.assertNotIn("/Users", ejecucion.error)
        self.assertIn("en seguimiento", ejecucion.error)
        self.assertNotIn("no-debe-salir", ejecucion.error)
        self.assertEqual(Ficha.objects.filter(titulo="Seguimiento de Ficha flujo").count(), 1)
        flujos_prueba.FALLAR["despues_de_crear"] = False
        with self.captureOnCommitCallbacks(execute=True):
            acciones.ejecutar("automatizaciones.reintentar", self.operador, {"id": ejecucion.pk})
        ejecucion.refresh_from_db()
        self.assertEqual((ejecucion.estado, ejecucion.intentos, ejecucion.error), (Estado.HECHA, 2, ""))
        # La ficha no se creó dos veces y el historial no duplica lo que ya estaba hecho.
        self.assertEqual(Ficha.objects.filter(responsable=regla.cuenta).count(), 1)
        self.assertEqual(list(ejecucion.pasos_ejecutados.values_list("orden", "tipo")),
                         [(0, "log"), (1, "accion"), (2, "accion")])  # fmt: skip

    def test_cuenta_sin_permiso_queda_negada(self):
        regla = self.regla_activa(rol="miron")
        self.disparar()
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertTrue(ejecucion.error.startswith("Paso 2 (fichas.crear) negada"), ejecucion.error)
        paso = ejecucion.pasos_ejecutados.get(tipo="accion")
        self.assertEqual(paso.salida["resultado"], "negada")
        self.assertEqual((paso.accion_ejecucion.resultado, paso.accion_ejecucion.via), ("negada", "automatizacion"))

    def test_esperar_y_retomar_sin_repetir(self):
        self.cuenta()
        self.addCleanup(flujos.quitar, "pruebas.espera")
        linea = self.linea.pk

        def espera(ctx):
            ctx.accion("fichas.crear", {"titulo": "Antes de esperar", "linea_id": linea})
            ctx.esperar(timedelta(days=2))
            ctx.accion("fichas.crear", {"titulo": "Después de esperar", "linea_id": linea})

        flujos.registrar("pruebas.espera", espera, disparador={"evento": "fichas.creada"}, cuenta=flujos_prueba.CUENTA)
        flujos.sincronizar()
        regla = Regla.objects.get(flujo="pruebas.espera")
        acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        self.disparar("Otra")
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.estado, Estado.ESPERANDO)
        self.assertFalse(Ficha.objects.filter(titulo="Después de esperar").exists())
        motor.procesar_eventos()  # todavía no vence
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.ESPERANDO)
        with mock.patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=3)):
            motor.procesar_eventos()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        self.assertEqual(Ficha.objects.filter(titulo="Antes de esperar").count(), 1)
        self.assertEqual(Ficha.objects.filter(titulo="Después de esperar").count(), 1)

    def test_except_exception_del_flujo_no_se_traga_la_espera(self):
        """Revisión de la integración C+D+F (2026-10-31): Suspender heredaba de Exception."""
        self.cuenta()
        self.addCleanup(flujos.quitar, "pruebas.espera_envuelta")
        linea = self.linea.pk

        def espera_envuelta(ctx):
            try:
                ctx.esperar(timedelta(days=2))
            except Exception:
                pass
            ctx.accion("fichas.crear", {"titulo": "No antes de la espera", "linea_id": linea})

        flujos.registrar("pruebas.espera_envuelta", espera_envuelta, disparador={"evento": "fichas.creada"},
                         cuenta=flujos_prueba.CUENTA)  # fmt: skip
        flujos.sincronizar()
        regla = Regla.objects.get(flujo="pruebas.espera_envuelta")
        acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        self.disparar("Otra")
        self.assertEqual(EjecucionDeRegla.objects.get(regla=regla).estado, Estado.ESPERANDO)
        self.assertFalse(Ficha.objects.filter(titulo="No antes de la espera").exists())

    def test_contaminada_marca_las_acciones_del_flujo(self):
        """Consejo 2026-10-31: un flujo disparado por texto de terceros (webhook, IA) deja sus acciones contaminadas,
        igual que los pasos JSON, porque motor.correr contamina el contexto antes de entrar al flujo."""
        self.cuenta()
        self.addCleanup(flujos.quitar, "pruebas.contaminado")
        linea = self.linea.pk

        def contaminado(ctx):
            ctx.accion("fichas.crear", {"titulo": "De un webhook", "linea_id": linea})

        flujos.registrar("pruebas.contaminado", contaminado, disparador={"evento": "nada.*"},
                         cuenta=flujos_prueba.CUENTA)  # fmt: skip
        flujos.sincronizar()
        regla = Regla.objects.get(flujo="pruebas.contaminado")
        acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        regla.refresh_from_db()
        ejecucion = motor.correr(motor.crear_disparo_de(regla, "prueba", {}, contaminada=True))
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        bitacora = Ejecucion.objects.get(token_id__startswith=f"automatizacion:{regla.pk}:", accion="fichas.crear")
        self.assertTrue(bitacora.contaminado)

    def test_datos_de_variables_se_descongelan(self):
        """Consejo 2026-10-31: un subobjeto de ctx.variables llegaba como mappingproxy a la acción y a la bitácora."""
        congelado = flujos._solo_lectura({"a": {"b": [1, {"c": 2}]}})
        self.assertEqual(flujos._descongelar(congelado), {"a": {"b": [1, {"c": 2}]}})
        self.assertIs(type(flujos._descongelar(congelado)["a"]), dict)

    def test_esperar_valida(self):
        self.cuenta()
        self.addCleanup(flujos.quitar, "pruebas.espera_mala")

        def espera_mala(ctx):
            ctx.esperar(timedelta(days=1), hasta=timezone.now())

        flujos.registrar("pruebas.espera_mala", espera_mala, disparador={"evento": "fichas.creada"},
                         cuenta=flujos_prueba.CUENTA)  # fmt: skip
        flujos.sincronizar()
        regla = Regla.objects.get(flujo="pruebas.espera_mala")
        acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        self.disparar("Otra")
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("uno de los dos", ejecucion.error)

    def test_tope_de_pasos(self):
        self.cuenta()
        self.addCleanup(flujos.quitar, "pruebas.sin_fin")

        def sin_fin(ctx):
            while True:
                ctx.log("otra vez")

        flujos.registrar(
            "pruebas.sin_fin", sin_fin, disparador={"evento": "fichas.creada"}, cuenta=flujos_prueba.CUENTA
        )
        flujos.sincronizar()
        regla = Regla.objects.get(flujo="pruebas.sin_fin")
        acciones.ejecutar("automatizaciones.activar", self.jefa, {"id": regla.pk})
        with override_settings(
            DJANGOM={"AUTOMATIZACIONES_FLUJO_PASOS_MAX": 5, "AUTOMATIZACIONES_FLUJOS_AL_MIGRAR": False}
        ):
            self.disparar("Otra")
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual((ejecucion.estado, ejecucion.pasos_ejecutados.count()), (Estado.FALLIDA, 5))
        self.assertIn("tope de 5 pasos", ejecucion.error)
