"""Escribe las cuentas de usuario de esta base en un JSON (contraseñas cifradas, roles, empresas) para llevarlas a otra.

    manage.py exportar_cuentas cuentas.json

El archivo trae las contraseñas cifradas de todas las cuentas: trátalo como un secreto y bórralo al terminar.
"""

import json
import os
import stat

from django.core.management.base import BaseCommand

from nucleo import cuentas


class Command(BaseCommand):
    help = "Exporta las cuentas de usuario a un JSON (para llevarlas a la base de producción)."

    def add_arguments(self, parser):
        parser.add_argument("salida")

    def handle(self, *args, salida, **opciones):
        datos = cuentas.exportar()
        descriptor = os.open(salida, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)  # solo su dueño
        os.chmod(salida, stat.S_IRUSR | stat.S_IWUSR)  # también si el archivo ya existía
        with os.fdopen(descriptor, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=1)
        self.stdout.write(self.style.SUCCESS(f"{len(datos['cuentas'])} cuentas en {salida}. Es un secreto: bórralo al terminar."))
