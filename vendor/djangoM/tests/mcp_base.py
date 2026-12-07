"""Base de las pruebas de djangom.mcp: un cliente público como Claude y el flujo OAuth completo con PKCE S256."""

import base64
import hashlib
import json
import secrets
from urllib.parse import parse_qs, urlsplit

from django.test import override_settings
from oauth2_provider.models import get_application_model

from djangom import permisos
from djangom.permisos import registro as registro_permisos
from tests.test_acciones_tokens import Base as BaseTokens

RECURSO = "http://testserver/mcp"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
MODERNA = "2026-07-28"


@override_settings(ROOT_URLCONF="tests.mcp_urls")
class Base(BaseTokens):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_rol("lectora", "Lectora", {"fichas": "ver", "agentes": "editar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.lectora = cls.usuario("lectora", "lectora")
        cls.app = get_application_model().objects.create(
            name="Claude", client_id="claude-pruebas", client_type="public",
            authorization_grant_type="authorization-code", redirect_uris=CALLBACK, client_secret="",
        )  # fmt: skip

    def autorizar(self, usuario=None, ver=("fichas",), mover=("fichas",), recurso=RECURSO, verificador=None):
        """El flujo completo: authorize → consentimiento → código → token. Devuelve la respuesta del token."""
        usuario = usuario or self.ana
        verificador = verificador or secrets.token_urlsafe(48)
        reto = base64.urlsafe_b64encode(hashlib.sha256(verificador.encode()).digest()).rstrip(b"=").decode()
        consulta = {
            "response_type": "code", "client_id": self.app.client_id, "redirect_uri": CALLBACK, "state": "s1",
            "code_challenge": reto, "code_challenge_method": "S256", "resource": recurso, "scope": "mcp",
        }  # fmt: skip
        self.client.force_login(usuario)
        r = self.client.get("/o/authorize/", consulta)
        self.assertEqual(r.status_code, 200, r.content[:500])
        formulario = {**consulta, "allow": "on", "ver": list(ver), "mover": list(mover)}
        r = self.client.post("/o/authorize/", formulario)
        self.assertEqual(r.status_code, 302, r.content[:500])
        destino = urlsplit(r["Location"])
        self.assertEqual(f"{destino.scheme}://{destino.netloc}{destino.path}", CALLBACK)
        codigo = parse_qs(destino.query)["code"][0]
        self.client.logout()
        r = self.client.post("/o/token/", {
            "grant_type": "authorization_code", "code": codigo, "redirect_uri": CALLBACK,
            "client_id": self.app.client_id, "code_verifier": verificador, "resource": recurso,
        })  # fmt: skip
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def acceso(self, usuario=None, **opciones) -> str:
        return self.autorizar(usuario, **opciones)["access_token"]

    def rpc(self, metodo, params=None, *, valor=None, version=MODERNA, cabeceras=None, id_=1, moderno=True):
        params = dict(params or {})
        extra = {}
        if moderno:
            params["_meta"] = {
                "io.modelcontextprotocol/protocolVersion": version,
                "io.modelcontextprotocol/clientCapabilities": {},
            }
            extra = {"MCP-Protocol-Version": version, "Mcp-Method": metodo}
            if metodo == "tools/call":
                extra["Mcp-Name"] = params.get("name", "")
        if valor:
            extra["Authorization"] = f"Bearer {valor}"
        extra.update(cabeceras or {})
        mensaje = {"jsonrpc": "2.0", "method": metodo, "params": params}
        if id_ is not None:
            mensaje["id"] = id_
        return self.client.post("/mcp", json.dumps(mensaje), content_type="application/json", headers=extra)
