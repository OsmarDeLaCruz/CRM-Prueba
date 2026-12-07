"""Paridad de djangom.canal_instagram: todo lo que hace sale como acción, con su permiso y su alcance; y el Instagram Login."""

import json
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import httpx
from django.core import signing
from django.test import SimpleTestCase
from django.utils import timezone

from djangom import acciones, contexto
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.bandeja import puente_bot
from djangom.bandeja.models import (
    AdjuntoDeMensaje,
    Bandeja,
    Conversacion,
    Direccion,
    EstadoAdjunto,
    EstadoEntrega,
    IdentidadDeCanal,
    Mensaje,
)
from djangom.canal_instagram import acciones as acciones_ig
from djangom.canal_instagram import login, servicios
from djangom.canal_instagram.models import ComentarioInstagram, hilo_de
from djangom.meta import tokens
from djangom.meta.models import CuentaMeta, EstadoCuenta
from tests.meta_base import error_graph
from tests.test_canal_instagram import API, ENVIAR, IG, PERFIL, PERSONA, TOKEN_IG, BaseInstagram, fixture

ME = f"{API}/v26.0/me"
SUSCRIBIR = f"{API}/v26.0/{IG}/subscribed_apps"
CODIGO = "https://api.instagram.com/oauth/access_token"
LARGO = f"{API}/access_token"
VUELTA = "https://crm.example/instagram/vuelta/"
CONTRATO = {
    "canal_instagram.actualizar_perfil": ("escribe", "bandeja.editar"),
    "canal_instagram.comentarios": ("lee", "bandeja.ver"),
    "canal_instagram.completar_login": ("configuracion", "bandeja.administrar"),
    "canal_instagram.conectar": ("configuracion", "bandeja.administrar"),
    "canal_instagram.redescargar_adjunto": ("escribe", "bandeja.editar"),
    "canal_instagram.responder_en_privado": ("escribe", "bandeja.editar"),
    "canal_instagram.url_autorizacion": ("lee", "bandeja.administrar"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(servicios, acciones_ig.SIN_ACCION), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("canal_instagram.")}
        self.assertEqual(propias, CONTRATO)

    def test_lo_que_sale_a_meta_se_declara_externo_y_lo_que_escribe_deja_evento(self):
        for nombre, (efecto, _) in CONTRATO.items():
            definicion = registro.obtener(nombre)
            if efecto != "lee":
                self.assertTrue(definicion.externa, nombre)
                self.assertTrue(definicion.evento, nombre)


class Base(BaseInstagram):
    def bitacora(self, hecho, evento, via="mcp"):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), (via, Resultado.OK))
        self.assertTrue(Evento.objects.filter(nombre=evento).exists())


