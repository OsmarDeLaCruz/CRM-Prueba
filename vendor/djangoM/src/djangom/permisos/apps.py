from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _sincronizar_al_migrar(sender, using="default", **kwargs):
    from .nucleo import sincronizar

    sincronizar(usando=using)


class PermisosConfig(AppConfig):
    name = "djangom.permisos"
    label = "djangom_permisos"
    verbose_name = "Permisos"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        # Como los permisos de los modelos de Django: cada `migrate` deja los grupos como dice el código.
        post_migrate.connect(_sincronizar_al_migrar, sender=self, dispatch_uid="djangom_permisos_sincronizar")
        from djangom.conf import ajuste

        from ._registro import registrar_modulo

        # Módulo de las acciones de roles y usuarios (acciones.py): ver la lista, administrar las cuentas. Sin él en un
        # rol, solo un administrador las toca. Un proyecto con su propio módulo de usuarios pone su clave en
        # PERMISOS_MODULO_USUARIOS y PERMISOS_REGISTRAR_USUARIOS=False.
        if ajuste("PERMISOS_REGISTRAR_USUARIOS", True):
            registrar_modulo(
                ajuste("PERMISOS_MODULO_USUARIOS", "usuarios"), ajuste("PERMISOS_NOMBRE_USUARIOS", "Usuarios")
            )
        _invalidar_al_cambiar()


def _invalidar_al_cambiar():
    """Lo que cambia el rol o los permisos de alguien invalida la caché de permisos (memoria.py) para todos."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.db.models.signals import m2m_changed, post_delete, post_save

    from .memoria import invalidar

    User = get_user_model()
    relaciones = [Group.permissions.through]
    for nombre in ("groups", "user_permissions"):
        if hasattr(User, nombre):
            relaciones.append(getattr(User, nombre).through)
    for i, through in enumerate(relaciones):
        m2m_changed.connect(invalidar, sender=through, dispatch_uid=f"djangom_permisos_memoria_m2m_{i}")
    post_save.connect(invalidar, sender=Group, dispatch_uid="djangom_permisos_memoria_grupo")
    post_delete.connect(invalidar, sender=Group, dispatch_uid="djangom_permisos_memoria_grupo_borrado")
    from .models import AjusteDePermisos

    post_save.connect(invalidar, sender=AjusteDePermisos, dispatch_uid="djangom_permisos_memoria_ajuste")
    post_delete.connect(invalidar, sender=AjusteDePermisos, dispatch_uid="djangom_permisos_memoria_ajuste_borrado")
