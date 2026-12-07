"""respaldar_base: respaldo cifrado con age, manifiesto, aviso a Healthchecks y respaldo previo a migrar.

Origen: docs/respaldos.md, «Capa 2: respaldar_base de djangoM», arreglos 1 a 6 (2026-11-25): el volcado subía en
claro, `rotar` borraba con la llave de la app, la restauración de prueba corría en el servidor de producción, el
comando caía al bucket de archivos si faltaba `respaldos`, no avisaba y el entrypoint migraba sin respaldar.

Las de Postgres corren con DJANGOM_PG y con pg_dump, pg_restore, psql, age y age-keygen en el PATH; si falta algo se
saltan y el motivo lo dice (en CI, el job de Postgres instala age). Las del entrypoint solo necesitan `sh`.
"""

import hashlib
import io
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from django.core.files.storage import InMemoryStorage, storages
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings

from djangom.despliegue import respaldo

PLANTILLAS = Path(__file__).resolve().parent.parent / "src" / "djangom" / "despliegue" / "plantillas"
HERRAMIENTAS = ("pg_dump", "pg_restore", "psql", "age", "age-keygen")
FALTAN = [h for h in HERRAMIENTAS if not shutil.which(h)]
MOTIVO = (
    "Las pruebas de respaldar_base necesitan Postgres (DJANGOM_PG) y "
    + ", ".join(HERRAMIENTAS)
    + " en el PATH (apt install age postgresql-client)."
)
HAY_TODO = connection.vendor == "postgresql" and not FALTAN


class SinBorrar(InMemoryStorage):
    def delete(self, name):
        raise AssertionError(f"respaldar_base intentó borrar {name}")


class TamanoMentiroso(InMemoryStorage):
    """Un bucket que dice haber guardado un byte menos del archivo cifrado: una subida cortada."""

    sufijo = ".dump.age"

    def size(self, name):
        real = super().size(name)
        return real - 1 if name.endswith(self.sufijo) else real


class ManifiestoMentiroso(TamanoMentiroso):
    """Lo mismo, pero con el manifiesto: el archivo cifrado queda bien y el JSON, incompleto."""

    sufijo = ".json"


def storages_con(clase="django.core.files.storage.InMemoryStorage"):
    return {
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "respaldos": {"BACKEND": clase},
    }


class ServidorDePing:
    """Un Healthchecks de mentiras: guarda (método, ruta, cuerpo) en el orden en que llegan."""

    def __init__(self):
        llamadas = self.llamadas = []

        class Manejador(BaseHTTPRequestHandler):
            def do_GET(self):
                self.do_POST()

            def do_POST(self):
                largo = int(self.headers.get("Content-Length") or 0)
                llamadas.append((self.command, self.path, self.rfile.read(largo).decode()))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"OK")

            def log_message(self, *_):
                pass

        self.servidor = HTTPServer(("127.0.0.1", 0), Manejador)
        self.url = f"http://127.0.0.1:{self.servidor.server_port}/ping/abc"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    def cerrar(self):
        self.servidor.shutdown()
        self.servidor.server_close()

    @property
    def rutas(self):
        return [ruta.removeprefix("/ping/abc") or "/" for _, ruta, _ in self.llamadas]


def generar_llave(carpeta: Path, nombre: str) -> tuple[Path, str]:
    privada = carpeta / f"{nombre}.txt"
    subprocess.run(["age-keygen", "-o", str(privada)], capture_output=True, check=True)
    publica = re.search(r"public key: (age1\w+)", privada.read_text())[1]
    return privada, publica


