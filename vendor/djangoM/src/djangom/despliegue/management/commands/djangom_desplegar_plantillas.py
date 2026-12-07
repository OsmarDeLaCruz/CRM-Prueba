"""Copia el Dockerfile, el entrypoint, el .dockerignore, el .env.ejemplo y el workflow de pruebas (SQLite y Postgres
en GitHub Actions, .github/workflows/pruebas.yml) de referencia a la raíz de un proyecto.

    python manage.py djangom_desplegar_plantillas .          # en la raíz del CRM
    python manage.py djangom_desplegar_plantillas . --diff   # además, qué cambia en los que ya existen
    python manage.py djangom_desplegar_plantillas . --vps    # además, herramientas/desplegar.sh para un VPS propio
    python manage.py djangom_desplegar_plantillas --systemd DIR --proyecto miapp   # units de TAREAS_PERIODICAS

Nunca sobrescribe una plantilla: un archivo que ya está se salta y se avisa, porque el del proyecto ya trae sus ajustes
(extras, librerías del sistema, comandos de arranque). Para comparar con la referencia, `--diff`.

`--systemd` sí reescribe: los units se derivan de DJANGOM["TAREAS_PERIODICAS"] (ver djangom.despliegue.tareas) y
desplegar.sh los regenera en el servidor en cada despliegue, con los settings que de verdad se instalaron.
"""

import difflib
import shutil
import stat
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from djangom.despliegue import tareas

PLANTILLAS = Path(__file__).resolve().parents[2] / "plantillas"
# Nombre en el paquete → nombre en el proyecto. Sin punto inicial en el paquete: un archivo oculto se puede quedar
# fuera al empaquetar.
ARCHIVOS = {
    "Dockerfile": "Dockerfile",
    "entrypoint.sh": "entrypoint.sh",
    "dockerignore": ".dockerignore",
    "env.ejemplo": ".env.ejemplo",
    "github-pruebas.yml": ".github/workflows/pruebas.yml",
}
ARCHIVOS_VPS = {"desplegar.sh": "herramientas/desplegar.sh"}
EJECUTABLES = {"entrypoint.sh", "desplegar.sh"}


class Command(BaseCommand):
    help = (
        "Copia las plantillas de despliegue (Dockerfile, entrypoint.sh, .dockerignore, .env.ejemplo, "
        ".github/workflows/pruebas.yml; con --vps, herramientas/desplegar.sh) sin sobrescribir; con --systemd, "
        "genera los units de DJANGOM['TAREAS_PERIODICAS']."
    )

    def add_arguments(self, parser):
        parser.add_argument("destino", nargs="?", help="Carpeta raíz del proyecto.")
        parser.add_argument("--diff", action="store_true", help="Muestra en qué difieren los que ya existen.")
        parser.add_argument("--vps", action="store_true", help="Agrega herramientas/desplegar.sh (VPS con systemd).")
        parser.add_argument("--systemd", metavar="DIR", help="Escribe en DIR los .service y .timer de las tareas.")
        parser.add_argument("--proyecto", help="Usuario del sistema y prefijo de los units (con --systemd).")
        parser.add_argument("--raiz", default="", help="Carpeta del proyecto en el servidor (/srv/<proyecto>).")

    def handle(self, *args, **opciones):
        if opciones["systemd"]:
            self._systemd(opciones)
            if not opciones["destino"]:
                return
        if not opciones["destino"]:
            raise CommandError("Indica la carpeta destino (o --systemd DIR).")
        destino = Path(opciones["destino"]).expanduser().resolve()
        if not destino.is_dir():
            raise CommandError(f"{destino} no es una carpeta.")
        archivos = {**ARCHIVOS, **(ARCHIVOS_VPS if opciones["vps"] else {})}
        copiados = 0
        for origen, nombre in archivos.items():
            fuente, final = PLANTILLAS / origen, destino / nombre
            if final.exists():
                self.stdout.write(self.style.WARNING(f"Ya existe, no se toca: {final}"))
                if opciones["diff"]:
                    self._diff(fuente, final)
                continue
            final.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(fuente, final)
            if origen in EJECUTABLES:
                final.chmod(final.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            self.stdout.write(f"Copiado: {final}")
            copiados += 1
        self.stdout.write(self.style.SUCCESS(f"{copiados} plantillas copiadas a {destino}."))
        if opciones["vps"]:
            self.stdout.write("Llena el bloque PROYECTO de herramientas/desplegar.sh antes de correrlo.")

    def _systemd(self, opciones) -> None:
        if not opciones["proyecto"]:
            raise CommandError("--systemd pide --proyecto (el usuario del sistema en el servidor).")
        try:
            archivos = tareas.units(opciones["proyecto"], opciones["raiz"])
        except ImproperlyConfigured as error:
            raise CommandError(str(error)) from error
        carpeta = Path(opciones["systemd"]).expanduser()
        carpeta.mkdir(parents=True, exist_ok=True)
        for nombre, contenido in archivos.items():
            (carpeta / nombre).write_text(contenido, encoding="utf-8")
        self.stdout.write(f"{len(archivos) // 2} tareas periódicas en {carpeta}.")

    def _diff(self, fuente: Path, final: Path) -> None:
        lineas = difflib.unified_diff(
            final.read_text(encoding="utf-8").splitlines(keepends=True),
            fuente.read_text(encoding="utf-8").splitlines(keepends=True),
            fromfile=str(final),
            tofile=f"djangom/{fuente.name}",
        )
        self.stdout.write("".join(lineas) or "  (igual a la referencia)\n")
