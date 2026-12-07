"""Funciones que el settings.py de un CRM llama para armar su configuración de producción desde el entorno.

Cada una recibe el entorno (`os.environ`) y devuelve el valor de un setting o un dict de settings; ninguna lee
django.conf.settings, así que se pueden llamar al cargar los settings. Las dependencias opcionales (dj-database-url,
django-storages, whitenoise, django-axes) se detectan instaladas; ninguna es dependencia de djangoM.
"""

import importlib.util
import os
import sys
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlsplit, urlunsplit

from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP

from .entorno import booleano, entero, es_host_local, es_produccion, lista, obligatoria

POSTGRES = "django.db.backends.postgresql"
SQLITE = "django.db.backends.sqlite3"
S3 = "storages.backends.s3.S3Storage"
# Hosts del HEALTHCHECK del contenedor, que entra por loopback con «Host: localhost» (Creativo). Desde fuera no abren
# nada: Traefik solo enruta el dominio.
HOSTS_DE_SALUD = ["localhost", "127.0.0.1"]


def _instalado(modulo: str) -> bool:
    return importlib.util.find_spec(modulo) is not None


# --- Base de datos ---------------------------------------------------------------------------------


def _parsear_url(url: str) -> dict:
    """Lo que hace dj_database_url.parse para Postgres y SQLite, cuando el proyecto no lo instala."""
    partes = urlsplit(url)
    esquema = partes.scheme.lower()
    if esquema == "sqlite":
        ruta = partes.path[1:] if partes.path.startswith("/") else partes.path
        return {"ENGINE": SQLITE, "NAME": unquote(ruta) or ":memory:"}
    if esquema in {"postgres", "postgresql", "pgsql"}:
        return {
            "ENGINE": POSTGRES,
            "NAME": unquote(partes.path[1:]),
            "USER": unquote(partes.username or ""),
            "PASSWORD": unquote(partes.password or ""),
            "HOST": unquote(partes.hostname or ""),
            "PORT": str(partes.port or ""),
            "OPTIONS": dict(parse_qsl(partes.query)),
        }
    raise ImproperlyConfigured(f"DATABASE_URL con esquema «{esquema}»: solo se aceptan postgres:// y sqlite://.")


def base_de_datos(env: Mapping[str, str] = os.environ, base_dir: Path | str | None = None) -> dict:
    """DATABASES desde DATABASE_URL (obligatoria en producción; en local, SQLite en `base_dir/db.sqlite3`).

        DATABASES = base_de_datos(os.environ, BASE_DIR)

    - Postgres: pool de psycopg 3 (Django 5.1+) con el `check` de djangom.web.pool.verificar_conexion, que a la
      primera conexión muerta vacía el pool. Con pool, CONN_MAX_AGE = 0 (Django lo exige). Tope de conexiones hacia
      la base: GUNICORN_WORKERS x DB_POOL_MAX. DB_POOL_MAX sale por defecto de GUNICORN_THREADS: con menos conexiones que
      hilos, bajo carga los hilos sobrantes esperaban DB_POOL_TIMEOUT y fallaban con 500 (banco de carga, 2026-10-31). Sin pool (DB_POOL=0, p. ej. detrás de PgBouncer en modo
      transacción), conexiones persistentes de 600 s. Pide `psycopg[binary,pool]` en el extra de producción.
    - SQLite: transaction_mode IMMEDIATE, que djangom.folios exige (dos altas simultáneas daban «database is locked»,
      Creativo H01). Una SQLite explícita se acepta en producción, para probarla en local con DEBUG=0.

    Variables: DATABASE_URL, DB_POOL (1), DB_POOL_MIN (1), DB_POOL_MAX (GUNICORN_THREADS, 8),
    DB_POOL_TIMEOUT (5 s).
    """
    url = env.get("DATABASE_URL", "").strip()
    if not url:
        if es_produccion(env):
            obligatoria(env, "DATABASE_URL", "la base de producción, postgres://usuario:clave@host:5432/base")
        url = f"sqlite:///{Path(base_dir or '.') / 'db.sqlite3'}"
    if _instalado("dj_database_url"):
        import dj_database_url

        config = dj_database_url.parse(url, conn_max_age=600, conn_health_checks=True)
    else:
        config = _parsear_url(url)
        config.update(CONN_MAX_AGE=600, CONN_HEALTH_CHECKS=True)
    opciones = config.setdefault("OPTIONS", {})
    if config["ENGINE"] == SQLITE:
        opciones["transaction_mode"] = "IMMEDIATE"
    elif config["ENGINE"] == POSTGRES and booleano(env, "DB_POOL", True):
        from djangom.web.pool import verificar_conexion

        espera = entero(env, "DB_POOL_TIMEOUT", 5)
        config.update(CONN_MAX_AGE=0, CONN_HEALTH_CHECKS=True)
        opciones["pool"] = {
            "check": verificar_conexion,
            "min_size": entero(env, "DB_POOL_MIN", 1),
            "max_size": entero(env, "DB_POOL_MAX", entero(env, "GUNICORN_THREADS", 8)),
            "max_idle": 300,  # segundos: recicla las ociosas en vez de confiar en que el pooler las mantenga
            # Tras una caída, cada racha de reintentos se rinde a los 5 s y la siguiente petición abre otra: con los
            # 300 s de psycopg el reintento llegaba decenas de segundos después de que la base volvió (cimejal).
            "reconnect_timeout": espera,
            # Espera por una conexión antes de fallar la petición: no más que la racha de reintentos.
            "timeout": espera,
        }
    return {"default": config}


