"""djangom.meta: el webhook único (firma y handshake), el cliente de Graph y el almacén de tokens."""

import json
from datetime import timedelta
from io import StringIO

import httpx
from cryptography.fernet import Fernet
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones
from djangom.acciones.models import Ejecucion, Evento
from djangom.meta import enrutador, graph, mantenimiento, tokens, webhook
from djangom.meta.models import CuentaMeta, EstadoCuenta, EstadoEvento, EventoMeta
from djangom.meta.tareas import crear_blueprint
from tests.meta_base import GRAPH, LLAVE, SECRETO_APP, TOKEN, VERIFY, BaseMeta, error_graph, firma, fixture


class FirmaTests(BaseMeta):
    def test_firma_valida_entra(self):
        self.assertEqual(self.postear(fixture("texto_sin_bsuid")).status_code, 200)
        self.assertEqual(EventoMeta.objects.count(), 1)

    def test_firma_alterada_no_entra_ni_se_guarda(self):
        cuerpo = json.dumps(fixture("texto_sin_bsuid")).encode()
        self.assertEqual(self.postear(cuerpo + b" ", firma_http=firma(cuerpo)).status_code, 401)
        self.assertEqual(self.postear(cuerpo, firma_http=firma(cuerpo, "otro-secreto")).status_code, 401)
        self.assertEqual(EventoMeta.objects.count(), 0)

    def test_firma_ausente_o_sin_prefijo_no_entra(self):
        cuerpo = json.dumps(fixture("texto_sin_bsuid")).encode()
        self.assertEqual(self.postear(cuerpo, sin_firma=True).status_code, 401)
        self.assertEqual(self.postear(cuerpo, firma_http=firma(cuerpo).removeprefix("sha256=")).status_code, 401)
        self.assertEqual(EventoMeta.objects.count(), 0)

    def test_firma_con_texto_raro_no_truena(self):
        self.assertFalse(webhook.firma_valida(b"{}", "sha256=ñandú"))

    def test_sin_secreto_configurado_no_entra_nada(self):
        with override_settings(DJANGOM={}):
            self.assertFalse(webhook.firma_valida(b"{}", firma(b"{}", "")))

    def test_la_firma_es_del_cuerpo_crudo_no_del_json(self):
        cuerpo = b'{"object":"user",  "entry":[],"texto":"\\u00e1"}'
        self.assertEqual(self.postear(cuerpo).status_code, 200)
        self.assertEqual(bytes(EventoMeta.objects.get().crudo), cuerpo)

    def test_cuerpo_de_mas_responde_413_sin_guardar(self):
        with override_settings(DJANGOM={"META_APP_SECRET": SECRETO_APP, "META_WEBHOOK_MAX_KB": 1}):
            cuerpo = b'{"object":"user","x":"' + b"a" * 2000 + b'"}'
            self.assertEqual(self.postear(cuerpo).status_code, 413)
        self.assertEqual(EventoMeta.objects.count(), 0)

    @override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=10)
    def test_el_tope_es_el_de_meta_y_no_el_de_django(self):
        """Meta manda hasta 3 MB y Django corta en 2.5 MB: con `request.body` ese webhook se reintentaría 7 días."""
        self.assertEqual(self.postear(b'{"object":"user","x":"' + b"a" * 200 + b'"}').status_code, 200)


class HandshakeTests(BaseMeta):
    def pedir(self, **parametros):
        return self.client.get(reverse("djangom_meta:webhook"), {f"hub.{k}": v for k, v in parametros.items()})

    def test_devuelve_el_reto(self):
        respuesta = self.pedir(mode="subscribe", verify_token=VERIFY, challenge="1158201444")
        self.assertEqual((respuesta.status_code, respuesta.content), (200, b"1158201444"))
        self.assertTrue(respuesta["Content-Type"].startswith("text/plain"))

    def test_rechaza_token_equivocado_modo_equivocado_o_nada(self):
        self.assertEqual(self.pedir(mode="subscribe", verify_token="no", challenge="1").status_code, 403)
        self.assertEqual(self.pedir(mode="otro", verify_token=VERIFY, challenge="1").status_code, 403)
        self.assertEqual(self.pedir().status_code, 403)

    def test_sin_token_configurado_rechaza_aunque_venga_vacio(self):
        with override_settings(DJANGOM={}):
            self.assertEqual(self.pedir(mode="subscribe", verify_token="", challenge="1").status_code, 403)


