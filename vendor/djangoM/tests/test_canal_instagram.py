"""djangom.canal_instagram punta a punta: webhook firmado, bandeja real y Graph con un doble HTTP. Sin red. Los payloads de
`fixtures/instagram` tienen la forma de la documentación oficial; ids y personas son inventados."""

import json
from datetime import timedelta
from pathlib import Path
from unittest import mock

import httpx
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import InMemoryStorage
from django.test import override_settings
from django.utils import timezone

from djangom import acciones
from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import canales, entrada, mantenimiento, salida, servicios
from djangom.bandeja.models import (
    AcuseAdelantado,
    AdjuntoDeMensaje,
    Bandeja,
    Conversacion,
    EstadoAdjunto,
    EstadoEntrega,
    EventoEntrante,
    IdentidadDeCanal,
    Mensaje,
    TipoMensaje,
)
from djangom.canal_instagram import login
from djangom.canal_instagram.canal import CanalInstagram
from djangom.canal_instagram.models import ComentarioInstagram, hilo_de
from djangom.meta import enrutador, tokens
from djangom.meta import mantenimiento as mantenimiento_meta
from djangom.meta.models import CuentaMeta, EstadoCuenta, EstadoEvento, EventoMeta
from tests.meta_base import BaseMeta, error_graph, firma

FIXTURES = Path(__file__).parent / "fixtures" / "instagram"
IG = "17841400000000001"
PERSONA = "5260000000000001"
TOKEN_IG = "IGAAtokendeprueba"
API = "https://graph.instagram.com"
ENVIAR = f"{API}/v26.0/{IG}/messages"
PERFIL = f"{API}/v26.0/{PERSONA}"
ACEPTADO = {"recipient_id": PERSONA, "message_id": "aWdfZG1fc2FsaWVudGU"}
COMENTARIO = "17865799348089039"
CDN = "https://lookaside.fbsbx.com/ig_messaging_cdn/"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82")  # fmt: skip


class StorageFirmado(InMemoryStorage):
    """Con la firma de `S3Storage.url` de django-storages, sin instalarlo."""

    pedidas: list = []

    def url(self, name, parameters=None, expire=None, http_method=None):
        self.pedidas.append((name, expire))
        return f"https://bucket.s3.example/{name}?Expires={expire}&Signature=x"


class StoragePublico(InMemoryStorage):
    def url(self, name):
        return f"https://cdn.example/{name}"


class StorageRuta(InMemoryStorage):
    def url(self, name):
        return f"/media/{name}"


class StorageHttp(InMemoryStorage):
    def url(self, name):
        return f"http://bucket.example/{name}"


class StorageHttpsSinHost(InMemoryStorage):
    def url(self, name):
        return f"https:///{name}"


class StorageSinUrl(InMemoryStorage):
    def url(self, name):
        raise ValueError("This file is not accessible via a URL.")


class StorageNoImplementa(InMemoryStorage):
    def url(self, name):
        raise NotImplementedError


def fixture(nombre: str):
    return json.loads((FIXTURES / f"{nombre}.json").read_text())


class BaseInstagram(BaseMeta):
    AJUSTES_EXTRA = {"CANAL_INSTAGRAM_PERFILES": False, "CANAL_INSTAGRAM_APP_ID": "990602627938098",
                     "CANAL_INSTAGRAM_APP_SECRET": "secreto-de-instagram"}  # fmt: skip

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.ig = Bandeja.objects.create(nombre="Instagram", canal="instagram", credencial="ig-principal",
                                        config={"ig_id": IG, "username": "cuenta.prueba"})  # fmt: skip
        cls.ig.agentes.add(cls.ana, cls.lector)

    def setUp(self):
        super().setUp()
        self.cuenta_ig = CuentaMeta.objects.create(
            clave="ig-principal", nombre="Instagram", tipo="instagram", id_externo=IG, renovacion=login.VIA,
            token_cifrado=tokens.cifrar(TOKEN_IG), expira_en=timezone.now() + timedelta(days=50),
        )  # fmt: skip

    def correr(self, nombre, usuario, datos, via="mcp"):
        with self.captureOnCommitCallbacks(execute=True):
            return acciones.ejecutar(nombre, usuario, datos, via=via)

    def conversacion_dm(self, abierta=True) -> Conversacion:
        identidad, _ = IdentidadDeCanal.objects.get_or_create(bandeja=self.ig, id_externo=PERSONA)
        horas = 1 if abierta else 25
        conversacion, _ = Conversacion.objects.update_or_create(
            identidad=identidad, hilo_externo="",
            defaults={"bandeja": self.ig, "ultimo_entrante_en": timezone.now() - timedelta(hours=horas)},
        )  # fmt: skip
        return conversacion

    def responder(self, conversacion, texto="Hola", **datos):
        return self.correr("bandeja.responder", self.ana, {"id": conversacion.pk, "texto": texto, **datos})

    def comentario(self) -> ComentarioInstagram:
        self.postear(fixture("comentario"))
        comentario = ComentarioInstagram.objects.get(id_externo=COMENTARIO)
        # La fecha del fixture es fija: aquí interesa un comentario de hace poco.
        ComentarioInstagram.objects.filter(pk=comentario.pk).update(comentado_en=timezone.now() - timedelta(days=1))
        comentario.refresh_from_db()
        return comentario

    def en_privado(self, comentario, texto="Te escribo por aquí"):
        return self.correr("canal_instagram.responder_en_privado", self.ana, {"id": comentario.pk, "texto": texto}, via="web")


