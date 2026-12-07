from django.apps import AppConfig, apps

MODULO = "meta"


class MetaConfig(AppConfig):
    name = "djangom.meta"
    label = "djangom_meta"
    verbose_name = "Meta"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos

        # Sin URL en el menú: la única pantalla es el alta, apagada por defecto. «ver» lee cuentas y eventos, «administrar»
        # toca tokens, eventos y altas.
        permisos.registrar_modulo(MODULO, "Meta")
        if apps.is_installed("procrastinate.contrib.django"):
            from procrastinate.contrib.django import app

            from .tareas import NAMESPACE, crear_blueprint

            app.add_tasks_from(crear_blueprint(), namespace=NAMESPACE)
