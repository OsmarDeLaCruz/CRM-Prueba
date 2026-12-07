"""djangom.mcp, fase 2, 2026-10-31: el endpoint MCP (spec 2026-07-28 sin sesión, más initialize de 2025-11-25).

Lo que cuidan las pruebas: una herramienta por acción visible para el rol y la concesión, cabeceras que no coinciden
(-32020) y versión no soportada (-32022) como errores de protocolo, los errores de negocio como `isError`, lo ajeno
como «no encontrado», y una confirmación que se aprueba en el CRM y se reintenta con `confirmacion=<id>`.
"""

import json

from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from djangom import acciones
from djangom.acciones import registro
from djangom.acciones.models import Ejecucion
from djangom.mcp import herramientas
from djangom.mcp.models import Concesion
from tests.mcp_base import Base


class ProtocoloTests(Base):
    def setUp(self):
        super().setUp()
        self.valor = self.acceso()

    def resultado(self, r):
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["result"]

    def test_discover_moderno(self):
        res = self.resultado(self.rpc("server/discover", valor=self.valor))
        self.assertEqual((res["resultType"], res["supportedVersions"]), ("complete", ["2026-07-28"]))
        self.assertIn("tools", res["capabilities"])
        self.assertEqual(res["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "djangom")

    def test_initialize_2025_11_25_sin_sesion(self):
        r = self.rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                    "clientInfo": {"name": "c", "version": "1"}}, valor=self.valor, moderno=False)  # fmt: skip
        res = self.resultado(r)
        self.assertEqual(res["protocolVersion"], "2025-11-25")
        self.assertNotIn("Mcp-Session-Id", r)
        r = self.rpc("notifications/initialized", valor=self.valor, moderno=False, id_=None)
        self.assertEqual((r.status_code, r.content), (202, b""))
        cab = {"MCP-Protocol-Version": "2025-11-25", "Mcp-Session-Id": "ignorada"}
        res = self.resultado(self.rpc("tools/list", valor=self.valor, moderno=False, cabeceras=cab))
        self.assertNotIn("resultType", res)
        self.assertEqual(self.resultado(self.rpc("ping", valor=self.valor, moderno=False, cabeceras=cab)), {})

    def test_cabeceras_que_no_coinciden(self):
        casos = [
            {"Mcp-Method": "tools/call"},
            {"MCP-Protocol-Version": "2025-11-25"},
        ]
        for cab in casos:
            with self.subTest(cab):
                r = self.rpc("tools/list", valor=self.valor, cabeceras=cab)
                self.assertEqual((r.status_code, r.json()["error"]["code"]), (400, -32020))
        r = self.rpc("tools/call", {"name": "fichas__ver", "arguments": {"id": 1}}, valor=self.valor,
                     cabeceras={"Mcp-Name": "fichas__crear"})  # fmt: skip
        self.assertEqual(r.json()["error"]["code"], -32020)

    def test_mcp_name_en_base64(self):
        import base64

        nombre = "=?base64?" + base64.b64encode(b"fichas__ver").decode() + "?="
        r = self.rpc("tools/call", {"name": "fichas__ver", "arguments": {"id": self.mia.pk}}, valor=self.valor,
                     cabeceras={"Mcp-Name": nombre})  # fmt: skip
        self.assertEqual(r.status_code, 200, r.content)

    def test_version_no_soportada(self):
        r = self.rpc("tools/list", valor=self.valor, version="2099-01-01")
        error = r.json()["error"]
        self.assertEqual((r.status_code, error["code"]), (400, -32022))
        self.assertEqual(error["data"], {"supported": ["2026-07-28"], "requested": "2099-01-01"})
        r = self.rpc("tools/list", valor=self.valor, moderno=False, cabeceras={"MCP-Protocol-Version": "2000-01-01"})
        self.assertEqual(r.json()["error"]["code"], -32022)

    def test_errores_de_transporte(self):
        auth = {"Authorization": f"Bearer {self.valor}"}
        self.assertEqual(self.client.get("/mcp", headers=auth).status_code, 405)
        self.assertEqual(self.client.delete("/mcp", headers=auth)["Allow"], "POST")
        r = self.client.post("/mcp", "no", content_type="application/json", headers=auth)
        self.assertEqual((r.status_code, r.json()["error"]["code"]), (400, -32700))
        r = self.client.post("/mcp", "[]", content_type="application/json", headers=auth)
        self.assertEqual(r.json()["error"]["code"], -32600)
        self.assertEqual(self.rpc("nada/esto", valor=self.valor).status_code, 404)
        r = self.client.post("/mcp", "{}", content_type="text/plain", headers=auth)
        self.assertEqual(r.status_code, 415)
        r = self.rpc("tools/list", valor=self.valor, cabeceras={"Origin": "https://malo.mx"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.rpc("tools/list", valor=self.valor, cabeceras={"Origin": "http://testserver"}).status_code,
                         200)  # fmt: skip
        with override_settings(DJANGOM={"MCP_CUERPO_MAX": 50}):
            self.assertEqual(self.rpc("tools/list", valor=self.valor).status_code, 413)


class HerramientasTests(Base):
    def lista(self, valor):
        r = self.rpc("tools/list", valor=valor)
        self.assertEqual(r.status_code, 200, r.content)
        return {t["name"]: t for t in r.json()["result"]["tools"]}

    def test_una_por_accion_con_esquema_y_anotaciones(self):
        tools = self.lista(self.acceso())
        self.assertIn("fichas__ver", tools)
        self.assertNotIn("fichas__borrar", tools)  # ana no administra fichas
        ver, crear = tools["fichas__ver"], tools["fichas__crear"]
        self.assertEqual(ver["annotations"], {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                                              "openWorldHint": False})  # fmt: skip
        self.assertFalse(crear["annotations"]["readOnlyHint"])
        self.assertIn("titulo", crear["inputSchema"]["properties"])
        self.assertIn("simular", crear["inputSchema"]["properties"])
        self.assertIn("confirmacion", ver["inputSchema"]["properties"])
        self.assertNotIn("simular", tools["fichas__mandar"]["inputSchema"]["properties"])  # externa
        self.assertTrue(tools["fichas__cobrar"]["annotations"]["destructiveHint"])  # dinero

    def test_filtrado_por_rol(self):
        tools = self.lista(self.acceso(self.lectora, mover=()))
        self.assertIn("fichas__ver", tools)
        self.assertNotIn("fichas__crear", tools)

    def test_filtrado_por_alcance_de_la_concesion(self):
        tools = self.lista(self.acceso(mover=()))
        self.assertIn("fichas__ver", tools)
        self.assertNotIn("fichas__crear", tools)
        self.assertEqual(Concesion.objects.get().alcance["mover"], [])

    @override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": []}})
    def test_filtrado_por_alcance_global(self):
        self.assertNotIn("fichas__crear", self.lista(self.acceso()))

    @override_settings(DJANGOM={"MCP_SEPARADOR": "."})
    def test_separador_configurable(self):
        """Con punto (válido en la spec de MCP) para un cliente que lo prefiera; de fábrica va `__`."""
        valor = self.acceso()
        self.assertIn("fichas.ver", self.lista(valor))
        self.assertNotIn("fichas__ver", self.lista(valor))
        r = self.rpc("tools/call", {"name": "fichas.crear", "arguments": {"titulo": "T", "linea_id": self.linea.pk}},
                     valor=valor)  # fmt: skip
        self.assertFalse(r.json()["result"]["isError"])

    def test_dos_acciones_con_la_misma_herramienta_es_error_de_configuracion(self):
        """Hallazgo del consejo (2026-11-01): con `__`, `fichas.a__b` y `fichas.a.b` daban `fichas__a__b` y una tapaba
        a la otra; ahora es error de configuración, como en djangom.agente. Igual un nombre de más de 64."""
        for nombre in ("fichas.a__b", "fichas.a.b"):
            registro.registrar(registro.Accion(nombre=nombre, funcion=lambda u, d: None, permiso="fichas.ver",
                                               efecto=registro.Efecto.LEE))  # fmt: skip
            self.addCleanup(registro.quitar, nombre)
        with self.assertRaisesMessage(ImproperlyConfigured, "dan la misma herramienta 'fichas__a__b'"):
            herramientas.visibles(self.ana)
        with self.assertRaises(ImproperlyConfigured):
            herramientas.nombre_herramienta("fichas." + "x" * 60)
        with self.settings(DJANGOM={"MCP_SEPARADOR": "."}):
            self.assertEqual(herramientas.nombre_herramienta("fichas.a__b"), "fichas.a__b")

    def test_ningun_campo_reservado_en_el_catalogo(self):
        for a in acciones.catalogo():
            with self.subTest(a.nombre):
                herramientas.esquema(a)


class LlamadasTests(Base):
    def setUp(self):
        super().setUp()
        self.valor = self.acceso()

    def llamar(self, nombre, argumentos=None):
        r = self.rpc("tools/call", {"name": nombre, "arguments": argumentos or {}}, valor=self.valor)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["result"]

    def test_feliz(self):
        res = self.llamar("fichas__crear", {"titulo": "Por MCP", "linea_id": self.linea.pk})
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["salida"]["texto"], "Por MCP")
        self.assertEqual(json.loads(res["content"][0]["text"]), res["structuredContent"])
        ejecucion = Ejecucion.objects.get(pk=res["structuredContent"]["ejecucion"])
        self.assertEqual((ejecucion.via, ejecucion.token_id), ("mcp", f"oauth:{Concesion.objects.get().pk}"))

    def test_simular_e_idempotencia(self):
        datos = {"titulo": "S", "linea_id": self.linea.pk}
        self.assertEqual(self.llamar("fichas__crear", {**datos, "simular": True})["structuredContent"]["resultado"],
                         "simulada")  # fmt: skip
        self.llamar("fichas__crear", {**datos, "clave_idempotencia": "k"})
        res = self.llamar("fichas__crear", {**datos, "clave_idempotencia": "k"})
        self.assertEqual(res["structuredContent"]["resultado"], "repetida")

    def test_no_encontrado_sobre_lo_ajeno(self):
        ajena = self.crear_ficha(self.beto, titulo="De Beto").valor
        res = self.llamar("fichas__ver", {"id": ajena.pk})
        self.assertTrue(res["isError"])
        self.assertEqual(res["structuredContent"]["error"], "NoEncontrado")

    def test_errores_de_negocio_y_entrada(self):
        res = self.llamar("fichas__crear", {"titulo": "prohibido", "linea_id": self.linea.pk})
        self.assertEqual((res["isError"], res["structuredContent"]["error"]), (True, "ReglaDeNegocio"))
        res = self.llamar("fichas__crear", {"titulo": "x"})
        self.assertEqual(res["structuredContent"]["error"], "EntradaInvalida")
        self.assertIn("linea_id", res["content"][0]["text"])
        r = self.rpc("tools/call", {"name": "fichas__borrar", "arguments": {}}, valor=self.valor)
        self.assertEqual(r.json()["error"]["code"], -32602)  # no está entre sus herramientas
        r = self.rpc("tools/call", {"name": "fichas__ver", "arguments": []}, valor=self.valor)
        self.assertEqual(r.json()["error"]["code"], -32602)

    @override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "confirmar": ["fichas.crear"]}})
    def test_confirmacion_aprobar_y_reintento(self):
        datos = {"titulo": "Con permiso", "linea_id": self.linea.pk}
        res = self.llamar("fichas__crear", datos)
        self.assertTrue(res["isError"])
        pk = res["structuredContent"]["confirmacion"]
        self.assertIn(f'"confirmacion": {pk}', res["content"][0]["text"])
        self.assertEqual(res["structuredContent"]["url_confirmaciones"], "http://testserver/agentes/confirmaciones/")
        acciones.ejecutar("acciones.aprobar_confirmacion", self.ana, {"id": pk})
        res = self.llamar("fichas__crear", {**datos, "confirmacion": pk})
        self.assertFalse(res["isError"], res)
        res = self.llamar("fichas__crear", {**datos, "confirmacion": pk})
        self.assertEqual(res["structuredContent"]["error"], "ConfirmacionInvalida")
