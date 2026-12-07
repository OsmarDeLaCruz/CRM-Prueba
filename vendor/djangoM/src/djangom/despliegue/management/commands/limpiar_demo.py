"""Quita los datos de demo (djangom.despliegue.demo.limpiar). Sin --confirmar solo dice qué borraría."""

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from djangom.despliegue.demo import DemoBloqueada, limpiar


def escribir_conteos(stdout, conteos) -> None:
    for modelo, n in sorted(conteos.items()):
        stdout.write(f"  {modelo}: {n}")
    stdout.write(f"  Total: {sum(conteos.values())}")


class Command(BaseCommand):
    help = "Borra solo las filas con extra.demo y lo que cuelga de ellas. Sin --confirmar no borra: cuenta."

    def add_arguments(self, parser):
        parser.add_argument("--confirmar", action="store_true", help="Borra de verdad, en una sola transacción.")

    def handle(self, *args, confirmar=False, **opciones):
        try:
            conteos = limpiar(confirmar=confirmar)
        except (DemoBloqueada, ImproperlyConfigured) as error:
            raise CommandError(str(error)) from error
        if not conteos:
            self.stdout.write("No hay datos de demo.")
            return
        if confirmar:
            self.stdout.write(self.style.SUCCESS("Datos de demo borrados:"))
        else:
            self.stdout.write("Se borraría lo siguiente (no se borró nada; usa --confirmar):")
        escribir_conteos(self.stdout, conteos)
