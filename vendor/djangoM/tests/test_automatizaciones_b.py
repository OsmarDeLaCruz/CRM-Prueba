"""djangom.automatizaciones, fase B (docs/automatizaciones.md): programado, fecha relativa, webhooks y notificar.

Sin proyecto de origen (incubación). Lo que cuidan las pruebas sale del diseño y del brief de la fase: un cron que
estuvo caído no dispara una tormenta, una fecha no dispara dos veces ni fuera de lo que ve la cuenta, el webhook
entrante solo acepta lo firmado y marca la ejecución como contaminada, el saliente no llega a la red interna ni sigue
redirecciones, y nadie lee ni marca los avisos de otro.
"""

import hashlib
import hmac
import json
import threading
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from djangom import acciones, permisos
from djangom.acciones.models import Ejecucion
from djangom.automatizaciones import motor, programados, webhooks
from djangom.automatizaciones.models import Aviso, EjecucionDeRegla, Estado, Regla
from djangom.permisos import registro as registro_permisos
from tests.app_prueba.models import Cuenta, Ficha, Linea
from tests.paginas import recorrer
from tests.test_automatizaciones import Motor

MX = ZoneInfo("America/Mexico_City")
LISTA_FECHAS = {"AUTOMATIZACIONES_MODELOS_FECHA": {"app_prueba.cuenta": "fichas"}}


def momento(dia, hora, minuto, segundo=0):
    return datetime(2026, 11, dia, hora, minuto, segundo, tzinfo=MX)


class ProgramadoTests(Motor):
    def programada(self, cron="*/5 * * * *"):
        return Regla.objects.create(
            nombre="Programada", activa=True, cuenta=self.robot, disparador_tipo="programado",
            disparador_config={"cron": cron}, activa_desde=momento(2, 8, 1),
            pasos=[self.paso_crear("Corte {{disparo.fecha}}")],
        )  # fmt: skip

    def test_dispara_el_minuto_vencido_una_vez(self):
        regla = self.programada()
        self.assertEqual(programados.procesar_programadas(momento(2, 8, 3)), 0)
        self.assertEqual(programados.procesar_programadas(momento(2, 8, 5, 20)), 1)
        self.assertEqual(programados.procesar_programadas(momento(2, 8, 5, 50)), 0)
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual((ejecucion.clave_disparo, ejecucion.estado), ("cron:2026-11-02T14:05Z", Estado.HECHA))
        self.assertTrue(Ficha.objects.filter(titulo="Corte 2026-11-02T08:05:00-06:00").exists())

    def test_tras_una_caida_solo_el_ultimo_minuto_sin_tormenta(self):
        regla = self.programada()
        programados.procesar_programadas(momento(2, 8, 2))
        # Dos horas sin tick: el «cada 5 minutos» se perdió 24 veces y dispara solo la última.
        self.assertEqual(programados.procesar_programadas(momento(2, 10, 7)), 1)
        self.assertEqual(list(EjecucionDeRegla.objects.filter(regla=regla).values_list("clave_disparo", flat=True)),
                         ["cron:2026-11-02T16:05Z"])  # fmt: skip

    def test_idempotente_aunque_se_pierda_la_marca(self):
        regla = self.programada()
        programados.procesar_programadas(momento(2, 8, 6))
        Regla.objects.filter(pk=regla.pk).update(programado_hasta=None)
        programados.procesar_programadas(momento(2, 8, 6, 30))
        self.assertEqual(EjecucionDeRegla.objects.filter(regla=regla).count(), 1)
        self.assertEqual(Ficha.objects.filter(titulo__startswith="Corte").count(), 1)

    def test_lo_de_la_pausa_no_cuenta(self):
        regla = self.programada(cron="0 8 * * *")
        programados.procesar_programadas(momento(2, 7, 0))
        # Se pausó antes de las 8 y se reactivó a las 9: el 8:00 de mientras no se dispara al volver.
        Regla.objects.filter(pk=regla.pk).update(activa_desde=momento(2, 9, 0))
        self.assertEqual(programados.procesar_programadas(momento(2, 9, 1)), 0)
        self.assertEqual(programados.procesar_programadas(momento(3, 8, 0, 10)), 1)

    def test_el_tick_y_el_esquema(self):
        self.programada()
        with mock.patch("django.utils.timezone.now", return_value=momento(2, 8, 5, 1)):
            resumen = motor.tick()
        self.assertEqual((resumen["programados"], resumen["disparos"]), (1, 1))
        for cron in ("bad", "0 0 8 * * 1", "61 * * * *"):
            with self.subTest(cron), self.assertRaises(acciones.EntradaInvalida):
                acciones.ejecutar("automatizaciones.crear", self.jefa, {
                    "nombre": "x", "cuenta_id": self.robot.pk, "disparador": {"tipo": "programado", "cron": cron},
                    "pasos": [self.paso_crear("x")]})  # fmt: skip


