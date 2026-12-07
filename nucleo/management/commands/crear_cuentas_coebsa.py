"""Crea las cuentas iniciales de COEBSA (nucleo.cuentas_iniciales) con una contraseña temporal cada una.

    manage.py crear_cuentas_coebsa --simular
    manage.py crear_cuentas_coebsa --salida contrasenas.txt

Como al dar de alta desde Configuración › Usuarios: contraseña temporal de 16 caracteres, que la cuenta cambia al
entrar. Las que ya existen no se tocan. Las contraseñas solo salen en el archivo de `--salida` (solo su dueño lo lee):
es un secreto, se comparte y se borra.
"""

import os
import stat

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from djangom import permisos
from djangom.web.contrasena_temporal import marcar_contrasena_temporal

from nucleo.cuentas_iniciales import CUENTAS
from nucleo.models import FichaUsuario
from nucleo.vistas_configuracion import contrasena_temporal


class Command(BaseCommand):
    help = "Crea las cuentas iniciales de COEBSA con contraseña temporal."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="No guarda nada: solo dice qué crearía.")
        parser.add_argument("--salida", help="Archivo de texto donde dejar las contraseñas temporales.")

    def handle(self, *args, simular, salida, **opciones):
        if not simular and not salida:
            raise CommandError("Indica --salida con el archivo de contraseñas (o --simular).")
        User = get_user_model()
        creadas, existentes = [], []
        with transaction.atomic():
            for correo, nombre, apellidos, rol in CUENTAS:
                if (
                    User.objects.filter(username__iexact=correo).exists()
                    or User.objects.filter(email__iexact=correo).exists()
                ):
                    existentes.append(correo)
                    continue
                contrasena = contrasena_temporal()
                usuario = User.objects.create_user(username=correo, email=correo, password=contrasena,
                                                   first_name=nombre, last_name=apellidos)  # fmt: skip
                permisos.asignar_rol(usuario, rol)
                FichaUsuario.objects.get_or_create(usuario=usuario)
                marcar_contrasena_temporal(usuario)
                creadas.append((correo, f"{nombre} {apellidos}".strip(), rol, contrasena))
            if simular:
                transaction.set_rollback(True)
        etiqueta = "por crear" if simular else "creadas"
        self.stdout.write(f"  {len(creadas)} cuentas {etiqueta}: {', '.join(c[0] for c in creadas) or '—'}")
        if existentes:
            self.stdout.write(f"  {len(existentes)} ya existían y no se tocaron: {', '.join(existentes)}")
        if simular or not creadas:
            return
        descriptor = os.open(salida, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
        os.chmod(salida, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(descriptor, "w", encoding="utf-8") as f:
            f.write(
                "Contraseñas temporales de COEBSA: cada cuenta la cambia al entrar. Compártelas por separado y borra este archivo.\n\n"
            )
            for correo, nombre, rol, contrasena in creadas:
                f.write(f"{nombre} ({rol})\n  Usuario: {correo}\n  Contraseña temporal: {contrasena}\n\n")
        self.stdout.write(self.style.SUCCESS(f"Contraseñas en {salida}. Es un secreto: bórralo al terminar."))
