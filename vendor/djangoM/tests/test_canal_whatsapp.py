"""djangom.canal_whatsapp punta a punta: webhook firmado, bandeja real y Graph con un doble HTTP. Sin red."""

import base64
import json
from datetime import timedelta
from unittest import mock

import httpx
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones
from djangom.acciones.models import Evento
from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import canales, salida, servicios
from djangom.bandeja.models import (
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
from djangom.canal_whatsapp import identidades, plantillas
from djangom.canal_whatsapp.canal import CanalWhatsapp
from djangom.canal_whatsapp.models import PlantillaWhatsapp
from djangom.meta import enrutador
from djangom.meta.models import CuentaMeta, EstadoCuenta, EstadoEvento, EventoMeta
from tests.meta_base import NUMERO, TOKEN, WABA, BaseMeta, ajustes, error_graph, firma, fixture

BSUID = "US.13491208655302741918"
ENVIAR = f"{NUMERO}/messages"
ACEPTADO = {"messaging_product": "whatsapp", "contacts": [{"input": BSUID, "user_id": BSUID}],
            "messages": [{"id": "wamid.SALIENTE", "message_status": "accepted"}]}  # fmt: skip
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82")  # fmt: skip
NOTA_DE_VOZ = b"OggS\x00\x02" + b"\x00" * 40
ENLACE = "https://lookaside.fbsbx.com/whatsapp_business/attachments/"


class Base(BaseMeta):
    def conversacion(self, identidad=BSUID, abierta=True, **campos) -> Conversacion:
        fila, _ = IdentidadDeCanal.objects.get_or_create(bandeja=self.bandeja, id_externo=identidad, defaults=campos)
        ultimo = timezone.now() - timedelta(hours=1) if abierta else timezone.now() - timedelta(hours=25)
        conversacion, _ = Conversacion.objects.update_or_create(
            identidad=fila, hilo_externo="", defaults={"bandeja": self.bandeja, "ultimo_entrante_en": ultimo}
        )
        return conversacion

    def correr(self, nombre, usuario, datos):
        with self.captureOnCommitCallbacks(execute=True):
            return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def responder(self, conversacion, texto="Hola", usuario=None, **datos):
        return self.correr("bandeja.responder", usuario or self.ana, {"id": conversacion.pk, "texto": texto, **datos})

    def sincronizar(self):
        self.graph.al("GET", f"{WABA}/message_templates", httpx.Response(200, json=fixture("lista_plantillas")))
        return plantillas.sincronizar(self.bandeja)

    def preparar_medio(self, media_id="1003383421387256", *pasos):
        self.graph.al("GET", media_id, httpx.Response(200, json={"url": f"{ENLACE}?mid=1", "mime_type": "image/png",
                                                                 "id": media_id, "messaging_product": "whatsapp"}))  # fmt: skip
        self.graph.al("GET", ENLACE, *(pasos or [httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"})]))


class EntranteTests(Base):
    def test_texto_sin_bsuid_con_la_forma_de_la_documentacion(self):
        self.assertEqual(self.postear(fixture("texto_sin_bsuid")).status_code, 200)
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.cuerpo, mensaje.tipo, mensaje.contaminado), ("Does it come in another color?", "texto", True))
        identidad = mensaje.conversacion.identidad
        self.assertEqual((identidad.id_externo, identidad.nombre_visible), ("16505551234", "Persona de Prueba"))
        self.assertEqual(identidad.telefono, "16505551234")
        self.assertEqual(mensaje.momento.timestamp(), 1749416383)
        self.assertEqual(mensaje.conversacion.sin_leer, 1)

    def test_sin_telefono_entra_por_bsuid(self):
        self.postear(fixture("texto_sin_telefono"))
        identidad = Mensaje.objects.get().conversacion.identidad
        self.assertEqual((identidad.id_externo, identidad.telefono), (BSUID, ""))

    def test_sin_telefono_y_sin_nombre_usa_el_nombre_de_usuario(self):
        payload = fixture("texto_sin_telefono")
        payload["entry"][0]["changes"][0]["value"]["contacts"][0]["profile"].pop("name")
        self.postear(payload)
        self.assertEqual(IdentidadDeCanal.objects.get().nombre_visible, "persona.prueba")

    def test_la_identidad_vieja_se_muda_al_bsuid_y_sigue_la_conversacion(self):
        self.postear(fixture("texto_sin_bsuid"))
        self.postear(fixture("texto_con_bsuid"))
        self.assertEqual(IdentidadDeCanal.objects.get().id_externo, BSUID)
        self.assertEqual(Conversacion.objects.count(), 1)
        self.assertEqual(Mensaje.objects.count(), 2)

    def test_luego_sin_telefono_es_la_misma_persona(self):
        self.postear(fixture("texto_con_bsuid"))
        self.postear(fixture("texto_sin_telefono"))
        self.assertEqual(IdentidadDeCanal.objects.count(), 1)
        self.assertEqual(Mensaje.objects.count(), 2)

    def test_un_numero_reciclado_no_se_le_pega_a_otra_persona(self):
        """El BSUID es de la persona: otro BSUID con el mismo teléfono es alguien más."""
        IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="US.111", telefono="16505551234")
        self.postear(fixture("texto_con_bsuid"))
        self.assertEqual(IdentidadDeCanal.objects.count(), 2)
        self.assertTrue(IdentidadDeCanal.objects.filter(id_externo=BSUID).exists())

    def test_dos_identidades_con_el_mismo_telefono_no_se_adivinan(self):
        for id_externo in ("16505551234", "+16505551234"):
            IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo=id_externo)
        self.assertEqual(identidades.resolver(self.bandeja, BSUID, "16505551234"), BSUID)
        self.assertEqual(IdentidadDeCanal.objects.filter(id_externo=BSUID).count(), 0)

    def test_celular_mexicano_521_y_52_son_la_misma_identidad(self):
        IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="+523312345678")
        self.assertEqual(identidades.resolver(self.bandeja, "MX.55", "5213312345678"), "MX.55")
        self.assertEqual(IdentidadDeCanal.objects.get().id_externo, "MX.55")

    def test_cambio_de_bsuid_conserva_identidad_y_conversacion(self):
        self.postear(fixture("texto_con_bsuid"))
        identidad = IdentidadDeCanal.objects.get()
        self.postear(fixture("sistema_cambio_bsuid"))
        identidad.refresh_from_db()
        self.assertEqual((identidad.id_externo, identidad.telefono), ("US.777", "16505559999"))
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertTrue(Evento.objects.filter(nombre=identidades.EVENTO_CAMBIO).exists())

    def test_cambio_de_bsuid_que_ya_existe_no_fusiona(self):
        self.postear(fixture("texto_con_bsuid"))
        IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="US.777")
        self.postear(fixture("sistema_cambio_bsuid"))
        self.assertEqual(IdentidadDeCanal.objects.count(), 2)
        self.assertTrue(IdentidadDeCanal.objects.filter(id_externo=BSUID).exists())

    def test_tipo_no_soportado_queda_visible(self):
        self.postear(fixture("no_soportado"))
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.tipo, TipoMensaje.OTRO)
        self.assertIn("Message type unknown", mensaje.cuerpo)

    def test_duplicado_identico_y_mismo_mensaje_en_otro_lote(self):
        payload = fixture("texto_con_bsuid")
        self.postear(payload)
        self.postear(payload)
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(EventoMeta.objects.count(), 1)
        otro_lote = fixture("texto_con_bsuid")
        otro_lote["entry"][0]["time"] = 1
        otro_lote["entry"][0]["changes"][0]["value"]["contacts"][0]["profile"]["name"] = "Otro lote"
        self.assertEqual(self.postear(otro_lote).status_code, 200)
        self.assertEqual(EventoMeta.objects.count(), 2)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_un_lote_con_dos_numeros_va_a_dos_bandejas(self):
        otra = Bandeja.objects.create(nombre="Otra", canal="whatsapp", credencial="principal",
                                      config={"phone_number_id": "222", "waba_id": WABA})  # fmt: skip
        payload = fixture("texto_con_bsuid")
        segundo = fixture("texto_sin_telefono")["entry"][0]["changes"][0]
        segundo["value"]["metadata"]["phone_number_id"] = "222"
        payload["entry"][0]["changes"].append(segundo)
        self.postear(payload)
        self.assertEqual(Mensaje.objects.filter(bandeja=self.bandeja).count(), 1)
        self.assertEqual(Mensaje.objects.filter(bandeja=otra).count(), 1)

    def test_numero_sin_bandeja_espera_y_entra_al_conectar(self):
        Bandeja.objects.filter(pk=self.bandeja.pk).update(config={}, credencial="")
        self.postear(fixture("texto_con_bsuid"))
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.SIN_DESTINO)
        self.assertEqual(Mensaje.objects.count(), 0)
        self.correr("canal_whatsapp.conectar", self.jefe, {"id": self.bandeja.pk, "phone_number_id": NUMERO,
                                                           "waba_id": WABA, "cuenta": "principal"})  # fmt: skip
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.ENRUTADO)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_el_webhook_de_bandeja_tambien_verifica_con_la_firma_de_la_app(self):
        cuerpo = json.dumps(fixture("texto_con_bsuid")).encode()
        url = reverse("djangom_bandeja:webhook", args=[self.bandeja.clave])
        malo = self.client.post(url, cuerpo, content_type="application/json", headers={"X-Hub-Signature-256": "sha256=no"})
        self.assertEqual(malo.status_code, 401)
        with self.captureOnCommitCallbacks(execute=True):
            bueno = self.client.post(url, cuerpo, content_type="application/json", headers={"X-Hub-Signature-256": firma(cuerpo)})
        self.assertEqual(bueno.status_code, 200)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_lo_de_otro_numero_no_entra_a_esta_bandeja(self):
        payload = fixture("texto_con_bsuid")
        otra = Bandeja.objects.create(nombre="Otra", canal="whatsapp", config={"phone_number_id": "222"})
        self.assertEqual(CanalWhatsapp().normalizar(payload, otra), [])

    def test_un_campo_ajeno_se_ignora(self):
        payload = fixture("texto_con_bsuid")
        payload["entry"][0]["changes"][0]["field"] = "smb_message_echoes"
        self.postear(payload)
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.IGNORADO)
        self.assertEqual(Mensaje.objects.count(), 0)


