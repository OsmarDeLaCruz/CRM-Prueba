"""djangom.acciones, fase 2, 2026-10-31: el adaptador REST (`Authorization: Bearer`, vía "rest").

Lo que cuidan las pruebas: sin token no hay nada (tampoco con la sesión de una persona), el catálogo solo muestra lo que
el token puede ejecutar, cada error tipado tiene su código HTTP y la confirmación viaja como 428 con su id.
"""

import json
from io import BytesIO

from django.test import Client, override_settings

from djangom import acciones
from djangom.acciones.models import Ejecucion
from tests.test_acciones_tokens import Base

CON_TOPES = {
    "ACCIONES_AGENTES": {
        "ver": ["*"], "mover": ["fichas.*"], "confirmar": ["fichas.mandar"],
        "topes": {"fichas.cobrar": {"monto_operacion": "100", "por_minuto": 2}},
    }
}  # fmt: skip


@override_settings(ROOT_URLCONF="tests.acciones_urls")
class RestTests(Base):
    def setUp(self):
        super().setUp()
        self.cliente = Client(enforce_csrf_checks=True)
        self.registro, self.valor = self.token(self.captura, via="rest")

    def llamar(self, nombre, cuerpo=None, valor=None, crudo=None):
        return self.cliente.post(
            f"/api/acciones/{nombre}/", crudo if crudo is not None else json.dumps(cuerpo or {}),
            content_type="application/json", headers={"Authorization": f"Bearer {valor or self.valor}"},
        )  # fmt: skip

    def test_ejecutar(self):
        r = self.llamar("fichas.crear", {"datos": {"titulo": "REST", "linea_id": self.linea.pk}})
        self.assertEqual(r.status_code, 200, r.content)
        cuerpo = r.json()
        self.assertEqual((cuerpo["resultado"], cuerpo["salida"]["texto"]), ("ok", "REST"))
        ejecucion = Ejecucion.objects.get(pk=cuerpo["ejecucion"])
        self.assertEqual((ejecucion.via, ejecucion.token_id), ("rest", str(self.registro.pk)))

    def test_cuerpo_chunked(self):
        """T1-03, cimejal e2a4e08: sin Content-Length y bajo gunicorn (wsgi.input_terminated), request.body salía vacío y
        la acción corría sin datos."""
        crudo = json.dumps({"datos": {"titulo": "Chunked", "linea_id": self.linea.pk}}).encode()
        r = self.cliente.post(
            "/api/acciones/fichas.crear/", crudo, content_type="application/json",
            headers={"Authorization": f"Bearer {self.valor}"},
            CONTENT_LENGTH="", **{"wsgi.input": BytesIO(crudo), "wsgi.input_terminated": True},
        )  # fmt: skip
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["salida"]["texto"], "Chunked")

    def test_simular_e_idempotencia(self):
        datos = {"titulo": "R", "linea_id": self.linea.pk}
        self.assertEqual(self.llamar("fichas.crear", {"datos": datos, "simular": True}).json()["resultado"], "simulada")
        self.llamar("fichas.crear", {"datos": datos, "clave_idempotencia": "k1"})
        r = self.llamar("fichas.crear", {"datos": datos, "clave_idempotencia": "k1"})
        self.assertEqual(r.json()["resultado"], "repetida")

    def test_sin_token_o_con_sesion(self):
        self.cliente.force_login(self.captura)
        r = self.cliente.get("/api/acciones/catalogo/")
        self.assertEqual(r.status_code, 401)
        self.assertIn("Bearer", r["WWW-Authenticate"])

    def test_token_de_otra_via_o_revocado(self):
        _, de_cli = self.token(self.captura, via="cli")
        self.assertEqual(self.llamar("fichas.ver", {"datos": {"id": 1}}, valor=de_cli).status_code, 401)
        acciones.ejecutar("acciones.revocar_token", self.admin, {"id": self.registro.pk})
        self.assertEqual(self.llamar("fichas.ver", {"datos": {"id": 1}}).status_code, 401)

    def test_catalogo_solo_lo_que_el_token_puede(self):
        registro, valor = self.token(self.captura, alcance={"ver": ["fichas.ver"], "mover": []})
        r = self.cliente.get("/api/acciones/catalogo/", headers={"Authorization": f"Bearer {valor}"})
        self.assertEqual([a["nombre"] for a in r.json()["acciones"]], ["fichas.ver"])
        self.assertIn("properties", r.json()["acciones"][0]["esquema"])

    def test_codigos(self):
        casos = [
            ("fichas.crear", {"datos": {"titulo": "x"}}, 400),
            ("fichas.crear", {"datos": {}, "otra": 1}, 400),
            ("fichas.borrar", {"datos": {"id": self.mia.pk}}, 403),
            ("fichas.ver", {"datos": {"id": self.ajena.pk}}, 404),
            ("fichas.no_existe", {}, 404),
            ("fichas.crear", {"datos": {"titulo": "prohibido", "linea_id": self.linea.pk}}, 409),
        ]
        for nombre, cuerpo, codigo in casos:
            with self.subTest(nombre=nombre, cuerpo=cuerpo):
                r = self.llamar(nombre, cuerpo)
                self.assertEqual(r.status_code, codigo, r.content)
                self.assertIn("mensaje", r.json())
        self.assertEqual(self.llamar("fichas.crear", crudo="no es json").status_code, 400)

    @override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": []}})
    def test_fuera_de_alcance_es_403(self):
        r = self.llamar("fichas.crear", {"datos": {"titulo": "x", "linea_id": self.linea.pk}})
        self.assertEqual((r.status_code, r.json()["error"]), (403, "FueraDeAlcance"))

    @override_settings(DJANGOM=CON_TOPES)
    def test_confirmacion_428_y_reintento(self):
        r = self.llamar("fichas.mandar")
        self.assertEqual(r.status_code, 428)
        pk = r.json()["confirmacion"]
        self.assertEqual(self.llamar("fichas.mandar", {"confirmacion": pk}).status_code, 428)
        jefa = self.admin
        acciones.ejecutar("acciones.aprobar_confirmacion", jefa, {"id": pk})
        r = self.llamar("fichas.mandar", {"confirmacion": pk})
        self.assertEqual((r.status_code, r.json()["salida"]), (200, "enviado"))
        self.assertEqual(self.llamar("fichas.mandar", {"confirmacion": pk}).status_code, 409)

    @override_settings(DJANGOM=CON_TOPES)
    def test_topes(self):
        self.assertEqual(self.llamar("fichas.cobrar", {"datos": {"monto": "101"}}).status_code, 403)
        self.assertEqual(self.llamar("fichas.cobrar", {"datos": {"monto": "1"}}).status_code, 200)
        r = self.llamar("fichas.cobrar", {"datos": {"monto": "1"}})
        self.assertEqual((r.status_code, r.json()["error"]), (429, "LimiteDeTasa"))

    def test_solo_post_y_get(self):
        r = self.cliente.get("/api/acciones/fichas.ver/", headers={"Authorization": f"Bearer {self.valor}"})
        self.assertEqual(r.status_code, 405)