# --- Almacenamiento --------------------------------------------------------------------------------


def _config_boto():
    """boto3 1.36+ manda checksums CRC32 que el S3 de Supabase no acepta (cimejal); R2 los tolera igual."""
    from botocore.config import Config

    return Config(
        signature_version="s3v4",
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
    )


def _s3(env: Mapping[str, str], prefijo: str, heredar: bool = False) -> dict:
    """Opciones de S3Storage desde `<prefijo>BUCKET`, `<prefijo>ENDPOINT_URL`… Con `heredar`, el endpoint y la región
    que falten se toman de S3_*: no dan acceso a nada. Las llaves y el prefijo dentro del bucket nunca se heredan."""
    if not _instalado("storages"):
        raise ImproperlyConfigured(
            f"{prefijo}BUCKET pide django-storages con S3: agrega «django-storages[s3]» al extra de producción."
        )

    def valor(nombre: str, que_es: str | None = None, defecto: str = "", hereda: bool = True) -> str:
        actual = env.get(prefijo + nombre, "").strip()
        if not actual and heredar and hereda:
            actual = env.get("S3_" + nombre, "").strip()
        if que_es and not actual:
            otra = f" (o S3_{nombre})" if heredar and hereda else ""
            raise ImproperlyConfigured(f"Falta {prefijo}{nombre}{otra} en el entorno: {que_es}.")
        return actual or defecto

    return {
        "BACKEND": S3,
        "OPTIONS": {
            "bucket_name": env[prefijo + "BUCKET"].strip(),
            "endpoint_url": valor("ENDPOINT_URL", "el endpoint S3 (R2: https://<cuenta>.r2.cloudflarestorage.com)"),
            # R2 acepta us-east-1 como alias de «auto»; Supabase pide la región de su proyecto.
            "region_name": valor("REGION", defecto="us-east-1"),
            "access_key": valor("ACCESS_KEY_ID", "la llave de acceso del bucket", hereda=False),
            "secret_key": valor("SECRET_ACCESS_KEY", "el secreto de la llave del bucket", hereda=False),
            "location": valor("PREFIJO", hereda=False),
            "addressing_style": "path",
            "default_acl": None,
            "file_overwrite": False,
            # Bucket privado: cada descarga lleva una URL firmada que vence (la vista con sesión redirige a ella).
            "querystring_auth": True,
            "querystring_expire": entero(env, prefijo + "URL_EXPIRA", 300),
            "client_config": _config_boto(),
        },
    }


