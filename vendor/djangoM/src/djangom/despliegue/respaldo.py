"""Respaldo cifrado de Postgres a un bucket S3-compatible, con manifiesto y aviso a Healthchecks.

Lo usa el comando `respaldar_base`; aquí vive la lógica para probarla sin el comando. Los clientes de Postgres
(pg_dump, pg_restore, psql) y `age` corren como subprocesos; la conexión va en variables PG*: la contraseña nunca
va en la línea de comandos, donde `ps` la mostraría.

Contrato con herramientas/respaldo-vps (la capa 1): el objeto es `<carpeta><base>-AAAAMMDDTHHMMSSZ.dump.age`, cifrado
con `age` para llaves públicas (la app cifra y no puede descifrar), y al lado `<mismo nombre>.json` con el manifiesto.
Esta capa nunca borra: la retención es una regla del bucket, y la llave de la app no lleva permiso de borrar.
"""

import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from django.core.files import File
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, InvalidStorageError, storages
from django.db import connections
from django.db.migrations.executor import MigrationExecutor

from .ajustes import faltan_llaves_de_respaldo
from .entorno import lista

POSTGRES = "django.db.backends.postgresql"
ALIAS_STORAGE = "respaldos"
# Llave pública de age: «age1» y 58 caracteres bech32. Una privada (AGE-SECRET-KEY-…) pegada por error no pasa.
_DESTINATARIO = re.compile(r"^age1[02-9ac-hj-np-z]{58}$")
_FIN = "--fin-de-conteos--"
CONSULTA_SEG = 1800  # tope por defecto de cada consulta de la sesión de la instantánea, igual que en la capa 1


class ErrorDeRespaldo(Exception):
    """Algo impide respaldar; el mensaje dice qué y cómo arreglarlo."""


def parametros_pg(config: dict) -> dict[str, str]:
    """Variables PG* para los clientes de Postgres, desde el settings_dict de una conexión de Django."""
    if config.get("ENGINE") != POSTGRES:
        raise ErrorDeRespaldo(f"respaldar_base es para Postgres y la base es {config.get('ENGINE')}.")
    pares = {
        "PGHOST": config.get("HOST"),
        "PGPORT": config.get("PORT"),
        "PGUSER": config.get("USER"),
        "PGPASSWORD": config.get("PASSWORD"),
        "PGDATABASE": config.get("NAME"),
        "PGSSLMODE": (config.get("OPTIONS") or {}).get("sslmode"),
    }
    return {llave: str(valor) for llave, valor in pares.items() if valor}


def herramienta(nombre: str) -> str:
    ruta = shutil.which(nombre)
    if not ruta:
        raise ErrorDeRespaldo(
            f"No está {nombre} en el PATH: instala postgresql-client (versión mayor igual o más nueva que la del "
            "servidor) y age; el Dockerfile de djangom.despliegue trae los dos."
        )
    return ruta


def _correr(argumentos: list[str], entorno_pg: Mapping[str, str] | None = None) -> str:
    resultado = subprocess.run(
        argumentos, env={**os.environ, **(entorno_pg or {})}, capture_output=True, text=True, check=False
    )
    if resultado.returncode != 0:
        detalle = (resultado.stderr or resultado.stdout or "").strip()[-800:]
        raise ErrorDeRespaldo(f"{Path(argumentos[0]).name} terminó con código {resultado.returncode}: {detalle}")
    return resultado.stdout


def destinatarios(env: Mapping[str, str]) -> list[str]:
    """Las llaves públicas de RESPALDO_AGE_DESTINATARIOS (separadas por comas). Sin ninguna no hay respaldo: sin
    cifrar nunca se sube, y una llave mal escrita se descubriría el día de restaurar."""
    llaves = lista(env, "RESPALDO_AGE_DESTINATARIOS")
    if not llaves:
        raise ErrorDeRespaldo(
            "Falta RESPALDO_AGE_DESTINATARIOS: la llave pública age (age1…) de quien restaura, varias separadas por "
            "comas. Se genera con age-keygen en la Mac; la privada no sale de ahí."
        )
    for llave in llaves:
        if not _DESTINATARIO.match(llave):
            raise ErrorDeRespaldo(
                "RESPALDO_AGE_DESTINATARIOS solo acepta llaves públicas age (age1…); "
                f"«{llave[:12]}…» no lo es (una llave privada o una frase no sirven)."
            )
    return llaves


