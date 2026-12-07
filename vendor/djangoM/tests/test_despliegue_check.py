"""djangom_check: llaves de DJANGOM y middleware que piden las apps de djangom instaladas, declarados en su AppConfig.

T3-12, coebsa (fricción 4): ~25 llaves descubiertas leyendo docstrings, sin nada que dijera cuáles faltaban.
"""

import io

from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from djangom.despliegue import requisitos

WEB = apps.get_app_config("djangom_web").djangom_middleware
ORGANIZACION = apps.get_app_config("djangom_organizacion").djangom_middleware
TODO_EL_MIDDLEWARE = [*WEB, *ORGANIZACION]
TODAS_LAS_LLAVES = {
    "ACCIONES_AGENTES": {},
    "AUDITORIA_MODELOS": {},
    "MCP_RECURSO": "https://crm.ejemplo/mcp",
    "ADJUNTOS_MODELOS": ["app_prueba.cliente"],
    "FIRMAS_MODELOS": ["app_prueba.ficha"],
    "FIRMAS_ROLES": {"cliente": "Cliente"},
    "ANTHROPIC_API_KEY": "llave-de-prueba",
}


class DjangomCheckTests(SimpleTestCase):
    def correr(self, *argumentos):
        salida = io.StringIO()
        call_command("djangom_check", *argumentos, stdout=salida)
        return salida.getvalue()

    @override_settings(DJANGOM={}, MIDDLEWARE=[])
    def test_lista_lo_que_falta_por_app(self):
        with self.assertRaises(CommandError):
            self.correr()
        faltan = {(f.app, f.nombre) for f in requisitos.faltantes()}
        self.assertIn(("djangom.acciones", "ACCIONES_AGENTES"), faltan)
        self.assertIn(("djangom.mcp", "MCP_RECURSO"), faltan)
        self.assertIn(("djangom.adjuntos", "ADJUNTOS_MODELOS"), faltan)
        self.assertIn(("djangom.web", "djangom.web.middleware.SinNulosMiddleware"), faltan)
        self.assertIn(("djangom.organizacion", "djangom.organizacion.middleware.OrganizacionMiddleware"), faltan)

    @override_settings(DJANGOM=TODAS_LAS_LLAVES, MIDDLEWARE=[])
    def test_middleware_faltante_es_aviso_salvo_estricto(self):
        texto = self.correr()
        self.assertIn("SinNulosMiddleware no está en MIDDLEWARE", texto)
        with self.assertRaises(CommandError):
            self.correr("--estricto")

    @override_settings(DJANGOM=TODAS_LAS_LLAVES, MIDDLEWARE=TODO_EL_MIDDLEWARE)
    def test_completo(self):
        self.assertEqual(requisitos.faltantes(), [])
        self.assertIn("0 llaves faltantes, 0 middleware faltantes", self.correr("--estricto"))

    @override_settings(DJANGOM={**TODAS_LAS_LLAVES, "MCP_RECURSO": "", "ANTHROPIC_API_KEY": None})
    def test_vacio_o_none_cuenta_como_faltante(self):
        faltan = {f.nombre for f in requisitos.faltantes() if f.tipo == "llave"}
        self.assertEqual(faltan, {"MCP_RECURSO", "ANTHROPIC_API_KEY"})

    def test_cada_llave_declarada_la_lee_su_modulo(self):
        """La declaración vive junto al código: una llave que el módulo ya no lee no debe seguir pedida."""
        from pathlib import Path

        for config in requisitos.apps_djangom():
            fuente = "".join(p.read_text() for p in Path(config.path).rglob("*.py"))
            for llave in getattr(config, "djangom_requiere", {}):
                self.assertTrue(f'ajuste("{llave}"' in fuente, (config.name, llave))
