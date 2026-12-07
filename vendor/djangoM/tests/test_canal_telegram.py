"""djangom.canal_telegram, lo que entra: secreto, duplicados, cada tipo de mensaje, ediciones, grupos, bloqueos y descargas."""

from datetime import UTC, datetime
from unittest import mock

import httpx
from django.test import SimpleTestCase

from djangom.acciones.models import Evento
from djangom.bandeja import canales
from djangom.bandeja import servicios as bandeja_servicios
from djangom.bandeja.models import AdjuntoDeMensaje, Cambio, EstadoAdjunto, EventoEntrante, IdentidadDeCanal, Mensaje
from djangom.canal_telegram import actualizaciones, cliente
from djangom.canal_telegram.models import EstadoChat, EstadoDeChat
from tests.telegram_base import (
    AJUSTES,
    CHAT,
    FECHA,
    JPEG,
    PDF,
    SECRETO,
    TOKEN,
    Base,
    archivo,
    error_api,
    mensaje,
    miembro,
)


class SecretoTests(Base):
    def test_secreto_correcto_entra(self):
        self.assertEqual(self.webhook(self.update()).status_code, 200)
        self.assertEqual(Mensaje.objects.filter(bandeja=self.tg).count(), 1)

    def test_secreto_malo_no_guarda_nada(self):
        self.assertEqual(self.webhook(self.update(), secreto="otro").status_code, 401)
        self.assertFalse(EventoEntrante.objects.exists())

    def test_sin_cabecera_no_entra(self):
        self.assertEqual(self.webhook(self.update(), secreto=None).status_code, 401)
        self.assertFalse(EventoEntrante.objects.exists())

    def test_bandeja_sin_secreto_configurado_no_acepta_ni_vacio(self):
        self.tg.credencial = "sin_secreto"
        self.tg.save()
        with self.assertLogs("djangom.canal_telegram.canal", "WARNING"):
            self.assertEqual(self.webhook(self.update(), secreto="").status_code, 401)

    def test_compara_en_tiempo_constante(self):
        with mock.patch("djangom.canal_telegram.canal.hmac.compare_digest", return_value=True) as comparar:
            self.webhook(self.update(), secreto="cualquiera")
        comparar.assert_called_once_with(SECRETO.encode(), b"cualquiera")

    def test_secreto_con_bytes_raros_es_401_y_no_500(self):
        self.assertEqual(self.webhook(self.update(), secreto="ñandú").status_code, 401)


class DuplicadosTests(Base):
    def test_mismo_update_id_no_duplica(self):
        update = self.update(update_id=8001)
        self.assertEqual(self.webhook(update).status_code, 200)
        self.assertEqual(self.webhook(update).status_code, 200)
        self.assertEqual(EventoEntrante.objects.filter(bandeja=self.tg, id_evento="8001").count(), 1)
        self.assertEqual(Mensaje.objects.filter(bandeja=self.tg).count(), 1)

    def test_otro_update_id_con_el_mismo_mensaje_tampoco(self):
        self.webhook(self.update(update_id=8001))
        self.webhook(self.update(update_id=8002))
        self.assertEqual(EventoEntrante.objects.filter(bandeja=self.tg).count(), 2)
        self.assertEqual(Mensaje.objects.filter(bandeja=self.tg).count(), 1)

    def test_message_id_igual_en_otro_chat_son_dos_mensajes(self):
        """`message_id` es único por chat, no por bot."""
        self.webhook(self.update(valor=mensaje(mid=10, chat=CHAT)))
        self.webhook(self.update(valor=mensaje(mid=10, chat=CHAT + 1)))
        self.assertEqual(
            set(Mensaje.objects.filter(bandeja=self.tg).values_list("id_externo", flat=True)),
            {f"{CHAT}:10", f"{CHAT + 1}:10"},
        )

    def test_el_mismo_update_id_en_otra_bandeja_no_choca(self):
        self.webhook(self.update(update_id=8001))
        self.webhook(self.update(update_id=8001), bandeja=self.otro_tg)
        self.assertEqual(EventoEntrante.objects.filter(id_evento="8001").count(), 2)

    def test_cuerpo_ilegible_queda_guardado_con_su_error(self):
        with self.assertLogs("djangom.bandeja.entrada", "ERROR"):
            self.assertEqual(self.webhook(b"esto no es json").status_code, 200)
        evento = EventoEntrante.objects.get(bandeja=self.tg)
        self.assertIsNone(evento.procesado_en)
        self.assertTrue(evento.error)


