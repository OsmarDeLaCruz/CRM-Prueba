from django.apps import AppConfig


class AbastoConfig(AppConfig):
    name = "abasto"
    verbose_name = "Abasto"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import vistas

        from . import vistas_ordenes, vistas_solicitudes

        P = vistas.Predefinida
        vistas.registrar("compras:ordenes", [
            P("Todas"), P("Por autorizar", "estado=borrador"), P("Autorizadas", "estado=autorizada"),
            P("Por recibir", "estado=enviada"), P("Recibidas en parte", "estado=recibida_parcial"),
        ], contar=vistas_ordenes.contar, permiso="ordenes_compra.ver")  # fmt: skip
        vistas.registrar("compras:solicitudes", [
            P("Todas"), P("Pendientes", "estado=pendiente"), P("Urgentes", "urgencia=urgente"),
            P("En cotización", "estado=en_cotizacion"), P("Autorizadas", "estado=autorizada"),
        ], contar=vistas_solicitudes.contar, permiso="ordenes_compra.ver")  # fmt: skip
