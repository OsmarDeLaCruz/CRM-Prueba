"""Admin de contactos, para soporte: aquí se escribe sin los servicios, así que no queda en la bitácora."""

from django.contrib import admin

from .models import Contacto, Direccion, Etiqueta, PersonaDeContacto


class DireccionEnLinea(admin.TabularInline):
    model = Direccion
    extra = 0


class PersonaEnLinea(admin.TabularInline):
    model = PersonaDeContacto
    extra = 0


@admin.register(Contacto)
class ContactoAdmin(admin.ModelAdmin):
    list_display = ("nombre", "tipo", "rfc", "es_cliente", "es_proveedor", "responsable", "activo")
    list_filter = ("tipo", "es_cliente", "es_proveedor", "activo", "etiquetas")
    search_fields = ("nombre", "nombre_comercial", "razon_social", "rfc", "correo", "telefono")
    autocomplete_fields = ("etiquetas",)
    raw_id_fields = ("responsable",)
    readonly_fields = ("creado", "actualizado")
    inlines = [DireccionEnLinea, PersonaEnLinea]


@admin.register(Etiqueta)
class EtiquetaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "tono")
    search_fields = ("nombre",)
