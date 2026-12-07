"""Admin de operación: lectura para depurar. Las altas y cambios de negocio van por servicios.py."""

from django.contrib import admin

from . import models as m


class EquipoOTEnLinea(admin.StackedInline):
    model = m.EquipoOT
    extra = 0


class MaterialOTEnLinea(admin.TabularInline):
    model = m.MaterialOT
    extra = 0
    raw_id_fields = ("producto", "equipo")
    readonly_fields = ("estado",)


@admin.register(m.OrdenTrabajo)
class OrdenTrabajoAdmin(admin.ModelAdmin):
    list_display = ("folio", "razon_social", "cliente", "tipo", "prioridad", "estado", "fecha", "fecha_compromiso")
    list_filter = ("estado", "tipo", "prioridad", "razon_social")
    search_fields = ("folio", "cliente__nombre", "oc_cliente", "descripcion")
    raw_id_fields = ("cliente", "cotizacion")
    readonly_fields = ("folio", "estado", "terminada_en", "entregada_en", "cerrada_en", "cerrada_por", "cancelada_en",
                       "cancelada_por", "motivo_cancelacion")
    inlines = [EquipoOTEnLinea, MaterialOTEnLinea]


@admin.register(m.MaterialOT)
class MaterialOTAdmin(admin.ModelAdmin):
    list_display = ("orden_trabajo", "descripcion", "cantidad", "estado", "solicitado_almacen_en")
    list_filter = ("estado",)
    raw_id_fields = ("orden_trabajo", "equipo", "producto")


class ServicioEnLinea(admin.TabularInline):
    model = m.ServicioEquipo
    extra = 0


class SerieEnLinea(admin.TabularInline):
    model = m.SerieEquipo
    extra = 0
    raw_id_fields = ("remision",)


@admin.register(m.Equipo)
class EquipoAdmin(admin.ModelAdmin):
    list_display = ("folio", "rev", "razon_social", "cliente", "marca", "modelo", "estado")
    list_filter = ("estado", "razon_social")
    search_fields = ("folio", "series__bomba", "series__motor", "series__reductor", "series__variador", "marca",
                     "modelo")  # fmt: skip
    raw_id_fields = ("cliente", "orden_trabajo", "equipo_ot", "remision")
    readonly_fields = ("folio", "validado_por", "validado_fecha", "entregado_en")
    inlines = [SerieEnLinea, ServicioEnLinea]


class PartidaRemisionEnLinea(admin.TabularInline):
    model = m.PartidaRemision
    extra = 0
    raw_id_fields = ("producto", "partida_venta")
    readonly_fields = ("importe", "cantidad_devuelta")


@admin.register(m.Remision)
class RemisionAdmin(admin.ModelAdmin):
    list_display = ("folio", "razon_social", "cliente", "tipo", "estado", "fecha", "total", "moneda")
    list_filter = ("estado", "tipo", "razon_social")
    search_fields = ("folio", "oc_cliente", "factura", "cliente__nombre")
    raw_id_fields = ("cliente", "cotizacion", "orden_trabajo", "direccion_entrega")
    readonly_fields = ("folio", "estado", "factura", "subtotal", "iva", "total", "salida_confirmada_en",
                       "salida_confirmada_por", "facturada_en", "devuelta_en", "cancelada_en", "motivo_cancelacion")
    inlines = [PartidaRemisionEnLinea]
