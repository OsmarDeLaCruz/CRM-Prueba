"""Tarea diaria (cron en producción): préstamos y pruebas con la fecha límite pasada quedan «vencida» y los
apartados vencidos se liberan. Antes lo disparaba el navegador al abrir el listado de remisiones.

    0 6 * * *  cd /srv/coebsa && uv run python manage.py marcar_vencimientos
"""

from django.core.management.base import BaseCommand

from almacen import servicios as almacen
from operacion import servicios as operacion


class Command(BaseCommand):
    help = "Marca vencidas las remisiones de préstamo y prueba y libera los apartados vencidos."

    def handle(self, *args, **opciones):
        remisiones = operacion.marcar_vencidas()
        apartados = almacen.marcar_vencidos()
        self.stdout.write(f"Remisiones vencidas: {remisiones}. Apartados vencidos: {apartados}.")
