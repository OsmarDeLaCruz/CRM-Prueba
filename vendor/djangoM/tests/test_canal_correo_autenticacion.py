"""djangom.canal_correo: un correo solo se liga al contacto de su dirección si la autenticación pasa. Lo demás entra a revisión,
sin contacto, sin bot y sin reglas, y nadie se cuela con una cabecera ni citando un hilo. La forma de `authentication` es la
que documenta Resend en GET /emails/receiving/{id}, consultada el 2026-11-06; ninguna prueba toca Resend real."""

from unittest import mock

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings

from djangom import acciones
from djangom.acciones.models import Evento
from djangom.auditoria.models import Registro
from djangom.bandeja import puente_bot
from djangom.bandeja import servicios as bandeja_servicios
from djangom.bandeja.models import Bandeja, Conversacion, EstadoConversacion, EstadoEntrega, IdentidadDeCanal, Mensaje
from djangom.canal_correo import cabeceras, servicios
from djangom.canal_correo.models import CorreoIgnorado
from djangom.contactos.models import Contacto
from tests.canal_correo_base import AJUSTES_CORREO, BaseCorreo

CLIENTE = "ana@cliente.test"
SIN_REVISION = "sin-autenticar:" + CLIENTE
PASA = {"spf": "pass", "dkim": "pass", "dmarc": "pass"}
GMAIL = {"spf": "pass", "dkim": "pass", "dmarc": "gray"}
SIN_DMARC = {"spf": "pass", "dkim": "gray", "dmarc": "gray"}
FALLA = {"spf": "fail", "dkim": "fail", "dmarc": "fail"}


def con(autenticacion) -> dict:
    return {"datos": {"authentication": autenticacion}}


class CriterioTests(SimpleTestCase):
    def test_que_cuenta_como_que_pasa(self):
        casos = [
            (PASA, ""),
            ({"dmarc": "pass"}, ""),
            (GMAIL, ""),
            (SIN_DMARC, "sin_politica"),
            ({"spf": "pass", "dmarc": "gray"}, "sin_politica"),
            (FALLA, "dmarc_fail"),
            ({"spf": "pass", "dkim": "pass", "dmarc": "fail"}, "dmarc_fail"),
            ({"dmarc": "processing_failed", "dkim": "pass"}, "indeterminado"),
            ({"dmarc": "unknown"}, "indeterminado"),
            ({"dmarc": "PASS"}, "indeterminado"),
            ({"spf": "pass", "dkim": "pass"}, "sin_dato"),
            (None, "sin_dato"),
            ({}, "sin_dato"),
            ("pass", "sin_dato"),
        ]  # fmt: skip
        for autenticacion, esperado in casos:
            with self.subTest(autenticacion=autenticacion):
                self.assertEqual(cabeceras.motivo_sin_autenticar(autenticacion), esperado)

    def test_un_remitente_no_puede_escoger_la_identidad_de_revision(self):
        for escrita in (SIN_REVISION, '"sin-autenticar:ana"@cliente.test'):
            self.assertFalse(cabeceras.es_sin_autenticar(cabeceras.normalizar_direccion(escrita)), escrita)


class Base(BaseCorreo):
    def setUp(self):
        super().setUp()
        self.contacto = Contacto.objects.create(nombre="Ana Cliente", correo=CLIENTE)

    def revision(self) -> Conversacion:
        return Conversacion.objects.get(bandeja=self.correo, identidad__id_externo=SIN_REVISION)

    def ejecutar(self, nombre, datos, *, via="web", usuario=None):
        with self.captureOnCommitCallbacks(execute=True):
            return acciones.ejecutar(nombre, usuario or self.ana, datos, via=via)

    def ligar(self, conversacion, contacto=None):
        return self.ejecutar("canal_correo.ligar_conversacion",
                             {"id": conversacion.pk, "contacto_id": (contacto or self.contacto).pk})  # fmt: skip

    def por_revisar(self) -> list:
        hecho = self.ejecutar("canal_correo.por_revisar", {"id": self.correo.pk})
        return hecho.salida["conversaciones"]


