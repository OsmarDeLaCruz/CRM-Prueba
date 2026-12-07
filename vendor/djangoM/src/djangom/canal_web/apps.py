from django.apps import AppConfig


def alcance_por_bandeja(usuario, qs):
    """Lo ve quien ve la bandeja. `heredar_alcance` solo sigue llaves foráneas, y `identidad` es uno a uno."""
    from djangom import permisos
    from djangom.bandeja.models import Bandeja

    return qs.filter(identidad__bandeja__in=permisos.visibles(usuario, Bandeja).values("pk"))


class CanalWebConfig(AppConfig):
    name = "djangom.canal_web"
    label = "djangom_canal_web"
    verbose_name = "Canal web"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.bandeja import canales

        from .canal import CanalWeb

        # Sin módulo de permisos propio: un visitante es parte de la bandeja, y lo ve quien ve la bandeja.
        canales.registrar(CanalWeb)
        permisos.registrar_alcance(self.get_model("VisitanteWeb"), alcance_por_bandeja)
