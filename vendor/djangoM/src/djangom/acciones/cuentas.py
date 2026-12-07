"""Cuentas de servicio: la identidad con la que corren automatizaciones e integraciones."""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.text import slugify

from djangom import permisos

from .models import CuentaDeServicio


def crear_cuenta_de_servicio(nombre: str, rol: str, *, descripcion: str = "", creada_por=None):
    """Un usuario `servicio-<nombre>` con el rol dado y sin contraseña utilizable: no entra por el login, solo por
    token. Devuelve el usuario."""
    clave = slugify(nombre)
    if not clave:
        raise ValueError("La cuenta de servicio necesita un nombre.")
    with transaction.atomic():
        usuario = get_user_model().objects.create_user(username=f"servicio-{clave}", password=None)
        CuentaDeServicio.objects.create(usuario=usuario, descripcion=descripcion, creada_por=creada_por)
        permisos.asignar_rol(usuario, rol)
    return usuario
