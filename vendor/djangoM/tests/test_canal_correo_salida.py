"""djangom.canal_correo hacia afuera: cabeceras de hilo, inyección, reintentos, rebotes y quejas, y acciones."""

import base64

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import SimpleTestCase

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import canales, salida
from djangom.bandeja import servicios as bandeja_servicios
from djangom.bandeja.models import AcuseAdelantado, Conversacion, EstadoEntrega, IdentidadDeCanal, Mensaje
from djangom.canal_correo import acciones as acciones_correo
from djangom.canal_correo import servicios
from djangom.canal_correo.models import CorreoDeMensaje, CorreoIgnorado, Supresion
from djangom.conf import ajuste
from tests.canal_correo_base import PROPIA, BaseCorreo, respuesta

CONTRATO = {
    "canal_correo.correo": ("lee", "bandeja.ver"),
    "canal_correo.ignorados": ("lee", "bandeja.ver"),
    "canal_correo.iniciar": ("escribe", "bandeja.editar"),
    "canal_correo.ligar_conversacion": ("escribe", "bandeja.editar"),
    "canal_correo.por_revisar": ("lee", "bandeja.ver"),
    "canal_correo.quitar_supresion": ("configuracion", "bandeja.administrar"),
    "canal_correo.suprimir": ("configuracion", "bandeja.administrar"),
    "canal_correo.supresiones": ("lee", "bandeja.ver"),
}


class Salida(BaseCorreo):
    def responder(self, conversacion=None, texto="Con gusto", **kwargs):
        conversacion = conversacion or Conversacion.objects.get(bandeja=self.correo)
        with self.captureOnCommitCallbacks(execute=True):
            mensaje = bandeja_servicios.responder(self.ana, conversacion, texto, **kwargs)
        mensaje.refresh_from_db()
        return mensaje

    def directa(self, direccion="ana@cliente.test", nombre="", hilo="h") -> Conversacion:
        identidad, _ = IdentidadDeCanal.objects.get_or_create(bandeja=self.correo, id_externo=direccion,
                                                              defaults={"nombre_visible": nombre})  # fmt: skip
        return Conversacion.objects.create(bandeja=self.correo, identidad=identidad, hilo_externo=hilo)


