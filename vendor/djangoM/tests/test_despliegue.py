"""djangom.despliegue: settings de producción desde el entorno, plantillas, verificar_produccion y respaldar_base.

Hallazgos de origen: cimejal y Creativo arrancaban con valores de desarrollo si faltaba una variable (SQLite efímera
dentro del contenedor, healthcheck sano con 400 en el dominio); el pool que a la primera conexión muerta se vacía y
se rinde a los 5 s (cimejal); SQLite con IMMEDIATE (Creativo H01); /salud/ exenta de HTTPS (cimejal R19); el S3 de
Supabase sin checksums CRC32 (cimejal); la latencia por consulta de 19 ms con p95 de 1.4 s, /admin/ expuesto y los
respaldos pendientes (cimejal, docs/DESPLIEGUE.md y PROJECT_STATUS.md). Las de respaldar_base: tests/test_respaldo.py.
"""

import io
import logging
import stat
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.http import HttpResponse
from django.test import SimpleTestCase, TestCase, override_settings

from djangom.despliegue import ajustes as mod_ajustes
from djangom.despliegue import almacenamiento, axes, base_de_datos, registro, respaldo, seguridad
from djangom.despliegue.entorno import booleano
from djangom.despliegue.formatos import FormatoJSON
from djangom.despliegue.management.commands import djangom_desplegar_plantillas
from djangom.web.pool import verificar_conexion

PROD = {"SECRET_KEY": "x" * 50, "DOMINIO": "crm.ejemplo.mx", "DATABASE_URL": "postgres://u:c@db:5432/crm"}
S3 = {
    "S3_BUCKET": "archivos",
    "S3_ENDPOINT_URL": "https://cuenta.r2.example.com",
    "S3_ACCESS_KEY_ID": "llave",
    "S3_SECRET_ACCESS_KEY": "secreto",
}


def instalados(*modulos):
    """Simula qué dependencias opcionales están instaladas."""
    return mock.patch.object(mod_ajustes, "_instalado", side_effect=lambda nombre: nombre in modulos)


class EntornoTests(SimpleTestCase):
    def test_booleano_vacio_es_el_defecto(self):
        """`SECURE_SSL_REDIRECT=` sin valor en Coolify no apaga HTTPS."""
        self.assertTrue(booleano({"X": ""}, "X", True))
        self.assertFalse(booleano({"X": "0"}, "X", True))
        self.assertTrue(booleano({"X": "Sí"}, "X", False))
        with self.assertRaisesMessage(ImproperlyConfigured, "X='quizá'"):
            booleano({"X": "quizá"}, "X")


