"""djangom.automatizaciones, fase E, 2026-10-31 (docs/automatizaciones.md): las pantallas.

Sin proyecto de origen (incubación). Lo que cuidan las pruebas sale del brief de la fase: una persona arma una regla
sin escribir JSON y queda igual que si la creara la acción; cada error de la acción vuelve al campo de la pantalla que
lo causó; ninguna vista escribe por fuera del ejecutor; quien no tiene el permiso recibe 403 y lo ajeno es 404; las
entradas y salidas de una ejecución solo las ve quien administra.
"""

from datetime import timedelta
from pathlib import Path

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, permisos
from djangom.acciones import paridad
from djangom.acciones.models import Ejecucion
from djangom.automatizaciones import formulario, legible, motor, servicios, vistas, vistas_operacion, vistas_reglas
from djangom.automatizaciones.models import Aprobacion, Aviso, ConsumoIA, EjecucionDeRegla, Estado, Regla
from tests.app_prueba.models import Ficha
from tests.test_automatizaciones import Motor

URLS = override_settings(ROOT_URLCONF="tests.automatizaciones_urls")


def url(nombre, *args):
    return reverse(f"djangom_automatizaciones:{nombre}", args=args)


def post_regla(robot, linea, **cambios):
    """El POST que manda el formulario para una regla de evento con filtro, condición y tres pasos."""
    datos = {
        "_op": "guardar", "nombre": "Seguimiento", "cuenta": str(robot.pk), "activa": "1",
        "disparador-tipo": "evento", "disparador-evento": "fichas.creada",
        "filtro_evento-modo": "todas", "filtro_evento-fila": ["f1"], "filtro_evento-f1-campo": "evento.salida.texto",
        "filtro_evento-f1-op": "=", "filtro_evento-f1-valor": "Importante",
        "condiciones-modo": "alguna", "condiciones-fila": ["c1", "c2"], "condiciones-c1-campo": "evento.object_id",
        "condiciones-c1-op": "existe", "condiciones-c1-valor": "sí", "condiciones-c2-campo": "",
        "condiciones-c2-op": "=", "condiciones-c2-valor": "",
        "paso": ["a1", "n1", "e1"],
        "paso-a1-tipo": "accion", "paso-a1-accion": "fichas.crear",
        "paso-a1-d-titulo": "Llamar por {{evento.salida.texto}}", "paso-a1-d-linea_id": str(linea.pk),
        "paso-n1-tipo": "notificar", "paso-n1-titulo": "Nueva ficha", "paso-n1-texto": "{{evento.salida.texto}}",
        "paso-n1-rol": "robot", "paso-n1-enlace": "",
        "paso-e1-tipo": "esperar", "paso-e1-modo": "duracion", "paso-e1-dias": "2", "paso-e1-horas": "",
        "paso-e1-minutos": "30",
    }  # fmt: skip
    datos.update(cambios)
    return datos


JSON_REGLA = {
    "disparador": {"evento": "fichas.creada", "filtro": {"todas": [
        {"campo": "evento.salida.texto", "op": "=", "valor": "Importante"}]}},
    "condiciones": {"alguna": [{"campo": "evento.object_id", "op": "existe", "valor": True}]},
}  # fmt: skip