class MediosEntrantesTests(Base):
    def test_se_baja_al_recibir_con_enlace_recien_pedido(self):
        self.preparar_medio()
        self.postear(fixture("imagen"))
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.tipo, mensaje.cuerpo), (TipoMensaje.IMAGEN, "Mira esto"))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual(fila.estado, EstadoAdjunto.LISTO)
        self.assertEqual(fila.url_externa, "")
        with fila.adjunto.archivo.open("rb") as abierto:
            self.assertEqual(abierto.read(), PNG)
        self.assertEqual(self.graph.a("1003383421387256")[0].url.params["phone_number_id"], NUMERO)
        self.assertEqual(self.graph.a(ENLACE)[0].headers["Authorization"], f"Bearer {TOKEN}")

    def nota_de_voz(self, mime="audio/ogg; codecs=opus", contenido=NOTA_DE_VOZ) -> dict:
        """WhatsApp manda la nota de voz sin `filename`: el nombre lo pone quien la baja."""
        self.preparar_medio("media-voz", httpx.Response(200, content=contenido, headers={"Content-Type": mime}))
        payload = fixture("imagen")
        entrada = payload["entry"][0]["changes"][0]["value"]["messages"][0]
        del entrada["image"]
        entrada.update(type="audio", audio={"mime_type": mime, "sha256": "abc", "id": "media-voz", "voice": True})
        return payload

    def test_nota_de_voz_queda_lista_si_el_crm_agrega_la_extension(self):
        """El nombre no puede salir de `mimetypes`: con Python 3.13 da .oga, y un CRM que agregó «ogg» la rechazaba."""
        payload = self.nota_de_voz()
        with override_settings(DJANGOM=ajustes(self.graph, ADJUNTOS_EXTENSIONES=["ogg"])):
            self.postear(payload)
        self.assertEqual(Mensaje.objects.get().tipo, TipoMensaje.AUDIO)
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual((fila.estado, fila.error, fila.mime), (EstadoAdjunto.LISTO, "", "audio/ogg"))
        self.assertTrue(fila.adjunto.nombre.endswith(".ogg"))
        with fila.adjunto.archivo.open("rb") as abierto:
            self.assertEqual(abierto.read(), NOTA_DE_VOZ)

    def test_audio_amr_sin_nombre_queda_listo(self):
        """`mimetypes` no conoce audio/amr: el archivo se quedaba sin extensión."""
        payload = self.nota_de_voz("audio/amr", b"#!AMR\n\x3c\x91\x17\x16\xbe\x66\x78\x00")
        with override_settings(DJANGOM=ajustes(self.graph, ADJUNTOS_EXTENSIONES=["amr"])):
            self.postear(payload)
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual((fila.estado, fila.mime), (EstadoAdjunto.LISTO, "audio/amr"))

    def test_nota_de_voz_sin_la_extension_queda_rechazada_y_el_mensaje_entra(self):
        self.postear(self.nota_de_voz())
        self.assertEqual(AdjuntoDeMensaje.objects.get().estado, EstadoAdjunto.RECHAZADO)
        self.assertEqual(Mensaje.objects.get().tipo, TipoMensaje.AUDIO)

    def test_html_que_dice_ser_nota_de_voz_queda_rechazado(self):
        payload = self.nota_de_voz(contenido=b"<html><script>alert(1)</script></html>")
        with override_settings(DJANGOM=ajustes(self.graph, ADJUNTOS_EXTENSIONES=["ogg"])):
            self.postear(payload)
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual(fila.estado, EstadoAdjunto.RECHAZADO)
        self.assertIn("página web", fila.error)

    def test_enlace_caducado_pide_otro_una_vez(self):
        self.preparar_medio("1003383421387256", httpx.Response(404),
                            httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"}))  # fmt: skip
        self.postear(fixture("imagen"))
        self.assertEqual(AdjuntoDeMensaje.objects.get().estado, EstadoAdjunto.LISTO)
        self.assertEqual(len(self.graph.a("1003383421387256")), 2)
        self.assertEqual(len(self.graph.a(ENLACE)), 2)

    def test_enlace_que_sigue_caducado_queda_pendiente_y_el_mensaje_entra(self):
        self.preparar_medio("1003383421387256", httpx.Response(404))
        self.postear(fixture("imagen"))
        self.assertEqual(Mensaje.objects.count(), 1)
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual((fila.estado, fila.intentos), (EstadoAdjunto.PENDIENTE, 1))
        self.assertIn("caducó", fila.error)

    def test_token_vencido_al_bajar_pide_reautorizar_y_se_recupera(self):
        self.graph.al("GET", "1003383421387256", error_graph(401, 190))
        self.postear(fixture("imagen"))
        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, EstadoCuenta.REAUTORIZAR)
        fila = AdjuntoDeMensaje.objects.get()
        AdjuntoDeMensaje.objects.filter(pk=fila.pk).update(estado=EstadoAdjunto.FALLIDO)
        self.correr("meta.reemplazar_token", self.jefe, {"id": self.cuenta.pk, "token": "NUEVO"})
        self.preparar_medio()
        self.correr("canal_whatsapp.redescargar_adjunto", self.ana, {"id": fila.pk})
        fila.refresh_from_db()
        self.assertEqual(fila.estado, EstadoAdjunto.LISTO)

    def test_el_nombre_del_tercero_no_lleva_ruta(self):
        items = CanalWhatsapp().normalizar(fixture("documento"), self.bandeja)
        self.assertEqual(items[0].adjuntos[0].nombre, "nota.txt")

    def test_la_url_del_webhook_no_se_guarda(self):
        items = CanalWhatsapp().normalizar(fixture("imagen"), self.bandeja)
        self.assertEqual(items[0].adjuntos[0].url, "")


