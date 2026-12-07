"""Admin de servicio: estados, categorías y políticas. Los tickets se ven para soporte y no se editan aquí: el admin no
pasa por los servicios, y un cambio de estado dejaría al reloj sin mover."""

from django.contrib import admin

from .models import Categoria, Estado, PoliticaTiempo, Ticket


@admin.register(Estado)
class EstadoAdmin(admin.ModelAdmin):
    list_display = ("nombre", "orden", "grupo", "tono", "activo")
    list_filter = ("grupo", "activo")


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "orden", "activa")


@admin.register(PoliticaTiempo)
class PoliticaTiempoAdmin(admin.ModelAdmin):
    list_display = ("prioridad", "horas_respuesta", "horas_resolucion")


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ("folio", "contacto", "estado", "prioridad", "asignado", "creado")
    list_filter = ("estado", "prioridad")
    search_fields = ("folio", "contacto__nombre")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