@override_settings(DJANGOM=LISTA_FECHAS)
class FechaTests(Motor):
    """Cuenta (app_prueba) con `vence`: el robot solo ve las cuentas de las líneas de las que es miembro."""

    HOY = date(2026, 11, 10)

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_alcance(Cuenta, lambda usuario, qs: qs.filter(linea__miembros=usuario))
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.registrar_rol("solo_autom", "Solo automatiza", {"automatizaciones": "administrar"})
        super().setUpTestData()
        cls.solo_autom = cls.usuario("solo_autom", "solo_autom")
        # La arma una persona administradora: jefa no ve las cuentas que ve el robot (alcance por fila).
        cls.admin = User.objects.create_superuser("admin_fecha", "admin@example.com", "x")
        cls.propia = Linea.objects.create(nombre="Propia")
        cls.propia.miembros.add(cls.robot)
        cls.ajena = Linea.objects.create(nombre="Ajena")

    def cuenta(self, nombre, dias, linea=None):
        return Cuenta.objects.create(nombre=nombre, vence=self.HOY + timedelta(days=dias), linea=linea or self.propia)

    def datos(self, **disparador):
        return {
            "nombre": "Aviso de vencimiento", "cuenta_id": self.robot.pk, "activa": True,
            "disparador": {"tipo": "fecha", "modelo": "app_prueba.cuenta", "campo": "vence", "dias": -3, **disparador},
            "pasos": [self.paso_crear("Vence {{objeto.nombre}} #{{objeto.id}} {{disparo.fecha}}")],
        }  # fmt: skip

    def crear_regla(self, **disparador):
        return acciones.ejecutar("automatizaciones.crear", self.admin, self.datos(**disparador)).valor

    def test_dispara_una_vez_y_vuelve_a_contar_si_cambia_la_fecha(self):
        regla = self.crear_regla()
        llega = self.cuenta("Norte", 3)  # vence en 3 días: hoy es «3 días antes»
        self.cuenta("Sur", 4)  # aún no llega
        self.assertEqual(programados.procesar_fechas(self.HOY), 1)
        self.assertEqual(programados.procesar_fechas(self.HOY), 0)
        ejecucion = EjecucionDeRegla.objects.get(regla=regla)
        self.assertEqual(ejecucion.clave_disparo, f"fecha:{llega.pk}:2026-11-13")
        self.assertTrue(Ficha.objects.filter(titulo=f"Vence Norte #{llega.pk} 2026-11-10").exists())
        llega.vence = self.HOY + timedelta(days=2)
        llega.save()
        self.assertEqual(programados.procesar_fechas(self.HOY), 1)
        self.assertEqual(EjecucionDeRegla.objects.filter(regla=regla).count(), 2)

    def test_ventana_y_solo_lo_que_ve_la_cuenta(self):
        regla = self.crear_regla()
        self.cuenta("Vieja", -10)  # su «3 días antes» fue hace 13: fuera de la ventana de 7
        dentro = self.cuenta("Reciente", -4)  # hace 7 días: el borde de la ventana
        self.cuenta("Ajena", 3, linea=self.ajena)
        programados.procesar_fechas(self.HOY)
        self.assertEqual(list(EjecucionDeRegla.objects.filter(regla=regla).values_list("clave_disparo", flat=True)),
                         [f"fecha:{dentro.pk}:2026-11-06"])  # fmt: skip

    def test_filtro_sobre_el_objeto_y_campo_fecha_hora(self):
        regla = self.crear_regla(campo="alta", dias=0, filtro={"todas": [
            {"campo": "objeto.estado", "op": "=", "valor": "abierta"}]})  # fmt: skip
        si = Cuenta.objects.create(nombre="Sí", alta=datetime(2026, 11, 10, 23, 30, tzinfo=MX), linea=self.propia)
        Cuenta.objects.create(nombre="No", alta=datetime(2026, 11, 10, 9, tzinfo=MX), linea=self.propia,
                              estado="cerrada")  # fmt: skip
        programados.procesar_fechas(self.HOY)
        # 23:30 en México ya es día 11 en UTC: la fecha del campo se toma en la zona del proyecto.
        self.assertEqual(EjecucionDeRegla.objects.get(regla=regla).clave_disparo, f"fecha:{si.pk}:2026-11-10")

    def test_validaciones(self):
        malos = {
            "campo que no es fecha": dict(campo="nombre"),
            "campo que no existe": dict(campo="nada"),
            "modelo fuera de la lista": dict(modelo="app_prueba.caso"),
        }
        for caso, disparador in malos.items():
            with self.subTest(caso), self.assertRaises(acciones.ReglaDeNegocio):
                self.crear_regla(**disparador)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Tu rol no ve fichas"):
            acciones.ejecutar("automatizaciones.crear", self.solo_autom, self.datos())
        with override_settings(DJANGOM={}), self.assertRaisesMessage(acciones.ReglaDeNegocio, "no está en"):
            self.crear_regla()
        self.assertFalse(Regla.objects.exists())

    def test_quitar_el_modelo_de_la_lista_la_apaga(self):
        self.crear_regla()
        self.cuenta("Norte", 3)
        with override_settings(DJANGOM={}):
            self.assertEqual(programados.procesar_fechas(self.HOY), 0)
        self.assertFalse(EjecucionDeRegla.objects.exists())