@URLS
class Pantallas(Motor):
    @classmethod
    def setUpTestData(cls):
        permisos.registrar_rol("autom_e", "Automatiza E",
                               {"automatizaciones": "administrar", "fichas": "editar", "avisos": "ver"})  # fmt: skip
        permisos.registrar_rol("aprueba", "Aprueba", {"avisos": "ver"})
        super().setUpTestData()
        cls.admin = cls.usuario("admin_e", "autom_e")
        cls.aprobadora = cls.usuario("aprobadora", "aprueba")
        cls.otra_aprobadora = cls.usuario("otra_aprobadora", "aprueba")

    def setUp(self):
        self.client.force_login(self.admin)

    def pasos_json(self):
        return [
            {"tipo": "accion", "accion": "fichas.crear",
             "datos": {"titulo": "Llamar por {{evento.salida.texto}}", "linea_id": self.linea.pk}},
            {"tipo": "notificar", "titulo": "Nueva ficha", "texto": "{{evento.salida.texto}}", "rol": "robot"},
            {"tipo": "esperar", "duracion": {"dias": 2, "minutos": 30}},
        ]  # fmt: skip

    def con_aprobacion(self):
        regla = self.regla([{"tipo": "aprobacion", "usuarios": [self.aprobadora.pk], "titulo": "¿Seguimos?"},
                            self.paso_crear("Aprobada")])  # fmt: skip
        ejecucion = motor.correr(motor.crear_disparo_de(regla, "prueba", {}))
        return regla, ejecucion, Aprobacion.objects.get(ejecucion=ejecucion)


class ParidadVistasTests(Pantallas):
    def test_las_vistas_escriben_por_el_ejecutor(self):
        for modulo in (vistas, vistas_reglas, vistas_operacion):
            with self.subTest(modulo.__name__):
                self.assertEqual(paridad.escrituras_directas(Path(modulo.__file__), servicios), [])


class ResponderTests(Pantallas):
    def test_cada_pantalla_responde(self):
        regla = self.regla()
        _, ejecucion, aprobacion = self.con_aprobacion()
        self.client.force_login(self.admin)
        rutas = [
            url("reglas"),
            url("nueva"),
            url("editar", regla.pk),
            url("regla", regla.pk),
            url("regla", regla.pk) + "?periodo=mes&mes=10&anio=2026",
            url("ejecucion", ejecucion.pk),
            url("avisos"),
            url("consumo"),
            url("consumo") + "?periodo=rango&desde=2026-10-01&hasta=2026-10-31",
        ]
        for ruta in rutas:
            with self.subTest(ruta):
                self.assertEqual(self.client.get(ruta).status_code, 200)
        self.client.force_login(self.aprobadora)
        for ruta in (url("aprobaciones"), url("aprobacion", aprobacion.pk), url("avisos")):
            with self.subTest(ruta):
                self.assertEqual(self.client.get(ruta).status_code, 200)
        # El enlace del aviso al aprobador (AUTOMATIZACIONES_APROBACION_ENLACE) es esta pantalla.
        aviso = Aviso.objects.get(usuario=self.aprobadora)
        self.assertEqual(aviso.enlace, url("aprobacion", aprobacion.pk))

    def test_lista_filtra_y_muestra_la_ultima_ejecucion(self):
        activa = self.regla()
        activa.nombre = "Cobros vencidos"
        activa.save()
        self.regla(activa=False)
        ejecucion = motor.correr(motor.crear_disparo_de(activa, "prueba", {}))
        respuesta = self.client.get(url("reglas"), {"q": "cobros", "estado": "activas"})
        self.assertEqual([r.pk for r in respuesta.context["reglas"]], [activa.pk])
        self.assertContains(respuesta, url("ejecucion", ejecucion.pk))
        self.assertEqual(len(self.client.get(url("reglas"), {"estado": "pausadas"}).context["reglas"]), 1)

    def test_historial_por_estado_y_mes(self):
        regla = self.regla()
        vieja = motor.crear_disparo_de(regla, "vieja", {})
        EjecucionDeRegla.objects.filter(pk=vieja.pk).update(creada=timezone.now() - timedelta(days=400),
                                                            estado=Estado.CANCELADA)  # fmt: skip
        nueva = motor.correr(motor.crear_disparo_de(regla, "nueva", {}))
        hoy = timezone.localdate()
        respuesta = self.client.get(url("regla", regla.pk), {"periodo": "mes", "mes": hoy.month, "anio": hoy.year})
        self.assertEqual([e.pk for e in respuesta.context["ejecuciones"]], [nueva.pk])
        respuesta = self.client.get(url("regla", regla.pk), {"estado": "cancelada"})
        self.assertEqual([e.pk for e in respuesta.context["ejecuciones"]], [vieja.pk])


