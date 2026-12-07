"""Instantánea del catálogo (núcleo fase 1, 2026-10-31): docs/plataforma.md pide que una prueba falle si el esquema de
una acción cambia sin subir su versión, porque un agente o una lista de permitidos guardó la forma vieja (Dataverse
rompió listas de permitidos al renombrar herramientas).

Regenerar a propósito: `DJANGOM_INSTANTANEA=escribir uv run python runtests.py tests.test_acciones_instantanea`.
"""

import os
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from djangom.acciones import Efecto, Entrada, accion, instantanea, registro

RUTA = Path(__file__).with_name("catalogo_acciones.json")
SIN_DIFERENCIAS = {"sin_subir": [], "bajadas": [], "quitadas": [], "nuevas": []}


class CatalogoContraInstantanea(SimpleTestCase):
    def test_ningun_esquema_cambia_sin_subir_version(self):
        viva = instantanea.tomar()
        if os.environ.get("DJANGOM_INSTANTANEA") == "escribir":
            instantanea.escribir(RUTA, viva)
        cambios = instantanea.diferencias(instantanea.leer(RUTA), viva)
        mensaje = (
            "El catálogo no coincide con tests/catalogo_acciones.json. Si cambiaste un esquema, sube la `version` de "
            "la acción; después regenera con DJANGOM_INSTANTANEA=escribir."
        )
        self.assertEqual(cambios, SIN_DIFERENCIAS, mensaje)


class UnoIn(Entrada):
    id: int
    nota: str = ""


class OtroIn(Entrada):
    """Mismo esquema, otro texto."""

    id: int
    nota: str = ""


class AmpliadoIn(Entrada):
    id: int
    nota: str = ""
    urgente: bool = False


class ConDescripcion(Entrada):
    description: str


class ConTitulo(Entrada):
    title: str


class Huella(SimpleTestCase):
    def _accion(self, nombre, entrada, version=1):
        self.addCleanup(registro.quitar, nombre)
        accion(nombre, permiso="fichas.ver", efecto=Efecto.LEE, entrada=entrada, version=version)(lambda u, d: None)
        return registro.obtener(nombre)

    def test_los_textos_no_cuentan_y_los_campos_si(self):
        uno = instantanea.huella(self._accion("prueba.uno", UnoIn))
        self.assertEqual(uno, instantanea.huella(self._accion("prueba.otro", OtroIn)))
        self.assertNotEqual(uno, instantanea.huella(self._accion("prueba.ampliado", AmpliadoIn)))

    def test_un_campo_llamado_description_si_cuenta(self):
        con_d = instantanea.huella(self._accion("prueba.d", ConDescripcion))
        self.assertNotEqual(con_d, instantanea.huella(self._accion("prueba.t", ConTitulo)))

    def test_las_de_prueba_no_entran(self):
        self._accion("prueba.uno", UnoIn)
        self.assertNotIn("prueba.uno", instantanea.tomar())

    def test_detecta_esquema_cambiado_sin_subir_version(self):
        guardada = {"a.b": {"version": 1, "huella": "x"}, "a.c": {"version": 2, "huella": "y"}}
        viva = {
            "a.b": {"version": 1, "huella": "z"},
            "a.c": {"version": 1, "huella": "y"},
            "a.d": {"version": 1, "huella": "w"},
        }
        self.assertEqual(
            instantanea.diferencias(guardada, viva),
            {"sin_subir": ["a.b v1"], "bajadas": ["a.c: v2 → v1"], "quitadas": [], "nuevas": ["a.d"]},
        )
        subida = {**viva, "a.b": {"version": 2, "huella": "z"}, "a.c": {"version": 2, "huella": "y"}}
        self.assertEqual(instantanea.diferencias(guardada, subida)["sin_subir"], [])

    def test_regenerar_se_niega_a_tapar_un_olvido(self):
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "catalogo.json"
            instantanea.escribir(ruta, {"a.b": {"version": 1, "huella": "x"}})
            with self.assertRaisesMessage(ValueError, "sube la versión de a.b v1"):
                instantanea.escribir(ruta, {"a.b": {"version": 1, "huella": "z"}})
            instantanea.escribir(ruta, {"a.b": {"version": 2, "huella": "z"}})
            self.assertEqual(instantanea.leer(ruta), {"a.b": {"version": 2, "huella": "z"}})
