"""URLs del catálogo: `path("catalogo/", include("djangom.catalogo.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas, vistas_listas

app_name = "djangom_catalogo"

urlpatterns = [
    path("", vistas.productos, name="productos"),
    path("nuevo/", vistas.producto_nuevo, name="producto_nuevo"),
    path("buscar/", vistas.buscar_json, name="buscar"),
    path("importar/", vistas.ImportarCatalogo.as_view(), name="importar"),
    path("<int:pk>/", vistas.producto, name="producto"),
    path("<int:pk>/editar/", vistas.producto_editar, name="producto_editar"),
    path("<int:pk>/precio/", vistas.producto_precio, name="producto_precio"),
    path("<int:pk>/archivar/", vistas.producto_archivar, name="producto_archivar"),
    path("categorias/", vistas.categorias, name="categorias"),
    path("categorias/<int:pk>/", vistas.categoria_editar, name="categoria_editar"),
    path("listas/", vistas_listas.listas, name="listas"),
    path("listas/nueva/", vistas_listas.lista_nueva, name="lista_nueva"),
    path("listas/<int:pk>/", vistas_listas.lista, name="lista"),
    path("listas/<int:pk>/editar/", vistas_listas.lista_editar, name="lista_editar"),
    path("listas/<int:pk>/precios/", vistas_listas.lista_tabla, name="lista_tabla"),
    path("listas/<int:pk>/agregar/", vistas_listas.lista_agregar, name="lista_agregar"),
    path("listas/<int:pk>/copiar/", vistas_listas.lista_copiar, name="lista_copiar"),
    path("ajuste/", vistas_listas.ajuste, name="ajuste"),
]
