"""`manage.py sinconexion_purgar [--dias N]`: borra los envíos idempotentes viejos (y su cuerpo guardado en claro).

Para un timer diario: DJANGOM["TAREAS_PERIODICAS"] += [{"nombre": "sinconexion-purgar",
"comando": "sinconexion_purgar", "cuando": "*-*-* 04:00:00"}]. Idempotente: correrlo dos veces no hace nada más."""

from django.core.management.base import BaseCommand, CommandError

from djangom.sinconexion.idempotencia import purgar


class Command(BaseCommand):
    help = "Borra los envíos sin conexión de hace más de N días (90 por defecto)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dias", type=int, default=90,
            help="Antigüedad mínima. Nunca menor que lo que un pendiente puede tardar en subir.",
        )  # fmt: skip

    def handle(self, *args, **opciones):
        if opciones["dias"] < 1:
            raise CommandError("--dias tiene que ser 1 o más.")
        self.stdout.write(f"{purgar(opciones['dias'])} envíos purgados.")
