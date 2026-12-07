"""Despliegue a un VPS propio: desplegar.sh de plantilla y units de systemd desde DJANGOM["TAREAS_PERIODICAS"].

T2-06: cuatro copias de desplegar.sh (fina, coebsa, hatch-crm, comedores) con arreglos que solo tenía fina
(a5c72be smoke de CSS, 55192c9 reintentos, a2982d3 calendario con zona horaria, 4fe18c8 carpetas de uv del usuario).
"""

import configparser
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from djangom.despliegue.management.commands import djangom_desplegar_plantillas

EJEMPLO = [
    {"nombre": "respaldo", "comando": "respaldar_base", "cuando": "*-*-* 03:00:00 America/Mexico_City"},
    {"nombre": "respaldo-semanal", "comando": "respaldar_base --base default", "cuando": "Sun *-*-* 04:30:00"},
    {"nombre": "cada-cuarto", "comando": "check", "cuando": "*:0/15"},
]


def leer_unit(texto: str) -> configparser.ConfigParser:
    unit = configparser.ConfigParser(interpolation=None, strict=True)
    unit.optionxform = str
    unit.read_string(texto)
    return unit


class PlantillaVpsTests(SimpleTestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.carpeta)

    def test_vps_copia_desplegar_ejecutable_y_con_sintaxis_valida(self):
        call_command("djangom_desplegar_plantillas", str(self.carpeta), "--vps", stdout=io.StringIO())
        script = self.carpeta / "herramientas" / "desplegar.sh"
        self.assertTrue(os.access(script, os.X_OK))
        resultado = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_sin_vps_no_copia_desplegar(self):
        call_command("djangom_desplegar_plantillas", str(self.carpeta), stdout=io.StringIO())
        self.assertFalse((self.carpeta / "herramientas").exists())

    def test_plantilla_sin_datos_de_cliente_ni_secretos(self):
        texto = (djangom_desplegar_plantillas.PLANTILLAS / "desplegar.sh").read_text().lower()
        for dato in ("sslip", "93-127", "hatch-vps", r"\bfina\b", "coebsa", "sisc", "password=postgres"):
            self.assertIsNone(re.search(dato, texto), dato)
        self.assertIn("umask 027", texto)  # el entorno, legible solo para root y el grupo de la app
        self.assertIn("umask 077", texto)  # la clave de Postgres, solo root

    def test_plantilla_trae_los_arreglos_de_fina(self):
        texto = (djangom_desplegar_plantillas.PLANTILLAS / "desplegar.sh").read_text()
        self.assertIn("#[0-9a-f]\\{40\\}", texto)  # rueda desde el sha de uv.lock, no desde la etiqueta
        self.assertIn("--retry-all-errors", texto)  # 55192c9
        self.assertIn('/static/[^"]*\\.css', texto)  # a5c72be: el CSS responde, no solo la página
        self.assertIn("UV_CACHE_DIR=$R/.cache-uv", texto)  # 4fe18c8
        self.assertIn("--systemd $UNITS", texto)  # a2982d3: el calendario no pasa por el shell
        self.assertIn("127.0.0.1:$PUERTO_DB:5432", texto)

    def test_sin_bloque_proyecto_se_detiene_antes_de_tocar_nada(self):
        script = djangom_desplegar_plantillas.PLANTILLAS / "desplegar.sh"
        entorno = {"PATH": os.environ["PATH"]}
        resultado = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=entorno, cwd=self.carpeta)
        self.assertEqual(resultado.returncode, 1)
        self.assertIn("falta PROYECTO", resultado.stderr)


def bloque(nombre: str) -> str:
    """El trozo de desplegar.sh entre «# >>> nombre» y «# <<< nombre», para correrlo sin VPS."""
    texto = (djangom_desplegar_plantillas.PLANTILLAS / "desplegar.sh").read_text()
    encontrado = re.search(rf"^# >>> {nombre}\b.*?$(.*?)^# <<< {nombre}$", texto, re.S | re.M)
    assert encontrado, nombre
    return encontrado.group(1)


