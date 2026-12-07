"""Admin del catálogo, para soporte. La operación diaria va por las pantallas del módulo, que escriben por `servicios`
y dejan bitácora; lo que se cambie aquí no la deja."""

from django.contrib import admin

from .models import Categoria, ListaPrecios, PrecioEnLista, Producto


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ["nombre", "padre", "orden", "activo"]
    list_filter = ["activo"]
    search_fields = ["nombre"]


@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    list_display = ["codigo", "nombre", "tipo", "categoria", "precio", "moneda", "iva", "activo"]
    list_filter = ["tipo", "activo", "moneda", "iva", "categoria"]
    search_fields = ["codigo", "nombre"]
    list_select_related = ["categoria"]


class PrecioEnListaInline(admin.TabularInline):
    model = PrecioEnLista
    extra = 0
    raw_id_fields = ["producto"]


@admin.register(ListaPrecios)
class ListaPreciosAdmin(admin.ModelAdmin):
    list_display = ["nombre", "moneda", "desde", "hasta", "activa", "por_defecto"]
    list_filter = ["activa", "moneda"]
    search_fields = ["nombre"]
    inlines = [PrecioEnListaInline]
