"""Puerta de los arreglos en masa para el envoltorio `herramientas/crm`:

    python manage.py arreglo --lista
    python manage.py arreglo <comando> [argumentos del arreglo...]

Corre `<comando>` solo si hereda de `djangom.acciones.arreglos.Arreglo`. La revisión vive aquí, en el servidor, y no
en el envoltorio: el envoltorio no puede saber qué es cada comando, y así `arreglo shell` o `arreglo migrate` se
rechazan aunque alguien arme la llamada a mano.
"""

import argparse

from django.core.management import call_command, get_commands, load_command_class
from django.core.management.base import BaseCommand, CommandError

from djangom.acciones.arreglos import es_arreglo


def arreglos() -> list[str]:
    return [nombre for nombre, app in sorted(get_commands().items()) if isinstance(app, str) and _es(app, nombre)]


def _es(app: str, nombre: str) -> bool:
    try:
        return es_arreglo(load_command_class(app, nombre))
    except Exception:  # noqa: BLE001 - un comando ajeno que no carga no es un arreglo
        return False


class Command(BaseCommand):
    help = "Corre un arreglo en masa (comando que hereda de Arreglo) o lista los disponibles."

    def add_arguments(self, parser):
        parser.add_argument("--lista", action="store_true", help="Lista los arreglos disponibles.")
        parser.add_argument("comando", nargs="?")
        parser.add_argument("argumentos", nargs=argparse.REMAINDER)

    def handle(self, *args, **opciones):
        if opciones["lista"]:
            lista = arreglos()
            for nombre in lista:
                self.stdout.write(nombre)
            self.stdout.write(f"{len(lista)} arreglos.")
            return
        comando = opciones["comando"]
        if not comando:
            raise CommandError("Falta el comando del arreglo (o --lista).")
        app = get_commands().get(comando)
        if not isinstance(app, str) or not _es(app, comando):
            raise CommandError(f"{comando!r} no es un arreglo (no hereda de Arreglo): no se corre por esta puerta.")
        call_command(load_command_class(app, comando), *opciones["argumentos"], stdout=self.stdout._out,
                     stderr=self.stderr._out)  # fmt: skip