class LoginTests(Base):
    def estado(self, bandeja=None, usuario=None):
        url = self.correr("canal_instagram.url_autorizacion", usuario or self.jefe,
                          {"id": (bandeja or self.ig).pk, "redirect_uri": VUELTA}).salida["url"]  # fmt: skip
        return parse_qs(urlsplit(url).query)

    def preparar(self):
        self.graph.al("POST", CODIGO, httpx.Response(200, json={"data": [{"access_token": "CORTO", "user_id": "1020", "permissions": "x"}]}))
        self.graph.al("GET", LARGO, httpx.Response(200, json={"access_token": "LARGO", "token_type": "bearer", "expires_in": 5184000}))
        self.graph.al("GET", ME, httpx.Response(200, json={"data": [{"user_id": IG, "username": "cuenta.prueba"}]}))
        self.graph.al("POST", SUSCRIBIR, httpx.Response(200, json={"success": True}))

    def completar(self, estado, clave="nueva-ig", usuario=None):
        return self.correr("canal_instagram.completar_login", usuario or self.jefe, {
            "id": self.ig.pk, "codigo": "AQBx#_", "estado": estado, "redirect_uri": VUELTA, "clave": clave,
        })  # fmt: skip

    def test_url_con_lo_que_pide_meta_y_sin_permiso_de_publicar(self):
        partes = self.estado()
        self.assertEqual(partes["client_id"], ["990602627938098"])
        self.assertEqual(partes["response_type"], ["code"])
        self.assertIn("instagram_business_manage_messages", partes["scope"][0])
        self.assertNotIn("content_publish", partes["scope"][0])

    def test_completar_canjea_guarda_cifrado_y_conecta(self):
        self.preparar()
        Bandeja.objects.filter(pk=self.ig.pk).update(config={}, credencial="")
        hecho = self.completar(self.estado()["state"][0])
        self.bitacora(hecho, "canal_instagram.login_completado")
        self.ig.refresh_from_db()
        self.assertEqual((self.ig.config["ig_id"], self.ig.credencial), (IG, "nueva-ig"))
        cuenta = CuentaMeta.objects.get(clave="nueva-ig")
        self.assertEqual((tokens.token_de(cuenta), cuenta.renovacion, cuenta.tipo, cuenta.id_externo), ("LARGO", "instagram", "instagram", IG))
        self.assertGreater(cuenta.expira_en, timezone.now() + timedelta(days=59))
        self.assertIn(b"code=AQBx&", self.graph.a(CODIGO)[0].content + b"&")
        self.assertEqual(self.graph.a(LARGO)[0].url.params["grant_type"], "ig_exchange_token")
        self.assertEqual(self.graph.a(LARGO)[0].url.params["access_token"], "CORTO")
        self.assertNotIn("AQBx", json.dumps(Ejecucion.objects.get(pk=hecho.ejecucion).datos))
        self.assertNotIn("LARGO", json.dumps(hecho.salida))

    def test_sobre_una_cuenta_existente_reautoriza(self):
        self.preparar()
        CuentaMeta.objects.filter(pk=self.cuenta_ig.pk).update(estado=EstadoCuenta.REAUTORIZAR)
        self.completar(self.estado()["state"][0], clave="ig-principal")
        self.cuenta_ig.refresh_from_db()
        self.assertEqual((self.cuenta_ig.estado, tokens.token_de(self.cuenta_ig)), (EstadoCuenta.ACTIVA, "LARGO"))

    def test_estado_falso_de_otra_bandeja_o_persona_no_canjea(self):
        otra = Bandeja.objects.create(nombre="Otra", canal="instagram")
        for estado, usuario in (("falso", None),
                                (signing.dumps({"b": otra.pk, "u": self.jefe.pk}, salt=login.SAL_ESTADO), None),
                                (signing.dumps({"b": self.ig.pk, "u": self.ana.pk}, salt=login.SAL_ESTADO), None)):  # fmt: skip
            with self.assertRaises(acciones.ReglaDeNegocio):
                self.completar(estado, usuario=usuario)
        self.assertEqual(self.graph.peticiones, [])

    def test_clave_de_una_cuenta_de_whatsapp_no_se_pisa(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no es de Instagram"):
            self.completar(self.estado()["state"][0], clave="principal")
        self.assertEqual(self.graph.peticiones, [])

    def test_codigo_rechazado_es_rechazo_con_el_motivo_de_meta(self):
        self.graph.al("POST", CODIGO, httpx.Response(400, json={"error_type": "OAuthException", "code": 400,
                                                                "error_message": "Matching code was not found"}))  # fmt: skip
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Matching code"):
            self.completar(self.estado()["state"][0])
        self.assertFalse(CuentaMeta.objects.filter(clave="nueva-ig").exists())

    def test_sin_app_configurada_es_rechazo(self):
        with self.settings(DJANGOM={"META_APP_SECRET": "x"}), self.assertRaisesMessage(acciones.ReglaDeNegocio, "CANAL_INSTAGRAM_APP_ID"):
            self.estado()

    def test_verificar_token_no_usa_debug_token(self):
        self.graph.al("GET", ME, httpx.Response(200, json={"user_id": IG}), error_graph(401, 190, "muerto"))
        hecho = self.correr("meta.verificar_token", self.jefe, {"id": self.cuenta_ig.pk})
        self.assertTrue(hecho.salida["valido"])
        self.cuenta_ig.refresh_from_db()
        self.assertEqual(self.cuenta_ig.estado, EstadoCuenta.ACTIVA)
        self.assertFalse(self.correr("meta.verificar_token", self.jefe, {"id": self.cuenta_ig.pk}).salida["valido"])
        self.cuenta_ig.refresh_from_db()
        self.assertEqual(self.cuenta_ig.estado, EstadoCuenta.REAUTORIZAR)

    def test_renovar_token_por_la_accion_de_meta(self):
        self.graph.al("GET", f"{API}/refresh_access_token", httpx.Response(200, json={"access_token": "N", "expires_in": 100}))
        self.bitacora(self.correr("meta.renovar_token", self.jefe, {"id": self.cuenta_ig.pk}), "meta.token_renovado")
        self.assertEqual(tokens.token_de(CuentaMeta.objects.get(pk=self.cuenta_ig.pk)), "N")


class ConectarTests(Base):
    def conectar(self, bandeja=None, cuenta="ig-principal", usuario=None):
        return self.correr("canal_instagram.conectar", usuario or self.jefe, {"id": (bandeja or self.ig).pk, "cuenta": cuenta})

    def test_conecta_con_el_user_id_de_me_no_con_id(self):
        self.graph.al("GET", ME, httpx.Response(200, json={"id": "app-scoped", "user_id": IG, "username": "c"}))
        self.graph.al("POST", SUSCRIBIR, httpx.Response(200, json={"success": True}))
        self.bitacora(self.conectar(), "canal_instagram.conectada")
        self.ig.refresh_from_db()
        self.assertEqual(self.ig.config["ig_id"], IG)

    def test_cuenta_de_otra_via_o_sin_vencimiento_se_rechaza_sin_llamar(self):
        for clave in ("principal", "nada"):
            with self.assertRaises(acciones.ReglaDeNegocio):
                self.conectar(cuenta=clave)
        CuentaMeta.objects.filter(pk=self.cuenta_ig.pk).update(expira_en=None)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "expira_en"):
            self.conectar()
        self.assertEqual(self.graph.peticiones, [])

    def test_bandeja_de_otro_canal_se_rechaza(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no es de Instagram"):
            self.conectar(self.bandeja)

    def test_cuenta_en_otra_bandeja_activa_se_rechaza(self):
        otra = Bandeja.objects.create(nombre="Otra", canal="instagram")
        self.graph.al("GET", ME, httpx.Response(200, json={"user_id": IG}))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "otra bandeja"):
            self.conectar(otra)

    def test_meta_no_confirma_la_suscripcion_es_rechazo_y_no_conecta(self):
        Bandeja.objects.filter(pk=self.ig.pk).update(config={})
        self.graph.al("GET", ME, httpx.Response(200, json={"user_id": IG}))
        self.graph.al("POST", SUSCRIBIR, httpx.Response(200, json={"success": False}))
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.conectar()
        self.ig.refresh_from_db()
        self.assertEqual(self.ig.config, {})

    def test_agente_no_conecta(self):
        with self.assertRaises(acciones.SinPermiso):
            self.conectar(usuario=self.ana)