class BaseDeDatosTests(SimpleTestCase):
    def test_produccion_sin_database_url_no_arranca(self):
        """cimejal: sin DATABASE_URL arrancaba con una SQLite efímera dentro del contenedor."""
        with self.assertRaisesMessage(ImproperlyConfigured, "Falta DATABASE_URL"):
            base_de_datos({"SECRET_KEY": "x"})

    def test_local_es_sqlite_con_immediate(self):
        """Creativo H01: djangom.folios necesita que la transacción tome el candado de escritura al empezar."""
        with instalados():
            config = base_de_datos({"DEBUG": "1"}, "/proyecto")["default"]
        self.assertEqual(config["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(config["NAME"], "/proyecto/db.sqlite3")
        self.assertEqual(config["OPTIONS"], {"transaction_mode": "IMMEDIATE"})

    def test_sqlite_explicita_en_produccion(self):
        with instalados():
            config = base_de_datos({"DATABASE_URL": "sqlite:///:memory:"})["default"]
        self.assertEqual(config["NAME"], ":memory:")
        self.assertEqual(config["OPTIONS"]["transaction_mode"], "IMMEDIATE")

    def test_postgres_con_pool_verificado(self):
        """cimejal: el check vacía el pool a la primera muerta y los reintentos se rinden a los 5 s."""
        env = {**PROD, "DATABASE_URL": "postgres://usu%40rio:cl%2Fave@db:5433/crm?sslmode=require", "DB_POOL_MAX": "6"}
        with instalados():
            config = base_de_datos(env)["default"]
        self.assertEqual(
            {k: config[k] for k in ("ENGINE", "NAME", "USER", "PASSWORD", "HOST", "PORT")},
            {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": "crm",
                "USER": "usu@rio",
                "PASSWORD": "cl/ave",
                "HOST": "db",
                "PORT": "5433",
            },
        )
        self.assertEqual((config["CONN_MAX_AGE"], config["CONN_HEALTH_CHECKS"]), (0, True))
        self.assertEqual(config["OPTIONS"]["sslmode"], "require")
        pool = config["OPTIONS"]["pool"]
        self.assertIs(pool["check"], verificar_conexion)
        self.assertEqual((pool["min_size"], pool["max_size"], pool["timeout"], pool["reconnect_timeout"]), (1, 6, 5, 5))

    def test_pool_una_conexion_por_hilo(self):
        """Banco de carga (2026-10-31): con 4 conexiones y 8 hilos, bajo carga los hilos sobrantes fallaban con 500."""
        with instalados():
            pool = base_de_datos(PROD)["default"]["OPTIONS"]["pool"]
            hilos = base_de_datos({**PROD, "GUNICORN_THREADS": "12"})["default"]["OPTIONS"]["pool"]
        self.assertEqual((pool["max_size"], hilos["max_size"]), (8, 12))

    def test_postgres_sin_pool(self):
        with instalados():
            config = base_de_datos({**PROD, "DB_POOL": "0"})["default"]
        self.assertNotIn("pool", config["OPTIONS"])
        self.assertEqual(config["CONN_MAX_AGE"], 600)

    def test_esquema_desconocido(self):
        with instalados(), self.assertRaisesMessage(ImproperlyConfigured, "mysql"):
            base_de_datos({**PROD, "DATABASE_URL": "mysql://u:c@db/crm"})

    def test_usa_dj_database_url_si_esta(self):
        falso = SimpleNamespace(parse=mock.Mock(return_value={"ENGINE": "django.db.backends.postgresql", "NAME": "x"}))
        with instalados("dj_database_url"), mock.patch.dict(sys.modules, {"dj_database_url": falso}):
            config = base_de_datos(PROD)["default"]
        falso.parse.assert_called_once_with(PROD["DATABASE_URL"], conn_max_age=600, conn_health_checks=True)
        self.assertIn("pool", config["OPTIONS"])

    def test_entero_mal_escrito(self):
        with instalados(), self.assertRaisesMessage(ImproperlyConfigured, "DB_POOL_MAX='cuatro'"):
            base_de_datos({**PROD, "DB_POOL_MAX": "cuatro"})


class AlmacenamientoTests(SimpleTestCase):
    def test_sin_s3_es_disco(self):
        with instalados():
            storages_ = almacenamiento({"DEBUG": "1"})
        self.assertEqual(storages_["default"]["BACKEND"], "django.core.files.storage.FileSystemStorage")
        self.assertEqual(storages_["staticfiles"]["BACKEND"], "django.contrib.staticfiles.storage.StaticFilesStorage")
        self.assertNotIn("respaldos", storages_)

    def test_whitenoise_en_produccion(self):
        with instalados("whitenoise"):
            storages_ = almacenamiento({})
        self.assertEqual(storages_["staticfiles"]["BACKEND"], "whitenoise.storage.CompressedManifestStaticFilesStorage")

    def test_s3_sin_django_storages(self):
        with instalados(), self.assertRaisesMessage(ImproperlyConfigured, "django-storages[s3]"):
            almacenamiento(S3)

    def test_s3_con_django_storages(self):
        """cimejal: bucket privado con URL firmada, por ruta, y sin los checksums que el S3 de Supabase rechaza."""
        with instalados("storages"), mock.patch.object(mod_ajustes, "_config_boto", return_value="boto"):
            opciones = almacenamiento({**S3, "S3_URL_EXPIRA": "120", "S3_PREFIJO": "media"})["default"]
        self.assertEqual(opciones["BACKEND"], "storages.backends.s3.S3Storage")
        o = opciones["OPTIONS"]
        self.assertEqual(o["bucket_name"], "archivos")
        self.assertEqual((o["querystring_auth"], o["querystring_expire"]), (True, 120))
        self.assertEqual((o["addressing_style"], o["default_acl"], o["file_overwrite"]), ("path", None, False))
        self.assertEqual((o["location"], o["region_name"], o["client_config"]), ("media", "us-east-1", "boto"))

    def test_s3_sin_llave(self):
        env = {k: v for k, v in S3.items() if k != "S3_SECRET_ACCESS_KEY"}
        with instalados("storages"), mock.patch.object(mod_ajustes, "_config_boto"):
            with self.assertRaisesMessage(ImproperlyConfigured, "Falta S3_SECRET_ACCESS_KEY"):
                almacenamiento(env)

    def test_respaldos_heredan_endpoint_pero_no_llaves_ni_prefijo(self):
        env = {**S3, "S3_PREFIJO": "media", "RESPALDO_S3_BUCKET": "respaldos", "RESPALDO_S3_ACCESS_KEY_ID": "otra",
               "RESPALDO_S3_SECRET_ACCESS_KEY": "otro-secreto"}  # fmt: skip
        with instalados("storages"), mock.patch.object(mod_ajustes, "_config_boto"):
            o = almacenamiento(env)["respaldos"]["OPTIONS"]
        self.assertEqual((o["bucket_name"], o["access_key"], o["secret_key"]), ("respaldos", "otra", "otro-secreto"))
        self.assertEqual((o["endpoint_url"], o["location"]), (S3["S3_ENDPOINT_URL"], ""))

    def test_respaldos_sin_llave_propia_no_toman_la_de_archivos(self):
        """Seguimiento de respaldos (2026-11-26): con solo RESPALDO_S3_BUCKET, el storage `respaldos` tomaba la llave
        de S3_*, que sí puede borrar. Sin llave propia no hay storage y la app arranca igual."""
        for faltan in (
            ["RESPALDO_S3_ACCESS_KEY_ID", "RESPALDO_S3_SECRET_ACCESS_KEY"],
            ["RESPALDO_S3_SECRET_ACCESS_KEY"],
        ):
            env = {**S3, "RESPALDO_S3_BUCKET": "respaldos", "RESPALDO_S3_ACCESS_KEY_ID": "otra"}
            if "RESPALDO_S3_ACCESS_KEY_ID" in faltan:
                del env["RESPALDO_S3_ACCESS_KEY_ID"]
            with self.subTest(faltan), instalados("storages"), mock.patch.object(mod_ajustes, "_config_boto"):
                self.assertNotIn("respaldos", almacenamiento(env))
                self.assertEqual(mod_ajustes.faltan_llaves_de_respaldo(env), faltan)


class SeguridadTests(SimpleTestCase):
    def test_produccion_exige_secret_key_y_dominio(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "Falta SECRET_KEY"):
            seguridad({"DOMINIO": "crm.ejemplo.mx"})
        with self.assertRaisesMessage(ImproperlyConfigured, "Falta DOMINIO"):
            seguridad({"SECRET_KEY": "x"})
        for malo in ("localhost", "https://crm.ejemplo.mx", "crm.ejemplo.mx:8000", "127.0.0.1"):
            with self.subTest(malo), self.assertRaises(ImproperlyConfigured):
                seguridad({"SECRET_KEY": "x", "DOMINIO": malo})

    def test_produccion(self):
        """cimejal R19 y Creativo: HTTPS detrás de Traefik, solo /salud/ exenta, localhost para el HEALTHCHECK."""
        ajustes = seguridad(
            {"SECRET_KEY": "s", "ALLOWED_HOSTS": "otro.mx", "SECURE_HSTS_SECONDS": "31536000"}, "CRM.ejemplo.mx"
        )
        self.assertFalse(ajustes["DEBUG"])
        self.assertEqual(ajustes["ALLOWED_HOSTS"], ["crm.ejemplo.mx", "otro.mx", "localhost", "127.0.0.1"])
        self.assertEqual(ajustes["CSRF_TRUSTED_ORIGINS"], ["https://crm.ejemplo.mx"])
        self.assertEqual(ajustes["SECURE_PROXY_SSL_HEADER"], ("HTTP_X_FORWARDED_PROTO", "https"))
        self.assertEqual(ajustes["SECURE_REDIRECT_EXEMPT"], [r"^salud/$"])
        self.assertEqual(ajustes["SECURE_HSTS_SECONDS"], 31536000)
        for llave in ("SECURE_SSL_REDIRECT", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "TRUST_X_FORWARDED_FOR"):
            self.assertIs(ajustes[llave], True, llave)
        self.assertEqual(ajustes["X_FRAME_OPTIONS"], "DENY")

    def test_csp(self):
        base = {"SECRET_KEY": "s", "DOMINIO": "crm.ejemplo.mx", **S3}
        reporte = seguridad(base)
        self.assertNotIn("SECURE_CSP", reporte)
        politica = reporte["SECURE_CSP_REPORT_ONLY"]
        self.assertIn("https://cuenta.r2.example.com", politica["img-src"])
        self.assertEqual(politica["frame-ancestors"], ["'none'"])
        self.assertIn("SECURE_CSP", seguridad({**base, "CSP": "aplicar"}))
        apagado = seguridad({**base, "CSP": "apagado"})
        self.assertFalse({"SECURE_CSP", "SECURE_CSP_REPORT_ONLY"} & apagado.keys())
        with self.assertRaises(ImproperlyConfigured):
            seguridad({**base, "CSP": "a medias"})

    def test_local(self):
        ajustes = seguridad({"DEBUG": "1"})
        self.assertTrue(ajustes["DEBUG"])
        self.assertTrue(ajustes["SECRET_KEY"])
        self.assertEqual(ajustes["ALLOWED_HOSTS"], ["localhost", "127.0.0.1"])
        self.assertNotIn("SECURE_SSL_REDIRECT", ajustes)
        self.assertFalse(ajustes["TRUST_X_FORWARDED_FOR"])


class AxesYRegistroTests(SimpleTestCase):
    def test_axes_opcional(self):
        with instalados():
            self.assertEqual(axes({}), {})
        with instalados("axes"):
            ajustes = axes({"AXES_LIMITE": "3", "AXES_PAUSA_MIN": "30"})
        self.assertEqual(ajustes["AXES_FAILURE_LIMIT"], 3)
        self.assertEqual(ajustes["AXES_COOLOFF_TIME"], timedelta(minutes=30))
        self.assertEqual(ajustes["AXES_CLIENT_IP_CALLABLE"], "djangom.web.seguridad.ip_cliente")
        self.assertFalse(ajustes["AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT"])

    def test_registro(self):
        texto = registro({})
        self.assertEqual(texto["handlers"]["consola"]["formatter"], "texto")
        json_ = registro({"LOG_FORMATO": "json", "LOG_NIVEL": "warning"})
        self.assertEqual(json_["root"]["level"], "WARNING")
        self.assertEqual(json_["formatters"]["json"]["()"], "djangom.despliegue.formatos.FormatoJSON")
        with self.assertRaises(ImproperlyConfigured):
            registro({"LOG_FORMATO": "xml"})

    def test_formato_json(self):
        import json

        evento = logging.LogRecord("crm", logging.ERROR, __file__, 1, "falló %s", ("algo",), None)
        evento.status_code = 500
        salida = json.loads(FormatoJSON().format(evento))
        self.assertEqual((salida["nivel"], salida["logger"], salida["mensaje"]), ("ERROR", "crm", "falló algo"))
        self.assertEqual(salida["status_code"], 500)
        self.assertTrue(salida["hora"].endswith("+00:00"))


class PlantillasTests(SimpleTestCase):
    def test_copia_sin_sobrescribir(self):
        with tempfile.TemporaryDirectory() as carpeta:
            destino = Path(carpeta)
            (destino / "Dockerfile").write_text("FROM propio\n")
            salida = io.StringIO()
            call_command("djangom_desplegar_plantillas", carpeta, "--diff", stdout=salida)
            self.assertEqual((destino / "Dockerfile").read_text(), "FROM propio\n")
            self.assertIn("Ya existe, no se toca", salida.getvalue())
            self.assertIn("+FROM python:3.13-slim", salida.getvalue())
            for nombre in (".dockerignore", ".env.ejemplo", "entrypoint.sh", ".github/workflows/pruebas.yml"):
                self.assertTrue((destino / nombre).is_file(), nombre)
            self.assertTrue((destino / "entrypoint.sh").stat().st_mode & stat.S_IXUSR)
            self.assertIn("4 plantillas copiadas", salida.getvalue())

    def test_destino_inexistente(self):
        with self.assertRaisesMessage(CommandError, "no es una carpeta"):
            call_command("djangom_desplegar_plantillas", "/no/existe/aqui", stdout=io.StringIO())

    def test_entrypoint_es_sh_valido(self):
        entrypoint = djangom_desplegar_plantillas.PLANTILLAS / "entrypoint.sh"
        resultado = subprocess.run(["sh", "-n", str(entrypoint)], capture_output=True, text=True, check=False)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_workflow_de_pruebas_corre_en_postgres(self):
        """T3-01 (Creativo ad94c75, coebsa 26c54b3, cimejal 4ea33a3): bugs que solo salen en Postgres; el workflow que
        se deja al CRM corre la suite también en Postgres 17."""
        texto = (djangom_desplegar_plantillas.PLANTILLAS / "github-pruebas.yml").read_text()
        self.assertIn("image: postgres:17", texto)
        self.assertIn("base: [sqlite, postgres]", texto)
        self.assertIn("makemigrations --check", texto)

    def test_plantillas_sin_secretos(self):
        """El .env.ejemplo se versiona en el proyecto: sin valores de secretos."""
        ejemplo = (djangom_desplegar_plantillas.PLANTILLAS / "env.ejemplo").read_text()
        for variable in ("SECRET_KEY", "S3_SECRET_ACCESS_KEY", "RESPALDO_S3_SECRET_ACCESS_KEY"):
            self.assertIn(f"\n{variable}=\n", ejemplo)


CSP_OK = {
    "SECURE_CSP": {"default-src": ["'self'"]},
    # Se agrega al de las pruebas, no lo reemplaza: sin sesión, auth y mensajes, el check --deploy del admin
    # (admin.E408-E410) falla por su cuenta.
    "MIDDLEWARE": [*settings.MIDDLEWARE, "django.middleware.csp.ContentSecurityPolicyMiddleware"],
}


COMANDO = "djangom.despliegue.management.commands.verificar_produccion"


@override_settings(ROOT_URLCONF="tests.despliegue_urls", **CSP_OK)
class VerificarProduccionTests(TestCase):
    databases = {"default", "hilos"}  # check --deploy revisa los modelos contra todas las bases

    def setUp(self):
        # Las demás pruebas cambian DJANGOM entero; el alcance de agentes se prueba aparte, abajo.
        cerrado = mock.patch("djangom.acciones.alcance.abierto", return_value=False)
        cerrado.start()
        self.addCleanup(cerrado.stop)
        # Igual con la auditoría acotada: se prueba aparte, abajo.
        acotada = mock.patch(f"{COMANDO}.Command._auditoria")
        acotada.start()
        self.addCleanup(acotada.stop)
        # Igual con el recurso MCP fijo: se prueba aparte, abajo.
        mcp = mock.patch(f"{COMANDO}.Command._mcp")
        mcp.start()
        self.addCleanup(mcp.stop)

    def verificar(self, *argumentos):
        salida = io.StringIO()
        call_command("verificar_produccion", *argumentos, stdout=salida, stderr=io.StringIO())
        return salida.getvalue()

    def falla(self, texto, *argumentos):
        salida = io.StringIO()
        with self.assertRaisesMessage(CommandError, "no está listo"):
            call_command("verificar_produccion", *argumentos, stdout=salida, stderr=io.StringIO())
        self.assertIn(texto, salida.getvalue())

    def test_listo(self):
        salida = self.verificar()
        self.assertIn("Listo para producción: 0 fallas", salida)
        self.assertIn("Latencia por consulta", salida)
        self.assertIn("Migraciones aplicadas", salida)

    @override_settings(DEBUG=True)
    def test_debug_encendido(self):
        self.falla("DEBUG está encendido")

    @override_settings(ROOT_URLCONF="tests.web_urls")
    def test_admin_en_su_ruta(self):
        """cimejal: /admin/ montado sin condición en producción, una pantalla de login en ruta conocida."""
        self.falla("El admin de Django responde en /admin/")

    @override_settings(ROOT_URLCONF="tests.web_urls", DJANGOM={"DESPLIEGUE_ADMIN_OCULTO": False})
    def test_admin_permitido(self):
        self.assertIn("Listo para producción", self.verificar())

    @override_settings(ROOT_URLCONF="tests.urls")
    def test_sin_salud(self):
        self.falla("Falta /salud/")

    def test_sin_base(self):
        sin_base = mock.patch(
            "djangom.despliegue.management.commands.verificar_produccion.salud_base",
            return_value=HttpResponse("sin base", status=503),
        )
        with sin_base:
            self.falla("Sin conexión con la base")

    def test_migraciones_pendientes(self):
        pendiente = (SimpleNamespace(app_label="crm", name="0002_algo"), False)
        with mock.patch("django.db.migrations.executor.MigrationExecutor.migration_plan", return_value=[pendiente]):
            self.falla("1 migraciones sin aplicar (crm.0002_algo")

    @override_settings(DJANGOM={"DESPLIEGUE_LATENCIA_MS": -1})
    def test_latencia_alta_es_aviso(self):
        """cimejal: 19 ms por consulta dieron p95 de 1.4 s en la página de 29 consultas."""
        salida = self.verificar()
        self.assertIn("[aviso] Latencia por consulta", salida)
        self.falla("Lleva la base junto a la app", "--estricto")
        self.assertNotIn("Latencia", self.verificar("--sin-latencia"))

    @override_settings(MIDDLEWARE=[])
    def test_csp_sin_middleware(self):
        self.falla("falta django.middleware.csp.ContentSecurityPolicyMiddleware")

    @override_settings(SECURE_CSP={}, SECURE_CSP_REPORT_ONLY={})
    def test_sin_csp_es_aviso(self):
        self.assertIn("[aviso] Sin CSP", self.verificar())

    def test_alcance_de_agentes_abierto_falla(self):
        """Sin límites de fábrica mientras se construye; al entregar, el alcance de agentes es obligatorio."""
        mock.patch.stopall()
        with override_settings(DJANGOM={}):
            self.falla("Alcance de agentes abierto")
        recurso = {"MCP_RECURSO": "https://crm.ejemplo.mx/mcp", "AUDITORIA_MODELOS": {}}
        with override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], "mover": []}, **recurso}):
            self.assertIn("Alcance de agentes configurado", self.verificar())

    def test_auditoria_sin_modelos_falla(self):
        """Fase 2, pulido, 2026-10-31: sin AUDITORIA_MODELOS, auditoria.historial lee el historial de cualquier modelo
        para todo rol con «auditoria.ver»."""
        mock.patch.stopall()
        agentes = {"ACCIONES_AGENTES": {"ver": ["*"], "mover": []}, "MCP_RECURSO": "https://crm.ejemplo.mx/mcp"}
        with override_settings(DJANGOM=agentes):
            self.falla("Sin DJANGOM['AUDITORIA_MODELOS']")
        with override_settings(DJANGOM={**agentes, "AUDITORIA_MODELOS": {"app_prueba.ficha": "fichas"}}):
            self.assertIn("Historial de auditoría acotado", self.verificar())
        with override_settings(DJANGOM={**agentes, "AUDITORIA_MODULO": "otro_sin_registrar"}):
            self.assertNotIn("AUDITORIA_MODELOS", self.verificar())

    def test_mcp_sin_recurso_falla_en_produccion(self):
        """Revisión de seguridad 2026-10-31: sin MCP_RECURSO, Origin y audiencia salen del Host de la petición y con
        ALLOWED_HOSTS amplios abre DNS rebinding. Con DEBUG apagado es falla; mientras se construye, aviso."""
        mock.patch.stopall()
        acotada = mock.patch(f"{COMANDO}.Command._auditoria")
        acotada.start()
        self.addCleanup(acotada.stop)
        cfg = {"ACCIONES_AGENTES": {"ver": ["*"], "mover": []}}
        with override_settings(DJANGOM=cfg):
            self.falla("[falla] Sin DJANGOM['MCP_RECURSO']")
        with override_settings(DJANGOM=cfg, DEBUG=True):
            salida = io.StringIO()
            with self.assertRaises(CommandError):  # por DEBUG; el recurso es solo aviso
                call_command("verificar_produccion", stdout=salida, stderr=io.StringIO())
            self.assertIn("[aviso] Sin DJANGOM['MCP_RECURSO']", salida.getvalue())
        with override_settings(DJANGOM={**cfg, "MCP_RECURSO": "https://crm.ejemplo.mx/mcp"}):
            self.assertIn("Recurso MCP fijo", self.verificar())

    def test_dcr_abierto_sin_tope_es_aviso(self):
        """Consejo 2026-10-31: DCR con AllowAllDCRPermission deja a cualquiera crear Applications sin límite."""
        from djangom.mcp.ajustes import oauth2_provider

        mock.patch.stopall()
        acotada = mock.patch(f"{COMANDO}.Command._auditoria")
        acotada.start()
        self.addCleanup(acotada.stop)
        cfg = {"ACCIONES_AGENTES": {"ver": ["*"], "mover": []}, "MCP_RECURSO": "https://crm.ejemplo.mx/mcp"}
        abierto = oauth2_provider(DCR_REGISTRATION_PERMISSION_CLASSES=("oauth2_provider.dcr.AllowAllDCRPermission",))
        with override_settings(DJANGOM=cfg, OAUTH2_PROVIDER=abierto):
            self.assertIn(
                "[aviso] El registro dinámico de clientes OAuth (DCR) está abierto sin tope", self.verificar()
            )
        with override_settings(DJANGOM=cfg, OAUTH2_PROVIDER=oauth2_provider()):
            self.assertNotIn("DCR", self.verificar())

    def test_tope_por_minuto_con_cache_local_es_aviso(self):
        """Revisión de seguridad 2026-10-31: con LocMemCache cada worker cuenta su propio por_minuto."""
        tope = {"topes": {"pagos.*": {"por_minuto": 10}}}
        locmem = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
        redis = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": "redis://x"}}
        for cfg in (tope, {"por_via": {"mcp": tope}}, {"contaminado": tope}):
            with (
                self.subTest(cfg),
                override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], **cfg}}, CACHES=locmem),
            ):
                self.assertIn("[aviso] El alcance pone topes por_minuto", self.verificar())
        with override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"], **tope}}, CACHES=redis):
            self.assertNotIn("topes por_minuto", self.verificar())
        with override_settings(DJANGOM={"ACCIONES_AGENTES": {"ver": ["*"]}}, CACHES=locmem):
            self.assertNotIn("topes por_minuto", self.verificar())

    def test_redis_sin_clave_es_aviso(self):
        """Auditoría de seguridad run-1, 2026-11-15 (despliegue/vps-redis-sin-autenticacion-cache-pickle-sesiones):
        Redis guarda sesiones y valores en pickle; sin clave, otro proceso del mismo servidor puede escribirlos."""
        base = {"BACKEND": "django.core.cache.backends.redis.RedisCache"}
        sin = {"default": {**base, "LOCATION": "redis://127.0.0.1:6380/0"}}
        varias = {"default": {**base, "LOCATION": ["redis://:s3creta@a:6379/0", "redis://b:6379/0"]}}
        en_url = {"default": {**base, "LOCATION": "redis://:s3creta@127.0.0.1:6380/0"}}
        en_opciones = {"default": {**base, "LOCATION": "redis://127.0.0.1:6380/0", "OPTIONS": {"password": "x"}}}
        archivos = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
        for caches in (sin, varias):
            with self.subTest(caches), override_settings(CACHES=caches):
                salida = self.verificar()
                self.assertIn("[aviso] Redis sin contraseña", salida)
                self.assertNotIn("s3creta", salida)
        for caches in (en_url, en_opciones, archivos):
            with self.subTest(caches), override_settings(CACHES=caches):
                self.assertNotIn("Redis sin contraseña", self.verificar())


