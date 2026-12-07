"""respaldar.sh, el respaldo nocturno que corre en la VPS de cada cliente (herramientas/respaldo-vps).

Origen: docs/respaldos.md, «Capa 1: script en la VPS de cada cliente». Corre el script de verdad contra un Postgres
local con una base propia, age y rclone reales (remoto = un directorio) y un servidor HTTP que hace de Healthchecks y
anota el orden de los pings. Sin docker (RESPALDO_SIN_DOCKER); la ruta de docker se prueba con un `docker` falso que
solo anota sus argumentos. Si falta un binario o Postgres, las pruebas se saltan con el motivo.
"""

import getpass
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from django.test import SimpleTestCase

HERRAMIENTA = Path(__file__).resolve().parent.parent / "herramientas" / "respaldo-vps"
SCRIPT = HERRAMIENTA / "respaldar.sh"
RESTAURAR = HERRAMIENTA / "restaurar.sh"
INSTALAR = HERRAMIENTA / "instalar.sh"
PATH = os.pathsep.join(["/opt/homebrew/bin", "/usr/local/bin", os.environ.get("PATH", "")])
BINARIOS = ("psql", "pg_dump", "pg_restore", "createdb", "dropdb", "age", "age-keygen", "rclone", "curl", "tar")
SECRETO_HC = "uuid-secreto-de-healthchecks"


def _pg():
    """Host, puerto y usuario del Postgres de pruebas: los de DJANGOM_PG si existe, y si no el local."""
    url = urlparse(os.environ.get("DJANGOM_PG", ""))
    return {
        "host": url.hostname or "127.0.0.1",
        "port": str(url.port or 5432),
        "user": url.username or getpass.getuser(),
        "password": url.password or "",
    }


