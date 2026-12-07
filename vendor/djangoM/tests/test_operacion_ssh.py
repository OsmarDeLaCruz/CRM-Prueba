"""Operar un CRM por SSH: la cuenta `agente`, los arreglos en masa y el envoltorio `herramientas/crm`.

Origen: encargo del 2026-11-14 (plática con el usuario, .agents/borradores/operacion-por-ssh.md). Lo que cuidan: el
agente opera solo por la puerta de las acciones y los arreglos, simula por default, no escribe sin constancia de
respaldo, no repite un arreglo con la misma clave, y el envoltorio no deja pasar `shell` ni órdenes libres.
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from djangom import permisos
from djangom.acciones import Efecto, accion, registro
from djangom.acciones.arreglos import Arreglo
from djangom.acciones.models import CuentaDeServicio, Ejecucion, Resultado
from djangom.permisos import registro as registro_permisos
from tests.app_prueba.management.commands.arreglo_prueba import Command as ArregloPrueba
from tests.app_prueba.models import Nota

VISTO = {}


class Correo(ArregloPrueba):
    """Manda un correo por cada nota: sin declarar `externo`, para probar el backend en memoria al simular."""

    def aplicar(self, filas, usuario, **opciones):
        VISTO["backend"] = settings.EMAIL_BACKEND
        for nota in filas:
            mail.send_mail("aviso", nota.texto, "crm@example.com", ["x@example.com"])
        return super().aplicar(filas, usuario, **opciones)


class Externo(ArregloPrueba):
    externo = True

RAIZ = Path(__file__).resolve().parent.parent
CRM = RAIZ / "herramientas" / "crm"


def _cargar_crm():
    cargador = importlib.machinery.SourceFileLoader("crm_envoltorio", str(CRM))
    spec = importlib.util.spec_from_loader("crm_envoltorio", cargador)
    modulo = importlib.util.module_from_spec(spec)
    cargador.exec_module(modulo)
    return modulo


def correr(*argumentos) -> str:
    salida = io.StringIO()
    call_command(*argumentos, stdout=salida)
    return salida.getvalue()


class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("op_prueba", "Operación de prueba")
        permisos.registrar_rol("op_lee", "Lee", {"op_prueba": "ver"})
        permisos.registrar_rol("op_edita", "Edita", {"op_prueba": "editar"})

        @accion("op_prueba.anotar", permiso="op_prueba.editar", efecto=Efecto.ESCRIBE)
        def anotar(usuario, datos):
            """Crea una nota."""
            return {"id": Nota.objects.create(texto="por acción").pk}

        cls.addClassCleanup(registro.quitar, "op_prueba.anotar")
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()


class CuentaAgenteTests(Base):
    def test_crea_sin_contrasena_y_con_rol(self):
        salida = correr("cuenta_agente", "--rol", "op_lee")
        self.assertIn("cuenta agente creada  rol=op_lee  activa=si", salida)
        agente = User.objects.get(username="agente")
        self.assertFalse(agente.has_usable_password())
        self.assertTrue(CuentaDeServicio.objects.filter(usuario=agente).exists())
        self.assertTrue(permisos.puede(agente, "op_prueba.ver"))
        self.assertFalse(permisos.puede(agente, "op_prueba.editar"))

    def test_idempotente_cambia_el_rol_y_quita_privilegios(self):
        correr("cuenta_agente", "--rol", "op_lee")
        agente = User.objects.get(username="agente")
        agente.set_password("se-coló")
        agente.is_superuser = agente.is_staff = True
        agente.save()
        salida = correr("cuenta_agente", "--rol", "op_edita")
        self.assertIn("actualizada  rol=op_edita", salida)
        agente.refresh_from_db()
        self.assertEqual(User.objects.filter(username="agente").count(), 1)
        self.assertFalse(agente.has_usable_password())
        self.assertFalse(agente.is_superuser or agente.is_staff)
        self.assertTrue(permisos.puede(agente, "op_prueba.editar"))
        self.assertEqual(CuentaDeServicio.objects.filter(usuario=agente).count(), 1)

    def test_no_se_queda_con_la_cuenta_de_una_persona(self):
        User.objects.create_user("agente", password="de-una-persona")
        with self.assertRaisesMessage(CommandError, "es la cuenta de una persona"):
            correr("cuenta_agente", "--rol", "op_lee")
        self.assertTrue(User.objects.get(username="agente").check_password("de-una-persona"))

    def test_rol_desconocido(self):
        with self.assertRaisesMessage(CommandError, "No existe el rol 'nadie'"):
            correr("cuenta_agente", "--rol", "nadie")
        self.assertFalse(User.objects.filter(username="agente").exists())

    def test_desactivada_se_queda_desactivada(self):
        correr("cuenta_agente", "--rol", "op_lee", "--nombre", "robot")
        User.objects.filter(username="robot").update(is_active=False)
        self.assertIn("activa=no", correr("cuenta_agente", "--rol", "op_lee", "--nombre", "robot"))
        self.assertFalse(User.objects.get(username="robot").is_active)


class ViaDeLaCuentaTests(Base):
    """`accion ejecutar --usuario <cuenta de servicio>` ya contaba como agente antes de este encargo: la vía "cli" no es
    "web", así que el alcance de ACCIONES_AGENTES aplica a cualquier --usuario, sea persona o cuenta de servicio."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        correr("cuenta_agente", "--rol", "op_edita")

    def test_el_rol_permite_y_el_alcance_de_agentes_niega(self):
        cerrado = {"AUTOMATIZACIONES_FLUJOS_AL_MIGRAR": False, "ACCIONES_AGENTES": {"ver": ["*"], "mover": []}}
        with override_settings(DJANGOM=cerrado), self.assertRaisesMessage(CommandError, "lo que los agentes pueden"):
            correr("accion", "ejecutar", "op_prueba.anotar", "--usuario", "agente")
        fila = Ejecucion.objects.get(accion="op_prueba.anotar")
        self.assertEqual((fila.via, fila.resultado, fila.usuario.username), ("cli", Resultado.NEGADA, "agente"))
        self.assertFalse(Nota.objects.exists())

    def test_con_el_alcance_abierto_pasa_por_cli(self):
        salida = correr("accion", "ejecutar", "op_prueba.anotar", "--usuario", "agente", "--json")
        self.assertEqual(json.loads(salida)["resultado"], "ok")
        self.assertEqual(Ejecucion.objects.get(accion="op_prueba.anotar").via, "cli")


