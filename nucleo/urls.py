"""Rutas del marco (inicio, buscador, empresa, contraseña) y de Configuración."""

from django.urls import include, path

from catalogos import vistas_solicitudes as solicitudes

from . import vistas, vistas_inicio
from . import vistas_configuracion as conf

configuracion = ([
    path("", conf.inicio, name="inicio"),
    path("razones-sociales/", conf.razones, name="razones"),
    path("razones-sociales/nueva/", conf.razon_form, name="razon_nueva"),
    path("razones-sociales/<int:pk>/", conf.razon_form, name="razon_editar"),
    path("parametros/", conf.parametros, name="parametros"),
    path("parametros/umbrales-por-marca/", conf.umbrales_marca, name="umbrales_marca"),
    path("terminos/", conf.terminos, name="terminos"),
    path("terminos/nuevos/", conf.terminos_form, name="terminos_nuevos"),
    path("terminos/<int:pk>/", conf.terminos_form, name="terminos_editar"),
    path("solicitudes-producto/", solicitudes.listado, name="solicitudes_producto"),
    path("solicitudes-producto/<int:pk>/aprobar/", solicitudes.aprobar, name="solicitud_aprobar"),
    path("solicitudes-producto/<int:pk>/eliminar/", solicitudes.eliminar, name="solicitud_eliminar"),
    path("familias/", conf.familias, name="familias"),
    path("familias/nueva/", conf.familia_form, name="familia_nueva"),
    path("familias/<int:pk>/", conf.familia_form, name="familia_editar"),
    path("familias/<int:pk>/eliminar/", conf.familia_eliminar, name="familia_eliminar"),
    path("usuarios/", conf.usuarios, name="usuarios"),
    path("usuarios/nuevo/", conf.usuario_nuevo, name="usuario_nuevo"),
    path("usuarios/<int:pk>/", conf.usuario_editar, name="usuario_editar"),
    path("usuarios/<int:pk>/permisos/", conf.usuario_permisos, name="usuario_permisos"),
    path("usuarios/<int:pk>/activo/", conf.usuario_activo, name="usuario_activo"),
    path("usuarios/<int:pk>/restablecer/", conf.usuario_restablecer, name="usuario_restablecer"),
    path("usuarios/<int:pk>/eliminar/", conf.usuario_eliminar, name="usuario_eliminar"),
], "configuracion")

portal = "comercial.urls_portal"  # app_name «portal», nombre «inicio»

urlpatterns = [
    path("", vistas_inicio.inicio, name="inicio"),
    path("buscar/", vistas_inicio.buscar, name="buscar"),
    path("avisos/", vistas_inicio.avisos, name="avisos"),
    path("empresa/", vistas.cambiar_empresa, name="cambiar_empresa"),
    path("fondo/", vistas.cambiar_fondo, name="cambiar_fondo"),
    path("barra/", vistas.cambiar_barra, name="cambiar_barra"),
    path("tema/", vistas.cambiar_tema, name="cambiar_tema"),
    path("contrasena/", vistas.CambiarContrasena.as_view(), name="cambiar_contrasena"),
    path("configuracion/", include(configuracion)),
    path("portal/", include(portal)),
]