class CabecerasDeSalidaTests(Salida):
    def test_respuesta_lleva_cabeceras_de_hilo_y_asunto(self):
        self.recibir(message_id="<1@c.test>", asunto="Cotización", cabeceras={"References": "<0@c.test>"})
        m = self.responder()
        envio = self.resend.enviados[-1]
        datos = envio["datos"]
        self.assertTrue(envio["url"].endswith("/emails"))
        self.assertEqual(datos["to"], ["ana@cliente.test"])
        self.assertEqual(datos["from"], f"Ventas <{PROPIA}>")
        self.assertEqual(datos["subject"], "Re: Cotización")
        self.assertEqual(datos["text"], "Con gusto")
        self.assertEqual(datos["headers"]["In-Reply-To"], "<1@c.test>")
        self.assertEqual(datos["headers"]["References"], "<0@c.test> <1@c.test>")
        self.assertEqual(datos["headers"]["Message-ID"], f"<{m.clave_envio}@correo.ejemplo.test>")
        self.assertEqual(envio["headers"]["Idempotency-Key"], str(m.clave_envio))
        self.assertIsNotNone(envio["timeout"])
        self.assertEqual((m.estado, m.id_externo), (EstadoEntrega.ENVIADO, "re-1"))

    def test_no_repite_el_re(self):
        self.recibir(message_id="<1@c.test>", asunto="RE: Cotización")
        self.responder()
        self.assertEqual(self.resend.enviados[-1]["datos"]["subject"], "RE: Cotización")

    def test_la_respuesta_del_cliente_a_lo_nuestro_vuelve_al_hilo(self):
        self.recibir(message_id="<1@c.test>")
        m = self.responder()
        self.recibir(message_id="<2@c.test>", cabeceras={"In-Reply-To": f"<{m.clave_envio}@correo.ejemplo.test>"})
        self.assertEqual(Conversacion.objects.filter(bandeja=self.correo).count(), 1)
        self.assertEqual(Mensaje.objects.filter(bandeja=self.correo).count(), 3)

    def test_si_resend_cambia_el_message_id_se_cita_el_que_salio(self):
        self.recibir(message_id="<1@c.test>")
        m = self.responder()
        self.acuse("email.sent", m.id_externo, message_id="<real@ses.test>")
        self.recibir(message_id="<2@c.test>", cabeceras={"In-Reply-To": "<real@ses.test>"})
        self.assertEqual(Conversacion.objects.filter(bandeja=self.correo).count(), 1)
        self.recibir(message_id="<3@c.test>", cabeceras={"In-Reply-To": "<2@c.test>"})
        self.responder()
        self.assertIn("<real@ses.test>", self.resend.enviados[-1]["datos"]["headers"]["References"])

    def test_acuse_que_le_gana_a_la_respuesta_de_enviar_no_pierde_el_alias(self):
        self.acuse("email.sent", "re-1", message_id="<real@ses.test>")
        self.assertTrue(AcuseAdelantado.objects.filter(id_externo="re-1").exists())
        self.recibir(message_id="<1@c.test>")
        m = self.responder()
        fila = CorreoDeMensaje.objects.get(id_externo="re-1")
        self.assertEqual(fila.message_id_proveedor, "<real@ses.test>")
        self.assertEqual(fila.message_id, f"<{m.clave_envio}@correo.ejemplo.test>")

    def test_id_respuesta_a_de_otra_conversacion_no_se_cita(self):
        self.recibir(message_id="<1@c.test>", asunto="Uno")
        self.recibir(de="beto@cliente.test", message_id="<2@c.test>", asunto="Dos")
        ajeno = Mensaje.objects.get(conversacion__identidad__id_externo="beto@cliente.test")
        c = Conversacion.objects.get(identidad__id_externo="ana@cliente.test")
        self.responder(c, id_respuesta_a=ajeno.id_externo)
        self.assertEqual(self.resend.enviados[-1]["datos"]["headers"]["In-Reply-To"], "<1@c.test>")

    def test_id_respuesta_a_del_hilo_elige_ese_mensaje(self):
        self.recibir(message_id="<1@c.test>")
        primero = self.ultimo()
        self.recibir(message_id="<2@c.test>", cabeceras={"In-Reply-To": "<1@c.test>"})
        self.responder(id_respuesta_a=primero.id_externo)
        self.assertEqual(self.resend.enviados[-1]["datos"]["headers"]["In-Reply-To"], "<1@c.test>")

    def test_adjuntos_salen_con_su_tipo(self):
        c = self.directa()
        pdf = ContentFile(b"%PDF-1.4\n", name="f.pdf")
        self.responder(c, "Va", archivos=[pdf])
        adjunto = self.resend.enviados[-1]["datos"]["attachments"][0]
        self.assertEqual((adjunto["filename"], adjunto["content_type"]), ("f.pdf", "application/pdf"))
        self.assertEqual(base64.b64decode(adjunto["content"]), b"%PDF-1.4\n")
        self.assertTrue(adjuntos.adjuntos_de(self.ultimo()).exists())

    def test_capacidades_del_canal(self):
        capacidades = canales.obtener("correo").capacidades
        self.assertTrue(capacidades.iniciar_conversacion and capacidades.hilos and capacidades.acuses_entrega)
        self.assertFalse(capacidades.plantillas or capacidades.acuses_lectura)
        self.assertIsNone(capacidades.ventana_horas)


