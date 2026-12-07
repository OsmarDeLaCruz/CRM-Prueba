"""Admin de almacén: lectura para depurar. Los apartados solo cambian por servicios.py (llevan su reserva)."""

from django.contrib import admin

from . import models as m


@admin.register(m.Marca)
class MarcaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "activa")
    search_fields = ("nombre",)


@admin.register(m.Ubicacion)
class UbicacionAdmin(admin.ModelAdmin):
    list_display = ("clave", "almacen", "descripcion", "activa")
    list_filter = ("almacen",)


@admin.register(m.FichaProducto)
class FichaProductoAdmin(admin.ModelAdmin):
    list_display = ("producto", "marca", "linea", "nota_ubicacion", "costo_ultimo", "moneda_costo", "es_equipo")
    list_filter = ("marca", "es_equipo")
    search_fields = ("producto__codigo", "producto__nombre")
    raw_id_fields = ("producto",)


@admin.register(m.Equivalencia)
class EquivalenciaAdmin(admin.ModelAdmin):
    list_display = ("clave_alterna", "producto", "fuente")
    search_fields = ("clave_alterna", "producto__codigo")
    raw_id_fields = ("producto",)


@admin.register(m.Apartado)
class ApartadoAdmin(admin.ModelAdmin):
    list_display = ("producto", "cantidad", "consumido", "cliente", "origen", "origen_folio", "estado", "etapa",
                    "creado")
    list_filter = ("estado", "origen", "etapa", "razon_social")
    search_fields = ("producto__codigo", "cliente__nombre")
    raw_id_fields = ("producto", "cliente", "cotizacion", "orden_trabajo", "material_ot", "remision",
                     "partida_remision")

    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return False