def destino(alias: str = ALIAS_STORAGE):
    """El storage de los respaldos. Solo el propio: el `default` es el bucket de archivos de la app y, con la misma
    llave, quien comprometa la app alcanzaría los respaldos. Uno en disco no cuenta: dentro del contenedor se pierde
    en el siguiente despliegue y en el mismo VPS cae junto con la base."""
    try:
        storage = storages[alias]
    except InvalidStorageError:
        faltan = faltan_llaves_de_respaldo(os.environ)
        if os.environ.get("RESPALDO_S3_BUCKET", "").strip() and faltan:
            raise ErrorDeRespaldo(
                f"Falta {' y '.join(faltan)} en el entorno: el bucket de respaldos lleva su propia llave, sin permiso "
                "de borrar, y nunca se toma la S3_* de los archivos."
            ) from None
        raise ErrorDeRespaldo(
            f"No hay storage «{alias}» en STORAGES: configura RESPALDO_S3_BUCKET (un bucket aparte del de archivos) "
            "en el entorno."
        ) from None
    if isinstance(storage, FileSystemStorage):
        raise ErrorDeRespaldo(
            f"El storage «{alias}» es el disco local, no un bucket S3: configura RESPALDO_S3_BUCKET (R2) en el entorno."
        )
    return storage


def migraciones_pendientes(alias: str) -> bool:
    """Lo mismo que `migrate --check`: si el plan para llegar a las últimas migraciones no está vacío."""
    ejecutor = MigrationExecutor(connections[alias])
    return bool(ejecutor.migration_plan(ejecutor.loader.graph.leaf_nodes()))


def nombre_de_respaldo(carpeta: str, base: str, ahora: datetime) -> str:
    return f"{carpeta}{base}-{ahora.astimezone(UTC):%Y%m%dT%H%M%SZ}.dump.age"


def nombre_de_manifiesto(nombre: str) -> str:
    return nombre.removesuffix(".dump.age") + ".json"


def tope_de_consulta(env: Mapping[str, str]) -> int:
    """Segundos de RESPALDO_CONSULTA_SEG (1800 si no está): el statement_timeout de la sesión de la instantánea."""
    valor = env.get("RESPALDO_CONSULTA_SEG", "").strip() or str(CONSULTA_SEG)
    if not valor.isdigit() or int(valor) <= 0:
        raise ErrorDeRespaldo(f"RESPALDO_CONSULTA_SEG debe ser un entero de segundos mayor que 0, no «{valor}».")
    return int(valor)


