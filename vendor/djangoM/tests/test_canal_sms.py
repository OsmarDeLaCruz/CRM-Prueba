"""djangom.canal_sms: SMS por Twilio sobre la bandeja (fase 5, en incubación, sin proyecto de origen).

Sin red: la API de Messages se contesta con `httpx.MockTransport`, y los formularios del webhook tienen la forma
documentada por Twilio (MessageSid, From, Body; MessageStatus, ErrorCode). Lo que no se prueba aquí es el servicio real:
ver el reporte del módulo."""

import hashlib
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs, urlencode

import httpx
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.bandeja import canales, salida
from djangom.bandeja.models import (
    Bandeja,
    Conversacion,
    Direccion,
    EstadoEntrega,
    EventoEntrante,
    IdentidadDeCanal,
    Mensaje,
)
from djangom.canal_sms import acciones as acciones_sms
from djangom.canal_sms import cliente, firma, reglas, segmentos, servicios
from djangom.canal_sms.canal import CanalSms
from djangom.canal_sms.models import BajaSms
from tests.bandeja_base import AJUSTES, Base

TOKEN = "token-de-prueba"
ORIGEN = "https://crm.example.com"
AJUSTES_SMS = {
    **AJUSTES,
    "BANDEJA_CREDENCIALES": {"twilio": {"account_sid": "ACprueba", "auth_token": TOKEN}},
    "CANAL_SMS_TOPE_DIARIO": 3,
}
TEL = "523312345678"
DESDE = "+523312345678"
CONTRATO = {
    "canal_sms.bajas": ("lee", "bandeja.ver"),
    "canal_sms.dar_de_baja": ("escribe", "bandeja.editar"),
    "canal_sms.estimar": ("lee", "bandeja.ver"),
    "canal_sms.iniciar": ("escribe", "bandeja.editar"),
    "canal_sms.reactivar": ("escribe", "bandeja.administrar"),
    "canal_sms.uso": ("lee", "bandeja.ver"),
}


class Twilio:
    """API doble: guarda lo que recibió y contesta lo que se le guionó (una respuesta o una excepción por llamada)."""

    def __init__(self, *respuestas):
        self.respuestas = list(respuestas)
        self.llamadas: list[httpx.Request] = []

    def __call__(self, request):
        self.llamadas.append(request)
        paso = (
            self.respuestas.pop(0)
            if self.respuestas
            else httpx.Response(201, json={"sid": f"SM{len(self.llamadas):032d}"})
        )
        if isinstance(paso, Exception):
            raise paso
        return paso

    def campos(self, n=-1) -> dict:
        return {k: v[0] for k, v in parse_qs(self.llamadas[n].content.decode()).items()}

    def instalar(self):
        parche = mock.patch.object(cliente, "_http", lambda: httpx.Client(transport=httpx.MockTransport(self)))
        parche.start()
        return parche