class InyeccionTests(Salida):
    def assert_sin_saltos(self, valor):
        if isinstance(valor, dict):
            for clave, v in valor.items():
                self.assert_sin_saltos(clave)
                self.assert_sin_saltos(v)
        elif isinstance(valor, list):
            for v in valor:
                self.assert_sin_saltos(v)
        else:
            self.assertNotRegex(str(valor), r"[\r\n]")

    def cabeceras_del_envio(self):
        datos = self.resend.enviados[-1]["datos"]
        return {k: v for k, v in datos.items() if k not in ("text", "html", "attachments")}

    def test_asunto_con_crlf_del_tercero_no_inyecta(self):
        self.resend.correos["c1"] = {
            "id": "c1", "from": "ana@cliente.test", "subject": "Hola\r\nBcc: robo@malo.test\r\n\r\nCuerpo", "text": "x",
            "message_id": "<1@c.test>",
        }  # fmt: skip
        self.webhook({"type": "email.received", "data": {"email_id": "c1", "to": [PROPIA]}})
        self.responder()
        cabeceras = self.cabeceras_del_envio()
        self.assert_sin_saltos(cabeceras)
        self.assertNotIn("bcc", cabeceras)
        self.assertEqual(cabeceras["subject"], "Re: Hola Bcc: robo@malo.test Cuerpo")

    def test_direccion_con_crlf_no_sale(self):
        c = self.directa("ana@cliente.test\r\nBcc: robo@malo.test")
        m = self.responder(c)
        self.assertEqual(self.resend.enviados, [])
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)

    def test_nombre_de_bandeja_con_crlf(self):
        self.correo.config = {"direccion": PROPIA, "nombre_remitente": "Ventas\r\nBcc: robo@malo.test"}
        self.correo.save()
        self.responder(self.directa())
        cabeceras = self.cabeceras_del_envio()
        self.assert_sin_saltos(cabeceras)
        self.assertNotIn("bcc", cabeceras)
        self.assertEqual(cabeceras["to"], ["ana@cliente.test"])

    def test_asunto_inicial_con_crlf(self):
        with self.captureOnCommitCallbacks(execute=True):
            servicios.iniciar(self.ana, self.correo, "ana@cliente.test", asunto="Hola\nBcc: robo@malo.test", texto="x")
        self.assert_sin_saltos(self.cabeceras_del_envio())

    def test_referencias_con_crlf_se_descartan(self):
        CorreoDeMensaje.objects.create(bandeja=self.correo, id_externo="ext-1", message_id="<ok@c.test>",
                                       referencias="<bien@c.test>\r\nBcc: robo@malo.test <x\r\ny@c.test>")  # fmt: skip
        c = self.directa()
        Mensaje.objects.create(bandeja=self.correo, conversacion=c, direccion="entrante", id_externo="ext-1")
        self.responder(c)
        cabeceras = self.cabeceras_del_envio()
        self.assert_sin_saltos(cabeceras)
        self.assertEqual(cabeceras["headers"]["References"], "<bien@c.test> <ok@c.test>")

    def test_message_id_con_crlf_del_tercero_no_llega_a_la_salida(self):
        CorreoDeMensaje.objects.create(bandeja=self.correo, id_externo="ext-1", message_id="<a@c.test>\r\nBcc: x@y.test")
        c = self.directa()
        Mensaje.objects.create(bandeja=self.correo, conversacion=c, direccion="entrante", id_externo="ext-1")
        self.responder(c)
        cabeceras = self.cabeceras_del_envio()
        self.assert_sin_saltos(cabeceras)
        self.assertEqual(cabeceras["headers"]["In-Reply-To"], "<a@c.test>")


