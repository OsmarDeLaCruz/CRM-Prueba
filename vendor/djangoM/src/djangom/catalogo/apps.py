from django.apps import AppConfig


class CatalogoConfig(AppConfig):
    name = "djangom.catalogo"
    label = "djangom_catalogo"
    verbose_name = "Catálogo"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste

        # Módulo «catalogo» (ver: listado, detalle y búsqueda; editar: altas, cambios, precios e importar; administrar:
        # ajuste masivo). Un proyecto que lo cuelga de un módulo suyo pone CATALOGO_MODULO con esa clave y
        # CATALOGO_REGISTRAR_MODULO=False.
        clave = ajuste("CATALOGO_MODULO", "catalogo")
        if ajuste("CATALOGO_REGISTRAR_MODULO", True):
            permisos.registrar_modulo(clave, ajuste("CATALOGO_NOMBRE", "Catálogo"), ajuste("CATALOGO_URL", ""))
        permisos.declarar_modelos(clave, self.get_models())
