"""Admin de comisiones, solo de consulta: un cambio aquí no pasaría por servicios.py y no dejaría bitácora."""

from django.contrib import admin

from .models import Comision, PeriodoComision, ReglaComision


class SoloConsulta(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ReglaComision)
class ReglaAdmin(SoloConsulta):
    list_display = ("nombre", "comisionista", "fuente", "categoria", "modo", "vigente_desde", "vigente_hasta")


@admin.register(Comision)
class ComisionAdmin(SoloConsulta):
    list_display = ("periodo", "comisionista", "tipo", "referencia", "base", "monto", "pagada_el")
    list_filter = ("tipo",)
    search_fields = ("referencia", "clave", "referencia_pago")


@admin.register(PeriodoComision)
class PeriodoAdmin(SoloConsulta):
    list_display = ("mes", "organizacion", "estado", "cerrado_el", "comisiones", "total")
