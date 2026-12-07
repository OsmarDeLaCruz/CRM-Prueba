from django.core.management.base import BaseCommand
from django.db import DEFAULT_DB_ALIAS

from djangom.permisos.nucleo import sincronizar


class Command(BaseCommand):
    help = "Crea o pone al día los permisos de módulo y los grupos de rol declarados en código (idempotente)."

    def add_arguments(self, parser):
        parser.add_argument("--database", default=DEFAULT_DB_ALIAS)
        parser.add_argument(
            "--podar", action="store_true", help="Borra los permisos de módulos que ya no se registran."
        )

    def handle(self, *args, database, podar, **opciones):
        resumen = sincronizar(usando=database, podar=podar)
        self.stdout.write(", ".join(f"{clave}: {valor}" for clave, valor in sorted(resumen.items())))