class Healthchecks:
    """Servidor HTTP que anota cada ping con lo que había en el remoto en ese instante."""

    def __init__(self, remoto: Path, retraso_start: float = 0):
        self.pings = []
        self.remoto = remoto
        servidor = self

        class Manejador(BaseHTTPRequestHandler):
            def _atender(self):
                largo = int(self.headers.get("Content-Length") or 0)
                cuerpo = self.rfile.read(largo).decode() if largo else ""
                if self.path.endswith("/start") and retraso_start:
                    time.sleep(retraso_start)
                existentes = sorted(p.name for p in servidor.remoto.glob("*")) if servidor.remoto.is_dir() else []
                servidor.pings.append({"ruta": self.path, "cuerpo": cuerpo, "remoto": existentes})
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"OK")

            do_GET = do_POST = _atender

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/{SECRETO_HC}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def rutas(self):
        return [p["ruta"].removeprefix(f"/{SECRETO_HC}") or "/" for p in self.pings]

    def cerrar(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class BaseRespaldoVps(SimpleTestCase):
    """Arranque y utilidades comunes; las pruebas de archivos viven en test_respaldo_vps_archivos.py."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        faltan = [b for b in BINARIOS if not shutil.which(b, path=PATH)]
        if faltan:
            raise unittest.SkipTest(f"faltan binarios: {', '.join(faltan)}")
        if not SCRIPT.is_file():
            raise unittest.SkipTest("no existe respaldar.sh")
        cls.pg = _pg()
        listo = subprocess.run(
            ["pg_isready", "-h", cls.pg["host"], "-p", cls.pg["port"]], env={"PATH": PATH}, capture_output=True
        )
        if listo.returncode != 0:
            raise unittest.SkipTest("no hay Postgres local en " + cls.pg["host"])

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="respaldo-vps-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.remoto = self.dir / "remoto"
        self.estado = self.dir / "estado"
        self.hc = Healthchecks(self.remoto)
        self.addCleanup(lambda: self.hc.cerrar())
        self.llave_privada, self.llave_publica = self._llave("principal")
        self.base = self._crear_base()
        self.conf = self._config()

    # --- utilidades -------------------------------------------------------------------------------------------------

    def _env(self, **extra):
        env = dict(os.environ, PATH=PATH, RESPALDO_SIN_DOCKER="1", RCLONE_CONFIG=str(self.dir / "rclone.conf"))
        env.update(extra)
        return env

    def _pgenv(self):
        """Entorno de los clientes de Postgres locales; en CI el servicio pide la contraseña de DJANGOM_PG."""
        return {"PATH": PATH, **({"PGPASSWORD": self.pg["password"]} if self.pg["password"] else {})}

    def _pg_cmd(self, cmd, *args, base="postgres", **kw):
        p = self.pg
        return subprocess.run(
            [cmd, "-h", p["host"], "-p", p["port"], "-U", p["user"], *args, *([base] if cmd == "psql" else [])],
            env=self._pgenv(), capture_output=True, text=True, **kw,
        )  # fmt: skip

    def _crear_base(self):
        nombre = f"rvps_{os.getpid()}_{time.monotonic_ns() % 10**9}"
        r = self._pg_cmd("createdb", nombre)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.addCleanup(self._borrar_base, nombre)
        sql = (
            "create table pedidos as select g as id, md5(g::text) as texto from generate_series(1, 120) g;"
            "create schema almacen; create table almacen.cosas as select g as id from generate_series(1, 7) g;"
            "create table vacia (id int); create table vivo (id serial primary key, t timestamptz default now());"
        )
        self.assertEqual(self._pg_cmd("psql", "-qc", sql, base=nombre).returncode, 0)
        return nombre

    def _borrar_base(self, nombre):
        self._pg_cmd("dropdb", "--if-exists", "--force", nombre)

    def _sql(self, sql, base=None):
        r = self._pg_cmd("psql", "-qAtc", sql, base=base or self.base)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def _llave(self, nombre):
        ruta = self.dir / f"{nombre}.txt"
        subprocess.run(["age-keygen", "-o", str(ruta)], env={"PATH": PATH}, capture_output=True, check=True)
        publica = re.search(r"public key: (age1\w+)", ruta.read_text()).group(1)
        return ruta, publica

    def _config(self, **cambios):
        valores = {
            "RESPALDO_BASE": "cliente",
            "PGHOST": self.pg["host"],
            "PGPORT": self.pg["port"],
            "PGUSER": self.pg["user"],
            "PGPASSWORD": self.pg["password"] or None,
            "PGDATABASE": self.base,
            "RESPALDO_REMOTO": str(self.remoto),
            "RESPALDO_AGE_LLAVES": self.llave_publica,
            "RESPALDO_ESTADO": str(self.estado),
            "RESPALDO_HC_URL": self.hc.url,
        }
        valores.update(cambios)
        ruta = self.dir / "cliente.conf"
        ruta.write_text("".join(f'{k}="{v}"\n' for k, v in valores.items() if v is not None))
        ruta.chmod(0o600)
        return ruta

    def _correr(self, conf=None, **env):
        return subprocess.run(
            [str(SCRIPT), str(conf or self.conf)], env=self._env(**env), capture_output=True, text=True, timeout=120
        )

    def _respaldos(self):
        return sorted(self.remoto.glob("cliente-*.dump.age")) if self.remoto.is_dir() else []

    def _descifrar(self, archivo, llave=None):
        return subprocess.run(
            ["age", "-d", "-i", str(llave or self.llave_privada), str(archivo)], env={"PATH": PATH}, capture_output=True
        )

    def _falso(self, nombre, cuerpo):
        """Un ejecutable falso al frente del PATH de la corrida."""
        carpeta = self.dir / "falsos"
        carpeta.mkdir(exist_ok=True)
        ruta = carpeta / nombre
        ruta.write_text("#!/bin/sh\n" + cuerpo)
        ruta.chmod(0o755)
        return {"PATH": f"{carpeta}{os.pathsep}{PATH}"}

    def _restaurar(self, *args, identidad=None, **env):
        """restaurar.sh como lo corre la Mac: su .env en una carpeta propia, y los PG* de la base local de pruebas."""
        carpeta = self.dir / "config-mac"
        carpeta.mkdir(exist_ok=True)
        copia = carpeta / "cliente.env"
        copia.write_text(self.conf.read_text())
        copia.chmod(0o600)
        entorno = self._pgenv()
        entorno.update(
            HATCH_RESPALDOS_DIR=str(carpeta),
            RESPALDO_IDENTIDAD=str(identidad or self.llave_privada),
            PGHOST=self.pg["host"], PGPORT=self.pg["port"], PGUSER=self.pg["user"],
            RCLONE_CONFIG=str(self.dir / "rclone.conf"),
            HOME=str(self.dir),
        )  # fmt: skip
        entorno.update(env)
        return subprocess.run(
            [str(RESTAURAR), "cliente", *args], env=entorno, capture_output=True, text=True, timeout=120
        )

    def _existe_base(self, nombre):
        return self._sql(f"select count(*) from pg_database where datname = '{nombre}'", base="postgres") == "1"

    def _local(self):
        nombre = f"rvps_{os.getpid()}_r{time.monotonic_ns() % 10**9}"
        self.addCleanup(self._borrar_base, nombre)
        return nombre

    def _respaldar_bien(self):
        r = self._correr()
        self.assertEqual(r.returncode, 0, r.stderr)
        return self._respaldos()[-1]

    def _json(self, dump):
        return dump.with_name(dump.name.removesuffix(".dump.age") + ".json")


class RespaldoVps(BaseRespaldoVps):
    # --- pruebas ----------------------------------------------------------------------------------------------------

    def test_corrida_buena_sube_cifrado_con_manifiesto_y_avisa_al_final(self):
        """Archivo ilegible sin la llave, manifiesto con la versión y los conteos, y el ping de éxito va después de subir."""
        r = self._correr()
        self.assertEqual(r.returncode, 0, r.stderr)

        (dump,) = self._respaldos()
        self.assertRegex(dump.name, r"^cliente-\d{8}T\d{6}Z\.dump\.age$")
        manifiesto = dump.with_name(dump.name.removesuffix(".dump.age") + ".json")
        self.assertTrue(manifiesto.is_file(), "el manifiesto va al lado, con el mismo nombre")

        self.assertTrue(dump.read_bytes().startswith(b"age-encryption.org"))
        self.assertNotIn(b"PGDMP", dump.read_bytes()[:64])
        otra, _ = self._llave("ajena")
        self.assertNotEqual(self._descifrar(dump, otra).returncode, 0, "una llave ajena no abre el respaldo")

        claro = self._descifrar(dump)
        self.assertEqual(claro.returncode, 0)
        self.assertTrue(claro.stdout.startswith(b"PGDMP"))
        listado = subprocess.run(["pg_restore", "--list"], input=claro.stdout, env={"PATH": PATH}, capture_output=True)
        self.assertEqual(listado.returncode, 0)

        m = json.loads(manifiesto.read_text())
        self.assertEqual(m["base"], "cliente")
        self.assertEqual(m["archivo"], dump.name)
        self.assertEqual(m["tamano_bytes"], dump.stat().st_size)
        self.assertEqual(
            m["sha256"],
            subprocess.run(["shasum", "-a", "256", str(dump)], capture_output=True, text=True).stdout.split()[0],
        )
        self.assertEqual(m["tamano_volcado_bytes"], len(claro.stdout))
        self.assertRegex(m["version_postgres"], r"^17\.")
        self.assertIn("plpgsql", [e["nombre"] for e in m["extensiones"]])
        self.assertGreater(m["tamano_base_bytes"], 0)
        self.assertEqual(m["tablas"]["public.pedidos"], 120)
        self.assertEqual(m["tablas"]["almacen.cosas"], 7)
        self.assertEqual(m["tablas"]["public.vacia"], 0)

        self.assertEqual(self.hc.rutas(), ["/start", "/"])
        self.assertEqual(
            self.hc.pings[-1]["remoto"], sorted([dump.name, manifiesto.name]), "el éxito se avisa con todo ya subido"
        )
        self.assertFalse((self.estado / "lock").exists(), "el candado se suelta al terminar")
        self.assertEqual(list(self.estado.glob("tmp.*")), [], "no queda volcado en claro")

    def test_los_conteos_son_de_la_misma_instantanea_que_el_volcado(self):
        """Con un escritor insertando durante la corrida, los conteos del manifiesto son los de lo que restaura el volcado."""
        parar = threading.Event()

        def escribir():
            while not parar.is_set():
                self._pg_cmd("psql", "-qc", "insert into vivo select from generate_series(1, 50)", base=self.base)

        hilo = threading.Thread(target=escribir)
        hilo.start()
        try:
            r = self._correr()
        finally:
            parar.set()
            hilo.join()
        self.assertEqual(r.returncode, 0, r.stderr)

        (dump,) = self._respaldos()
        m = json.loads(dump.with_name(dump.name.removesuffix(".dump.age") + ".json").read_text())
        copia = self._crear_base_vacia()
        restaurado = subprocess.run(
            ["pg_restore", "-h", self.pg["host"], "-p", self.pg["port"], "-U", self.pg["user"], "-d", copia, "--no-owner"],
            input=self._descifrar(dump).stdout, env=self._pgenv(), capture_output=True,
        )  # fmt: skip
        self.assertEqual(restaurado.returncode, 0, restaurado.stderr)
        self.assertGreater(m["tablas"]["public.vivo"], 0)
        for tabla, filas in m["tablas"].items():
            self.assertEqual(int(self._sql(f"select count(*) from {tabla}", base=copia)), filas, tabla)

    def _crear_base_vacia(self):
        nombre = f"rvps_{os.getpid()}_c{time.monotonic_ns() % 10**9}"
        self.assertEqual(self._pg_cmd("createdb", nombre).returncode, 0)
        self.addCleanup(self._borrar_base, nombre)
        return nombre

    def test_base_inalcanzable_avisa_fail_sale_con_error_y_no_sube(self):
        conf = self._config(PGDATABASE="no_existe_" + self.base)
        r = self._correr(conf)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.hc.rutas(), ["/start", "/fail"])
        self.assertIn("base inalcanzable", self.hc.pings[-1]["cuerpo"])
        self.assertEqual(list(self.remoto.glob("*")) if self.remoto.exists() else [], [])
        self.assertFalse((self.estado / "lock").exists())

    def test_subida_que_falla_avisa_fail_y_no_da_el_exito(self):
        conf = self._config(RESPALDO_REMOTO="remoto-que-no-existe:bucket")
        r = self._correr(conf)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.hc.rutas(), ["/start", "/fail"])
        self.assertIn("subida", self.hc.pings[-1]["cuerpo"])

    def test_si_el_tamano_cae_de_golpe_avisa_fail_pero_deja_el_respaldo_subido(self):
        self._sql(
            "create table grande as select g, md5(random()::text) || md5(g::text) as t from generate_series(1, 30000) g"
        )
        self.assertEqual(self._correr().returncode, 0)
        self._sql("truncate grande")
        time.sleep(1.1)  # el nombre lleva la hora al segundo
        r = self._correr()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.hc.rutas(), ["/start", "/", "/start", "/fail"])
        self.assertIn("cayo", self.hc.pings[-1]["cuerpo"])
        self.assertEqual(len(self._respaldos()), 2, "la alarma no impide conservar el respaldo chico")

        time.sleep(1.1)
        self.assertEqual(
            self._correr().returncode, 0, "la alarma suena una vez: la siguiente corrida compara con la chica"
        )

    def test_un_volcado_invalido_no_pasa_pg_restore_list_y_no_sube(self):
        """Encargo de la capa 1: pg_restore --list valida el volcado antes de cifrar (revisor, ronda 1)."""
        env = self._falso("pg_dump", "echo basura-que-no-es-un-volcado\nexit 0\n")
        r = self._correr(**env)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.hc.rutas(), ["/start", "/fail"])
        self.assertIn("pg_restore --list", self.hc.pings[-1]["cuerpo"])
        self.assertEqual(list(self.remoto.glob("*")) if self.remoto.exists() else [], [])

    def test_un_objeto_remoto_truncado_o_alterado_falla_y_no_da_el_exito(self):
        """Encargo de la capa 1: tras subir se verifica tamaño y hash del objeto remoto (revisor, ronda 1)."""
        casos = {
            "truncado": 'head -c "$(( $(wc -c <"$dest") - 1 ))" "$dest" >"$dest.t" && mv "$dest.t" "$dest"',
            "alterado": 'printf X | dd of="$dest" bs=1 count=1 seek=100 conv=notrunc 2>/dev/null',
        }
        for caso, corromper in casos.items():
            with self.subTest(caso):
                shutil.rmtree(self.remoto, ignore_errors=True)
                shutil.rmtree(self.estado, ignore_errors=True)
                self.hc.pings.clear()
                real = shutil.which("rclone", path=PATH)
                env = self._falso(
                    "rclone", f'"{real}" "$@" || exit $?\nif [ "$1" = copyto ]; then dest=$3\n{corromper}\nfi\nexit 0\n'
                )
                r = self._correr(**env)
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.hc.rutas(), ["/start", "/fail"])
                self.assertIn("verificacion remota", self.hc.pings[-1]["cuerpo"])

    def test_el_umbral_de_caida_es_configurable(self):
        self._sql(
            "create table grande as select g, md5(random()::text) || md5(g::text) as t from generate_series(1, 30000) g"
        )
        self.assertEqual(self._correr().returncode, 0)
        self._sql("truncate grande")
        time.sleep(1.1)
        r = self._correr(self._config(RESPALDO_CAIDA_PCT="100"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_dos_corridas_a_la_vez_la_segunda_sale_sin_pingear_ni_subir(self):
        self.hc.cerrar()
        self.hc = Healthchecks(self.remoto, retraso_start=2.5)
        self.conf = self._config()
        primera = subprocess.Popen(
            [str(SCRIPT), str(self.conf)], env=self._env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        self.addCleanup(primera.kill)
        for _ in range(100):  # el candado se toma antes del /start, que el servidor retrasa
            if (self.estado / "lock" / "pid").exists():
                break
            time.sleep(0.05)
        segunda = self._correr()
        self.assertEqual(segunda.returncode, 75, segunda.stderr)
        self.assertEqual(self._respaldos(), [])
        self.assertEqual(primera.wait(timeout=60), 0, primera.stderr.read())
        self.assertEqual(self.hc.rutas(), ["/start", "/"], "solo la primera pingea")
        self.assertEqual(len(self._respaldos()), 1)

    def test_candado_de_un_proceso_vivo_bloquea_y_el_de_uno_muerto_se_recupera(self):
        (self.estado / "lock").mkdir(parents=True)
        (self.estado / "lock" / "pid").write_text(str(os.getpid()))
        r = self._correr()
        self.assertEqual(r.returncode, 75)
        self.assertEqual(self.hc.pings, [])
        self.assertTrue((self.estado / "lock").exists(), "no se suelta un candado ajeno")

        muerto = subprocess.Popen(["sleep", "0"])
        muerto.wait()
        (self.estado / "lock" / "pid").write_text(str(muerto.pid))
        r = self._correr()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("huerfano", r.stderr)

    def test_config_con_permisos_abiertos_o_llave_secreta_se_rechaza(self):
        self.conf.chmod(0o644)
        r = self._correr()
        self.assertEqual(r.returncode, 2)
        self.assertIn("600", r.stderr)

        secreta = re.search(r"(AGE-SECRET-KEY-\S+)", self.llave_privada.read_text()).group(1)
        r = self._correr(self._config(RESPALDO_AGE_LLAVES=secreta))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.hc.rutas(), ["/fail"], "una config mala con URL avisa el fallo")
        self.assertEqual(self._respaldos(), [])

    def test_los_secretos_no_van_en_la_linea_de_comandos(self):
        """curl recibe la URL de Healthchecks por stdin, y con docker la contraseña solo se pasa por nombre (-e PGPASSWORD)."""
        falsos = self.dir / "falsos"
        falsos.mkdir()
        registro = self.dir / "argv.log"
        for nombre in ("curl", "docker"):
            falso = falsos / nombre
            falso.write_text(f'#!/bin/sh\necho "{nombre}: $*" >> "{registro}"\nexit 1\n')
            falso.chmod(0o755)
        conf = self._config(PGPASSWORD="clave-super-secreta", RESPALDO_IMAGEN="postgres:17.4", RESPALDO_RED="red-local")
        env = self._env(PATH=f"{falsos}{os.pathsep}{PATH}")
        del env["RESPALDO_SIN_DOCKER"]
        r = subprocess.run([str(SCRIPT), str(conf)], env=env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        argv = registro.read_text()
        self.assertIn("docker: run --rm -i --network red-local", argv)
        self.assertIn("-e PGPASSWORD ", argv)
        self.assertIn("postgres:17.4 psql", argv)
        self.assertNotIn("clave-super-secreta", argv)
        self.assertNotIn(SECRETO_HC, argv)
        self.assertIn("curl: -K -", argv)

    def test_los_scripts_pasan_shellcheck(self):
        shellcheck = shutil.which("shellcheck", path=PATH)
        if not shellcheck:
            self.skipTest("falta shellcheck")
        scripts = sorted(str(p) for p in HERRAMIENTA.glob("*.sh"))
        self.assertEqual(len(scripts), 4, scripts)
        r = subprocess.run([shellcheck, *scripts], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)

    # --- restaurar.sh -----------------------------------------------------------------------------------------------

    def test_restaurar_descifra_restaura_y_los_conteos_cuadran(self):
        """docs/respaldos.md, «Restauración»: lo que deja respaldar.sh se restaura en una base nueva y cuadra con el manifiesto."""
        dump = self._respaldar_bien()
        local = self._local()
        r = self._restaurar("--base-local", local)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("LISTO " + dump.name.removesuffix(".dump.age"), r.stdout)
        self.assertEqual(self._sql("select count(*) from pedidos", base=local), "120")
        self.assertEqual(self._sql("select count(*) from almacen.cosas", base=local), "7")
        self.assertEqual(self._sql("select count(*) from vacia", base=local), "0")

    def test_restaurar_con_borrar_tira_la_base_local_y_con_nombre_libre_pone_uno_propio(self):
        self._respaldar_bien()
        local = self._local()
        r = self._restaurar("--base-local", local, "--borrar")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self._existe_base(local))

        r = self._restaurar("--borrar")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"base local restaura_cliente_\d{8}t\d{6}z")

    def test_restaurar_toma_el_ultimo_respaldo_o_el_que_se_pide(self):
        primero = self._respaldar_bien()
        self._sql("insert into almacen.cosas select g from generate_series(100, 104) g")
        time.sleep(1.1)
        segundo = self._respaldar_bien()
        self.assertNotEqual(primero, segundo)

        local = self._local()
        r = self._restaurar("--base-local", local)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._sql("select count(*) from almacen.cosas", base=local), "12")

        viejo = self._local()
        r = self._restaurar("--base-local", viejo, "--respaldo", primero.name)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._sql("select count(*) from almacen.cosas", base=viejo), "7")

    def test_restaurar_con_un_archivo_alterado_falla_sin_crear_la_base(self):
        dump = self._respaldar_bien()
        datos = bytearray(dump.read_bytes())
        datos[len(datos) // 2] ^= 0xFF
        dump.write_bytes(bytes(datos))
        local = self._local()
        r = self._restaurar("--base-local", local)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("sha256 del respaldo no coincide", r.stderr)
        self.assertFalse(self._existe_base(local))

    def test_restaurar_con_un_hash_distinto_en_el_manifiesto_falla(self):
        dump = self._respaldar_bien()
        manifiesto = self._json(dump)
        m = json.loads(manifiesto.read_text())
        m["sha256"] = "0" * 64
        manifiesto.write_text(json.dumps(m))
        r = self._restaurar("--base-local", self._local())
        self.assertEqual(r.returncode, 1)
        self.assertIn("sha256 del respaldo no coincide", r.stderr)

    def test_restaurar_con_el_hash_del_volcado_distinto_falla_despues_de_descifrar(self):
        dump = self._respaldar_bien()
        manifiesto = self._json(dump)
        m = json.loads(manifiesto.read_text())
        m["sha256_volcado"] = "f" * 64
        manifiesto.write_text(json.dumps(m))
        local = self._local()
        r = self._restaurar("--base-local", local)
        self.assertEqual(r.returncode, 1)
        self.assertIn("sha256 del volcado descifrado no coincide", r.stderr)
        self.assertFalse(self._existe_base(local))

    def test_restaurar_con_un_conteo_que_no_cuadra_falla_y_deja_la_base_para_revisar(self):
        dump = self._respaldar_bien()
        manifiesto = self._json(dump)
        m = json.loads(manifiesto.read_text())
        m["tablas"]["public.pedidos"] = 121
        manifiesto.write_text(json.dumps(m))
        local = self._local()
        r = self._restaurar("--base-local", local, "--borrar")
        self.assertEqual(r.returncode, 1)
        self.assertIn("public.pedidos tiene 120 y el manifiesto dice 121", r.stderr)
        self.assertNotIn("public.vacia", r.stderr)
        self.assertTrue(self._existe_base(local), "ni con --borrar se tira una base que no cuadró")

    def test_restaurar_cuenta_tablas_con_mayusculas_y_comillas(self):
        """Seguimiento de respaldos (2026-11-26): el conteo cita esquema y tabla como identificadores."""
        self._sql(
            'create schema "Ventas"; create table "Ventas"."Clientes ""VIP""" as select g from generate_series(1, 4) g'
        )
        dump = self._respaldar_bien()
        self.assertIn('"Ventas"."Clientes ""VIP"""', json.loads(self._json(dump).read_text())["tablas"])
        local = self._local()
        r = self._restaurar("--base-local", local)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._sql('select count(*) from "Ventas"."Clientes ""VIP"""', base=local), "4")

    def test_restaurar_no_corre_el_sql_que_traiga_un_nombre_del_manifiesto(self):
        """Seguimiento de respaldos (2026-11-26): restaurar.sh pegaba el nombre del manifiesto en «select count(*) from
        $tabla»; un manifiesto alterado en el bucket corría su propio SQL en el Postgres de la Mac."""
        dump = self._respaldar_bien()
        manifiesto = self._json(dump)
        m = json.loads(manifiesto.read_text())
        m["tablas"]["public.pedidos; create table inyectada (id int)"] = 120
        manifiesto.write_text(json.dumps(m))
        local = self._local()
        r = self._restaurar("--base-local", local)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("1 de", r.stderr)
        self.assertEqual(self._sql("select count(*) from pg_tables where tablename = 'inyectada'", base=local), "0")

    def test_restaurar_con_una_llave_ajena_o_sin_respaldos_falla(self):
        self._respaldar_bien()
        ajena, _ = self._llave("ajena")
        local = self._local()
        r = self._restaurar("--base-local", local, identidad=ajena)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no se pudo descifrar", r.stderr)
        self.assertFalse(self._existe_base(local))

        shutil.rmtree(self.remoto)
        self.remoto.mkdir()
        r = self._restaurar("--base-local", local)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no hay respaldos", r.stderr)

    def test_restaurar_sin_llave_privada_o_con_el_cliente_mal_dicho_sale_con_2(self):
        self._respaldar_bien()
        self.assertEqual(self._restaurar(identidad=self.dir / "no-existe.txt").returncode, 2)
        r = subprocess.run([str(RESTAURAR), "../x"], env=self._env(), capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(subprocess.run([str(RESTAURAR)], env=self._env(), capture_output=True).returncode, 2)

    def test_una_tabla_temporal_de_otra_sesion_no_tumba_el_manifiesto(self):
        """Consejo de 0.15, bloqueo 2: pg_tables lista las temporales de otras sesiones (pg_temp_N), y contarlas da
        «cannot access temporary tables of other sessions»."""
        p = self.pg
        otra = subprocess.Popen(
            ["psql", "-X", "-q", "-h", p["host"], "-p", p["port"], "-U", p["user"], self.base],
            env=self._pgenv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        self.addCleanup(otra.wait, 30)
        self.addCleanup(otra.stdin.close)
        otra.stdin.write("create temp table de_otra_sesion as select 1 as id;\n\\echo lista\n")
        otra.stdin.flush()
        self.assertEqual(otra.stdout.readline().strip(), "lista")
        r = self._correr()
        self.assertEqual(r.returncode, 0, r.stderr)
        manifiesto = json.loads(self._json(self._respaldos()[-1]).read_text())
        self.assertNotIn("de_otra_sesion", " ".join(manifiesto["tablas"]))
        self.assertEqual(manifiesto["tablas"]["public.pedidos"], 120)

    def _docker_colgado(self):
        """Un `docker` falso: la sesion con --name se cuelga sin leer nada; `docker rm -f` la mata y queda anotado."""
        registro = self.dir / "docker.log"
        pid = self.dir / "sesion.pid"
        env = self._falso(
            "docker",
            f'''echo "docker: $*" >>"{registro}"
case "$1" in rm) kill "$(cat "{pid}")"; exit 0 ;; esac
case " $* " in *" --name "*) echo $$ >"{pid}"; exec sleep 60 ;; esac
exit 0
''',
        )
        env = self._env(**env)
        del env["RESPALDO_SIN_DOCKER"]
        return env, registro, pid

    def test_una_consulta_colgada_vence_en_el_tope_configurado_y_mata_el_contenedor(self):
        """Consejo de 0.15, bloqueos 3 y 6: el tope de 120 s era fijo, y matar $! (el subshell de la funcion pg) dejaba
        vivo el contenedor con la transaccion REPEATABLE READ abierta."""
        env, registro, pid = self._docker_colgado()
        conf = self._config(RESPALDO_CONSULTA_SEG="1")
        inicio = time.monotonic()
        r = subprocess.run([str(SCRIPT), str(conf)], env=env, capture_output=True, text=True, timeout=60)
        self.assertLess(time.monotonic() - inicio, 20)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("tardo mas de 1 s", self.hc.pings[-1]["cuerpo"])
        argv = registro.read_text()
        nombre = re.search(r"--name (\S+)", argv).group(1)
        self.assertIn(f"docker: rm -f {nombre}", argv)
        vivo = subprocess.run(["kill", "-0", pid.read_text().strip()], capture_output=True)
        self.assertNotEqual(vivo.returncode, 0, "el proceso de la sesion sigue vivo")

    def test_el_tope_de_consulta_se_valida_y_la_sesion_lleva_statement_timeout(self):
        self.assertEqual(self._correr(self._config(RESPALDO_CONSULTA_SEG="0")).returncode, 2)
        self.assertEqual(self._correr(self._config(RESPALDO_CONSULTA_SEG="5m")).returncode, 2)
        env, registro, _ = self._docker_colgado()
        conf = self._config(RESPALDO_CONSULTA_SEG="1")
        subprocess.run([str(SCRIPT), str(conf)], env=env, capture_output=True, text=True, timeout=60)
        self.assertIn("statement_timeout", Path(SCRIPT).read_text())

    def test_la_config_se_lee_como_datos_sin_expandir_nada(self):
        """Consejo de 0.15, bloqueo 5: con `. config` y set -u, un $ en una contraseña entre comillas dobles abortaba
        la corrida sin mandar /fail; y $(...) en un valor se ejecutaba."""
        marca = self.dir / "ejecutado"
        conf = self._config(RESPALDO_NOTA=f"a$sin_definir `touch {marca}` $(touch {marca}) 'b'")
        r = self._correr(conf)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(marca.exists(), "un valor de la config se ejecuto")
        local = self._local()
        r = self._restaurar("--base-local", local)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(marca.exists())

    def test_una_linea_invalida_en_la_config_sale_con_2_y_avisa_fail(self):
        conf = self._config()
        conf.write_text(conf.read_text() + "esto no es una asignacion\n")
        r = self._correr(conf)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(self.hc.rutas(), ["/fail"])
        self.assertIn("NOMBRE=valor", self.hc.pings[-1]["cuerpo"])

    def test_la_config_admite_comillas_simples_dobles_o_ninguna_y_comentarios(self):
        conf = self._config()
        lineas = conf.read_text().replace('RESPALDO_BASE="cliente"', "  # comentario\nRESPALDO_BASE='cliente'  ")
        conf.write_text(lineas.replace(f'PGDATABASE="{self.base}"', f"PGDATABASE={self.base}"))
        r = self._correr(conf)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self._respaldos()), 1)

    def test_restaurar_con_tolerar_errores_lista_las_tablas_que_no_se_restauraron(self):
        """Consejo de 0.15, bloqueo 7: en Supabase el manifiesto trae tablas de esquemas propios (auth, storage, vault)
        que no se restauran en un Postgres local; con --tolerar-errores se listan y no tumban la comparacion, pero un
        conteo distinto sigue fallando. Sin la opcion, una tabla que falta falla como siempre."""
        dump = self._respaldar_bien()
        ruta = self._json(dump)
        m = json.loads(ruta.read_text())
        m["tablas"]["vault.secrets"] = 3
        ruta.write_text(json.dumps(m))
        r = self._restaurar("--base-local", self._local())
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        r = self._restaurar("--base-local", self._local(), "--tolerar-errores")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("vault.secrets", r.stderr)
        self.assertIn("1 del manifiesto no se restauraron", r.stdout)

        m["tablas"]["public.pedidos"] = 121
        ruta.write_text(json.dumps(m))
        r = self._restaurar("--base-local", self._local(), "--tolerar-errores")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("public.pedidos tiene 120", r.stderr)

    def test_tolerar_errores_solo_perdona_tablas_de_esquemas_de_supabase(self):
        """Consejo final de 0.15: con --tolerar-errores cualquier tabla del manifiesto que no se restauro se toleraba,
        aunque fuera de la app (public) o faltara el 100 %, y la restauracion salia 0 (y con --borrar tiraba la base).
        Solo se perdonan los esquemas de RESTAURAR_ESQUEMAS_TOLERADOS, que por defecto son los de Supabase."""
        dump = self._respaldar_bien()
        ruta = self._json(dump)
        m = json.loads(ruta.read_text())
        m["tablas"]["public.facturas"] = 9
        ruta.write_text(json.dumps(m))
        local = self._local()
        r = self._restaurar("--base-local", local, "--tolerar-errores", "--borrar")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("public.facturas no se restauro y public no es un esquema de Supabase", r.stderr)
        self.assertTrue(self._existe_base(local), "la base local se borro aunque la restauracion fallo")

        del m["tablas"]["public.facturas"]
        m["tablas"]["auth.users"] = 4
        m["tablas"]["almacen.perdida"] = 2
        ruta.write_text(json.dumps(m))
        r = self._restaurar("--base-local", self._local(), "--tolerar-errores")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("almacen.perdida no se restauro", r.stderr)
        self.assertIn("auth.users no se restauro (tolerada", r.stderr)
        r = self._restaurar(
            "--base-local", self._local(), "--tolerar-errores", RESTAURAR_ESQUEMAS_TOLERADOS="auth,almacen"
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("2 del manifiesto no se restauraron", r.stdout)

    def test_sigterm_borra_el_temporal_suelta_el_candado_y_avisa_fail(self):
        """Consejo de 0.15, bloqueo 9: systemd manda SIGTERM a todo el grupo (TimeoutStartSec, stop, apagado)."""
        env = self._falso("pg_dump", "echo parcial\nexec sleep 60\n")
        p = subprocess.Popen(
            [str(SCRIPT), str(self.conf)], env=self._env(**env), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        )  # fmt: skip
        limite = time.monotonic() + 30
        while not list(self.estado.glob("tmp.*/volcado.dump")) and time.monotonic() < limite:
            time.sleep(0.1)
        self.assertTrue(list(self.estado.glob("tmp.*/volcado.dump")), "no llego al volcado")
        os.killpg(p.pid, signal.SIGTERM)
        p.communicate(timeout=60)
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(list(self.estado.glob("tmp.*")), [])
        self.assertFalse((self.estado / "lock").exists())
        self.assertEqual(self.hc.rutas(), ["/start", "/fail"])

    def test_la_instantanea_aguanta_un_idle_in_transaction_corto_del_servidor(self):
        """Consejo final de 0.15: la sesion que sostiene el snapshot no apagaba idle_in_transaction_session_timeout;
        con el de la base (Supabase lo pone por rol) Postgres la mataba mientras corria pg_dump, que fallaba con
        «snapshot does not exist». Un pg_dump falso tarda mas que el timeout y luego llama al real."""
        self._sql(f"alter database {self.base} set idle_in_transaction_session_timeout = '1s'", base="postgres")
        self.addCleanup(
            self._pg_cmd, "psql", "-qc", f"alter database {self.base} reset idle_in_transaction_session_timeout"
        )
        real = shutil.which("pg_dump", path=PATH)
        env = self._falso("pg_dump", f'sleep 3\nexec "{real}" "$@"\n')
        r = self._correr(**env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.hc.rutas(), ["/start", "/"])
        self.assertEqual(len(self._respaldos()), 1)

    def test_el_contenedor_de_la_sesion_es_unico_y_los_huerfanos_se_borran_al_empezar(self):
        """Consejo final de 0.15: el contenedor se llamaba respaldo-<base>-<pid>-sesion; el que dejaba una corrida
        matada con SIGKILL chocaba con el nombre en la siguiente corrida con el mismo pid, que abortaba."""
        registro = self.dir / "docker.log"
        huerfano = "respaldo-cliente-4242-20260101T000000Z-sesion"
        ajeno = "respaldo-cliente-2-4242-20260101T000000Z-sesion"
        env = self._falso(
            "docker",
            f'''echo "docker: $*" >>"{registro}"
case "$1" in ps) printf '%s\\n' {huerfano} {ajeno} respaldo-cliente-otro ;; esac
exit 0
''',
        )
        env = self._env(**env)
        del env["RESPALDO_SIN_DOCKER"]
        subprocess.run([str(SCRIPT), str(self.conf)], env=env, capture_output=True, text=True, timeout=60)
        argv = registro.read_text()
        self.assertIn(f"docker: rm -f {huerfano}\n", argv)
        self.assertNotIn(f"rm -f {ajeno}", argv, "borro el contenedor de otra base")
        self.assertNotIn("rm -f respaldo-cliente-otro", argv)
        nombre = re.search(r"--name (\S+)", argv).group(1)
        self.assertRegex(nombre, r"^respaldo-cliente-[0-9]+-[0-9]{8}T[0-9]{6}Z-sesion$")
        self.assertLess(argv.index(f"rm -f {huerfano}"), argv.index("--name"), "se barre antes de abrir la sesion")

    def test_los_temporales_huerfanos_de_una_corrida_matada_se_barren_al_empezar(self):
        """Consejo de 0.15, bloqueo 9: un SIGKILL (TimeoutStopSec, OOM) no deja correr ningun trap."""
        huerfano = self.estado / "tmp.4242"
        huerfano.mkdir(parents=True)
        (huerfano / "volcado.dump").write_text("volcado completo de una corrida muerta")
        r = self._correr()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(self.estado.glob("tmp.*")), [])