class WebhookTests(BaseInstagram):
    def test_firma_invalida_o_ausente_no_entra(self):
        self.assertEqual(self.postear(fixture("dm_texto"), firma_http="sha256=mala").status_code, 401)
        self.assertEqual(self.postear(fixture("dm_texto"), sin_firma=True).status_code, 401)
        self.assertFalse(EventoMeta.objects.exists())

    def test_firma_con_el_secreto_propio_de_instagram(self):
        """El panel de Meta le da a Instagram Login otro secreto. Solo entra si el CRM lo declara."""
        cuerpo = json.dumps(fixture("dm_texto")).encode()
        self.assertEqual(self.postear(cuerpo, firma_http=firma(cuerpo, "secreto-de-instagram")).status_code, 401)
        with override_settings(DJANGOM={**settings.DJANGOM, "META_SECRETOS_WEBHOOK": ["secreto-de-instagram"]}):
            self.assertEqual(self.postear(cuerpo, firma_http=firma(cuerpo, "secreto-de-instagram")).status_code, 200)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_texto_entra_contaminado_e_identificado_por_igsid(self):
        self.assertEqual(self.postear(fixture("dm_texto")).status_code, 200)
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.ENRUTADO)
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.cuerpo, mensaje.tipo, mensaje.contaminado), ("Hola, tienen en otro color?", "texto", True))
        self.assertEqual(mensaje.conversacion.identidad.id_externo, PERSONA)
        self.assertEqual(mensaje.conversacion.hilo_externo, "")
        self.assertEqual(mensaje.momento.timestamp(), 1762300000)
        self.assertEqual(mensaje.conversacion.sin_leer, 1)

    def test_duplicado_identico_y_mismo_evento_con_otro_time(self):
        payload = fixture("dm_texto")
        self.postear(payload)
        self.postear(payload)
        self.assertEqual((EventoMeta.objects.count(), Mensaje.objects.count()), (1, 1))
        payload["entry"][0]["time"] = 1
        self.assertEqual(self.postear(payload).status_code, 200)
        self.assertEqual(EventoMeta.objects.count(), 2)
        self.assertEqual(EventoEntrante.objects.count(), 1)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_lote_con_dos_cuentas_va_a_dos_bandejas(self):
        otra = Bandeja.objects.create(nombre="Otra", canal="instagram", credencial="ig-principal", config={"ig_id": "222"})
        payload = fixture("dm_texto")
        segunda = json.loads(json.dumps(payload["entry"][0]))
        segunda["id"] = "222"
        segunda["messaging"][0]["recipient"]["id"] = "222"
        segunda["messaging"][0]["message"]["mid"] = "otro"
        payload["entry"].append(segunda)
        self.postear(payload)
        self.assertEqual({m.bandeja_id for m in Mensaje.objects.all()}, {self.ig.pk, otra.pk})

    def test_cuenta_sin_bandeja_espera_y_entra_al_conectar(self):
        Bandeja.objects.filter(pk=self.ig.pk).update(config={})
        self.postear(fixture("dm_texto"))
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.SIN_DESTINO)
        self.graph.al("GET", f"{API}/v26.0/me", httpx.Response(200, json={"data": [{"user_id": IG, "username": "cuenta.prueba"}]}))
        self.graph.al("POST", f"{API}/v26.0/{IG}/subscribed_apps", httpx.Response(200, json={"success": True}))
        self.correr("canal_instagram.conectar", self.jefe, {"id": self.ig.pk, "cuenta": "ig-principal"})
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertIn("message_echoes", self.graph.peticiones[-1].url.params["subscribed_fields"])

    def test_el_webhook_de_bandeja_verifica_con_la_firma_de_la_app(self):
        """La ruta genérica de la bandeja usa el mismo envoltorio y la misma firma."""
        cuerpo = json.dumps(fixture("dm_texto")).encode()
        url = f"/bandeja/webhook/{self.ig.clave}/"
        self.assertEqual(self.client.post(url, cuerpo, content_type="application/json").status_code, 401)
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(url, cuerpo, content_type="application/json",
                                         headers={"X-Hub-Signature-256": firma(cuerpo)})  # fmt: skip
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_lo_de_otra_cuenta_no_entra_a_esta_bandeja(self):
        self.assertEqual(canales.obtener("instagram").normalizar({"entry": [{"id": "999", "messaging": [{}]}]}, self.ig), [])

    def test_campos_ajenos_y_avisos_sin_mid_no_rompen(self):
        payload = {"object": "instagram", "entry": [
            {"id": IG, "time": 1, "changes": [{"field": "mentions", "value": {"media_id": "1"}}]},
        ]}  # fmt: skip
        self.postear(payload)
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.IGNORADO)
        aviso = fixture("dm_texto")
        aviso["entry"][0]["messaging"][0]["message"] = {"admin_text": "Traspaso", "handoff_reason": "human_requested"}
        self.postear(aviso)
        referido = fixture("dm_texto")
        referido["entry"][0]["messaging"][0].pop("message")
        referido["entry"][0]["messaging"][0]["referral"] = {"ref": "x", "source": "y", "type": "OPEN_THREAD"}
        self.postear(referido)
        self.assertFalse(Mensaje.objects.exists())

    def test_mensaje_de_prueba_a_si_mismo_se_ignora(self):
        payload = fixture("dm_eco")
        payload["entry"][0]["messaging"][0]["recipient"]["id"] = IG
        payload["entry"][0]["messaging"][0]["message"]["is_self"] = True
        self.postear(payload)
        self.assertFalse(Mensaje.objects.exists())

    def test_no_soportado_queda_visible(self):
        payload = fixture("dm_texto")
        payload["entry"][0]["messaging"][0]["message"] = {"mid": "x", "is_unsupported": True}
        self.postear(payload)
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.tipo, TipoMensaje.OTRO)
        self.assertIn("no deja leer", mensaje.cuerpo)

    def test_reaccion_y_quitar_reaccion(self):
        self.postear(fixture("dm_reaccion"))
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.tipo, mensaje.cuerpo, mensaje.id_respuesta_a), ("otro", "❤️", "aWdfZG1fZWNvMQ"))
        quitar = fixture("dm_reaccion")
        quitar["entry"][0]["messaging"][0]["timestamp"] += 1
        quitar["entry"][0]["messaging"][0]["reaction"] = {"mid": "aWdfZG1fZWNvMQ", "action": "unreact"}
        self.postear(quitar)
        self.assertEqual(Mensaje.objects.order_by("pk").last().cuerpo, "[Quitó su reacción]")

    def test_postback_llega_como_texto(self):
        self.postear(fixture("dm_postback"))
        self.assertEqual(Mensaje.objects.get().cuerpo, "Ver precios")

    def test_compartido_una_sola_linea_y_sin_descargar(self):
        self.postear(fixture("dm_compartido"))
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.tipo, TipoMensaje.OTRO)
        self.assertEqual(mensaje.cuerpo.count("[Publicación compartida]"), 1)
        self.assertFalse(AdjuntoDeMensaje.objects.exists())

    def test_edicion_cambia_el_texto_y_num_edit_cero_no(self):
        self.postear(fixture("dm_texto"))
        cero = fixture("dm_editado")
        cero["entry"][0]["messaging"][0]["message_edit"]["num_edit"] = 0
        self.postear(cero)
        self.assertEqual(Mensaje.objects.get().cuerpo, "Hola, tienen en otro color?")
        self.postear(fixture("dm_editado"))
        self.assertEqual(Mensaje.objects.get().cuerpo, "Hola, tienen en azul?")

    def test_edicion_o_borrado_sin_mensaje_conocido_no_crean_nada(self):
        self.postear(fixture("dm_editado"))
        self.postear(fixture("dm_borrado"))
        self.assertFalse(Mensaje.objects.exists())

    def test_edicion_sin_mid_no_toca_los_salientes_en_cola(self):
        conversacion = self.conversacion_dm()
        Mensaje.objects.create(bandeja=self.ig, conversacion=conversacion, direccion="saliente", cuerpo="Intacto", estado="en_cola")
        payload = fixture("dm_editado")
        payload["entry"][0]["messaging"][0]["message_edit"].pop("mid")
        self.postear(payload)
        self.assertEqual(Mensaje.objects.get().cuerpo, "Intacto")

    def test_borrado_deja_de_leerse(self):
        self.postear(fixture("dm_texto"))
        self.postear(fixture("dm_borrado"))
        self.assertIn("borró", Mensaje.objects.get().cuerpo)

    def test_perfil_se_pide_al_primer_dm_y_una_falla_no_toca_el_mensaje(self):
        with override_settings(DJANGOM={**settings.DJANGOM, "CANAL_INSTAGRAM_PERFILES": True}):
            self.graph.al("GET", PERFIL, error_graph(400, 100, "User consent is required"))
            self.postear(fixture("dm_texto"))
            self.assertEqual(Mensaje.objects.count(), 1)
            self.assertEqual(IdentidadDeCanal.objects.get(id_externo=PERSONA).nombre_visible, "")
            otro = fixture("dm_texto")
            otro["entry"][0]["messaging"][0]["message"]["mid"] = "segundo"
            self.graph.al("GET", PERFIL, httpx.Response(200, json={"name": "Persona de Prueba", "username": "persona.prueba"}))
            self.postear(otro)
            self.assertEqual(IdentidadDeCanal.objects.get(id_externo=PERSONA).nombre_visible, "Persona de Prueba")
            self.assertEqual(self.graph.a(PERFIL)[-1].url.params["fields"], "name,username")


