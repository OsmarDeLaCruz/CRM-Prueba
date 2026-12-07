"""Crea en esta base las cuentas de un JSON hecho con `exportar_cuentas` (las que ya existen no se tocan).

    manage.py importar_cuentas cuentas.json --simular     # solo el informe
    manage.py importar_cuentas cuentas.json
"""

import json

from django.core.management.base import BaseCommand, CommandError

from nucleo import cuentas


class Command(BaseCommand):
    help = "Importa cuentas de usuario de un JSON de exportar_cuentas."

    def add_arguments(self, parser):
        parser.add_argument("archivo")
        parser.add_argument("--simular", action="store_true", help="No guarda nada: solo el informe.")

    def handle(self, *args, archivo, simular, **opciones):
        try:
            with open(archivo, encoding="utf-8") as f:
                datos = json.load(f)
        except OSError as e:
            raise CommandError(f"No se pudo leer {archivo}: {e}") from e
        try:
            informe = cuentas.cargar(datos, simular=simular)
        except ValueError as e:
            raise CommandError(str(e)) from e
        etiqueta = "por crear" if simular else "creadas"
        self.stdout.write(f"  {len(informe['creadas'])} cuentas {etiqueta}: {', '.join(informe['creadas']) or '—'}")
        if informe["existentes"]:
            self.stdout.write(f"  {len(informe['existentes'])} ya existían y no se tocaron: {', '.join(informe['existentes'])}")
        for aviso in informe["avisos"]:
            self.stdout.write(self.style.WARNING(f"  aviso: {aviso}"))
        self.stdout.write(self.style.SUCCESS("Simulación terminada." if simular else "Cuentas importadas."))