LLAVES_DE_RESPALDO = ("RESPALDO_S3_ACCESS_KEY_ID", "RESPALDO_S3_SECRET_ACCESS_KEY")


def faltan_llaves_de_respaldo(env: Mapping[str, str]) -> list[str]:
    """Las llaves propias del bucket de respaldos que faltan en el entorno."""
    return [nombre for nombre in LLAVES_DE_RESPALDO if not env.get(nombre, "").strip()]


def almacenamiento(env: Mapping[str, str] = os.environ) -> dict:
    """STORAGES: archivos subidos en disco (MEDIA_ROOT, volumen persistente en Coolify) o en un bucket S3-compatible.

        STORAGES = almacenamiento(os.environ)

    - `default`: con S3_BUCKET, S3Storage de django-storages (R2 o Supabase Storage, direccionamiento por ruta, bucket
      privado con URL firmada de S3_URL_EXPIRA segundos). Sin S3_BUCKET, FileSystemStorage.
    - `staticfiles`: whitenoise comprimido con manifiesto en producción si whitenoise está instalado.
    - `respaldos`: con RESPALDO_S3_BUCKET, el destino de `respaldar_base`. Conviene otro bucket con otra llave (R2):
      quien robe la llave de la app no borra los respaldos. Endpoint y región, si faltan, se toman de S3_*; las
      llaves nunca: sin RESPALDO_S3_ACCESS_KEY_ID y RESPALDO_S3_SECRET_ACCESS_KEY no hay storage `respaldos` (la app
      arranca y `respaldar_base` falla diciendo cuál falta), porque la llave de archivos sí puede borrar.

    Variables: S3_BUCKET, S3_ENDPOINT_URL, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY, S3_REGION (us-east-1),
    S3_PREFIJO, S3_URL_EXPIRA (300); RESPALDO_S3_* con los mismos sufijos.
    """
    produccion = es_produccion(env)
    estaticos = (
        "whitenoise.storage.CompressedManifestStaticFilesStorage"
        if produccion and _instalado("whitenoise")
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    )
    storages = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": estaticos},
    }
    if env.get("S3_BUCKET", "").strip():
        storages["default"] = _s3(env, "S3_")
    if env.get("RESPALDO_S3_BUCKET", "").strip() and not faltan_llaves_de_respaldo(env):
        storages["respaldos"] = _s3(env, "RESPALDO_S3_", heredar=True)
    return storages


# --- Seguridad -------------------------------------------------------------------------------------


def _csp(env: Mapping[str, str]) -> dict:
    """Política de contenido: solo recursos del propio sitio, scripts con nonce y nada de marcos.

    CSP=reporte (defecto) la manda como Content-Security-Policy-Report-Only: el navegador avisa en la consola lo que
    bloquearía sin romper nada, para encontrar los scripts y estilos en línea antes de aplicarla. CSP=aplicar la
    impone; CSP=apagado no manda nada.
    """
    modo = env.get("CSP", "").strip().lower() or "reporte"
    if modo not in {"reporte", "aplicar", "apagado"}:
        raise ImproperlyConfigured(f"CSP={modo!r}: usa reporte, aplicar o apagado.")
    if modo == "apagado":
        return {}
    imagenes = [CSP.SELF, "data:"]
    for variable in ("S3_ENDPOINT_URL", "CSP_IMAGENES"):
        for origen in lista(env, variable):
            partes = urlsplit(origen)
            imagenes.append(f"{partes.scheme}://{partes.netloc}" if partes.netloc else origen)
    politica = {
        "default-src": [CSP.SELF],
        "script-src": [CSP.SELF, CSP.NONCE],
        "style-src": [CSP.SELF],
        "img-src": imagenes,
        "font-src": [CSP.SELF],
        "connect-src": [CSP.SELF],
        "object-src": [CSP.NONE],
        "base-uri": [CSP.SELF],
        "form-action": [CSP.SELF],
        "frame-ancestors": [CSP.NONE],
    }
    return {"SECURE_CSP" if modo == "aplicar" else "SECURE_CSP_REPORT_ONLY": politica}


