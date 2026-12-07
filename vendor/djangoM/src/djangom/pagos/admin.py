"""Admin de pagos, solo de consulta: la tabla solo se inserta y eso pasa por los servicios (reparto, folio, bitácora)."""

from django.contrib import admin

from .models import Pago


@admin.register(Pago)
class PagoAdmin(admin.ModelAdmin):
    list_display = ("folio", "fecha", "direccion", "tipo", "contacto", "persona", "documento_texto", "monto", "moneda", "en_caja")
    list_filter = ("direccion", "tipo", "moneda", "en_caja")
    search_fields = ("folio", "contacto__nombre", "documento_texto", "referencia")
    date_hierarchy = "fecha"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
