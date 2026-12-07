"""Rutas para las pruebas de djangom.tablero (tests/test_tablero.py usa ROOT_URLCONF = "tests.tablero_urls").

Dos tableros como los declararía un proyecto (por campo y por función), uno con un `<int:grupo>/` capturado por el
include, uno con columnas por petición, filtros y una columna que pide datos, y un marco con iframes para capturas.
"""

import time

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.urls import include, path

from djangom.tablero import Columna, MovimientoNegado, Tablero
from tests.app_prueba.models import Encargo

# Lo que vio el servidor: cuántas veces llegó a mover(), cuántas pidió las columnas y los datos de la última.
ESTADO: dict = {"movimientos": 0, "columnas_pedidas": 0, "datos": None}
# Columnas que una prueba agrega entre peticiones a TableroArchivo (como una etapa nueva en la base).
COLUMNAS_EXTRA: list = []


class TableroEncargos(Tablero):
    titulo = "Encargos"
    queryset = Encargo.objects.select_related("responsable")
    campo = "etapa"
    columnas = [
        Columna("nuevo", "Nuevos"),
        Columna("en_curso", "En curso", "activo"),
        Columna("revision", "En revisión", "aviso", vacia="Nada por revisar."),
        Columna("listo", "Listos", "bien"),
    ]
    plantilla_tarjeta = "pruebas/tarjeta_encargo.html"
    orden = ("alta", "pk")
    limite = 3
    permiso_ver = "encargos.ver"
    permiso_mover = "encargos.editar"

    def mover(self, objeto, destino, usuario):
        ESTADO["movimientos"] += 1
        if "lento" in objeto.titulo.lower():
            time.sleep(0.8)
        if destino == "listo" and "sin revisar" in objeto.titulo.lower():
            raise MovimientoNegado("Pasa primero por revisión.")
        if "rechazo" in objeto.titulo.lower():
            raise ValidationError("El servicio no lo acepta.")
        super().mover(objeto, destino, usuario)
        if "a medias" in objeto.titulo.lower():
            raise MovimientoNegado("Se guardó a medias y se deshizo.")  # lo guardado arriba no debe quedar
        return None if destino != "listo" else f"«{objeto.titulo}» quedó listo."

    def puede_mover(self, objeto, usuario):
        return "fijo" not in objeto.titulo.lower()

    def url_mas(self, request, columna):
        return f"/encargos/?etapa={columna.valor}"


class TableroPorTitulo(Tablero):
    """Sin campo: la columna sale de una función (largo del título) y mover lo hace el proyecto."""

    titulo = "Por largo"
    queryset = Encargo
    columnas = [Columna("corto", "Cortos"), Columna("largo", "Largos")]
    plantilla_tarjeta = "pruebas/tarjeta_encargo.html"
    orden = ("titulo",)
    limite = 2
    alcance = False

    def columna_de(self, objeto):
        return "corto" if len(objeto.titulo) <= 5 else "largo"

    def mover(self, objeto, destino, usuario):
        objeto.titulo = objeto.titulo[:5] if destino == "corto" else objeto.titulo.ljust(6, ".")
        objeto.save(update_fields=["titulo"])


class TableroDelGrupo(TableroEncargos):
    """Con un `<int:grupo>/` del include: las URL hermanas llevan el mismo grupo."""

    def consulta(self, request):
        return super().consulta(request).filter(alta__gte=request.resolver_match.kwargs["grupo"])


class MotivoForm(forms.Form):
    motivo = forms.CharField(label="Motivo", max_length=100)
    nota = forms.CharField(label="Nota", required=False, widget=forms.Textarea(attrs={"rows": 2}))


class FiltrosEncargos(forms.Form):
    responsable = forms.ModelChoiceField(
        label="Responsable", queryset=get_user_model().objects.order_by("username"), required=False
    )


class TableroArchivo(TableroEncargos):
    """Columnas por petición (las de encargos, «Archivados», que pide el motivo, y COLUMNAS_EXTRA) y filtro por
    responsable con el filtrar() de siempre."""

    titulo = "Archivo"
    columnas = ()
    filtros = FiltrosEncargos

    def columnas_para(self, request):
        ESTADO["columnas_pedidas"] += 1
        return [*TableroEncargos.columnas, Columna("archivado", "Archivados", pide=MotivoForm), *COLUMNAS_EXTRA]

    def mover(self, objeto, destino, usuario, datos=None):
        if destino != "archivado":
            return super().mover(objeto, destino, usuario)
        ESTADO["movimientos"] += 1
        ESTADO["datos"] = datos
        objeto.etapa = destino
        objeto.save(update_fields=["etapa"])
        return f"«{objeto.titulo}» se archivó: {datos['motivo']}."


def marco(request):
    """Capturas: el tablero en iframes de 320 y 390 px dentro de una ventana ancha."""
    anchos = [int(a) for a in request.GET.get("anchos", "320,390").split(",")]
    marcos = "".join(
        f'<iframe src="/encargos/tablero/" width="{a}" height="760" style="border:1px solid #999;margin:8px"></iframe>'
        for a in anchos
    )
    return HttpResponse(f"<!doctype html><html><body style='margin:0;background:#ddd'>{marcos}</body></html>")


urlpatterns = [
    path("encargos/tablero/", include(TableroEncargos.rutas("encargos_tablero"))),
    path("largo/", include(TableroPorTitulo.rutas("por_largo"))),
    path("encargos/archivo/", include(TableroArchivo.rutas("archivo"))),
    path("grupos/<int:grupo>/tablero/", include((TableroDelGrupo.rutas("tablero"), "grupos"), namespace="grupos")),
    path("e2e-marco/", marco),
]
