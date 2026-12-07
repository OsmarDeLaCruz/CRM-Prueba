"""djangom.mcp, fase 2, pulido, 2026-10-31: conformidad con el SDK oficial de MCP (paquete `mcp` 2.3.0).

Las demás pruebas de djangom.mcp arman el JSON-RPC a mano; esta levanta el servidor de verdad (LiveServerTestCase) y
le habla con el cliente oficial por Streamable HTTP, en los dos modos que sirve djangom.mcp: 2026-07-28 (sin sesión,
`server/discover`) y 2025-11-25 (`initialize`). En cada uno: conectar, `tools/list` y `tools/call` con un token de
una concesión real, sacada del flujo OAuth con el cliente de pruebas de Django (sin navegador).

`mcp` no es dependencia de djangoM: sin él la prueba se salta. Para correrla:

    uv run --with mcp==2.3.0 python runtests.py tests.test_mcp_conformidad
"""

import asyncio
import importlib.util
from unittest import skipUnless

from django.contrib.auth.models import User
from django.test import LiveServerTestCase, override_settings
from oauth2_provider.models import get_application_model

from djangom import permisos
from djangom.acciones import registro
from djangom.permisos import registro as registro_permisos
from tests import test_acciones
from tests.app_prueba.models import Ficha, Linea
from tests.mcp_base import CALLBACK
from tests.mcp_base import Base as BaseMcp

HAY_SDK = importlib.util.find_spec("mcp") is not None and importlib.util.find_spec("mcp.client.client") is not None


async def _conversar(url: str, valor: str, modo: str, ficha_id: int) -> dict:
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    http = create_mcp_http_client(headers={"Authorization": f"Bearer {valor}"})
    async with http, Client(streamable_http_client(url, http_client=http, terminate_on_close=False), mode=modo) as c:
        herramientas = (await c.list_tools()).tools
        leida = await c.call_tool("fichas__ver", {"id": ficha_id})
        ajena = await c.call_tool("fichas__ver", {"id": ficha_id + 1000})
        return {
            "version": c.protocol_version,
            "servidor": c.server_info.name if c.server_info else None,
            "herramientas": {h.name: h for h in herramientas},
            "leida": leida,
            "ajena": ajena,
        }


@skipUnless(HAY_SDK, "Sin el SDK de MCP: uv run --with mcp==2.3.0 python runtests.py tests.test_mcp_conformidad")
@override_settings(ROOT_URLCONF="tests.mcp_urls")
class ConformidadSdkTests(LiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("fichas", "Fichas")
        permisos.registrar_rol("persona", "Persona", {"fichas": "editar", "agentes": "editar"})
        permisos.registrar_alcance(Ficha, permisos.solo_lo_mio("responsable"))
        test_acciones._registrar_acciones()
        for nombre in test_acciones.NOMBRES:
            cls.addClassCleanup(registro.quitar, nombre)
        super().setUpClass()

    def setUp(self):
        self.url = f"{self.live_server_url}/mcp"
        ajustes = self.settings(DJANGOM={"MCP_RECURSO": self.url})
        ajustes.enable()
        self.addCleanup(ajustes.disable)
        permisos.sincronizar()
        self.ana = User.objects.create_user("ana")
        permisos.asignar_rol(self.ana, "persona")
        self.app = get_application_model().objects.create(
            name="Claude", client_id="claude-pruebas", client_type="public",
            authorization_grant_type="authorization-code", redirect_uris=CALLBACK, client_secret="",
        )  # fmt: skip
        self.ficha = Ficha.objects.create(titulo="Mía", linea=Linea.objects.create(nombre="Mostrador"),
                                          responsable=self.ana)  # fmt: skip
        self.valor = BaseMcp.autorizar(self, self.ana, ver=("fichas",), mover=(), recurso=self.url)["access_token"]

    def conversar(self, modo: str) -> dict:
        return asyncio.run(_conversar(self.url, self.valor, modo, self.ficha.pk))

    def revisar(self, r: dict, version: str, servidor: str | None = "djangom") -> None:
        self.assertEqual(r["version"], version)
        self.assertEqual(r["servidor"], servidor)
        # La concesión solo deja ver fichas: las de mover no salen como herramienta.
        self.assertIn("fichas__ver", r["herramientas"])
        self.assertNotIn("fichas__crear", r["herramientas"])
        esquema = r["herramientas"]["fichas__ver"].input_schema
        self.assertEqual(esquema["type"], "object")
        self.assertIn("id", esquema["properties"])
        self.assertFalse(r["leida"].is_error, r["leida"])
        self.assertEqual(r["leida"].structured_content["salida"]["titulo"], "Mía")
        self.assertTrue(r["ajena"].is_error)

    def test_moderno_2026_07_28(self):
        """Con la versión fija, el cliente no pregunta `server/discover`: no conoce el nombre del servidor."""
        self.revisar(self.conversar("2026-07-28"), "2026-07-28", servidor=None)

    def test_descubrimiento_automatico(self):
        """`auto` hace `server/discover` y adopta la versión moderna."""
        self.revisar(self.conversar("auto"), "2026-07-28")

    def test_initialize_2025_11_25(self):
        self.revisar(self.conversar("legacy"), "2025-11-25")
