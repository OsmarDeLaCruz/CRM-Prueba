"""URLs del punto de venta: `path("pos/", include("djangom.pos.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas, vistas_cobro

app_name = "djangom_pos"

urlpatterns = [
    path("", vistas.turnos, name="turnos"),
    path("abrir/", vistas.abrir, name="abrir"),
    path("turnos/<int:pk>/", vistas.turno, name="turno"),
    path("turnos/<int:pk>/cobrar/", vistas_cobro.cobrar, name="cobrar"),
    path("turnos/<int:pk>/movimiento/", vistas.movimiento, name="movimiento"),
    path("turnos/<int:pk>/cerrar/", vistas.cerrar, name="cerrar"),
    path("movimientos/<int:pk>/revertir/", vistas.revertir_movimiento, name="revertir_movimiento"),
    path("cajas/", vistas.cajas, name="cajas"),
    path("cajas/nueva/", vistas.caja_form, name="caja_nueva"),
    path("cajas/<int:pk>/", vistas.caja_form, name="caja"),
    path("ventas/", vistas.ventas, name="ventas"),
    path("ventas/exportar/", vistas.exportar, name="exportar"),
    path("ventas/<int:pk>/", vistas.venta, name="venta"),
    path("ventas/<int:pk>/ticket/", vistas.ticket, name="ticket"),
    path("ventas/<int:pk>/ticket.pdf", vistas.ticket_pdf, name="ticket_pdf"),
    path("ventas/<int:pk>/cancelar/", vistas.cancelar, name="cancelar"),
    path("ventas/<int:pk>/devolver/", vistas.devolver, name="devolver"),
    path("ventas/<int:pk>/devolver-parte/", vistas.devolver_parte, name="devolver_parte"),
]
