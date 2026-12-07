from django.contrib import admin

from .models import Parametros, RazonSocial, TerminosCondiciones


@admin.register(RazonSocial)
class RazonSocialAdmin(admin.ModelAdmin):
    list_display = ["nombre_corto", "nombre", "rfc", "prefijo_folios", "activo"]
    list_filter = ["activo"]
    search_fields = ["nombre", "nombre_corto", "rfc"]


@admin.register(Parametros)
class ParametrosAdmin(admin.ModelAdmin):
    list_display = ["__str__", "iva_tasa", "tc_usd", "tc_eur"]

    def has_add_permission(self, request):
        return not Parametros.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TerminosCondiciones)
class TerminosCondicionesAdmin(admin.ModelAdmin):
    list_display = ["nombre", "razon_social", "por_defecto", "activo"]
    list_filter = ["activo", "por_defecto"]
