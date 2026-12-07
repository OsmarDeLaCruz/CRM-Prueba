"""djangom.canal_telegram, lo que sale: texto y medios, 429, 403 por bloqueo, resultados sin certeza y el token fuera de
los logs, de las excepciones y de la base."""

import io
import json
import threading
import traceback
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import httpx
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.utils import timezone

from djangom.bandeja import canales, salida
from djangom.bandeja import servicios as bandeja_servicios
from djangom.bandeja.models import AdjuntoDeMensaje, EstadoEntrega, EventoEntrante, Mensaje
from djangom.canal_telegram import canal, cliente
from djangom.canal_telegram.models import EstadoChat, EstadoDeChat
from tests.telegram_base import AJUSTES, CHAT, PDF, PNG, TOKEN, ApiDoble, Base, archivo, error_api, mensaje

ERROR_403 = "Forbidden: bot was blocked by the user"


class Envio(Base):
    def responder(self, texto="Hola", **campos) -> Mensaje:
        with self.captureOnCommitCallbacks(execute=True):
            m = bandeja_servicios.responder(self.ana, self.conversacion_tg(), texto, **campos)
        m.refresh_from_db()
        return m


class TextoTests(Envio):
    def test_texto_sale_con_el_token_solo_en_la_url_real(self):
        m = self.responder()
        peticion = self.api.peticiones[0]
        self.assertEqual(peticion.url.host, "api.telegram.org")
        self.assertEqual(peticion.url.path, f"/bot{TOKEN}/sendMessage")
        self.assertEqual(self.api.json_de(), {"chat_id": str(CHAT), "text": "Hola"})
        self.assertEqual((m.estado, m.id_externo), (EstadoEntrega.ENVIADO, f"{CHAT}:901"))

    def test_responder_a_un_mensaje_de_este_chat(self):
        self.responder(id_respuesta_a=f"{CHAT}:7")
        self.assertEqual(self.api.json_de()["reply_parameters"], {"message_id": 7, "allow_sending_without_reply": True})

    def test_responder_a_una_edicion_apunta_al_original(self):
        self.responder(id_respuesta_a=f"{CHAT}:7:e1790000060")
        self.assertEqual(self.api.json_de()["reply_parameters"]["message_id"], 7)

    def test_id_de_otro_chat_no_se_manda(self):
        self.responder(id_respuesta_a="999:7")
        self.assertNotIn("reply_parameters", self.api.json_de())

    def test_texto_largo_lo_detiene_la_capacidad(self):
        with self.assertRaises(ValidationError):
            self.responder("x" * 4097)
        self.assertEqual(self.api.peticiones, [])


class MediosTests(Envio):
    def test_nota_de_voz_y_video_salientes_pasan_la_revision(self):
        """Antes se quedaban en `adjuntos.revisar`, aunque el CRM agregara la extensión."""
        ogg = b"OggS\x00\x02" + b"\x00" * 40
        mp4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
        with self.settings(DJANGOM={**AJUSTES, "ADJUNTOS_EXTENSIONES": ["ogg", "mp4"]}):
            self.responder("", archivos=[SimpleUploadedFile("voz.ogg", ogg)])
            self.responder("", archivos=[SimpleUploadedFile("v.mp4", mp4)])
        self.assertEqual(self.api.metodos(), ["sendVoice", "sendVideo"])

    def test_foto_con_pie(self):
        m = self.responder("Mira", archivos=[SimpleUploadedFile("a.png", PNG)])
        self.assertEqual(self.api.metodos(), ["sendPhoto"])
        cuerpo = self.api.peticiones[0].content
        self.assertIn(b'name="photo"; filename="a.png"', cuerpo)
        self.assertIn(b'name="caption"', cuerpo)
        self.assertIn(PNG, cuerpo)
        self.assertEqual(m.estado, EstadoEntrega.ENVIADO)

    def test_documento_con_respuesta(self):
        self.responder("", archivos=[SimpleUploadedFile("c.pdf", PDF)], id_respuesta_a=f"{CHAT}:7")
        self.assertEqual(self.api.metodos(), ["sendDocument"])
        cuerpo = self.api.peticiones[0].content
        self.assertIn(b'name="document"; filename="c.pdf"', cuerpo)
        self.assertIn(b'"message_id": 7', cuerpo)

    def test_pie_de_mas_falla_sin_mandar_y_con_motivo(self):
        m = self.responder("x" * 1025, archivos=[SimpleUploadedFile("a.png", PNG)])
        self.assertEqual(self.api.peticiones, [])
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertIn("1024", m.error)

    def test_tipo_sin_archivo_es_definitivo(self):
        m = salida.crear_saliente(self.conversacion_tg(), tipo="plantilla")
        salida.enviar(m.pk)
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertEqual(self.api.peticiones, [])


