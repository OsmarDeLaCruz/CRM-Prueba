"""djangom.canal_messenger punta a punta: webhook firmado, bandeja real y Graph con un doble HTTP. Sin red."""

import base64
import json
from datetime import timedelta
from unittest import mock

import httpx
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Evento
from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import puente_bot, salida
from djangom.bandeja.models import (
    AdjuntoDeMensaje,
    Bandeja,
    Conversacion,
    Direccion,
    EstadoAdjunto,
    EstadoEntrega,
    IdentidadDeCanal,
    Mensaje,
    TipoMensaje,
)
from djangom.canal_messenger import acciones as acciones_ms
from djangom.canal_messenger import hilos, plantillas
from djangom.canal_messenger import servicios as servicios_ms
from djangom.canal_messenger.models import HiloMessenger, PlantillaMessenger
from djangom.meta import tokens
from djangom.meta.models import CuentaMeta, EstadoCuenta, EstadoEvento, EventoMeta
from tests.meta_base import TOKEN, BaseMeta, ajustes, error_graph, firma, fixture

PAGINA = "1909458034523498"
PSID = "2348927398743287"
ENVIAR = f"{PAGINA}/messages"
ACEPTADO = {"recipient_id": PSID, "message_id": "m_saliente"}
URL_PNG = "https://scontent.xx.fbcdn.net/v/t1/foto.png"
URL_PDF = "https://cdn.fbsbx.com/v/t59/ficha%20tecnica.pdf"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82")  # fmt: skip
ARCHIVO = {"nombre": "foto.png", "contenido": base64.b64encode(PNG).decode()}
CONTRATO = {
    "canal_messenger.conectar": ("configuracion", "bandeja.administrar"),
    "canal_messenger.enviar_plantilla": ("escribe", "bandeja.editar"),
    "canal_messenger.estado": ("lee", "bandeja.ver"),
    "canal_messenger.plantillas": ("lee", "bandeja.ver"),
    "canal_messenger.redescargar_adjunto": ("escribe", "bandeja.editar"),
    "canal_messenger.responder_como_persona": ("escribe", "bandeja.editar"),
    "canal_messenger.revisar_hilo": ("escribe", "bandeja.editar"),
    "canal_messenger.sincronizar_plantillas": ("configuracion", "bandeja.administrar"),
    "canal_messenger.suscribir": ("configuracion", "bandeja.administrar"),
}


def de(nombre: str) -> dict:
    return fixture(f"messenger_{nombre}")


def con_hora(payload: dict, cuando) -> dict:
    """Pone el reloj del evento y de sus marcas: los fixtures traen uno fijo."""
    milis = int(cuando.timestamp() * 1000)
    for entrada in payload["entry"]:
        for evento in entrada.get("messaging", []) + entrada.get("standby", []):
            if "timestamp" in evento:
                evento["timestamp"] = milis
            for llave in ("delivery", "read"):
                if llave in evento:
                    evento[llave]["watermark"] = milis
    return payload


class Base(BaseMeta):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.pagina = Bandeja.objects.create(nombre="Messenger", canal="messenger", credencial="pagina",
                                            config={"page_id": PAGINA, "agente_humano": True})  # fmt: skip
        cls.pagina.agentes.add(cls.ana, cls.lector)

    def setUp(self):
        super().setUp()
        self.cuenta_pagina = CuentaMeta.objects.create(clave="pagina", nombre="Página", tipo="messenger", id_externo=PAGINA,
                                                       token_cifrado=tokens.cifrar(TOKEN))  # fmt: skip

    def conversacion(self, horas=1) -> Conversacion:
        identidad, _ = IdentidadDeCanal.objects.get_or_create(bandeja=self.pagina, id_externo=PSID)
        conversacion, _ = Conversacion.objects.update_or_create(identidad=identidad, hilo_externo="", defaults={
            "bandeja": self.pagina, "ultimo_entrante_en": timezone.now() - timedelta(hours=horas),
        })  # fmt: skip
        return conversacion

    def correr(self, nombre, usuario, datos, via="mcp"):
        with self.captureOnCommitCallbacks(execute=True):
            return acciones.ejecutar(nombre, usuario, datos, via=via)

    def responder(self, conversacion, texto="Hola", usuario=None, **datos):
        return self.correr("bandeja.responder", usuario or self.ana, {"id": conversacion.pk, "texto": texto, **datos})

    def como_persona(self, conversacion, via="web", texto="Te respondo", **datos):
        return self.correr("canal_messenger.responder_como_persona", self.ana,
                           {"id": conversacion.pk, "texto": texto, **datos}, via=via)  # fmt: skip

    def cuerpo_enviado(self) -> dict:
        return json.loads(self.graph.a(ENVIAR)[-1].content)

    def sincronizar(self):
        self.graph.al("GET", f"{PAGINA}/message_templates", httpx.Response(200, json=de("lista_plantillas")))
        return plantillas.sincronizar(self.pagina)