@override_settings(
    ROOT_URLCONF="tests.acciones_urls",
    DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "confirmar": ["fichas.crear"]}},
)
class PantallasTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ana)

    def test_crear_muestra_el_valor_una_vez(self):
        r = self.client.post("/agentes/tokens/nuevo/", {"nombre": "n8n", "via": "rest", "caduca_dias": "30"})
        self.assertEqual(r.status_code, 200)
        valor = r.context["valor"]
        self.assertContains(r, valor)
        self.assertIn("no-store", r["Cache-Control"])
        r = self.client.get("/agentes/tokens/")
        self.assertNotContains(r, valor)
        self.assertContains(r, valor[:11])

    def test_errores_vuelven_al_formulario(self):
        r = self.client.post("/agentes/tokens/nuevo/", {"nombre": "x", "caduca_dias": "30", "alcance": "{no"})
        self.assertContains(r, "no es JSON", status_code=422)
        r = self.client.post("/agentes/tokens/nuevo/", {"nombre": "x", "caduca_dias": "999"})
        self.assertContains(r, "365", status_code=422)

    def test_revocar(self):
        token, _ = self.token()
        self.client.post(f"/agentes/tokens/{token.pk}/revocar/")
        token.refresh_from_db()
        self.assertFalse(token.vigente)

    def test_aprobar_y_rechazar(self):
        pks = []
        for titulo in ("Una", "Dos"):
            try:
                self.crear_ficha(titulo=titulo, via="mcp")
            except acciones.RequiereConfirmacion as error:
                pks.append(error.confirmacion)
        r = self.client.get("/agentes/confirmaciones/")
        self.assertContains(r, "fichas.crear", count=2)
        self.client.post(f"/agentes/confirmaciones/{pks[0]}/decidir/", {"decision": "aprobar"})
        r = self.client.post(f"/agentes/confirmaciones/{pks[1]}/decidir/", {"decision": "rechazar"}, follow=True)
        self.assertContains(r, "Rechazar lleva motivo")
        self.crear_ficha(titulo="Una", via="mcp", confirmacion=pks[0])

    def test_sin_permiso(self):
        self.client.force_login(self.consulta)
        self.assertEqual(self.client.get("/agentes/tokens/").status_code, 403)
