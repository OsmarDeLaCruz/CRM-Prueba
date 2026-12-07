"""Respaldo cifrado de la base de Postgres a un bucket S3-compatible (R2), con manifiesto y aviso de Healthchecks.

    python manage.py respaldar_base

pg_dump completo (formato custom), `pg_restore --list` para validarlo, cifrado con `age` para llaves públicas, subida
con verificación de tamaño y, al lado, un manifiesto JSON. Esta capa cifra pero no puede descifrar, y nunca borra:
la retención es una regla del bucket y la llave de la app no lleva permiso de borrar. Restaurar es trabajo de la Mac,
que tiene la llave privada.

Entorno: RESPALDO_AGE_DESTINATARIOS (llaves públicas age1…, separadas por comas; obligatoria), RESPALDO_S3_* (el storage
`respaldos`, obligatorio y distinto de `default`, ver djangom.despliegue.almacenamiento) y RESPALDO_PING_URL (URL de
Healthchecks; opcional): POST a <url>/start al empezar, a <url> solo tras subir y verificar, y a <url>/fail con el
motivo si algo falla. RESPALDO_CONSULTA_SEG (1800 por defecto) es el tope en segundos de cada consulta de la sesión
de la instantánea: un conteo detenido por un candado falla en vez de colgar el respaldo.

Ajustes (`DJANGOM`): DESPLIEGUE_RESPALDO_CARPETA ("respaldos/") y DESPLIEGUE_RESPALDO_ESQUEMAS (["public"]: las tablas
de Django; los esquemas auth y storage de Supabase piden sus roles para restaurarse y los respalda la capa 1;
[] respalda la base entera).

`--antes-de-migrar` es el paso previo al `migrate` de un despliegue, y lo corren igual el entrypoint de la plantilla
(Coolify) y desplegar.sh (VPS sin Coolify): respalda solo si hay migraciones pendientes y, si el respaldo falla, sale con
error para que no se migre (falla cerrada). RESPALDO_ANTES_DE_MIGRAR=0 lo salta: el primer despliegue (la base está
vacía y aún no hay bucket) o una emergencia; quitarla en cuanto pase. Sin pendientes no respalda: el respaldo de cada
noche cubre ese caso. Además, en Coolify: recurso → Scheduled Tasks → tarea en el
contenedor de la app, comando `python manage.py respaldar_base`, frecuencia `0 9 * * *` (03:00 de México: Coolify usa
la hora del servidor, UTC).
"""

import os
import tempfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections
from django.utils import timezone

from djangom.conf import ajuste

from ... import respaldo


class Command(BaseCommand):
    help = "Respalda la base con pg_dump, la cifra con age y la sube con su manifiesto a un bucket S3-compatible."

    def add_arguments(self, parser):
        parser.add_argument("--base", default=DEFAULT_DB_ALIAS, help="Alias de la base en DATABASES.")
        parser.add_argument(
            "--antes-de-migrar",
            action="store_true",
            help="Paso previo al migrate de un despliegue: respalda solo con migraciones pendientes y falla cerrado.",
        )

    def handle(self, *args, **opciones):
        if opciones["antes_de_migrar"]:
            self._antes_de_migrar(opciones["base"])
            return
        self._respaldar_y_avisar(opciones["base"])

    def _antes_de_migrar(self, alias_base):
        if os.environ.get("RESPALDO_ANTES_DE_MIGRAR", "1").strip() == "0":
            self.stderr.write("RESPALDO_ANTES_DE_MIGRAR=0: se migra sin respaldar.")
            return
        if not respaldo.migraciones_pendientes(alias_base):
            self.stdout.write("Sin migraciones pendientes: no hace falta respaldar antes de migrar.")
            return
        self.stdout.write("Hay migraciones pendientes: respaldando la base antes de migrar…")
        try:
            self._respaldar_y_avisar(alias_base)
        except Exception as error:
            raise CommandError(
                f"{error}\nEl respaldo falló: no se migra y el despliegue se detiene. Arregla el respaldo "
                "(RESPALDO_AGE_DESTINATARIOS, RESPALDO_S3_*) o, solo si es el primer despliegue o una emergencia, pon "
                "RESPALDO_ANTES_DE_MIGRAR=0 y vuelve a desplegar."
            ) from error

    def _respaldar_y_avisar(self, alias_base):
        url = os.environ.get("RESPALDO_PING_URL", "").strip()
        self._avisar(url, "/start")
        try:
            resumen = self._respaldar(alias_base)
        except Exception as error:
            self._avisar(url, "/fail", f"{type(error).__name__}: {error}")
            if isinstance(error, respaldo.ErrorDeRespaldo):
                raise CommandError(str(error)) from error
            raise
        self._avisar(url, "", resumen)
        self.stdout.write(self.style.SUCCESS("Respaldo listo."))

    def _avisar(self, url, sufijo, cuerpo=""):
        if problema := respaldo.avisar(url, sufijo, cuerpo):
            self.stderr.write(problema)

    def _respaldar(self, alias_base):
        carpeta = ajuste("DESPLIEGUE_RESPALDO_CARPETA", "respaldos/")
        esquemas = ajuste("DESPLIEGUE_RESPALDO_ESQUEMAS", ["public"])
        ahora = timezone.now()
        entorno_pg = respaldo.parametros_pg(connections[alias_base].settings_dict)
        llaves = respaldo.destinatarios(os.environ)
        for programa in ("pg_dump", "pg_restore", "psql", "age"):
            respaldo.herramienta(programa)
        storage = respaldo.destino()
        base = entorno_pg.get("PGDATABASE", "base")
        nombre = respaldo.nombre_de_respaldo(carpeta, base, ahora)
        with tempfile.TemporaryDirectory() as temporal:
            volcado, cifrado = Path(temporal) / "respaldo.dump", Path(temporal) / "respaldo.dump.age"
            with respaldo.instantanea(entorno_pg) as (sesion, id_instantanea):
                respaldo.volcar(entorno_pg, volcado, esquemas, id_instantanea)
                respaldo.validar_volcado(volcado)
                respaldo.cifrar(volcado, cifrado, llaves)
                datos = respaldo.manifiesto(entorno_pg, sesion, nombre, cifrado, ahora, esquemas)
            # El manifiesto va después del archivo: su presencia en el bucket dice que el respaldo está completo.
            nombre = respaldo.subir(storage, nombre, cifrado)
        respaldo.subir_manifiesto(storage, respaldo.nombre_de_manifiesto(nombre), datos)
        tablas = len(datos["tablas"])
        mensaje = f"Respaldo cifrado subido: {nombre} ({datos['tamano'] / 1_048_576:.1f} MiB, {tablas} tablas)."
        self.stdout.write(mensaje)
        return mensaje
