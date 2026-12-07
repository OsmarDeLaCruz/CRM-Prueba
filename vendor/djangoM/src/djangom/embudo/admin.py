"""Admin del embudo: aquí se configuran etapas y motivos de pérdida. Las oportunidades se ven para soporte; lo que
se cambie aquí no pasa por los servicios y no queda en la bitácora."""

from django.contrib import admin

from .models import Etapa, MotivoPerdida, Oportunidad


@admin.register(Etapa)
class EtapaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "orden", "tipo", "probabilidad", "tono", "activa")
    list_editable = ("orden", "probabilidad", "tono", "activa")
    list_filter = ("tipo", "activa")


@admin.register(MotivoPerdida)
class MotivoPerdidaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "orden", "activo")
    list_editable = ("orden", "activo")


@admin.register(Oportunidad)
class OportunidadAdmin(admin.ModelAdmin):
    list_display = ("titulo", "contacto", "etapa", "monto", "moneda", "cierre_estimado", "responsable")
    list_filter = ("etapa", "moneda")
    search_fields = ("titulo", "contacto__nombre")
    raw_id_fields = ("contacto", "persona", "responsable")
    readonly_fields = ("creado", "actualizado", "etapa_desde")