class FormularioTests(Pantallas):
    def test_crear_por_formulario_deja_la_regla_igual_que_la_accion(self):
        respuesta = self.client.post(url("nueva"), post_regla(self.robot, self.linea))
        por_pantalla = Regla.objects.get(nombre="Seguimiento")
        self.assertRedirects(respuesta, url("regla", por_pantalla.pk), fetch_redirect_response=False)
        por_accion = acciones.ejecutar("automatizaciones.crear", self.admin, {
            "nombre": "Por acción", "cuenta_id": self.robot.pk, "activa": True, "pasos": self.pasos_json(), **JSON_REGLA,
        }).valor  # fmt: skip
        campos = ("disparador_tipo", "disparador_config", "condiciones", "pasos", "cuenta_id", "activa",
                  "se_dispara_con_lo_propio")  # fmt: skip
        self.assertEqual({c: getattr(por_pantalla, c) for c in campos}, {c: getattr(por_accion, c) for c in campos})
        bitacora = Ejecucion.objects.filter(accion="automatizaciones.crear").order_by("pk").first()
        self.assertEqual((bitacora.via, bitacora.usuario), ("web", self.admin))

    def test_editar_ida_y_vuelta_no_cambia_la_regla(self):
        regla = acciones.ejecutar("automatizaciones.crear", self.admin, {
            "nombre": "Ida y vuelta", "cuenta_id": self.robot.pk, "pasos": [
                *self.pasos_json(),
                {"tipo": "condicion", "todas": [{"campo": "pasos.0.salida.id", "op": "en", "valor": ["1", "2"]}],
                 "motivo": "No es"},
                {"tipo": "webhook", "url": "https://n8n.ejemplo.mx/x", "cuerpo": {"id": "{{evento.object_id}}"}},
                {"tipo": "ia", "tarea": "extraer", "instrucciones": "Saca el monto", "entrada": "{{evento.salida.notas}}",
                 "campos": {"monto": "numero"}, "variable": "datos"},
            ], **JSON_REGLA,
        }).valor  # fmt: skip
        antes = (regla.disparador_config, regla.condiciones, regla.pasos)
        datos, errores = formulario.entrada(formulario.de_regla(regla), regla)
        self.assertEqual(errores, {})
        acciones.ejecutar("automatizaciones.editar", self.admin, datos)
        regla.refresh_from_db()
        self.assertEqual((regla.disparador_config, regla.condiciones, regla.pasos), antes)

    def test_editar_por_formulario_reordena_y_sube_la_version(self):
        self.client.post(url("nueva"), post_regla(self.robot, self.linea))
        regla = Regla.objects.get(nombre="Seguimiento")
        respuesta = self.client.post(url("editar", regla.pk),
                                     post_regla(self.robot, self.linea, nombre="Otra", paso=["e1", "a1"]))  # fmt: skip
        self.assertEqual(respuesta.status_code, 302)
        regla.refresh_from_db()
        self.assertEqual((regla.nombre, regla.version), ("Otra", 2))
        self.assertEqual([p["tipo"] for p in regla.pasos], ["esperar", "accion"])
        self.assertTrue(Ejecucion.objects.filter(accion="automatizaciones.editar", via="web").exists())

    def test_errores_por_campo(self):
        datos = post_regla(self.robot, self.linea, **{
            "disparador-tipo": "programado", "disparador-cron": "cada lunes", "paso-n1-titulo": "",
            "paso-e1-dias": "dos", "paso-a1-accion": "fichas.inventada",
        })  # fmt: skip
        respuesta = self.client.post(url("nueva"), datos)
        self.assertEqual(respuesta.status_code, 422)
        self.assertIn("paso-e1-dias", respuesta.context["errores"])  # conversión: la acción ni se llama
        datos["paso-e1-dias"] = "2"
        respuesta = self.client.post(url("nueva"), datos)
        errores = respuesta.context["errores"]
        self.assertEqual(respuesta.status_code, 422)
        self.assertIn("disparador-cron", errores)
        self.assertEqual(errores["paso-n1-titulo"], ["No puede ir vacío."])
        self.assertContains(respuesta, 'href="#dm-autom-paso-n1-titulo"', status_code=422)
        self.assertContains(respuesta, 'id="dm-autom-paso-n1-titulo"', status_code=422)
        datos.update({"disparador-tipo": "evento", "paso-n1-titulo": "Nueva"})
        errores = self.client.post(url("nueva"), datos).context["errores"]
        # La falta del servicio («Paso 1: no existe la acción») vuelve al paso que la causó.
        self.assertIn("paso-a1", errores)
        self.assertIn("fichas.inventada", errores["paso-a1"][0])
        self.assertFalse(Regla.objects.exists())

    def test_sin_cuenta_y_condicion_mal_armada(self):
        datos = post_regla(self.robot, self.linea, cuenta="", **{"condiciones-c1-op": "en", "condiciones-c1-valor": ""})
        errores = self.client.post(url("nueva"), datos).context["errores"]
        self.assertIn("cuenta", errores)
        datos["cuenta"] = str(self.robot.pk)
        datos.update({"condiciones-c1-op": "existe", "condiciones-c1-valor": "quizá"})
        errores = self.client.post(url("nueva"), datos).context["errores"]
        self.assertIn("condiciones-c1-valor", errores)

    def test_botones_sin_js_no_guardan(self):
        respuesta = self.client.post(url("nueva"), post_regla(self.robot, self.linea, _op="agregar", nuevo_tipo="ia"))
        self.assertEqual(
            [p["tipo"] for p in respuesta.context["estado"].pasos], ["accion", "notificar", "esperar", "ia"]
        )
        respuesta = self.client.post(url("nueva"), post_regla(self.robot, self.linea, _op="subir:e1"))
        self.assertEqual([p["clave"] for p in respuesta.context["estado"].pasos], ["a1", "e1", "n1"])
        respuesta = self.client.post(url("nueva"), post_regla(self.robot, self.linea, _op="quitar_fila:condiciones:c2"))
        self.assertEqual([f["clave"] for f in respuesta.context["estado"].condiciones.filas], ["c1"])
        self.assertFalse(Regla.objects.exists())

    def test_catalogo_de_la_cuenta_y_datos_por_esquema(self):
        respuesta = self.client.post(url("nueva"), post_regla(self.robot, self.linea, _op="refrescar"))
        nombres = [n for _, opciones in respuesta.context["grupos"] for n, _ in opciones]
        self.assertIn("fichas.crear", nombres)
        self.assertNotIn("fichas.borrar", nombres)  # la cuenta robot solo edita fichas
        self.assertNotIn("automatizaciones.aprobar", nombres)  # aprobar es de una persona
        campos = respuesta.context["estado"].pasos[0]["campos"]
        self.assertEqual([(c["prop"], c["clase"], c["requerido"]) for c in campos],
                         [("titulo", "texto", True), ("linea_id", "entero", True)])  # fmt: skip
        con_miron = self.client.post(url("nueva"), post_regla(self.miron, self.linea, _op="refrescar"))
        self.assertNotIn("fichas.crear", [n for _, o in con_miron.context["grupos"] for n, _ in o])
        self.assertTrue(con_miron.context["estado"].pasos[0]["fuera"])

    def test_webhook_muestra_los_secretos_una_vez(self):
        respuesta = self.client.post(url("nueva"), post_regla(self.robot, self.linea, **{"disparador-tipo": "webhook"}))
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("no-store", respuesta["Cache-Control"])
        regla = Regla.objects.get()
        self.assertContains(respuesta, "/automatizaciones/webhook/")
        self.assertContains(respuesta, regla.webhook_secreto)
        self.assertNotContains(self.client.get(url("regla", regla.pk)), regla.webhook_secreto)
        rotada = self.client.post(url("rotar", regla.pk), {"que": "entrante"})
        regla.refresh_from_db()
        self.assertContains(rotada, regla.webhook_secreto)

    def test_flujo_solo_cambia_el_nombre(self):
        regla = Regla.objects.create(nombre="Del código", flujo="fichas.seguimiento", disparador_config={"evento": "x"})
        pagina = self.client.get(url("editar", regla.pk))
        self.assertContains(pagina, "fichas.seguimiento")
        self.assertNotContains(pagina, 'name="paso"')
        self.client.post(url("editar", regla.pk), {"_op": "guardar", "nombre": "Renombrado"})
        regla.refresh_from_db()
        self.assertEqual((regla.nombre, regla.disparador_config), ("Renombrado", {"evento": "x"}))