class EnrutadorTests(BaseMeta):
    def test_un_objeto_sin_canal_se_conserva(self):
        self.assertEqual(self.postear({"object": "user", "entry": []}).status_code, 200)
        evento = EventoMeta.objects.get()
        self.assertEqual((evento.objeto, evento.estado), ("user", EstadoEvento.SIN_DESTINO))

    def test_cuerpo_firmado_que_no_es_json_no_se_reintenta(self):
        self.assertEqual(self.postear(b"no soy json").status_code, 200)
        self.assertEqual(EventoMeta.objects.get().estado, EstadoEvento.INVALIDO)

    def test_el_reenvio_identico_no_hace_nada(self):
        payload = {"object": "user", "entry": []}
        self.postear(payload)
        self.assertEqual(self.postear(payload).status_code, 200)
        self.assertEqual(EventoMeta.objects.count(), 1)

    def test_una_falla_al_enrutar_responde_200_y_barrer_la_recupera(self):
        def explota(payload):
            raise RuntimeError("se cayó")

        enrutador.registrar_objeto("prueba", explota)
        self.addCleanup(enrutador.quitar_objeto, "prueba")
        self.assertEqual(self.postear({"object": "prueba"}).status_code, 200)
        evento = EventoMeta.objects.get()
        self.assertEqual((evento.estado, evento.intentos), (EstadoEvento.PENDIENTE, 1))
        self.assertIn("se cayó", evento.error)
        enrutador.registrar_objeto("prueba", lambda payload: enrutador.Ruteo(entregados=1))
        mantenimiento.barrer(ahora=timezone.now() + timedelta(hours=1))
        evento.refresh_from_db()
        self.assertEqual(evento.estado, EstadoEvento.ENRUTADO)

    def test_la_retencion_borra_lo_viejo_pero_nunca_lo_pendiente(self):
        viejo = timezone.now() - timedelta(days=40)
        EventoMeta.objects.create(id_evento="a", crudo=b"{}", estado=EstadoEvento.ENRUTADO, recibido_en=viejo)
        EventoMeta.objects.create(id_evento="b", crudo=b"{}", estado=EstadoEvento.SIN_DESTINO, recibido_en=viejo)
        pendiente = EventoMeta.objects.create(id_evento="c", crudo=b"{}", recibido_en=viejo)
        self.assertEqual(mantenimiento.purgar(), 2)
        self.assertEqual(list(EventoMeta.objects.all()), [pendiente])


