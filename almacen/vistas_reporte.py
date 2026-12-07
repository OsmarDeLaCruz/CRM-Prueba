"""Reporte de existencias a una fecha de corte (mes o día exacto), con costo unitario y total para contabilidad.
Excel y PDF; el PDF lleva como emisor la razón social activa (o la primera). Con empresa activa, solo su almacén; con
«Todas», las existencias de cada empresa agrupadas, con su columna."""

from decimal import Decimal

from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from djangom.documentos.pdf import css as css_documentos
from djangom.exportar import Columna, Metadatos, Tabla, html_a_pdf, respuesta_excel
from djangom.exportar.pdf import contexto_pdf
from djangom.exportar.respuesta import descarga, nombre_archivo
from djangom.formato import fecha_corta
from djangom.permisos import requiere

from nucleo.emisor import emisor_de
from nucleo.empresa import empresa_por_defecto

from . import servicios
from .forms_inventario import CorteForm, ultimo_dia_mes_anterior
from .vistas_comun import almacen_activo, permisos_de, quien

CERO = Decimal("0")


def _filas(corte, almacen) -> list[dict]:
    """Las existencias al corte del almacén de la empresa activa o, con «Todas», las de cada empresa una tras otra."""
    if almacen is not None:
        return [f for f in servicios.existencias_a_fecha(corte, almacen=almacen) if f["existencia"] != 0]
    filas = []
    for razon, suyo in servicios.almacenes_por_empresa():
        filas += [{**f, "empresa": razon.nombre_corto} for f in servicios.existencias_a_fecha(corte, almacen=suyo)
                  if f["existencia"] != 0]  # fmt: skip
    return filas


def _tabla(filas, corte, costos: bool, consolidado: bool) -> Tabla:
    datos = [{"empresa": f.get("empresa", ""), "clave": f["producto"].codigo, "descripcion": f["producto"].nombre,
              "marca": str(f["producto"].ficha.marca or "") if hasattr(f["producto"], "ficha") else "",
              "unidad": f["producto"].unidad_legible, "existencia": f["existencia"],
              "costo": f["costo_unitario"], "total": f["costo_total"]} for f in filas]  # fmt: skip
    columnas = [Columna("clave", "Clave"), Columna("descripcion", "Descripción", ancho=40), Columna("marca", "Marca"),
                Columna("unidad", "Unidad"), Columna("existencia", "Existencia", "decimal", decimales=4)]  # fmt: skip
    if consolidado:
        columnas.insert(0, Columna("empresa", "Empresa"))
    totales = None
    if costos:
        columnas += [Columna("costo", "Costo unitario", "decimal", decimales=4), Columna("total", "Costo total", "dinero")]
        totales = {columnas[0].clave: "Total", "total": sum((f["costo_total"] for f in filas), CERO)}
    return Tabla("Reporte de existencias", columnas, datos, subtitulo=f"Corte al {fecha_corta(corte)}",
                 totales=totales, hoja="Existencias")  # fmt: skip


@requiere("inventario.ver")
def reporte(request):
    hoy = timezone.localdate()
    defecto = ultimo_dia_mes_anterior(hoy)
    form = CorteForm(request.GET or None, hoy=hoy, initial={"mes": defecto.month, "anio": defecto.year})
    corte = form.corte() if form.is_valid() else defecto
    corte = min(corte, hoy)
    puede = permisos_de(request)
    almacen = almacen_activo(request)
    filas = _filas(corte, almacen)
    formato = request.GET.get("exportar")
    if formato in ("xlsx", "pdf"):
        tabla = _tabla(filas, corte, puede["costos"], almacen is None)
        nombre = f"Existencias al {corte:%Y-%m-%d}"
        metadatos = Metadatos(por=quien(request))
        if formato == "xlsx":
            return respuesta_excel(tabla, nombre, metadatos=metadatos)
        contexto = contexto_pdf(tabla, metadatos=metadatos, orientacion="vertical")
        contexto.update(emisor=emisor_de(empresa_por_defecto(request)), css_documentos=css_documentos())
        html = render_to_string("almacen/reporte/pdf.html", contexto)
        return descarga(html_a_pdf(html), nombre_archivo(nombre, "pdf"), "application/pdf")
    total = sum((f["costo_total"] for f in filas), CERO)
    return render(request, "almacen/reporte/existencias.html", {
        "form": form, "corte": corte, "filas": filas, "total": total, "puede": puede,
        "query": request.GET.urlencode(), "consolidado": almacen is None,
    })  # fmt: skip
