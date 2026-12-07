from django.core.management.base import BaseCommand

from djangom.bandeja.mantenimiento import barrer


class Command(BaseCommand):
    help = "Reintentos vencidos y retención de la bandeja. Para cron, cuando el CRM no corre Procrastinate."

    def handle(self, *args, **opciones):
        self.stdout.write(str(barrer()))