class GraphTests(BaseMeta):
    RUTA = "1/messages"

    def cliente(self):
        return graph.Graph(TOKEN)

    def test_usa_la_version_fijada_y_el_token_en_cabecera(self):
        self.graph.al("GET", "1", httpx.Response(200, json={"id": "1"}))
        self.assertEqual(self.cliente().pedir("GET", "1"), {"id": "1"})
        peticion = self.graph.peticiones[0]
        self.assertEqual(str(peticion.url), f"{GRAPH}/1")
        self.assertEqual(peticion.headers["Authorization"], f"Bearer {TOKEN}")

    def test_la_version_sale_del_ajuste_y_se_valida(self):
        with override_settings(DJANGOM={"META_GRAPH_VERSION": "v27.0"}):
            self.assertEqual(graph.version(), "v27.0")
        with override_settings(DJANGOM={"META_GRAPH_VERSION": "27"}), self.assertRaises(graph.FaltaConfiguracion):
            graph.version()

    def test_ruta_que_se_sale_de_graph_no_se_llama(self):
        for ruta in ("../otra", "https://otro.example/x", "a b"):
            with self.assertRaises(ValueError):
                self.cliente().pedir("GET", ruta)
        self.assertEqual(self.graph.peticiones, [])

    def test_429_se_reintenta_y_respeta_retry_after(self):
        self.graph.al("POST", self.RUTA, httpx.Response(429, headers={"Retry-After": "2"}, json={}),
                      httpx.Response(200, json={"ok": True}))  # fmt: skip
        self.assertEqual(self.cliente().pedir("POST", self.RUTA, json={}, idempotente=False), {"ok": True})
        self.dormir.assert_called_once_with(2)

    def test_limite_con_codigo_y_http_400_tambien_es_tasa(self):
        """Meta contesta 130429 con HTTP 400: fiarse del HTTP lo haría definitivo."""
        self.graph.al("POST", self.RUTA, error_graph(400, 130429), httpx.Response(200, json={"ok": True}))
        self.assertEqual(self.cliente().pedir("POST", self.RUTA, json={}, idempotente=False), {"ok": True})

    def test_429_con_espera_larga_no_bloquea_al_trabajador(self):
        self.graph.al("GET", "1", httpx.Response(429, headers={"Retry-After": "600"}, json={}))
        with self.assertRaises(graph.LimiteDeTasa) as caso:
            self.cliente().pedir("GET", "1")
        self.assertEqual(caso.exception.espera_segundos, 600)
        self.assertEqual(len(self.graph.peticiones), 1)
        self.dormir.assert_not_called()

    def test_429_agota_sus_intentos(self):
        self.graph.al("GET", "1", httpx.Response(429, json={}))
        with self.assertRaises(graph.LimiteDeTasa) as caso:
            self.cliente().pedir("GET", "1")
        self.assertEqual(len(self.graph.peticiones), 3)
        self.assertEqual(caso.exception.espera_segundos, graph.ESPERA_TASA)

    def test_5xx_se_reintenta_si_es_idempotente(self):
        self.graph.al("GET", "1", httpx.Response(503), error_graph(500, 2), httpx.Response(200, json={"ok": True}))
        self.assertEqual(self.cliente().pedir("GET", "1"), {"ok": True})
        self.assertEqual(self.dormir.call_count, 2)

    def test_5xx_en_post_no_se_repite_porque_pudo_haber_entrado(self):
        self.graph.al("POST", self.RUTA, httpx.Response(500))
        with self.assertRaises(graph.ErrorTransitorio):
            self.cliente().pedir("POST", self.RUTA, json={})
        self.assertEqual(len(self.graph.peticiones), 1)

    def test_error_de_conexion_si_se_repite_en_post(self):
        self.graph.al("POST", self.RUTA, httpx.ConnectError("no"), httpx.Response(200, json={"ok": True}))
        self.assertEqual(self.cliente().pedir("POST", self.RUTA, json={}), {"ok": True})

    def test_corte_a_media_respuesta_en_post_es_ambiguo(self):
        self.graph.al("POST", self.RUTA, httpx.ReadTimeout("lento"))
        with self.assertRaises(graph.ErrorDeRed) as caso:
            self.cliente().pedir("POST", self.RUTA, json={})
        self.assertTrue(caso.exception.ambiguo)
        self.assertEqual(len(self.graph.peticiones), 1)

    def test_sin_conexion_no_es_ambiguo(self):
        self.graph.al("GET", "1", httpx.ConnectTimeout("no"))
        with self.assertRaises(graph.ErrorDeRed) as caso:
            self.cliente().pedir("GET", "1")
        self.assertFalse(caso.exception.ambiguo)

    def test_190_es_token_invalido_y_no_se_reintenta(self):
        self.graph.al("GET", "1", error_graph(401, 190, "Session has expired", error_subcode=463))
        with self.assertRaises(graph.TokenInvalido) as caso:
            self.cliente().pedir("GET", "1")
        self.assertEqual((caso.exception.codigo, caso.exception.subcodigo), (190, 463))
        self.assertEqual(len(self.graph.peticiones), 1)

    def test_error_de_negocio_no_se_reintenta(self):
        self.graph.al("GET", "1", error_graph(400, 100, "Param inválido"))
        with self.assertRaisesMessage(graph.ErrorGraph, "código 100"):
            self.cliente().pedir("GET", "1")
        self.assertEqual(len(self.graph.peticiones), 1)

    def test_el_token_no_sale_en_el_mensaje_de_error(self):
        self.graph.al("GET", "1", error_graph(400, 100, f"token {TOKEN} malo"))
        with self.assertRaises(graph.ErrorGraph) as caso:
            self.cliente().pedir("GET", "1")
        self.assertNotIn(TOKEN, str(caso.exception))

    def test_paginas_sigue_el_cursor_y_no_el_enlace_con_token(self):
        self.graph.al(
            "GET", "w/message_templates",
            httpx.Response(200, json={"data": [{"n": 1}], "paging": {"cursors": {"after": "B"},
                                                                     "next": "https://graph.facebook.com/x?access_token=T"}}),
            httpx.Response(200, json={"data": [{"n": 2}], "paging": {"cursors": {"after": "C"}}}),
        )  # fmt: skip
        self.assertEqual([f["n"] for f in self.cliente().paginas("w/message_templates")], [1, 2])
        self.assertEqual(self.graph.peticiones[1].url.params["after"], "B")

    def test_la_bitacora_de_httpx_no_guarda_la_consulta(self):
        with self.assertLogs("httpx", level="INFO") as registro:
            self.graph.al("GET", "oauth/access_token", httpx.Response(200, json={}))
            self.cliente().pedir("GET", "oauth/access_token", params={"client_secret": "SECRETISIMO"})
        self.assertNotIn("SECRETISIMO", registro.output[0])
        self.assertIn("oauth/access_token", registro.output[0])


