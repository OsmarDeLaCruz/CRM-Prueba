"""Admin de finanzas: lectura para depurar. Costos y comisiones solo cambian por servicios.py."""

from django.contrib import admin

from . import models as m


class PartidaCostoEnLinea(admin.TabularInline):
    model = m.PartidaCosto
    extra = 0
    raw_id_fields = ("producto",)


@admin.register(m.CostoVenta)
class CostoVentaAdmin(admin.ModelAdmin):
    list_display = ("documento_folio", "razon_social", "cliente", "fecha", "ingreso", "moneda", "estado_revision",
                    "utilidad_real", "cancelada_en")
    list_filter = ("estado_revision", "razon_social", "moneda")
    search_fields = ("documento_folio", "cliente__nombre")
    raw_id_fields = ("cotizacion_raiz", "cotizacion", "remision", "cliente")
    readonly_fields = ("costo_estimado", "costo_real", "utilidad_real", "revisado_en", "revisado_por", "cobrada_en",
                       "cancelada_en")
    inlines = [PartidaCostoEnLinea]


@admin.register(m.EsquemaComision)
class EsquemaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "tipo", "momento", "porcentaje", "porcentaje_utilidad", "vendedor", "activo")
    list_filter = ("tipo", "momento", "activo")


@admin.register(m.Comision)
class ComisionAdmin(admin.ModelAdmin):
    list_display = ("periodo", "vendedor", "costo_venta", "base_calculo", "monto_base", "porcentaje_aplicado",
                    "monto_comision", "estado")
    list_filter = ("estado", "periodo")
    raw_id_fields = ("costo_venta",)


@admin.register(m.PeriodoComision)
class PeriodoAdmin(admin.ModelAdmin):
    list_display = ("periodo", "cerrado_en", "cerrado_por", "comisiones")