class ErroresDeEnvioTests(Salida):
    def test_429_reintenta_con_la_espera_de_resend(self):
        self.resend.guion_envio.append(respuesta({"message": "lento"}, 429, {"retry-after": "120"}))
        m = self.responder(self.directa())
        self.assertEqual(m.estado, EstadoEntrega.EN_COLA)
        self.assertGreaterEqual((m.proximo_intento - m.creado).total_seconds(), 110)

    def test_500_reintenta(self):
        self.resend.guion_envio.append(respuesta({"message": "caído"}, 500))
        self.assertEqual(self.responder(self.directa()).estado, EstadoEntrega.EN_COLA)

    def test_422_es_definitivo(self):
        self.resend.guion_envio.append(respuesta({"message": "dominio sin verificar"}, 422))
        m = self.responder(self.directa())
        self.assertEqual(m.estado, EstadoEntrega.FALLIDO)
        self.assertIn("dominio sin verificar", m.error)

    def test_sin_direccion_propia_es_definitivo(self):
        self.correo.config = {}
        self.correo.save()
        self.assertEqual(self.responder(self.directa()).estado, EstadoEntrega.FALLIDO)
        self.assertEqual(self.resend.enviados, [])


class BuclesTests(Salida):
    def del_bot(self, conversacion, texto="Respuesta automática"):
        with self.captureOnCommitCallbacks(execute=True):
            mensaje = salida.crear_saliente(conversacion, cuerpo=texto, por_bot=True, contaminado=True)
        mensaje.refresh_from_db()
        return mensaje

    def test_el_bot_se_identifica_como_automatico(self):
        self.del_bot(self.directa())
        cabeceras = self.resend.enviados[-1]["datos"]["headers"]
        self.assertEqual((cabeceras["Auto-Submitted"], cabeceras["X-Auto-Response-Suppress"]), ("auto-replied", "All"))

    def test_una_persona_no_lleva_auto_submitted(self):
        self.responder(self.directa())
        self.assertNotIn("Auto-Submitted", self.resend.enviados[-1]["datos"]["headers"])

    def test_tope_del_bot_por_hora_corta_el_bucle(self):
        c = self.directa()
        tope = int(ajuste("CORREO_BOT_TOPE_HORA", 10))
        for _ in range(tope):
            self.assertEqual(self.del_bot(c).estado, EstadoEntrega.ENVIADO)
        extra = self.del_bot(c)
        self.assertEqual(extra.estado, EstadoEntrega.FALLIDO)
        self.assertIn("bucle", extra.error)
        self.assertEqual(len(self.resend.enviados), tope)
        self.assertEqual(self.responder(c).estado, EstadoEntrega.ENVIADO)