def seguridad(env: Mapping[str, str] = os.environ, dominio: str | None = None) -> dict:
    """DEBUG, SECRET_KEY, hosts, CSRF, HTTPS detrás de Traefik (Coolify), HSTS, cookies seguras, CSP y marcos.

        globals().update(seguridad(os.environ, "crm.ejemplo.mx"))   # o dominio en la variable DOMINIO

    En producción exige SECRET_KEY y un dominio público. Agrega localhost y 127.0.0.1 a ALLOWED_HOSTS para el
    HEALTHCHECK del contenedor, y https://<dominio> a CSRF_TRUSTED_ORIGINS. Solo /salud/ queda exenta de la
    redirección a HTTPS: el chequeo entra por HTTP dentro del contenedor; el login nunca (cimejal R19).

    La CSP necesita en MIDDLEWARE "django.middleware.csp.ContentSecurityPolicyMiddleware" (después de
    SecurityMiddleware) y, para el nonce en <script nonce="{{ csp_nonce }}">, el context processor
    "django.template.context_processors.csp". Ver `_csp` para los modos.

    Variables: DEBUG, SECRET_KEY, DOMINIO, ALLOWED_HOSTS (extra), CSRF_TRUSTED_ORIGINS (extra), SECURE_COOKIES (1),
    SECURE_SSL_REDIRECT (1), SECURE_HSTS_SECONDS (3600; 31536000 con el dominio definitivo validado),
    SECURE_HSTS_INCLUDE_SUBDOMAINS (0), TRUST_X_FORWARDED_FOR (1 en producción), CSP (reporte), CSP_IMAGENES.
    """
    produccion = es_produccion(env)
    dominio = (dominio or env.get("DOMINIO", "")).strip().lower()
    ajustes = {"DEBUG": not produccion, "X_FRAME_OPTIONS": "DENY"}
    if not produccion:
        hosts = lista(env, "ALLOWED_HOSTS", "localhost,127.0.0.1")
        ajustes.update(
            SECRET_KEY=env.get("SECRET_KEY", "").strip() or "solo-desarrollo-local-no-usar-en-produccion",
            ALLOWED_HOSTS=hosts + ([dominio] if dominio and dominio not in hosts else []),
            CSRF_TRUSTED_ORIGINS=lista(env, "CSRF_TRUSTED_ORIGINS"),
            TRUST_X_FORWARDED_FOR=booleano(env, "TRUST_X_FORWARDED_FOR", False),
        )
        return ajustes

    if not dominio:
        obligatoria(env, "DOMINIO", "el dominio público del sistema, sin https:// (crm.ejemplo.mx)")
    if "/" in dominio or ":" in dominio or es_host_local(dominio):
        raise ImproperlyConfigured(f"DOMINIO={dominio!r}: va el dominio público solo, sin esquema, puerto ni ruta.")
    hosts = [dominio, *lista(env, "ALLOWED_HOSTS")]
    origenes = [f"https://{dominio}", *lista(env, "CSRF_TRUSTED_ORIGINS")]
    cookies_seguras = booleano(env, "SECURE_COOKIES", True)
    ajustes.update(
        SECRET_KEY=obligatoria(
            env, "SECRET_KEY", 'genera una con python -c "import secrets; print(secrets.token_urlsafe(50))"'
        ),
        ALLOWED_HOSTS=list(dict.fromkeys(hosts + HOSTS_DE_SALUD)),
        CSRF_TRUSTED_ORIGINS=list(dict.fromkeys(origenes)),
        # Solo detrás de un proxy de confianza (Traefik en Coolify) que agrega X-Forwarded-For: lo lee
        # djangom.web.seguridad.ip_cliente para el límite de intentos. Nunca con el contenedor expuesto sin proxy.
        TRUST_X_FORWARDED_FOR=booleano(env, "TRUST_X_FORWARDED_FOR", True),
        SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
        SECURE_SSL_REDIRECT=booleano(env, "SECURE_SSL_REDIRECT", True),
        SECURE_REDIRECT_EXEMPT=[r"^salud/$"],
        SECURE_HSTS_SECONDS=entero(env, "SECURE_HSTS_SECONDS", 3600),
        SECURE_HSTS_INCLUDE_SUBDOMAINS=booleano(env, "SECURE_HSTS_INCLUDE_SUBDOMAINS", False),
        SECURE_CONTENT_TYPE_NOSNIFF=True,
        SECURE_REFERRER_POLICY="same-origin",
        SECURE_CROSS_ORIGIN_OPENER_POLICY="same-origin",
        SESSION_COOKIE_SECURE=cookies_seguras,
        CSRF_COOKIE_SECURE=cookies_seguras,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        CSRF_COOKIE_SAMESITE="Lax",
    )
    ajustes.update(_csp(env))
    return ajustes