class EstadosTests(Base):
    def saliente(self, id_externo="wamid.SALIENTE", estado=EstadoEntrega.ENVIADO):
        c = self.conversacion()
        return Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion="saliente", estado=estado,
                                      id_externo=id_externo)  # fmt: skip

    def test_entregado_y_fallido_con_su_error(self):
        mensaje = self.saliente()
        self.postear(fixture("estado_entregado"))
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.ENTREGADO)
        mensaje2 = Mensaje.objects.filter(pk=mensaje.pk)
        mensaje2.update(estado=EstadoEntrega.ENVIADO)
        self.postear(fixture("estado_fallido"))
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("131050", mensaje.error)
        self.assertIn("Recipient opted out", mensaje.error)

    def test_no_retrocede(self):
        mensaje = self.saliente(estado=EstadoEntrega.LEIDO)
        self.postear(fixture("estado_entregado"))
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.LEIDO)

    def test_played_cuenta_como_leido(self):
        mensaje = self.saliente()
        payload = fixture("estado_entregado")
        payload["entry"][0]["changes"][0]["value"]["statuses"][0]["status"] = "played"
        self.postear(payload)
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.LEIDO)

    def test_un_estado_desconocido_no_rompe(self):
        payload = fixture("estado_entregado")
        payload["entry"][0]["changes"][0]["value"]["statuses"][0]["status"] = "algo_nuevo"
        self.assertEqual(self.postear(payload).status_code, 200)
        self.assertIsNotNone(EventoEntrante.objects.get().procesado_en)