class OperacionTests(Pantallas):
    def test_activar_y_pausar_desde_la_lista(self):
        regla = self.regla()
        self.client.post(url("pausar", regla.pk), {"next": url("reglas")})
        regla.refresh_from_db()
        self.assertFalse(regla.activa)
        self.client.post(url("activar", regla.pk))
        regla.refresh_from_db()
        self.assertTrue(regla.activa)
        self.assertEqual(Ejecucion.objects.filter(accion__in=["automatizaciones.pausar", "automatizaciones.activar"],
                                                  via="web").count(), 2)  # fmt: skip

    def test_ejecucion_entrada_y_salida_solo_con_administrar(self):
        regla = self.regla()
        ejecucion = motor.correr(motor.crear_disparo_de(regla, "prueba", {"evento": {"salida": {"texto": "Secreta"}}}))
        self.assertContains(self.client.get(url("ejecucion", ejecucion.pk)), "Seguimiento de Secreta")
        self.client.force_login(self.lector)
        respuesta = self.client.get(url("ejecucion", ejecucion.pk))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, "Secreta")
        self.assertNotContains(respuesta, "Reintentar")

    def test_reintentar_y_cancelar(self):
        regla = self.regla([self.paso_crear("{{evento.no_existe}}")])
        fallida = motor.correr(motor.crear_disparo_de(regla, "prueba", {}))
        self.assertEqual(fallida.estado, Estado.FALLIDA)
        self.client.force_login(self.operador)
        self.assertContains(self.client.get(url("ejecucion", fallida.pk)), "Reintentar")
        self.client.post(url("reintentar", fallida.pk))
        self.assertTrue(Ejecucion.objects.filter(accion="automatizaciones.reintentar", via="web").exists())
        _, esperando, _ = self.con_aprobacion()
        self.client.post(url("cancelar", esperando.pk))
        esperando.refresh_from_db()
        self.assertEqual(esperando.estado, Estado.CANCELADA)
        # Cancelar lo que ya terminó no truena: vuelve con el motivo.
        respuesta = self.client.post(url("cancelar", esperando.pk))
        self.assertEqual(respuesta.status_code, 302)

    def test_aprobar_y_rechazar_con_motivo(self):
        _, ejecucion, aprobacion = self.con_aprobacion()
        self.client.force_login(self.aprobadora)
        self.assertContains(self.client.get(url("aprobaciones")), "¿Seguimos?")
        respuesta = self.client.post(url("rechazar", aprobacion.pk), {"motivo": "  "})
        self.assertEqual(respuesta.status_code, 422)
        self.assertEqual(respuesta.context["errores"]["motivo"], ["Escribe por qué la rechazas."])
        self.client.post(url("rechazar", aprobacion.pk), {"motivo": "No conviene"})
        aprobacion.refresh_from_db()
        self.assertEqual((aprobacion.estado, aprobacion.motivo, aprobacion.decidida_por),
                         ("rechazada", "No conviene", self.aprobadora))  # fmt: skip
        self.assertContains(self.client.get(url("aprobacion", aprobacion.pk)), "No conviene")
        _, otra, segunda = self.con_aprobacion()
        self.client.force_login(self.aprobadora)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url("aprobar", segunda.pk))
        otra.refresh_from_db()
        self.assertEqual(otra.estado, Estado.HECHA)
        self.assertTrue(Ficha.objects.filter(titulo="Aprobada").exists())

    def test_avisos_marcar_leido(self):
        propio = Aviso.objects.create(usuario=self.admin, titulo="Hola", enlace="javascript:alert(1)")
        ajeno = Aviso.objects.create(usuario=self.aprobadora, titulo="Ajeno")
        pagina = self.client.get(url("avisos"))
        self.assertContains(pagina, "Hola")
        self.assertNotContains(pagina, "Ajeno")
        self.assertNotContains(pagina, "javascript:")
        self.client.post(url("marcar_leido"), {"id": [propio.pk, ajeno.pk]})
        propio.refresh_from_db()
        ajeno.refresh_from_db()
        self.assertEqual((propio.leido, ajeno.leido), (True, False))

    def test_consumo_por_periodo(self):
        regla = self.regla()
        ConsumoIA.objects.create(regla=regla, dia=timezone.localdate(), alias="rapido", modelo="m", costo_usd="0.5")
        ConsumoIA.objects.create(regla=regla, dia=timezone.localdate() - timedelta(days=400), alias="rapido",
                                 modelo="m", costo_usd="9")  # fmt: skip
        respuesta = self.client.get(url("consumo"))
        self.assertEqual(respuesta.context["consumo"]["total_usd"], "0.500000")


