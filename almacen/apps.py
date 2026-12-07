from django.apps import AppConfig


class AlmacenConfig(AppConfig):
    name = "almacen"
    verbose_name = "Almacén"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import vistas

        from . import vistas_apartados, vistas_conteo, vistas_inventario, vistas_movimientos

        P = vistas.Predefinida
        # «pestana» elige Existencias o Material solicitado y «exportar» descarga: ninguno define la vista.
        vistas.registrar("almacen:inventario", [
            P("Todas las claves"), P("Con existencia", "modo=con"), P("Bajo mínimo", "modo=bajo_minimo"),
            P("Con apartado", "modo=apartados"),
        ], contar=vistas_inventario.contar, permiso="inventario.ver", ignorar=["pestana", "exportar"])  # fmt: skip
        # Sin periodo en la consulta, movimientos muestra este mes; «Mes pasado» es atajo de calendario.
        vistas.registrar("almacen:movimientos", [
            P("Este mes"), P("Entradas", "tipo=entradas"), P("Salidas", "tipo=salidas"), P("Ajustes", "tipo=ajuste"),
            P("Mes pasado", "periodo=mes_pasado"),
        ], contar=vistas_movimientos.contar, permiso="movimientos.ver", ignorar=["exportar"])  # fmt: skip
        vistas.registrar("almacen:apartados", [
            P("Activos"), P("Pendientes", "etapa=pendiente"), P("En preparación", "etapa=en_preparacion"),
            P("Listos para envío", "etapa=listo_envio"), P("Vencidos", "estado=vencido"), P("Todos", "estado=todos"),
        ], contar=vistas_apartados.contar, permiso="inventario.ver")  # fmt: skip
        vistas.registrar("almacen:conteos", [
            P("Todos"), P("Abiertos", "estado=abierto"), P("Aplicados", "estado=aplicado"),
        ], contar=vistas_conteo.contar, permiso="inventario.ver")  # fmt: skip