class WebhookTests(Base):
    def test_sin_firma_o_con_firma_mala_no_entra(self):
        self.assertEqual(self.postear(de("texto"), sin_firma=True).status_code, 401)
        self.assertEqual(self.postear(de("texto"), firma_http="sha256=00").status_code, 401)
        cuerpo = json.dumps(de("texto")).encode()
        self.assertEqual(self.postear(cuerpo, firma_http=firma(cuerpo, "otro-secreto")).status_code, 401)
        self.assertFalse(EventoMeta.objects.exists())
        self.assertFalse(Mensaje.objects.exists())

    def test_se_enruta_por_object_page(self):
        self.assertEqual(self.postear(de("texto")).status_code, 200)
        evento = EventoMeta.objects.get()
        self.assertEqual((evento.objeto, evento.estado), ("page", EstadoEvento.ENRUTADO))

    def test_texto_entra_contaminado_con_la_identidad_por_psid(self):
        self.postear(de("texto"))
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.direccion, mensaje.tipo, mensaje.bandeja), (Direccion.ENTRANTE, TipoMensaje.TEXTO, self.pagina))
        self.assertEqual(mensaje.id_externo, "m_entrante_1")
        self.assertTrue(mensaje.contaminado)
        self.assertEqual(mensaje.conversacion.identidad.id_externo, PSID)
        self.assertEqual(mensaje.momento.timestamp(), 1793850000)
        evento = Evento.objects.get(nombre="bandeja.mensaje_recibido")
        self.assertTrue(evento.datos["contaminado"])

    def test_duplicado_identico_y_mismo_mensaje_en_otro_lote(self):
        self.postear(de("texto"))
        self.postear(de("texto"))
        self.assertEqual(EventoMeta.objects.count(), 1)
        otro_lote = de("texto")
        otro_lote["entry"][0]["time"] = 1
        self.assertEqual(self.postear(otro_lote).status_code, 200)
        self.assertEqual(EventoMeta.objects.count(), 2)
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(Conversacion.objects.get().sin_leer, 1)

    def test_pagina_sin_bandeja_espera_y_entra_al_conectar(self):
        Bandeja.objects.filter(pk=self.pagina.pk).update(config={}, credencial="")
        self.postear(de("texto"))
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.SIN_DESTINO)
        self.correr("canal_messenger.conectar", self.jefe, {"id": self.pagina.pk, "page_id": PAGINA, "cuenta": "pagina"})
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.ENRUTADO)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_otra_pagina_del_lote_no_entra_a_esta_bandeja(self):
        otra = Bandeja.objects.create(nombre="Otra", canal="messenger", credencial="pagina", config={"page_id": "222"})
        payload = de("texto")
        segunda = json.loads(json.dumps(payload["entry"][0]))
        segunda["id"] = "222"
        segunda["messaging"][0]["message"]["mid"] = "m_otra"
        payload["entry"].append(segunda)
        self.postear(payload)
        self.assertEqual(Mensaje.objects.get(bandeja=self.pagina).id_externo, "m_entrante_1")
        self.assertEqual(Mensaje.objects.get(bandeja=otra).id_externo, "m_otra")

    def test_cita_postback_y_enlace_compartido(self):
        self.postear(de("respuesta_citada"))
        self.assertEqual(Mensaje.objects.get(id_externo="m_cita").id_respuesta_a, "m_previo")
        self.postear(de("postback"))
        boton = Mensaje.objects.get(id_externo="m_boton")
        self.assertEqual(boton.cuerpo, "Empezar")
        self.assertIsNotNone(boton.conversacion.ultimo_entrante_en)
        self.postear(de("compartido"))
        compartido = Mensaje.objects.get(id_externo="m_comp")
        self.assertEqual((compartido.tipo, compartido.cuerpo), (TipoMensaje.TEXTO, "Un enlace https://example.com/x"))
        self.assertFalse(AdjuntoDeMensaje.objects.exists())

    def test_admin_text_no_es_un_mensaje(self):
        self.postear(de("admin_text"))
        self.assertFalse(Mensaje.objects.exists())