@override_settings(DJANGOM=AJUSTES_SMS)
class Sms(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.sms = Bandeja.objects.create(
            nombre="SMS", canal="sms", credencial="twilio", config={"numero": "+15550001111", "url_publica": ORIGEN}
        )
        cls.sms.agentes.add(cls.ana)

    def setUp(self):
        super().setUp()
        self.api = Twilio()
        self.addCleanup(self.api.instalar().stop)

    def ruta(self, bandeja=None):
        return reverse("djangom_bandeja:webhook", args=[(bandeja or self.sms).clave])

    def twilio(self, params, bandeja=None, url=None, firma_=None):
        """Un POST de Twilio: formulario firmado sobre el URL público. Corre lo que queda al confirmar."""
        ruta = self.ruta(bandeja)
        cuerpo = urlencode(params)
        firmado = firma_ if firma_ is not None else firma.firmar(TOKEN, url or ORIGEN + ruta, params.items())
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(ruta, cuerpo, content_type="application/x-www-form-urlencoded",
                                    headers={"X-Twilio-Signature": firmado})  # fmt: skip

    def entra(self, cuerpo="Hola", sid="SMentra1", desde=DESDE, **extra):
        return self.twilio(
            {"MessageSid": sid, "From": desde, "To": "+15550001111", "Body": cuerpo, "NumMedia": "0", **extra}
        )

    def estado(self, sid, estado, **extra):
        return self.twilio({"MessageSid": sid, "MessageStatus": estado, "To": DESDE, "From": "+15550001111", **extra})

    def conv(self):
        return Conversacion.objects.get(identidad__id_externo=TEL, bandeja=self.sms)

    def mandar(self, texto="Aviso", usuario=None):
        conv = self.conv()
        with self.captureOnCommitCallbacks(execute=True):
            return servicios_bandeja.responder(usuario or self.ana, conv, texto)

    def charla(self):
        self.entra()
        return self.conv()


from djangom.bandeja import servicios as servicios_bandeja  # noqa: E402


class FirmaTests(SimpleTestCase):
    def test_vector_de_la_documentacion_de_twilio(self):
        pares = [("Digits", "1234"), ("To", "+18005551212"), ("From", "+14158675310"), ("Caller", "+14158675310"),
                 ("CallSid", "CA1234567890ABCDE")]  # fmt: skip
        url = "https://example.com/myapp.php?foo=1&bar=2"
        self.assertEqual(firma.firmar("12345", url, pares), "L/OH5YylLD5NRKLltdqwSvS0BnU=")

    def test_con_cuerpo_json_la_firma_cubre_el_url_con_bodysha256(self):
        cuerpo = b'{"a": 1}'
        url = f"{ORIGEN}/x/?bodySHA256={hashlib.sha256(cuerpo).hexdigest()}"
        self.assertTrue(firma.es_valida(TOKEN, url, cuerpo, firma.firmar(TOKEN, url, [])))
        self.assertFalse(firma.es_valida(TOKEN, url, b'{"a": 2}', firma.firmar(TOKEN, url, [])))

    def test_puerto_por_defecto_puesto_o_quitado(self):
        con, sin = "https://crm.example.com:443/w/", "https://crm.example.com/w/"
        self.assertEqual(firma.variantes(sin), [sin, con])
        self.assertEqual(firma.variantes(con), [con, sin])
        self.assertEqual(firma.variantes("https://crm.example.com:8443/w/"), ["https://crm.example.com:8443/w/"])

    def test_sin_token_o_sin_firma_nunca_es_valida(self):
        self.assertFalse(firma.es_valida("", "https://a/", b"", firma.firmar("", "https://a/", [])))
        self.assertFalse(firma.es_valida(TOKEN, "https://a/", b"", ""))


class SegmentosTests(SimpleTestCase):
    def test_casos_dorados(self):
        casos = [
            ("", ("gsm7", 0)), ("a" * 160, ("gsm7", 1)), ("a" * 161, ("gsm7", 2)), ("a" * 306, ("gsm7", 2)),
            ("a" * 307, ("gsm7", 3)), ("€" * 81, ("gsm7", 2)),  # el euro vale dos septetos
            ("ñandú", ("ucs2", 1)), ("á" * 70, ("ucs2", 1)), ("á" * 71, ("ucs2", 2)), ("😀" * 36, ("ucs2", 2)),
        ]  # fmt: skip
        for texto, (codificacion, n) in casos:
            with self.subTest(texto[:12], largo=len(texto)):
                r = segmentos.contar(texto)
                self.assertEqual((r["codificacion"], r["segmentos"]), (codificacion, n))

    def test_capacidades_declaradas(self):
        c = CanalSms.capacidades
        self.assertEqual(
            (c.tipos, c.adjuntos_por_mensaje, c.iniciar_conversacion, c.ventana_horas), ({"texto": 1600}, 0, True, None)
        )
        self.assertFalse(c.admite("imagen"))


class EntradaTests(Sms):
    def test_mensaje_firmado_crea_identidad_por_telefono_normalizado(self):
        # Twilio manda +52 y 10 dígitos; WhatsApp manda 521: aquí el teléfono normalizado es la llave.
        respuesta = self.entra("Hola, soy yo")
        self.assertEqual(respuesta.status_code, 200)
        m = Mensaje.objects.get(id_externo="SMentra1")
        self.assertEqual((m.direccion, m.cuerpo, m.contaminado), (Direccion.ENTRANTE, "Hola, soy yo", True))
        self.assertEqual(m.conversacion.identidad.id_externo, TEL)
        self.entra("Otra vez", sid="SMentra2", desde="+52 33 1234 5678")
        self.assertEqual(IdentidadDeCanal.objects.filter(bandeja=self.sms).count(), 1)

    def test_firma_mala_o_ausente_no_guarda_nada(self):
        for mala in ("AAAA", ""):
            r = self.twilio({"MessageSid": "SMx", "From": DESDE, "Body": "hola"}, firma_=mala)
            self.assertEqual(r.status_code, 401)
        malo = self.twilio({"MessageSid": "SMx", "From": DESDE, "Body": "hola"},
                           url=ORIGEN + self.ruta() + "?otro=1")  # fmt: skip
        self.assertEqual(malo.status_code, 401)
        self.assertFalse(EventoEntrante.objects.exists() or Mensaje.objects.exists())

    def test_cuerpo_alterado_despues_de_firmar_se_rechaza(self):
        ruta, params = self.ruta(), {"MessageSid": "SMx", "From": DESDE, "Body": "hola"}
        buena = firma.firmar(TOKEN, ORIGEN + ruta, params.items())
        r = self.client.post(ruta, urlencode({**params, "Body": "te depositan aquí"}),
                             content_type="application/x-www-form-urlencoded", headers={"X-Twilio-Signature": buena})  # fmt: skip
        self.assertEqual(r.status_code, 401)

    def test_detras_de_proxy_la_firma_cubre_el_url_publico(self):
        params = {"MessageSid": "SMp", "From": DESDE, "Body": "hola"}
        # Django ve http://testserver; Twilio firmó https://crm.example.com. Sin url_publica no empata...
        sin = Bandeja.objects.create(nombre="Sin URL", canal="sms", credencial="twilio", config={"numero": "+1555"})
        self.assertEqual(self.twilio(params, bandeja=sin).status_code, 401)
        # ...y firmando el que ve Django, sí: no hay un proxy que cambie el URL.
        visto = "http://testserver" + self.ruta(sin)
        self.assertEqual(self.twilio(params, bandeja=sin, url=visto).status_code, 200)
        # Con url_publica por bandeja o por ajuste, el público es el que vale.
        sin.config = {"numero": "+1555", "url_publica": "https://otro.example.com/ignorado"}
        sin.save()
        self.assertEqual(self.twilio({**params, "MessageSid": "SMq"}, bandeja=sin, url=visto).status_code, 401)
        con_puerto = "https://otro.example.com:443" + self.ruta(sin)
        self.assertEqual(self.twilio({**params, "MessageSid": "SMq"}, bandeja=sin, url=con_puerto).status_code, 200)
        sin.config = {"numero": "+1555"}
        sin.save()
        with override_settings(DJANGOM={**AJUSTES_SMS, "CANAL_SMS_URL_PUBLICA": "https://ajuste.example.com"}):
            url = "https://ajuste.example.com" + self.ruta(sin)
            self.assertEqual(self.twilio({**params, "MessageSid": "SMr"}, bandeja=sin, url=url).status_code, 200)

    def test_el_query_string_entra_en_la_firma(self):
        ruta, params = self.ruta() + "?k=1", {"MessageSid": "SMk", "From": DESDE, "Body": "hola"}
        buena = firma.firmar(TOKEN, ORIGEN + ruta, params.items())
        r = self.client.post(ruta, urlencode(params), content_type="application/x-www-form-urlencoded",
                             headers={"X-Twilio-Signature": buena})  # fmt: skip
        self.assertEqual(r.status_code, 200)

    def test_reenvio_del_mismo_messagesid_no_duplica(self):
        self.entra(sid="SMdup")
        self.entra(sid="SMdup")
        self.assertEqual(EventoEntrante.objects.filter(bandeja=self.sms).count(), 1)
        self.assertEqual(Mensaje.objects.filter(id_externo="SMdup").count(), 1)
        self.assertEqual(self.conv().sin_leer, 1)

    def test_remitente_que_no_es_telefono_se_ignora(self):
        for desde in ("MiMarca", "whatsapp:+523312345678", ""):
            self.assertEqual(self.entra(desde=desde, sid=f"SM{len(desde)}").status_code, 200)
        self.assertFalse(Mensaje.objects.exists())

    def test_medio_sin_texto_queda_anotado_sin_adjuntos(self):
        self.entra("", NumMedia="1", MediaUrl0="https://api.twilio.com/m/1")
        m = Mensaje.objects.get(id_externo="SMentra1")
        self.assertEqual((m.cuerpo, m.adjuntos.count()), ("[Medio no admitido por este canal]", 0))


class EstadosTests(Sms):
    def enviado(self):
        self.charla()
        return self.mandar()

    def test_estados_solo_avanzan(self):
        m = self.enviado()
        sid = Mensaje.objects.get(pk=m.pk).id_externo
        self.assertTrue(sid.startswith("SM"))
        self.assertEqual(self.estado(sid, "delivered").status_code, 200)
        self.assertEqual(Mensaje.objects.get(pk=m.pk).estado, EstadoEntrega.ENTREGADO)
        self.estado(sid, "sent")  # llega tarde: no regresa
        self.estado(sid, "queued")
        self.estado(sid, "undelivered", ErrorCode="30003")  # un fallido tardío no le gana a un entregado
        self.assertEqual(Mensaje.objects.get(pk=m.pk).estado, EstadoEntrega.ENTREGADO)

    def test_fallido_guarda_el_codigo(self):
        m = self.enviado()
        self.estado(Mensaje.objects.get(pk=m.pk).id_externo, "undelivered", ErrorCode="30003")
        m.refresh_from_db()
        self.assertEqual((m.estado, m.error), (EstadoEntrega.FALLIDO, "Twilio 30003"))

    def test_estado_antes_que_su_mensaje_se_aplica_al_conocerlo(self):
        self.charla()
        self.estado("SMadelantado", "delivered")
        self.api.respuestas = [httpx.Response(201, json={"sid": "SMadelantado"})]
        m = self.mandar()
        self.assertEqual(Mensaje.objects.get(pk=m.pk).estado, EstadoEntrega.ENTREGADO)

    def test_mismo_estado_repetido_es_el_mismo_evento(self):
        m = self.enviado()
        sid = Mensaje.objects.get(pk=m.pk).id_externo
        self.estado(sid, "delivered")
        self.estado(sid, "delivered")
        self.assertEqual(EventoEntrante.objects.filter(id_evento=f"st:{sid}:delivered").count(), 1)


class SalidaTests(Sms):
    def test_envia_con_la_forma_de_la_api(self):
        self.charla()
        self.mandar("Tu pedido salió")
        peticion = self.api.llamadas[0]
        self.assertEqual(str(peticion.url), "https://api.twilio.com/2010-04-01/Accounts/ACprueba/Messages.json")
        self.assertTrue(peticion.headers["Authorization"].startswith("Basic "))
        self.assertEqual(self.api.campos(), {
            "To": DESDE, "Body": "Tu pedido salió", "From": "+15550001111",
            "StatusCallback": ORIGEN + self.ruta(),
        })  # fmt: skip
        m = Mensaje.objects.get(direccion=Direccion.SALIENTE)
        self.assertEqual((m.estado, m.id_externo.startswith("SM")), (EstadoEntrega.ENVIADO, True))

    def test_servicio_de_mensajeria_en_lugar_de_numero(self):
        self.sms.config = {"servicio_mensajeria": "MGabc", "url_publica": ORIGEN}
        self.sms.save()
        self.charla()
        self.mandar()
        campos = self.api.campos()
        self.assertEqual((campos["MessagingServiceSid"], "From" in campos), ("MGabc", False))

    def test_sin_numero_ni_servicio_falla_sin_llamar(self):
        self.sms.config = {"url_publica": ORIGEN}
        self.sms.save()
        self.charla()
        m = self.mandar()
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertEqual(self.api.llamadas, [])

    def test_429_se_reintenta_respetando_retry_after(self):
        self.charla()
        self.api.respuestas = [httpx.Response(429, json={"code": 20429, "message": "Too many requests"},
                                              headers={"Retry-After": "120"})]  # fmt: skip
        m = self.mandar()
        m.refresh_from_db()
        self.assertEqual((m.estado, m.intentos, "20429" in m.error), (EstadoEntrega.EN_COLA, 1, True))
        self.assertGreaterEqual((m.proximo_intento - timezone.now()).total_seconds(), 100)
        Mensaje.objects.filter(pk=m.pk).update(proximo_intento=timezone.now())
        salida.enviar(m.pk)
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.ENVIADO)

    def test_5xx_y_corte_antes_de_conectar_se_reintentan(self):
        self.charla()
        self.api.respuestas = [httpx.Response(503, text="<html>caído</html>"), httpx.ConnectError("sin ruta")]
        m = self.mandar()
        m.refresh_from_db()
        self.assertEqual((m.estado, m.intentos), (EstadoEntrega.EN_COLA, 1))
        self.assertIn("503", m.error)
        Mensaje.objects.filter(pk=m.pk).update(proximo_intento=timezone.now())
        salida.enviar(m.pk)
        m.refresh_from_db()
        self.assertEqual((m.estado, m.intentos), (EstadoEntrega.EN_COLA, 2))
        self.assertIn("ConnectError", m.error)

    def test_sin_respuesta_despues_de_mandar_no_se_reintenta_solo(self):
        self.charla()
        self.api.respuestas = [httpx.ReadTimeout("lento")]
        m = self.mandar()
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertIn("pudo haber salido", m.error)
        self.assertEqual(len(self.api.llamadas), 1)

    def test_error_4xx_es_definitivo_con_el_codigo_de_twilio(self):
        self.charla()
        self.api.respuestas = [httpx.Response(400, json={"code": 21211, "message": "Invalid 'To' Phone Number"})]
        m = self.mandar()
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertIn("21211", m.error)

    def test_credenciales_malas_o_ausentes_no_se_reintentan_y_no_se_filtran(self):
        self.charla()
        self.api.respuestas = [httpx.Response(401, json={"code": 20003, "message": "Authenticate"})]
        m = self.mandar()
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertNotIn(TOKEN, m.error)
        resultado, _ = cliente.enviar({}, {})
        self.assertFalse(resultado.ok or resultado.reintentable)

    def test_respuesta_exitosa_sin_sid_es_fallo_visible(self):
        self.charla()
        self.api.respuestas = [httpx.Response(201, json={})]
        m = self.mandar()
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)

    def test_texto_largo_y_segmentos(self):
        self.charla()
        with self.assertRaises(ValidationError):
            self.mandar("a" * 1601)
        m = self.mandar("ł" * 700)  # 11 segmentos UCS-2: pasa del máximo y cobraría de más
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertIn("segmentos", m.error)
        self.assertEqual(self.api.llamadas, [])

    def test_no_manda_medios(self):
        conv = self.charla()
        opciones = (
            servicios_bandeja.opciones_de_envio(conv) if hasattr(servicios_bandeja, "opciones_de_envio") else None
        )
        if opciones:
            self.assertFalse(opciones["puede_adjuntar"])
        self.assertEqual(canales.obtener("sms").capacidades.adjuntos_por_mensaje, 0)

    def test_ping(self):
        self.api.respuestas = [httpx.Response(200, json={"status": "active"}), httpx.Response(401, json={})]
        canal = canales.obtener("sms")
        self.assertTrue(canal.ping(self.sms).ok)
        self.assertFalse(canal.ping(self.sms).ok)


