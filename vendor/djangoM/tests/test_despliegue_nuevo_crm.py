"""djangom_nuevo_crm: esqueleto de un CRM que ya usa djangom, con periodo, permisos, folios, hoja y despliegue.

T3-14, comedores 9429ce1 y chicos.md patrón 6: CRM que reimplementaban lo que djangom ya traía y repetían sus bugs
(fecha extrema, perfil sin cliente, folio no atómico).

La prueba de punta a punta corre `manage.py check` y `djangom_check` en el proyecto generado, en un subproceso con el
Python del venv y src en PYTHONPATH; DJANGOM_SALTAR_LENTAS=1 la salta.
"""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

SRC = Path(__file__).resolve().parent.parent / "src"


class NuevoCrmTests(SimpleTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.destino = Path(self._tmp.name) / "Cliente Nuevo"

    def generar(self, *extra, destino=None):
        salida = io.StringIO()
        call_command("djangom_nuevo_crm", str(destino or self.destino), "v0.9.0", *extra, stdout=salida)
        return salida.getvalue()

    def test_esqueleto_con_lo_de_chamba(self):
        self.generar()
        for ruta in ("manage.py", "pyproject.toml", "AGENTS.md", ".gitignore", "crm/settings.py", "crm/urls.py",
                     "crm/wsgi.py", "crm/asgi.py", "crm/__init__.py", ".agents/memories"):  # fmt: skip
            self.assertTrue((self.destino / ruta).exists(), ruta)
        self.assertTrue((self.destino / "CLAUDE.md").is_symlink())
        self.assertEqual(os.readlink(self.destino / "CLAUDE.md"), "AGENTS.md")
        self.assertIn("Hereda `~/Chamba/AGENTS.md`", (self.destino / "AGENTS.md").read_text())
        self.assertIn(".agents/", (self.destino / ".gitignore").read_text())
        pyproject = (self.destino / "pyproject.toml").read_text()
        self.assertIn('"djangom @ git+https://github.com/v01c/djangoM@v0.9.0"', pyproject)
        self.assertIn('name = "cliente-nuevo"', pyproject)
        urls = (self.destino / "crm/urls.py").read_text()
        self.assertIn('path("cuenta/", include("djangom.web.urls_cuenta"))', urls)
        self.assertIn("servir_media(REGLAS_MEDIA)", urls)
        settings = (self.destino / "crm/settings.py").read_text()
        for app in ("djangom.periodo", "djangom.permisos", "djangom.folios", "djangom.hoja", "djangom.despliegue"):
            self.assertIn(f'"{app}"', settings)
        self.assertNotIn("$", settings)
        self.assertIn("'ACCIONES_AGENTES': {},", settings)

    def test_app_extra_trae_sus_llaves_y_middleware(self):
        self.generar("--app", "djangom.adjuntos", "--app", "djangom.organizacion", "--app", "djangom.web")
        settings = (self.destino / "crm/settings.py").read_text()
        self.assertIn("'ADJUNTOS_MODELOS': None,  # PROYECTO:", settings)
        self.assertIn('"djangom.organizacion.middleware.OrganizacionMiddleware",', settings)
        self.assertEqual(settings.count('"djangom.web",'), 1)

    def test_se_niega_con_destino_no_vacio(self):
        self.destino.mkdir()
        (self.destino / "algo.txt").write_text("del cliente")
        with self.assertRaisesMessage(CommandError, "no está vacío"):
            self.generar()
        self.assertEqual([p.name for p in self.destino.iterdir()], ["algo.txt"])

    def test_destino_vacio_si(self):
        self.destino.mkdir()
        self.generar()
        self.assertTrue((self.destino / "manage.py").exists())

    def test_version_y_paquete_invalidos(self):
        with self.assertRaisesMessage(CommandError, "v0.9.0"):
            call_command("djangom_nuevo_crm", str(self.destino), "main", stdout=io.StringIO())
        for paquete in ("class", "Mi-Crm", "django"):
            with self.subTest(paquete=paquete), self.assertRaises(CommandError):
                self.generar("--paquete", paquete)
        self.assertFalse(self.destino.exists())

    @unittest.skipIf(os.environ.get("DJANGOM_SALTAR_LENTAS") == "1", "DJANGOM_SALTAR_LENTAS=1")
    def test_el_proyecto_generado_pasa_check_y_djangom_check(self):
        self.generar("--paquete", "gestion")
        entorno = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
        entorno.update(PYTHONPATH=str(SRC), DEBUG="1")
        for comando in (["check", "--fail-level", "WARNING"], ["djangom_check", "--estricto"]):
            resultado = subprocess.run([sys.executable, "manage.py", *comando], cwd=self.destino, env=entorno,
                                       capture_output=True, text=True, timeout=120)  # fmt: skip
            self.assertEqual(resultado.returncode, 0, resultado.stdout + resultado.stderr)