class MediosEntrantesTests(Base):
    def test_imagen_se_baja_al_recibir_sin_mandar_el_token(self):
        self.graph.al("GET", URL_PNG, httpx.Response(200, content=PNG, headers={"Content-Type": "image/png; x=1"}))
        self.postear(de("imagen"))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual((fila.estado, fila.mime), (EstadoAdjunto.LISTO, "image/png"))
        self.assertTrue(fila.adjunto.nombre.endswith(".png"))
        self.assertEqual(fila.mensaje.tipo, TipoMensaje.IMAGEN)
        self.assertNotIn("Authorization", self.graph.a(URL_PNG)[0].headers)

    def test_archivo_toma_su_nombre_del_enlace(self):
        self.graph.al("GET", URL_PDF, httpx.Response(200, content=b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n",
                                                     headers={"Content-Type": "application/octet-stream"}))  # fmt: skip
        self.postear(de("archivo"))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual(fila.nombre, "ficha tecnica.pdf")
        self.assertEqual(fila.estado, EstadoAdjunto.LISTO)
        self.assertEqual(fila.mensaje.tipo, TipoMensaje.DOCUMENTO)

    def test_sticker_se_guarda_como_imagen(self):
        self.graph.al("GET", URL_PNG, httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"}))
        self.postear(de("sticker"))
        self.assertEqual(Mensaje.objects.get().tipo, TipoMensaje.IMAGEN)
        self.assertEqual(AdjuntoDeMensaje.objects.get().estado, EstadoAdjunto.LISTO)

    def test_medio_caducado_queda_fallido_a_la_vista_y_el_mensaje_sobrevive(self):
        self.graph.al("GET", URL_PNG, httpx.Response(404))
        self.postear(de("imagen"))
        fila = AdjuntoDeMensaje.objects.select_related("mensaje__bandeja", "mensaje__conversacion").get()
        self.assertEqual(fila.estado, EstadoAdjunto.PENDIENTE)
        self.assertIn("caducó", fila.error)
        for _ in range(4):
            salida.descargar_uno(fila)
        self.assertEqual(fila.estado, EstadoAdjunto.FALLIDO)
        self.assertEqual(Mensaje.objects.get().id_externo, "m_imagen")
        self.assertEqual(self.graph.a(URL_PNG)[0].url.host, "scontent.xx.fbcdn.net")
        self.graph.al("GET", URL_PNG, httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"}))
        hecho = self.correr("canal_messenger.redescargar_adjunto", self.ana, {"id": fila.pk})
        self.assertEqual(hecho.salida["estado"], EstadoAdjunto.PENDIENTE)
        fila.refresh_from_db()
        self.assertEqual(fila.estado, EstadoAdjunto.LISTO)

    def test_un_host_ajeno_ni_se_toca(self):
        payload = de("imagen")
        payload["entry"][0]["messaging"][0]["message"]["attachments"][0]["payload"]["url"] = "https://malo.example.com/x.png"
        self.graph.al("GET", "https://malo.example.com/x.png", httpx.Response(200, content=PNG))
        self.postear(payload)
        self.assertEqual(AdjuntoDeMensaje.objects.get().estado, EstadoAdjunto.PENDIENTE)
        self.assertEqual(self.graph.a("https://malo.example.com/x.png"), [])


class SalienteTests(Base):
    def test_texto_dentro_de_la_ventana(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        c = self.conversacion()
        self.responder(c, id_respuesta_a="m_previo")
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.estado, mensaje.id_externo), (EstadoEntrega.ENVIADO, "m_saliente"))
        self.assertEqual(self.cuerpo_enviado(), {
            "recipient": {"id": PSID}, "messaging_type": "RESPONSE", "reply_to": {"mid": "m_previo"},
            "message": {"text": "Hola", "metadata": str(mensaje.clave_envio)},
        })  # fmt: skip
        self.assertEqual(self.graph.a(ENVIAR)[0].headers["Authorization"], f"Bearer {TOKEN}")

    def test_medio_saliente_va_en_formulario_con_filedata(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        c = self.conversacion()
        self.responder(c, texto="", archivos=[ARCHIVO])
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.tipo, mensaje.estado), (TipoMensaje.IMAGEN, EstadoEntrega.ENVIADO))
        cuerpo = self.graph.a(ENVIAR)[0].content
        self.assertIn(b'name="filedata"', cuerpo)
        self.assertIn(b'"type": "image"', cuerpo)
        self.assertIn(str(mensaje.clave_envio).encode(), cuerpo)

    def test_texto_junto_a_un_archivo_falla_con_motivo_y_sin_llamar(self):
        c = self.conversacion()
        self.responder(c, texto="Mira", archivos=[ARCHIVO])
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("junto a un archivo", mensaje.error)
        self.assertEqual(self.graph.peticiones, [])

    def test_429_vuelve_a_la_cola_con_la_espera_de_meta(self):
        self.graph.al("POST", ENVIAR, httpx.Response(429, headers={"Retry-After": "900"}, json={"error": {"code": 613}}))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.EN_COLA)
        self.assertGreater(mensaje.proximo_intento, timezone.now() + timedelta(seconds=800))
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_5xx_no_se_repite_a_ciegas_y_espera_al_eco(self):
        self.graph.al("POST", ENVIAR, error_graph(500, 1, "falla"))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.EN_COLA)
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)
        self.assertGreater(mensaje.proximo_intento, timezone.now() + timedelta(seconds=100))

    def test_token_invalido_es_definitivo_y_pide_reautorizar(self):
        self.graph.al("POST", ENVIAR, error_graph(401, 190, "token vencido"))
        self.responder(self.conversacion())
        self.assertEqual(Mensaje.objects.get().estado, EstadoEntrega.FALLIDO)
        self.cuenta_pagina.refresh_from_db()
        self.assertEqual(self.cuenta_pagina.estado, EstadoCuenta.REAUTORIZAR)
        self.assertTrue(Evento.objects.filter(nombre=tokens.EVENTO_INVALIDO).exists())
        self.assertNotIn(TOKEN, Mensaje.objects.get().error)

    def test_persona_no_disponible_es_definitivo(self):
        self.graph.al("POST", ENVIAR, error_graph(400, 551, "no disponible"))
        self.responder(self.conversacion())
        self.assertEqual(Mensaje.objects.get().estado, EstadoEntrega.FALLIDO)


class EcosYAcusesTests(Base):
    def enviado(self, momento=None) -> Mensaje:
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        if momento:
            Mensaje.objects.filter(pk=mensaje.pk).update(momento=momento)
        return mensaje

    def test_eco_de_lo_propio_no_duplica(self):
        self.enviado()
        self.postear(de("eco_propio"))
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(Mensaje.objects.get().estado, EstadoEntrega.ENVIADO)

    def test_eco_que_gana_a_la_respuesta_queda_como_acuse(self):
        self.postear(de("eco_propio"))
        self.assertFalse(Mensaje.objects.exists())
        self.enviado()
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(Mensaje.objects.get().estado, EstadoEntrega.ENVIADO)

    def test_eco_liga_el_mensaje_cuyo_proceso_murio_y_ya_no_se_reenvia(self):
        self.graph.al("POST", ENVIAR, error_graph(500, 1, "corte"))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertIsNone(mensaje.id_externo)
        eco = de("eco_propio")
        eco["entry"][0]["messaging"][0]["message"]["metadata"] = str(mensaje.clave_envio)
        self.postear(eco)
        mensaje.refresh_from_db()
        self.assertEqual((mensaje.id_externo, mensaje.estado, mensaje.proximo_intento),
                         ("m_saliente", EstadoEntrega.ENVIADO, None))  # fmt: skip
        Mensaje.objects.filter(pk=mensaje.pk).update(proximo_intento=timezone.now() - timedelta(minutes=1))
        self.assertEqual(salida.enviar(mensaje.pk), None)
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_eco_de_otra_app_queda_como_historia_sin_avisar(self):
        self.postear(de("eco_otra_app"))
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.direccion, mensaje.estado, mensaje.cuerpo),
                         (Direccion.SALIENTE, EstadoEntrega.ENVIADO, "Te atiende Meta Inbox"))  # fmt: skip
        self.assertTrue(mensaje.contaminado)
        self.assertFalse(mensaje.por_bot)
        self.assertEqual(mensaje.conversacion.identidad.id_externo, PSID)
        self.assertEqual(mensaje.conversacion.sin_leer, 0)
        self.assertIsNone(mensaje.conversacion.ultimo_entrante_en)
        self.assertFalse(hilos.ajeno(mensaje.conversacion))
        self.postear(de("eco_otra_app"))
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_entrega_por_mids_o_por_marca_y_leido_por_marca(self):
        hace = timezone.now() - timedelta(minutes=5)
        mensaje = self.enviado(momento=hace)
        self.postear(de("entrega_mids"))
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.ENTREGADO)
        self.postear(con_hora(de("leido"), hace + timedelta(minutes=1)))
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.LEIDO)
        self.postear(con_hora(de("entrega_marca"), hace + timedelta(minutes=2)))
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.LEIDO)

    def test_entrega_solo_con_marca_y_la_marca_no_alcanza_lo_posterior(self):
        hace = timezone.now() - timedelta(minutes=5)
        mensaje = self.enviado(momento=hace)
        self.postear(con_hora(de("entrega_marca"), hace - timedelta(minutes=1)))
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.ENVIADO)
        self.postear(con_hora(de("entrega_marca"), hace + timedelta(minutes=1)))
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.ENTREGADO)