class BajaTests(Sms):
    def test_stop_da_de_baja_y_no_se_vuelve_a_enviar(self):
        self.entra("hola")
        self.entra(" Stop. ", sid="SMstop")
        self.assertEqual(BajaSms.objects.get(bandeja=self.sms).telefono, TEL)
        self.assertTrue(Mensaje.objects.filter(id_externo="SMstop").exists())  # el STOP también queda a la vista
        with self.assertRaises(ValidationError):
            self.mandar()  # la ventana ya está cerrada: no deja ni encolar
        self.assertEqual(self.api.llamadas, [])
        cola = Mensaje.objects.create(bandeja=self.sms, conversacion=self.conv(), direccion=Direccion.SALIENTE,
                                      cuerpo="x", estado=EstadoEntrega.EN_COLA, proximo_intento=timezone.now())  # fmt: skip
        salida.enviar(cola.pk)
        cola.refresh_from_db()
        self.assertEqual(cola.estado, EstadoEntrega.FALLIDO)
        self.assertIn("STOP", cola.error)
        self.assertEqual(self.api.llamadas, [])

    def test_otras_palabras_y_start(self):
        for i, palabra in enumerate(("UNSUBSCRIBE", "quit", "Cancel", "END", "stopall")):
            BajaSms.objects.all().delete()
            self.entra(palabra, sid=f"SMb{i}")
            self.assertEqual(BajaSms.objects.count(), 1, palabra)
        self.entra("start", sid="SMstart")
        self.assertFalse(BajaSms.objects.exists())

    def test_una_frase_con_stop_no_es_baja(self):
        self.entra("no pares, no es STOP todavía")
        self.assertFalse(BajaSms.objects.exists())

    def test_optouttype_de_twilio_tambien_cuenta(self):
        self.entra("baja por favor", OptOutType="STOP")
        self.assertTrue(BajaSms.objects.exists())

    def test_baja_en_una_bandeja_no_afecta_a_otra(self):
        otra = Bandeja.objects.create(nombre="SMS 2", canal="sms", credencial="twilio", config={"numero": "+1555"})
        BajaSms.objects.create(bandeja=otra, telefono=TEL)
        self.assertFalse(reglas.esta_de_baja(self.sms, TEL))

    def test_rechazo_21610_de_twilio_da_de_baja(self):
        self.charla()
        self.api.respuestas = [httpx.Response(400, json={"code": 21610, "message": "unsubscribed"})]
        m = self.mandar()
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertEqual(BajaSms.objects.get().motivo, "twilio")

    def test_estado_con_error_21610_tambien(self):
        self.charla()
        m = self.mandar()
        self.estado(Mensaje.objects.get(pk=m.pk).id_externo, "undelivered", ErrorCode="21610")
        self.assertTrue(BajaSms.objects.filter(telefono=TEL).exists())

    def test_stop_repetido_no_duplica(self):
        self.entra("stop", sid="SMs1")
        self.entra("stop", sid="SMs2")
        self.assertEqual(BajaSms.objects.count(), 1)