class TiposTests(SimpleTestCase):
    """Cada tipo, con la forma documentada. Sin base: `actualizaciones` no tiene efectos."""

    MEDIOS = [
        ("photo", [{"file_id": "chico", "file_unique_id": "a", "width": 90, "height": 90},
                   {"file_id": "grande", "file_unique_id": "b", "width": 1280, "height": 960}],
         "imagen", "grande", "foto-10.jpg", "image/jpeg"),
        ("document", archivo("D", file_name="contrato.pdf", mime_type="application/pdf"),
         "documento", "D", "contrato.pdf", "application/pdf"),
        ("video", archivo("V", width=1, height=1, duration=3, mime_type="video/mp4"),
         "video", "V", "video-10.mp4", "video/mp4"),
        ("video_note", archivo("N", length=240, duration=3), "video", "N", "video-10.mp4", "video/mp4"),
        ("audio", archivo("A", duration=3, mime_type="audio/mpeg", file_name="tema.mp3"),
         "audio", "A", "tema.mp3", "audio/mpeg"),
        ("voice", archivo("Z", duration=3, mime_type="audio/ogg"), "audio", "Z", "voz-10.ogg", "audio/ogg"),
        ("sticker", archivo("S", type="regular", width=512, height=512, is_animated=False, is_video=False),
         "imagen", "S", "sticker-10.webp", "image/webp"),
        ("sticker", archivo("S", type="regular", width=512, height=512, is_animated=True, is_video=False),
         "otro", "S", "sticker-10.tgs", "application/x-tgsticker"),
        ("sticker", archivo("S", type="regular", width=512, height=512, is_animated=False, is_video=True),
         "video", "S", "sticker-10.webm", "video/webm"),
    ]  # fmt: skip

    def test_medios(self):
        for campo, valor, tipo, file_id, nombre, mime in self.MEDIOS:
            with self.subTest(campo=campo, tipo=tipo):
                item = actualizaciones.entrante(mensaje(**{campo: valor}, caption="Mira"))
                self.assertEqual((item.tipo, item.cuerpo), (tipo, "Mira"))
                self.assertEqual(item.adjuntos, (canales.AdjuntoEntrante(id_externo=file_id, nombre=nombre, mime=mime),))

    def test_ningun_adjunto_lleva_url(self):
        for campo, valor, *_ in self.MEDIOS:
            item = actualizaciones.entrante(mensaje(**{campo: valor}))
            self.assertEqual(item.adjuntos[0].url, "")

    def test_animacion_gana_a_su_documento(self):
        """La API manda `animation` y `document` juntos por compatibilidad."""
        anim = archivo("G", width=1, height=1, duration=1, mime_type="video/mp4", file_name="g.mp4")
        item = actualizaciones.entrante(mensaje(animation=anim, document=archivo("G", file_name="g.mp4")))
        self.assertEqual((item.tipo, item.adjuntos[0].nombre), ("video", "g.mp4"))

    def test_documento_sin_nombre_deja_que_la_bandeja_lo_nombre(self):
        item = actualizaciones.entrante(mensaje(document=archivo("D")))
        self.assertEqual((item.adjuntos[0].nombre, item.adjuntos[0].mime), ("", ""))

    def test_texto(self):
        item = actualizaciones.entrante(mensaje(text="Hola"))
        self.assertEqual((item.id_externo, item.id_identidad, item.tipo, item.cuerpo, item.nombre),
                         (f"{CHAT}:10", str(CHAT), "texto", "Hola", "Ana Ruiz"))  # fmt: skip
        self.assertEqual(item.momento, datetime.fromtimestamp(FECHA, UTC))

    def test_sin_archivo(self):
        casos = {
            "contact": ({"phone_number": "+5215512345678", "first_name": "Beto"}, "[Contacto] Beto +5215512345678"),
            "location": ({"latitude": 20.5, "longitude": -103.3}, "[Ubicación] 20.5, -103.3"),
            "poll": ({"id": "1", "question": "¿Sí?", "options": [], "total_voter_count": 0}, "[Encuesta] ¿Sí?"),
            "dice": ({"emoji": "🎲", "value": 4}, "[Dado] 🎲 4"),
            "pinned_message": ({"message_id": 1, "date": 0, "chat": {"id": 1, "type": "private"}}, actualizaciones.NO_ADMITIDO),
        }
        for campo, (valor, esperado) in casos.items():
            with self.subTest(campo=campo):
                item = actualizaciones.entrante(mensaje(**{campo: valor}))
                self.assertEqual((item.tipo, item.cuerpo, item.adjuntos), ("otro", esperado, ()))

    def test_lugar_gana_a_su_ubicacion(self):
        venue = {"location": {"latitude": 1, "longitude": 2}, "title": "Oficina", "address": "Calle 1"}
        item = actualizaciones.entrante(mensaje(venue=venue, location=venue["location"]))
        self.assertEqual(item.cuerpo, "[Lugar] Oficina, Calle 1")

    def test_telefono_solo_del_contacto_propio(self):
        propio = {"phone_number": "+5215512345678", "first_name": "Ana", "user_id": CHAT}
        ajeno = {"phone_number": "+5215599999999", "first_name": "Beto", "user_id": 1}
        sin_cuenta = {"phone_number": "+5215599999999", "first_name": "Beto"}
        self.assertEqual(actualizaciones.entrante(mensaje(contact=propio)).telefono, "+5215512345678")
        self.assertEqual(actualizaciones.entrante(mensaje(contact=ajeno)).telefono, "")
        self.assertEqual(actualizaciones.entrante(mensaje(contact=sin_cuenta)).telefono, "")

    def test_respuesta_a(self):
        citado = mensaje(mid=7, text="antes")
        self.assertEqual(actualizaciones.entrante(mensaje(text="ya", reply_to_message=citado)).id_respuesta_a, f"{CHAT}:7")

    def test_efimero_no_choca_por_message_id_cero(self):
        uno = actualizaciones.entrante(mensaje(mid=0, text="a"), update_id=1)
        dos = actualizaciones.entrante(mensaje(mid=0, text="b"), update_id=2)
        self.assertNotEqual(uno.id_externo, dos.id_externo)


