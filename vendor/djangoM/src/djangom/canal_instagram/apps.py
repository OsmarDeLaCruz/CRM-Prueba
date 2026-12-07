from django.apps import AppConfig

OBJETO = "instagram"
SLUG = "instagram"


class CanalInstagramConfig(AppConfig):
    name = "djangom.canal_instagram"
    label = "djangom_canal_instagram"
    verbose_name = "Instagram"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.bandeja import canales
        from djangom.meta import enrutador, tokens

        from . import login, ruteo
        from .canal import CanalInstagram

        canales.registrar(CanalInstagram)
        enrutador.registrar_objeto(OBJETO, ruteo.manejar)
        tokens.registrar_renovador(login.VIA, login.renovar, verificar=login.verificar)
        permisos.heredar_alcance(self.get_model("ComentarioInstagram"), "bandeja")