class ComentariosTests(Base):
    def test_lista_con_filtros_y_contamina(self):
        self.comentario()
        self.postear(fixture("comentario_mencion"))
        with contexto.usar(via="mcp"):
            hecho = acciones.ejecutar("canal_instagram.comentarios", self.lector, {"bandeja": self.ig.pk})
        self.assertTrue(Ejecucion.objects.get(pk=hecho.ejecucion).contaminado)
        self.assertEqual(hecho.salida["total"], 2)
        fila = next(f for f in hecho.salida["comentarios"] if not f["mencion"])
        self.assertEqual((fila["texto"], fila["respondido"], fila["contaminado"]), ("Cuanto cuesta?", False, True))
        self.assertIsNotNone(fila["conversacion"])
        self.assertEqual(self.correr("canal_instagram.comentarios", self.lector, {"mencion": True}).salida["total"], 1)

    def test_filtra_por_periodo_y_sin_responder(self):
        comentario = self.comentario()
        hoy = timezone.localdate()
        datos = {"desde": hoy.replace(year=hoy.year - 1).isoformat(), "hasta": hoy.isoformat()}
        self.assertEqual(self.correr("canal_instagram.comentarios", self.lector, datos).salida["total"], 1)
        self.assertEqual(self.correr("canal_instagram.comentarios", self.lector, {"mes": "2001-01"}).salida["total"], 0)
        self.graph.al("POST", ENVIAR, httpx.Response(200, json={"recipient_id": PERSONA, "message_id": "m"}))
        self.en_privado(comentario)
        self.assertEqual(self.correr("canal_instagram.comentarios", self.lector, {"sin_responder": True}).salida["total"], 0)

    def test_responder_deja_evento_y_lo_ajeno_es_no_encontrado(self):
        comentario = self.comentario()
        self.assertEqual(self.correr("canal_instagram.comentarios", self.ajena, {}).salida["total"], 0)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("canal_instagram.responder_en_privado", self.ajena, {"id": comentario.pk, "texto": "x"}, via="web")
        self.graph.al("POST", ENVIAR, httpx.Response(200, json={"recipient_id": PERSONA, "message_id": "m"}))
        self.bitacora(self.en_privado(comentario), "canal_instagram.respondido_en_privado", via="web")

    def test_lector_no_responde(self):
        comentario = self.comentario()
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_instagram.responder_en_privado", self.lector, {"id": comentario.pk, "texto": "x"}, via="web")

    def test_ningun_agente_gasta_la_respuesta_privada(self):
        """Ni por su acción ni por `bandeja.responder`, que acaba en el mismo envío."""
        comentario = self.comentario()
        conversacion = Conversacion.objects.get(hilo_externo=hilo_de(comentario.id_externo))
        for via in ("mcp", "rest", "cli", "asistente", "automatizacion"):
            with self.subTest(via=via):
                with self.assertRaisesMessage(acciones.FueraDeAlcance, "una sola respuesta privada"):
                    self.correr("canal_instagram.responder_en_privado", self.ana, {"id": comentario.pk, "texto": "x"}, via=via)
                with self.assertRaisesMessage(acciones.ReglaDeNegocio, "una sola respuesta privada"):
                    self.correr("bandeja.responder", self.ana, {"id": conversacion.pk, "texto": "x"}, via=via)
        comentario.refresh_from_db()
        self.assertIsNone(comentario.respuesta_id)
        self.assertEqual(self.graph.peticiones, [])
        self.assertFalse(Mensaje.objects.filter(conversacion=conversacion, direccion=Direccion.SALIENTE).exists())

    def test_el_catalogo_la_marca_para_personas(self):
        self.assertTrue(registro.obtener("canal_instagram.responder_en_privado").solo_personas)

    def test_un_agente_no_reintenta_la_que_fallo(self):
        self.graph.al("POST", ENVIAR, error_graph(400, 100, "Comentario no disponible"))
        comentario = self.comentario()
        hecho = self.en_privado(comentario)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "una sola respuesta privada"):
            self.correr("bandeja.reintentar", self.ana, {"id": hecho.salida["id"]})

    def test_el_bot_no_contesta_un_comentario(self):
        Bandeja.objects.filter(pk=self.ig.pk).update(bot_id=1)
        with mock.patch.object(puente_bot, "bot_activo", return_value=True):
            comentario = self.comentario()
            conversacion = Conversacion.objects.get(hilo_externo=hilo_de(comentario.id_externo))
            self.assertFalse(conversacion.con_bot)
            with self.captureOnCommitCallbacks(execute=True):
                puente_bot._salir(conversacion, "Soy el bot", usuario=None, por_bot=True)
        comentario.refresh_from_db()
        self.assertIsNone(comentario.respuesta_id)
        self.assertEqual(self.graph.peticiones, [])
        self.assertEqual(Mensaje.objects.get(conversacion=conversacion, direccion=Direccion.SALIENTE).estado, EstadoEntrega.FALLIDO)

    def test_el_bot_sigue_contestando_los_dm(self):
        Bandeja.objects.filter(pk=self.ig.pk).update(bot_id=1)
        with mock.patch.object(puente_bot, "bot_activo", return_value=True), mock.patch.object(puente_bot, "entregar") as entregar:
            self.postear(fixture("dm_texto"))
        entregar.assert_called_once()
        self.assertTrue(Conversacion.objects.get(hilo_externo="", identidad__id_externo=PERSONA).con_bot)

    def test_sin_conversacion_es_rechazo(self):
        huerfano = ComentarioInstagram.objects.create(bandeja=self.ig, id_externo="1", autor=PERSONA)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "conversación"):
            self.en_privado(huerfano)


