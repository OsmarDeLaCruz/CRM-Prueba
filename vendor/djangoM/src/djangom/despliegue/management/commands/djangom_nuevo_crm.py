"""Genera el esqueleto de un CRM nuevo que ya usa djangom (ver djangom.despliegue.nuevo_crm).

    python manage.py djangom_nuevo_crm ~/Chamba/<cliente> v0.9.0
    python manage.py djangom_nuevo_crm ~/Chamba/<cliente> v0.9.0 --paquete crm --app djangom.contactos

Se niega si el destino existe y no está vacío. Después: `uv sync`, `DEBUG=1 uv run python manage.py migrate` y
`manage.py djangom_check`, que falla mientras una llave pedida por una app siga en None.
"""

from django.core.management.base import BaseCommand, CommandError

from djangom.despliegue.nuevo_crm import EsqueletoInvalido, generar


class Command(BaseCommand):
    help = "Esqueleto de un CRM con periodo, permisos, folios, hoja y despliegue de djangom ya cableados."

    def add_arguments(self, parser):
        parser.add_argument("destino", help="Carpeta del CRM; no debe existir o debe estar vacía.")
        parser.add_argument("etiqueta", help="Etiqueta de djangom a fijar en pyproject.toml, p. ej. v0.9.0.")
        parser.add_argument("--paquete", default="crm", help="Paquete de settings y urls (crm por defecto).")
        parser.add_argument("--app", action="append", default=[], help="App de djangom extra; se repite.")

    def handle(self, *args, **opciones):
        try:
            creados = generar(opciones["destino"], opciones["etiqueta"], opciones["paquete"], opciones["app"])
        except (EsqueletoInvalido, LookupError, ImportError) as error:
            raise CommandError(str(error)) from error
        for archivo in creados:
            self.stdout.write(f"[creado] {archivo}")
        self.stdout.write(self.style.SUCCESS(f"{len(creados)} archivos. Siguiente: uv sync y manage.py djangom_check."))
