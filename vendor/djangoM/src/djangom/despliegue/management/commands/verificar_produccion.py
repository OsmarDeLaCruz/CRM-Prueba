"""Verificación previa al arranque: lo que tiene que estar bien antes de abrir el sistema a usuarios reales.

    python manage.py verificar_produccion                 # termina con código 1 si algo falla
    python manage.py verificar_produccion --estricto      # los avisos también fallan
    python manage.py verificar_produccion --sin-latencia  # sin medir la base (p. ej. en el entrypoint)

Revisa: DEBUG apagado, `check --deploy` sin errores, que /salud/ esté enrutada (el HEALTHCHECK del Dockerfile la
pide), la conexión con la base (la vista salud_base de djangom.web), las migraciones aplicadas, que /admin/ no esté
en su ruta conocida (DJANGOM["DESPLIEGUE_ADMIN_OCULTO"], True), la CSP con su middleware y, con djangom.acciones, que
el alcance de agentes esté configurado (DJANGOM["ACCIONES_AGENTES"]): abierto solo sirve mientras se construye. Con
djangom.auditoria y su módulo de permisos, que AUDITORIA_MODELOS esté fijado; con djangom.mcp, que MCP_RECURSO lo esté
(sin él, Origin y audiencia salen del Host de la petición: con ALLOWED_HOSTS amplios abre DNS rebinding); con
META_EMBEDDED_SIGNUP encendido, que el alta de WhatsApp tenga lo que pide (apagado, no se mira). Avisa si el
alcance pone topes `por_minuto` y la caché por defecto es local al proceso: cada worker contaría aparte. Avisa si una
caché de Redis no lleva contraseña: guarda sesiones y valores en pickle (auditoría de seguridad run-1, 2026-11-15).

Mide además la latencia por consulta: cada página hace decenas de idas y vueltas a la base, así que lo que tarda una
se multiplica. En cimejal, con la base en otro proveedor a 19 ms, una página de 29 consultas llegó a p95 de 1.4 s
con carga. Más de DJANGOM["DESPLIEGUE_LATENCIA_MS"] (10) es un aviso: la base debería vivir junto a la app.
"""

import statistics
import time

from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError, SystemCheckError
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import RequestFactory
from django.urls import NoReverseMatch, Resolver404, resolve, reverse

from djangom.conf import ajuste
from djangom.web.vistas import salud_base

MIDDLEWARE_CSP = "django.middleware.csp.ContentSecurityPolicyMiddleware"
# Llaves requeridas que ya tienen su revisión propia aquí, con falla y mensaje a la medida: no se repiten como aviso.
CUBIERTAS = {"ACCIONES_AGENTES", "AUDITORIA_MODELOS", "MCP_RECURSO"}


