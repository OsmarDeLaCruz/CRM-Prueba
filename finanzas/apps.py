from django.apps import AppConfig


class FinanzasConfig(AppConfig):
    name = "finanzas"
    verbose_name = "Finanzas"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        """Pestañas de vistas guardadas: reproducen filtros que ya existen; cada contador usa la misma función que
        arma la lista (mismo alcance: empresa activa y, en comisiones, Ventas solo lo suyo)."""
        from djangom import vistas
        from djangom.pagos.fuentes import registrar_fuente

        from . import servicios, vistas_comisiones, vistas_costos

        registrar_fuente(servicios.fuente_costos())
        P = vistas.Predefinida
        vistas.registrar(
            "finanzas:costos",
            [P("Pendientes"), P("Confirmadas", "revision=confirmadas"), P("Todas", "revision=todas")],
            contar=vistas_costos.contar, permiso="costos.ver",
        )  # fmt: skip
        vistas.registrar(
            "finanzas:comisiones",
            [P("Este mes"), P("Mes pasado", "periodo=mes_pasado"), P("Este año", "periodo=este_anio")],
            contar=vistas_comisiones.contar, permiso="comisiones.ver",
        )  # fmt: skip