class BajarTests(BaseMeta):
    URL = "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=1"
    SIN_CONSULTA = "https://lookaside.fbsbx.com/whatsapp_business/attachments/"

    def bajar(self, url=URL, tope=1000):
        return graph.Graph(TOKEN).bajar(url, tope_bytes=tope)

    def test_baja_con_token(self):
        self.graph.al("GET", self.SIN_CONSULTA, httpx.Response(200, content=b"x", headers={"Content-Type": "image/png"}))
        self.assertEqual(self.bajar(), (b"x", "image/png"))
        self.assertEqual(self.graph.peticiones[0].headers["Authorization"], f"Bearer {TOKEN}")

    def test_404_es_medio_caducado(self):
        self.graph.al("GET", self.SIN_CONSULTA, httpx.Response(404))
        with self.assertRaises(graph.MedioCaducado):
            self.bajar()

    def test_el_token_no_se_manda_a_otro_host(self):
        with self.assertRaises(graph.MedioNoPermitido):
            self.bajar("https://evil.example/x")
        with self.assertRaises(graph.MedioNoPermitido):
            self.bajar("https://fbsbx.com.evil.example/x")
        with self.assertRaises(graph.MedioNoPermitido):
            self.bajar("http://lookaside.fbsbx.com/x")
        self.assertEqual(self.graph.peticiones, [])

    def test_una_redireccion_a_otro_host_se_corta(self):
        self.graph.al("GET", self.SIN_CONSULTA, httpx.Response(302, headers={"Location": "https://evil.example/x"}))
        with self.assertRaises(graph.MedioNoPermitido):
            self.bajar()
        self.assertEqual(len(self.graph.peticiones), 1)

    def test_un_archivo_de_mas_se_corta_sin_llenar_la_memoria(self):
        self.graph.al("GET", self.SIN_CONSULTA, httpx.Response(200, content=b"x" * 2000))
        with self.assertRaises(graph.MedioNoPermitido):
            self.bajar()