@override_settings(ROOT_URLCONF="tests.automatizaciones_urls")
class WebhookEntranteTests(Motor):
    def setUp(self):
        cache.clear()
        hecho = acciones.ejecutar("automatizaciones.crear", self.jefa, {
            "nombre": "Desde n8n", "cuenta_id": self.robot.pk, "activa": True, "disparador": {"tipo": "webhook"},
            "pasos": [self.paso_crear("Web {{webhook.cuerpo.titulo}}")]})  # fmt: skip
        self.regla = hecho.valor
        self.token = self.regla.secretos["webhook_token"]
        self.secreto = self.regla.secretos["webhook_secreto"]
        self.bitacora = Ejecucion.objects.get(pk=hecho.ejecucion)

    def post(self, cuerpo, token=None, firma=None, **encabezados):
        crudo = cuerpo if isinstance(cuerpo, bytes) else json.dumps(cuerpo).encode()
        firma = firma or "sha256=" + hmac.new(self.secreto.encode(), crudo, hashlib.sha256).hexdigest()
        return self.client.post(
            f"/automatizaciones/webhook/{token or self.token}/",
            data=crudo,
            content_type="application/json",
            headers={"X-Djangom-Firma": firma, **encabezados},
        )

    def test_firmado_dispara_contaminado(self):
        respuesta = self.post({"titulo": "Pedido 9"}, **{"X-Djangom-Id": "n8n-1"})
        self.assertEqual(respuesta.status_code, 202)
        ejecucion = EjecucionDeRegla.objects.get(regla=self.regla)
        self.assertEqual((ejecucion.estado, ejecucion.clave_disparo, ejecucion.contaminada),
                         (Estado.HECHA, "webhook:n8n-1", True))  # fmt: skip
        paso = ejecucion.pasos_ejecutados.get()
        self.assertTrue(paso.accion_ejecucion.contaminado)
        self.assertTrue(Ficha.objects.filter(titulo="Web Pedido 9").exists())

    def test_el_secreto_no_queda_en_la_bitacora_ni_en_el_detalle(self):
        guardado = json.dumps([self.bitacora.salida, self.bitacora.datos])
        self.assertNotIn(self.token, guardado)
        self.assertNotIn(self.secreto, guardado)
        self.assertEqual(Regla.objects.get(pk=self.regla.pk).webhook_token_hash, webhooks.hash_token(self.token))
        detalle = json.dumps(acciones.ejecutar("automatizaciones.detalle", self.jefa, {"id": self.regla.pk}).salida)
        self.assertNotIn(self.secreto, detalle)

    def test_rechazos_sin_detalle(self):
        casos = [
            ("firma mala", lambda: self.post({"titulo": "x"}, firma="sha256=" + "0" * 64), 401),
            ("sin firma", lambda: self.post({"titulo": "x"}, firma="nada"), 401),
            ("token inválido", lambda: self.post({"titulo": "x"}, token="no-existe"), 404),
            ("no es JSON", lambda: self.post(b"{no json"), 400),
            ("GET", lambda: self.client.get(f"/automatizaciones/webhook/{self.token}/"), 405),
        ]
        for caso, peticion, estado in casos:
            with self.subTest(caso):
                respuesta = peticion()
                self.assertEqual(respuesta.status_code, estado)
                if estado != 405:
                    self.assertEqual(respuesta.json(), {"estado": estado})  # el código y nada más
        self.assertFalse(EjecucionDeRegla.objects.exists())

    def test_regla_pausada_es_404(self):
        acciones.ejecutar("automatizaciones.pausar", self.jefa, {"id": self.regla.pk})
        self.assertEqual(self.post({"titulo": "x"}).status_code, 404)

    @override_settings(DJANGOM={"AUTOMATIZACIONES_WEBHOOK_MAX_KB": 1})
    def test_tope_de_tamano(self):
        self.assertEqual(self.post({"titulo": "x" * 2000}).status_code, 413)
        self.assertEqual(self.post({"titulo": "chico"}).status_code, 202)

    @override_settings(DJANGOM={"AUTOMATIZACIONES_WEBHOOK_POR_MINUTO": 2})
    @mock.patch("time.time", return_value=1_800_000_010.0)  # un mismo minuto aunque la prueba cruce uno
    def test_tope_de_tasa(self, _reloj):
        self.assertEqual(self.post({"titulo": "1"}, firma="sha256=mala").status_code, 401)  # la mala también cuenta
        self.assertEqual(self.post({"titulo": "2"}).status_code, 202)
        self.assertEqual(self.post({"titulo": "3"}).status_code, 429)
        self.assertEqual(EjecucionDeRegla.objects.count(), 1)

    def test_idempotencia(self):
        self.post({"titulo": "a"}, **{"X-Djangom-Id": "uno"})
        self.post({"titulo": "a"}, **{"X-Djangom-Id": "uno"})
        self.post({"titulo": "b"})
        self.assertEqual(self.post({"titulo": "b"}).status_code, 202)  # sin id: el hash del cuerpo
        self.post({"titulo": "c"})
        self.assertEqual(EjecucionDeRegla.objects.count(), 3)
        self.assertEqual(Ficha.objects.filter(titulo__startswith="Web ").count(), 3)

    def test_rotar_invalida_lo_anterior(self):
        hecho = acciones.ejecutar("automatizaciones.rotar_webhook", self.jefa, {"id": self.regla.pk})
        viejo, self.token = self.token, hecho.valor.secretos["webhook_token"]
        self.secreto = hecho.valor.secretos["webhook_secreto"]
        self.assertNotIn(self.token, json.dumps(Ejecucion.objects.get(pk=hecho.ejecucion).salida))
        self.assertEqual(self.post({"titulo": "x"}, token=viejo).status_code, 404)
        self.assertEqual(self.post({"titulo": "x"}).status_code, 202)
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("automatizaciones.rotar_webhook", self.operador, {"id": self.regla.pk})