@override_settings(DEBUG=False)
class ArregloTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        correr("cuenta_agente", "--rol", "op_edita")
        for i in range(7):
            Nota.objects.create(texto=f"viejo {i}")
        Nota.objects.create(texto="otra")

    def viejas(self):
        return Nota.objects.filter(texto__startswith="viejo").count()

    def test_simula_por_default(self):
        salida = correr("arreglo_prueba", "--texto", "nuevo")
        self.assertTrue(salida.startswith("simulado arreglo_prueba usuario=agente"))
        self.assertIn("antes: 7\n  #", salida)
        self.assertIn("… y 2 más", salida)
        self.assertIn("cambiadas: 7\ndespues: 0\n", salida)
        self.assertEqual(self.viejas(), 7)
        fila = Ejecucion.objects.get(accion="arreglo.arreglo_prueba")
        self.assertEqual((fila.resultado, fila.via, fila.salida["despues"]), (Resultado.SIMULADA, "cli", 0))
        self.assertEqual(fila.datos["argumentos"], {"prefijo": "viejo", "texto": "nuevo"})

    def test_de_verdad_exige_respaldo_sin_debug(self):
        with self.assertRaisesMessage(CommandError, "exige --respaldo"):
            correr("arreglo_prueba", "--de-verdad")
        self.assertEqual(self.viejas(), 7)
        self.assertFalse(Ejecucion.objects.exists())

    def test_de_verdad_con_respaldo(self):
        salida = correr("arreglo_prueba", "--de-verdad", "--respaldo", "Respaldos/crm/2026-11-15")
        self.assertTrue(salida.startswith("hecho arreglo_prueba"))
        self.assertEqual(self.viejas(), 0)
        fila = Ejecucion.objects.get(accion="arreglo.arreglo_prueba")
        self.assertEqual(fila.resultado, Resultado.OK)
        self.assertEqual(fila.datos["respaldo"], "Respaldos/crm/2026-11-15")
        self.assertEqual((fila.salida["antes"], fila.salida["despues"]), (7, 0))

    @override_settings(DEBUG=True)
    def test_con_debug_no_pide_respaldo(self):
        correr("arreglo_prueba", "--de-verdad")
        self.assertEqual(self.viejas(), 0)

    def test_misma_clave_no_repite(self):
        correr("arreglo_prueba", "--de-verdad", "--respaldo", "r1", "--clave", "k1")
        Nota.objects.create(texto="viejo tardío")
        salida = correr("arreglo_prueba", "--de-verdad", "--respaldo", "r2", "--clave", "k1")
        self.assertTrue(salida.startswith("repetido arreglo.arreglo_prueba"))
        self.assertEqual(self.viejas(), 1)
        self.assertEqual(Ejecucion.objects.filter(resultado=Resultado.OK).count(), 1)
        with self.assertRaisesMessage(CommandError, "ya se usó con otros argumentos"):
            correr("arreglo_prueba", "--de-verdad", "--respaldo", "r2", "--clave", "k1", "--texto", "otro")

    def test_usuario_inexistente_o_desactivado(self):
        with self.assertRaisesMessage(CommandError, "No existe el usuario 'nadie'"):
            correr("arreglo_prueba", "--usuario", "nadie")
        User.objects.filter(username="agente").update(is_active=False)
        with self.assertRaisesMessage(CommandError, "desactivado"):
            correr("arreglo_prueba")

    def test_simular_y_de_verdad_juntos(self):
        with self.assertRaisesMessage(CommandError, "no los dos"):
            correr("arreglo_prueba", "--simular", "--de-verdad", "--respaldo", "r")

    def test_permiso_del_arreglo(self):
        correr("cuenta_agente", "--rol", "op_lee")
        with self.assertRaisesMessage(CommandError, "negada"):
            correr("arreglo_prueba", "--de-verdad", "--respaldo", "r")
        self.assertEqual(self.viejas(), 7)
        self.assertEqual(Ejecucion.objects.get().resultado, Resultado.NEGADA)

    def test_puerta_arreglo(self):
        self.assertIn("arreglo_prueba\n", correr("arreglo", "--lista"))
        salida = correr("arreglo", "arreglo_prueba", "--de-verdad", "--respaldo", "r", "--texto", "con espacio")
        self.assertTrue(salida.startswith("hecho arreglo_prueba"))
        self.assertEqual(Nota.objects.filter(texto="con espacio").count(), 7)
        for ajeno in ("migrate", "shell", "flush", "no_existe"):
            with self.subTest(ajeno), self.assertRaisesMessage(CommandError, "no es un arreglo"):
                correr("arreglo", ajeno)

    def test_sin_abreviaturas(self):
        """Revisión de seguridad (H1): con abreviaturas, `--usu jefe` corría el arreglo como otra cuenta."""
        User.objects.create_user("jefe")
        for abreviada in (["--usu", "jefe"], ["--usuario=x", "--usu=jefe"], ["--de", "--respaldo", "r"],
                          ["--de-verdad", "--resp", "r"], ["--cla", "k"]):  # fmt: skip
            with self.subTest(abreviada), self.assertRaisesMessage(CommandError, "unrecognized arguments"):
                correr("arreglo_prueba", *abreviada)
            with self.subTest(abreviada), self.assertRaisesMessage(CommandError, "unrecognized arguments"):
                correr("arreglo", "arreglo_prueba", *abreviada)
        self.assertEqual(self.viejas(), 7)

    def test_permiso_obligatorio(self):
        """Revisión de seguridad (H2): un arreglo sin `permiso` no comprobaba nada."""
        with self.assertRaisesMessage(ImproperlyConfigured, "declara `permiso`"):
            type("SinPermiso", (Arreglo,), {"__module__": __name__})
        with self.assertRaisesMessage(ImproperlyConfigured, "declara `permiso`"):
            type("Vacio", (Arreglo,), {"__module__": __name__, "permiso": "  "})
        intermedia = type("Intermedia", (Arreglo,), {"__module__": __name__, "abstracto": True})
        with self.assertRaisesMessage(CommandError, "no declara `permiso`"):
            correr(intermedia())
        with self.assertRaisesMessage(CommandError, "no declara `permiso`"):
            correr(Arreglo())

    def test_externo_no_se_simula(self):
        """Revisión de seguridad (H3): la simulación solo revierte la base."""
        with self.assertRaisesMessage(CommandError, "no se puede simular"):
            correr(Externo())
        self.assertFalse(Ejecucion.objects.exists())
        correr(Externo(), "--de-verdad", "--respaldo", "r")
        self.assertEqual(self.viejas(), 0)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend")
    def test_simulacion_no_manda_correo_real(self):
        """Revisión de seguridad (H3): un arreglo que olvida `externo` manda a memoria mientras simula."""
        correr(Correo())
        self.assertEqual(VISTO["backend"], "django.core.mail.backends.locmem.EmailBackend")
        self.assertEqual(self.viejas(), 7)

    def test_clave_larga(self):
        """Revisión de seguridad (H5): una clave de más de 100 caracteres se truncaba y chocaba con otra."""
        with self.assertRaisesMessage(CommandError, "pasa de 100"):
            correr("arreglo_prueba", "--de-verdad", "--respaldo", "r", "--clave", "k" * 101)
        self.assertEqual(self.viejas(), 7)
        correr("arreglo_prueba", "--de-verdad", "--respaldo", "r", "--clave", "k" * 100)
        self.assertEqual(self.viejas(), 0)

    def test_solo_cuentas_de_servicio(self):
        """Revisión de seguridad (H6): un arreglo corría como cualquier cuenta activa."""
        persona = User.objects.create_user("persona")
        permisos.asignar_rol(persona, "op_edita")
        with self.assertRaisesMessage(CommandError, "no es una cuenta de servicio"):
            correr("arreglo_prueba", "--usuario", "persona")
        self.assertFalse(Ejecucion.objects.exists())
        with override_settings(DEBUG=True):
            self.assertIn("simulado arreglo_prueba usuario=persona", correr("arreglo_prueba", "--usuario", "persona"))

    def test_estado(self):
        salida = correr("djangom_estado")
        self.assertRegex(salida, r"^djangom \S+  django \S+\nmigraciones pendientes: \d+\n")