class EntradaTests(Base):
    def test_lo_que_pasa_se_liga_al_contacto(self):
        for n, autenticacion in enumerate((PASA, GMAIL)):
            with self.subTest(autenticacion=autenticacion):
                IdentidadDeCanal.objects.filter(bandeja=self.correo, conversaciones__isnull=True).delete()
                self.recibir(de=f"Ana <{CLIENTE}>", message_id=f"<ok{n}@c.test>", asunto=f"Asunto {n}", **con(autenticacion))
                identidad = self.ultimo().conversacion.identidad
                self.assertEqual((identidad.id_externo, identidad.contacto), (CLIENTE, self.contacto))
        self.assertEqual(self.por_revisar(), [])

    def test_lo_que_no_pasa_abre_conversacion_sin_contacto_y_con_su_motivo(self):
        casos = [
            (FALLA, "dmarc_fail"), (SIN_DMARC, "sin_politica"), ({"dmarc": "processing_failed"}, "indeterminado"),
            (None, "sin_dato"), ({}, "sin_dato"),
        ]  # fmt: skip
        for n, (autenticacion, motivo) in enumerate(casos):
            with self.subTest(autenticacion=autenticacion):
                Mensaje.objects.filter(bandeja=self.correo).delete()
                Conversacion.objects.filter(bandeja=self.correo).delete()
                self.recibir(de=CLIENTE, message_id=f"<no{n}@c.test>", texto="Quiero mi saldo", **con(autenticacion))
                mensaje = self.ultimo()
                identidad = mensaje.conversacion.identidad
                self.assertEqual((identidad.id_externo, identidad.contacto, mensaje.cuerpo), (SIN_REVISION, None, "Quiero mi saldo"))
                fila = self.por_revisar()[0]
                self.assertEqual(fila["id"], mensaje.conversacion_id)
                self.assertEqual(fila["revision"]["motivo"], motivo)
                self.assertEqual(fila["revision"]["detalle"], cabeceras.MOTIVOS_SIN_AUTENTICAR[motivo])
                self.assertEqual(fila["revision"]["direccion"], CLIENTE)
                visto = self.ejecutar("canal_correo.correo", {"id": mensaje.pk}).salida
                self.assertEqual(visto["revision"]["motivo"], motivo)
        self.assertFalse(CorreoIgnorado.objects.exists())

    def test_una_cabecera_escrita_por_el_remitente_no_autentica(self):
        forjadas = {"Authentication-Results": "mx.resend.com; dmarc=pass; dkim=pass; spf=pass", "Received-SPF": "pass"}
        self.recibir(de=CLIENTE, cabeceras=forjadas, **con(None))
        self.assertEqual(self.ultimo().conversacion.identidad.id_externo, SIN_REVISION)

    def test_una_cabecera_en_los_campos_de_la_api_tampoco(self):
        self.resend.correos["c1"] = {
            "id": "c1", "from": CLIENTE, "to": [cabeceras.normalizar_direccion(self.correo.config["direccion"])],
            "subject": "Hola", "text": "Texto", "message_id": "<c1@c.test>", "raw": None, "attachments": [],
            "headers": {"authentication-results": "mx; dmarc=pass", "x-authentication": "pass"},
        }  # fmt: skip
        self.webhook({"type": "email.received", "data": {"email_id": "c1", "to": self.resend.correos["c1"]["to"]}})
        self.assertEqual(self.ultimo().conversacion.identidad.id_externo, SIN_REVISION)

    def test_el_webhook_no_aporta_autenticacion(self):
        para = self.correo.config["direccion"]
        self.resend.correos["c2"] = {"id": "c2", "raw": None, "from": CLIENTE, "to": [para], "text": "x", "attachments": []}
        self.webhook({"type": "email.received", "data": {"email_id": "c2", "to": [para], "authentication": PASA}})
        self.assertEqual(self.ultimo().conversacion.identidad.id_externo, SIN_REVISION)

    def test_empate_propio_del_crm_tampoco_corre(self):
        empatar = mock.Mock(return_value=self.contacto)
        with override_settings(DJANGOM={**AJUSTES_CORREO, "BANDEJA_EMPATAR": empatar}):
            self.recibir(de=CLIENTE, **con(SIN_DMARC))
        empatar.assert_not_called()
        self.assertIsNone(self.revision().identidad.contacto)

    def test_un_falsificador_no_bloquea_el_correo_real_con_el_mismo_message_id(self):
        self.recibir(de=CLIENTE, message_id="<mismo@c.test>", texto="Falso", **con(FALLA))
        self.recibir(de=CLIENTE, message_id="<mismo@c.test>", texto="Real", **con(PASA))
        real = Conversacion.objects.get(bandeja=self.correo, identidad__id_externo=CLIENTE)
        self.assertEqual(real.mensajes.get().cuerpo, "Real")
        self.assertEqual(self.revision().mensajes.get().cuerpo, "Falso")

    @override_settings(DJANGOM={**AJUSTES_CORREO, "CORREO_RECHAZAR_DMARC": True})
    def test_el_crm_puede_descartar_lo_que_falla_dmarc(self):
        self.recibir(de=CLIENTE, **con(FALLA))
        self.assertFalse(Conversacion.objects.filter(bandeja=self.correo).exists())
        self.assertEqual(CorreoIgnorado.objects.get().motivo, "dmarc")
        self.recibir(de=CLIENTE, message_id="<b@c.test>", **con(SIN_DMARC))
        self.assertEqual(self.ultimo().conversacion.identidad.id_externo, SIN_REVISION)