class PerfilYAdjuntoTests(Base):
    def test_actualizar_perfil_deja_evento(self):
        identidad = IdentidadDeCanal.objects.create(bandeja=self.ig, id_externo=PERSONA)
        self.graph.al("GET", PERFIL, httpx.Response(200, json={"username": "persona.prueba"}))
        hecho = self.correr("canal_instagram.actualizar_perfil", self.ana, {"id": identidad.pk})
        self.bitacora(hecho, "canal_instagram.perfil_actualizado")
        self.assertEqual(hecho.salida["nombre_visible"], "persona.prueba")

    def test_igsid_raro_no_llega_a_la_ruta(self):
        identidad = IdentidadDeCanal.objects.create(bandeja=self.ig, id_externo="../secreto")
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_instagram.actualizar_perfil", self.ana, {"id": identidad.pk})
        self.assertEqual(self.graph.peticiones, [])

    def test_identidad_de_otro_canal_se_rechaza(self):
        identidad = IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo=PERSONA)
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "no es de Instagram"):
            self.correr("canal_instagram.actualizar_perfil", self.ana, {"id": identidad.pk})

    def test_token_revocado_al_pedir_perfil_marca_la_cuenta(self):
        identidad = IdentidadDeCanal.objects.create(bandeja=self.ig, id_externo=PERSONA)
        self.graph.al("GET", PERFIL, error_graph(401, 190, f"Token {TOKEN_IG}"))
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_instagram.actualizar_perfil", self.ana, {"id": identidad.pk})

    def test_redescargar_solo_lo_fallido(self):
        self.graph.al("GET", "https://lookaside.fbsbx.com/ig_messaging_cdn/", httpx.Response(404))
        self.postear(fixture("dm_imagen"))
        fila = AdjuntoDeMensaje.objects.get()
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "falló"):
            self.correr("canal_instagram.redescargar_adjunto", self.ana, {"id": fila.pk})
        AdjuntoDeMensaje.objects.filter(pk=fila.pk).update(estado=EstadoAdjunto.FALLIDO)
        hecho = self.correr("canal_instagram.redescargar_adjunto", self.ana, {"id": fila.pk})
        self.bitacora(hecho, "canal_instagram.adjunto_redescargado")
        self.assertEqual(Mensaje.objects.count(), 1)