class EntranteTests(Base):
    def test_texto_llega_contaminado_y_crea_identidad(self):
        self.webhook(self.update(valor=mensaje(text="Hola")))
        m = Mensaje.objects.get(bandeja=self.tg)
        self.assertEqual((m.cuerpo, m.direccion, m.contaminado, m.id_externo), ("Hola", "entrante", True, f"{CHAT}:10"))
        self.assertEqual(IdentidadDeCanal.objects.get(bandeja=self.tg).nombre_visible, "Ana Ruiz")

    def test_edicion_conserva_el_original(self):
        self.webhook(self.update(valor=mensaje(text="Primero")))
        self.webhook(self.update("edited_message", mensaje(text="Segundo", edit_date=FECHA + 60)))
        self.webhook(self.update("edited_message", mensaje(text="Tercero", edit_date=FECHA + 120)))
        filas = list(Mensaje.objects.filter(bandeja=self.tg).order_by("momento"))
        self.assertEqual([m.cuerpo for m in filas], ["Primero", "[Editado] Segundo", "[Editado] Tercero"])
        self.assertEqual([m.id_respuesta_a for m in filas], ["", f"{CHAT}:10", f"{CHAT}:10"])

    def test_edicion_repetida_no_duplica(self):
        edicion = mensaje(text="Segundo", edit_date=FECHA + 60)
        self.webhook(self.update("edited_message", edicion))
        self.webhook(self.update("edited_message", edicion))
        self.assertEqual(Mensaje.objects.filter(bandeja=self.tg).count(), 1)

    def test_grupo_se_ignora_con_registro(self):
        for tipo in ("group", "supergroup", "channel"):
            con_grupo = {**mensaje(text="Hola"), "chat": {"id": -100, "title": "Equipo", "type": tipo}}
            with self.subTest(tipo=tipo), self.assertLogs("djangom.canal_telegram.canal", "WARNING") as registro:
                self.assertEqual(self.webhook(self.update(valor=con_grupo)).status_code, 200)
            self.assertIn(f"«{tipo}»", registro.output[0])
            self.assertIn("-100", registro.output[0])
            self.assertNotIn("Hola", registro.output[0])
        self.assertFalse(Mensaje.objects.exists())
        self.assertFalse(IdentidadDeCanal.objects.filter(bandeja=self.tg).exists())
        self.assertEqual(EventoEntrante.objects.filter(bandeja=self.tg, procesado_en__isnull=False).count(), 3)

    def test_bot_agregado_a_un_grupo_se_ignora_con_registro(self):
        with self.assertLogs("djangom.canal_telegram.canal", "WARNING"):
            self.webhook(self.update("my_chat_member", miembro("member", chat=-100, tipo_chat="group")))
        self.assertFalse(EstadoDeChat.objects.exists())

    def test_lo_que_no_se_atiende_no_rompe(self):
        with self.assertLogs("djangom.canal_telegram.canal", "INFO"):
            self.webhook({"update_id": 9, "callback_query": {"id": "1", "from": {"id": 1}}})
        self.assertIsNotNone(EventoEntrante.objects.get(bandeja=self.tg).procesado_en)
        self.assertFalse(Mensaje.objects.exists())