class SalienteTests(Base):
    def test_texto_lleva_recipient_y_clave_de_envio(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        c = self.conversacion()
        self.responder(c)
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.estado, mensaje.id_externo), (EstadoEntrega.ENVIADO, "wamid.SALIENTE"))
        cuerpo = json.loads(self.graph.peticiones[0].content)
        self.assertEqual(cuerpo, {
            "messaging_product": "whatsapp", "recipient_type": "individual", "recipient": BSUID, "type": "text",
            "text": {"body": "Hola"}, "biz_opaque_callback_data": str(mensaje.clave_envio),
        })  # fmt: skip

    def test_telefono_va_en_to(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.responder(self.conversacion(identidad="+16505551234"))
        self.assertIn(b'"to":"+16505551234"', self.graph.peticiones[0].content.replace(b" ", b""))

    def test_responder_a_un_mensaje_lleva_context(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.responder(self.conversacion(), id_respuesta_a="wamid.ORIGEN")
        self.assertIn(b'"context":{"message_id":"wamid.ORIGEN"}', self.graph.peticiones[0].content.replace(b" ", b""))

    def test_fuera_de_ventana_exige_plantilla(self):
        c = self.conversacion(abierta=False)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "plantilla"):
            self.responder(c)
        self.assertEqual(Mensaje.objects.count(), 0)
        self.assertEqual(self.graph.peticiones, [])
        ventana = CanalWhatsapp().ventana(c)
        self.assertFalse(ventana.abierta)
        self.assertTrue(ventana.requiere_plantilla)

    def test_sin_ningun_entrante_tambien_exige_plantilla(self):
        self.assertTrue(CanalWhatsapp().ventana(Conversacion(bandeja=self.bandeja)).requiere_plantilla)

    def test_la_ventana_es_capacidad_declarada(self):
        self.assertEqual(CanalWhatsapp.capacidades.ventana_horas, 24)
        self.assertTrue(CanalWhatsapp.capacidades.plantillas)

    def test_si_meta_dice_fuera_de_ventana_falla_sin_reintentar(self):
        self.graph.al("POST", ENVIAR, error_graph(400, 131047, "Re-engagement message"))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("131047", mensaje.error)
        self.assertEqual(len(self.graph.peticiones), 1)

    def test_token_vencido_antes_de_llamar_falla_sin_ir_a_meta(self):
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(expira_en=timezone.now() - timedelta(minutes=1))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("venció", mensaje.error)
        self.assertEqual(self.graph.peticiones, [])
        self.assertEqual(CuentaMeta.objects.get(pk=self.cuenta.pk).estado, EstadoCuenta.REAUTORIZAR)

    def test_token_revocado_en_meta_falla_y_pide_reautorizar(self):
        self.graph.al("POST", ENVIAR, error_graph(401, 190, "Session has expired"))
        self.responder(self.conversacion())
        self.assertEqual(Mensaje.objects.get().estado, EstadoEntrega.FALLIDO)
        self.assertEqual(CuentaMeta.objects.get(pk=self.cuenta.pk).estado, EstadoCuenta.REAUTORIZAR)
        self.assertTrue(Evento.objects.filter(nombre="meta.token_invalido").exists())

    def test_cuenta_inexistente_falla_con_motivo(self):
        Bandeja.objects.filter(pk=self.bandeja.pk).update(credencial="no-existe")
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("no-existe", mensaje.error)

    def test_429_agotado_queda_en_cola_con_la_espera_de_meta(self):
        self.graph.al("POST", ENVIAR, httpx.Response(429, headers={"Retry-After": "600"}, json={}))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.EN_COLA)
        self.assertGreater(mensaje.proximo_intento, timezone.now() + timedelta(seconds=590))

    def test_5xx_no_repite_en_el_momento_y_luego_reintenta_una_vez_vencida_la_espera(self):
        self.graph.al("POST", ENVIAR, httpx.Response(500), httpx.Response(200, json=ACEPTADO))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.EN_COLA)
        self.assertEqual(len(self.graph.peticiones), 1)
        self.assertGreater(mensaje.proximo_intento, timezone.now() + timedelta(seconds=100))
        Mensaje.objects.filter(pk=mensaje.pk).update(proximo_intento=timezone.now())
        salida.enviar(mensaje.pk)
        mensaje.refresh_from_db()
        self.assertEqual((mensaje.estado, mensaje.id_externo), (EstadoEntrega.ENVIADO, "wamid.SALIENTE"))

    def test_respuesta_perdida_el_acuse_con_la_clave_evita_el_duplicado(self):
        """Se cortó tras mandar. El acuse trae `biz_opaque_callback_data` y el reintento ya no sale."""
        self.graph.al("POST", ENVIAR, httpx.ReadTimeout("lento"))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.estado, mensaje.id_externo), (EstadoEntrega.EN_COLA, None))
        payload = fixture("estado_entregado")
        payload["entry"][0]["changes"][0]["value"]["statuses"][0]["biz_opaque_callback_data"] = str(mensaje.clave_envio)
        self.postear(payload)
        mensaje.refresh_from_db()
        self.assertEqual((mensaje.estado, mensaje.id_externo), (EstadoEntrega.ENTREGADO, "wamid.SALIENTE"))
        self.assertIsNone(mensaje.proximo_intento)
        Mensaje.objects.filter(pk=mensaje.pk).update(proximo_intento=timezone.now())
        self.assertIsNone(salida.enviar(mensaje.pk))
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_un_acuse_tardio_del_intento_fallido_no_se_traga_el_reintento(self):
        """Consejo, ronda 4: `reintentar` no rotaba `clave_envio`; el «failed» tardío del intento viejo entraba por
        `_ligar_por_clave`, ligaba el mensaje ya reintentado y lo dejaba fallido sin haberse mandado otra vez."""
        self.graph.al("POST", ENVIAR, httpx.ReadTimeout("lento"))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        clave_vieja = mensaje.clave_envio
        salida.avanzar(mensaje, EstadoEntrega.FALLIDO, error="caído")
        self.graph.al("POST", ENVIAR, httpx.ReadTimeout("lento"))
        with self.captureOnCommitCallbacks(execute=True):
            servicios.reintentar(self.ana, Mensaje.objects.get())
        mensaje.refresh_from_db()
        self.assertNotEqual(mensaje.clave_envio, clave_vieja)
        payload = fixture("estado_entregado")
        estado = payload["entry"][0]["changes"][0]["value"]["statuses"][0]
        estado.update({"status": "failed", "id": "wamid.VIEJO", "biz_opaque_callback_data": str(clave_vieja)})
        self.postear(payload)
        mensaje.refresh_from_db()
        self.assertEqual((mensaje.estado, mensaje.id_externo), (EstadoEntrega.EN_COLA, None))
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        Mensaje.objects.filter(pk=mensaje.pk).update(proximo_intento=timezone.now())
        salida.enviar(mensaje.pk)
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.ENVIADO)

    def test_una_clave_de_otra_bandeja_no_liga_nada(self):
        self.graph.al("POST", ENVIAR, httpx.ReadTimeout("lento"))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        otra = Bandeja.objects.create(nombre="Otra", canal="whatsapp", config={"phone_number_id": "222"})
        payload = fixture("estado_entregado")
        valor = payload["entry"][0]["changes"][0]["value"]
        valor["metadata"]["phone_number_id"] = "222"
        valor["statuses"][0]["biz_opaque_callback_data"] = str(mensaje.clave_envio)
        CanalWhatsapp().normalizar(payload, otra)
        mensaje.refresh_from_db()
        self.assertIsNone(mensaje.id_externo)

    def test_una_clave_rara_no_rompe(self):
        payload = fixture("estado_entregado")
        payload["entry"][0]["changes"][0]["value"]["statuses"][0]["biz_opaque_callback_data"] = "no soy uuid"
        self.assertEqual(len(CanalWhatsapp().normalizar(payload, self.bandeja)), 1)

    def test_el_mismo_mensaje_no_se_envia_dos_veces(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.responder(self.conversacion())
        mensaje = Mensaje.objects.get()
        self.assertIsNone(salida.enviar(mensaje.pk))
        self.assertEqual(len(self.graph.a(ENVIAR)), 1)

    def test_medio_sube_y_manda_por_id(self):
        self.graph.al("POST", f"{NUMERO}/media", httpx.Response(200, json={"id": "1037543291543636"}))
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        hecho = self.responder(self.conversacion(), texto="Mira", archivos=[
            {"nombre": "foto.png", "contenido": base64.b64encode(PNG).decode()}
        ])  # fmt: skip
        self.assertEqual(hecho.salida["tipo"], TipoMensaje.IMAGEN)
        subida = self.graph.a(f"{NUMERO}/media")[0]
        self.assertIn(b"messaging_product", subida.content)
        self.assertIn(b"image/png", subida.content)
        cuerpo = self.graph.a(ENVIAR)[0].content.replace(b" ", b"")
        self.assertIn(b'"image":{"id":"1037543291543636","caption":"Mira"}', cuerpo)

    def _mensaje_con_archivo(self, tipo, cuerpo="", nombre="nota.txt", contenido=b"hola"):
        c = self.conversacion()
        mensaje = Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion="saliente", tipo=tipo, cuerpo=cuerpo,
                                         estado=EstadoEntrega.EN_COLA)  # fmt: skip
        adjuntos.subir(mensaje, ContentFile(contenido, name=nombre))
        return Mensaje.objects.select_related("bandeja", "conversacion__identidad").get(pk=mensaje.pk)

    def test_documento_lleva_su_nombre(self):
        self.graph.al("POST", f"{NUMERO}/media", httpx.Response(200, json={"id": "9"}))
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        resultado = CanalWhatsapp().enviar(self._mensaje_con_archivo(TipoMensaje.DOCUMENTO))
        self.assertTrue(resultado.ok)
        self.assertIn(b'"document":{"id":"9","filename":"nota.txt"}', self.graph.a(ENVIAR)[0].content.replace(b" ", b""))

    def test_audio_con_texto_y_titulo_largo_fallan_sin_subir(self):
        canal = CanalWhatsapp()
        audio = canal.enviar(self._mensaje_con_archivo(TipoMensaje.AUDIO, "texto"))
        self.assertFalse(audio.ok or audio.reintentable)
        largo = canal.enviar(self._mensaje_con_archivo(TipoMensaje.DOCUMENTO, "x" * 1025))
        self.assertFalse(largo.ok or largo.reintentable)
        self.assertEqual(self.graph.peticiones, [])

    def test_medio_sin_archivo_falla_con_motivo(self):
        c = self.conversacion()
        mensaje = Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion="saliente", tipo=TipoMensaje.IMAGEN,
                                         estado=EstadoEntrega.EN_COLA)  # fmt: skip
        self.assertIn("archivo", CanalWhatsapp().enviar(mensaje).error)

    def test_aceptado_sin_id_se_trata_como_ambiguo(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json={"messages": []}))
        c = self.conversacion()
        mensaje = Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion="saliente", cuerpo="x",
                                         estado=EstadoEntrega.EN_COLA)  # fmt: skip
        resultado = CanalWhatsapp().enviar(mensaje)
        self.assertTrue(resultado.reintentable)

    def test_ping(self):
        self.graph.al("GET", NUMERO, httpx.Response(200, json={"display_phone_number": "15550783881", "quality_rating": "GREEN"}))
        self.assertEqual(CanalWhatsapp().ping(self.bandeja), canales.Salud(True, "15550783881 calidad GREEN"))
        self.graph.al("GET", NUMERO, error_graph(401, 190))
        self.assertFalse(CanalWhatsapp().ping(self.bandeja).ok)


