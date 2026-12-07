"""Siembra la demo con los sembradores de DJANGOM["DEMO_SEMBRADORES"] (djangom.despliegue.demo).

Si ya hay demo no siembra nada; `--reiniciar` la borra y vuelve a sembrar en una sola transacción. Solo con DEBUG=1 o
DJANGOM["DEMO_PERMITIDA"].
"""

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from djangom.despliegue.demo import DemoBloqueada, conteos_marcados, sembrar

from .limpiar_demo import escribir_conteos


class Command(BaseCommand):
    help = "Siembra datos ficticios de demostración. Con --reiniciar borra la demo anterior y vuelve a sembrar."

    def add_arguments(self, parser):
        parser.add_argument("--reiniciar", action="store_true", help="Borra la demo anterior y siembra de nuevo.")

    def handle(self, *args, reiniciar=False, **opciones):
        try:
            sembro, borrado = sembrar(reiniciar=reiniciar)
        except (DemoBloqueada, ImproperlyConfigured) as error:
            raise CommandError(str(error)) from error
        if not sembro:
            self.stdout.write("Ya hay datos de demo: no se sembró nada (usa --reiniciar o limpiar_demo).")
            return
        if borrado:
            self.stdout.write("Demo anterior borrada:")
            escribir_conteos(self.stdout, borrado)
        self.stdout.write(self.style.SUCCESS("Datos de demo sembrados. Filas marcadas por modelo:"))
        for etiqueta, n in conteos_marcados().items():
            self.stdout.write(f"  {etiqueta}: {n}")