class CitasTests(Base):
    def setUp(self):
        super().setUp()
        self.recibir(de=CLIENTE, message_id="<raiz@c.test>", asunto="Saldo", texto="Mi saldo", **con(PASA))
        self.real = self.ultimo().conversacion

    def test_citar_un_hilo_no_hereda_su_contacto_ni_entra_a_el(self):
        for n, cita in enumerate(({"In-Reply-To": "<raiz@c.test>"}, {"References": "<otra@c.test> <raiz@c.test>"})):
            with self.subTest(cita=cita):
                self.recibir(de=CLIENTE, message_id=f"<falso{n}@c.test>", asunto="Re: Saldo", texto=f"Falso {n}", cabeceras=cita,
                             **con(SIN_DMARC))  # fmt: skip
                mensaje = self.ultimo()
                self.assertEqual(mensaje.cuerpo, f"Falso {n}")
                self.assertNotEqual(mensaje.conversacion_id, self.real.pk)
                self.assertEqual(mensaje.conversacion.identidad.id_externo, SIN_REVISION)
                self.assertIsNone(mensaje.conversacion.identidad.contacto)
                self.assertEqual(servicios.revision_de(mensaje.conversacion)["cita_conversacion"], self.real.pk)
        self.assertEqual(self.real.mensajes.count(), 1)

    def test_el_asunto_tampoco_lo_mete_al_hilo(self):
        self.recibir(de=CLIENTE, message_id="<f@c.test>", asunto="Re: Saldo", texto="Falso", **con(SIN_DMARC))
        self.assertNotEqual(self.ultimo().conversacion_id, self.real.pk)
        self.assertEqual(self.real.mensajes.count(), 1)

    def test_lo_que_sigue_a_un_correo_en_revision_se_queda_en_esa_conversacion(self):
        self.recibir(de=CLIENTE, message_id="<r1@c.test>", asunto="Dudas", **con(SIN_DMARC))
        primera = self.ultimo().conversacion_id
        self.recibir(de=CLIENTE, message_id="<r2@c.test>", asunto="Re: Dudas", cabeceras={"In-Reply-To": "<r1@c.test>"},
                     **con(SIN_DMARC))  # fmt: skip
        self.assertEqual(self.ultimo().conversacion_id, primera)

    def test_uno_autenticado_no_entra_a_la_conversacion_en_revision(self):
        self.recibir(de=CLIENTE, message_id="<r1@c.test>", asunto="Dudas", **con(SIN_DMARC))
        en_revision = self.ultimo().conversacion_id
        self.recibir(de=CLIENTE, message_id="<a1@c.test>", asunto="Re: Dudas", cabeceras={"In-Reply-To": "<r1@c.test>"},
                     **con(PASA))  # fmt: skip
        mensaje = self.ultimo()
        self.assertNotEqual(mensaje.conversacion_id, en_revision)
        self.assertEqual(mensaje.conversacion.identidad.contacto, self.contacto)


