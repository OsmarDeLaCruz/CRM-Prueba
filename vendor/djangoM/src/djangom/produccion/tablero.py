"""Kanban de órdenes en piso sobre djangom.tablero: una columna por etapa activa y mover por `produccion.mover_etapa`.

Salen solo las liberadas y en proceso. Un borrador todavía no entra a piso y lo terminado ya salió: los dos están en la lista.
"""

from django import forms
from django.urls import reverse

from djangom import acciones, permisos
from djangom.conf import ajuste
from djangom.organizacion.activa import de_organizacion
from djangom.tablero import Columna, MovimientoNegado, Tablero

from .apps import MODULO
from .models import EstadoOrden, Etapa, OrdenProduccion


class FiltrosTablero(forms.Form):
    responsable = forms.ChoiceField(label="Responsable", required=False, choices=[("", "Todos"), ("yo", "Las mías")])


class TableroProduccion(Tablero):
    titulo = "Tablero de producción"
    queryset = OrdenProduccion.objects.select_related("producto", "etapa", "responsable")
    campo = "etapa"
    filtros = FiltrosTablero
    plantilla = "djangom/produccion/kanban.html"
    plantilla_tarjeta = "djangom/produccion/_tarjeta.html"
    orden = ("fecha_compromiso", "pk")
    permiso_ver = f"{MODULO}.ver"
    permiso_mover = f"{MODULO}.editar"
    accion = None  # mover ya pasa por produccion.mover_etapa
    pista = "Arrastra una orden a otra etapa o usa «Mover a…». La etapa no mueve inventario."

    def __init__(self):
        self.limite = ajuste("PRODUCCION_TABLERO_LIMITE", 20)
        super().__init__()

    def columnas_para(self, request):
        columnas = [Columna(str(e.pk), e.nombre, e.tono, vacia="Ninguna orden aquí.") for e in Etapa.objects.filter(activa=True)]
        return columnas or [Columna("0", "Sin etapas", vacia="Configura las etapas.")]

    def consulta(self, request):
        return de_organizacion(super().consulta(request)).filter(estado__in=EstadoOrden.vivas())

    def filtrar(self, qs, datos, request):
        return qs.filter(responsable=request.user) if datos.get("responsable") == "yo" else qs

    def mover(self, objeto, destino, usuario, datos=None):
        try:
            acciones.ejecutar("produccion.mover_etapa", usuario, {"id": objeto.pk, "etapa": int(destino)})
        except acciones.ErrorDeAccion as error:
            raise MovimientoNegado(error.mensaje) from error
        return None

    def url_mas(self, request, columna):
        return f"{reverse('djangom_produccion:lista')}?etapa={columna.valor}"

    def contexto(self, request):
        return {"seccion": "tablero", "puede_editar": permisos.puede(request.user, f"{MODULO}.editar")}