class BloqueoTests(Base):
    def estado(self):
        return EstadoDeChat.objects.get(bandeja=self.tg, chat_id=str(CHAT))

    def test_bloquear_cierra_y_desbloquear_abre(self):
        c = self.conversacion_tg()
        self.webhook(self.update("my_chat_member", miembro("kicked")))
        self.assertEqual(self.estado().estado, EstadoChat.BLOQUEADO)
        opciones = bandeja_servicios.opciones_de_envio(c)
        self.assertFalse(opciones["puede_escribir"])
        self.assertFalse(opciones["ventana"]["requiere_plantilla"])
        self.assertTrue(Evento.objects.filter(nombre="canal_telegram.estado_chat").exists())
        self.assertTrue(Cambio.objects.filter(conversacion=c, tipo="estado_chat").exists())
        self.webhook(self.update("my_chat_member", miembro("member", fecha=FECHA + 10)))
        self.assertEqual(self.estado().estado, EstadoChat.ACTIVO)
        self.assertTrue(bandeja_servicios.opciones_de_envio(c)["puede_escribir"])

    def test_aviso_viejo_no_pisa_al_nuevo(self):
        self.webhook(self.update("my_chat_member", miembro("member", fecha=FECHA + 10)))
        self.webhook(self.update("my_chat_member", miembro("kicked", fecha=FECHA + 20)))
        self.webhook(self.update("my_chat_member", miembro("member", fecha=FECHA + 5)))
        self.assertEqual(self.estado().estado, EstadoChat.BLOQUEADO)

    def test_un_mensaje_nuevo_reabre(self):
        self.webhook(self.update("my_chat_member", miembro("kicked")))
        self.webhook(self.update(valor=mensaje(fecha=FECHA + 10, text="Ya volví")))
        self.assertEqual(self.estado().estado, EstadoChat.ACTIVO)

    def test_una_edicion_no_reabre(self):
        self.webhook(self.update("my_chat_member", miembro("kicked")))
        self.webhook(self.update("edited_message", mensaje(text="x", edit_date=FECHA + 10)))
        self.assertEqual(self.estado().estado, EstadoChat.BLOQUEADO)

    def test_chat_sin_problemas_no_escribe_fila(self):
        self.webhook(self.update(valor=mensaje(text="Hola")))
        self.webhook(self.update("my_chat_member", miembro("member")))
        self.assertFalse(EstadoDeChat.objects.exists())

    def test_repetir_el_estado_no_da_otro_evento(self):
        self.webhook(self.update("my_chat_member", miembro("kicked")))
        self.webhook(self.update("my_chat_member", miembro("kicked", fecha=FECHA + 10)))
        self.assertEqual(Evento.objects.filter(nombre="canal_telegram.estado_chat").count(), 1)