class TokensTests(BaseMeta):
    def test_se_guarda_cifrado_y_se_lee_en_claro(self):
        self.assertNotIn(TOKEN, self.cuenta.token_cifrado)
        self.assertEqual(tokens.token_de(self.cuenta), TOKEN)

    def test_la_llave_se_puede_rotar(self):
        nueva = Fernet.generate_key().decode()
        with override_settings(DJANGOM={"META_LLAVES_TOKENS": [nueva, LLAVE]}):
            self.assertEqual(tokens.descifrar(self.cuenta.token_cifrado), TOKEN)
        with override_settings(DJANGOM={"META_LLAVES_TOKENS": [nueva]}), self.assertRaises(tokens.LlaveInvalida):
            tokens.descifrar(self.cuenta.token_cifrado)

    def test_sin_llave_o_con_llave_mala_dice_que_pasa(self):
        with override_settings(DJANGOM={}), self.assertRaises(tokens.LlaveInvalida):
            tokens.cifrar("x")
        with override_settings(DJANGOM={"META_LLAVES_TOKENS": ["corta"]}), self.assertRaises(tokens.LlaveInvalida):
            tokens.cifrar("x")

    def test_vencido_no_llama_a_meta_y_pide_reautorizar_una_vez(self):
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(expira_en=timezone.now() - timedelta(minutes=1))
        self.cuenta.refresh_from_db()
        with self.assertRaises(graph.TokenInvalido):
            tokens.token_de(self.cuenta)
        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, EstadoCuenta.REAUTORIZAR)
        tokens.marcar_invalido(self.cuenta, "otra vez")
        self.assertEqual(Evento.objects.filter(nombre=tokens.EVENTO_INVALIDO).count(), 1)
        self.assertEqual(self.graph.peticiones, [])

    def test_renovar_por_fb_exchange_guarda_el_nuevo_cifrado(self):
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(renovacion="fb_exchange")
        self.cuenta.refresh_from_db()
        self.graph.al("GET", "oauth/access_token", httpx.Response(200, json={"access_token": "NUEVO", "token_type": "bearer",
                                                                             "expires_in": 5183944}))  # fmt: skip
        self.assertTrue(tokens.renovar(self.cuenta))
        self.cuenta.refresh_from_db()
        self.assertEqual(tokens.token_de(self.cuenta), "NUEVO")
        self.assertGreater(self.cuenta.expira_en, timezone.now() + timedelta(days=59))
        parametros = self.graph.peticiones[0].url.params
        self.assertEqual((parametros["grant_type"], parametros["fb_exchange_token"]), ("fb_exchange_token", TOKEN))

    def test_renovar_no_pisa_un_token_que_alguien_reemplazo_mientras(self):
        def renovador(cuenta, token):
            CuentaMeta.objects.filter(pk=cuenta.pk).update(token_cifrado=tokens.cifrar("PUESTO-A-MANO"))
            return "DE-LA-RENOVACION", None

        tokens.registrar_renovador("prueba", renovador)
        self.addCleanup(tokens._renovadores.pop, "prueba")
        self.cuenta.renovacion = "prueba"
        self.assertFalse(tokens.renovar(self.cuenta))
        self.cuenta.refresh_from_db()
        self.assertEqual(tokens.descifrar(self.cuenta.token_cifrado), "PUESTO-A-MANO")

    def test_renovar_con_token_muerto_pide_reautorizar(self):
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(renovacion="fb_exchange")
        self.cuenta.refresh_from_db()
        self.graph.al("GET", "oauth/access_token", error_graph(400, 190))
        self.assertFalse(tokens.renovar(self.cuenta))
        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, EstadoCuenta.REAUTORIZAR)

    def test_renovar_con_falla_pasajera_sigue_activa_y_lo_anota(self):
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(renovacion="fb_exchange")
        self.cuenta.refresh_from_db()
        self.graph.al("GET", "oauth/access_token", httpx.Response(500))
        self.assertFalse(tokens.renovar(self.cuenta))
        self.cuenta.refresh_from_db()
        self.assertEqual(self.cuenta.estado, EstadoCuenta.ACTIVA)
        self.assertIn("500", self.cuenta.error)

    def test_barrer_renueva_avisa_y_vence(self):
        ahora = timezone.now()
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(expira_en=ahora + timedelta(days=3))
        cifrado = tokens.cifrar("x")
        renovable = CuentaMeta.objects.create(clave="r", nombre="R", tipo="t", token_cifrado=cifrado, renovacion="fb_exchange",
                                              expira_en=ahora + timedelta(days=3))  # fmt: skip
        vencida = CuentaMeta.objects.create(clave="v", nombre="V", tipo="t", token_cifrado=cifrado,
                                            expira_en=ahora - timedelta(days=1))  # fmt: skip
        lejana = CuentaMeta.objects.create(clave="l", nombre="L", tipo="t", token_cifrado=cifrado,
                                           expira_en=ahora + timedelta(days=30))  # fmt: skip
        self.graph.al("GET", "oauth/access_token", httpx.Response(200, json={"access_token": "N", "expires_in": 5183944}))
        self.assertEqual(tokens.barrer(), {"renovadas": 1, "avisadas": 1, "vencidas": 1})
        self.assertEqual(tokens.barrer(), {"renovadas": 0, "avisadas": 0, "vencidas": 0})
        self.assertEqual(Evento.objects.filter(nombre=tokens.EVENTO_POR_VENCER).count(), 1)
        for fila, estado in ((renovable, EstadoCuenta.ACTIVA), (vencida, EstadoCuenta.REAUTORIZAR), (lejana, EstadoCuenta.ACTIVA)):
            fila.refresh_from_db()
            self.assertEqual(fila.estado, estado)

    def test_reemplazar_vuelve_a_avisar_con_el_nuevo_vencimiento(self):
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(expira_en=timezone.now() + timedelta(days=1))
        tokens.barrer()
        self.cuenta.refresh_from_db()
        self.assertIsNotNone(self.cuenta.avisada_en)
        tokens.guardar_token(self.cuenta, "NUEVO", timezone.now() + timedelta(days=1))
        self.assertIsNone(CuentaMeta.objects.get(pk=self.cuenta.pk).avisada_en)
        self.assertEqual(tokens.barrer()["avisadas"], 1)

    def test_verificar_pone_el_vencimiento_y_usa_el_token_de_app(self):
        self.graph.al("GET", "debug_token", httpx.Response(200, json={"data": {"is_valid": True, "expires_at": 1893456000,
                                                                               "scopes": ["whatsapp_business_messaging"]}}))  # fmt: skip
        hecho = tokens.verificar(self.cuenta)
        self.assertTrue(hecho["valido"])
        self.assertIsNotNone(CuentaMeta.objects.get(pk=self.cuenta.pk).expira_en)
        self.assertEqual(self.graph.peticiones[0].headers["Authorization"], f"Bearer 123456|{SECRETO_APP}")

    def test_verificar_cero_no_vence_y_invalido_pide_reautorizar(self):
        self.graph.al("GET", "debug_token", httpx.Response(200, json={"data": {"is_valid": False, "expires_at": 0}}))
        self.assertFalse(tokens.verificar(self.cuenta)["valido"])
        fila = CuentaMeta.objects.get(pk=self.cuenta.pk)
        self.assertIsNone(fila.expira_en)
        self.assertEqual(fila.estado, EstadoCuenta.REAUTORIZAR)

    def test_el_token_no_sale_en_repr_ni_en_str(self):
        self.assertNotIn(TOKEN, repr(graph.Graph(TOKEN)))
        self.assertNotIn(self.cuenta.token_cifrado, str(self.cuenta) + repr(self.cuenta))


