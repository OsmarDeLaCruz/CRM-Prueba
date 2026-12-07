"""Publica `servicio.vencido` de lo que venció, una sola vez por ticket, tipo y fecha de vencimiento.

    python manage.py servicio_publicar_vencidos
    python manage.py servicio_publicar_vencidos --dry-run     # cuenta, sin publicar

Se programa cada pocos minutos: repetirlo o correrlo dos veces a la vez no duplica. Sin usuario, porque lo dispara el
programador de tareas; quien quiera esto con usuario y bitácora de Ejecucion usa la acción servicio.publicar_vencidos.
"""

from django.core.management.base import BaseCommand

from ...servicios import publicar_vencidos


class Command(BaseCommand):
    help = "Publica servicio.vencido de los tickets vencidos, una sola vez por vencimiento."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Solo cuenta lo que publicaría.")

    def handle(self, *args, **opciones):
        r = publicar_vencidos(simular=opciones["dry_run"])
        verbo = "Publicaría" if opciones["dry_run"] else "Publicados"
        self.stdout.write(f"{verbo}: {r['publicados']} (respuesta {r['respuesta']}, resolución {r['resolucion']}).")