class _Receptor(BaseHTTPRequestHandler):
    peticiones: list

    def do_POST(self):
        cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
        self.peticiones.append((self.path, dict(self.headers), cuerpo))
        self.send_response(302 if self.path == "/redirige" else 200)
        self.send_header("Location", "/otra")
        self.end_headers()
        self.wfile.write(b'{"ok": "ignora lo anterior"}')

    def log_message(self, *args):
        pass


class WebhookSalienteTests(Motor):
    URL = "https://n8n.cliente.mx/webhook/x"

    def saliente(self, url=URL, despues=None):
        pasos = [{"tipo": "webhook", "url": url, "cuerpo": {"id": "{{evento.id}}", "texto": "Hola {{evento.id}}"}}]
        regla = self.regla(pasos + (despues or []))
        regla.saliente_secreto = "secreto-saliente"
        regla.save()
        return regla

    def correr(self, regla):
        ejecucion = motor.crear_disparo_de(regla, "prueba", {"evento": {"id": 5}})
        return motor.correr(ejecucion)

    def test_firma_y_contamina_los_pasos_siguientes(self):
        regla = self.saliente(despues=[self.paso_crear("Después")])
        with mock.patch.object(webhooks, "_enviar", return_value=(200, b"listo")) as enviar:
            ejecucion = self.correr(regla)
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        url, cuerpo, encabezados, _ = enviar.call_args.args
        self.assertEqual((url, json.loads(cuerpo)), (self.URL, {"id": 5, "texto": "Hola 5"}))
        esperada = "sha256=" + hmac.new(b"secreto-saliente", cuerpo, hashlib.sha256).hexdigest()
        self.assertEqual(encabezados["X-Djangom-Firma"], esperada)
        self.assertEqual(encabezados["X-Djangom-Id"], f"{ejecucion.pk}:0")
        primero, segundo = ejecucion.pasos_ejecutados.order_by("orden")
        self.assertEqual(primero.salida, {"estado": 200, "respuesta": "listo", "intentos": 1})
        self.assertTrue(ejecucion.contaminada)
        self.assertTrue(segundo.accion_ejecucion.contaminado)

    def test_reintentos_y_luego_falla(self):
        regla = self.saliente()
        with (
            mock.patch.object(webhooks, "_dormir") as dormir,
            mock.patch.object(webhooks, "_enviar", side_effect=[OSError("caído"), (503, b""), (200, b"ok")]),
        ):
            self.assertEqual(self.correr(regla).estado, Estado.HECHA)
        self.assertEqual(dormir.call_count, 2)
        regla2 = self.saliente()
        with mock.patch.object(webhooks, "_dormir"), mock.patch.object(webhooks, "_enviar",
                                                                        return_value=(500, b"")) as enviar:  # fmt: skip
            ejecucion = self.correr(regla2)
        self.assertEqual((ejecucion.estado, enviar.call_count), (Estado.FALLIDA, 3))
        self.assertIn("respondió 500 tras 3", ejecucion.error)
        regla3 = self.saliente()
        with mock.patch.object(webhooks, "_dormir"), mock.patch.object(webhooks, "_enviar",
                                                                        return_value=(404, b"")) as enviar:  # fmt: skip
            self.assertEqual(self.correr(regla3).estado, Estado.FALLIDA)
        self.assertEqual(enviar.call_count, 1)  # un 4xx no se reintenta

    def test_ip_interna_se_rechaza_sin_conectar(self):
        for ip in ("10.0.0.5", "127.0.0.1", "169.254.169.254", "::1", "fe80::1", "::ffff:192.168.0.1"):
            with self.subTest(ip), mock.patch.object(webhooks, "_resolver", return_value=[ip]), \
                    mock.patch("socket.create_connection") as conectar:  # fmt: skip
                ejecucion = self.correr(self.saliente())
                self.assertEqual(ejecucion.estado, Estado.FALLIDA)
                self.assertIn("no es pública", ejecucion.error)
                conectar.assert_not_called()

    def test_una_ip_interna_entre_varias_tambien(self):
        with mock.patch.object(webhooks, "_resolver", return_value=["8.8.8.8", "10.0.0.1"]):
            with self.assertRaisesMessage(webhooks.WebhookRechazado, "no es pública"):
                webhooks.destino(self.URL)

    def test_validacion_al_crear(self):
        base = {"nombre": "x", "cuenta_id": self.robot.pk, "disparador": {"evento": "fichas.creada"}}
        malos = {
            "http": ("http://n8n.cliente.mx/x", acciones.ReglaDeNegocio),
            "ftp": ("ftp://n8n.cliente.mx/x", acciones.ReglaDeNegocio),
            "con usuario": ("https://yo:clave@n8n.cliente.mx/x", acciones.ReglaDeNegocio),
            "con variables": ("https://{{evento.salida.texto}}/x", acciones.EntradaInvalida),
        }
        for caso, (url, error) in malos.items():
            with self.subTest(caso), self.assertRaises(error):
                acciones.ejecutar("automatizaciones.crear", self.jefa,
                                  {**base, "pasos": [{"tipo": "webhook", "url": url}]})  # fmt: skip
        with (
            override_settings(DJANGOM={"AUTOMATIZACIONES_WEBHOOK_HOSTS": ["otro.mx"]}),
            self.assertRaisesMessage(acciones.ReglaDeNegocio, "no está en AUTOMATIZACIONES_WEBHOOK_HOSTS"),
        ):
            acciones.ejecutar(
                "automatizaciones.crear", self.jefa, {**base, "pasos": [{"tipo": "webhook", "url": self.URL}]}
            )
        hecho = acciones.ejecutar("automatizaciones.crear", self.jefa,
                                  {**base, "pasos": [{"tipo": "webhook", "url": self.URL}]})  # fmt: skip
        secreto = hecho.valor.secretos["saliente_secreto"]
        self.assertEqual(Regla.objects.get(pk=hecho.valor.pk).saliente_secreto, secreto)
        self.assertNotIn(secreto, json.dumps(Ejecucion.objects.get(pk=hecho.ejecucion).salida))

    @override_settings(DJANGOM={"AUTOMATIZACIONES_WEBHOOK_PERMITIR_HTTP": True})
    def test_de_punta_a_punta_sin_seguir_la_redireccion(self):
        _Receptor.peticiones = []
        servidor = ThreadingHTTPServer(("127.0.0.1", 0), _Receptor)
        hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
        hilo.start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        base = f"http://127.0.0.1:{servidor.server_port}"
        with mock.patch.object(webhooks, "ip_permitida", return_value=True), mock.patch.object(webhooks, "_dormir"):
            buena = self.correr(self.saliente(f"{base}/recibe"))
            redirigida = self.correr(self.saliente(f"{base}/redirige"))
        self.assertEqual(buena.estado, Estado.HECHA)
        ruta, encabezados, cuerpo = _Receptor.peticiones[0]
        self.assertEqual(encabezados["X-Djangom-Firma"], webhooks.firma("secreto-saliente", cuerpo))
        self.assertEqual(redirigida.estado, Estado.FALLIDA)
        self.assertIn("redirección", redirigida.error)
        self.assertEqual([p[0] for p in _Receptor.peticiones], ["/recibe", "/redirige"])  # /otra nunca

    def test_sin_http_si_no_se_permite(self):
        with self.assertRaisesMessage(webhooks.WebhookRechazado, "solo va por https"):
            webhooks.destino("http://n8n.cliente.mx/x")