class BloquesRemotosTests(SimpleTestCase):
    """Bloques del lado del VPS corridos en local, con systemctl, install, dpkg y apt-get de mentira que anotan."""

    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.carpeta)
        self.bin = self.carpeta / "bin"
        self.bin.mkdir()
        self.log = self.carpeta / "log"
        for programa, cuerpo in {
            "systemctl": "",
            "dpkg": "exit 1",
            "apt-get": "",
            "install": 'eval "dest=\\${$#}"; cp "${@: -2:1}" "$dest"',
        }.items():
            ruta = self.bin / programa
            ruta.write_text(f'#!/usr/bin/env bash\necho "{programa} $*" >> "$LOG"\n{cuerpo}\n')
            ruta.chmod(0o755)

    def correr(self, nombre: str, **entorno) -> list[str]:
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "LOG": str(self.log), **entorno}
        resultado = subprocess.run(["bash", "-c", "set -euo pipefail\n" + bloque(nombre)], capture_output=True,
                                   text=True, env=env)  # fmt: skip
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        return self.log.read_text().splitlines() if self.log.exists() else []

    def sistema_minimo(self) -> str:
        """Una carpeta con solo bash y awk del sistema: sin age ni pg_dump, sea cual sea la máquina."""
        carpeta = self.bin.parent / "sistema"
        carpeta.mkdir(exist_ok=True)
        for programa in ("bash", "awk"):
            destino = carpeta / programa
            if not destino.exists():
                destino.symlink_to(shutil.which(programa))
        return str(carpeta)

    def falso(self, programa: str, cuerpo: str):
        ruta = self.bin / programa
        ruta.write_text(f'#!/usr/bin/env bash\necho "{programa} $*" >> "$LOG"\n{cuerpo}\n')
        ruta.chmod(0o755)

    def test_instala_age_y_el_cliente_de_postgres_del_compose(self):
        """Seguimiento de respaldos (2026-11-26): respaldar_base corre en el venv del VPS y el servidor podía no tener
        age ni un pg_dump de la versión del Postgres del compose."""
        pgdg = self.bin / "pgdg.sh"
        self.falso("apt-cache", "exit 1")
        self.falso("pgdg.sh", "")
        # PATH hermético: un runner de CI trae age y pg_dump 17 en /usr/bin, y el bloque no instalaría nada.
        sistema = {"PATH": f"{self.bin}:{self.sistema_minimo()}", "PGDG": str(pgdg)}
        self.assertEqual(
            self.correr("clientes-respaldo", **sistema),
            [
                "apt-get update -qq",
                "apt-get install -y -qq age postgresql-common",
                "apt-cache show postgresql-client-17",
                "pgdg.sh -y",
                "apt-get install -y -qq postgresql-client-17",
            ],
        )

    def test_con_age_y_pg_dump_17_no_instala_nada(self):
        self.falso("age", "")
        self.falso("pg_dump", 'echo "pg_dump (PostgreSQL) 17.2 (Debian 17.2-1.pgdg120+1)"')
        llamadas = self.correr("clientes-respaldo", PATH=f"{self.bin}:/usr/bin:/bin", PGDG="/no/existe")
        self.assertEqual([c for c in llamadas if not c.startswith("pg_dump ")], [])

    def test_con_pg_dump_viejo_instala_el_17(self):
        self.falso("age", "")
        self.falso("pg_dump", 'echo "pg_dump (PostgreSQL) 16.4"')
        self.falso("apt-cache", "")  # la distribución ya trae el 17: sin PGDG
        llamadas = self.correr("clientes-respaldo", PATH=f"{self.bin}:/usr/bin:/bin", PGDG="/no/existe")
        self.assertEqual(llamadas[-1], "apt-get install -y -qq postgresql-client-17")
        self.assertIn("apt-cache show postgresql-client-17", llamadas)

    def migrar(self, falla_respaldo: int = 0, **entorno):
        """El bloque migrar con un como_app falso que anota y falla en el respaldo si se pide."""
        como_app = (
            'como_app() { echo "como_app $*" >> "$LOG"; case "$*" in *--antes-de-migrar*) return "$FALLA" ;; esac; }\n'
        )
        env = {"PATH": os.environ["PATH"], "LOG": str(self.log), "R": "/srv/miapp", "FALLA": str(falla_respaldo),
               "RESPALDO_ANTES_DE_MIGRAR": "", **entorno}  # fmt: skip
        resultado = subprocess.run(["bash", "-c", "set -euo pipefail\n" + como_app + bloque("migrar")],
                                   capture_output=True, text=True, env=env)  # fmt: skip
        return resultado.returncode, self.log.read_text().splitlines() if self.log.exists() else []

    def test_respalda_antes_de_migrar(self):
        """Seguimiento de respaldos (2026-11-26): desplegar.sh migraba sin respaldo previo, a diferencia del entrypoint."""
        codigo, llamadas = self.migrar()
        self.assertEqual(codigo, 0)
        self.assertEqual(
            llamadas,
            [
                "como_app /srv/miapp/venv/bin/python manage.py respaldar_base --antes-de-migrar",
                "como_app /srv/miapp/venv/bin/python manage.py migrate --noinput",
            ],
        )

    def test_si_el_respaldo_falla_no_migra(self):
        codigo, llamadas = self.migrar(falla_respaldo=1)
        self.assertNotEqual(codigo, 0)
        self.assertEqual(llamadas, ["como_app /srv/miapp/venv/bin/python manage.py respaldar_base --antes-de-migrar"])

    def test_la_salida_explicita_viaja_al_comando(self):
        _, llamadas = self.migrar(RESPALDO_ANTES_DE_MIGRAR="0")
        self.assertEqual(
            llamadas[0],
            "como_app RESPALDO_ANTES_DE_MIGRAR=0 /srv/miapp/venv/bin/python manage.py respaldar_base --antes-de-migrar",
        )

    def test_apt_update_antes_de_install(self):
        """Consejo 2026-11-08: `apt-get install` sin `apt-get update` fallaba en un VPS recién creado."""
        llamadas = self.correr("paquetes-apt", PAQUETES_APT="libpango-1.0-0 libpangoft2-1.0-0")
        self.assertEqual(
            llamadas[1:],
            ["apt-get update -qq", "apt-get install -y -qq libpango-1.0-0 libpangoft2-1.0-0"],
        )
        self.assertEqual(self.correr("paquetes-apt", PAQUETES_APT=""), llamadas)  # sin paquetes, nada

    def test_units_solo_borra_los_de_su_manifiesto(self):
        """Consejo 2026-11-08: el comodín "$P"-*.timer apagaba y borraba los timers de otro CRM del mismo VPS cuyo
        nombre empezara igual (proyecto «crm» y «crm-demo»). Solo se quita lo del manifiesto anterior del proyecto."""
        sd, raiz, units = self.carpeta / "systemd", self.carpeta / "srv", self.carpeta / "units"
        for carpeta in (sd, raiz, units):
            carpeta.mkdir()
        for nombre in ("crm-demo-respaldo", "crm-respaldo", "crm-viejo"):
            for ext in ("timer", "service"):
                (sd / f"{nombre}.{ext}").write_text("viejo")
        (raiz / "units-periodicos").write_text(
            "crm-respaldo.service\ncrm-respaldo.timer\ncrm-viejo.service\ncrm-viejo.timer\n../x.timer\n"
        )
        for ext in ("timer", "service"):
            (units / f"crm-respaldo.{ext}").write_text("nuevo")
        llamadas = self.correr("units-periodicos", P="crm", R=str(raiz), UNITS=str(units), SD=str(sd))
        self.assertEqual(
            sorted(p.name for p in sd.iterdir()),
            ["crm-demo-respaldo.service", "crm-demo-respaldo.timer", "crm-respaldo.service", "crm-respaldo.timer"],
        )
        self.assertEqual((sd / "crm-respaldo.timer").read_text(), "nuevo")
        self.assertEqual(
            [c for c in llamadas if c.startswith("systemctl")], ["systemctl disable --quiet --now crm-viejo.timer"]
        )
        self.assertEqual(
            (raiz / "units-periodicos").read_text().split(), ["crm-respaldo.service", "crm-respaldo.timer"]
        )
        for archivo in units.iterdir():
            archivo.unlink()
        self.correr("units-periodicos", P="crm", R=str(raiz), UNITS=str(units), SD=str(sd))  # sin tareas
        self.assertEqual(sorted(p.name for p in sd.iterdir()), ["crm-demo-respaldo.service", "crm-demo-respaldo.timer"])
        self.assertEqual((raiz / "units-periodicos").read_text(), "")

    def test_sin_manifiesto_no_borra_nada(self):
        sd, raiz, units = self.carpeta / "systemd", self.carpeta / "srv", self.carpeta / "units"
        for carpeta in (sd, raiz, units):
            carpeta.mkdir()
        (sd / "crm-demo-respaldo.timer").write_text("ajeno")
        (units / "crm-respaldo.timer").write_text("nuevo")
        llamadas = self.correr("units-periodicos", P="crm", R=str(raiz), UNITS=str(units), SD=str(sd))
        self.assertEqual(sorted(p.name for p in sd.iterdir()), ["crm-demo-respaldo.timer", "crm-respaldo.timer"])
        self.assertFalse([c for c in llamadas if c.startswith("systemctl")])
        self.assertEqual((raiz / "units-periodicos").read_text(), "crm-respaldo.timer\n")

    def test_redis_con_clave_generada_una_vez(self):
        """Auditoría de seguridad run-1, 2026-11-15 (despliegue/vps-redis-sin-autenticacion-cache-pickle-sesiones):
        Redis arranca con --requirepass; la clave se genera una vez, solo para root, y no se regenera."""
        raiz = self.carpeta / "srv"
        raiz.mkdir()
        self.correr("redis-clave", R=str(raiz), PUERTO_REDIS="6380")
        archivo = raiz / "entorno-redis"
        self.assertEqual(archivo.stat().st_mode & 0o777, 0o600)
        clave = archivo.read_text()
        self.assertRegex(clave, r"^REDISCLI_AUTH=[A-Za-z0-9]{24,}\n$")
        self.correr("redis-clave", R=str(raiz), PUERTO_REDIS="6380")
        self.assertEqual(archivo.read_text(), clave)
        otra = self.carpeta / "sin-redis"
        otra.mkdir()
        self.correr("redis-clave", R=str(otra), PUERTO_REDIS="")
        self.assertFalse((otra / "entorno-redis").exists())
        texto = (djangom_desplegar_plantillas.PLANTILLAS / "desplegar.sh").read_text()
        self.assertIn("env_file: entorno-redis", texto)

    def test_redis_clave_fuera_del_argv(self):
        """Consejo sobre 0.13.0 (despliegue/vps-redis-sin-autenticacion-cache-pickle-sesiones): con --requirepass la
        clave quedaba en /proc/<pid>/cmdline de redis-server, legible por cualquier usuario del VPS hasta que Redis
        reescribe su título. Ahora llega por stdin (`redis-server -`) y ningún argv la lleva."""
        texto = (djangom_desplegar_plantillas.PLANTILLAS / "desplegar.sh").read_text()
        linea = next(x for x in texto.splitlines() if x.strip().startswith("command:") and "redis-server" in x)
        # compose.yml sale de un heredoc sin comillas (\$ -> $) y compose convierte $$ en $.
        argv = json.loads(linea.split("command:", 1)[1].replace("\\$", "$").replace("$$", "$"))
        falso = self.bin / "redis-server"
        falso.write_text('#!/bin/sh\nprintf "argv %s\\n" "$*" >> "$LOG"\ncat >> "$LOG"\n')
        falso.chmod(0o755)
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "LOG": str(self.log), "REDISCLI_AUTH": "s3cr3tClave"}
        resultado = subprocess.run(argv, capture_output=True, text=True, env=env)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        log = self.log.read_text()
        argv_redis = next(x for x in log.splitlines() if x.startswith("argv "))
        self.assertNotIn("s3cr3tClave", argv_redis)
        self.assertNotIn("s3cr3tClave", " ".join(argv))
        self.assertIn("requirepass s3cr3tClave", log)
        self.assertEqual(argv_redis.split()[1], "-")

    def test_redis_entorno_agrega_url_y_clave_sin_tocar_lo_demas(self):
        """Auditoría de seguridad run-1, 2026-11-15 (despliegue/vps-redis-sin-autenticacion-cache-pickle-sesiones):
        un entorno de un despliegue anterior (REDIS_URL sin clave) recibe REDIS_PASSWORD una sola vez."""
        raiz = self.carpeta / "srv"
        raiz.mkdir()
        (raiz / "entorno-redis").write_text("REDISCLI_AUTH=abc123\n")
        entorno = raiz / "entorno"
        entorno.write_text("SECRET_KEY=x\nREDIS_URL=redis://127.0.0.1:6380/0\n")
        for _ in range(2):
            self.correr("redis-entorno", R=str(raiz), ENTORNO=str(entorno), PUERTO_REDIS="6380")
        self.assertEqual(
            entorno.read_text(), "SECRET_KEY=x\nREDIS_URL=redis://127.0.0.1:6380/0\nREDIS_PASSWORD=abc123\n"
        )
        nuevo = raiz / "nuevo"
        nuevo.write_text("SECRET_KEY=y\n")
        self.correr("redis-entorno", R=str(raiz), ENTORNO=str(nuevo), PUERTO_REDIS="6380")
        self.assertEqual(nuevo.read_text(), "SECRET_KEY=y\nREDIS_URL=redis://127.0.0.1:6380/0\nREDIS_PASSWORD=abc123\n")