class MediosTests(BaseInstagram):
    def preparar(self, *pasos):
        self.graph.al("GET", CDN, *(pasos or [httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"})]))

    def test_se_baja_al_recibir_sin_token_y_con_su_extension(self):
        self.preparar()
        self.postear(fixture("dm_imagen"))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual((fila.estado, fila.mime), (EstadoAdjunto.LISTO, "image/png"))
        self.assertEqual(fila.mensaje.tipo, TipoMensaje.IMAGEN)
        self.assertTrue(fila.adjunto.nombre.endswith(".png"))
        self.assertNotIn("authorization", self.graph.a(CDN)[0].headers)

    def test_medio_caducado_queda_con_motivo_y_el_mensaje_entra(self):
        self.preparar(httpx.Response(404))
        self.postear(fixture("dm_imagen"))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(fila.estado, EstadoAdjunto.PENDIENTE)
        self.assertIn("caducó", fila.error)
        with override_settings(DJANGOM={**settings.DJANGOM, "BANDEJA_ADJUNTO_INTENTOS": 2}):
            salida.descargar_adjuntos(fila.mensaje_id)
        fila.refresh_from_db()
        self.assertEqual(fila.estado, EstadoAdjunto.FALLIDO)

    def test_403_de_firma_vencida_tambien_queda_visible(self):
        self.preparar(httpx.Response(403))
        self.postear(fixture("dm_imagen"))
        self.assertNotEqual(AdjuntoDeMensaje.objects.get().error, "")
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_url_fuera_de_meta_no_se_baja(self):
        payload = fixture("dm_imagen")
        payload["entry"][0]["messaging"][0]["message"]["attachments"][0]["payload"]["url"] = "https://evil.example/x.png"
        self.postear(payload)
        self.assertIn("no es de Meta", AdjuntoDeMensaje.objects.get().error)

    def test_contenido_que_no_es_lo_que_dice_se_rechaza_sin_reintentar(self):
        self.preparar(httpx.Response(200, content=b"no es imagen", headers={"Content-Type": "image/png"}))
        self.postear(fixture("dm_imagen"))
        self.assertEqual(AdjuntoDeMensaje.objects.get().estado, EstadoAdjunto.RECHAZADO)

    def test_mencion_en_historia_es_directa_y_se_baja(self):
        self.preparar()
        self.postear(fixture("dm_mencion_historia"))
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.tipo, TipoMensaje.OTRO)
        self.assertIn("mencionó", mensaje.cuerpo)
        self.assertEqual(mensaje.adjuntos.get().estado, EstadoAdjunto.LISTO)

    def test_respuesta_a_historia_guarda_a_cual(self):
        self.preparar()
        self.postear(fixture("dm_respuesta_historia"))
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.cuerpo, mensaje.id_respuesta_a), ("Me encanta", "18000000000000003"))
        self.assertEqual(mensaje.adjuntos.count(), 1)


