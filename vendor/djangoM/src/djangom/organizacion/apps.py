from django.apps import AppConfig, apps

MODULO = "organizacion"


class OrganizacionConfig(AppConfig):
    name = "djangom.organizacion"
    label = "djangom_organizacion"
    verbose_name = "Organizaciones"
    default_auto_field = "django.db.models.BigAutoField"
    djangom_middleware = ("djangom.organizacion.middleware.OrganizacionMiddleware",)

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste

        from .activa import alcance_de_documento, alcance_de_organizacion
        from .mixin import PorOrganizacion

        # Módulo «organizacion»: ver (las suyas y elegir la activa) y administrar (altas, cambios, miembros). Sin url: el
        # menú no cambia en un CRM de una sola organización; el proyecto pone el enlace si lo quiere.
        permisos.registrar_modulo(
            MODULO,
            ajuste("ORGANIZACION_NOMBRE", "Organizaciones"),
            modelos=[self.get_model("Organizacion"), self.get_model("Membresia")],
        )
        permisos.registrar_alcance(self.get_model("Organizacion"), alcance_de_organizacion)
        for modelo in apps.get_models():
            if issubclass(modelo, PorOrganizacion):
                permisos.registrar_restriccion(modelo, alcance_de_documento)