class VentanaTests(Base):
    def test_capacidades_declaran_la_ventana_y_no_iniciar(self):
        opciones = self.correr("bandeja.opciones_de_envio", self.ana, {"id": self.conversacion().pk}).salida
        self.assertEqual(opciones["capacidades"]["ventana_horas"], 24)
        self.assertFalse(opciones["capacidades"]["iniciar_conversacion"])
        self.assertTrue(opciones["puede_escribir"])
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("bandeja.iniciar", self.ana, {"id": self.pagina.pk, "id_externo": PSID, "texto": "Hola"})

    def test_fuera_de_ventana_el_texto_se_rechaza_y_pide_plantilla(self):
        c = self.conversacion(horas=25)
        opciones = self.correr("bandeja.opciones_de_envio", self.ana, {"id": c.pk}).salida
        self.assertFalse(opciones["puede_escribir"])
        self.assertTrue(opciones["ventana"]["requiere_plantilla"])
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ventana"):
            self.responder(c)
        self.assertFalse(Mensaje.objects.exists())
        self.assertEqual(self.graph.peticiones, [])

    def test_lo_que_se_quedo_en_cola_no_sale_si_la_ventana_ya_cerro(self):
        self.graph.al("POST", ENVIAR, httpx.Response(429, headers={"Retry-After": "900"}, json={"error": {"code": 613}}))
        c = self.conversacion()
        self.responder(c)
        Conversacion.objects.filter(pk=c.pk).update(ultimo_entrante_en=timezone.now() - timedelta(hours=25))
        Mensaje.objects.update(proximo_intento=timezone.now() - timedelta(minutes=1))
        mensaje = salida.enviar(Mensaje.objects.get().pk)
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("se cerró", mensaje.error)
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)