@contextmanager
def instantanea(entorno_pg: Mapping[str, str]):
    """Una transacción REPEATABLE READ que exporta su instantánea. pg_dump la usa con --snapshot y los conteos del
    manifiesto salen de la misma sesión: describen exactamente lo que quedó en el volcado, aunque la app escriba.

    La sesión queda inactiva dentro de la transacción mientras corren pg_dump, age y la subida: el primer SET apaga el
    idle_in_transaction_session_timeout que el servidor, la base o el rol pudieran tener, que mataría la sesión y con
    ella la instantánea. El statement_timeout, en cambio, queda finito (RESPALDO_CONSULTA_SEG): un count(*) detenido
    por un candado colgaría el respaldo para siempre con la transacción REPEATABLE READ abierta, que frena el VACUUM.
    Postgres cancela la consulta, psql sale por ON_ERROR_STOP y el respaldo falla con su error. Son de sesión y no
    piden superusuario.

    El stderr de psql va a un archivo temporal y no a un pipe: nadie lo lee mientras la sesión corre, y un pipe lleno
    de NOTICE dejaría a psql detenido y al respaldo colgado esperando su respuesta."""
    tope = tope_de_consulta(os.environ)
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errores:
        proceso = subprocess.Popen(
            [herramienta("psql"), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1"],
            env={**os.environ, **entorno_pg},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errores,
            text=True,
        )
        proceso.errores = errores
        try:
            _escribir(
                proceso,
                f"SET idle_in_transaction_session_timeout = 0;\nSET statement_timeout = '{tope}s';\n"
                "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\nSELECT pg_export_snapshot();\n",
            )
            id_instantanea = proceso.stdout.readline().strip()
            if not id_instantanea:
                raise ErrorDeRespaldo(f"psql no exportó la instantánea: {_errores_de(proceso)}")
            yield proceso, id_instantanea
        finally:
            proceso.kill()
            proceso.communicate()


def _errores_de(proceso) -> str:
    """Lo último que psql escribió en su stderr (el archivo temporal de `instantanea`)."""
    try:
        proceso.wait(timeout=2)  # el stdout cerrado no asegura que psql terminó de escribir el error
    except subprocess.TimeoutExpired:
        pass
    proceso.errores.seek(0)
    return proceso.errores.read().strip()[-800:] or "(psql no dijo nada en stderr)"


def _escribir(proceso, texto: str) -> None:
    """Manda texto a psql. Si psql ya murió (contraseña mala, servidor caído) el pipe está roto: el error útil es lo que
    psql dejó en su stderr, no el BrokenPipeError."""
    try:
        proceso.stdin.write(texto)
        proceso.stdin.flush()
    except OSError:
        raise ErrorDeRespaldo(f"psql se cerró antes de recibir la consulta: {_errores_de(proceso)}") from None


def _consultar(proceso, consulta: str) -> list[str]:
    """Manda una consulta a la sesión abierta y lee sus filas hasta el marcador."""
    _escribir(proceso, f"{consulta}\n\\echo {_FIN}\n")
    filas = []
    while True:
        linea = proceso.stdout.readline()
        if not linea:
            raise ErrorDeRespaldo(f"psql se cerró a media consulta: {_errores_de(proceso)}")
        if linea.strip() == _FIN:
            break
        filas.append(linea.rstrip("\n"))
    return filas


def _conteos(proceso, esquemas: Iterable[str]) -> dict[str, int]:
    """Filas por tabla en una sola sentencia, así que una sola instantánea. query_to_xml evita armar un UNION."""
    esquemas = list(esquemas)
    filtro = (
        "table_schema IN (" + ", ".join("'" + e.replace("'", "''") + "'" for e in esquemas) + ")"
        if esquemas
        else "table_schema NOT IN ('pg_catalog', 'information_schema') AND table_schema NOT LIKE 'pg_toast%'"
    )
    consulta = (
        "SELECT table_schema || '.' || table_name || E'\\t' || "
        "(xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name), "
        f"false, true, '')))[1]::text FROM information_schema.tables WHERE table_type = 'BASE TABLE' AND {filtro} "
        "ORDER BY 1;"
    )
    conteos = {}
    for fila in _consultar(proceso, consulta):
        tabla, _, cuenta = fila.rpartition("\t")
        conteos[tabla] = int(cuenta)
    return conteos


def volcar(
    entorno_pg: Mapping[str, str], ruta: Path, esquemas: Iterable[str] = (), instantanea_id: str | None = None
) -> None:
    """pg_dump en formato custom (comprimido, y pg_restore puede restaurar por partes). Sin dueños ni permisos: se
    restaura con cualquier usuario que pueda crear tablas."""
    argumentos = [herramienta("pg_dump"), "--format=custom", "--compress=9", "--no-owner", "--no-privileges"]
    argumentos += [f"--schema={esquema}" for esquema in esquemas]
    if instantanea_id:
        argumentos.append(f"--snapshot={instantanea_id}")
    _correr([*argumentos, f"--file={ruta}"], entorno_pg)


def validar_volcado(ruta: Path) -> None:
    """`pg_restore --list` lee el índice del archivo sin restaurar nada: un volcado truncado o corrupto falla aquí,
    antes de cifrarlo y subirlo. La restauración de verdad se hace aparte, en la Mac, nunca en el servidor."""
    if not _correr([herramienta("pg_restore"), "--list", str(ruta)]).strip():
        raise ErrorDeRespaldo("pg_restore --list no encontró nada en el volcado.")


def cifrar(ruta: Path, salida: Path, llaves: list[str]) -> None:
    argumentos = [herramienta("age")]
    for llave in llaves:
        argumentos += ["-r", llave]
    _correr([*argumentos, "-o", str(salida), str(ruta)])


def sha256(ruta: Path) -> str:
    resumen = hashlib.sha256()
    with open(ruta, "rb") as archivo:
        for bloque in iter(lambda: archivo.read(1 << 20), b""):
            resumen.update(bloque)
    return resumen.hexdigest()


def manifiesto(
    entorno_pg: Mapping[str, str], proceso, nombre: str, cifrado: Path, ahora: datetime, esquemas: Iterable[str]
) -> dict:
    """Lo que hace falta para saber qué hay en el archivo cifrado sin descifrarlo: versión de Postgres, extensiones,
    tamaño y sha256 del cifrado, y las filas por tabla de la instantánea del volcado."""
    version = _consultar(proceso, "SHOW server_version;")[0].strip()
    extensiones = []
    for fila in _consultar(proceso, "SELECT extname || E'\\t' || extversion FROM pg_extension ORDER BY 1;"):
        nombre_ext, _, version_ext = fila.partition("\t")
        extensiones.append({"nombre": nombre_ext, "version": version_ext})
    return {
        "base": entorno_pg.get("PGDATABASE", ""),
        "archivo": Path(nombre).name,
        "creado": ahora.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"),
        "postgres": version,
        "extensiones": extensiones,
        "esquemas": list(esquemas),
        "tamano": cifrado.stat().st_size,
        "sha256": sha256(cifrado),
        "tablas": _conteos(proceso, esquemas),
    }


def subir(storage, nombre: str, ruta: Path) -> str:
    """Sube el archivo y comprueba que el bucket guardó todos sus bytes: un ping de éxito sin esto avisaría de un
    respaldo truncado."""
    with open(ruta, "rb") as archivo:
        guardado = storage.save(nombre, File(archivo, name=Path(nombre).name))
    remoto = storage.size(guardado)
    if remoto != ruta.stat().st_size:
        raise ErrorDeRespaldo(f"El bucket guardó {remoto} bytes de {ruta.stat().st_size} en {guardado}.")
    return guardado


def subir_manifiesto(storage, nombre: str, datos: dict) -> str:
    contenido = json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True).encode()
    guardado = storage.save(nombre, ContentFile(contenido, name=Path(nombre).name))
    if storage.size(guardado) != len(contenido):
        raise ErrorDeRespaldo(f"El bucket guardó incompleto el manifiesto {guardado}.")
    return guardado


def avisar(url: str, sufijo: str = "", cuerpo: str = "") -> str | None:
    """POST a la URL de Healthchecks (`/start`, nada o `/fail`). Un aviso caído no tumba el respaldo: Healthchecks
    mismo alarma si falta el ping. Devuelve el motivo si no pudo avisar."""
    if not url:
        return None
    try:
        pedido = urllib.request.Request(
            url.rstrip("/") + sufijo, data=cuerpo.encode()[:1000], method="POST", headers={"Content-Type": "text/plain"}
        )
        with urllib.request.urlopen(pedido, timeout=10):
            return None
    except (OSError, ValueError, http.client.HTTPException) as error:  # ValueError: URL sin esquema o mal escrita
        return f"No se pudo avisar a {sufijo or 'la URL de éxito'}: {error}"