class AcusesTests(Salida):
    def mandado(self):
        return self.responder(self.directa())

    def estado(self, m):
        m.refresh_from_db()
        return m.estado

    def test_entregado_avanza(self):
        m = self.mandado()
        self.acuse("email.delivered", m.id_externo)
        self.assertEqual(self.estado(m), EstadoEntrega.ENTREGADO)

    def test_rebote_duro_falla_y_suprime(self):
        m = self.mandado()
        self.acuse("email.bounced", m.id_externo, to=["ANA@cliente.test"],
                   bounce={"type": "Permanent", "subType": "General", "message": "550 no existe"})  # fmt: skip
        self.assertEqual(self.estado(m), EstadoEntrega.FALLIDO)
        self.assertEqual(m.error, "550 no existe")
        fila = CorreoDeMensaje.objects.get(id_externo=m.id_externo)
        self.assertEqual((fila.incidencia, fila.incidencia_detalle), ("rebote", "550 no existe"))
        supresion = Supresion.objects.get(bandeja=self.correo)
        self.assertEqual((supresion.direccion, supresion.motivo), ("ana@cliente.test", "rebote"))
        self.assertTrue(Evento.objects.filter(nombre="canal_correo.direccion_suprimida").exists())
        self.assertTrue(Evento.objects.filter(nombre="bandeja.envio_fallido").exists())

    def test_lo_siguiente_a_una_suprimida_no_sale(self):
        m = self.mandado()
        self.acuse("email.bounced", m.id_externo, bounce={"type": "Permanent", "message": "550"})
        enviados = len(self.resend.enviados)
        siguiente = self.responder(m.conversacion)
        self.assertEqual(siguiente.estado, EstadoEntrega.FALLIDO)
        self.assertIn("suprimida", siguiente.error)
        self.assertEqual(len(self.resend.enviados), enviados)

    def test_rebote_transitorio_falla_sin_suprimir(self):
        m = self.mandado()
        self.acuse("email.bounced", m.id_externo, bounce={"type": "Transient", "subType": "MailboxFull", "message": "lleno"})
        self.assertEqual(self.estado(m), EstadoEntrega.FALLIDO)
        self.assertFalse(Supresion.objects.exists())

    def test_rebote_no_regresa_lo_entregado_pero_queda_anotado(self):
        m = self.mandado()
        self.acuse("email.delivered", m.id_externo)
        self.acuse("email.bounced", m.id_externo, bounce={"type": "Permanent", "message": "tarde"})
        self.assertEqual(self.estado(m), EstadoEntrega.ENTREGADO)
        self.assertEqual(CorreoDeMensaje.objects.get(id_externo=m.id_externo).incidencia, "rebote")
        self.assertTrue(Supresion.objects.exists())

    def test_entregado_tras_rebote_avanza_porque_prueba_que_llego(self):
        m = self.mandado()
        self.acuse("email.bounced", m.id_externo, bounce={"type": "Transient", "message": "x"})
        self.acuse("email.delivered", m.id_externo)
        self.assertEqual(self.estado(m), EstadoEntrega.ENTREGADO)

    def test_enviado_tardio_no_regresa(self):
        m = self.mandado()
        self.acuse("email.delivered", m.id_externo)
        self.acuse("email.sent", m.id_externo)
        self.assertEqual(self.estado(m), EstadoEntrega.ENTREGADO)

    def test_queja_prueba_entrega_y_suprime(self):
        m = self.mandado()
        self.acuse("email.complained", m.id_externo)
        self.assertEqual(self.estado(m), EstadoEntrega.ENTREGADO)
        self.assertEqual(CorreoDeMensaje.objects.get(id_externo=m.id_externo).incidencia, "queja")
        self.assertEqual(Supresion.objects.get().motivo, "queja")

    def test_rebote_tras_queja_no_baja_la_incidencia(self):
        m = self.mandado()
        self.acuse("email.complained", m.id_externo)
        self.acuse("email.bounced", m.id_externo, bounce={"type": "Permanent", "message": "x"})
        self.assertEqual(CorreoDeMensaje.objects.get(id_externo=m.id_externo).incidencia, "queja")
        self.assertEqual(Supresion.objects.get().motivo, "queja")

    def test_suprimido_por_resend(self):
        m = self.mandado()
        self.acuse("email.suppressed", m.id_externo)
        self.assertEqual(self.estado(m), EstadoEntrega.FALLIDO)
        self.assertEqual(Supresion.objects.get().motivo, "proveedor")

    def test_failed_lleva_su_motivo(self):
        m = self.mandado()
        self.acuse("email.failed", m.id_externo, failed={"reason": "Dominio sin verificar"})
        self.assertEqual(self.estado(m), EstadoEntrega.FALLIDO)
        self.assertEqual(m.error, "Dominio sin verificar")

    def test_acuse_duplicado_no_hace_nada(self):
        m = self.mandado()
        for _ in range(2):
            self.acuse("email.bounced", m.id_externo, svix_id="msg_r", bounce={"type": "Permanent", "message": "x"})
        self.assertEqual(Supresion.objects.count(), 1)
        self.assertEqual(Evento.objects.filter(nombre="canal_correo.direccion_suprimida").count(), 1)

    def test_acuse_de_otra_direccion_de_la_cuenta_se_ignora(self):
        m = self.mandado()
        self.webhook({"type": "email.bounced", "data": {
            "email_id": m.id_externo, "from": "otra@correo.ejemplo.test", "to": ["ana@cliente.test"],
            "bounce": {"type": "Permanent", "message": "x"},
        }})  # fmt: skip
        self.assertEqual(self.estado(m), EstadoEntrega.ENVIADO)
        self.assertFalse(Supresion.objects.exists())

    def test_abierto_y_clic_no_cambian_nada(self):
        m = self.mandado()
        for tipo in ("email.opened", "email.clicked", "email.delivery_delayed"):
            self.acuse(tipo, m.id_externo)
        self.assertEqual(self.estado(m), EstadoEntrega.ENVIADO)