class AgenteHumanoTests(Base):
    def test_persona_fuera_de_ventana_y_dentro_del_plazo_sale_etiquetado(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        c = self.conversacion(horas=30)
        hecho = self.como_persona(c)
        mensaje = Mensaje.objects.get(pk=hecho.salida["id"])
        self.assertEqual((mensaje.tipo, mensaje.estado, mensaje.enviado_por), (TipoMensaje.TEXTO, EstadoEntrega.ENVIADO, self.ana))
        cuerpo = self.cuerpo_enviado()
        self.assertEqual((cuerpo["messaging_type"], cuerpo["tag"]), ("MESSAGE_TAG", "HUMAN_AGENT"))
        self.assertEqual(cuerpo["message"]["text"], "Te respondo")
        self.assertTrue(Evento.objects.filter(nombre="canal_messenger.respondida_como_persona").exists())

    def test_bandeja_responder_nunca_etiqueta(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.responder(self.conversacion(horas=30), usuario=self.ana)
        with self.assertRaises(acciones.EntradaInvalida):
            self.responder(self.conversacion(horas=30), plantilla={"etiqueta": "HUMAN_AGENT"})

    def test_ninguna_via_de_agente_puede_aunque_la_cuenta_sea_de_una_persona(self):
        c = self.conversacion(horas=30)
        for via in ("mcp", "rest", "cli", "asistente", "automatizacion"):
            with self.subTest(via=via), self.assertRaisesMessage(acciones.ReglaDeNegocio, "solo para una persona"):
                self.como_persona(c, via=via)
        self.assertFalse(Mensaje.objects.exists())
        self.assertEqual(self.graph.peticiones, [])

    def test_un_bot_con_la_etiqueta_puesta_a_mano_se_rechaza_al_enviar(self):
        c = self.conversacion(horas=30)
        for campos in ({"por_bot": True, "usuario": self.ana}, {"por_bot": False, "usuario": None}):
            with self.captureOnCommitCallbacks(execute=True):
                mensaje = salida.crear_saliente(c, cuerpo="Soy un bot", plantilla={"etiqueta": "HUMAN_AGENT"}, **campos)
            mensaje.refresh_from_db()
            self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
            self.assertIn("no para un bot", mensaje.error)
        self.assertEqual(self.graph.peticiones, [])

    def test_el_bot_por_su_camino_normal_falla_a_la_vista_sin_etiqueta(self):
        c = self.conversacion(horas=30)
        puente_bot._salir(c, "Soy un bot", usuario=None, por_bot=True)
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIsNone(mensaje.plantilla)
        self.assertEqual(self.graph.peticiones, [])

    def test_otra_etiqueta_no_sale(self):
        c = self.conversacion(horas=30)
        with self.captureOnCommitCallbacks(execute=True):
            mensaje = salida.crear_saliente(c, cuerpo="x", usuario=self.ana, plantilla={"etiqueta": "ACCOUNT_UPDATE"})
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertEqual(self.graph.peticiones, [])

    def test_pasados_los_siete_dias_se_rechaza(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "7 días"):
            self.como_persona(self.conversacion(horas=24 * 7 + 1))

    def test_dentro_de_la_ventana_no_hace_falta(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "sigue abierta"):
            self.como_persona(self.conversacion(horas=1))

    def test_sin_el_permiso_declarado_se_rechaza(self):
        Bandeja.objects.filter(pk=self.pagina.pk).update(config={"page_id": PAGINA})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no tiene habilitado"):
            self.como_persona(self.conversacion(horas=30))

    def test_el_plazo_se_revisa_otra_vez_al_salir_de_la_cola(self):
        self.graph.al("POST", ENVIAR, httpx.Response(429, headers={"Retry-After": "900"}, json={"error": {"code": 613}}))
        c = self.conversacion(horas=30)
        self.como_persona(c)
        Conversacion.objects.filter(pk=c.pk).update(ultimo_entrante_en=timezone.now() - timedelta(days=8))
        Mensaje.objects.update(proximo_intento=timezone.now() - timedelta(minutes=1))
        mensaje = salida.enviar(Mensaje.objects.get().pk)
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("7 días", mensaje.error)
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_si_la_persona_volvio_a_escribir_sale_sin_etiqueta(self):
        self.graph.al("POST", ENVIAR, httpx.Response(429, headers={"Retry-After": "900"}, json={"error": {"code": 613}}),
                      httpx.Response(200, json=ACEPTADO))  # fmt: skip
        c = self.conversacion(horas=30)
        self.como_persona(c)
        Conversacion.objects.filter(pk=c.pk).update(ultimo_entrante_en=timezone.now())
        Mensaje.objects.update(proximo_intento=timezone.now() - timedelta(minutes=1))
        salida.enviar(Mensaje.objects.get().pk)
        cuerpo = self.cuerpo_enviado()
        self.assertEqual(cuerpo["messaging_type"], "RESPONSE")
        self.assertNotIn("tag", cuerpo)

    def test_tambien_con_archivo(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        hecho = self.como_persona(self.conversacion(horas=30), texto="", archivos=[ARCHIVO])
        self.assertEqual(Mensaje.objects.get(pk=hecho.salida["id"]).tipo, TipoMensaje.IMAGEN)
        cuerpo = self.graph.a(ENVIAR)[0].content
        self.assertIn(b"HUMAN_AGENT", cuerpo)
        self.assertIn(b'name="filedata"', cuerpo)

    def test_texto_largo_se_rechaza_antes(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.como_persona(self.conversacion(horas=30), texto="x" * 2001)

    def test_estado_lo_dice_sin_abrir_la_puerta_a_un_agente(self):
        c = self.conversacion(horas=30)
        salida_estado = self.correr("canal_messenger.estado", self.lector, {"id": c.pk}).salida
        self.assertFalse(salida_estado["ventana_abierta"])
        self.assertTrue(salida_estado["agente_humano"]["disponible"])
        self.assertTrue(salida_estado["agente_humano"]["solo_personas"])


class HiloDeOtraAppTests(Base):
    def test_standby_se_guarda_sin_avisar_y_marca_el_hilo(self):
        with mock.patch("djangom.bandeja.puente_bot.entregar") as al_bot, mock.patch("djangom.bandeja.push.avisar") as push:
            self.postear(de("standby_texto"))
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.direccion, mensaje.cuerpo), (Direccion.ENTRANTE, "Sigo aquí"))
        self.assertTrue(mensaje.contaminado)
        conversacion = mensaje.conversacion
        self.assertEqual(conversacion.sin_leer, 1)
        self.assertFalse(conversacion.con_bot)
        self.assertTrue(hilos.ajeno(conversacion))
        al_bot.assert_not_called()
        push.assert_not_called()
        self.assertFalse(Evento.objects.filter(nombre="bandeja.mensaje_recibido").exists())
        self.assertTrue(Evento.objects.filter(nombre=hilos.EVENTO).exists())

    def test_standby_duplicado_no_duplica_y_baja_su_medio(self):
        self.graph.al("GET", URL_PNG, httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"}))
        self.postear(de("standby_imagen"))
        otro = de("standby_imagen")
        otro["entry"][0]["time"] = 1
        self.postear(otro)
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(Conversacion.objects.get().sin_leer, 1)
        self.assertEqual(AdjuntoDeMensaje.objects.get().estado, EstadoAdjunto.LISTO)

    def test_con_hilo_ajeno_no_se_pelea_por_ninguna_via(self):
        self.sincronizar()
        c = self.conversacion()
        hilos.marcar(c, es_ajeno=True, app_id="999")
        self.assertFalse(self.correr("bandeja.opciones_de_envio", self.ana, {"id": c.pk}).salida["puede_escribir"])
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.responder(c)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Otra app"):
            self.correr("canal_messenger.enviar_plantilla", self.ana, {"id": c.pk, "nombre": "cita_nombrada",
                                                                       "variables": {"fecha": "lunes"}})  # fmt: skip
        Conversacion.objects.filter(pk=c.pk).update(ultimo_entrante_en=timezone.now() - timedelta(hours=30))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Otra app"):
            self.como_persona(c)
        hecho = self.responder(c, texto="", plantilla={"nombre": "cita_nombrada", "variables": {"fecha": "lunes"}})
        mensaje = Mensaje.objects.get(pk=hecho.salida["id"])
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("Otra app", mensaje.error)
        self.assertEqual(self.graph.a(ENVIAR), [])
        self.assertEqual(self.correr("canal_messenger.estado", self.lector, {"id": c.pk}).salida["hilo"],
                         {"ajeno": True, "app_id": "999"})  # fmt: skip

    def test_lo_que_ya_estaba_en_cola_tampoco_sale(self):
        self.graph.al("POST", ENVIAR, httpx.Response(429, headers={"Retry-After": "900"}, json={"error": {"code": 613}}))
        c = self.conversacion()
        self.responder(c)
        hilos.marcar(c, es_ajeno=True)
        Mensaje.objects.update(proximo_intento=timezone.now() - timedelta(minutes=1))
        self.assertEqual(salida.enviar(Mensaje.objects.get().pk).estado, EstadoEntrega.FALLIDO)
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_traspasos(self):
        c = self.conversacion()
        hace = timezone.now() - timedelta(minutes=5)
        self.postear(con_hora(de("tomado"), hace))
        self.assertEqual(HiloMessenger.objects.get(conversacion=c).app_id, "999")
        self.assertTrue(hilos.ajeno(c))
        self.postear(con_hora(de("pasado_a_mi"), hace + timedelta(minutes=1)))
        self.assertFalse(hilos.ajeno(c))
        self.postear(con_hora(de("tomado"), hace + timedelta(minutes=2)))
        self.assertTrue(hilos.ajeno(c))
        self.postear(con_hora(de("pasado_por_meta_ai"), hace + timedelta(minutes=3)))
        self.assertFalse(hilos.ajeno(c))

    def test_el_metadata_de_la_otra_app_no_se_guarda(self):
        c = self.conversacion()
        self.postear(de("tomado"))
        self.assertTrue(hilos.ajeno(c))
        self.assertFalse(Mensaje.objects.exists())
        datos = Evento.objects.get(nombre=hilos.EVENTO).datos
        self.assertNotIn("nota de la otra app", json.dumps(datos))

    def test_un_traspaso_atrasado_no_regresa_el_estado(self):
        c = self.conversacion()
        hace = timezone.now() - timedelta(minutes=5)
        self.postear(con_hora(de("pasado_a_mi"), hace))
        self.postear(con_hora(de("tomado"), hace + timedelta(minutes=1)))
        self.postear(con_hora(de("pasado_a_mi"), hace - timedelta(minutes=1)))
        self.assertTrue(hilos.ajeno(c))

    def test_un_mensaje_por_el_canal_normal_devuelve_el_hilo(self):
        c = self.conversacion()
        hilos.marcar(c, es_ajeno=True, momento=timezone.now() - timedelta(minutes=5))
        self.postear(con_hora(de("texto"), timezone.now()))
        self.assertFalse(hilos.ajeno(c))

    def test_meta_rechaza_por_meta_ai_y_el_hilo_queda_marcado(self):
        self.graph.al("POST", ENVIAR, error_graph(403, 10, "no", error_subcode=2018300))
        c = self.conversacion()
        self.responder(c)
        self.assertEqual(Mensaje.objects.get().estado, EstadoEntrega.FALLIDO)
        self.assertTrue(hilos.ajeno(c))
        self.assertTrue(Evento.objects.filter(nombre=hilos.EVENTO).exists())

    def test_revisar_hilo_pregunta_a_meta_y_nunca_toma_el_control(self):
        c = self.conversacion()
        ruta = f"{PAGINA}/thread_owner"
        self.graph.al("GET", ruta, httpx.Response(200, json={"data": [{"thread_owner": {"expiration": 1793850000}}]}))
        self.assertEqual(self.correr("canal_messenger.revisar_hilo", self.ana, {"id": c.pk}).salida["ajeno"], True)
        self.assertEqual(self.graph.a(ruta)[0].url.params["recipient"], PSID)
        self.graph.al("GET", ruta, httpx.Response(200, json={"data": [{"thread_owner": {"app_id": 999, "expiration": 1}}]}))
        self.assertEqual(self.correr("canal_messenger.revisar_hilo", self.ana, {"id": c.pk}).salida["app_id"], "999")
        self.graph.al("GET", ruta, httpx.Response(200, json={"data": [{"thread_owner": {"app_id": 123456, "expiration": 1}}]}))
        self.assertFalse(self.correr("canal_messenger.revisar_hilo", self.ana, {"id": c.pk}).salida["ajeno"])
        hilos.marcar(c, es_ajeno=True)
        self.graph.al("GET", ruta, httpx.Response(200, json={"data": []}))
        self.assertFalse(self.correr("canal_messenger.revisar_hilo", self.ana, {"id": c.pk}).salida["ajeno"])
        self.assertFalse([p for p in self.graph.peticiones if "thread_control" in str(p.url)])


class PlantillasTests(Base):
    def test_sincroniza_las_dos_formas_y_solo_deja_utility_aprobada(self):
        self.assertEqual(self.sincronizar(), {"traidas": 4, "eliminadas": 0})
        visibles = self.correr("bandeja.opciones_de_envio", self.ana, {"id": self.conversacion(horas=30).pk}).salida["plantillas"]
        self.assertEqual([p["nombre"] for p in visibles], ["cita_nombrada", "pedido_enviado"])
        self.assertEqual(visibles[1]["variables"]["cuerpo"], ["1", "2"])

    def test_lo_que_ya_no_aparece_queda_eliminado(self):
        self.sincronizar()
        self.graph.al("GET", f"{PAGINA}/message_templates", httpx.Response(200, json={"data": []}))
        self.assertEqual(plantillas.sincronizar(self.pagina)["eliminadas"], 4)
        self.assertFalse(plantillas.enviables(self.pagina).exists())

    def test_fuera_de_ventana_y_de_plazo_sale_una_utility(self):
        self.sincronizar()
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        c = self.conversacion(horas=24 * 30)
        hecho = self.correr("canal_messenger.enviar_plantilla", self.ana, {
            "id": c.pk, "nombre": "pedido_enviado", "variables": {"1": "Ana", "2": "A-9"},
        })  # fmt: skip
        mensaje = Mensaje.objects.get(pk=hecho.salida["id"])
        self.assertEqual((mensaje.tipo, mensaje.estado), (TipoMensaje.PLANTILLA, EstadoEntrega.ENVIADO))
        self.assertEqual(mensaje.cuerpo, "Hola Ana, tu pedido A-9 va en camino.")
        self.assertEqual(self.cuerpo_enviado(), {"recipient": {"id": PSID}, "message": {"template": {
            "name": "pedido_enviado", "language": {"code": "es"},
            "components": [{"type": "body", "parameters": [{"type": "text", "text": "Ana"}, {"type": "text", "text": "A-9"}]}],
        }}})  # fmt: skip

    def test_parametros_nombrados(self):
        self.sincronizar()
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.correr("canal_messenger.enviar_plantilla", self.ana, {"id": self.conversacion(horas=30).pk, "nombre": "cita_nombrada",
                                                                   "variables": {"fecha": "lunes"}})  # fmt: skip
        parametro = self.cuerpo_enviado()["message"]["template"]["components"][0]["parameters"][0]
        self.assertEqual(parametro, {"type": "text", "parameter_name": "fecha", "text": "lunes"})

    def test_rechaza_marketing_rechazada_y_variables_que_no_cuadran(self):
        self.sincronizar()
        c = self.conversacion(horas=30)
        for nombre, variables in (("promo", {}), ("rechazada", {}), ("pedido_enviado", {"1": "Ana"}), ("no_existe", {})):
            with self.subTest(nombre=nombre), self.assertRaises(acciones.ReglaDeNegocio):
                self.correr("canal_messenger.enviar_plantilla", self.ana, {"id": c.pk, "nombre": nombre, "variables": variables})
        self.assertFalse(Mensaje.objects.exists())

    def test_barrido_sincroniza_una_vez_y_sobrevive_sin_permiso(self):
        ruta = f"{PAGINA}/message_templates"
        Bandeja.objects.filter(canal="whatsapp").update(activa=False)
        self.graph.al("GET", ruta, error_graph(403, 200, "falta page_utility_messaging"))
        self.assertEqual(plantillas.barrer(), {"sincronizadas": 0, "fallidas": 1})
        self.graph.al("GET", ruta, httpx.Response(200, json=de("lista_plantillas")))
        self.assertEqual(plantillas.barrer(), {"sincronizadas": 1, "fallidas": 0})
        self.assertEqual(plantillas.barrer(), {"sincronizadas": 0, "fallidas": 0})
        self.assertEqual(PlantillaMessenger.objects.count(), 4)
        self.graph.al("GET", ruta, error_graph(401, 190, "vencido"))
        PlantillaMessenger.objects.all().delete()
        self.assertEqual(plantillas.barrer()["fallidas"], 1)
        self.cuenta_pagina.refresh_from_db()
        self.assertEqual(self.cuenta_pagina.estado, EstadoCuenta.REAUTORIZAR)


class PuntaAPuntaTests(Base):
    def test_una_conversacion_entera_con_bandeja(self):
        self.postear(con_hora(de("texto"), timezone.now() - timedelta(minutes=10)))
        c = Conversacion.objects.get()
        self.assertEqual((c.bandeja, c.sin_leer), (self.pagina, 1))
        self.assertTrue(self.correr("bandeja.opciones_de_envio", self.ana, {"id": c.pk}).salida["puede_escribir"])

        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        hecho = self.responder(c, "Sí, a todo el país")
        saliente = Mensaje.objects.get(pk=hecho.salida["id"])
        c.refresh_from_db()
        self.assertEqual((c.sin_leer, c.asignado_a), (0, self.ana))

        self.postear(con_hora(de("eco_propio"), timezone.now()))
        self.assertEqual(Mensaje.objects.filter(direccion=Direccion.SALIENTE).count(), 1)
        self.postear(de("entrega_mids"))
        saliente.refresh_from_db()
        self.assertEqual(saliente.estado, EstadoEntrega.ENTREGADO)
        self.postear(con_hora(de("leido"), timezone.now() + timedelta(seconds=5)))
        saliente.refresh_from_db()
        self.assertEqual(saliente.estado, EstadoEntrega.LEIDO)

        self.graph.al("GET", URL_PNG, httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"}))
        self.postear(con_hora(de("imagen"), timezone.now()))
        c.refresh_from_db()
        self.assertEqual(c.sin_leer, 1)
        self.assertEqual(adjuntos.adjuntos_de(Mensaje.objects.get(id_externo="m_imagen")).count(), 1)

        Conversacion.objects.filter(pk=c.pk).update(ultimo_entrante_en=timezone.now() - timedelta(hours=30))
        self.graph.al("POST", ENVIAR, httpx.Response(200, json={"recipient_id": PSID, "message_id": "m_etiquetado"}))
        self.como_persona(c, texto="Disculpa la demora")
        self.assertEqual(self.cuerpo_enviado()["tag"], "HUMAN_AGENT")


class ConexionYPermisosTests(Base):
    def test_conectar_valida_y_no_guarda_el_token(self):
        libre = Bandeja.objects.create(nombre="Libre", canal="messenger")
        hecho = self.correr("canal_messenger.conectar", self.jefe, {"id": libre.pk, "page_id": "333", "cuenta": "pagina",
                                                                    "agente_humano": True})  # fmt: skip
        self.assertEqual(hecho.salida["config"], {"page_id": "333", "agente_humano": True})
        self.assertNotIn(TOKEN, json.dumps(hecho.salida))
        self.assertTrue(Evento.objects.filter(nombre="canal_messenger.conectada").exists())
        for datos, texto in (({"id": libre.pk, "page_id": "333", "cuenta": "no-existe"}, "No hay una cuenta"),
                             ({"id": libre.pk, "page_id": PAGINA, "cuenta": "pagina"}, "otra bandeja"),
                             ({"id": self.bandeja.pk, "page_id": "4", "cuenta": "pagina"}, "no es de Messenger")):  # fmt: skip
            with self.subTest(texto=texto), self.assertRaisesMessage(acciones.ReglaDeNegocio, texto):
                self.correr("canal_messenger.conectar", self.jefe, datos)

    def test_conectar_exige_el_id_de_la_app(self):
        libre = Bandeja.objects.create(nombre="Libre", canal="messenger")
        with override_settings(DJANGOM=ajustes(self.graph, META_APP_ID="")), self.assertRaisesMessage(acciones.ReglaDeNegocio, "META_APP_ID"):
            self.correr("canal_messenger.conectar", self.jefe, {"id": libre.pk, "page_id": "333", "cuenta": "pagina"})

    def test_suscribir_pide_los_campos_que_lee_el_canal(self):
        ruta = f"{PAGINA}/subscribed_apps"
        self.graph.al("POST", ruta, httpx.Response(200, json={"success": "true"}))
        self.correr("canal_messenger.suscribir", self.jefe, {"id": self.pagina.pk})
        campos = self.graph.a(ruta)[0].url.params["subscribed_fields"].split(",")
        for campo in ("messages", "message_echoes", "standby", "messaging_handovers"):
            self.assertIn(campo, campos)

    def test_suscribir_con_token_invalido_marca_la_cuenta(self):
        self.graph.al("POST", f"{PAGINA}/subscribed_apps", error_graph(401, 190, "vencido"))
        self.assertFalse(self.correr("canal_messenger.suscribir", self.jefe, {"id": self.pagina.pk}).salida["ok"])
        self.cuenta_pagina.refresh_from_db()
        self.assertEqual(self.cuenta_pagina.estado, EstadoCuenta.REAUTORIZAR)

    def test_revisar_hilo_con_token_invalido_no_cambia_lo_sabido(self):
        c = self.conversacion()
        hilos.marcar(c, es_ajeno=True, app_id="999")
        self.graph.al("GET", f"{PAGINA}/thread_owner", error_graph(401, 190, "vencido"))
        salida_hilo = self.correr("canal_messenger.revisar_hilo", self.ana, {"id": c.pk}).salida
        self.assertEqual((salida_hilo["ok"], salida_hilo["ajeno"], salida_hilo["app_id"]), (False, True, "999"))
        self.assertNotIn(TOKEN, salida_hilo["error"])
        self.cuenta_pagina.refresh_from_db()
        self.assertEqual(self.cuenta_pagina.estado, EstadoCuenta.REAUTORIZAR)

    def test_ping_detecta_token_de_otra_pagina(self):
        self.graph.al("GET", PAGINA, httpx.Response(200, json={"id": PAGINA, "name": "Tienda"}))
        self.assertEqual(self.correr("bandeja.ping", self.jefe, {"id": self.pagina.pk}).salida["ok"], True)
        self.graph.al("GET", PAGINA, httpx.Response(200, json={"id": "777", "name": "Otra"}))
        self.assertEqual(self.correr("bandeja.ping", self.jefe, {"id": self.pagina.pk}).salida["ok"], False)

    def test_permisos_y_alcance(self):
        c = self.conversacion(horas=30)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_messenger.conectar", self.ana, {"id": self.pagina.pk, "page_id": "1", "cuenta": "pagina"})
        with self.assertRaises(acciones.SinPermiso):
            self.como_persona_lector(c)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_messenger.estado", self.ajena, {"id": c.pk})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_messenger.responder_como_persona", self.ajena, {"id": c.pk, "texto": "x"}, via="web")

    def como_persona_lector(self, c):
        return self.correr("canal_messenger.responder_como_persona", self.lector, {"id": c.pk, "texto": "x"}, via="web")

    def test_una_conversacion_de_otro_canal_no_entra(self):
        identidad = IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="x")
        otra = Conversacion.objects.create(bandeja=self.bandeja, identidad=identidad)
        self.bandeja.agentes.add(self.ana)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no es de Messenger"):
            self.correr("canal_messenger.estado", self.ana, {"id": otra.pk})

    def test_lista_de_plantillas_filtra(self):
        self.graph.al("GET", f"{PAGINA}/message_templates", httpx.Response(200, json=de("lista_plantillas")))
        self.correr("canal_messenger.sincronizar_plantillas", self.jefe, {"id": self.pagina.pk})
        salida_lista = self.correr("canal_messenger.plantillas", self.lector, {"id": self.pagina.pk, "estado": "REJECTED"}).salida
        self.assertEqual([p["nombre"] for p in salida_lista["plantillas"]], ["rechazada"])
        self.assertEqual(len(self.correr("canal_messenger.plantillas", self.lector, {"id": self.pagina.pk, "nombre": "promo"}).salida["plantillas"]), 1)


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios_ms, acciones_ms.SIN_ACCION), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("canal_messenger.")}
        self.assertEqual(propias, CONTRATO)

    def test_lo_que_sale_a_meta_se_declara_externo(self):
        for nombre in ("canal_messenger.suscribir", "canal_messenger.revisar_hilo", "canal_messenger.enviar_plantilla",
                       "canal_messenger.responder_como_persona", "canal_messenger.sincronizar_plantillas"):  # fmt: skip
            self.assertTrue(registro.obtener(nombre).externa, nombre)