# --- django-axes -----------------------------------------------------------------------------------


def axes(env: Mapping[str, str] = os.environ) -> dict:
    """Límite de intentos de login con django-axes, lo probado en cimejal y Creativo; {} si axes no está instalado.

        globals().update(axes(os.environ))

    Devuelve los AXES_* y AUTHENTICATION_BACKENDS. INSTALLED_APPS ("axes") y MIDDLEWARE
    ("axes.middleware.AxesMiddleware", después de SesionRequeridaMiddleware) los pone el proyecto: el orden importa.

    Variables: AXES_ENABLED (1; 0 en la suite de pruebas), AXES_LIMITE (5 fallos), AXES_PAUSA_MIN (15).
    """
    if not _instalado("axes"):
        return {}
    return {
        "AUTHENTICATION_BACKENDS": [
            "axes.backends.AxesStandaloneBackend",
            "django.contrib.auth.backends.ModelBackend",
        ],
        "AXES_ENABLED": booleano(env, "AXES_ENABLED", True),
        "AXES_FAILURE_LIMIT": entero(env, "AXES_LIMITE", 5),
        "AXES_COOLOFF_TIME": timedelta(minutes=entero(env, "AXES_PAUSA_MIN", 15)),
        "AXES_LOCKOUT_PARAMETERS": [["username", "ip_address"]],
        "AXES_RESET_ON_SUCCESS": True,
        # Un intento durante el bloqueo no lo alarga: la pantalla promete la pausa completa, no una que se reinicia.
        "AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT": False,
        "AXES_CLIENT_IP_CALLABLE": "djangom.web.seguridad.ip_cliente",
    }


# --- Registro --------------------------------------------------------------------------------------


def _corren_pruebas() -> bool:
    return sys.argv[1:2] == ["test"]


