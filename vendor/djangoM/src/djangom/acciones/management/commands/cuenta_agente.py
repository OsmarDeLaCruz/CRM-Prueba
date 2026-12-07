"""La cuenta de servicio con la que un agente opera el CRM por la terminal:

    python manage.py cuenta_agente --rol <rol> [--nombre agente]

Idempotente: la crea si no existe y, si existe, le deja el rol pedido. Nunca tiene contraseña utilizable (no entra por
el login) ni es superusuario o staff: lo que puede hacer es lo de su rol y el alcance de `ACCIONES_AGENTES`. Se usa con
`accion ejecutar ... --usuario agente` y con los arreglos; nunca con `--token` en la línea de comandos, que queda en el
historial del shell. Una cuenta desactivada se queda así: la desactivó una persona.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from djangom import permisos
from djangom.acciones.models import CuentaDeServicio
from djangom.permisos import registro


class Command(BaseCommand):
    help = "Crea o actualiza la cuenta de servicio del agente (sin contraseña) con un rol."

    def add_arguments(self, parser):
        parser.add_argument("--rol", required=True, help="Clave del rol registrado en el CRM.")
        parser.add_argument("--nombre", default="agente", help="Nombre de usuario de la cuenta (default: agente).")
        parser.add_argument("--descripcion", default="Agente por la terminal (SSH).")

    def handle(self, *args, **opciones):
        rol, nombre = opciones["rol"], opciones["nombre"].strip()
        if not nombre:
            raise CommandError("--nombre no puede ir vacío.")
        if rol not in registro.roles:
            validos = ", ".join(sorted(registro.roles)) or "ninguno registrado"
            raise CommandError(f"No existe el rol {rol!r} (roles: {validos}).")
        modelo = get_user_model()
        with transaction.atomic():
            usuario = modelo.objects.filter(**{modelo.USERNAME_FIELD: nombre}).select_for_update().first()
            creada = usuario is None
            if creada:
                usuario = modelo(**{modelo.USERNAME_FIELD: nombre})
            elif not CuentaDeServicio.objects.filter(usuario=usuario).exists():
                raise CommandError(f"{nombre!r} es la cuenta de una persona, no de servicio: elige otro --nombre.")
            usuario.set_unusable_password()
            usuario.is_superuser = usuario.is_staff = False
            usuario.save()
            if creada:
                CuentaDeServicio.objects.create(usuario=usuario, descripcion=opciones["descripcion"][:200])
            permisos.asignar_rol(usuario, rol)
        activa = "si" if usuario.is_active else "no (la desactivó una persona; actívala en el CRM si procede)"
        self.stdout.write(f"cuenta {nombre} {'creada' if creada else 'actualizada'}  rol={rol}  activa={activa}  "
                          "contrasena=inutilizable")  # fmt: skip
        self.stdout.write(f"uso: manage.py accion ejecutar <accion> --usuario {nombre} --datos '{{...}}' --simular")
