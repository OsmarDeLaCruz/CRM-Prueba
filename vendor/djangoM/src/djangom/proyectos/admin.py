"""Admin de proyectos, solo de consulta: un cambio aquí no pasaría por servicios.py y no dejaría bitácora."""

from django.contrib import admin

from .models import EnvioReporte, PaqueteHoras, Proyecto, RegistroHoras


class SoloConsulta(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Proyecto)
class ProyectoAdmin(SoloConsulta):
    list_display = ("nombre", "contacto", "responsable", "estado", "inicio", "fin")
    list_filter = ("estado",)
    search_fields = ("nombre", "contacto__nombre")


@admin.register(PaqueteHoras)
class PaqueteHorasAdmin(SoloConsulta):
    list_display = ("proyecto", "horas", "inicio", "vence", "activo")
    list_filter = ("activo",)


@admin.register(RegistroHoras)
class RegistroHorasAdmin(SoloConsulta):
    list_display = ("fecha", "proyecto", "usuario", "horas", "facturable", "anulado")
    list_filter = ("facturable", "anulado")


@admin.register(EnvioReporte)
class EnvioReporteAdmin(SoloConsulta):
    list_display = ("semana", "proyecto", "correo", "horas", "estado", "enviado")
    list_filter = ("estado",)
