from django.apps import AppConfig, apps

from djangom.conf import ajuste

MODULO = "automatizaciones"
# Leer y marcar los avisos propios. Aparte de «automatizaciones» para que quien solo recibe avisos no vea las reglas:
# todo rol que reciba avisos lleva {"avisos": "ver"}.
MODULO_AVISOS = "avisos"


def registrar_permisos() -> None:
    """Registra los módulos «automatizaciones» y «avisos», con su entrada de menú (las pantallas de la fase E: el
    proyecto monta `djangom.automatizaciones.urls`). Corre en ready() salvo con DJANGOM["AUTOMATIZACIONES_PERMISOS"] =
    False; el proyecto puede llamarla desde su ready()."""
    from djangom import permisos

    app = "djangom_automatizaciones"
    permisos.registrar_modulo(
        MODULO, "Automatizaciones", url=f"{app}:reglas", modelos=[f"{app}.regla", f"{app}.bot", f"{app}.conocimiento"]
    )
    permisos.registrar_modulo(
        MODULO_AVISOS, "Avisos", url=f"{app}:avisos", modelos=[f"{app}.aviso", f"{app}.aprobacion"]
    )


class AutomatizacionesConfig(AppConfig):
    name = "djangom.automatizaciones"
    label = "djangom_automatizaciones"
    verbose_name = "Automatizaciones"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.core import checks

        from .checks import revisar_bots_sin_alcance

        checks.register(revisar_bots_sin_alcance, checks.Tags.database)
        if ajuste("AUTOMATIZACIONES_PERMISOS", True):
            registrar_permisos()
        # Fase F: el `flujos.py` de cada app registra sus @flujo; su Regla se sincroniza al migrar.
        from django.db.models.signals import post_migrate
        from django.utils.module_loading import autodiscover_modules

        from .flujos import al_migrar

        autodiscover_modules("flujos")
        post_migrate.connect(al_migrar, sender=self, dispatch_uid="djangom_automatizaciones_flujos")
        # Con la cola instalada, sus trabajos se suman a la app de Procrastinate del proyecto. Sirve en cualquier
        # orden de INSTALLED_APPS: antes de su ready() la app es un blueprint que Procrastinate copia al arrancar.
        if apps.is_installed("procrastinate.contrib.django"):
            from procrastinate.contrib.django import app

            from .tareas import NAMESPACE, crear_blueprint

            app.add_tasks_from(crear_blueprint(), namespace=NAMESPACE)
