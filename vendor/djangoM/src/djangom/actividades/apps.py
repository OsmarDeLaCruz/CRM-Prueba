from django.apps import AppConfig

from djangom.conf import ajuste

MODULO = "actividades"


def alcance(usuario, qs):
    """«Solo las mías» salvo administrar: las que tiene a su cargo y las que creó para alguien más."""
    from django.db.models import Q

    from djangom.permisos import nivel_de

    if nivel_de(usuario, MODULO) == "administrar":
        return qs
    return qs.filter(Q(responsable=usuario) | Q(creada_por=usuario))


def registrar_permisos() -> None:
    """Registra el módulo «actividades» y su alcance por fila. Corre en ready() salvo con
    DJANGOM["ACTIVIDADES_PERMISOS"] = False; el proyecto puede llamarla desde su propio ready()."""
    from djangom import permisos

    from .models import Actividad

    permisos.registrar_modulo(MODULO, "Actividades", url="djangom_actividades:agenda", modelos=[Actividad])
    permisos.registrar_alcance(Actividad, alcance)


class ActividadesConfig(AppConfig):
    name = "djangom.actividades"
    label = "djangom_actividades"
    verbose_name = "Actividades"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        if ajuste("ACTIVIDADES_PERMISOS", True):
            registrar_permisos()