class InstalarVps(SimpleTestCase):
    """instalar.sh con ssh y scp falsos (RESPALDO_SSH, RESPALDO_SCP): no se necesita VPS ni systemd."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="instalar-vps-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.config = self.dir / "config"
        self.config.mkdir()
        self.vps = self.dir / "vps"
        self.vps.mkdir()
        self.bitacora = self.dir / "bitacora.txt"
        self.env = self.config / "cliente.env"
        self.env.write_text('RESPALDO_BASE=cliente\nPGPASSWORD="clave-de-prueba"\nRESPALDO_AGE_LLAVES="age1abc"\n')
        self.env.chmod(0o600)
        # ssh: `mktemp -d` devuelve una carpeta de la "VPS"; lo demas solo se anota. scp copia conservando permisos.
        self.ssh = self._falso(
            "ssh",
            f'''echo "ssh $*" >>"{self.bitacora}"
case "$2" in mktemp*) echo "{self.vps}" ;; esac
''',
        )
        self.scp = self._falso(
            "scp",
            f'''echo "scp $*" >>"{self.bitacora}"
for a in "$@"; do last="$a"; done
destino="${{last#*:}}"
shift 2
while [ "$#" -gt 1 ]; do cp -p "$1" "$destino"; shift; done
''',
        )

    def _falso(self, nombre, cuerpo):
        ruta = self.dir / f"{nombre}-falso"
        ruta.write_text("#!/bin/sh\n" + cuerpo)
        ruta.chmod(0o755)
        return ruta

    def _instalar(self, cliente="cliente", host="root@vps.ejemplo"):
        env = dict(
            os.environ,
            PATH=PATH,
            HATCH_RESPALDOS_DIR=str(self.config),
            RESPALDO_SSH=str(self.ssh),
            RESPALDO_SCP=str(self.scp),
        )
        return subprocess.run([str(INSTALAR), cliente, host], env=env, capture_output=True, text=True, timeout=60)

    def test_copia_script_unidades_y_config_con_600_y_lanza_la_instalacion_remota(self):
        """docs/respaldos.md, «Se instala con un solo script de despliegue desde la Mac y un archivo de configuración por cliente»."""
        r = self._instalar()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            sorted(p.name for p in self.vps.iterdir()),
            ["cliente.env", "instalar-remoto.sh", "respaldar.sh", "respaldo@.service", "respaldo@.timer"],
        )
        self.assertEqual(stat.S_IMODE((self.vps / "cliente.env").stat().st_mode), 0o600)
        self.assertEqual((self.vps / "cliente.env").read_text(), self.env.read_text())
        self.assertEqual((self.vps / "respaldar.sh").read_bytes(), (HERRAMIENTA / "respaldar.sh").read_bytes())
        bitacora = self.bitacora.read_text()
        self.assertIn("scp -p -q ", bitacora)
        self.assertIn(f"root@vps.ejemplo:{self.vps}/", bitacora)
        self.assertIn(f"bash {self.vps}/instalar-remoto.sh cliente {self.vps}", bitacora)
        self.assertIn(f"rm -rf {self.vps}", bitacora, "la carpeta temporal de la VPS se limpia")
        self.assertNotIn("clave-de-prueba", bitacora, "la contraseña no viaja por la linea de comandos")

    def test_es_idempotente_repetirla_deja_lo_mismo_y_la_parte_remota_no_duplica(self):
        primera = self._instalar()
        antes = {p.name: p.read_bytes() for p in self.vps.iterdir()}
        bitacora_1 = self.bitacora.read_text()
        self.bitacora.unlink()
        segunda = self._instalar()
        self.assertEqual((primera.returncode, segunda.returncode), (0, 0), segunda.stderr)
        self.assertEqual({p.name: p.read_bytes() for p in self.vps.iterdir()}, antes)
        quitar_temporal = lambda t: re.sub(r"/tmp\.\w+", "/tmp.X", t)  # noqa: E731 - carpeta de preparación de la Mac
        self.assertEqual(quitar_temporal(self.bitacora.read_text()), quitar_temporal(bitacora_1))

        remoto = (HERRAMIENTA / "instalar-remoto.sh").read_text()
        self.assertIn("id -u respaldo >/dev/null 2>&1 ||", remoto, "el usuario se crea solo si no existe")
        self.assertIn("systemctl enable --now", remoto)
        self.assertNotIn(">>", remoto, "nada se agrega al final de un archivo existente")

    def test_sin_root_usa_sudo_sin_contrasena(self):
        self._instalar(host="angel@vps.ejemplo")
        self.assertIn("sudo -n bash", self.bitacora.read_text())

    def test_el_codigo_de_la_primera_corrida_es_el_de_instalar(self):
        self.ssh = self._falso(
            "ssh-falla",
            f'''echo "ssh $*" >>"{self.bitacora}"
case "$2" in mktemp*) echo "{self.vps}" ;; *instalar-remoto*) exit 3 ;; esac
''',
        )
        r = self._instalar()
        self.assertEqual(r.returncode, 3)
        self.assertIn(f"rm -rf {self.vps}", self.bitacora.read_text(), "limpia aunque falle")

    def test_rechaza_config_con_permisos_abiertos_llave_secreta_o_cliente_invalido(self):
        self.env.chmod(0o644)
        r = self._instalar()
        self.assertEqual(r.returncode, 2)
        self.assertIn("600", r.stderr)
        self.env.chmod(0o600)

        self.env.write_text(self.env.read_text() + "X=AGE-SECRET-KEY-1ABC\n")
        r = self._instalar()
        self.assertEqual(r.returncode, 2)
        self.assertIn("llave secreta", r.stderr)

        self.assertEqual(self._instalar(cliente="../otro").returncode, 2)
        self.assertEqual(self._instalar(cliente="no-existe").returncode, 2)
        self.assertFalse(self.bitacora.exists(), "ante una config mala no se toca la VPS")

    def test_el_rclone_conf_propio_se_sube_con_600_solo_si_el_env_apunta_a_el(self):
        rclone = self.config / "cliente.rclone.conf"
        rclone.write_text("[b2]\ntype = b2\n")
        rclone.chmod(0o600)
        r = self._instalar()
        self.assertEqual(r.returncode, 2)
        self.assertIn("RCLONE_CONFIG", r.stderr)

        self.env.write_text(self.env.read_text() + "RCLONE_CONFIG=/etc/respaldo-vps/cliente.rclone.conf\n")
        r = self._instalar()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(stat.S_IMODE((self.vps / "cliente.rclone.conf").stat().st_mode), 0o600)


class UnidadesSystemd(SimpleTestCase):
    """respaldo@.service y respaldo@.timer: lo que el plan pide (nocturno, Persistent, sin privilegios de más)."""

    def _leer(self, nombre):
        return (HERRAMIENTA / nombre).read_text()

    def test_el_timer_corre_cada_noche_con_retardo_y_recupera_lo_perdido(self):
        timer = self._leer("respaldo@.timer")
        self.assertRegex(timer, r"(?m)^OnCalendar=\*-\*-\* \d\d:\d\d:\d\d$")
        self.assertRegex(timer, r"(?m)^RandomizedDelaySec=\d+min$")
        self.assertRegex(timer, r"(?m)^Persistent=true$")
        self.assertIn("Unit=respaldo@%i.service", timer)
        self.assertIn("WantedBy=timers.target", timer)

    def test_el_servicio_corre_con_usuario_propio_y_endurecido(self):
        servicio = self._leer("respaldo@.service")
        for linea in (
            "Type=oneshot",
            "User=respaldo",
            "NoNewPrivileges=yes",
            "CapabilityBoundingSet=",
            "ProtectSystem=strict",
            "ProtectHome=yes",
            "PrivateTmp=yes",
            "StateDirectory=respaldo-vps",
            "ExecStart=/usr/local/lib/respaldo-vps/respaldar.sh /etc/respaldo-vps/%i.env",
        ):
            self.assertRegex(servicio, rf"(?m)^{re.escape(linea)}", linea)
        self.assertNotRegex(servicio, r"(?m)^User=root", "no corre como root")

    def test_systemd_analyze_verify_no_encuentra_errores_de_sintaxis(self):
        """Solo si existe systemd-analyze (en macOS no). Se ignoran los avisos de rutas y usuarios que no hay en el equipo."""
        analyze = shutil.which("systemd-analyze")
        if not analyze:
            self.skipTest("falta systemd-analyze (no existe en macOS)")
        with tempfile.TemporaryDirectory() as d:
            for nombre in ("respaldo@.service", "respaldo@.timer"):
                shutil.copy(HERRAMIENTA / nombre, d)
            r = subprocess.run(
                [analyze, "verify", "--man=no", f"{d}/respaldo@cliente.service", f"{d}/respaldo@cliente.timer"],
                capture_output=True, text=True, cwd=d,
            )  # fmt: skip
        graves = [
            linea
            for linea in (r.stdout + r.stderr).splitlines()
            if re.search(r"Unknown (key|section)|Failed to parse|Invalid", linea)
        ]
        self.assertEqual(graves, [])