class Command(BaseCommand):
    help = "Revisa que el sistema esté listo para producción; termina con error si algo falla."

    def add_arguments(self, parser):
        parser.add_argument("--estricto", action="store_true", help="Los avisos también hacen fallar la verificación.")
        parser.add_argument("--sin-latencia", action="store_true", help="No mide la latencia por consulta.")
        parser.add_argument("--consultas", type=int, default=20, help="Consultas para medir la latencia (20).")

    def handle(self, *args, **opciones):
        self.fallas: list[str] = []
        self.avisos: list[str] = []
        alias = DEFAULT_DB_ALIAS
        self._debug()
        self._check_deploy()
        self._salud()
        if self._conexion(alias):
            self._migraciones(alias)
            if not opciones["sin_latencia"]:
                self._latencia(alias, max(opciones["consultas"], 1))
        self._admin()
        self._csp()
        self._redis()
        self._agentes()
        self._auditoria()
        self._mcp()
        self._embedded_signup()
        self._requisitos()

        resumen = f"{len(self.fallas)} fallas, {len(self.avisos)} avisos."
        if self.fallas or (opciones["estricto"] and self.avisos):
            raise CommandError(f"El sistema no está listo para producción: {resumen}")
        self.stdout.write(self.style.SUCCESS(f"Listo para producción: {resumen}"))

    def _requisitos(self) -> None:
        """Lo que cada app de djangom declara en su AppConfig (djangom.despliegue.requisitos), como aviso."""
        from djangom.despliegue import requisitos

        faltan = [f for f in requisitos.faltantes() if f.nombre not in CUBIERTAS]
        for f in faltan:
            if f.tipo == "llave":
                self._aviso(f"{f.app}: falta DJANGOM['{f.nombre}'] ({f.motivo})")
            else:
                self._aviso(f"{f.app}: {f.nombre} no está en MIDDLEWARE.")
        if not faltan:
            self._ok("Llaves y middleware que piden las apps de djangom (djangom_check).")

    def _ok(self, texto: str) -> None:
        self.stdout.write(f"[ok]    {texto}")

    def _falla(self, texto: str) -> None:
        self.fallas.append(texto)
        self.stdout.write(self.style.ERROR(f"[falla] {texto}"))

    def _aviso(self, texto: str) -> None:
        self.avisos.append(texto)
        self.stdout.write(self.style.WARNING(f"[aviso] {texto}"))

    def _debug(self) -> None:
        if settings.DEBUG:
            self._falla("DEBUG está encendido: quita DEBUG=1 del entorno.")
        else:
            self._ok("DEBUG apagado.")

    def _check_deploy(self) -> None:
        try:
            call_command("check", deploy=True, fail_level="ERROR", stdout=self.stdout, stderr=self.stderr)
        except SystemCheckError as error:
            self.stderr.write(str(error))
            self._falla("check --deploy encontró errores (arriba).")
        else:
            self._ok("check --deploy sin errores (sus advertencias, si hay, van arriba).")

    def _salud(self) -> None:
        try:
            ruta = reverse("salud")
        except NoReverseMatch:
            self._falla('Falta /salud/: agrega path("", include("djangom.web.urls")) a las urls del proyecto.')
            return
        self._ok(f"Ruta de salud en {ruta}.")

    def _conexion(self, alias: str) -> bool:
        # La vista de salud de djangom.web hace la ida y vuelta; aquí se llama directo, sin middleware ni host.
        respuesta = salud_base(RequestFactory().get("/salud/base/"))
        if respuesta.status_code != 200:
            self._falla(f"Sin conexión con la base «{alias}»: revisa DATABASE_URL y que la base esté arriba.")
            return False
        self._ok(f"Conexión con la base «{alias}».")
        return True

    def _migraciones(self, alias: str) -> None:
        try:
            ejecutor = MigrationExecutor(connections[alias])
            pendientes = ejecutor.migration_plan(ejecutor.loader.graph.leaf_nodes())
        except DatabaseError as error:
            self._falla(f"No se pudieron leer las migraciones: {error}")
            return
        if pendientes:
            nombres = ", ".join(f"{m.app_label}.{m.name}" for m, _ in pendientes[:5])
            self._falla(f"{len(pendientes)} migraciones sin aplicar ({nombres}…): corre migrate.")
        else:
            self._ok("Migraciones aplicadas.")

    def _latencia(self, alias: str, consultas: int) -> None:
        limite = ajuste("DESPLIEGUE_LATENCIA_MS", 10)
        tiempos = []
        with connections[alias].cursor() as cursor:
            cursor.execute("SELECT 1")  # la primera abre la conexión: no cuenta
            for _ in range(consultas):
                inicio = time.perf_counter()
                cursor.execute("SELECT 1")
                cursor.fetchone()
                tiempos.append((time.perf_counter() - inicio) * 1000)
        mediana = statistics.median(tiempos)
        texto = (
            f"Latencia por consulta: mediana {mediana:.1f} ms, máxima {max(tiempos):.1f} ms ({consultas} consultas)."
        )
        if mediana > limite:
            self._aviso(
                f"{texto} Pasa de {limite} ms: una página de 30 consultas tarda {mediana * 30 / 1000:.1f} s solo en "
                "esperar a la base. Lleva la base junto a la app (mismo VPS o misma región)."
            )
        else:
            self._ok(texto)

    def _admin(self) -> None:
        if not ajuste("DESPLIEGUE_ADMIN_OCULTO", True):
            return
        for ruta in ("/admin/", "/admin/login/"):
            try:
                coincidencia = resolve(ruta)
            except Resolver404:
                continue
            if "admin" in coincidencia.namespaces or coincidencia.func.__module__.startswith("django.contrib.admin"):
                self._falla(
                    f"El admin de Django responde en {ruta}, una ruta que todo bot prueba: no lo montes en producción, "
                    "móntalo en una ruta propia o ábrelo solo por túnel SSH (DJANGOM['DESPLIEGUE_ADMIN_OCULTO'])."
                )
                return
        self._ok("El admin no está en /admin/.")

    def _redis(self) -> None:
        """Redis guarda las sesiones (cached_db) y valores en pickle: sin contraseña, cualquier proceso del servidor
        que llegue al puerto puede plantar una sesión o un valor que la app deserializa. Aviso y no falla, para que un
        despliegue anterior siga arrancando; desplegar.sh de VPS genera la clave (REDIS_PASSWORD)."""
        from urllib.parse import urlsplit

        for nombre, cache in settings.CACHES.items():
            if not cache.get("BACKEND", "").endswith("redis.RedisCache") or cache.get("OPTIONS", {}).get("password"):
                continue
            ubicaciones = cache.get("LOCATION", "")
            ubicaciones = ubicaciones.split(",") if isinstance(ubicaciones, str) else ubicaciones
            if any(not urlsplit(u.strip()).password for u in ubicaciones):
                self._aviso(
                    f"Redis sin contraseña en la caché «{nombre}»: guarda sesiones y valores en pickle y cualquier "
                    "proceso del servidor podría escribirlos. Fija REDIS_PASSWORD (y --requirepass en Redis)."
                )

    def _agentes(self) -> None:
        if not apps.is_installed("djangom.acciones"):
            return
        from djangom.acciones import alcance

        if alcance.abierto():
            self._falla("Alcance de agentes abierto: fija DJANGOM['ACCIONES_AGENTES'] (qué pueden ver y mover).")
        else:
            self._ok("Alcance de agentes configurado (DJANGOM['ACCIONES_AGENTES']).")
        self._tasa()
        self._tokens()

    def _tasa(self) -> None:
        """El tope `por_minuto` cuenta en la caché por defecto; con una por proceso, cada worker de gunicorn lleva su
        propia cuenta y el tope real se multiplica por el número de workers (con DummyCache no cuenta nada)."""
        from djangom.acciones import alcance

        cfg = alcance.configuracion() or {}
        capas = [cfg, *cfg.get("por_via", {}).values()]
        capas += [capa["contaminado"] for capa in list(capas) if "contaminado" in capa]
        if not any("por_minuto" in tope for capa in capas for tope in capa.get("topes", {}).values()):
            return
        motor = settings.CACHES.get("default", {}).get("BACKEND", "")
        if motor.endswith(("locmem.LocMemCache", "dummy.DummyCache")):
            self._aviso(
                f"El alcance pone topes por_minuto y la caché por defecto es {motor.rsplit('.', 1)[-1]}: cada worker "
                "cuenta aparte. Usa una caché compartida (djangom.despliegue.cache con REDIS_URL)."
            )

    def _tokens(self) -> None:
        """Un token vigente sin caducidad razonable no debería existir (crear_token la exige): falla. Uno con alcance
        más amplio que el global no da permisos de más, porque se intersecta, pero es un token mal pensado: aviso."""
        from datetime import timedelta

        from django.utils import timezone

        from djangom.acciones import alcance, tokens
        from djangom.acciones.models import Token

        try:
            vigentes = list(Token.objects.filter(revocado_en__isnull=True, caduca_en__gt=timezone.now()))
        except DatabaseError:
            return  # sin la tabla: ya lo marcó la revisión de migraciones
        tope = timezone.now() + timedelta(days=tokens.dias_max() + 1)
        sin_caducidad = [t for t in vigentes if t.caduca_en is None or t.caduca_en > tope]
        if sin_caducidad:
            nombres = ", ".join(str(t) for t in sin_caducidad[:5])
            self._falla(
                f"{len(sin_caducidad)} tokens de agente sin caducidad o con caducidad de más de "
                f"{tokens.dias_max()} días ({nombres}): revócalos y crea otros."
            )
        for token in vigentes:
            if token.alcance and (sobra := alcance.mas_amplio(token.alcance)):
                self._aviso(f"El token {token} pide más que el alcance global ({'; '.join(sobra)}).")
        if vigentes and not sin_caducidad:
            self._ok(f"{len(vigentes)} tokens de agente vigentes, todos con caducidad.")

    def _auditoria(self) -> None:
        """Sin AUDITORIA_MODELOS, auditoria.historial lee el historial de cualquier modelo que un rol con «auditoria.ver»
        alcance por fila: el de pagos o el de usuarios, aunque su rol no vea ese módulo."""
        if not (apps.is_installed("djangom.auditoria") and apps.is_installed("djangom.permisos")):
            return
        from djangom import permisos

        modulo = ajuste("AUDITORIA_MODULO", "auditoria")
        if modulo not in permisos.registro.modulos:
            return
        if ajuste("AUDITORIA_MODELOS", None) is None:
            self._falla(
                f"Sin DJANGOM['AUDITORIA_MODELOS']: el historial por acción queda legible para todo rol con "
                f"«{modulo}.ver». Fija qué modelos se leen y con qué módulo ({{'app.modelo': 'modulo'}})."
            )
        else:
            self._ok("Historial de auditoría acotado (DJANGOM['AUDITORIA_MODELOS']).")

    def _mcp(self) -> None:
        if not apps.is_installed("djangom.mcp"):
            return
        self._dcr()
        if ajuste("MCP_RECURSO", ""):
            self._ok("Recurso MCP fijo (DJANGOM['MCP_RECURSO']).")
            return
        texto = (
            "Sin DJANGOM['MCP_RECURSO']: el Origin permitido y la audiencia de los tokens salen del Host de la petición; "
            "con ALLOWED_HOSTS amplios eso abre DNS rebinding, y detrás de un proxy la audiencia no cuadra. Fíjala con "
            "la URL pública del MCP (https://…/mcp)."
        )
        if settings.DEBUG:
            self._aviso(texto)
        else:
            self._falla(texto)

    def _embedded_signup(self) -> None:
        if not (apps.is_installed("djangom.meta") and ajuste("META_EMBEDDED_SIGNUP", False)):
            return
        from djangom.meta import alta

        faltan = alta.problemas()
        for texto in faltan:
            self._falla(f"Alta de WhatsApp: {texto}")
        if not faltan:
            self._ok("Alta de WhatsApp configurada; que la app sea Tech Provider solo lo sabe Meta.")

    def _dcr(self) -> None:
        """El registro dinámico de clientes es anónimo: abierto sin tope, cualquiera escribe Applications sin límite."""
        oauth = getattr(settings, "OAUTH2_PROVIDER", {}) or {}
        clases = tuple(oauth.get("DCR_REGISTRATION_PERMISSION_CLASSES", ()))
        if oauth.get("DCR_ENABLED") and "oauth2_provider.dcr.AllowAllDCRPermission" in clases:
            self._aviso(
                "El registro dinámico de clientes OAuth (DCR) está abierto sin tope: usa "
                "djangom.mcp.dcr.RegistroConTope (lo pone oauth2_provider() de djangom.mcp.ajustes) o apágalo."
            )

    def _csp(self) -> None:
        politica = getattr(settings, "SECURE_CSP", {}) or getattr(settings, "SECURE_CSP_REPORT_ONLY", {})
        if not politica:
            self._aviso("Sin CSP: usa djangom.despliegue.seguridad (CSP=reporte o aplicar).")
        elif MIDDLEWARE_CSP not in settings.MIDDLEWARE:
            self._falla(f"Hay CSP en los settings pero falta {MIDDLEWARE_CSP} en MIDDLEWARE: no se manda.")
        elif not getattr(settings, "SECURE_CSP", {}):
            self._aviso("La CSP está solo en modo reporte: revisa la consola del navegador y pasa a CSP=aplicar.")
        else:
            self._ok("CSP aplicada.")