@mock.patch.object(puente_bot, "bot_activo", return_value=True)
class SinAutomatizacionTests(Base):
    def setUp(self):
        super().setUp()
        Bandeja.objects.filter(pk=self.correo.pk).update(bot_id=1)
        self.correo.refresh_from_db()

    def test_el_bot_no_entra_y_ninguna_regla_se_entera(self, _):
        Evento.objects.all().delete()
        with mock.patch.object(puente_bot, "_de_bandeja", return_value=None) as de_bandeja:
            self.recibir(de=CLIENTE, **con(SIN_DMARC))
        de_bandeja.assert_called_once()
        self.assertFalse(de_bandeja.call_args.kwargs["crear"])
        self.assertFalse(self.revision().con_bot)
        self.assertFalse(Evento.objects.filter(nombre="bandeja.mensaje_recibido").exists())

    def test_lo_autenticado_si_va_al_bot(self, _):
        with mock.patch.object(puente_bot, "entregar"):
            self.recibir(de=CLIENTE, **con(PASA))
        self.assertTrue(self.ultimo().conversacion.con_bot)
        self.assertTrue(Evento.objects.filter(nombre="bandeja.mensaje_recibido").exists())

    def test_un_correo_nuevo_no_le_devuelve_el_bot_a_una_resuelta(self, _):
        self.recibir(de=CLIENTE, message_id="<r1@c.test>", asunto="Dudas", **con(SIN_DMARC))
        Conversacion.objects.filter(pk=self.revision().pk).update(estado=EstadoConversacion.RESUELTA)
        self.assertEqual(self.por_revisar(), [])
        self.recibir(de=CLIENTE, message_id="<r2@c.test>", asunto="Re: Dudas", cabeceras={"In-Reply-To": "<r1@c.test>"},
                     **con(SIN_DMARC))  # fmt: skip
        conversacion = self.revision()
        self.assertEqual((conversacion.estado, conversacion.con_bot), (EstadoConversacion.ABIERTA, False))
        self.assertEqual(len(self.por_revisar()), 1)

    def test_devolver_al_bot_se_niega_tambien_a_una_persona(self, _):
        self.recibir(de=CLIENTE, **con(SIN_DMARC))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "autenticación"):
            self.ejecutar("bandeja.devolver_al_bot", {"id": self.revision().pk})

    def test_lo_que_diga_el_bot_queda_fallido_sin_salir(self, _):
        self.recibir(de=CLIENTE, **con(SIN_DMARC))
        with self.captureOnCommitCallbacks(execute=True):
            puente_bot._salir(self.revision(), "Hola, soy el bot", usuario=None, por_bot=True)
        mensaje = self.ultimo()
        self.assertEqual((mensaje.por_bot, mensaje.estado), (True, EstadoEntrega.FALLIDO))
        self.assertEqual(self.resend.enviados, [])


class AgentesTests(Base):
    def setUp(self):
        super().setUp()
        self.recibir(de=CLIENTE, texto="Quiero mi saldo", **con(SIN_DMARC))
        self.conversacion = self.revision()

    def test_ninguna_via_de_agente_responde(self):
        for via in ("mcp", "rest", "cli", "asistente", "automatizacion"):
            with self.subTest(via=via), self.assertRaisesMessage(acciones.ReglaDeNegocio, "autenticación"):
                self.ejecutar("bandeja.responder", {"id": self.conversacion.pk, "texto": "Su saldo es..."}, via=via)
        self.assertEqual(self.resend.enviados, [])

    def test_una_persona_si_y_sale_a_la_direccion_sin_prefijo(self):
        self.ejecutar("bandeja.responder", {"id": self.conversacion.pk, "texto": "¿Es usted?"})
        self.assertEqual(len(self.resend.enviados), 1)
        self.assertEqual(self.resend.enviados[0]["datos"]["to"], [CLIENTE])
        self.assertEqual(self.ultimo().estado, EstadoEntrega.ENVIADO)

    def test_un_agente_no_reintenta_lo_que_fallo(self):
        self.ejecutar("bandeja.responder", {"id": self.conversacion.pk, "texto": "¿Es usted?"})
        mensaje = self.ultimo()
        Mensaje.objects.filter(pk=mensaje.pk).update(estado=EstadoEntrega.FALLIDO)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "autenticación"):
            self.ejecutar("bandeja.reintentar", {"id": mensaje.pk}, via="mcp")

    def test_las_opciones_de_envio_lo_dicen(self):
        salida = self.ejecutar("bandeja.opciones_de_envio", {"id": self.conversacion.pk}, via="mcp").salida
        self.assertIn("autenticación", salida["solo_personas"])

    def test_el_ligado_general_no_sirve_para_esta_identidad(self):
        for via in ("web", "mcp"):
            with self.subTest(via=via), self.assertRaisesMessage(acciones.ReglaDeNegocio, "ligar_conversacion"):
                self.ejecutar("bandeja.ligar_contacto", {"id": self.conversacion.identidad_id, "contacto_id": self.contacto.pk}, via=via)
        with self.assertRaises(ValidationError):
            bandeja_servicios.ligar_contacto(self.ana, self.conversacion.identidad, self.contacto)


