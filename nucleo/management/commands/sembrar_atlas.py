"""Siembra los datos de prueba con tema Atlas FC (después de `sembrar_demo`) y escribe un txt con los accesos.

    manage.py sembrar_atlas --salida accesos_prueba.txt

Las contraseñas se generan al azar y solo salen en el txt (que está en .gitignore): es un secreto de prueba.
"""

import os
import secrets
import stat

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from nucleo import demo_atlas


class Command(BaseCommand):
    help = "Siembra clientes, productos, ventas y usuarios de prueba con tema Atlas FC."

    def add_arguments(self, parser):
        parser.add_argument("--salida", default="accesos_prueba.txt", help="Archivo donde dejar los accesos.")

    def handle(self, *args, salida, **opciones):
        if not get_user_model().objects.filter(username="direccion@demo.coebsa.mx").exists():
            raise CommandError("Corre antes `sembrar_demo`.")
        creadas = demo_atlas.sembrar(self.stdout, lambda: secrets.token_urlsafe(14))
        if not creadas:
            self.stdout.write("Usuarios Atlas: ya existían, sin cambios (no se escribió el txt).")
            return
        lineas = ["ACCESOS DE PRUEBA - CRM (tema Atlas FC)", "Solo para pruebas; no compartir ni subir a git.", "",
                  f"{'Rol':<18}{'Usuario (correo)':<34}Contraseña"]
        lineas += [f"{rol:<18}{correo:<34}{contrasena}" for _, rol, correo, contrasena in creadas]
        descriptor = os.open(salida, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            archivo.write("\n".join(lineas) + "\n")
        self.stdout.write(self.style.SUCCESS(f"{len(creadas)} usuarios Atlas creados; accesos en {salida}."))