class PingTests(BaseCorreo):
    def test_ping_bien_y_mal(self):
        canal = canales.obtener("correo")
        self.resend.descargas["https://api.resend.com/domains"] = respuesta({"data": []})
        self.assertTrue(canal.ping(self.correo).ok)
        self.resend.descargas["https://api.resend.com/domains"] = respuesta({"message": "llave"}, 401)
        salud = canal.ping(self.correo)
        self.assertFalse(salud.ok)
        self.assertNotIn("re_prueba", salud.detalle)


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_correo.SIN_ACCION), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("canal_correo.")}
        self.assertEqual(propias, CONTRATO)


class AccionesTests(Salida):
    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp")

    def test_iniciar_normaliza_y_abre_conversacion_propia(self):
        with self.captureOnCommitCallbacks(execute=True):
            hecho = self.correr("canal_correo.iniciar", self.ana, {
                "id": self.correo.pk, "direccion": "Ana@Cliente.TEST", "asunto": "Propuesta", "texto": "Hola",
            })  # fmt: skip
        m = Mensaje.objects.get(pk=hecho.salida["id"])
        self.assertEqual(m.conversacion.identidad.id_externo, "ana@cliente.test")
        self.assertEqual(m.estado, EstadoEntrega.ENVIADO)
        datos = self.resend.enviados[-1]["datos"]
        self.assertEqual(datos["subject"], "Propuesta")
        self.assertNotIn("In-Reply-To", datos["headers"])
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertTrue(Evento.objects.filter(nombre="canal_correo.iniciado").exists())

    def test_cada_inicio_es_su_conversacion_y_la_respuesta_vuelve_a_ella(self):
        with self.captureOnCommitCallbacks(execute=True):
            primero = servicios.iniciar(self.ana, self.correo, "ana@cliente.test", asunto="Uno", texto="a")
            servicios.iniciar(self.ana, self.correo, "ana@cliente.test", asunto="Dos", texto="b")
        self.assertEqual(Conversacion.objects.filter(bandeja=self.correo).count(), 2)
        primero.refresh_from_db()
        self.recibir(message_id="<r@c.test>", asunto="Re: Uno",
                     cabeceras={"In-Reply-To": f"<{primero.clave_envio}@correo.ejemplo.test>"})  # fmt: skip
        self.assertEqual(Conversacion.objects.filter(bandeja=self.correo).count(), 2)
        self.assertEqual(primero.conversacion.mensajes.count(), 2)

    def test_bandeja_iniciar_normaliza_la_direccion_como_la_entrada(self):
        """Límite de PROJECT_STATUS (`bandeja.iniciar` no normalizaba): con mayúsculas y espacios, la respuesta autenticada
        cae en la misma identidad y conversación."""
        with self.captureOnCommitCallbacks(execute=True):
            m = bandeja_servicios.iniciar(self.ana, self.correo, "  Ana@Cliente.TEST ", texto="Hola")
        self.assertEqual(m.conversacion.identidad.id_externo, "ana@cliente.test")
        m.refresh_from_db()
        self.recibir(message_id="<r2@c.test>", asunto="Re: Hola",
                     cabeceras={"In-Reply-To": f"<{m.clave_envio}@correo.ejemplo.test>"})  # fmt: skip
        self.assertEqual(Conversacion.objects.filter(bandeja=self.correo).count(), 1)
        self.assertEqual(m.conversacion.mensajes.count(), 2)

    def test_bandeja_iniciar_rechaza_direccion_invalida(self):
        with self.assertRaises(ValidationError) as error:
            bandeja_servicios.iniciar(self.ana, self.correo, "no es correo", texto="Hola")
        self.assertIn("id_externo", error.exception.message_dict)

    def test_iniciar_rechaza_direccion_mala_y_otra_bandeja(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_correo.iniciar", self.ana, {"id": self.correo.pk, "direccion": "a@b.test\r\nBcc: c@d.test",
                                                           "asunto": "x", "texto": "y"})  # fmt: skip
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_correo.iniciar", self.jefe, {"id": self.bandeja.pk, "direccion": "a@b.test", "asunto": "x",
                                                            "texto": "y"})  # fmt: skip

    def test_lector_no_inicia_y_lo_ajeno_no_existe(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_correo.iniciar", self.lector, {"id": self.correo.pk, "direccion": "a@b.test", "asunto": "x"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_correo.iniciar", self.ana, {"id": self.ajena.pk, "direccion": "a@b.test", "asunto": "x"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_correo.ignorados", self.ana, {"id": self.ajena.pk})

    def test_correo_es_contaminado_y_trae_html_limpio(self):
        self.recibir(asunto="Hola", texto=None, html="<p>Hi<script>x()</script></p>")
        m = self.ultimo()
        hecho = self.correr("canal_correo.correo", self.lector, {"id": m.pk})
        self.assertTrue(hecho.salida["contaminado"])
        self.assertEqual(hecho.salida["asunto"], "Hola")
        self.assertEqual(hecho.salida["html"].strip(), "<p>Hi</p>")

    def test_correo_de_otra_bandeja_no_se_encuentra(self):
        self.recibir(para="otra@correo.ejemplo.test", bandeja=self.ajena)
        ajeno = Mensaje.objects.get(bandeja=self.ajena)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_correo.correo", self.ana, {"id": ajeno.pk})

    def test_mensaje_sin_correo(self):
        c = self.directa()
        nota = Mensaje.objects.create(bandeja=self.correo, conversacion=c, direccion="nota")
        self.assertFalse(self.correr("canal_correo.correo", self.ana, {"id": nota.pk}).salida["es_correo"])

    def test_suprimir_listar_y_quitar(self):
        hecho = self.correr("canal_correo.suprimir", self.jefe, {"id": self.correo.pk, "direccion": "ANA@cliente.test"})
        self.assertEqual(hecho.salida["direccion"], "ana@cliente.test")
        self.assertTrue(Evento.objects.filter(nombre="canal_correo.suprimida").exists())
        repetido = self.correr("canal_correo.suprimir", self.jefe, {"id": self.correo.pk, "direccion": "ana@cliente.test"})
        self.assertEqual(repetido.salida["id"], hecho.salida["id"])
        lista = self.correr("canal_correo.supresiones", self.ana, {"id": self.correo.pk})
        self.assertEqual((lista.salida["total"], lista.salida["supresiones"][0]["motivo"]), (1, "manual"))
        self.correr("canal_correo.quitar_supresion", self.jefe, {"id": hecho.salida["id"]})
        self.assertFalse(Supresion.objects.exists())
        self.assertTrue(Evento.objects.filter(nombre="canal_correo.supresion_quitada").exists())

    def test_agente_no_quita_supresiones(self):
        hecho = self.correr("canal_correo.suprimir", self.jefe, {"id": self.correo.pk, "direccion": "a@b.test"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_correo.quitar_supresion", self.ana, {"id": hecho.salida["id"]})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_correo.suprimir", self.ana, {"id": self.correo.pk, "direccion": "c@d.test"})

    def test_ignorados_se_leen(self):
        self.recibir(cabeceras={"Auto-Submitted": "auto-replied"}, asunto="Fuera de oficina")
        hecho = self.correr("canal_correo.ignorados", self.lector, {"id": self.correo.pk})
        fila = hecho.salida["ignorados"][0]
        self.assertEqual((fila["motivo"], fila["asunto"], fila["contaminado"]), ("autorrespuesta", "Fuera de oficina", True))
        self.assertEqual(CorreoIgnorado.objects.count(), 1)