@override_settings(DJANGOM={"TAREAS_PERIODICAS": EJEMPLO})
class UnitsSystemdTests(SimpleTestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.carpeta)

    def generar(self, *extra):
        call_command("djangom_desplegar_plantillas", "--systemd", str(self.carpeta), "--proyecto", "miapp", *extra,
                     stdout=io.StringIO())  # fmt: skip
        return {p.name: p.read_text() for p in self.carpeta.iterdir()}

    def test_un_service_y_un_timer_validos_por_tarea(self):
        archivos = self.generar()
        self.assertEqual(
            sorted(archivos),
            sorted(f"miapp-{t['nombre']}.{ext}" for t in EJEMPLO for ext in ("service", "timer")),
        )
        servicio = leer_unit(archivos["miapp-respaldo-semanal.service"])
        self.assertEqual(servicio["Service"]["Type"], "oneshot")
        self.assertEqual(servicio["Service"]["User"], "miapp")
        self.assertEqual(
            servicio["Service"]["ExecStart"],
            "/srv/miapp/venv/bin/python manage.py respaldar_base --base default",
        )
        self.assertEqual(servicio["Service"]["EnvironmentFile"], "/srv/miapp/entorno")
        self.assertEqual(servicio["Service"]["ProtectSystem"], "strict")
        for tarea in EJEMPLO:
            timer = leer_unit(archivos[f"miapp-{tarea['nombre']}.timer"])
            # Zona horaria y comodines intactos: en fina el for del shell los partía y expandía (a2982d3).
            self.assertEqual(timer["Timer"]["OnCalendar"], tarea["cuando"])
            self.assertEqual(timer["Timer"]["Persistent"], "true")
            self.assertEqual(timer["Install"]["WantedBy"], "timers.target")

    def test_raiz_propia(self):
        archivos = self.generar("--raiz", "/opt/miapp/")
        self.assertIn("WorkingDirectory=/opt/miapp/app\n", archivos["miapp-respaldo.service"])

    @override_settings(DJANGOM={})
    def test_sin_tareas_no_escribe_nada(self):
        self.assertEqual(self.generar(), {})

    def test_systemd_sin_proyecto(self):
        with self.assertRaisesMessage(CommandError, "--proyecto"):
            call_command("djangom_desplegar_plantillas", "--systemd", str(self.carpeta), stdout=io.StringIO())

    def test_tareas_invalidas(self):
        casos = {
            "no es un comando": [{"nombre": "x", "comando": "no_existe_este", "cuando": "daily"}],
            "caracteres que systemd": [{"nombre": "x", "comando": "check --tag=$HOME", "cuando": "daily"}],
            "inválido o repetido": [{"nombre": "x", "comando": "check", "cuando": "daily"}] * 2,
            "calendario inválido": [{"nombre": "x", "comando": "check", "cuando": "daily\nExecStart=/bin/sh"}],
            "le falta": [{"nombre": "x", "comando": "check"}],
        }
        for mensaje, lista in casos.items():
            with self.subTest(mensaje), override_settings(DJANGOM={"TAREAS_PERIODICAS": lista}):
                with self.assertRaisesMessage(CommandError, mensaje):
                    self.generar()
        with self.assertRaisesMessage(CommandError, "Proyecto"):
            call_command("djangom_desplegar_plantillas", "--systemd", str(self.carpeta), "--proyecto", "Mi App",
                         stdout=io.StringIO())  # fmt: skip

    def test_calendarios_aceptados_por_systemd(self):
        """Donde hay systemd (el VPS, CI en Linux), el calendario del ejemplo lo acepta systemd-analyze."""
        if not shutil.which("systemd-analyze"):
            self.skipTest("sin systemd-analyze")
        for tarea in EJEMPLO:
            resultado = subprocess.run(["systemd-analyze", "calendar", tarea["cuando"]], capture_output=True, text=True)
            self.assertEqual(resultado.returncode, 0, resultado.stderr)