class MetodoTests(SimpleTestCase):
    def test_metodo_por_mime(self):
        casos = {
            "image/jpeg": "sendPhoto", "image/png": "sendPhoto", "image/gif": "sendDocument", "image/heic": "sendDocument",
            "video/mp4": "sendVideo", "video/quicktime": "sendDocument", "audio/mpeg": "sendAudio", "audio/mp4": "sendAudio",
            "audio/ogg; codecs=opus": "sendVoice", "audio/wav": "sendDocument", "application/pdf": "sendDocument",
            "": "sendDocument",
        }  # fmt: skip
        for mime, metodo in casos.items():
            with self.subTest(mime=mime):
                self.assertEqual(canal.metodo_de(mime)[0], metodo)


class CapacidadesTests(Base):
    def test_lo_que_el_canal_declara(self):
        c = canales.obtener("telegram").capacidades
        self.assertIsNone(c.ventana_horas)
        self.assertFalse(c.plantillas)
        self.assertFalse(c.iniciar_conversacion)
        self.assertFalse(c.acuses_entrega or c.acuses_lectura)
        self.assertFalse(c.hilos)
        self.assertTrue(c.responder_a)

    def test_el_bot_no_inicia(self):
        with self.assertRaises(canales.CapacidadAusente):
            bandeja_servicios.iniciar(self.ana, self.tg, "123", texto="Hola")
        self.assertEqual(self.api.peticiones, [])

    def test_sin_plantillas(self):
        with self.assertRaises(canales.CapacidadAusente):
            bandeja_servicios.responder(self.ana, self.conversacion_tg(), plantilla={"nombre": "x"})

    def test_sin_ventana_aunque_haga_un_mes_del_ultimo_entrante(self):
        c = self.conversacion_tg()
        c.ultimo_entrante_en = timezone.now() - timedelta(days=30)
        c.save()
        opciones = bandeja_servicios.opciones_de_envio(c)
        self.assertTrue(opciones["ventana"]["abierta"])
        self.assertIsNone(opciones["ventana"]["cierra_en"])


class TopeDeTasaTests(Envio):
    def test_429_espera_lo_que_pide_telegram(self):
        self.api.guion = [error_api(429, "Too Many Requests: retry after 120", retry_after=120)]
        antes = timezone.now()
        m = self.responder()
        self.assertEqual(m.estado, EstadoEntrega.EN_COLA)
        self.assertGreaterEqual(m.proximo_intento, antes + timedelta(seconds=120))
        self.assertIn("retry after", m.error)

    def test_antes_de_la_espera_no_se_vuelve_a_llamar(self):
        self.api.guion = [error_api(429, "Too Many Requests: retry after 120", retry_after=120)]
        m = self.responder()
        self.assertIsNone(salida.enviar(m.pk))
        self.assertEqual(len(self.api.peticiones), 1)

    def test_pasada_la_espera_sale(self):
        self.api.guion = [error_api(429, "Too Many Requests: retry after 1", retry_after=1)]
        m = self.responder()
        Mensaje.objects.filter(pk=m.pk).update(proximo_intento=timezone.now())
        m = salida.enviar(m.pk)
        self.assertEqual((m.estado, m.error), (EstadoEntrega.ENVIADO, ""))

    def test_429_sin_retry_after_igual_reintenta(self):
        self.api.guion = [error_api(429, "Too Many Requests")]
        self.assertEqual(self.responder().estado, EstadoEntrega.EN_COLA)

    def test_429_se_acaba_con_los_intentos(self):
        self.api.guion = [error_api(429, "Too Many Requests", retry_after=1) for _ in range(7)]
        m = self.responder()
        for _ in range(5):
            Mensaje.objects.filter(pk=m.pk).update(proximo_intento=timezone.now())
            m = salida.enviar(m.pk)
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)