class TopeTests(Sms):
    def test_el_tope_diario_corta_el_envio_y_la_ventana(self):
        self.charla()
        for i in range(3):
            self.mandar(f"Aviso {i}")
        self.assertEqual(len(self.api.llamadas), 3)
        conv = self.conv()
        self.assertTrue(reglas.tope_alcanzado(conv))
        self.assertFalse(canales.obtener("sms").ventana(conv).abierta)
        with self.assertRaises(ValidationError):
            self.mandar("cuarto")
        self.assertEqual(len(self.api.llamadas), 3)

    def test_ultima_barrera_en_enviar_aunque_el_mensaje_ya_estuviera_en_cola(self):
        conv = self.charla()
        for i in range(4):
            Mensaje.objects.create(bandeja=self.sms, conversacion=conv, direccion=Direccion.SALIENTE, cuerpo=str(i),
                                   estado=EstadoEntrega.EN_COLA, proximo_intento=timezone.now())  # fmt: skip
        pks = list(Mensaje.objects.filter(direccion=Direccion.SALIENTE).order_by("pk").values_list("pk", flat=True))
        for pk in pks:
            salida.enviar(pk)
        estados = [Mensaje.objects.get(pk=pk).estado for pk in pks]
        self.assertEqual(estados, ["enviado", "enviado", "enviado", "fallido"])
        self.assertIn("Tope de 3", Mensaje.objects.get(pk=pks[-1]).error)
        self.assertEqual(len(self.api.llamadas), 3)

    def test_los_fallidos_no_cuentan(self):
        conv = self.charla()
        for _ in range(3):
            Mensaje.objects.create(bandeja=self.sms, conversacion=conv, direccion=Direccion.SALIENTE, cuerpo="x",
                                   estado=EstadoEntrega.FALLIDO)  # fmt: skip
        self.assertEqual(reglas.enviados_hoy(conv), 0)

    def test_los_de_ayer_no_cuentan_y_cada_conversacion_tiene_el_suyo(self):
        conv = self.charla()
        for _ in range(3):
            m = Mensaje.objects.create(bandeja=self.sms, conversacion=conv, direccion=Direccion.SALIENTE, cuerpo="x",
                                       estado=EstadoEntrega.ENVIADO)  # fmt: skip
            Mensaje.objects.filter(pk=m.pk).update(creado=timezone.now() - timedelta(days=1, hours=1))
        self.assertFalse(reglas.tope_alcanzado(conv))
        self.entra(sid="SMotro", desde="+523399998888")
        self.assertEqual(reglas.enviados_hoy(Conversacion.objects.get(identidad__id_externo="523399998888")), 0)

    def test_tope_por_bandeja_gana_al_ajuste_y_none_lo_quita(self):
        self.assertEqual(reglas.tope_de(self.sms), 3)
        self.sms.config = {"tope_diario": 1}
        self.assertEqual(reglas.tope_de(self.sms), 1)
        self.sms.config = {"tope_diario": None}
        self.assertIsNone(reglas.tope_de(self.sms))