class ProgramadoTests(BaseMeta):
    def test_el_comando_corre_el_barrido(self):
        CuentaMeta.objects.filter(pk=self.cuenta.pk).update(expira_en=timezone.now() + timedelta(days=1))
        call_command("meta_barrer", stdout=StringIO())
        self.assertTrue(Evento.objects.filter(nombre=tokens.EVENTO_POR_VENCER).exists())


class TareasTests(SimpleTestCase):
    def test_blueprint_trae_el_periodico(self):
        self.assertIn("barrer", crear_blueprint().tasks)


class SecretoEnBitacoraTests(BaseMeta):
    def test_el_token_no_queda_en_ejecucion_ni_en_la_salida(self):
        hecho = acciones.ejecutar("meta.crear_cuenta", self.jefe, {"clave": "otra", "nombre": "Otra", "tipo": "whatsapp",
                                                                   "token": "TOKEN-SECRETISIMO"}, via="mcp")  # fmt: skip
        self.assertNotIn("TOKEN-SECRETISIMO", json.dumps(hecho.salida, default=str))
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual(ejecucion.datos["token"], "***")
        self.assertNotIn("TOKEN-SECRETISIMO", json.dumps([ejecucion.datos, ejecucion.salida], default=str))
        self.assertEqual(tokens.token_de(CuentaMeta.objects.get(clave="otra")), "TOKEN-SECRETISIMO")

    def test_tampoco_si_la_entrada_no_valido(self):
        with self.assertRaises(acciones.EntradaInvalida):
            acciones.ejecutar("meta.crear_cuenta", self.jefe, {"clave": "no vale", "nombre": "Otra", "tipo": "w",
                                                               "token": "TOKEN-SECRETISIMO"}, via="mcp")  # fmt: skip
        ejecucion = Ejecucion.objects.order_by("-pk").first()
        self.assertEqual(ejecucion.accion, "meta.crear_cuenta")
        self.assertNotIn("TOKEN-SECRETISIMO", json.dumps(ejecucion.datos, default=str))