def cache(env: Mapping[str, str] = os.environ, pruebas: bool | None = None) -> dict:
    """CACHES compartida por los workers y sesiones con caché: globals().update(cache(os.environ)).

    Con REDIS_URL, Redis (pide el paquete `redis`): lo indicado con decenas de usuarios a la vez. Sin él, archivos en
    CACHE_DIR, que comparten los workers de un mismo contenedor; FileBasedCache recorre el directorio en cada escritura,
    así que el tope (CACHE_MAX_ENTRADAS, 3000) la mantiene barata. Una caché compartida es lo que enciende la de
    djangom.permisos (con LocMem cada worker tendría la suya y no vería una revocación hecha en otro) y lo que hace que
    el límite de los webhooks de djangom.automatizaciones cuente entre workers.

    Sesiones `cached_db`: se leen de la caché y se escriben también en la base, así que un reinicio de Redis no saca a
    nadie. KEY_PREFIX sale de CACHE_PREFIJO o, si no, de DOMINIO: varios CRM en el mismo Redis de Coolify no se leen las
    llaves (consejo del 2026-10-31). Variables: REDIS_URL, REDIS_PASSWORD, CACHE_DIR (/tmp/djangom-cache),
    CACHE_MAX_ENTRADAS (3000), CACHE_PREFIJO.

    REDIS_PASSWORD entra en la URL si esta no trae ya una clave: el desplegar.sh de VPS la genera y arranca Redis con
    --requirepass. Redis guarda las sesiones y la caché en pickle, así que sin clave cualquier proceso del servidor
    podría escribirlas; verificar_produccion avisa si falta (auditoría de seguridad run-1, 2026-11-15).

    Con `manage.py test` (o `pruebas=True`) va LocMem: la de archivos en /tmp la compartían las suites de varios proyectos
    y worktrees a la vez, y los permisos cacheados por pk de usuario de una base de prueba se leían en otra (fina,
    2026-11-01: fallas al azar con 403 y DoesNotExist).
    """
    if _corren_pruebas() if pruebas is None else pruebas:
        default = {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "djangom-pruebas"}
        return {"CACHES": {"default": default}, "SESSION_ENGINE": "django.contrib.sessions.backends.cached_db"}
    url = env.get("REDIS_URL", "").strip()
    if url:
        if not _instalado("redis"):
            raise ImproperlyConfigured("REDIS_URL pide el paquete redis en las dependencias de producción.")
        default = {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": _con_clave(url, env)}
    else:
        default = {
            "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
            "LOCATION": env.get("CACHE_DIR", "").strip() or "/tmp/djangom-cache",
            "OPTIONS": {"MAX_ENTRIES": entero(env, "CACHE_MAX_ENTRADAS", 3000)},
        }
    prefijo = env.get("CACHE_PREFIJO", "").strip() or env.get("DOMINIO", "").strip().lower()
    if prefijo:
        default["KEY_PREFIX"] = prefijo
    return {"CACHES": {"default": default}, "SESSION_ENGINE": "django.contrib.sessions.backends.cached_db"}


def _con_clave(url: str, env: Mapping[str, str]) -> str:
    """La URL de Redis con REDIS_PASSWORD como clave, salvo que la URL ya traiga una (esa manda)."""
    clave = env.get("REDIS_PASSWORD", "").strip()
    partes = urlsplit(url)
    if not clave or partes.password:
        return url
    usuario, _, servidor = partes.netloc.rpartition("@")
    return urlunsplit(partes._replace(netloc=f"{usuario.split(':')[0]}:{quote(clave, safe='')}@{servidor}"))


def registro(env: Mapping[str, str] = os.environ) -> dict:
    """LOGGING a stdout, que Coolify recoge: texto legible o una línea JSON por evento.

        LOGGING = registro(os.environ)

    Variables: LOG_FORMATO (texto | json), LOG_NIVEL (INFO).
    """
    formato = env.get("LOG_FORMATO", "").strip().lower() or "texto"
    if formato not in {"texto", "json"}:
        raise ImproperlyConfigured(f"LOG_FORMATO={formato!r}: usa texto o json.")
    nivel = env.get("LOG_NIVEL", "").strip().upper() or "INFO"
    if nivel not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ImproperlyConfigured(f"LOG_NIVEL={nivel!r}: usa DEBUG, INFO, WARNING, ERROR o CRITICAL.")
    formateadores = {
        "texto": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"},
        "json": {"()": "djangom.despliegue.formatos.FormatoJSON"},
    }
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {formato: formateadores[formato]},
        "handlers": {"consola": {"class": "logging.StreamHandler", "stream": "ext://sys.stdout", "formatter": formato}},
        "root": {"handlers": ["consola"], "level": nivel},
        # WeasyPrint vía fontTools escribe decenas de líneas INFO por cada PDF (Creativo).
        "loggers": {"fontTools": {"level": "WARNING"}},
    }
