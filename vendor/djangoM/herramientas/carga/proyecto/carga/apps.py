from django.apps import AppConfig


class CargaConfig(AppConfig):
    name = "carga"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos

        # «jefe» administra todo; «vendedor» edita y, con el alcance por responsable, solo ve lo suyo.
        # Los módulos que no existen en el registro se ignoran al sincronizar.
        modulos = list(permisos.registro.modulos)
        permisos.registrar_rol("jefe", "Jefe", dict.fromkeys(modulos, "administrar"))
        permisos.registrar_rol("vendedor", "Vendedor", dict.fromkeys(modulos, "editar"))