class BloqueadoTests(Envio):
    def test_403_por_bloqueo_falla_y_cierra_el_chat(self):
        self.api.guion = [error_api(403, ERROR_403)]
        m = self.responder()
        self.assertEqual((m.estado, m.error), (EstadoEntrega.FALLIDO, ERROR_403))
        fila = EstadoDeChat.objects.get(bandeja=self.tg, chat_id=str(CHAT))
        self.assertEqual((fila.estado, fila.motivo), (EstadoChat.BLOQUEADO, ERROR_403))
        self.assertFalse(bandeja_servicios.opciones_de_envio(self.conversacion_tg())["puede_escribir"])
        with self.assertRaises(ValidationError):
            self.responder("Otra vez")
        self.assertEqual(len(self.api.peticiones), 1)

    def test_403_no_se_reintenta(self):
        self.api.guion = [error_api(403, ERROR_403)]
        m = self.responder()
        self.assertIsNone(m.proximo_intento)
        self.assertIsNone(salida.enviar(m.pk))

    def test_cuenta_desactivada(self):
        self.api.guion = [error_api(403, "Forbidden: user is deactivated")]
        self.responder()
        self.assertEqual(EstadoDeChat.objects.get(bandeja=self.tg).estado, EstadoChat.DESACTIVADO)

    def test_otro_403_no_inventa_un_bloqueo(self):
        self.api.guion = [error_api(403, "Forbidden: bot can't initiate conversation with a user")]
        m = self.responder()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertFalse(EstadoDeChat.objects.exists())

    def test_volver_a_escribir_reabre_tras_un_403(self):
        self.api.guion = [error_api(403, ERROR_403)]
        self.responder()
        futuro = int((timezone.now() + timedelta(seconds=30)).timestamp())
        self.webhook(self.update(valor=mensaje(fecha=futuro, text="Ya te desbloqueé")))
        self.assertEqual(EstadoDeChat.objects.get(bandeja=self.tg).estado, EstadoChat.ACTIVO)
        self.assertEqual(self.responder("Qué bueno").estado, EstadoEntrega.ENVIADO)


class ResultadosTests(Envio):
    def test_sin_conectar_se_reintenta(self):
        self.api.guion = [httpx.ConnectError("sin red")]
        m = self.responder()
        self.assertEqual(m.estado, EstadoEntrega.EN_COLA)
        self.assertIsNotNone(m.proximo_intento)

    def test_5xx_se_reintenta(self):
        self.api.guion = [httpx.Response(502, text="<html>Bad Gateway</html>")]
        self.assertEqual(self.responder().estado, EstadoEntrega.EN_COLA)

    def test_cortado_tras_conectar_no_se_repite_solo(self):
        """Sin llave de idempotencia, repetir podría duplicar: lo decide una persona."""
        self.api.guion = [httpx.ReadTimeout("se acabó el tiempo")]
        m = self.responder()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertIn("No se sabe si llegó", m.error)
        self.assertIsNone(salida.enviar(m.pk))
        self.assertEqual(len(self.api.peticiones), 1)

    def test_200_ilegible_tampoco(self):
        self.api.guion = [httpx.Response(200, text="esto no es json")]
        self.assertIn("No se sabe si llegó", self.responder().error)

    def test_una_persona_si_puede_reintentar_lo_incierto(self):
        self.api.guion = [httpx.ReadTimeout("se acabó el tiempo")]
        m = self.responder()
        with self.captureOnCommitCallbacks(execute=True):
            bandeja_servicios.reintentar(self.ana, m)
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.ENVIADO)
        self.assertEqual(len(self.api.peticiones), 2)

    def test_proceso_muerto_a_media_llamada_no_se_repite_solo(self):
        m = salida.crear_saliente(self.conversacion_tg(), cuerpo="Hola")
        Mensaje.objects.filter(pk=m.pk).update(intentos=1, enviando_desde=timezone.now() - timedelta(minutes=10))
        m = salida.enviar(m.pk)
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertIn("No se sabe si llegó", m.error)
        self.assertEqual(self.api.peticiones, [])

    def test_400_es_definitivo(self):
        self.api.guion = [error_api(400, "Bad Request: chat not found")]
        m = self.responder()
        self.assertEqual((m.estado, m.error), (EstadoEntrega.FALLIDO, "Bad Request: chat not found"))
        self.assertFalse(EstadoDeChat.objects.exists())

    def test_401_es_definitivo(self):
        self.api.guion = [error_api(401, "Unauthorized")]
        self.assertEqual(self.responder().estado, EstadoEntrega.FALLIDO)

    def test_sin_token_es_definitivo_y_no_llama(self):
        self.tg.credencial = "sin_token"
        self.tg.save()
        m = self.responder()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertIn("token", m.error)
        self.assertEqual(self.api.peticiones, [])