class IpTests(SimpleTestCase):
    def test_solo_publicas(self):
        internas = ["10.0.0.1", "127.0.0.1", "169.254.169.254", "192.168.1.1", "172.16.0.1", "100.64.0.1", "0.0.0.0",
                    "224.0.0.1", "240.0.0.1", "255.255.255.255", "::1", "::", "fe80::1", "fc00::1", "ff02::1",
                    "::ffff:127.0.0.1", "2002:7f00:1::1", "fe80::1%en0"]  # fmt: skip
        for ip in internas:
            with self.subTest(ip):
                self.assertFalse(webhooks.ip_permitida(ip))
        for ip in ("8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"):
            with self.subTest(ip):
                self.assertTrue(webhooks.ip_permitida(ip))


class NotificarTests(Motor):
    @classmethod
    def setUpTestData(cls):
        permisos.registrar_rol("recibe", "Recibe avisos", {"avisos": "ver"})
        super().setUpTestData()
        cls.ana = cls.usuario("ana", "recibe")
        cls.ana.email = "ana@ejemplo.mx"
        cls.ana.save()
        cls.beto = cls.usuario("beto", "recibe")  # sin correo
        cls.ido = User.objects.create_user("ido", email="ido@ejemplo.mx", is_active=False)

    def notificar(self, **paso):
        regla = self.regla([{"tipo": "notificar", "titulo": "Nueva {{evento.texto}}", "texto": "Revisa {{evento.id}}",
                             "enlace": "/fichas/{{evento.id}}/", **paso}])  # fmt: skip
        ejecucion = motor.crear_disparo_de(regla, "prueba", {"evento": {"id": 4, "texto": "ficha"}})
        return motor.correr(ejecucion)

    def test_avisa_a_los_activos_y_manda_correo(self):
        ejecucion = self.notificar(usuarios=[self.ido.pk, self.jefa.pk], rol="recibe", correo=True)
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        avisos = Aviso.objects.filter(ejecucion=ejecucion)
        self.assertEqual(set(avisos.values_list("usuario", flat=True)), {self.ana.pk, self.beto.pk, self.jefa.pk})
        self.assertEqual(avisos.filter(usuario=self.ana).get().enlace, "/fichas/4/")
        self.assertEqual([m.to for m in mail.outbox], [["ana@ejemplo.mx"]])
        self.assertEqual((mail.outbox[0].subject, mail.outbox[0].body), ("Nueva ficha", "Revisa 4\n\n/fichas/4/"))
        salida = ejecucion.pasos_ejecutados.get().salida
        self.assertEqual((salida["avisos"], salida["correos"]), (3, 1))

    def test_sin_correo_si_no_se_pide(self):
        self.notificar(usuarios=[self.ana.pk])
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(Aviso.objects.count(), 1)

    def test_enlace_que_sale_del_crm_falla(self):
        ejecucion = self.notificar(usuarios=[self.ana.pk], enlace="/{{evento.texto}}")
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        regla = self.regla([{"tipo": "notificar", "titulo": "x", "usuarios": [self.ana.pk], "enlace": "/{{x}}"}])
        ejecucion = motor.correr(motor.crear_disparo_de(regla, "prueba", {"x": "/evil.mx"}))
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("enlace", ejecucion.error)

    def test_validacion_al_crear(self):
        base = {"nombre": "x", "cuenta_id": self.robot.pk, "disparador": {"evento": "fichas.creada"}}
        malos = {
            "sin destinatario": ({"tipo": "notificar", "titulo": "x"}, acciones.EntradaInvalida),
            "enlace javascript": ({"tipo": "notificar", "titulo": "x", "usuarios": [1], "enlace": "javascript:x"},
                                  acciones.EntradaInvalida),
            "rol inexistente": ({"tipo": "notificar", "titulo": "x", "rol": "nadie"}, acciones.ReglaDeNegocio),
        }  # fmt: skip
        for caso, (paso, error) in malos.items():
            with self.subTest(caso), self.assertRaises(error):
                acciones.ejecutar("automatizaciones.crear", self.jefa, {**base, "pasos": [paso]})

    def test_avisos_pagina(self):
        for _ in range(3):
            self.notificar(usuarios=[self.ana.pk])
        recorrer(self, "automatizaciones.avisos", self.ana, {}, "avisos")

    def test_avisos_solo_los_propios(self):
        self.notificar(usuarios=[self.ana.pk, self.beto.pk])
        self.notificar(usuarios=[self.ana.pk])
        propios = acciones.ejecutar("automatizaciones.avisos", self.ana, {}).salida
        self.assertEqual((propios["total"], propios["no_leidos"]), (2, 2))
        de_beto = Aviso.objects.get(usuario=self.beto)
        marcados = acciones.ejecutar("automatizaciones.marcar_leido", self.ana,
                                     {"ids": [propios["avisos"][0]["id"], de_beto.pk]}).salida  # fmt: skip
        self.assertEqual(marcados, {"marcados": 1})
        de_beto.refresh_from_db()
        self.assertFalse(de_beto.leido)
        no_leidos = acciones.ejecutar("automatizaciones.avisos", self.ana, {"leidos": False}).salida
        self.assertEqual((no_leidos["total"], no_leidos["no_leidos"]), (1, 1))
        acciones.ejecutar("automatizaciones.marcar_leido", self.ana, {"todos": True})
        self.assertEqual(Aviso.objects.filter(usuario=self.ana, leido=False).count(), 0)
        self.assertEqual(Aviso.objects.filter(usuario=self.beto, leido=False).count(), 1)
        for accion, datos in (("automatizaciones.avisos", {}), ("automatizaciones.marcar_leido", {"todos": True})):
            with self.subTest(accion), self.assertRaises(acciones.SinPermiso):
                acciones.ejecutar(accion, self.captura, datos)
