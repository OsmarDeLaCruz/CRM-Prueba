"""Contraseña temporal (cimejal M17): quien administra la asigna al dar de alta o restablecer, y la cuenta tiene que
cambiarla antes de usar el sistema (djangom.web.middleware.CambioDeContrasenaMiddleware).

La marca vive en la base (ContrasenaTemporal) y, al entrar, se copia a la sesión: el middleware la lee en cada
petición sin consultar la base. La vista de «Cambiar mi contraseña» la trae djangom.web.urls_cuenta, o la pone el
proyecto; al guardar llama a `quitar_contrasena_temporal(usuario, request)` y, al abrirse, a `confirmar_marca(request)`.
"""

from django.apps import apps
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.utils import timezone

from .models import ContrasenaTemporal

# Marca en la sesión de una cuenta que entró con una contraseña temporal.
SESION_CONTRASENA_TEMPORAL = "djangom:contrasena_temporal"


def marcar_contrasena_temporal(usuario, por=None) -> None:
    """La contraseña de `usuario` la asignó alguien más (alta o restablecimiento): pedirá cambiarla al entrar.

    Con django-axes instalado también le quita el bloqueo por intentos fallidos (desde cualquier IP): la página de
    bloqueo le dice que pida una contraseña temporal, y tiene que servirle en ese momento, no 15 minutos después.
    Los intentos eran contra la contraseña que ya no existe.
    """
    ContrasenaTemporal.objects.update_or_create(
        usuario=usuario, defaults={"asignada_por": por, "asignada_en": timezone.now()}
    )
    # Con el usuario vacío, axes borraría los intentos de todas las cuentas.
    if apps.is_installed("axes") and usuario.get_username():
        from axes.utils import reset as reset_axes

        reset_axes(username=usuario.get_username())


def quitar_contrasena_temporal(usuario, request=None) -> None:
    """La cuenta ya cambió su contraseña: se borra la marca de la base y, con `request`, la de su sesión."""
    ContrasenaTemporal.objects.filter(usuario=usuario).delete()
    if request is not None and hasattr(request, "session"):
        request.session.pop(SESION_CONTRASENA_TEMPORAL, None)


def tiene_contrasena_temporal(usuario) -> bool:
    return ContrasenaTemporal.objects.filter(usuario=usuario).exists()


def confirmar_marca(request) -> bool:
    """Confirma contra la base la marca de la sesión (1 consulta, solo en la página de cambio): si alguien la quitó,
    la página deja de exigir el cambio. Devuelve si el cambio sigue siendo obligatorio."""
    sesion = getattr(request, "session", None)
    if sesion is None or not sesion.get(SESION_CONTRASENA_TEMPORAL):
        return False
    if request.user.is_authenticated and tiene_contrasena_temporal(request.user):
        return True
    sesion.pop(SESION_CONTRASENA_TEMPORAL, None)
    return False


@receiver(user_logged_in, dispatch_uid="djangom_web_contrasena_temporal_al_entrar")
def contrasena_temporal_al_entrar(sender, request=None, user=None, **kwargs):
    """Al entrar, la marca de contraseña temporal pasa a la sesión: el middleware la lee en cada petición
    sin consultar la base (1 consulta, solo al iniciar sesión)."""
    sesion = getattr(request, "session", None)
    if sesion is None or user is None:
        return
    if tiene_contrasena_temporal(user):
        sesion[SESION_CONTRASENA_TEMPORAL] = True
    else:
        sesion.pop(SESION_CONTRASENA_TEMPORAL, None)