class PlantillasTests(Base):
    def test_sincronizar_trae_y_elimina_lo_que_ya_no_esta(self):
        PlantillaWhatsapp.objects.create(waba_id=WABA, nombre="vieja", idioma="es_MX", estado="APPROVED")
        self.assertEqual(self.sincronizar(), {"traidas": 5, "eliminadas": 1})
        self.assertEqual(PlantillaWhatsapp.objects.get(nombre="vieja").estado, plantillas.ELIMINADA)
        fila = PlantillaWhatsapp.objects.get(nombre="pedido_listo")
        self.assertEqual((fila.estado, fila.categoria, fila.formato_parametros), ("APPROVED", "UTILITY", "POSITIONAL"))
        self.assertEqual(self.graph.peticiones[0].url.params["limit"], "100")

    def test_sincronizar_no_borra_la_calidad_que_dio_el_webhook(self):
        self.sincronizar()
        self.postear(fixture("plantilla_calidad"))
        self.sincronizar()
        self.assertEqual(PlantillaWhatsapp.objects.get(nombre="pedido_listo").calidad, "YELLOW")

    def test_evento_de_plantilla_sin_nombre_no_deja_filas_vacias(self):
        plantillas.aplicar_calidad(WABA, {"new_quality_score": "RED"})
        plantillas.aplicar_categoria(WABA, {"new_category": "MARKETING"})
        plantillas.aplicar_estado(WABA, {"event": "PAUSED"})
        self.assertFalse(PlantillaWhatsapp.objects.exists())

    def test_una_lista_a_medias_no_elimina_nada(self):
        PlantillaWhatsapp.objects.create(waba_id=WABA, nombre="buena", idioma="es_MX", estado="APPROVED")
        pagina = {"data": [], "paging": {"cursors": {"after": "B"}, "next": "x"}}
        self.graph.al("GET", f"{WABA}/message_templates", httpx.Response(200, json=pagina), error_graph(400, 100))
        with self.assertRaises(Exception):  # noqa: B017
            plantillas.sincronizar(self.bandeja)
        self.assertEqual(PlantillaWhatsapp.objects.get().estado, "APPROVED")

    def test_el_idioma_del_webhook_es_la_misma_fila(self):
        """El webhook dice «es-MX»; la lista, «es_MX»."""
        self.sincronizar()
        total = PlantillaWhatsapp.objects.count()
        self.postear(fixture("plantilla_pausada"))
        self.assertEqual(PlantillaWhatsapp.objects.count(), total)
        self.assertEqual(PlantillaWhatsapp.objects.get(nombre="pedido_listo").estado, "PAUSED")
        self.postear(fixture("plantilla_calidad"))
        self.assertEqual(PlantillaWhatsapp.objects.get(nombre="pedido_listo").calidad, "YELLOW")

    def test_plantilla_nueva_por_webhook_espera_sus_componentes(self):
        self.postear(fixture("plantilla_aprobada"))
        fila = PlantillaWhatsapp.objects.get()
        self.assertEqual((fila.estado, fila.idioma, fila.sincronizada_en), ("APPROVED", "es_MX", None))
        self.graph.al("GET", f"{WABA}/message_templates", httpx.Response(200, json=fixture("lista_plantillas")))
        self.assertEqual(plantillas.barrer()["sincronizadas"], 1)
        fila.refresh_from_db()
        self.assertTrue(fila.componentes)
        self.graph.peticiones.clear()
        self.assertEqual(plantillas.barrer()["sincronizadas"], 0)
        self.assertEqual(self.graph.peticiones, [])

    def test_evento_desconocido_no_deja_usable_la_plantilla(self):
        self.sincronizar()
        plantillas.aplicar_estado(WABA, {"event": "UNARCHIVED", "message_template_name": "pedido_listo",
                                         "message_template_language": "es-MX"})  # fmt: skip
        fila = PlantillaWhatsapp.objects.get(nombre="pedido_listo")
        self.assertNotEqual(fila.estado, "APPROVED")
        self.assertIsNone(fila.sincronizada_en)

    def test_barrer_con_token_invalido_pide_reautorizar(self):
        self.graph.al("GET", f"{WABA}/message_templates", error_graph(401, 190))
        self.assertEqual(plantillas.barrer()["fallidas"], 1)
        self.assertEqual(CuentaMeta.objects.get(pk=self.cuenta.pk).estado, EstadoCuenta.REAUTORIZAR)

    def test_opciones_de_envio_listan_solo_las_aprobadas(self):
        self.sincronizar()
        hecho = acciones.ejecutar("bandeja.opciones_de_envio", self.ana, {"id": self.conversacion(abierta=False).pk}, via="mcp")
        nombres = {p["nombre"] for p in hecho.salida["plantillas"]}
        self.assertIn("pedido_listo", nombres)
        self.assertNotIn("en_revision", nombres)
        self.assertTrue(hecho.salida["ventana"]["requiere_plantilla"])
        self.assertFalse(hecho.salida["puede_escribir"])

    def test_envio_con_variables_posicionales_fuera_de_ventana(self):
        self.sincronizar()
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        c = self.conversacion(abierta=False)
        self.correr("canal_whatsapp.enviar_plantilla", self.ana, {"id": c.pk, "nombre": "pedido_listo",
                                                                  "variables": {"1": "Ana", "2": "F-10"}})  # fmt: skip
        mensaje = Mensaje.objects.get()
        self.assertEqual((mensaje.tipo, mensaje.estado), (TipoMensaje.PLANTILLA, EstadoEntrega.ENVIADO))
        self.assertEqual(mensaje.cuerpo, "Hola Ana, tu pedido F-10 está listo.")
        plantilla = json.loads(self.graph.a(ENVIAR)[0].content)["template"]
        self.assertEqual(plantilla, {"name": "pedido_listo", "language": {"code": "es_MX"}, "components": [
            {"type": "body", "parameters": [{"type": "text", "text": "Ana"}, {"type": "text", "text": "F-10"}]}
        ]})  # fmt: skip

    def test_variables_con_nombre_y_encabezado(self):
        self.sincronizar()
        fila = PlantillaWhatsapp.objects.get(nombre="con_nombres")
        plantilla, texto = plantillas.armar(fila, {"folio": "F-1", "encabezado": {"persona": "Ana"}})
        self.assertEqual(texto, "Tu folio es F-1.")
        self.assertEqual(plantilla["components"], [
            {"type": "header", "parameters": [{"type": "text", "parameter_name": "persona", "text": "Ana"}]},
            {"type": "body", "parameters": [{"type": "text", "parameter_name": "folio", "text": "F-1"}]},
        ])  # fmt: skip

    def test_variables_que_no_cuadran_se_rechazan_antes_de_la_cola(self):
        self.sincronizar()
        c = self.conversacion(abierta=False)
        for variables in ({"1": "Ana"}, {"1": "Ana", "2": "x", "3": "y"}, {"1": "Ana", "2": " "}):
            with self.assertRaises(acciones.ReglaDeNegocio):
                self.correr("canal_whatsapp.enviar_plantilla", self.ana, {"id": c.pk, "nombre": "pedido_listo", "variables": variables})
        self.assertEqual(Mensaje.objects.count(), 0)

    def test_una_no_aprobada_o_con_medio_se_rechaza(self):
        self.sincronizar()
        c = self.conversacion(abierta=False)
        for nombre in ("en_revision", "con_imagen", "no_existe"):
            with self.assertRaises(acciones.ReglaDeNegocio):
                self.correr("canal_whatsapp.enviar_plantilla", self.ana, {"id": c.pk, "nombre": nombre})

    def test_varios_idiomas_piden_elegir(self):
        self.sincronizar()
        PlantillaWhatsapp.objects.create(waba_id=WABA, nombre="pedido_listo", idioma="en_US", estado="APPROVED")
        c = self.conversacion(abierta=False)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "idiomas"):
            self.correr("canal_whatsapp.enviar_plantilla", self.ana, {"id": c.pk, "nombre": "pedido_listo",
                                                                      "variables": {"1": "A", "2": "B"}})  # fmt: skip
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.correr("canal_whatsapp.enviar_plantilla", self.ana, {"id": c.pk, "nombre": "pedido_listo", "idioma": "es-MX",
                                                                  "variables": {"1": "A", "2": "B"}})  # fmt: skip
        self.assertEqual(Mensaje.objects.get().plantilla["idioma"], "es_MX")

    def test_por_bandeja_responder_tambien_llega_a_meta_y_falla_clara_si_no_cuadra(self):
        self.sincronizar()
        self.responder(self.conversacion(abierta=False), texto="", plantilla={"nombre": "pedido_listo", "variables": {"1": "A"}})
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("faltan 2", mensaje.error)
        self.assertEqual(self.graph.a(ENVIAR), [])

    def test_autenticacion_usa_telefono(self):
        self.sincronizar()
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.correr("canal_whatsapp.enviar_plantilla", self.ana, {
            "id": self.conversacion(telefono="16505551234").pk, "nombre": "codigo"
        })  # fmt: skip
        self.assertIn(b'"to":"16505551234"', self.graph.a(ENVIAR)[0].content.replace(b" ", b""))

    def test_autenticacion_sin_telefono_falla_con_motivo(self):
        self.sincronizar()
        self.correr("canal_whatsapp.enviar_plantilla", self.ana, {"id": self.conversacion().pk, "nombre": "codigo"})
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.estado, EstadoEntrega.FALLIDO)
        self.assertIn("teléfono", mensaje.error)

    def test_iniciar_con_plantilla_y_luego_la_respuesta_cae_en_la_misma_conversacion(self):
        self.sincronizar()
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.correr("canal_whatsapp.iniciar_con_plantilla", self.ana, {
            "id": self.bandeja.pk, "destino": "+1 (650) 555-1234", "nombre": "pedido_listo",
            "variables": {"1": "Ana", "2": "F-10"},
        })  # fmt: skip
        self.assertIn(b'"to":"+16505551234"', self.graph.a(ENVIAR)[0].content.replace(b" ", b""))
        self.postear(fixture("texto_con_bsuid"))
        self.assertEqual(Conversacion.objects.count(), 1)
        self.assertEqual(IdentidadDeCanal.objects.get().id_externo, BSUID)
        self.assertEqual(Mensaje.objects.count(), 2)

    def test_bandeja_iniciar_normaliza_el_telefono_como_el_webhook(self):
        """Límite de PROJECT_STATUS (`bandeja.iniciar` no normalizaba): con espacios y paréntesis el número quedaba tal
        cual y la respuesta abría otra identidad."""
        self.sincronizar()
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.correr("bandeja.iniciar", self.ana, {
            "id": self.bandeja.pk, "id_externo": " +1 (650) 555-1234 ", "texto": "Tu pedido F-10 está listo, Ana.",
            "plantilla": {"nombre": "pedido_listo", "idioma": "es_MX", "variables": {"1": "Ana", "2": "F-10"}},
        })  # fmt: skip
        self.postear(fixture("texto_con_bsuid"))
        self.assertEqual(Conversacion.objects.count(), 1)
        self.assertEqual(IdentidadDeCanal.objects.get().id_externo, BSUID)
        self.assertEqual(Mensaje.objects.count(), 2)

    def test_iniciar_rechaza_un_telefono_de_mas_de_15_digitos(self):
        """Consejo sobre `identidades.destino_de`: sin tope arriba, cualquier ristra de dígitos abría una identidad."""
        for destino in ("+52 33 1234 5678 9012", "1234567", "0 33 1234 5678"):
            with self.subTest(destino=destino), self.assertRaises(ValidationError) as error:
                identidades.destino_de(self.bandeja, destino)
            self.assertIn("destino", error.exception.message_dict)
        self.assertEqual(identidades.destino_de(self.bandeja, "+52 1 33 1234 5678"), "+5213312345678")
        self.assertFalse(IdentidadDeCanal.objects.exists())

    def test_iniciar_a_quien_ya_se_conoce_sigue_su_conversacion(self):
        self.sincronizar()
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        self.postear(fixture("texto_con_bsuid"))
        self.correr("canal_whatsapp.iniciar_con_plantilla", self.ana, {
            "id": self.bandeja.pk, "destino": "16505551234", "nombre": "pedido_listo", "variables": {"1": "A", "2": "B"},
        })  # fmt: skip
        self.assertEqual(Conversacion.objects.count(), 1)
        self.assertIn(f'"recipient":"{BSUID}"'.encode(), self.graph.a(ENVIAR)[0].content.replace(b" ", b""))