class DestinatariosTests(SimpleTestCase):
    def test_exige_llaves_publicas_age(self):
        """Sin llave no hay respaldo, y una privada o una frase pegadas por error no cuentan como destinatario."""
        publica = "age1" + "q" * 58
        with self.assertRaisesMessage(respaldo.ErrorDeRespaldo, "Falta RESPALDO_AGE_DESTINATARIOS"):
            respaldo.destinatarios({})
        self.assertEqual(respaldo.destinatarios({"RESPALDO_AGE_DESTINATARIOS": f"{publica}, {publica}"}), [publica] * 2)
        for malo in ("AGE-SECRET-KEY-1" + "Q" * 58, "una frase simetrica", "age1corta", f"{publica},-i"):
            with self.subTest(malo), self.assertRaisesMessage(respaldo.ErrorDeRespaldo, "solo acepta llaves públicas"):
                respaldo.destinatarios({"RESPALDO_AGE_DESTINATARIOS": malo})

    def test_nombres_del_contrato(self):
        ahora = datetime(2026, 11, 26, 9, 5, 7, tzinfo=UTC)
        nombre = respaldo.nombre_de_respaldo("respaldos/", "crm", ahora)
        self.assertEqual(nombre, "respaldos/crm-20261126T090507Z.dump.age")
        self.assertEqual(respaldo.nombre_de_manifiesto(nombre), "respaldos/crm-20261126T090507Z.json")

    @override_settings(STORAGES={"default": {"BACKEND": "django.core.files.storage.InMemoryStorage"}})
    def test_sin_llave_propia_dice_cual_falta(self):
        """Seguimiento de respaldos (2026-11-26): con solo RESPALDO_S3_BUCKET se respaldaba con la llave de archivos.
        Ahora no hay storage y el error nombra la variable que falta."""
        storages._storages.clear()
        self.addCleanup(storages._storages.clear)
        base = {"RESPALDO_S3_BUCKET": "respaldos", "S3_ACCESS_KEY_ID": "app", "S3_SECRET_ACCESS_KEY": "app"}
        casos = (
            ({}, "Falta RESPALDO_S3_ACCESS_KEY_ID y RESPALDO_S3_SECRET_ACCESS_KEY"),
            ({"RESPALDO_S3_ACCESS_KEY_ID": "propia"}, "Falta RESPALDO_S3_SECRET_ACCESS_KEY en el entorno"),
        )
        for extra, mensaje in casos:
            entorno = {**base, **extra}
            with self.subTest(mensaje), mock.patch.dict(os.environ, entorno, clear=True):
                with self.assertRaisesMessage(respaldo.ErrorDeRespaldo, mensaje):
                    respaldo.destino()