class AccionesTests(Sms):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def test_paridad_y_contrato(self):
        self.assertEqual(paridad.huecos(servicios, acciones_sms.SIN_ACCION), [])
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("canal_sms.")}
        self.assertEqual(propias, CONTRATO)

    def test_dar_de_baja_y_reactivar_con_evento(self):
        hecho = self.correr("canal_sms.dar_de_baja", self.ana, {"id": self.sms.pk, "telefono": "33 1234 5678"})
        self.assertEqual(hecho.salida["telefono"], TEL)
        self.assertEqual(BajaSms.objects.get().motivo, "manual")
        lista = self.correr("canal_sms.bajas", self.ana, {})
        self.assertEqual([b["telefono"] for b in lista.salida["bajas"]], [TEL])
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_sms.reactivar", self.ana, {"id": self.sms.pk, "telefono": TEL})
        self.assertTrue(
            self.correr("canal_sms.reactivar", self.jefe, {"id": self.sms.pk, "telefono": TEL}).salida["quitada"]
        )
        self.assertFalse(BajaSms.objects.exists())

    def test_lo_ajeno_da_no_encontrado(self):
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_sms.dar_de_baja", self.beto, {"id": self.sms.pk, "telefono": TEL})
        BajaSms.objects.create(bandeja=self.sms, telefono=TEL)
        self.assertEqual(self.correr("canal_sms.bajas", self.beto, {}).salida["bajas"], [])

    def test_bandeja_de_otro_canal_se_rechaza(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_sms.dar_de_baja", self.jefe, {"id": self.bandeja.pk, "telefono": TEL})

    def test_telefono_invalido_se_rechaza(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_sms.dar_de_baja", self.jefe, {"id": self.sms.pk, "telefono": "123"})

    def test_iniciar_normaliza_y_la_respuesta_cae_en_la_misma_conversacion(self):
        with self.captureOnCommitCallbacks(execute=True):
            hecho = self.correr(
                "canal_sms.iniciar", self.ana, {"id": self.sms.pk, "telefono": "+52 (33) 1234-5678", "texto": "Hola"}
            )
        self.assertEqual(Mensaje.objects.get(pk=hecho.salida["id"]).conversacion.identidad.id_externo, TEL)
        self.assertEqual(self.api.campos()["To"], DESDE)
        self.entra("Gracias", sid="SMresp")
        self.assertEqual(Conversacion.objects.filter(bandeja=self.sms).count(), 1)

    def test_bandeja_iniciar_normaliza_el_numero_como_el_webhook(self):
        """Límite de PROJECT_STATUS (`bandeja.iniciar` no normalizaba): el número como lo escribe una persona y la
        respuesta del webhook caen en la misma identidad y conversación."""
        with self.captureOnCommitCallbacks(execute=True):
            m = servicios_bandeja.iniciar(self.ana, self.sms, " +52 33 1234 5678 ", texto="Hola")
        self.assertEqual(m.conversacion.identidad.id_externo, TEL)
        self.entra("Gracias", sid="SMresp")
        self.assertEqual(Conversacion.objects.filter(bandeja=self.sms).count(), 1)
        self.assertEqual(m.conversacion.mensajes.count(), 2)

    def test_bandeja_iniciar_rechaza_un_numero_invalido(self):
        with self.assertRaises(ValidationError) as error:
            servicios_bandeja.iniciar(self.ana, self.sms, "123", texto="Hola")
        self.assertIn("id_externo", error.exception.message_dict)
        self.assertFalse(Conversacion.objects.filter(bandeja=self.sms).exists())

    def test_iniciar_a_un_numero_dado_de_baja_se_rechaza(self):
        BajaSms.objects.create(bandeja=self.sms, telefono=TEL)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no recibir más SMS"):
            self.correr("canal_sms.iniciar", self.ana, {"id": self.sms.pk, "telefono": DESDE, "texto": "Hola"})

    def test_uso_y_estimar(self):
        conv = self.charla()
        self.mandar()
        uso = self.correr("canal_sms.uso", self.ana, {"id": conv.pk}).salida
        self.assertEqual((uso["enviados_hoy"], uso["tope_diario"], uso["puede_enviar"]), (1, 3, True))
        est = self.correr("canal_sms.estimar", self.ana, {"texto": "á" * 71}).salida
        self.assertEqual((est["codificacion"], est["segmentos"]), ("ucs2", 2))