class TokenAusenteTests(Envio):
    """Cada falla lleva a propósito la URL con el token en su mensaje, como la llevaría httpx."""

    FALLAS = [httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout, httpx.RemoteProtocolError,
              httpx.ReadError, httpx.ProxyError, httpx.TooManyRedirects, httpx.UnsupportedProtocol]  # fmt: skip

    def assertSinToken(self, *textos):
        for texto in textos:
            self.assertNotIn(TOKEN, str(texto))
            self.assertNotIn(TOKEN.split(":")[1], str(texto))

    def test_excepciones_de_httpx_salen_limpias_y_sin_encadenar(self):
        for clase in self.FALLAS:
            with self.subTest(clase=clase.__name__):
                self.api.guion = [lambda r, c=clase: c(f"fallo en {r.url}")]
                with self.assertRaises(cliente.ErrorTelegram) as atrapado:
                    cliente.Cliente(TOKEN).llamar("getMe")
                error = atrapado.exception
                self.assertIsNone(error.__cause__)
                self.assertIsNone(error.__context__)
                self.assertIn(clase.__name__, str(error))
                self.assertSinToken(str(error), repr(error), "".join(traceback.format_exception(error)))

    def test_descarga_que_falla_sale_limpia(self):
        self.api.guion = [lambda r: httpx.ReadError(f"fallo en {r.url}")]
        with self.assertRaises(cliente.ErrorTelegram) as atrapado:
            cliente.Cliente(TOKEN).descargar("photos/file_1.jpg")
        self.assertIsNone(atrapado.exception.__context__)
        self.assertSinToken(str(atrapado.exception))

    def test_descripcion_de_la_api_con_el_token_se_limpia(self):
        self.api.guion = [error_api(400, f"Bad Request: algo con {TOKEN}")]
        with self.assertRaises(cliente.ErrorTelegram) as atrapado:
            cliente.Cliente(TOKEN).llamar("getMe")
        self.assertSinToken(str(atrapado.exception))

    def test_el_log_de_httpx_no_lleva_el_token(self):
        """httpx escribe la URL completa a nivel INFO. Esta es la trampa: se comprueba que el registro existe y va limpio."""
        with self.assertLogs(level="DEBUG") as registro:
            self.responder()
            cliente.Cliente(TOKEN).llamar("getMe")
            self.api.archivos["F"] = ("photos/f.png", PNG)
            cliente.Cliente(TOKEN).descargar("photos/f.png")
        texto = "\n".join(registro.output)
        self.assertIn("api.telegram.org", texto)
        self.assertIn(cliente.MARCA, texto)
        self.assertSinToken(texto)

    def test_todo_el_recorrido_de_fallas_deja_limpios_log_y_base(self):
        self.api.archivos["D1"] = ("documents/file_2.pdf", PDF)
        self.api.guion = [lambda r: httpx.ConnectError(f"fallo en {r.url}")]
        with self.assertLogs(level="DEBUG") as registro:
            uno = self.responder()
            self.api.guion = [lambda r: httpx.ReadTimeout(f"fallo en {r.url}")]
            dos = self.responder("Otra")
            self.api.guion = [lambda r: httpx.ConnectError(f"fallo en {r.url}")]
            self.webhook(self.update(valor=mensaje(document=archivo("D1", file_name="c.pdf"))))
            self.webhook(self.update(valor=mensaje(mid=11, document=archivo("D1", file_name="d.pdf"))))
        self.assertSinToken("\n".join(registro.output))
        self.assertSinToken(uno.error, dos.error)
        for fila in AdjuntoDeMensaje.objects.all():
            self.assertSinToken(fila.error, fila.url_externa, fila.id_externo)
            self.assertEqual(fila.url_externa, "")
        for evento in EventoEntrante.objects.all():
            self.assertSinToken(bytes(evento.crudo).decode(), evento.error)

    def test_la_ruta_del_archivo_no_se_guarda(self):
        self.api.archivos["D1"] = ("documents/ruta_secreta.pdf", PDF)
        self.webhook(self.update(valor=mensaje(document=archivo("D1", file_name="c.pdf"))))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertNotIn("ruta_secreta", f"{fila.url_externa}{fila.error}{fila.id_externo}")
        self.assertEqual(len(self.api.peticiones), 2)
        self.assertEqual(self.api.peticiones[1].url.path, f"/file/bot{TOKEN}/documents/ruta_secreta.pdf")

    def test_no_sigue_redirecciones_con_el_token(self):
        self.api.guion = [httpx.Response(302, headers={"Location": "https://otro.ejemplo/robar"})]
        with self.assertRaises(cliente.ErrorTelegram):
            cliente.Cliente(TOKEN).llamar("getMe")
        self.assertEqual(len(self.api.peticiones), 1)


