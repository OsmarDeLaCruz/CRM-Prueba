"""Kanban de tickets sobre djangom.tablero: una columna por estado activo y mover por las acciones del módulo.

Los finales solo salen los del mes en curso (mes de calendario): los de antes están en la lista. Soltar un ticket final
en un estado vivo es reabrirlo.
"""

from django import forms
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, permisos
from djangom.conf import ajuste
from djangom.fechas import inicio_de_mes
from djangom.tablero import Columna, MovimientoNegado, Tablero

from . import consultas
from .apps import MODULO
from .models import Estado, Ticket
from .reloj import VIVOS


class FiltrosTablero(forms.Form):
    asignado = forms.ChoiceField(
        label="Asignado", required=False, choices=[("", "Todos"), ("yo", "Los míos"), ("sin", "Sin asignar")]
    )


class TableroServicio(Tablero):
    titulo = "Tablero de servicio"
    queryset = Ticket.objects.select_related("contacto", "estado", "asignado")
    campo = "estado"
    filtros = FiltrosTablero
    plantilla = "djangom/servicio/kanban.html"
    plantilla_tarjeta = "djangom/servicio/_tarjeta.html"
    orden = ("vence_resolucion", "-creado", "pk")
    permiso_ver = f"{MODULO}.ver"
    permiso_mover = f"{MODULO}.editar"
    accion = None  # mover ya pasa por servicio.cambiar_estado y servicio.reabrir

    def __init__(self):
        self.limite = ajuste("SERVICIO_TABLERO_LIMITE", 20)
        self.estados: list[Estado] = []
        super().__init__()

    def columnas_para(self, request):
        self.estados = list(Estado.objects.filter(activo=True).order_by("orden", "pk"))
        return [Columna(str(e.pk), e.nombre, e.tono, vacia="Ningún ticket aquí.") for e in self.estados] or [
            Columna("0", "Sin estados", vacia="Configura los estados.")
        ]

    def consulta(self, request):
        inicio = inicio_de_mes(timezone.localdate())
        return (
            super()
            .consulta(request)
            .filter(Q(estado__grupo__in=VIVOS) | Q(resuelto_en__date__gte=inicio) | Q(cerrado_en__date__gte=inicio))
        )

    def filtrar(self, qs, datos, request):
        return consultas.por_asignado(qs, request.user, consultas.asignado_pedido(datos))

    def mover(self, objeto, destino, usuario, datos=None):
        estado = next((e for e in self.estados if str(e.pk) == destino), None)
        if estado is None:
            raise MovimientoNegado("Ese estado ya no está activo. Recarga la página.")
        nombre = "servicio.reabrir" if objeto.estado.final and not estado.final else "servicio.cambiar_estado"
        try:
            acciones.ejecutar(nombre, usuario, {"id": objeto.pk, "estado": estado.pk})
        except acciones.ErrorDeAccion as error:
            raise MovimientoNegado(error.mensaje) from error
        return None

    def url_mas(self, request, columna):
        return f"{reverse('djangom_servicio:lista')}?estado={columna.valor}"

    def contexto(self, request):
        return {"seccion": "tablero", "puede_editar": permisos.puede(request.user, f"{MODULO}.editar")}