class PermisosTests(Pantallas):
    def test_sin_permiso_403(self):
        regla = self.regla()
        self.client.force_login(self.lector)  # automatizaciones.ver
        self.assertEqual(self.client.get(url("reglas")).status_code, 200)
        for ruta in (url("nueva"), url("editar", regla.pk), url("consumo"), url("aprobaciones"), url("avisos")):
            with self.subTest(ruta):
                self.assertEqual(self.client.get(ruta).status_code, 403)
        self.assertEqual(self.client.post(url("pausar", regla.pk)).status_code, 403)
        self.client.force_login(self.aprobadora)  # solo avisos
        self.assertEqual(self.client.get(url("regla", regla.pk)).status_code, 403)
        self.client.force_login(self.operador)  # editar: reintenta, no arma
        self.assertEqual(self.client.post(url("nueva"), post_regla(self.robot, self.linea)).status_code, 403)
        self.assertEqual(Regla.objects.count(), 1)

    def test_lo_ajeno_es_404(self):
        _, _, aprobacion = self.con_aprobacion()
        self.client.force_login(self.otra_aprobadora)
        self.assertEqual(self.client.get(url("aprobacion", aprobacion.pk)).status_code, 404)
        self.assertEqual(self.client.post(url("aprobar", aprobacion.pk)).status_code, 404)
        self.assertEqual(self.client.post(url("rechazar", aprobacion.pk), {"motivo": "x"}).status_code, 404)
        aprobacion.refresh_from_db()
        self.assertEqual(aprobacion.estado, "pendiente")
        self.client.force_login(self.admin)
        for ruta in (url("regla", 999999), url("editar", 999999), url("ejecucion", 999999)):
            with self.subTest(ruta):
                self.assertEqual(self.client.get(ruta).status_code, 404)


class LegibleTests(Pantallas):
    def test_cron_en_espanol(self):
        casos = {
            "0 8 * * 1": "Los lunes a las 08:00", "30 9 * * 1-5": "De lunes a viernes a las 09:30",
            "*/15 * * * *": "Cada 15 minutos", "0 * * * *": "Cada hora en punto",
            "0 7 1 * *": "El día 1 de cada mes a las 07:00", "0 8 * * *": "Todos los días a las 08:00",
            "5 4 L * *": "",
        }  # fmt: skip
        for expresion, texto in casos.items():
            with self.subTest(expresion):
                self.assertEqual(legible.cron(expresion), texto)
        self.assertEqual(len(legible.proximas("0 8 * * 1")), 3)
        self.assertEqual(legible.disparador("fecha", {"modelo": "ventas.venta", "campo": "vigencia", "dias": -3}),
                         "3 días antes de vigencia (ventas.venta)")  # fmt: skip
