from django.apps import AppConfig


class OperacionConfig(AppConfig):
    name = "operacion"
    verbose_name = "Operación"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import vistas

        from . import vistas_equipos, vistas_ot, vistas_remisiones

        P = vistas.Predefinida
        # «lista=1» solo salta el tablero del taller: no define la vista.
        vistas.registrar("operacion:ordenes_trabajo", [
            P("Todas"), P("Abiertas", "estado=abiertas"), P("En taller", "estado=en_proceso"),
            P("Esperando material", "estado=esperando_material"), P("Mías", "asignado=yo&estado=abiertas"),
            P("Sin asignar", "asignado=sin&estado=abiertas"),
        ], contar=vistas_ot.contar, permiso="ordenes_trabajo.ver", ignorar=["lista"])  # fmt: skip
        vistas.registrar("operacion:equipos", [
            P("Todas"), P("Borradores", "estado=borrador"), P("Validadas", "estado=validado"),
            P("Entregadas", "estado=entregado"),
        ], contar=vistas_equipos.contar, permiso="equipos.ver", ignorar=["serie"])  # fmt: skip
        vistas.registrar("operacion:remisiones", [
            P("Todas"), P("Abiertas", "estado=abierta"), P("Por facturar", "estado=pendiente_facturar"),
            P("Préstamos vencidos", "estado=vencida"), P("Facturadas", "estado=facturada"),
        ], contar=vistas_remisiones.contar, permiso="remisiones.ver", ignorar=["orden"])  # fmt: skip
