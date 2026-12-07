"""djangom.mcp, fase 2, 2026-10-31: OAuth 2.1 con django-oauth-toolkit para Claude y ChatGPT.

Lo que cuidan las pruebas (scout MCP): PKCE S256 obligatorio, el token solo sirve para la URL de este MCP (RFC 8707),
sin token el 401 dice dónde está el documento de recurso protegido, los metadatos anuncian `none`, CIMD y S256, el
consentimiento angosta el alcance y revocar una conexión corta el acceso de inmediato.
"""

import base64
import hashlib
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.test import override_settings

from djangom import acciones
from djangom.mcp import dcr
from djangom.mcp.models import Concesion
from tests.mcp_base import CALLBACK, RECURSO, Base


class MetadatosTests(Base):
    def test_recurso_protegido_en_raiz_y_sub_ruta(self):
        for ruta in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            with self.subTest(ruta):
                datos = self.client.get(ruta).json()
                self.assertEqual(datos["resource"], RECURSO)
                self.assertEqual(datos["authorization_servers"], ["http://testserver"])
                self.assertEqual(datos["scopes_supported"], ["mcp"])

    def test_servidor_de_autorizacion(self):
        datos = self.client.get("/.well-known/oauth-authorization-server").json()
        self.assertEqual(datos["issuer"], "http://testserver")
        self.assertEqual(datos["code_challenge_methods_supported"], ["S256"])
        self.assertIn("none", datos["token_endpoint_auth_methods_supported"])
        self.assertTrue(datos["client_id_metadata_document_supported"])
        self.assertTrue(datos["authorization_response_iss_parameter_supported"])
        self.assertEqual(datos["authorization_endpoint"], "http://testserver/o/authorize/")
        self.assertEqual(datos["registration_endpoint"], "http://testserver/o/register/")
        self.assertEqual(datos["response_types_supported"], ["code"])

    @override_settings(DJANGOM={"MCP_RECURSO": "https://crm.ejemplo.mx/mcp"})
    def test_recurso_detras_de_proxy(self):
        datos = self.client.get("/.well-known/oauth-protected-resource").json()
        self.assertEqual((datos["resource"], datos["authorization_servers"]), ("https://crm.ejemplo.mx/mcp",
                                                                                ["https://crm.ejemplo.mx"]))  # fmt: skip
        r = self.client.post("/mcp", "{}", content_type="application/json")
        self.assertIn('resource_metadata="https://crm.ejemplo.mx/.well-known/oauth-protected-resource/mcp"',
                      r["WWW-Authenticate"])  # fmt: skip


