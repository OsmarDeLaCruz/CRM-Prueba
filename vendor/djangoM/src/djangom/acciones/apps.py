from django.apps import AppConfig
from django.utils.module_loading import autodiscover_modules

from djangom.conf import ajuste

# Tokens de agente y confirmaciones: «ver» lista los propios, «editar» crea y revoca tokens y decide confirmaciones.
MODULO = "agentes"


def registrar_permisos() -> None:
    """Registra el módulo «agentes». Corre en ready() salvo con DJANGOM["ACCIONES_PERMISOS"] = False; el proyecto
    puede llamarla desde su ready() con su propia entrada de menú."""
    from djangom import permisos

    permisos.registrar_modulo(MODULO, "Agentes")


class AccionesConfig(AppConfig):
    name = "djangom.acciones"
    label = "djangom_acciones"
    verbose_name = "Acciones"
    default_auto_field = "django.db.models.BigAutoField"
    # Lo revisa djangom_check (djangom.despliegue.requisitos).
    djangom_requiere = {"ACCIONES_AGENTES": "sin él, el alcance de los agentes queda abierto (modo de construcción)."}

    def ready(self):
        if ajuste("ACCIONES_PERMISOS", True):
            registrar_permisos()
        # Como admin.py: el `acciones.py` de cada app instalada registra lo suyo al arrancar.
        autodiscover_modules("acciones")