class PuntaAPuntaTests(Base):
    def test_recibe_responde_acusa(self):
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        entrante = fixture("texto_sin_telefono")
        entrante["entry"][0]["changes"][0]["value"]["messages"][0]["timestamp"] = str(int(timezone.now().timestamp()))
        self.assertEqual(self.postear(entrante).status_code, 200)
        conversacion = Conversacion.objects.get()
        self.assertTrue(Evento.objects.filter(nombre="bandeja.mensaje_recibido").exists())
        self.responder(conversacion, "¿En qué te ayudo?")
        saliente = Mensaje.objects.get(direccion="saliente")
        self.assertEqual(saliente.estado, EstadoEntrega.ENVIADO)
        self.postear(fixture("estado_entregado"))
        saliente.refresh_from_db()
        self.assertEqual(saliente.estado, EstadoEntrega.ENTREGADO)

    def test_el_acuse_que_le_gana_a_la_respuesta_no_se_pierde(self):
        """Un trabajo de envío a medias: el webhook entra antes de que `enviar` guarde el id."""
        c = self.conversacion()
        self.postear(fixture("estado_entregado"))
        mensaje = salida.crear_saliente(c, cuerpo="x")
        self.graph.al("POST", ENVIAR, httpx.Response(200, json=ACEPTADO))
        with mock.patch("djangom.bandeja.salida.intentos_max", return_value=6):
            salida.enviar(mensaje.pk)
        mensaje.refresh_from_db()
        self.assertEqual(mensaje.estado, EstadoEntrega.ENTREGADO)


class RegistroTests(Base):
    def test_canal_y_objeto_registrados(self):
        self.assertIsInstance(canales.obtener("whatsapp"), CanalWhatsapp)
        self.assertIn("whatsapp_business_account", enrutador._objetos)
