"""Reporte de ejemplo, como lo declararía un proyecto: lo encuentra el autodescubrimiento de djangom.reportes."""

from decimal import Decimal

from django import forms
from django.db.models import Sum

from djangom import formato
from djangom.reportes import Columna, Grafica, Reporte, registrar

from .models import Caso, Estado


@registrar
class CasosPorVencimiento(Reporte):
    clave = "casos"
    titulo = "Casos por vencimiento"
    descripcion = "Casos que vencen en el periodo."
    comparar = True
    filtros = {  # noqa: RUF012
        "estado": forms.ChoiceField(label="Estado", required=False, choices=[("", "Todos"), *Estado.choices]),
        "minimo": forms.DecimalField(label="Monto mínimo", required=False, min_value=0),
    }
    columnas = (
        Columna("titulo", "Título"),
        Columna("vence", "Vence", "fecha"),
        Columna("monto", "Monto", "dinero"),
    )

    def filas(self, ctx):
        casos = Caso.objects.filter(vence__range=(ctx.periodo.desde, ctx.periodo.hasta)).order_by("vence", "pk")
        if ctx.filtros["estado"]:
            casos = casos.filter(estado=ctx.filtros["estado"])
        if ctx.filtros["minimo"] is not None:
            casos = casos.filter(monto__gte=ctx.filtros["minimo"])
        return casos

    def indicadores(self, ctx):
        def monto(c):
            return c.filas().aggregate(s=Sum("monto"))["s"] or Decimal("0")

        return [ctx.indicador("monto", "Monto", monto, formato="dinero")]

    def grafica(self, ctx):
        filas = ctx.filas().order_by("estado").values("estado").annotate(s=Sum("monto"))
        datos = [(Estado(f["estado"]).label, f["s"] or Decimal("0")) for f in filas]
        return Grafica("Monto por estado", datos, tipo="barras", formato=formato.dinero)