class DescargaTests(Base):
    def foto(self):
        return mensaje(photo=[{"file_id": "F1", "file_unique_id": "u", "width": 100, "height": 100}])

    def test_baja_al_recibir_y_guarda_el_archivo(self):
        self.api.archivos["F1"] = ("photos/file_1.jpg", JPEG)
        self.webhook(self.update(valor=self.foto()))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual(self.api.metodos(), ["getFile", "file_1.jpg"])
        self.assertEqual((fila.estado, fila.url_externa, fila.id_externo), (EstadoAdjunto.LISTO, "", "F1"))
        self.assertEqual(fila.adjunto.archivo.read(), JPEG)

    def test_documento_baja_y_queda_listo(self):
        self.api.archivos["D1"] = ("documents/file_2.pdf", PDF)
        self.webhook(self.update(valor=mensaje(document=archivo("D1", file_name="c.pdf", mime_type="application/pdf"))))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual((fila.estado, fila.error, fila.url_externa), (EstadoAdjunto.LISTO, "", ""))
        self.assertEqual(fila.adjunto.archivo.read(), PDF)

    def test_falla_de_red_reintenta_sin_token(self):
        self.api.guion = [lambda r: httpx.ConnectError(f"sin conexión con {r.url}")]
        with self.assertLogs("djangom.bandeja.salida", "ERROR") as registro:
            self.webhook(self.update(valor=mensaje(document=archivo("D1", file_name="c.pdf"))))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual(fila.estado, EstadoAdjunto.PENDIENTE)
        self.assertTrue(fila.error)
        self.assertNotIn(TOKEN, fila.error)
        self.assertNotIn(TOKEN, "\n".join(registro.output))

    def test_archivo_de_mas_de_20_mb_queda_rechazado_con_motivo(self):
        self.api.guion = [error_api(400, "Bad Request: file is too big")]
        self.webhook(self.update(valor=mensaje(document=archivo("D1", file_name="c.pdf"))))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual(fila.estado, EstadoAdjunto.RECHAZADO)
        self.assertIn("20 MB", fila.error)

    def test_corta_la_descarga_que_pasa_del_tope(self):
        self.api.archivos["D1"] = ("documents/grande.pdf", PDF)
        with self.assertRaises(cliente.ErrorTelegram) as atrapado:
            cliente.Cliente(TOKEN).descargar("documents/grande.pdf", maximo=5)
        self.assertEqual(atrapado.exception.codigo, 413)

    def test_descarga_de_mas_queda_rechazada(self):
        with mock.patch.object(cliente.Cliente, "descargar", side_effect=cliente.ErrorTelegram("grande", codigo=413)):
            self.api.archivos["D1"] = ("documents/grande.pdf", PDF)
            self.webhook(self.update(valor=mensaje(document=archivo("D1", file_name="c.pdf"))))
        self.assertEqual(AdjuntoDeMensaje.objects.get().estado, EstadoAdjunto.RECHAZADO)

    def test_nota_de_voz_queda_lista_si_el_crm_agrega_la_extension(self):
        """Antes `djangom.adjuntos.firmas` no reconocía audio ni video, aunque el CRM agregara la extensión."""
        nota = b"OggS\x00\x02" + b"\x00" * 40
        self.api.archivos["Z1"] = ("voice/file_3.oga", nota)
        with self.settings(DJANGOM={**AJUSTES, "ADJUNTOS_EXTENSIONES": ["ogg"]}):
            self.webhook(self.update(valor=mensaje(voice=archivo("Z1", duration=1, mime_type="audio/ogg"))))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual(self.api.metodos(), ["getFile", "file_3.oga"])
        self.assertEqual((fila.estado, fila.error, fila.mime), (EstadoAdjunto.LISTO, "", "audio/ogg"))
        self.assertEqual(fila.adjunto.archivo.read(), nota)
        self.assertEqual(Mensaje.objects.get().tipo, "audio")

    def test_nota_de_voz_sin_la_extension_queda_rechazada_y_el_mensaje_entra(self):
        self.api.archivos["Z1"] = ("voice/file_3.oga", b"OggS\x00\x02" + b"\x00" * 40)
        self.webhook(self.update(valor=mensaje(voice=archivo("Z1", duration=1, mime_type="audio/ogg"))))
        self.assertEqual(AdjuntoDeMensaje.objects.get().estado, EstadoAdjunto.RECHAZADO)
        self.assertEqual(Mensaje.objects.get().tipo, "audio")

    def test_video_y_sticker_de_video_quedan_listos(self):
        webm = b"\x1a\x45\xdf\xa3\x9f\x42\x82\x84webm\x42\x87\x81\x04"
        mp4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
        self.api.archivos["V1"], self.api.archivos["S1"] = ("videos/a.mp4", mp4), ("stickers/a.webm", webm)
        with self.settings(DJANGOM={**AJUSTES, "ADJUNTOS_EXTENSIONES": ["mp4", "webm"]}):
            self.webhook(self.update(valor=mensaje(video=archivo("V1", duration=1, mime_type="video/mp4"))))
            self.webhook(self.update(valor=mensaje(mid=11, sticker=archivo("S1", is_video=True))))
        self.assertEqual(
            sorted(AdjuntoDeMensaje.objects.values_list("estado", "mime")),
            [(EstadoAdjunto.LISTO, "video/mp4"), (EstadoAdjunto.LISTO, "video/webm")],
        )