class EcoYEstadosTests(BaseInstagram):
    def test_eco_de_lo_ya_enviado_no_duplica(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json={"recipient_id": PERSONA, "message_id": "aWdfZG1fZWNvMQ"}))
        self.responder(self.conversacion_dm(), "Respuesta del negocio")
        self.postear(fixture("dm_eco"))
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.id_externo, mensaje.estado), ("aWdfZG1fZWNvMQ", EstadoEntrega.ENVIADO))

    def test_eco_que_le_gana_a_la_respuesta_del_post_no_duplica(self):
        def eco_durante_el_post(_):
            self.postear(fixture("dm_eco"))
            return httpx.Response(200, json={"recipient_id": PERSONA, "message_id": "aWdfZG1fZWNvMQ"})

        self.graph.handler = eco_durante_el_post
        self.responder(self.conversacion_dm(), "Respuesta del negocio")
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.id_externo, mensaje.estado), ("aWdfZG1fZWNvMQ", EstadoEntrega.ENVIADO))

    def test_eco_alterado_durante_el_post_no_deja_fallido_lo_que_salio(self):
        """Meta puede devolver otro contenido en el eco: sin esto, el id de la respuesta chocaría con el de un «ajeno»."""

        def eco_durante_el_post(_):
            payload = fixture("dm_eco")
            payload["entry"][0]["messaging"][0]["message"]["text"] = "Otro texto, con enlace"
            self.postear(payload)
            return httpx.Response(200, json={"recipient_id": PERSONA, "message_id": "aWdfZG1fZWNvMQ"})

        self.graph.handler = eco_durante_el_post
        self.responder(self.conversacion_dm(), "Respuesta del negocio")
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.id_externo, mensaje.estado, mensaje.cuerpo),
                         ("aWdfZG1fZWNvMQ", EstadoEntrega.ENVIADO, "Respuesta del negocio"))  # fmt: skip

    def test_eco_tras_5xx_ambiguo_evita_el_reenvio(self):
        self.graph.al("POST", ENVIAR, httpx.Response(500, json={}))
        self.responder(self.conversacion_dm(), "Respuesta del negocio")
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.EN_COLA)
        self.assertGreater(mensaje.proximo_intento, timezone.now() + timedelta(seconds=100))
        self.postear(fixture("dm_eco"))
        mensaje.refresh_from_db()
        self.assertEqual((mensaje.estado, mensaje.id_externo), (EstadoEntrega.ENVIADO, "aWdfZG1fZWNvMQ"))
        with self.captureOnCommitCallbacks(execute=True):
            mantenimiento.barrer(ahora=timezone.now() + timedelta(hours=1))
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_lo_escrito_desde_la_app_de_instagram_se_conserva_sin_abrir_ventana(self):
        self.postear(fixture("dm_eco"))
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.direccion, mensaje.estado), ("saliente", EstadoEntrega.ENVIADO))
        self.assertEqual(mensaje.conversacion.identidad.id_externo, PERSONA)
        self.assertEqual((mensaje.conversacion.sin_leer, mensaje.conversacion.ultimo_entrante_en), (0, None))
        self.assertTrue(mensaje.contaminado)
        self.postear(fixture("dm_eco"))
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_eco_con_medio_desde_la_app_se_baja(self):
        self.graph.al("GET", CDN, httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"}))
        payload = fixture("dm_eco")
        payload["entry"][0]["messaging"][0]["message"].pop("text")
        payload["entry"][0]["messaging"][0]["message"]["attachments"] = [{"type": "image", "payload": {"url": f"{CDN}?a=1"}}]
        self.postear(payload)
        self.assertEqual(Mensaje.objects.get().adjuntos.get().estado, EstadoAdjunto.LISTO)

    def test_no_empata_con_lo_que_sigue_sin_intento(self):
        conversacion = self.conversacion_dm()
        Mensaje.objects.create(bandeja=self.ig, conversacion=conversacion, direccion="saliente", estado="en_cola",
                               cuerpo="Respuesta del negocio", proximo_intento=timezone.now() + timedelta(hours=1))  # fmt: skip
        self.postear(fixture("dm_eco"))
        self.assertEqual(Mensaje.objects.count(), 2)
        self.assertEqual(Mensaje.objects.filter(estado="en_cola").count(), 1)

    def test_leido_avanza_y_no_retrocede(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json={"recipient_id": PERSONA, "message_id": "aWdfZG1fZWNvMQ"}))
        self.responder(self.conversacion_dm())
        self.postear(fixture("dm_leido"))
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.LEIDO)
        self.postear(fixture("dm_eco"))
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.LEIDO)

    def test_leido_que_le_gana_a_la_respuesta_se_aplica_despues(self):
        self.postear(fixture("dm_leido"))
        self.graph.al("POST", ENVIAR, httpx.Response(200, json={"recipient_id": PERSONA, "message_id": "aWdfZG1fZWNvMQ"}))
        self.responder(self.conversacion_dm())
        self.assertEqual(Mensaje.objects.get().estado, EstadoEntrega.LEIDO)

    def test_lo_que_lee_el_negocio_no_es_acuse(self):
        payload = fixture("dm_leido")
        evento = payload["entry"][0]["messaging"][0]
        evento["sender"], evento["recipient"] = evento["recipient"], evento["sender"]
        self.postear(payload)
        self.assertFalse(AcuseAdelantado.objects.exists())