class FlujoTests(Base):
    def test_flujo_completo_y_llamada(self):
        respuesta = self.autorizar()
        self.assertEqual(respuesta["token_type"], "Bearer")
        self.assertIn("refresh_token", respuesta)
        concesion = Concesion.objects.get()
        self.assertEqual(concesion.cliente, "claude.ai")
        self.assertEqual((concesion.alcance["ver"], concesion.alcance["mover"]), (["fichas.*"], ["fichas.*"]))
        r = self.rpc("tools/list", valor=respuesta["access_token"])
        self.assertEqual(r.status_code, 200, r.content)

    def test_sin_token_401_con_resource_metadata(self):
        r = self.rpc("tools/list")
        self.assertEqual(r.status_code, 401)
        self.assertIn('resource_metadata="http://testserver/.well-known/oauth-protected-resource/mcp"',
                      r["WWW-Authenticate"])  # fmt: skip
        r = self.rpc("tools/list", valor="inventado")
        self.assertEqual(r.status_code, 401)
        self.assertIn('error="invalid_token"', r["WWW-Authenticate"])

    def test_audiencia_equivocada_401(self):
        """Un token pedido para otro recurso no entra al MCP, aunque lo emita este mismo servidor."""
        self.client.force_login(self.ana)
        r = self.client.get("/o/authorize/", {"response_type": "code", "client_id": self.app.client_id,
                                              "redirect_uri": CALLBACK, "resource": "https://otro.mx/mcp"})  # fmt: skip
        self.assertEqual(r.status_code, 400)
        # Aunque el token traiga el recurso de otro sitio (p. ej. con MCP_RECURSO cambiado después), se rechaza.
        valor = self.acceso()
        with override_settings(DJANGOM={"MCP_RECURSO": "https://otro.mx/mcp"}):
            self.assertEqual(self.rpc("tools/list", valor=valor).status_code, 401)
        self.assertEqual(self.rpc("tools/list", valor=valor).status_code, 200)

    def test_pkce_obligatorio(self):
        self.client.force_login(self.ana)
        r = self.client.get("/o/authorize/", {"response_type": "code", "client_id": self.app.client_id,
                                              "redirect_uri": CALLBACK, "resource": RECURSO, "state": "s"})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        self.assertIn("error=invalid_request", r["Location"])
        # «plain» no llega a código: DOT lo rechaza al emitirlo (COMPLIANT_BCP_RFC9700_PKCE_METHOD).
        r = self.client.post("/o/authorize/", {"response_type": "code", "client_id": self.app.client_id,
                                               "redirect_uri": CALLBACK, "resource": RECURSO, "state": "s",
                                               "scope": "mcp", "code_challenge": "x" * 43,
                                               "code_challenge_method": "plain", "allow": "on", "ver": ["fichas"]})  # fmt: skip
        self.assertIn("error=", r["Location"])
        self.assertNotIn("code=", r["Location"])
        self.assertFalse(Concesion.objects.exists())

    def test_verificador_equivocado(self):
        reto = base64.urlsafe_b64encode(hashlib.sha256(b"b" * 50).digest()).rstrip(b"=").decode()
        consulta = {
            "response_type": "code",
            "client_id": self.app.client_id,
            "redirect_uri": CALLBACK,
            "state": "s",
            "code_challenge": reto,
            "code_challenge_method": "S256",
            "resource": RECURSO,
            "scope": "mcp",
        }
        self.client.force_login(self.ana)
        r = self.client.post("/o/authorize/", {**consulta, "allow": "on", "ver": ["fichas"]})
        codigo = parse_qs(urlsplit(r["Location"]).query)["code"][0]
        r = self.client.post("/o/token/", {"grant_type": "authorization_code", "code": codigo, "redirect_uri": CALLBACK,
                                           "client_id": self.app.client_id, "code_verifier": "a" * 50})  # fmt: skip
        self.assertEqual(r.status_code, 400)

    def test_refresh_con_rotacion_conserva_la_concesion(self):
        primero = self.autorizar()
        r = self.client.post("/o/token/", {"grant_type": "refresh_token", "refresh_token": primero["refresh_token"],
                                           "client_id": self.app.client_id})  # fmt: skip
        self.assertEqual(r.status_code, 200, r.content)
        segundo = r.json()
        self.assertNotEqual(segundo["refresh_token"], primero["refresh_token"])
        self.assertEqual(self.rpc("tools/list", valor=segundo["access_token"]).status_code, 200)
        self.assertEqual(self.rpc("tools/list", valor=primero["access_token"]).status_code, 401)

    def test_cancelar_no_crea_concesion(self):
        self.client.force_login(self.ana)
        consulta = {
            "response_type": "code",
            "client_id": self.app.client_id,
            "redirect_uri": CALLBACK,
            "state": "s",
            "code_challenge": "x" * 43,
            "code_challenge_method": "S256",
            "resource": RECURSO,
            "scope": "mcp",
        }
        r = self.client.post("/o/authorize/", consulta)
        self.assertIn("error=access_denied", r["Location"])
        self.assertFalse(Concesion.objects.exists())

    def _consulta(self, **extra):
        return {
            "response_type": "code", "client_id": self.app.client_id, "redirect_uri": CALLBACK, "state": "s",
            "code_challenge": "x" * 43, "code_challenge_method": "S256", "resource": RECURSO, "scope": "mcp", **extra,
        }  # fmt: skip

    def test_sin_pantalla_nunca_sale_codigo(self):
        """Revisión de seguridad 2026-10-31: con skip_authorization, o approval_prompt=auto y un token previo, DOT
        aprobaría sin preguntar. El GET muestra el consentimiento y no emite código ni concesión."""
        self.acceso()  # deja un token vigente de esta aplicación
        concesiones_antes = Concesion.objects.count()
        self.client.force_login(self.ana)
        for etiqueta, salta in (("auto", False), ("skip", True)):
            with self.subTest(etiqueta):
                type(self.app).objects.filter(pk=self.app.pk).update(skip_authorization=salta)
                r = self.client.get("/o/authorize/", self._consulta(approval_prompt="auto"))
                self.assertEqual(r.status_code, 200, r.content[:300])
                self.assertContains(r, 'name="allow"')
                self.assertNotIn("Location", r.headers)
        self.assertEqual(Concesion.objects.count(), concesiones_antes)

    def test_cliente_autoregistrado_sin_verificar(self):
        """Revisión de seguridad 2026-10-31: el nombre de un cliente de DCR o CIMD lo eligió él; la pantalla lo
        rotula «sin verificar» junto al host de su redirect_uri."""
        self.client.force_login(self.ana)
        r = self.client.get("/o/authorize/", self._consulta())
        self.assertNotContains(r, "sin verificar")
        for origen in ("dcr", "cimd"):
            with self.subTest(origen):
                type(self.app).objects.filter(pk=self.app.pk).update(registration_source=origen)
                r = self.client.get("/o/authorize/", self._consulta())
                self.assertContains(r, "sin verificar")
                self.assertContains(r, urlsplit(CALLBACK).netloc)

    def test_sin_permiso_de_conectar(self):
        self.client.force_login(self.captura)  # fichas.editar sin agentes
        r = self.client.get("/o/authorize/", {"client_id": self.app.client_id, "resource": RECURSO})
        self.assertEqual(r.status_code, 403)

    def test_redirect_http_fuera_de_loopback(self):
        self.app.redirect_uris = "http://evil.mx/cb http://127.0.0.1/callback"
        self.app.save()
        self.client.force_login(self.ana)
        base = {
            "response_type": "code",
            "client_id": self.app.client_id,
            "resource": RECURSO,
            "state": "s",
            "code_challenge": "x" * 43,
            "code_challenge_method": "S256",
        }
        self.assertEqual(
            self.client.get("/o/authorize/", {**base, "redirect_uri": "http://evil.mx/cb"}).status_code, 400
        )
        r = self.client.get("/o/authorize/", {**base, "redirect_uri": "http://127.0.0.1:53121/callback"})
        self.assertEqual(r.status_code, 200)