class InstantaneaTests(SimpleTestCase):
    """La sesión de psql que exporta la instantánea, con un psql falso (no hace falta Postgres)."""

    def psql_falso(self, cuerpo: str) -> Path:
        carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        ruta = carpeta / "psql"
        # signal.alarm: si el respaldo se cuelga, el psql falso se muere solo y la prueba no deja procesos vivos.
        ruta.write_text(f"#!{sys.executable}\nimport signal, sys\nsignal.alarm(20)\n{cuerpo}\n")
        ruta.chmod(0o755)
        return ruta

    def abrir(self, psql: Path, segundos: float = 10):
        """Abre la sesión en un hilo; devuelve (id de la instantánea o None, error o None, si terminó a tiempo)."""
        resultado = {}

        def correr():
            try:
                with respaldo.instantanea({}) as (_, id_instantanea):
                    resultado["id"] = id_instantanea
            except respaldo.ErrorDeRespaldo as error:
                resultado["error"] = str(error)

        with mock.patch.object(respaldo, "herramienta", return_value=str(psql)):
            hilo = threading.Thread(target=correr, daemon=True)
            hilo.start()
            hilo.join(segundos)
        return resultado.get("id"), resultado.get("error"), not hilo.is_alive()

    def test_mucho_stderr_no_cuelga_la_sesion(self):
        """Seguimiento de respaldos (2026-11-26): el stderr iba a un pipe que nadie leía; con más NOTICE de los que caben
        en el pipe, psql se detenía y el respaldo esperaba su respuesta para siempre."""
        psql = self.psql_falso(
            'sys.stderr.write("NOTICE: ruido\\n" * 20000); sys.stderr.flush()\n'
            'print("00000003-1", flush=True)\nsys.stdin.read()'
        )
        id_instantanea, error, a_tiempo = self.abrir(psql)
        self.assertTrue(a_tiempo, "la sesión de psql se colgó con el stderr lleno")
        self.assertEqual((id_instantanea, error), ("00000003-1", None))

    def test_el_error_de_psql_llega_al_mensaje(self):
        psql = self.psql_falso('sys.stderr.write("psql: error: FATAL: no existe la base «crm»\\n"); sys.exit(2)')
        id_instantanea, error, a_tiempo = self.abrir(psql)
        self.assertTrue(a_tiempo)
        self.assertIsNone(id_instantanea)
        self.assertIn("psql no exportó la instantánea", error)
        self.assertIn("FATAL: no existe la base «crm»", error)

    def test_psql_muerto_antes_de_la_primera_consulta_da_su_error(self):
        """Consejo de 0.15 (2026-11-26): si psql moría antes de leer (contraseña mala, servidor caído), el write al pipe
        roto tronaba con BrokenPipeError crudo y se perdía lo que psql dijo en stderr."""
        psql = self.psql_falso('sys.stderr.write("psql: error: FATAL: la contraseña falló\\n"); sys.exit(2)')
        real = subprocess.Popen

        def popen_que_espera(*args, **kwargs):
            proceso = real(*args, **kwargs)
            proceso.wait(timeout=10)  # psql ya murió cuando llega la primera escritura: el pipe está roto seguro
            return proceso

        with mock.patch.object(respaldo.subprocess, "Popen", side_effect=popen_que_espera):
            id_instantanea, error, a_tiempo = self.abrir(psql)
        self.assertTrue(a_tiempo)
        self.assertIsNone(id_instantanea)
        self.assertIn("FATAL: la contraseña falló", error or "")

    def test_psql_muerto_a_media_sesion_da_su_error(self):
        psql = self.psql_falso('sys.stderr.write("FATAL: terminating connection\\n"); sys.exit(2)')
        with tempfile.TemporaryFile("w+", encoding="utf-8") as errores:
            proceso = subprocess.Popen(
                [str(psql)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errores, text=True
            )
            proceso.errores = errores
            proceso.wait(timeout=10)
            try:
                with self.assertRaisesMessage(respaldo.ErrorDeRespaldo, "FATAL: terminating connection"):
                    respaldo._consultar(proceso, "SHOW server_version;")
            finally:
                proceso.kill()
                proceso.communicate()


class AvisarTests(SimpleTestCase):
    """Consejo de 0.15 (2026-11-26): un aviso caído no tumba el respaldo, tampoco con una URL mal escrita o una
    respuesta HTTP rota; antes solo se atrapaba OSError y, antes de migrar, eso bloqueaba el despliegue."""

    def test_url_sin_esquema_devuelve_el_motivo(self):
        motivo = respaldo.avisar("hc-ping.com/abc", "/start")
        self.assertIn("No se pudo avisar a /start", motivo or "")

    def test_respuesta_basura_devuelve_el_motivo(self):
        servidor = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(servidor.close)

        def responder_basura():
            cliente, _ = servidor.accept()
            with cliente:
                cliente.recv(65536)
                cliente.sendall(b"esto no es HTTP\r\n\r\n")

        threading.Thread(target=responder_basura, daemon=True).start()
        motivo = respaldo.avisar(f"http://127.0.0.1:{servidor.getsockname()[1]}/ping/abc")
        self.assertIn("No se pudo avisar a la URL de éxito", motivo or "")


@unittest.skipUnless(HAY_TODO, MOTIVO)
class RespaldarBaseTests(TransactionTestCase):
    def setUp(self):
        storages._storages.clear()
        self.addCleanup(storages._storages.clear)
        self.carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.carpeta, ignore_errors=True)
        self.privada, self.publica = generar_llave(self.carpeta, "uno")
        self.ping = ServidorDePing()
        self.addCleanup(self.ping.cerrar)
        entorno = mock.patch.dict(
            os.environ, {"RESPALDO_AGE_DESTINATARIOS": self.publica, "RESPALDO_PING_URL": self.ping.url}
        )
        entorno.start()
        self.addCleanup(entorno.stop)
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE respaldo_prueba (id serial PRIMARY KEY, nota text)")
            cursor.execute("INSERT INTO respaldo_prueba (nota) VALUES ('a'), ('b'), ('c')")
        self.addCleanup(self.borrar_tabla)

    def borrar_tabla(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS respaldo_prueba")

    def respaldar(self):
        salida, error = io.StringIO(), io.StringIO()
        call_command("respaldar_base", stdout=salida, stderr=error)
        return salida.getvalue()

    def objetos(self):
        _, archivos = storages["respaldos"].listdir("respaldos")
        return sorted(archivos)

    def descifrar(self, nombre: str, privada: Path | None = None) -> Path:
        destino = self.carpeta / "descifrado.dump"
        with storages["respaldos"].open(f"respaldos/{nombre}", "rb") as remoto:
            cifrado = remoto.read()
        resultado = subprocess.run(
            ["age", "-d", "-i", str(privada or self.privada), "-o", str(destino)],
            input=cifrado,
            capture_output=True,
            check=False,
        )
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        return destino

    @override_settings(STORAGES=storages_con())
    def test_sube_cifrado_se_descifra_y_pg_restore_lo_lee(self):
        salida = self.respaldar()

        dump, manifiesto = self.objetos()
        base = connection.settings_dict["NAME"]
        self.assertRegex(dump, rf"^{base}-\d{{8}}T\d{{6}}Z\.dump\.age$")
        self.assertEqual(manifiesto, dump.removesuffix(".dump.age") + ".json")
        with storages["respaldos"].open(f"respaldos/{dump}", "rb") as remoto:
            cifrado = remoto.read()
        self.assertFalse(cifrado.startswith(b"PGDMP"), "el volcado subió en claro")
        self.assertNotIn(b"respaldo_prueba", cifrado)

        datos = json.loads(storages["respaldos"].open(f"respaldos/{manifiesto}").read())
        self.assertEqual(datos["tamano"], len(cifrado))
        self.assertEqual(datos["sha256"], hashlib.sha256(cifrado).hexdigest())
        self.assertEqual(datos["base"], base)
        self.assertTrue(datos["postgres"].startswith("17"), datos["postgres"])
        self.assertIsInstance(datos["extensiones"], list)
        self.assertIn("plpgsql", [e["nombre"] for e in datos["extensiones"]])
        self.assertEqual(datos["tablas"]["public.respaldo_prueba"], 3)
        self.assertIn("Respaldo cifrado subido", salida)

        descifrado = self.descifrar(dump)
        listado = subprocess.run(["pg_restore", "--list", str(descifrado)], capture_output=True, text=True, check=True)
        self.assertIn("respaldo_prueba", listado.stdout)

    @override_settings(STORAGES=storages_con())
    def test_varios_destinatarios_cada_uno_descifra(self):
        otra, publica_otra = generar_llave(self.carpeta, "dos")
        with mock.patch.dict(os.environ, {"RESPALDO_AGE_DESTINATARIOS": f"{self.publica},{publica_otra}"}):
            self.respaldar()
        dump = self.objetos()[0]
        for privada in (self.privada, otra):
            self.assertTrue(self.descifrar(dump, privada).stat().st_size > 0)

    @override_settings(STORAGES=storages_con())
    def test_avisa_start_y_exito_en_ese_orden_con_el_archivo_ya_subido(self):
        self.respaldar()
        self.assertEqual(self.ping.rutas, ["/start", "/"])
        self.assertIn("Respaldo cifrado subido", self.ping.llamadas[-1][2])
        self.assertEqual(len(self.objetos()), 2)

    @override_settings(STORAGES=storages_con())
    def test_los_conteos_son_los_de_la_instantanea_del_volcado(self):
        """Una fila escrita después de abrir la instantánea no entra al volcado ni al manifiesto."""
        real = respaldo.volcar

        def con_escritura_en_medio(*args, **kwargs):
            with connection.cursor() as cursor:
                cursor.execute("INSERT INTO respaldo_prueba (nota) VALUES ('tarde')")
            return real(*args, **kwargs)

        with mock.patch.object(respaldo, "volcar", side_effect=con_escritura_en_medio):
            self.respaldar()
        dump, manifiesto = self.objetos()
        self.assertEqual(
            json.loads(storages["respaldos"].open(f"respaldos/{manifiesto}").read())["tablas"][
                "public.respaldo_prueba"
            ],
            3,
        )
        datos = subprocess.run(
            ["pg_restore", "-a", "-t", "respaldo_prueba", "-f", "-", str(self.descifrar(dump))],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        copia = datos.split("COPY public.respaldo_prueba", 1)[1].split("\n", 1)[1].split("\\.", 1)[0]
        filas = copia.split()
        self.assertEqual(len(filas), 3 * 2)  # id y nota por fila
        self.assertNotIn("tarde", datos)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM respaldo_prueba")
            self.assertEqual(cursor.fetchone()[0], 4)

    @override_settings(STORAGES={"default": {"BACKEND": "django.core.files.storage.InMemoryStorage"}})
    def test_sin_el_storage_respaldos_falla_y_no_usa_default(self):
        with self.assertRaisesMessage(CommandError, "No hay storage «respaldos»"):
            self.respaldar()
        self.assertEqual(storages["default"].listdir("")[1], [])
        self.assertEqual(self.ping.rutas, ["/start", "/fail"])
        self.assertIn("respaldos", self.ping.llamadas[-1][2])

    @override_settings(STORAGES=storages_con("django.core.files.storage.FileSystemStorage"))
    def test_un_storage_en_disco_no_cuenta(self):
        with self.assertRaisesMessage(CommandError, "es el disco local"):
            self.respaldar()
        self.assertEqual(self.ping.rutas, ["/start", "/fail"])

    @override_settings(STORAGES=storages_con())
    def test_sin_destinatarios_no_sube_nada_ni_avisa_exito(self):
        with mock.patch.dict(os.environ, {"RESPALDO_AGE_DESTINATARIOS": ""}):
            with self.assertRaisesMessage(CommandError, "Falta RESPALDO_AGE_DESTINATARIOS"):
                self.respaldar()
        self.assertEqual(self.objetos() if storages["respaldos"].exists("respaldos") else [], [])
        self.assertEqual(self.ping.rutas, ["/start", "/fail"])

    @override_settings(STORAGES=storages_con("tests.test_respaldo.SinBorrar"))
    def test_nada_se_borra_nunca(self):
        viejo = respaldo.nombre_de_respaldo(
            "respaldos/", connection.settings_dict["NAME"], datetime(2020, 1, 1, tzinfo=UTC)
        )
        storages["respaldos"].save(viejo, io.BytesIO(b"viejo"))
        self.respaldar()
        self.assertTrue(storages["respaldos"].exists(viejo))
        self.assertEqual(len(self.objetos()), 3)
        self.assertFalse(hasattr(respaldo, "rotar") or hasattr(respaldo, "probar_restauracion"))

    @override_settings(STORAGES=storages_con())
    def test_un_fallo_manda_fail_con_el_motivo_y_no_el_exito(self):
        malo = {**respaldo.parametros_pg(connection.settings_dict), "PGDATABASE": "no_existe_respaldo"}
        with mock.patch.object(respaldo, "parametros_pg", return_value=malo):
            with self.assertRaisesMessage(CommandError, "no_existe_respaldo"):
                self.respaldar()
        self.assertEqual(self.ping.rutas, ["/start", "/fail"])
        self.assertIn("no_existe_respaldo", self.ping.llamadas[-1][2])
        self.assertLess(len(self.ping.llamadas[-1][2]), 1000)
        self.assertFalse(storages["respaldos"].exists("respaldos"))

    @override_settings(STORAGES=storages_con())
    def test_un_volcado_que_pg_restore_no_lee_no_se_sube(self):
        def volcado_roto(entorno, ruta, *args, **kwargs):
            ruta.write_bytes(b"PGDMP basura truncada")

        with mock.patch.object(respaldo, "volcar", side_effect=volcado_roto):
            with self.assertRaisesMessage(CommandError, "pg_restore"):
                self.respaldar()
        self.assertEqual(self.ping.rutas, ["/start", "/fail"])
        self.assertFalse(storages["respaldos"].exists("respaldos"))

    @override_settings(STORAGES=storages_con("tests.test_respaldo.TamanoMentiroso"))
    def test_una_subida_incompleta_no_avisa_exito(self):
        with self.assertRaisesMessage(CommandError, "bytes de"):
            self.respaldar()
        self.assertIn(".dump.age", self.ping.llamadas[-1][2])
        self.assertEqual(self.ping.rutas, ["/start", "/fail"])

    @override_settings(STORAGES=storages_con("tests.test_respaldo.ManifiestoMentiroso"))
    def test_un_manifiesto_incompleto_no_avisa_exito(self):
        """docs/respaldos.md, arreglo 5: el ping de éxito solo tras verificar lo subido."""
        with self.assertRaisesMessage(CommandError, "incompleto el manifiesto"):
            self.respaldar()
        self.assertEqual(self.ping.rutas, ["/start", "/fail"])

    @override_settings(STORAGES=storages_con())
    def test_un_aviso_caido_no_tumba_el_respaldo(self):
        self.ping.cerrar()
        with mock.patch.dict(os.environ, {"RESPALDO_PING_URL": "http://127.0.0.1:9/ping/x"}):
            self.respaldar()
        self.assertEqual(len(self.objetos()), 2)

    @override_settings(STORAGES=storages_con())
    def test_la_instantanea_aguanta_timeouts_cortos_del_servidor(self):
        """Consejo de 0.15 (2026-11-26): con idle_in_transaction_session_timeout en la base, Postgres mataba la sesión
        de la instantánea mientras pg_dump corría, y el manifiesto fallaba. Un pg_dump falso tarda más que el timeout."""
        base = connection.ops.quote_name(connection.settings_dict["NAME"])
        with connection.cursor() as cursor:
            cursor.execute(f"ALTER DATABASE {base} SET idle_in_transaction_session_timeout = '1s'")
            cursor.execute(f"ALTER DATABASE {base} SET statement_timeout = '1s'")
        self.addCleanup(self.quitar_timeouts, base)
        carpeta = self.carpeta / "bin"
        carpeta.mkdir()
        lento = carpeta / "pg_dump"
        lento.write_text(f'#!/bin/sh\nsleep 3\nexec {shutil.which("pg_dump")} "$@"\n')
        lento.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{carpeta}{os.pathsep}{os.environ['PATH']}"}):
            self.respaldar()
        self.assertEqual(len(self.objetos()), 2)
        self.assertEqual(self.ping.rutas, ["/start", "/"])

    @override_settings(STORAGES=storages_con())
    def test_un_conteo_detenido_por_un_candado_vence_en_el_tope_y_avisa_fail(self):
        """Consejo final de 0.15: la sesión de la instantánea ponía statement_timeout = 0 y el cliente no tenía tope;
        un count(*) detenido por un candado colgaba el respaldo para siempre con la transacción REPEATABLE READ
        abierta. Otra sesión toma el candado después del volcado y lo suelta a los 15 s; el tope es de 1 s."""
        real = respaldo.volcar
        entorno_pg = respaldo.parametros_pg(connection.settings_dict)

        def candado_tras_volcar(*args, **kwargs):
            real(*args, **kwargs)
            candado = subprocess.Popen(
                [shutil.which("psql"), "-X", "-q", "-c",
                 "BEGIN; LOCK TABLE respaldo_prueba IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(15); COMMIT;"],
                env={**os.environ, **entorno_pg, "PGAPPNAME": "respaldo-candado"},
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )  # fmt: skip
            self.addCleanup(candado.wait)
            self.addCleanup(self.soltar_candado)
            with connection.cursor() as cursor:
                for _ in range(100):
                    cursor.execute(
                        "SELECT count(*) FROM pg_locks WHERE relation = 'respaldo_prueba'::regclass "
                        "AND mode = 'AccessExclusiveLock' AND granted"
                    )
                    if cursor.fetchone()[0]:
                        return
                    time.sleep(0.1)
            self.fail("la otra sesión no tomó el candado")

        inicio = time.monotonic()
        with (
            mock.patch.dict(os.environ, {"RESPALDO_CONSULTA_SEG": "1"}),
            mock.patch.object(respaldo, "volcar", side_effect=candado_tras_volcar),
        ):
            with self.assertRaisesMessage(CommandError, "statement timeout"):
                self.respaldar()
        self.assertLess(time.monotonic() - inicio, 12)
        self.assertEqual(self.ping.rutas, ["/start", "/fail"])
        self.assertFalse(storages["respaldos"].exists("respaldos"))

    def soltar_candado(self):
        """pg_sleep no se entera de que su cliente murió: se termina el proceso del servidor para soltar el candado."""
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = %s",
                           ["respaldo-candado"])  # fmt: skip

    def test_el_tope_de_consulta_se_valida(self):
        self.assertEqual(respaldo.tope_de_consulta({}), 1800)
        self.assertEqual(respaldo.tope_de_consulta({"RESPALDO_CONSULTA_SEG": " 30 "}), 30)
        for malo in ("0", "5m", "-1"):
            with self.subTest(malo), self.assertRaisesMessage(respaldo.ErrorDeRespaldo, "RESPALDO_CONSULTA_SEG"):
                respaldo.tope_de_consulta({"RESPALDO_CONSULTA_SEG": malo})

    def quitar_timeouts(self, base):
        with connection.cursor() as cursor:
            cursor.execute(f"ALTER DATABASE {base} RESET idle_in_transaction_session_timeout")
            cursor.execute(f"ALTER DATABASE {base} RESET statement_timeout")

    @override_settings(STORAGES=storages_con())
    def test_sin_url_de_aviso_no_avisa_a_nadie(self):
        with mock.patch.dict(os.environ, {"RESPALDO_PING_URL": ""}):
            self.respaldar()
        self.assertEqual(self.ping.llamadas, [])
        self.assertEqual(len(self.objetos()), 2)


class AntesDeMigrarTests(SimpleTestCase):
    """`respaldar_base --antes-de-migrar`, el paso que corren el entrypoint y desplegar.sh antes del migrate. El
    respaldo de verdad está probado arriba; aquí se finge para probar la decisión y la falla cerrada."""

    def setUp(self):
        entorno = mock.patch.dict(os.environ, {"RESPALDO_PING_URL": ""})
        entorno.start()
        self.addCleanup(entorno.stop)
        os.environ.pop("RESPALDO_ANTES_DE_MIGRAR", None)

    def correr(self, pendientes=True, falla=None, **entorno):
        from djangom.despliegue.management.commands import respaldar_base

        salida, error = io.StringIO(), io.StringIO()
        respaldar = mock.Mock(side_effect=falla, return_value="Respaldo cifrado subido.")
        with (
            mock.patch.dict(os.environ, entorno),
            mock.patch.object(respaldo, "migraciones_pendientes", return_value=pendientes) as consulta,
            mock.patch.object(respaldar_base.Command, "_respaldar", respaldar),
        ):
            call_command("respaldar_base", "--antes-de-migrar", stdout=salida, stderr=error)
        return respaldar.called, consulta.called, salida.getvalue() + error.getvalue()

    def test_con_pendientes_respalda(self):
        respaldo_hecho, _, texto = self.correr()
        self.assertTrue(respaldo_hecho)
        self.assertIn("respaldando la base antes de migrar", texto)

    def test_sin_pendientes_no_respalda(self):
        respaldo_hecho, _, texto = self.correr(pendientes=False)
        self.assertFalse(respaldo_hecho)
        self.assertIn("Sin migraciones pendientes", texto)

    def test_la_salida_explicita_salta_el_respaldo(self):
        respaldo_hecho, consulta, texto = self.correr(RESPALDO_ANTES_DE_MIGRAR="0")
        self.assertFalse(respaldo_hecho or consulta)
        self.assertIn("se migra sin respaldar", texto)

    def test_si_el_respaldo_falla_sale_con_error_y_dice_la_salida(self):
        for falla in (respaldo.ErrorDeRespaldo("Falta RESPALDO_AGE_DESTINATARIOS"), RuntimeError("se cayó el bucket")):
            with self.subTest(falla), self.assertRaises(CommandError) as error:
                self.correr(falla=falla)
            self.assertIn(str(falla), str(error.exception))
            self.assertIn("no se migra", str(error.exception))
            self.assertIn("RESPALDO_ANTES_DE_MIGRAR=0", str(error.exception))


class MigracionesPendientesTests(TestCase):
    databases = {"default"}

    def test_la_base_de_pruebas_no_tiene_pendientes(self):
        self.assertFalse(respaldo.migraciones_pendientes("default"))


class EntrypointTests(SimpleTestCase):
    """El entrypoint de la plantilla, con un `python` y un `gunicorn` falsos que anotan lo que se les pide. La decisión
    de respaldar (pendientes, salida explícita) la toma respaldar_base --antes-de-migrar, probado arriba."""

    PYTHON = """#!/bin/sh
echo "python $*" >> "$BITACORA"
case "$*" in
    "manage.py respaldar_base --antes-de-migrar") exit "${RESPALDO_SALIDA:-0}" ;;
esac
exit 0
"""

    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.carpeta, ignore_errors=True)
        for nombre, cuerpo in (("python", self.PYTHON), ("gunicorn", '#!/bin/sh\necho "gunicorn" >> "$BITACORA"\n')):
            ruta = self.carpeta / nombre
            ruta.write_text(cuerpo)
            ruta.chmod(ruta.stat().st_mode | stat.S_IXUSR)

    def correr(self, **entorno):
        bitacora = self.carpeta / "bitacora.txt"
        entorno = {"PATH": f"{self.carpeta}:/usr/bin:/bin", "BITACORA": str(bitacora), **entorno}
        resultado = subprocess.run(
            ["sh", str(PLANTILLAS / "entrypoint.sh")], env=entorno, capture_output=True, text=True, check=False
        )
        lineas = bitacora.read_text().splitlines() if bitacora.exists() else []
        return resultado, [linea.removeprefix("python manage.py ") for linea in lineas]

    def test_respalda_antes_de_migrar(self):
        resultado, pasos = self.correr()
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        self.assertEqual(
            pasos,
            [
                "python -",
                "respaldar_base --antes-de-migrar",
                "migrate --noinput",
                "verificar_produccion --sin-latencia",
                "gunicorn",
            ],
        )

    def test_si_el_respaldo_falla_no_migra_ni_arranca(self):
        resultado, pasos = self.correr(RESPALDO_SALIDA="1")
        self.assertNotEqual(resultado.returncode, 0)
        self.assertIn("respaldar_base --antes-de-migrar", pasos)
        self.assertNotIn("migrate --noinput", pasos)
        self.assertNotIn("gunicorn", pasos)
