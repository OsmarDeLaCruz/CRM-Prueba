"""Paridad de djangom.meta y djangom.canal_whatsapp: todo lo que hacen sale como acción, con su permiso y su alcance."""

import httpx
from django.test import SimpleTestCase, override_settings

from djangom import acciones, contexto
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.bandeja import canales
from djangom.bandeja.models import AdjuntoDeMensaje, Bandeja, Conversacion, EstadoAdjunto, IdentidadDeCanal, Mensaje
from djangom.canal_whatsapp import acciones as acciones_wa
from djangom.canal_whatsapp import servicios as servicios_wa
from djangom.canal_whatsapp.models import PlantillaWhatsapp
from djangom.meta import acciones as acciones_meta
from djangom.meta import servicios as servicios_meta
from djangom.meta import tokens
from djangom.meta.models import CuentaMeta, EstadoEvento, EventoMeta
from tests.meta_base import NUMERO, WABA, BaseMeta, ajustes, error_graph, fixture

CONTRATO_META = {
    "meta.altas": ("lee", "meta.administrar"),
    "meta.barrer": ("configuracion", "meta.administrar"),
    "meta.descartar_alta": ("destructiva", "meta.administrar"),
    "meta.reanudar_alta": ("configuracion", "meta.administrar"),
    "meta.recibir_alta": ("configuracion", "meta.administrar"),
    "meta.crear_cuenta": ("configuracion", "meta.administrar"),
    "meta.cuentas": ("lee", "meta.ver"),
    "meta.eliminar_cuenta": ("destructiva", "meta.administrar"),
    "meta.evento": ("lee", "meta.administrar"),
    "meta.eventos": ("lee", "meta.administrar"),
    "meta.reemplazar_token": ("configuracion", "meta.administrar"),
    "meta.reenrutar_evento": ("configuracion", "meta.administrar"),
    "meta.renovar_token": ("configuracion", "meta.administrar"),
    "meta.verificar_token": ("configuracion", "meta.administrar"),
}
CONTRATO_WA = {
    "canal_whatsapp.conectar": ("configuracion", "bandeja.administrar"),
    "canal_whatsapp.enviar_plantilla": ("escribe", "bandeja.editar"),
    "canal_whatsapp.iniciar_con_plantilla": ("escribe", "bandeja.editar"),
    "canal_whatsapp.plantillas": ("lee", "bandeja.ver"),
    "canal_whatsapp.redescargar_adjunto": ("escribe", "bandeja.editar"),
    "canal_whatsapp.sincronizar_plantillas": ("configuracion", "bandeja.administrar"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios_meta, acciones_meta.SIN_ACCION), [])
        self.assertEqual(paridad.huecos(servicios_wa, acciones_wa.SIN_ACCION), [])

    def test_contrato_del_catalogo(self):
        for prefijo, contrato in (("meta.", CONTRATO_META), ("canal_whatsapp.", CONTRATO_WA)):
            propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith(prefijo)}
            self.assertEqual(propias, contrato)

    def test_lo_que_sale_a_meta_se_declara_externo(self):
        for nombre in ("meta.renovar_token", "meta.verificar_token", "canal_whatsapp.sincronizar_plantillas",
                       "canal_whatsapp.enviar_plantilla", "canal_whatsapp.iniciar_con_plantilla"):  # fmt: skip
            self.assertTrue(registro.obtener(nombre).externa, nombre)