class ConexionesTests(Base):
    def test_revocar_corta_el_acceso(self):
        valor = self.acceso()
        concesion = Concesion.objects.get()
        self.client.force_login(self.ana)
        r = self.client.get("/agentes/conexiones/")
        self.assertContains(r, "claude.ai")
        self.assertContains(r, "Activa")
        self.client.post(f"/agentes/conexiones/{concesion.pk}/revocar/")
        self.client.logout()
        self.assertEqual(self.rpc("tools/list", valor=valor).status_code, 401)
        self.client.force_login(self.ana)
        self.assertContains(self.client.get("/agentes/conexiones/"), "Revocada")

    def test_lo_ajeno_no_se_revoca(self):
        self.acceso(self.beto)
        concesion = Concesion.objects.get()
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("mcp.revocar_conexion", self.ana, {"id": concesion.pk})
        self.assertEqual(acciones.ejecutar("mcp.conexiones", self.ana).salida["total"], 0)
        self.assertEqual(acciones.ejecutar("mcp.conexiones", self.admin).salida["total"], 1)

    def test_ningun_agente_maneja_conexiones(self):
        valor = self.acceso()
        lista = [t["name"] for t in self.rpc("tools/list", valor=valor).json()["result"]["tools"]]
        self.assertNotIn("mcp.conexiones", lista)
        with self.assertRaises(acciones.FueraDeAlcance):
            acciones.ejecutar("mcp.conexiones", self.ana, via="rest")


class RegistroDinamicoTests(Base):
    """Consejo 2026-10-31: el registro dinámico (DCR) iba con AllowAllDCRPermission, anónimo y sin tope: cualquiera
    creaba Applications sin límite. Ahora `RegistroConTope` deja MCP_DCR_POR_MINUTO por IP y minuto."""

    def registrar(self, ip="203.0.113.7"):
        cuerpo = {"client_name": "x", "redirect_uris": [CALLBACK], "grant_types": ["authorization_code"],
                  "token_endpoint_auth_method": "none"}  # fmt: skip
        return self.client.post("/o/register/", cuerpo, content_type="application/json", REMOTE_ADDR=ip)

    def test_tope_por_ip(self):
        cache.clear()
        # El minuto fijo: si la prueba cruzaba el cambio de minuto, la cuenta volvía a cero (falló en la suite de la tanda 2b).
        with (
            mock.patch.object(dcr, "tope_por_minuto", return_value=2),
            mock.patch.object(dcr.time, "time", return_value=600.0),
        ):
            self.assertEqual([self.registrar().status_code for _ in range(2)], [201, 201])
            self.assertEqual(self.registrar().status_code, 401)
            self.assertEqual(self.registrar(ip="198.51.100.9").status_code, 201)  # otra IP cuenta aparte

    @override_settings(DJANGOM={"WEB_PROXIES_DE_CONFIANZA": 1})
    def test_detras_del_proxy_cuenta_por_cliente(self):
        """Consejo 2026-10-31: con REMOTE_ADDR, detrás del proxy todos compartían un tope de 10 por minuto."""
        cache.clear()
        cuerpo = {"client_name": "x", "redirect_uris": [CALLBACK], "grant_types": ["authorization_code"],
                  "token_endpoint_auth_method": "none"}  # fmt: skip

        def registrar(cliente):
            return self.client.post("/o/register/", cuerpo, content_type="application/json", REMOTE_ADDR="10.0.0.1",
                                    HTTP_X_FORWARDED_FOR=cliente).status_code  # fmt: skip

        with mock.patch.object(dcr, "tope_por_minuto", return_value=1):
            self.assertEqual([registrar("203.0.113.7"), registrar("203.0.113.7")], [201, 401])
            self.assertEqual(registrar("198.51.100.9"), 201)  # otro cliente tras el mismo proxy