class SalienteTests(BaseInstagram):
    def test_texto_por_igsid_al_host_de_instagram(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.responder(self.conversacion_dm())
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.estado, mensaje.id_externo), (EstadoEntrega.ENVIADO, ACEPTADO["message_id"]))
        peticion = self.graph.peticiones[0]
        self.assertEqual(json.loads(peticion.content), {"recipient": {"id": PERSONA}, "message": {"text": "Hola"}})
        self.assertEqual(peticion.headers["authorization"], f"Bearer {TOKEN_IG}")

    def test_responder_a_un_mensaje_lleva_reply_to(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.responder(self.conversacion_dm(), id_respuesta_a="aWdfZG1fbWlkMQ")
        self.assertEqual(json.loads(self.graph.peticiones[0].content)["reply_to"], {"mid": "aWdfZG1fbWlkMQ"})

    def test_fuera_de_ventana_se_rechaza_sin_ir_a_meta(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ventana"):
            self.responder(self.conversacion_dm(abierta=False))
        self.assertEqual(self.graph.peticiones, [])

    def test_la_ventana_es_capacidad_declarada(self):
        self.assertEqual(CanalInstagram.capacidades.ventana_horas, 24)
        self.assertFalse(CanalInstagram.capacidades.iniciar_conversacion)
        ventana = canales.obtener("instagram").ventana(self.conversacion_dm())
        self.assertTrue(ventana.abierta)
        self.assertFalse(ventana.requiere_plantilla)

    def test_no_se_puede_escribir_primero(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("bandeja.iniciar", self.ana, {"id": self.ig.pk, "id_externo": PERSONA, "texto": "Hola"})

    def test_si_meta_dice_fuera_de_ventana_falla_sin_reintentar(self):
        self.graph.al("POST", ENVIAR, error_graph(400, 10, "(#10) This message is sent outside of allowed window."))
        self.responder(self.conversacion_dm())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("allowed window", mensaje.error)

    def test_429_agotado_queda_en_cola_con_la_espera_de_meta(self):
        self.graph.al("POST", ENVIAR, httpx.Response(429, headers={"Retry-After": "600"}, json={"error": {"code": 4, "message": "tasa"}}))
        self.responder(self.conversacion_dm())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.EN_COLA)
        self.assertGreater(mensaje.proximo_intento, timezone.now() + timedelta(seconds=500))
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_5xx_no_repite_en_el_momento_y_reintenta_vencida_la_espera(self):
        self.graph.al("POST", ENVIAR, httpx.Response(503, json={}), httpx.Response(200, json=ACEPTADO))
        self.responder(self.conversacion_dm())
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.estado, len(self.graph.a(ENVIAR))), (EstadoEntrega.EN_COLA, 1))
        with self.captureOnCommitCallbacks(execute=True):
            Mensaje.objects.filter(pk=mensaje.pk).update(proximo_intento=timezone.now() - timedelta(seconds=1))
            mantenimiento.barrer()
        mensaje.refresh_from_db()
        self.assertEqual((mensaje.estado, len(self.graph.a(ENVIAR))), (EstadoEntrega.ENVIADO, 2))

    def test_corte_a_media_llamada_espera_y_no_repite(self):
        self.graph.al("POST", ENVIAR, httpx.ReadTimeout("corte"))
        self.responder(self.conversacion_dm())
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.estado, len(self.graph.a(ENVIAR))), (EstadoEntrega.EN_COLA, 1))
        self.assertGreater(mensaje.proximo_intento, timezone.now() + timedelta(seconds=100))

    def test_aceptado_sin_id_se_trata_como_ambiguo(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json={"recipient_id": PERSONA}))
        self.responder(self.conversacion_dm())
        self.assertEqual(Mensaje.objects.get().estado, EstadoEntrega.EN_COLA)

    def test_token_vencido_antes_de_llamar_falla_sin_ir_a_meta(self):
        CuentaMeta.objects.filter(pk=self.cuenta_ig.pk).update(expira_en=timezone.now() - timedelta(minutes=1))
        self.responder(self.conversacion_dm())
        self.assertEqual(Mensaje.objects.get().estado, EstadoEntrega.FALLIDO)
        self.assertEqual(self.graph.peticiones, [])
        self.cuenta_ig.refresh_from_db()
        self.assertEqual(self.cuenta_ig.estado, EstadoCuenta.REAUTORIZAR)

    def test_token_revocado_en_meta_falla_y_pide_reautorizar(self):
        self.graph.al("POST", ENVIAR, error_graph(401, 190, f"Token {TOKEN_IG} invalid"))
        self.responder(self.conversacion_dm())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertNotIn(TOKEN_IG, mensaje.error)
        self.cuenta_ig.refresh_from_db()
        self.assertEqual(self.cuenta_ig.estado, EstadoCuenta.REAUTORIZAR)

    def test_texto_de_mas_de_1000_bytes_falla_con_motivo_aunque_quepa_en_caracteres(self):
        self.responder(self.conversacion_dm(), "ñ" * 600)
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("1000 bytes", mensaje.error)
        self.assertEqual(self.graph.peticiones, [])

    def _con_archivo(self, nombre="foto.png", contenido=PNG, texto=""):
        conversacion = self.conversacion_dm()
        with self.captureOnCommitCallbacks(execute=True):
            return servicios.responder(self.ana, conversacion, texto, archivos=[ContentFile(contenido, name=nombre)])

    def _medio_con(self, storage, ajuste=True):
        """Manda una foto con ese storage de doble y ese valor del ajuste. Lo que sea que traigan sale de `adjuntos`."""
        ajustes = {**settings.DJANGOM}
        if ajuste is not None:
            ajustes["CANAL_INSTAGRAM_MEDIOS_URL"] = ajuste
        storages = {**settings.STORAGES, "default": {"BACKEND": f"{__name__}.{storage.__name__}"}}
        with override_settings(DJANGOM=ajustes, STORAGES=storages):
            mensaje = self._con_archivo()
        mensaje.refresh_from_db()
        return mensaje

    def assert_falla_sin_ir_a_meta(self, mensaje, motivo):
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn(motivo, mensaje.error)
        self.assertEqual(self.graph.peticiones, [])

    def test_medio_sin_el_ajuste_falla_antes_de_ir_a_meta_aunque_el_storage_de_url(self):
        for valor in (None, False, 0, -1, "900"):
            with self.subTest(valor=valor):
                self.assert_falla_sin_ir_a_meta(self._medio_con(StorageFirmado, valor), "CANAL_INSTAGRAM_MEDIOS_URL")

    def test_medio_con_storage_que_no_da_https_absoluta_falla_antes_de_ir_a_meta(self):
        for storage in (StorageRuta, StorageHttp, StorageHttpsSinHost, StorageSinUrl, StorageNoImplementa):
            with self.subTest(storage=storage.__name__):
                self.assert_falla_sin_ir_a_meta(self._medio_con(storage), "URL https absoluta")

    def test_medio_firmado_sale_por_la_url_del_storage_con_la_vigencia_por_defecto(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        StorageFirmado.pedidas.clear()
        mensaje = self._medio_con(StorageFirmado)
        self.assertEqual(mensaje.estado, EstadoEntrega.ENVIADO)
        archivo = adjuntos.adjuntos_de(mensaje).first()
        self.assertEqual(StorageFirmado.pedidas, [(archivo.archivo.name, 900)])
        cuerpo = json.loads(self.graph.peticiones[0].content)
        self.assertEqual(cuerpo["message"], {"attachment": {"type": "image", "payload": {
            "url": f"https://bucket.s3.example/{archivo.archivo.name}?Expires=900&Signature=x"}}})  # fmt: skip

    def test_medio_con_vigencia_propia(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        StorageFirmado.pedidas.clear()
        self._medio_con(StorageFirmado, 3600)
        self.assertEqual(StorageFirmado.pedidas[0][1], 3600)

    def test_medio_con_storage_sin_vigencia_usa_la_suya(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        mensaje = self._medio_con(StoragePublico)
        self.assertEqual(mensaje.estado, EstadoEntrega.ENVIADO)
        self.assertIn("https://cdn.example/", json.loads(self.graph.peticiones[0].content)["message"]["attachment"]["payload"]["url"])

    def test_cada_reintento_pide_otra_url(self):
        self.graph.al("POST", ENVIAR, error_graph(500, 2, "Caída"), httpx.Response(200, json=ACEPTADO))
        StorageFirmado.pedidas.clear()
        mensaje = self._medio_con(StorageFirmado)
        self.assertEqual(mensaje.estado, EstadoEntrega.EN_COLA)
        Mensaje.objects.filter(pk=mensaje.pk).update(proximo_intento=timezone.now())
        with override_settings(DJANGOM={**settings.DJANGOM, "CANAL_INSTAGRAM_MEDIOS_URL": True},
                               STORAGES={**settings.STORAGES, "default": {"BACKEND": f"{__name__}.StorageFirmado"}}):  # fmt: skip
            salida.enviar(mensaje.pk)
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.ENVIADO)
        self.assertEqual(len(StorageFirmado.pedidas), 2)

    def test_medio_con_texto_falla_sin_ir_a_meta(self):
        with override_settings(DJANGOM={**settings.DJANGOM, "CANAL_INSTAGRAM_MEDIOS_URL": True}):
            mensaje = self._con_archivo(texto="Mira")
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("texto junto", mensaje.error)
        self.assertEqual(self.graph.peticiones, [])

    def test_cuenta_inexistente_y_bandeja_sin_conectar_fallan_con_motivo(self):
        conversacion = self.conversacion_dm()
        Bandeja.objects.filter(pk=self.ig.pk).update(config={})
        self.responder(conversacion, "uno")
        self.assertIn("ig_id", Mensaje.objects.get(cuerpo="uno").error)
        Bandeja.objects.filter(pk=self.ig.pk).update(credencial="nada")
        self.responder(conversacion, "dos")
        self.assertIn("nada", Mensaje.objects.get(cuerpo="dos").error)

    def test_ping(self):
        self.graph.al("GET", f"{API}/v26.0/me", httpx.Response(200, json={"user_id": IG, "username": "cuenta.prueba"}),
                      httpx.Response(200, json={"user_id": "999", "username": "otra"}), error_graph(401, 190))  # fmt: skip
        canal = canales.obtener("instagram")
        self.assertEqual((canal.ping(self.ig).ok, canal.ping(self.ig).ok), (True, False))
        self.assertFalse(canal.ping(self.ig).ok)
        self.cuenta_ig.refresh_from_db()
        self.assertEqual(self.cuenta_ig.estado, EstadoCuenta.REAUTORIZAR)


class ComentariosTests(BaseInstagram):
    def test_comentario_es_conversacion_distinguible(self):
        self.postear(fixture("dm_texto"))
        comentario = self.comentario()
        mensaje = Mensaje.objects.get(id_externo=hilo_de(COMENTARIO))
        self.assertEqual(mensaje.conversacion.hilo_externo, hilo_de(COMENTARIO))
        self.assertEqual((mensaje.cuerpo, mensaje.contaminado), ("Cuanto cuesta?", True))
        self.assertEqual(Conversacion.objects.filter(identidad__id_externo=PERSONA).count(), 2)
        self.assertEqual(mensaje.conversacion.identidad.nombre_visible, "persona.prueba")
        self.assertEqual((comentario.media_id, comentario.producto, comentario.autor), ("17918195224117851", "REELS", PERSONA))
        self.assertFalse(comentario.en_vivo)

    def test_comentario_repetido_no_duplica(self):
        self.postear(fixture("comentario"))
        payload = fixture("comentario")
        payload["entry"][0]["time"] += 5
        self.postear(payload)
        self.assertEqual((ComentarioInstagram.objects.count(), Mensaje.objects.count()), (1, 1))

    def test_mencion_en_comentario_llega_por_comments_y_se_marca(self):
        """Forma con `comment_id` y `parent_id`, envuelta en arreglo como en los ejemplos de Meta."""
        self.assertEqual(self.postear(fixture("comentario_mencion")).status_code, 200)
        fila = ComentarioInstagram.objects.get()
        self.assertTrue(fila.mencion)
        self.assertEqual(fila.padre_id, COMENTARIO)

    def test_comentario_en_vivo_se_marca(self):
        self.postear(fixture("comentario_vivo"))
        self.assertTrue(ComentarioInstagram.objects.get().en_vivo)

    def test_los_comentarios_de_la_cuenta_misma_y_sin_autor_se_ignoran(self):
        propio = fixture("comentario")
        propio["entry"][0]["changes"][0]["value"]["from"]["id"] = IG
        self.postear(propio)
        sin_autor = fixture("comentario")
        sin_autor["entry"][0]["changes"][0]["value"].pop("from")
        self.postear(sin_autor)
        self.assertFalse(Mensaje.objects.exists())
        self.assertFalse(ComentarioInstagram.objects.exists())

    def test_respuesta_privada_usa_comment_id(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        comentario = self.comentario()
        self.en_privado(comentario)
        cuerpo = json.loads(self.graph.peticiones[0].content)
        self.assertEqual(cuerpo, {"recipient": {"comment_id": COMENTARIO}, "message": {"text": "Te escribo por aquí"}})
        comentario.refresh_from_db()
        self.assertEqual(comentario.respuesta.id_externo, ACEPTADO["message_id"])

    def test_respuesta_privada_repetida_se_rechaza_sin_ir_a_meta(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        comentario = self.comentario()
        self.en_privado(comentario)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ventana"):
            self.en_privado(comentario, "Otra vez")
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_otro_saliente_que_se_cuele_se_detiene_en_el_candado(self):
        """El bot u otro camino pudieron crear un segundo saliente antes de que el primero saliera."""
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        comentario = self.comentario()
        conversacion = Conversacion.objects.get(hilo_externo=hilo_de(COMENTARIO))
        with self.captureOnCommitCallbacks(execute=False):
            uno = salida.crear_saliente(conversacion, cuerpo="Uno")
            dos = salida.crear_saliente(conversacion, cuerpo="Dos")
        salida.enviar(uno.pk)
        salida.enviar(dos.pk)
        uno.refresh_from_db()
        dos.refresh_from_db()
        comentario.refresh_from_db()
        self.assertEqual((uno.estado, dos.estado), (EstadoEntrega.ENVIADO, EstadoEntrega.FALLIDO))
        self.assertIn("una sola", dos.error)
        self.assertEqual(comentario.respuesta_id, uno.pk)
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_fuera_de_los_7_dias(self):
        comentario = self.comentario()
        ComentarioInstagram.objects.filter(pk=comentario.pk).update(comentado_en=timezone.now() - timedelta(days=8))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ventana"):
            self.en_privado(comentario)
        self.assertEqual(self.graph.peticiones, [])

    def test_vence_en_cola_falla_sin_ir_a_meta(self):
        comentario = self.comentario()
        conversacion = Conversacion.objects.get(hilo_externo=hilo_de(COMENTARIO))
        with self.captureOnCommitCallbacks(execute=False):
            mensaje = salida.crear_saliente(conversacion, cuerpo="Tarde")
        ComentarioInstagram.objects.filter(pk=comentario.pk).update(comentado_en=timezone.now() - timedelta(days=8))
        salida.enviar(mensaje.pk)
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("7 días", mensaje.error)
        self.assertEqual(self.graph.peticiones, [])

    def test_rechazo_cierto_suelta_la_respuesta(self):
        self.graph.al("POST", ENVIAR, error_graph(400, 100, "No se pudo"), httpx.Response(200, json=ACEPTADO))
        comentario = self.comentario()
        self.en_privado(comentario)
        comentario.refresh_from_db()
        self.assertIsNone(comentario.respuesta_id)
        self.en_privado(comentario, "Segundo intento")
        comentario.refresh_from_db()
        self.assertEqual(comentario.respuesta.cuerpo, "Segundo intento")

    def test_5xx_ambiguo_no_suelta_y_el_reintento_es_el_mismo_mensaje(self):
        self.graph.al("POST", ENVIAR, httpx.Response(500, json={}), httpx.Response(200, json=ACEPTADO))
        comentario = self.comentario()
        self.en_privado(comentario)
        comentario.refresh_from_db()
        mensaje = comentario.respuesta
        self.assertEqual(mensaje.estado, EstadoEntrega.EN_COLA)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ventana"):
            self.en_privado(comentario, "Otra")
        with self.captureOnCommitCallbacks(execute=True):
            Mensaje.objects.filter(pk=mensaje.pk).update(proximo_intento=timezone.now() - timedelta(seconds=1))
            mantenimiento.barrer()
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.ENVIADO)

    def test_ambiguo_agotado_sigue_tomado_y_solo_se_reintenta_el_mismo(self):
        self.graph.al("POST", ENVIAR, httpx.Response(500, json={}), httpx.Response(200, json=ACEPTADO))
        comentario = self.comentario()
        with override_settings(DJANGOM={**settings.DJANGOM, "BANDEJA_SALIDA_INTENTOS": 1}):
            self.en_privado(comentario)
        comentario.refresh_from_db()
        mensaje = comentario.respuesta
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ventana"):
            self.en_privado(comentario, "Otra")
        self.correr("bandeja.reintentar", self.ana, {"id": mensaje.pk}, via="web")
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.ENVIADO)
        self.assertEqual(len(self.graph.a(ENVIAR)), 2)

    def test_eco_de_la_respuesta_privada_tras_5xx_la_confirma(self):
        self.graph.al("POST", ENVIAR, httpx.Response(500, json={}))
        comentario = self.comentario()
        self.en_privado(comentario, "Respuesta del negocio")
        self.postear(fixture("dm_eco"))
        comentario.refresh_from_db()
        self.assertEqual((comentario.respuesta.estado, comentario.respuesta.id_externo),
                         (EstadoEntrega.ENVIADO, "aWdfZG1fZWNvMQ"))  # fmt: skip
        self.assertEqual(Mensaje.objects.filter(direccion="saliente").count(), 1)

    def test_la_respuesta_privada_no_abre_la_ventana_del_dm(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        comentario = self.comentario()
        self.en_privado(comentario)
        self.assertFalse(Conversacion.objects.filter(hilo_externo="", identidad__id_externo=PERSONA).exists())

    def test_seguimiento_si_la_persona_contesta_va_por_el_dm(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.en_privado(self.comentario())
        payload = fixture("dm_texto")
        payload["entry"][0]["messaging"][0]["timestamp"] = int(timezone.now().timestamp() * 1000)
        self.postear(payload)
        dm = Conversacion.objects.get(hilo_externo="", identidad__id_externo=PERSONA)
        self.responder(dm, "Claro")
        self.assertEqual(json.loads(self.graph.peticiones[-1].content)["recipient"], {"id": PERSONA})

    def test_archivo_en_un_comentario_falla_con_motivo(self):
        with override_settings(DJANGOM={**settings.DJANGOM, "CANAL_INSTAGRAM_MEDIOS_URL": True}):
            self.comentario()
            conversacion = Conversacion.objects.get(hilo_externo=hilo_de(COMENTARIO))
            with self.captureOnCommitCallbacks(execute=True):
                mensaje = servicios.responder(self.ana, conversacion, "", archivos=[ContentFile(PNG, name="foto.png")])
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("solo puede ser texto", mensaje.error)
        self.assertEqual(self.graph.peticiones, [])


class TokenTests(BaseInstagram):
    REFRESH = f"{API}/refresh_access_token"

    def test_barrer_renueva_por_el_almacen_cifrado(self):
        CuentaMeta.objects.filter(pk=self.cuenta_ig.pk).update(expira_en=timezone.now() + timedelta(days=3))
        self.graph.al("GET", self.REFRESH, httpx.Response(200, json={"access_token": "NUEVO", "token_type": "bearer", "expires_in": 5183944}))
        resumen = mantenimiento_meta.barrer()
        self.assertEqual(resumen["tokens"]["renovadas"], 1)
        self.cuenta_ig.refresh_from_db()
        self.assertEqual(tokens.token_de(self.cuenta_ig), "NUEVO")
        self.assertNotIn("NUEVO", self.cuenta_ig.token_cifrado)
        self.assertGreater(self.cuenta_ig.expira_en, timezone.now() + timedelta(days=59))
        peticion = self.graph.a(self.REFRESH)[0]
        self.assertEqual((peticion.url.params["grant_type"], peticion.url.params["access_token"]), ("ig_refresh_token", TOKEN_IG))

    def test_lo_que_no_vence_pronto_no_se_toca(self):
        self.assertEqual(mantenimiento_meta.barrer()["tokens"]["renovadas"], 0)
        self.assertEqual(self.graph.a(self.REFRESH), [])

    def test_vencido_no_se_recupera_y_pide_reautorizar(self):
        CuentaMeta.objects.filter(pk=self.cuenta_ig.pk).update(expira_en=timezone.now() - timedelta(hours=1))
        resumen = mantenimiento_meta.barrer()
        self.assertEqual(resumen["tokens"]["vencidas"], 1)
        self.assertEqual(self.graph.a(self.REFRESH), [])
        self.cuenta_ig.refresh_from_db()
        self.assertEqual(self.cuenta_ig.estado, EstadoCuenta.REAUTORIZAR)

    def test_renovar_con_190_pide_reautorizar(self):
        CuentaMeta.objects.filter(pk=self.cuenta_ig.pk).update(expira_en=timezone.now() + timedelta(days=3))
        self.graph.al("GET", self.REFRESH, error_graph(400, 190, "expirado"))
        self.assertEqual(mantenimiento_meta.barrer()["tokens"]["renovadas"], 0)
        self.cuenta_ig.refresh_from_db()
        self.assertEqual(self.cuenta_ig.estado, EstadoCuenta.REAUTORIZAR)

    def test_renovar_con_otro_error_conserva_el_token_y_reintenta(self):
        """Un token de menos de 24 h, o Meta caído: sigue activo para la siguiente vuelta."""
        CuentaMeta.objects.filter(pk=self.cuenta_ig.pk).update(expira_en=timezone.now() + timedelta(days=3))
        self.graph.al("GET", self.REFRESH, error_graph(400, 100, "demasiado nuevo"))
        mantenimiento_meta.barrer()
        self.cuenta_ig.refresh_from_db()
        self.assertEqual((self.cuenta_ig.estado, tokens.token_de(self.cuenta_ig)), (EstadoCuenta.ACTIVA, TOKEN_IG))
        self.assertIn("demasiado nuevo", self.cuenta_ig.error)

    def test_el_token_en_la_consulta_no_va_a_la_bitacora(self):
        CuentaMeta.objects.filter(pk=self.cuenta_ig.pk).update(expira_en=timezone.now() + timedelta(days=3))
        self.graph.al("GET", self.REFRESH, httpx.Response(200, json={"access_token": "NUEVO", "expires_in": 100}))
        with self.assertLogs("httpx", level="INFO") as registros:
            mantenimiento_meta.barrer()
        self.assertNotIn(TOKEN_IG, " ".join(registros.output))


class PuntaAPuntaTests(BaseInstagram):
    def test_recibe_responde_acusa(self):
        payload = fixture("dm_texto")
        payload["entry"][0]["messaging"][0]["timestamp"] = int(timezone.now().timestamp() * 1000)
        self.postear(payload)
        conversacion = Conversacion.objects.get()
        opciones = self.correr("bandeja.opciones_de_envio", self.ana, {"id": conversacion.pk}).salida
        self.assertTrue(opciones["ventana"]["abierta"])
        self.graph.al("POST", ENVIAR, httpx.Response(200, json={"recipient_id": PERSONA, "message_id": "aWdfZG1fZWNvMQ"}))
        self.responder(conversacion, "Respuesta del negocio")
        self.postear(fixture("dm_eco"))
        self.postear(fixture("dm_leido"))
        salida = Mensaje.objects.get(direccion="saliente")
        self.assertEqual(salida.estado, EstadoEntrega.LEIDO)
        self.assertEqual(Mensaje.objects.count(), 2)
        conversacion.refresh_from_db()
        self.assertEqual((conversacion.sin_leer, conversacion.asignado_a), (0, self.ana))

    def test_evento_fallido_de_enrutar_queda_para_barrer(self):
        with mock.patch("djangom.canal_instagram.ruteo.entrada.recibir", side_effect=RuntimeError("base caída")):
            self.assertEqual(self.postear(fixture("dm_texto")).status_code, 200)
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.PENDIENTE)
        with self.captureOnCommitCallbacks(execute=True):
            EventoMeta.objects.update(proximo_intento=timezone.now())
            mantenimiento_meta.barrer()
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_evento_de_bandeja_que_truena_no_pierde_el_crudo(self):
        with mock.patch("djangom.canal_instagram.normalizar.normalizar", side_effect=RuntimeError("bug")):
            self.postear(fixture("dm_texto"))
        evento = EventoEntrante.objects.get()
        self.assertIsNone(evento.procesado_en)
        self.assertTrue(entrada.procesar(evento.pk))
        self.assertEqual(Mensaje.objects.count(), 1)


class RegistroTests(BaseInstagram):
    def test_canal_objeto_y_renovador_registrados(self):
        self.assertIsInstance(canales.obtener("instagram"), CanalInstagram)
        self.assertIn("instagram", enrutador._objetos)
        self.assertIn(login.VIA, tokens.vias_de_renovacion())