class MetaAccionesTests(BaseMeta):
    def correr(self, nombre, usuario, datos=None):
        with self.captureOnCommitCallbacks(execute=True):
            return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertTrue(Evento.objects.filter(nombre=evento).exists())

    def test_cuentas_no_sacan_el_token(self):
        hecho = self.correr("meta.cuentas", self.lector)
        self.assertEqual(hecho.salida["cuentas"][0]["clave"], "principal")
        self.assertNotIn("token", " ".join(hecho.salida["cuentas"][0]))

    def test_crear_cifra_y_deja_bitacora(self):
        hecho = self.correr("meta.crear_cuenta", self.jefe, {"clave": "nueva", "nombre": "N", "tipo": "whatsapp", "token": "T"})
        self.bitacora(hecho, "meta.cuenta_creada")
        self.assertEqual(tokens.token_de(CuentaMeta.objects.get(clave="nueva")), "T")

    def test_clave_repetida_y_via_desconocida_se_rechazan(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("meta.crear_cuenta", self.jefe, {"clave": "principal", "nombre": "N", "tipo": "w", "token": "T"})
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("meta.crear_cuenta", self.jefe, {"clave": "x", "nombre": "N", "tipo": "w", "token": "T", "renovacion": "magia"})

    def test_lector_y_agente_no_tocan_tokens(self):
        for usuario in (self.lector, self.ana):
            with self.assertRaises(acciones.SinPermiso):
                self.correr("meta.reemplazar_token", usuario, {"id": self.cuenta.pk, "token": "T"})

    def test_quien_no_es_de_meta_no_ve_cuentas(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("meta.cuentas", self.ana)

    def test_reemplazar_reactiva(self):
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(estado="reautorizar", error="venció")
        hecho = self.correr("meta.reemplazar_token", self.jefe, {"id": self.cuenta.pk, "token": "NUEVO"})
        self.bitacora(hecho, "meta.token_reemplazado")
        self.assertEqual(hecho.salida["estado"], "activa")
        self.assertEqual(tokens.token_de(CuentaMeta.objects.get(pk=self.cuenta.pk)), "NUEVO")

    def test_renovar_manual_explica_que_hacer(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "a mano"):
            self.correr("meta.renovar_token", self.jefe, {"id": self.cuenta.pk})

    def test_renovar_por_fb_exchange(self):
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(renovacion="fb_exchange")
        self.graph.al("GET", "oauth/access_token", httpx.Response(200, json={"access_token": "N", "expires_in": 100}))
        self.bitacora(self.correr("meta.renovar_token", self.jefe, {"id": self.cuenta.pk}), "meta.token_renovado")

    def test_verificar(self):
        self.graph.al("GET", "debug_token", httpx.Response(200, json={"data": {"is_valid": True, "expires_at": 0}}))
        hecho = self.correr("meta.verificar_token", self.jefe, {"id": self.cuenta.pk})
        self.assertEqual((hecho.salida["valido"], hecho.salida["expira_en"]), (True, None))

    def test_verificar_sin_app_configurada_es_rechazo(self):
        sin_app = ajustes(self.graph)
        sin_app.pop("META_APP_ID")
        with override_settings(DJANGOM=sin_app), self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("meta.verificar_token", self.jefe, {"id": self.cuenta.pk})

    def test_eliminar_se_niega_si_una_bandeja_la_usa(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "WhatsApp"):
            self.correr("meta.eliminar_cuenta", self.jefe, {"id": self.cuenta.pk})
        Bandeja.objects.filter(pk=self.bandeja.pk).update(credencial="")
        hecho = self.correr("meta.eliminar_cuenta", self.jefe, {"id": self.cuenta.pk})
        self.bitacora(hecho, "meta.cuenta_eliminada")
        self.assertFalse(CuentaMeta.objects.exists())

    def test_eventos_sin_crudo_y_evento_con_crudo_marcan_contaminado(self):
        self.postear(fixture("texto_con_bsuid"))
        with contexto.usar(via="mcp"):
            lista = acciones.ejecutar("meta.eventos", self.jefe, {"objeto": "whatsapp_business_account"})
        self.assertTrue(Ejecucion.objects.get(pk=lista.ejecucion).contaminado)
        self.assertNotIn("crudo", lista.salida["eventos"][0])
        with contexto.usar(via="mcp"):
            uno = acciones.ejecutar("meta.evento", self.jefe, {"id": EventoMeta.objects.get().pk})
        self.assertTrue(Ejecucion.objects.get(pk=uno.ejecucion).contaminado)
        self.assertIn("Hola otra vez", uno.salida["crudo"])

    def test_eventos_filtra_por_periodo_y_estado(self):
        self.postear({"object": "user", "entry": []})
        otro_mes = self.correr("meta.eventos", self.jefe, {"mes": "2024-01"})
        self.assertEqual(otro_mes.salida["eventos"], [])
        self.assertEqual(len(self.correr("meta.eventos", self.jefe, {"estado": "enrutado"}).salida["eventos"]), 0)
        self.assertEqual(len(self.correr("meta.eventos", self.jefe, {"atajo": "este_mes", "estado": "sin_destino"}).salida["eventos"]), 1)

    def test_reenrutar_y_lo_ya_enrutado_no(self):
        self.postear({"object": "user", "entry": []})
        evento = EventoMeta.objects.get()
        hecho = self.correr("meta.reenrutar_evento", self.jefe, {"id": evento.pk})
        self.bitacora(hecho, "meta.evento_reenrutado")
        evento.refresh_from_db()
        self.assertEqual(evento.estado, EstadoEvento.SIN_DESTINO)
        EventoMeta.objects.filter(pk=evento.pk).update(estado=EstadoEvento.ENRUTADO)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("meta.reenrutar_evento", self.jefe, {"id": evento.pk})

    def test_barrer(self):
        hecho = self.correr("meta.barrer", self.jefe)
        self.assertIn("tokens", hecho.salida)
        self.assertIn("whatsapp_plantillas", hecho.salida)


class WhatsappAccionesTests(BaseMeta):
    def correr(self, nombre, usuario, datos=None):
        with self.captureOnCommitCallbacks(execute=True):
            return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp")

    def test_conectar_valida_todo(self):
        otra = Bandeja.objects.create(nombre="Otra", canal="whatsapp")
        datos = {"id": otra.pk, "phone_number_id": "333", "waba_id": WABA, "cuenta": "principal"}
        hecho = self.correr("canal_whatsapp.conectar", self.jefe, datos)
        self.assertEqual(hecho.salida["config"]["phone_number_id"], "333")
        self.assertEqual(hecho.salida["credencial"], "principal")
        self.assertTrue(Evento.objects.filter(nombre="canal_whatsapp.conectada").exists())
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "cuenta de Meta"):
            self.correr("canal_whatsapp.conectar", self.jefe, {**datos, "cuenta": "no-existe"})
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "otra bandeja"):
            self.correr("canal_whatsapp.conectar", self.jefe, {**datos, "phone_number_id": NUMERO})
        with self.assertRaises(acciones.EntradaInvalida):
            self.correr("canal_whatsapp.conectar", self.jefe, {**datos, "phone_number_id": "../x"})

    def test_conectar_una_bandeja_de_otro_canal_se_rechaza(self):
        class Otro(canales.Canal):
            slug = "otro_canal"

        canales.registrar(Otro)
        self.addCleanup(canales.quitar, "otro_canal")
        otra = Bandeja.objects.create(nombre="X", canal="otro_canal")
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no es de WhatsApp"):
            self.correr("canal_whatsapp.conectar", self.jefe, {"id": otra.pk, "phone_number_id": "1", "waba_id": "2", "cuenta": "principal"})

    def test_agente_no_conecta_ni_sincroniza(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_whatsapp.sincronizar_plantillas", self.ana, {"id": self.bandeja.pk})

    def test_sincronizar_y_listar(self):
        self.graph.al("GET", f"{WABA}/message_templates", httpx.Response(200, json=fixture("lista_plantillas")))
        hecho = self.correr("canal_whatsapp.sincronizar_plantillas", self.jefe, {"id": self.bandeja.pk})
        self.assertEqual(hecho.salida["traidas"], 5)
        self.assertTrue(Evento.objects.filter(nombre="canal_whatsapp.plantillas_sincronizadas").exists())
        lista = self.correr("canal_whatsapp.plantillas", self.lector, {"id": self.bandeja.pk, "estado": "APPROVED", "nombre": "pedido_listo"})
        self.assertEqual(lista.salida["plantillas"][0]["variables"], {"encabezado": [], "cuerpo": ["1", "2"]})

    def test_sincronizar_con_meta_caido_es_rechazo_no_error(self):
        self.graph.al("GET", f"{WABA}/message_templates", error_graph(400, 100))
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_whatsapp.sincronizar_plantillas", self.jefe, {"id": self.bandeja.pk})

    def test_leer_plantillas_no_contamina(self):
        PlantillaWhatsapp.objects.create(waba_id=WABA, nombre="n", idioma="es", estado="APPROVED")
        with contexto.usar(via="mcp"):
            hecho = acciones.ejecutar("canal_whatsapp.plantillas", self.lector, {"id": self.bandeja.pk})
        self.assertFalse(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)

    def test_lo_de_otra_bandeja_es_no_encontrado(self):
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_whatsapp.plantillas", self.ajena, {"id": self.bandeja.pk})
        identidad = IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="US.1")
        c = Conversacion.objects.create(bandeja=self.bandeja, identidad=identidad)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_whatsapp.enviar_plantilla", self.ajena, {"id": c.pk, "nombre": "x"})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_whatsapp.iniciar_con_plantilla", self.ajena, {"id": self.bandeja.pk, "destino": "16505551234", "nombre": "x"})

    def test_destino_invalido_se_rechaza(self):
        PlantillaWhatsapp.objects.create(waba_id=WABA, nombre="n", idioma="es", estado="APPROVED")
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_whatsapp.iniciar_con_plantilla", self.ana, {"id": self.bandeja.pk, "destino": "abc", "nombre": "n"})

    def test_redescargar_solo_lo_fallido(self):
        identidad = IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="US.1")
        c = Conversacion.objects.create(bandeja=self.bandeja, identidad=identidad)
        m = Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion="entrante", tipo="imagen")
        fila = AdjuntoDeMensaje.objects.create(mensaje=m, id_externo="55", estado=EstadoAdjunto.LISTO)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_whatsapp.redescargar_adjunto", self.ana, {"id": fila.pk})