class EnvoltorioTests(SimpleTestCase):
    """Construcción de órdenes y comandos sin ejecutar nada (modos ssh/coolify incluidos)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.crm = _cargar_crm()

    def manage(self, orden, *args):
        return self.crm.argumentos_manage(orden, list(args), "agente")

    def test_ordenes_y_simular_por_default(self):
        self.assertEqual(self.manage("catalogo")[0], ["accion", "catalogo", "--usuario", "agente"])
        args, etiqueta, modo = self.manage("ejecutar", "ventas.enviar", "--datos", '{"id": 7}')
        self.assertEqual(args, ["accion", "ejecutar", "ventas.enviar", "--usuario", "agente", "--datos", '{"id": 7}',
                                "--simular"])  # fmt: skip
        self.assertEqual((etiqueta, modo), ("ejecutar ventas.enviar", "simular"))
        args, _, modo = self.manage("ejecutar", "ventas.enviar", "--datos", "{}", "--de-verdad", "--clave", "k")
        self.assertNotIn("--simular", args)
        self.assertEqual((args[-2:], modo), (["--clave", "k"], "de-verdad"))
        self.assertEqual(self.manage("arreglo", "limpiar", "--x", "1")[0],
                         ["arreglo", "limpiar", "--usuario", "agente", "--simular", "--x", "1"])  # fmt: skip
        args, _, modo = self.manage("arreglo", "limpiar", "--de-verdad", "--respaldo", "r")
        self.assertEqual((args[3:], modo), (["agente", "--de-verdad", "--respaldo", "r"], "de-verdad"))
        self.assertEqual(self.manage("estado")[0], ["djangom_estado"])

    def test_rechazos(self):
        casos = [
            ("shell",), ("dbshell",), ("migrate",), ("flush",), ("loaddata", "x.json"), ("accion", "catalogo"),
            ("arreglo", "shell"), ("arreglo", "migrate"), ("arreglo", "loaddata"), ("arreglo", "accion"),
            ("arreglo", "Mal-Nombre"), ("arreglo", "limpiar", "--usuario", "admin"),
            ("arreglo", "limpiar", "--usuario=admin"), ("arreglo", "limpiar", "--settings", "x"),
            ("ejecutar", "ventas.enviar", "--datos", "{x"), ("ejecutar", "ventas.enviar"),
            ("ejecutar", "ventas.enviar", "--datos", "{}", "--usuario", "admin"),
            ("ejecutar", "ventas.enviar", "--datos", "{}", "--de"), ("ejecutar", "; rm -rf /", "--datos", "{}"),
            ("esquema",), ("esquema", "$(id)"), ("catalogo", "--usuario", "admin"), ("estado", "--algo"),
            # H1: prefijos de las opciones que pone el envoltorio, y abreviaturas de las que se aceptan completas.
            ("arreglo", "limpiar", "--usu", "admin"), ("arreglo", "limpiar", "--u=admin"),
            ("arreglo", "limpiar", "--sim"), ("arreglo", "limpiar", "--set", "x"), ("arreglo", "limpiar", "--py", "x"),
            ("arreglo", "limpiar", "--de"), ("arreglo", "limpiar", "--de-v"), ("arreglo", "limpiar", "--resp", "r"),
            ("arreglo", "limpiar", "--cla", "k"), ("arreglo", "limpiar", "--"), ("arreglo", "limpiar", "--x", "--s"),
            # H5: clave de más de 100 caracteres.
            ("arreglo", "limpiar", "--clave", "k" * 101), ("arreglo", "limpiar", "--clave=" + "k" * 101),
            ("ejecutar", "a.b", "--datos", "{}", "--clave", "k" * 101),
        ]  # fmt: skip
        for caso in casos:
            with self.subTest(caso), self.assertRaises(self.crm.Rechazo):
                self.manage(*caso)

    def test_opciones_completas_pasan(self):
        args = self.manage("arreglo", "limpiar", "--de-verdad", "--respaldo", "r", "--clave", "k" * 100,
                           "--clave=k", "--umbral", "3")[0]  # fmt: skip
        self.assertEqual(args[3:5], ["agente", "--de-verdad"])

    def test_config(self):
        validar = self.crm.validar_config
        self.assertEqual(validar({"modo": "local", "ruta": "/x"})["usuario"], "agente")
        for mala in [
            {"modo": "systemd", "ruta": "/srv/crm"},  # sin host
            {"modo": "systemd", "host": "-oProxyCommand=x", "ruta": "/srv/crm"},
            {"modo": "coolify", "host": "vps"},
            {"modo": "coolify", "host": "vps", "contenedor": "a", "filtro": "name=a"},
            {"modo": "local", "ruta": "/x", "password": "no"},
            {"modo": "docker", "host": "vps"},
            {"modo": "local", "ruta": "/x", "usuario": "-x"},
            # H4: nada que empiece con '-' y patrones conservadores.
            {"modo": "coolify", "host": "vps", "contenedor": "-v/:/x"},
            {"modo": "coolify", "host": "vps", "contenedor": "crm;id"},
            {"modo": "coolify", "host": "vps", "filtro": "--format={{.ID}}"},
            {"modo": "coolify", "host": "vps", "filtro": "name=a b"},
            {"modo": "coolify", "host": "vps", "filtro": "name=abc'123"},
            {"modo": "coolify", "host": "vps", "contenedor": "crm", "workdir": "app"},
            {"modo": "coolify", "host": "vps", "contenedor": "crm", "workdir": "-w/x"},
            {"modo": "coolify", "host": "vps", "contenedor": "crm", "python": "-c import os"},
            {"modo": "systemd", "host": "vps", "ruta": "/srv/c r m"},
            {"modo": "systemd", "host": "vps", "ruta": "srv/crm"},
            {"modo": "systemd", "host": "vps", "ruta": "/srv/$(id)"},
            {"modo": "systemd", "host": "vps", "ruta": "/srv/crm", "entorno": "/srv/crm/entorno;id"},
            {"modo": "systemd", "host": "vp s", "ruta": "/srv/crm"},
            {"modo": "local", "ruta": "/x", "usuario": "agente;id"},
        ]:
            with self.subTest(mala), self.assertRaises(self.crm.Rechazo):
                validar(mala)

    def test_systemd(self):
        cfg = self.crm.validar_config({"modo": "systemd", "host": "servidor", "ruta": "/srv/crm",
                                       "entorno": "/srv/crm/entorno"})  # fmt: skip
        manage, _, _ = self.manage("arreglo", "limpiar", "--nota", "it's \"x\" $(id)")
        argv, cwd = self.crm.comando(cfg, manage)
        self.assertIsNone(cwd)
        self.assertEqual(argv[:5], ["ssh", "-o", "BatchMode=yes", "--", "servidor"])
        self.assertEqual(len(argv), 6)
        self.assertEqual(shlex.split(argv[5]), [
            "cd", "/srv/crm", "&&", "set", "-a", "&&", ".", "/srv/crm/entorno", "&&", "set", "+a", "&&",
            "uv", "run", "python", "manage.py", "arreglo", "limpiar", "--usuario", "agente", "--simular", "--nota",
            "it's \"x\" $(id)",
        ])  # fmt: skip

    def test_coolify_contenedor(self):
        cfg = self.crm.validar_config({"modo": "coolify", "host": "vps", "contenedor": "crm-web", "workdir": "/app"})
        argv, _ = self.crm.comando(cfg, self.manage("ejecutar", "a.b", "--datos", '{"t": "a b"}')[0])
        self.assertEqual(shlex.split(argv[-1]), [
            "docker", "exec", "-w", "/app", "crm-web", "python", "manage.py", "accion", "ejecutar", "a.b",
            "--usuario", "agente", "--datos", '{"t": "a b"}', "--simular",
        ])  # fmt: skip

    def test_coolify_filtro(self):
        cfg = self.crm.validar_config({"modo": "coolify", "host": "vps", "filtro": "name=abc-123"})
        remoto = self.crm.comando(cfg, ["djangom_estado"])[0][-1]
        self.assertTrue(remoto.startswith("c=$(docker ps -q --filter name=abc-123 | head -n 1)"))
        self.assertTrue(remoto.endswith('docker exec "$c" python manage.py djangom_estado'))

    def test_mostrar_no_corre_ni_anota(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "crm.toml"
            config.write_text('modo = "systemd"\nhost = "servidor"\nruta = "/srv/crm"\n')
            salida = subprocess.run([sys.executable, str(CRM), "--config", str(config), "--mostrar", "demo",
                                     "catalogo"], capture_output=True, text=True, env={**os.environ,
                                     "CHAMBA_RAIZ": tmp}, check=False)  # fmt: skip
            self.assertEqual(salida.returncode, 0, salida.stderr)
            self.assertIn("ssh -o BatchMode=yes -- servidor", salida.stdout)
            self.assertFalse((Path(tmp) / "demo").exists())


MANAGE = """import os, sys
sys.path.insert(0, {raiz!r})
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["DJANGO_SETTINGS_MODULE"] = "ajustes_operacion"
import django
django.setup()
from djangom import permisos
permisos.registrar_modulo("op_prueba", "Operación de prueba")
permisos.registrar_rol("op_edita", "Edita", {{"catalogo": "ver", "op_prueba": "editar"}})
from django.core.management import execute_from_command_line
execute_from_command_line(sys.argv)
"""

AJUSTES = """from tests.settings import *  # noqa: F403
DATABASES = {{"default": {{"ENGINE": "django.db.backends.sqlite3", "NAME": {db!r}}}}}
"""


class EnvoltorioLocalTests(SimpleTestCase):
    """El envoltorio de verdad, en modo local, contra un proyecto de pruebas con su propia base SQLite."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        base = Path(cls.tmp.name)
        cls.proyecto = base / "proyecto"
        cls.proyecto.mkdir()
        cls.db = cls.proyecto / "db.sqlite3"
        (cls.proyecto / "manage.py").write_text(MANAGE.format(raiz=str(RAIZ)))
        (cls.proyecto / "ajustes_operacion.py").write_text(AJUSTES.format(db=str(cls.db)))
        cls.config = base / "prueba" / "despliegue" / "crm.toml"
        cls.config.parent.mkdir(parents=True)
        cls.config.write_text(f'modo = "local"\nruta = "{cls.proyecto}"\npython = "{sys.executable}"\n')
        cls.entorno = {k: v for k, v in os.environ.items() if k not in {"DJANGOM_PG", "DJANGO_SETTINGS_MODULE"}}
        cls.entorno["CHAMBA_RAIZ"] = str(base)
        for paso in (["migrate", "--run-syncdb", "-v0"], ["cuenta_agente", "--rol", "op_edita"]):
            hecho = subprocess.run([sys.executable, "manage.py", *paso], cwd=cls.proyecto, env=cls.entorno,
                                   capture_output=True, text=True, check=False)  # fmt: skip
            assert hecho.returncode == 0, hecho.stderr
        with sqlite3.connect(cls.db) as con:
            con.executemany("INSERT INTO app_prueba_nota (texto, telefono) VALUES (?, '')",
                            [("viejo 1",), ("viejo 2",), ("otra",)])  # fmt: skip

    def crm(self, *argumentos):
        return subprocess.run([sys.executable, str(CRM), "prueba", *argumentos], env=self.entorno,
                              capture_output=True, text=True, check=False)  # fmt: skip

    def textos(self):
        with sqlite3.connect(self.db) as con:
            return sorted(t for (t,) in con.execute("SELECT texto FROM app_prueba_nota"))

    def bitacora(self):
        return (Path(self.tmp.name) / "prueba" / ".agents" / "operaciones.log").read_text().splitlines()

    def test_recorrido(self):
        """Un solo recorrido en orden: lecturas, rechazos, simular por default y escribir con --de-verdad."""
        hecho = self.crm("estado")
        self.assertEqual(hecho.returncode, 0, hecho.stderr)
        self.assertIn("migraciones pendientes: 0", hecho.stdout)
        hecho = self.crm("catalogo")
        self.assertEqual(hecho.returncode, 0, hecho.stderr)
        self.assertRegex(hecho.stdout, r"\d+ acciones\.")

        for orden in (["shell"], ["dbshell"], ["migrate"], ["flush"], ["loaddata", "x"], ["arreglo", "shell"]):
            with self.subTest(orden):
                hecho = self.crm(*orden)
                self.assertEqual(hecho.returncode, 2)
                self.assertIn("crm:", hecho.stderr)
        hecho = self.crm("arreglo", "check")  # existe y no es arreglo: lo rechaza el servidor
        self.assertEqual(hecho.returncode, 1)
        self.assertIn("no es un arreglo", hecho.stderr)

        texto = "nuevo 'con' \"comillas\" y $(espacios)"
        hecho = self.crm("arreglo", "arreglo_prueba", "--texto", texto)
        self.assertEqual(hecho.returncode, 0, hecho.stderr)
        self.assertTrue(hecho.stdout.startswith("simulado arreglo_prueba usuario=agente"))
        self.assertIn("antes: 2", hecho.stdout)
        self.assertEqual(self.textos(), ["otra", "viejo 1", "viejo 2"])

        hecho = self.crm("arreglo", "arreglo_prueba", "--texto", texto, "--de-verdad")
        self.assertEqual(hecho.returncode, 1)
        self.assertIn("exige --respaldo", hecho.stderr)

        hecho = self.crm("arreglo", "arreglo_prueba", "--texto", texto, "--de-verdad", "--respaldo", "r 1")
        self.assertEqual(hecho.returncode, 0, hecho.stderr)
        self.assertEqual(self.textos(), sorted(["otra", texto, texto]))

        hecho = self.crm("ejecutar", "permisos.roles", "--datos", "{}")
        self.assertIn(hecho.returncode, (0, 1), hecho.stderr)
        lineas = self.bitacora()
        self.assertTrue(any("\testado\tlectura\tsalida=0" in x for x in lineas))
        self.assertTrue(any("\tarreglo arreglo_prueba\tsimular\tsalida=0" in x for x in lineas))
        self.assertTrue(any("\tarreglo arreglo_prueba\tde-verdad\tsalida=1" in x for x in lineas))
        self.assertTrue(any("\tarreglo arreglo_prueba\tde-verdad\tsalida=0" in x for x in lineas))
        self.assertTrue(lineas[-1].split("\t")[1:3] == ["ejecutar permisos.roles", "simular"])
        self.assertFalse(any("shell" in x for x in lineas))  # lo rechazado no llegó a correr