class ParametrosPgTests(SimpleTestCase):
    def test_solo_postgres(self):
        with self.assertRaisesMessage(respaldo.ErrorDeRespaldo, "es para Postgres"):
            respaldo.parametros_pg({"ENGINE": "django.db.backends.sqlite3"})
        sqlite = {"ENGINE": "django.db.backends.sqlite3"}  # la suite también corre en Postgres (DJANGOM_PG)
        with (
            mock.patch.dict(connections["default"].settings_dict, sqlite),
            self.assertRaisesMessage(CommandError, "es para Postgres"),
        ):
            call_command("respaldar_base", stdout=io.StringIO())

    def test_variables_pg(self):
        config = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "crm",
            "USER": "app",
            "PASSWORD": "c",
            "HOST": "db",
            "PORT": "",
            "OPTIONS": {"sslmode": "require", "pool": {}},
        }
        self.assertEqual(
            respaldo.parametros_pg(config),
            {"PGHOST": "db", "PGUSER": "app", "PGPASSWORD": "c", "PGDATABASE": "crm", "PGSSLMODE": "require"},
        )


class CacheTest(SimpleTestCase):
    """Banco de carga (2026-10-31): sin caché compartida cada worker tenía la suya, la de permisos no podía encenderse
    y el límite de webhooks contaba por worker."""

    def test_sin_redis_archivos_con_tope(self):
        from djangom.despliegue import cache

        ajustes = cache({"CACHE_DIR": "/tmp/x", "CACHE_MAX_ENTRADAS": "500"})
        default = ajustes["CACHES"]["default"]
        self.assertEqual(default["BACKEND"], "django.core.cache.backends.filebased.FileBasedCache")
        self.assertEqual((default["LOCATION"], default["OPTIONS"]["MAX_ENTRIES"]), ("/tmp/x", 500))
        self.assertEqual(ajustes["SESSION_ENGINE"], "django.contrib.sessions.backends.cached_db")

    def test_en_pruebas_locmem_aunque_haya_redis(self):
        """fina (2026-11-01): la caché de archivos en /tmp la compartían suites simultáneas de varios proyectos."""
        from djangom.despliegue import cache

        default = cache({"REDIS_URL": "redis://redis:6379/0", "CACHE_DIR": "/tmp/x"}, pruebas=True)["CACHES"]["default"]
        self.assertEqual(default["BACKEND"], "django.core.cache.backends.locmem.LocMemCache")
        with mock.patch("sys.argv", ["manage.py", "test"]):
            self.assertEqual(cache({})["CACHES"]["default"]["BACKEND"], "django.core.cache.backends.locmem.LocMemCache")
        with mock.patch("sys.argv", ["manage.py", "runserver"]):
            self.assertNotIn("locmem", cache({})["CACHES"]["default"]["BACKEND"])

    def test_con_redis(self):
        from djangom.despliegue import ajustes, cache

        with mock.patch.object(ajustes, "_instalado", return_value=True):
            default = cache({"REDIS_URL": "redis://redis:6379/0"})["CACHES"]["default"]
        self.assertEqual(
            default, {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": "redis://redis:6379/0"}
        )
        with mock.patch.object(ajustes, "_instalado", return_value=False), self.assertRaises(ImproperlyConfigured):
            cache({"REDIS_URL": "redis://redis:6379/0"})

    def test_con_redis_y_clave(self):
        """Auditoría de seguridad run-1, 2026-11-15 (despliegue/vps-redis-sin-autenticacion-cache-pickle-sesiones):
        REDIS_PASSWORD entra en la URL; una URL que ya trae clave se respeta y sin REDIS_PASSWORD queda igual."""
        from djangom.despliegue import ajustes, cache

        with mock.patch.object(ajustes, "_instalado", return_value=True):
            url = lambda env: cache(env)["CACHES"]["default"]["LOCATION"]  # noqa: E731
            base = "redis://127.0.0.1:6380/0"
            self.assertEqual(url({"REDIS_URL": base, "REDIS_PASSWORD": "abc"}), "redis://:abc@127.0.0.1:6380/0")
            self.assertEqual(url({"REDIS_URL": base, "REDIS_PASSWORD": "a/b@c"}), "redis://:a%2Fb%40c@127.0.0.1:6380/0")
            self.assertEqual(url({"REDIS_URL": "redis://:otra@h:1/0", "REDIS_PASSWORD": "abc"}), "redis://:otra@h:1/0")
            self.assertEqual(url({"REDIS_URL": base, "REDIS_PASSWORD": " "}), base)
            self.assertEqual(url({"REDIS_URL": base}), base)

    def test_prefijo_por_proyecto(self):
        """Consejo (2026-10-31): dos CRM en el mismo Redis de Coolify compartían llaves (permisos del usuario 1 de otro)."""
        from djangom.despliegue import ajustes, cache

        with mock.patch.object(ajustes, "_instalado", return_value=True):
            redis = {"REDIS_URL": "redis://redis:6379/0"}
            self.assertEqual(
                cache({**redis, "DOMINIO": "CRM.Ejemplo.mx"})["CACHES"]["default"]["KEY_PREFIX"], "crm.ejemplo.mx"
            )
            self.assertEqual(
                cache({**redis, "DOMINIO": "a.mx", "CACHE_PREFIJO": "gardenia"})["CACHES"]["default"]["KEY_PREFIX"],
                "gardenia",
            )