class LigarTests(Base):
    def setUp(self):
        super().setUp()
        self.recibir(de="Ana <ana@cliente.test>", message_id="<r1@c.test>", asunto="Dudas", texto="Hola", **con(SIN_DMARC))
        self.conversacion = self.revision()

    def test_ningun_agente_liga(self):
        for via in ("mcp", "rest", "cli", "asistente", "automatizacion"):
            with self.subTest(via=via), self.assertRaises(acciones.FueraDeAlcance):
                self.ejecutar("canal_correo.ligar_conversacion", {"id": self.conversacion.pk, "contacto_id": self.contacto.pk}, via=via)
        self.assertEqual(self.revision().pk, self.conversacion.pk)

    def test_una_persona_la_liga_con_accion_evento_y_bitacora(self):
        hecho = self.ligar(self.conversacion)
        self.conversacion.refresh_from_db()
        identidad = self.conversacion.identidad
        ligada = f"ligada:{self.conversacion.pk}:{CLIENTE}"
        self.assertEqual((identidad.id_externo, identidad.contacto, identidad.correo), (ligada, self.contacto, CLIENTE))
        self.assertEqual(hecho.salida["contacto"], self.contacto.pk)
        self.assertTrue(Evento.objects.filter(nombre="canal_correo.conversacion_ligada").exists())
        self.assertTrue(Registro.objects.filter(object_id=str(self.conversacion.pk), origen="canal_correo").exists())
        self.assertEqual(self.conversacion.mensajes.count(), 1)
        self.assertEqual(self.por_revisar(), [])
        self.assertIsNone(servicios.revision_de(self.conversacion))

    def test_ya_ligada_se_le_contesta(self):
        self.ligar(self.conversacion)
        self.ejecutar("bandeja.responder", {"id": self.conversacion.pk, "texto": "Ya"}, via="mcp")
        self.assertEqual(self.resend.enviados[-1]["datos"]["to"], [CLIENTE])

    def test_el_siguiente_correo_sin_autenticar_vuelve_a_revision(self):
        self.ligar(self.conversacion)
        self.recibir(de=CLIENTE, message_id="<f1@c.test>", asunto="Re: Dudas", cabeceras={"In-Reply-To": "<r1@c.test>"},
                     texto="Falso", **con(SIN_DMARC))  # fmt: skip
        mensaje = self.ultimo()
        self.assertNotEqual(mensaje.conversacion_id, self.conversacion.pk)
        self.assertEqual(mensaje.conversacion.identidad.id_externo, SIN_REVISION)
        self.assertIsNone(mensaje.conversacion.identidad.contacto)
        self.assertEqual(servicios.revision_de(mensaje.conversacion)["cita_conversacion"], self.conversacion.pk)

    def test_atendida_por_una_persona_no_vuelve_al_bot(self):
        Bandeja.objects.filter(pk=self.correo.pk).update(bot_id=1)
        with mock.patch.object(puente_bot, "bot_activo", return_value=True):
            self.ejecutar("bandeja.tomar", {"id": self.conversacion.pk})
            self.assertFalse(self.ligar(self.conversacion).salida["con_bot"])

    def test_identidad_real_de_otro_contacto_es_rechazo(self):
        otro = Contacto.objects.create(nombre="Otro", correo="otro@cliente.test")
        IdentidadDeCanal.objects.create(bandeja=self.correo, id_externo=CLIENTE, correo=CLIENTE, contacto=otro)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "otro contacto"):
            self.ligar(self.conversacion)
        self.assertEqual(self.revision().pk, self.conversacion.pk)

    def test_identidad_real_sin_contacto_no_lo_recibe(self):
        real = IdentidadDeCanal.objects.create(bandeja=self.correo, id_externo=CLIENTE, correo=CLIENTE)
        self.ligar(self.conversacion)
        real.refresh_from_db()
        self.assertIsNone(real.contacto)

    def test_una_conversacion_normal_no_se_liga(self):
        self.recibir(de="beto@cliente.test", message_id="<b@c.test>", **con(PASA))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no está en revisión"):
            self.ligar(self.ultimo().conversacion)

    def test_permisos_y_alcance(self):
        datos = {"id": self.conversacion.pk, "contacto_id": self.contacto.pk}
        with self.assertRaises(acciones.SinPermiso):
            self.ejecutar("canal_correo.ligar_conversacion", datos, usuario=self.lector)
        with self.assertRaises(acciones.NoEncontrado):
            self.ejecutar("canal_correo.ligar_conversacion", datos, usuario=self.beto)
        self.assertEqual(self.revision().pk, self.conversacion.pk)

    def test_contacto_inexistente_es_rechazo(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Ese contacto no existe"):
            self.ejecutar("canal_correo.ligar_conversacion", {"id": self.conversacion.pk, "contacto_id": 999999})
