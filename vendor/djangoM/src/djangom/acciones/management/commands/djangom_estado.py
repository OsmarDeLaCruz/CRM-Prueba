"""Estado del CRM para quien lo opera de fuera, solo lectura: versión de djangom y migraciones pendientes.

    python manage.py djangom_estado
"""

from importlib.metadata import PackageNotFoundError, version

import django
from django.core.management.base import BaseCommand
from django.db import connections
from django.db.migrations.executor import MigrationExecutor


class Command(BaseCommand):
    help = "Versión de djangom y migraciones pendientes (solo lectura)."

    def add_arguments(self, parser):
        parser.add_argument("--database", default="default")

    def handle(self, *args, **opciones):
        try:
            propia = version("djangom")
        except PackageNotFoundError:
            propia = "desconocida"
        self.stdout.write(f"djangom {propia}  django {django.get_version()}")
        executor = MigrationExecutor(connections[opciones["database"]])
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        self.stdout.write(f"migraciones pendientes: {len(plan)}")
        for migracion, _ in plan:
            self.stdout.write(f"  {migracion.app_label}.{migracion.name}")
