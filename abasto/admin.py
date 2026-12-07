"""Admin de abasto: lectura para depurar. Las altas y cambios de negocio van por servicios.py."""

from django.contrib import admin

from . import models as m


@admin.register(m.Autorizador)
class AutorizadorAdmin(admin.ModelAdmin):
    list_display = ("usuario", "monto_maximo", "activo")


@admin.register(m.FichaProveedor)
class FichaProveedorAdmin(admin.ModelAdmin):
    list_display = ("contacto", "moneda", "dias_credito", "tiempo_entrega_dias", "descuento_fijo")
    raw_id_fields = ("contacto",)
    filter_horizontal = ("marcas",)


class PartidaSolicitudEnLinea(admin.TabularInline):
    model = m.PartidaSolicitud
    extra = 0
    raw_id_fields = ("producto", "material_ot", "partida_venta", "partida_compra")
    readonly_fields = ("cantidad_ordenada",)


@admin.register(m.SolicitudCompra)
class SolicitudCompraAdmin(admin.ModelAdmin):
    list_display = ("folio", "razon_social", "fecha", "origen", "urgencia", "estado", "orden_trabajo", "cotizacion")
    list_filter = ("estado", "origen", "urgencia", "razon_social")
    search_fields = ("folio",)
    raw_id_fields = ("cliente", "orden_trabajo", "cotizacion", "proveedor_sugerido")
    readonly_fields = ("folio", "estado", "motivo_rechazo", "atendida_por")
    inlines = [PartidaSolicitudEnLinea]


@admin.register(m.FichaOrdenCompra)
class FichaOrdenCompraAdmin(admin.ModelAdmin):
    list_display = ("orden", "razon_social", "para_cliente", "orden_trabajo", "primera_firma", "autorizada_por",
                    "autorizada_en")
    list_filter = ("razon_social",)
    raw_id_fields = ("orden", "para_cliente", "orden_trabajo", "cotizacion")


@admin.register(m.FichaRecepcion)
class FichaRecepcionAdmin(admin.ModelAdmin):
    list_display = ("recepcion", "factura_proveedor", "folio_fiscal", "folio_guia", "medio")
    raw_id_fields = ("recepcion",)
