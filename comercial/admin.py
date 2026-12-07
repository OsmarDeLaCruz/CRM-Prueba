"""Admin de comercial: lectura para depurar. Las altas y cambios de negocio van por servicios.py."""

from django.contrib import admin

from . import models as m


@admin.register(m.Cotizacion)
class CotizacionAdmin(admin.ModelAdmin):
    list_display = ("folio", "version", "razon_social", "cliente", "estado", "total", "creado")
    list_filter = ("estado", "razon_social")
    search_fields = ("folio", "venta__cliente__nombre", "oc_cliente")
    readonly_fields = ("venta", "folio", "version", "padre", "convertida_en", "reemplazada_en", "seguimiento_desde")
    raw_id_fields = ("persona", "levantamiento")

    @admin.display(description="cliente")
    def cliente(self, obj):
        return obj.venta.cliente

    @admin.display(description="total")
    def total(self, obj):
        return f"{obj.venta.total} {obj.venta.moneda}"


@admin.register(m.PartidaCotizacion)
class PartidaCotizacionAdmin(admin.ModelAdmin):
    list_display = ("partida", "tipo", "marca", "tiempo_entrega")
    list_filter = ("tipo",)
    raw_id_fields = ("partida",)


@admin.register(m.Componente)
class ComponenteAdmin(admin.ModelAdmin):
    list_display = ("descripcion", "partida", "cantidad", "costo_unitario", "moneda", "requiere_compra")
    raw_id_fields = ("partida", "producto")


class ComponentePaqueteEnLinea(admin.TabularInline):
    model = m.ComponentePaquete
    extra = 0
    raw_id_fields = ("producto",)


@admin.register(m.PaqueteComponentes)
class PaqueteAdmin(admin.ModelAdmin):
    list_display = ("nombre", "activo", "creado")
    inlines = [ComponentePaqueteEnLinea]


@admin.register(m.FichaOportunidad)
class FichaOportunidadAdmin(admin.ModelAdmin):
    list_display = ("oportunidad", "razon_social", "categoria_forecast", "disponibilidad", "fecha_proxima_accion")
    list_filter = ("categoria_forecast", "razon_social")
    raw_id_fields = ("oportunidad",)


@admin.register(m.ResultadoSeguimiento)
class ResultadoAdmin(admin.ModelAdmin):
    list_display = ("nombre", "orden", "activo")


@admin.register(m.ProximaAccion)
class ProximaAccionAdmin(admin.ModelAdmin):
    list_display = ("nombre", "orden", "activo")


@admin.register(m.Levantamiento)
class LevantamientoAdmin(admin.ModelAdmin):
    list_display = ("folio", "razon_social", "cliente", "aplicacion", "estado", "fecha", "token_expira")
    list_filter = ("estado", "razon_social")
    search_fields = ("folio", "aplicacion", "fluido", "cliente__nombre")
    raw_id_fields = ("cliente", "persona")
    readonly_fields = ("folio", "token", "token_expira", "enviado_por_cliente_en", "seleccionado_por",
                       "seleccionado_fecha")


@admin.register(m.FichaCliente)
class FichaClienteAdmin(admin.ModelAdmin):
    list_display = ("contacto", "codigo", "dias_credito", "moneda", "es_cuenta_clave", "portal_activo")
    list_filter = ("es_cuenta_clave", "portal_activo")
    search_fields = ("contacto__nombre", "codigo")
    raw_id_fields = ("contacto",)


@admin.register(m.PiezaPortal)
class PiezaPortalAdmin(admin.ModelAdmin):
    list_display = ("cliente", "producto", "alias_cliente", "equipo_relacionado", "activo")
    raw_id_fields = ("cliente", "producto")


@admin.register(m.CuentaPortal)
class CuentaPortalAdmin(admin.ModelAdmin):
    list_display = ("usuario", "cliente", "activo")
    raw_id_fields = ("usuario", "cliente")


@admin.register(m.SolicitudPortal)
class SolicitudPortalAdmin(admin.ModelAdmin):
    list_display = ("fecha", "cliente", "clase", "producto", "cantidad", "tipo_visita", "estado", "cotizacion")
    list_filter = ("estado", "clase", "tipo_visita")
    raw_id_fields = ("cliente", "producto", "cotizacion", "oportunidad", "levantamiento", "usuario", "atendida_por")
