from django.apps import AppConfig


class WebConfig(AppConfig):
    name = "djangom.web"
    label = "djangom_web"
    verbose_name = "Web"
    default_auto_field = "django.db.models.BigAutoField"
    # Recomendados en MIDDLEWARE (djangom_check); SesionAbsolutaMiddleware solo con WEB_SESION_ABSOLUTA_HORAS.
    djangom_middleware = (
        "djangom.web.middleware.SinNulosMiddleware",
        "djangom.web.middleware.SinCacheMiddleware",
        "djangom.web.middleware.QuienRespondeMiddleware",
        "djangom.web.middleware.SoloPostAPantallaMiddleware",
        "djangom.web.middleware.SesionRequeridaMiddleware",
        "djangom.web.middleware.CambioDeContrasenaMiddleware",
    )

    def ready(self):
        from django.core import checks

        from . import contrasena_temporal, middleware  # noqa: F401  (conectan las señales de login)
        from .checks import revisar_mi_cuenta

        checks.register(revisar_mi_cuenta, checks.Tags.security)