class DobleTests(SimpleTestCase):
    def test_el_transporte_real_se_arma_sin_red(self):
        """Lo único que los dobles reemplazan es `_red`: sin parche sale un transporte de httpx."""
        self.assertIsInstance(cliente._red(), httpx.HTTPTransport)

    def test_el_doble_ve_el_token_y_el_objeto_de_httpx_no(self):
        api = ApiDoble()
        visto_por_el_cliente = []

        def guardar(request):
            visto_por_el_cliente.append(str(request.url))

        with mock.patch("djangom.canal_telegram.cliente._red", lambda: httpx.MockTransport(api)):
            http = cliente.Cliente(TOKEN)._http()
            http.event_hooks["request"].append(guardar)
            http.post(f"/bot{cliente.MARCA}/getMe")
            http.close()
        self.assertIn(cliente.MARCA, visto_por_el_cliente[0])
        self.assertNotIn(TOKEN, visto_por_el_cliente[0])
        self.assertIn(TOKEN, str(api.peticiones[0].url))


class _Manejador(BaseHTTPRequestHandler):
    def _responder(self, cuerpo: bytes):
        self.send_response(200)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_POST(self):
        recibido = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.vistas.append((self.path, recibido))
        self._responder(json.dumps({"ok": True, "result": {"message_id": 5}}).encode())

    def do_GET(self):
        self.server.vistas.append((self.path, b""))
        self._responder(b"contenido")

    def log_message(self, *args):
        pass


class TransporteRealTests(SimpleTestCase):
    """Sin red hacia afuera: un servidor HTTP en 127.0.0.1, para que el transporte de verdad de httpx lleve el token, el
    cuerpo en flujo y las fallas de socket, que `MockTransport` no pasa por httpcore."""

    def setUp(self):
        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), _Manejador)
        self.servidor.vistas = []
        hilo = threading.Thread(target=self.servidor.serve_forever, daemon=True)
        hilo.start()
        self.addCleanup(hilo.join)
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)
        puerto = self.servidor.server_address[1]
        parche = mock.patch.object(cliente, "API", f"http://127.0.0.1:{puerto}")
        parche.start()
        self.addCleanup(parche.stop)

    def test_json_multipart_y_descarga_llevan_el_token_solo_en_el_socket(self):
        with self.assertLogs(level="DEBUG") as registro:
            api = cliente.Cliente(TOKEN)
            api.llamar("sendMessage", cuerpo={"chat_id": "1", "text": "Hola"})
            api.llamar("sendPhoto", data={"chat_id": "1"}, files={"photo": ("a.png", io.BytesIO(PNG), "image/png")})
            self.assertEqual(api.descargar("photos/f.png"), b"contenido")
        rutas = [ruta for ruta, _ in self.servidor.vistas]
        self.assertEqual(rutas, [f"/bot{TOKEN}/sendMessage", f"/bot{TOKEN}/sendPhoto", f"/file/bot{TOKEN}/photos/f.png"])
        self.assertEqual(json.loads(self.servidor.vistas[0][1]), {"chat_id": "1", "text": "Hola"})
        self.assertIn(PNG, self.servidor.vistas[1][1])
        texto = "\n".join(registro.output)
        self.assertIn(cliente.MARCA, texto)
        self.assertNotIn(TOKEN, texto)

    def test_puerto_cerrado_es_falla_sin_enviar_y_sin_token(self):
        with mock.patch.object(cliente, "API", "http://127.0.0.1:1"), self.assertRaises(cliente.ErrorTelegram) as atrapado:
            cliente.Cliente(TOKEN).llamar("getMe")
        error = atrapado.exception
        self.assertTrue(error.de_red)
        self.assertFalse(error.sin_certeza)
        self.assertIsNone(error.__context__)
        self.assertNotIn(TOKEN, "".join(traceback.format_exception(error)))
