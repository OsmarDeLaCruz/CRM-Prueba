from django.core.management.base import BaseCommand

from djangom.meta.mantenimiento import barrer


class Command(BaseCommand):
    help = "Tokens por vencer, eventos sin enrutar y retención de Meta. Para cron, cuando el CRM no corre Procrastinate."

    def handle(self, *args, **opciones):
        self.stdout.write(str(barrer()))
