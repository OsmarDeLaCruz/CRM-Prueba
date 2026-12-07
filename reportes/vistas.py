"""Reportes: índice por grupo y una página por clave con filtros, tabla, gráfica y descarga a Excel y PDF.

Ver pide «reportes.ver»; existencias y cuentas por cobrar piden además «costos.ver», comisiones «comisiones.ver».
Ventas (matriz «P») solo ve lo suyo: el filtro de vendedor queda fijo en su usuario.
"""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone
from djangom import graficas, permisos
from djangom import periodo as dm_periodo
from djangom.exportar import Figura, Metadatos, Tabla, respuesta_excel, respuesta_pdf
from djangom.exportar.tabla import texto
from djangom.fechas import fecha_corta
from djangom.formato import dinero
from djangom.permisos import requiere
from djangom.ventas.models import Venta

from finanzas.comun import solo_propias
from nucleo.empresa import empresa_activa
from nucleo.models import RazonSocial
from nucleo.roles import usuarios_que_venden
from operacion.models import TipoOT

from .base import Filtros, nombre
from .catalogo import GRUPOS, POR_CLAVE, REPORTES, visible

AGRUPACIONES = [("producto", "Producto"), ("linea", "Línea"), ("marca", "Marca")]


@requiere("reportes.ver")
def inicio(request):
    grupos = [(g, [r for r in REPORTES if r.grupo == g and visible(request.user, r)]) for g in GRUPOS]
    return render(request, "reportes/inicio.html", {"grupos": [(g, lista) for g, lista in grupos if lista],
                                                    "asistente": permisos.puede(request.user, "asistente.ver")})


def _fecha(texto: str, defecto: date) -> date:
    try:
        return date.fromisoformat(texto)
    except (TypeError, ValueError):
        return defecto


def _filtros(request, reporte):
    hoy = timezone.localdate()
    periodo = dm_periodo.periodo_de(request.GET, hoy, defecto="este_anio")
    f = Filtros(periodo.desde, periodo.hasta)
    if "razon" in reporte.filtros:
        # Sin el parámetro se entra con la empresa activa; «Todas» en el filtro llega como `razon=` y se respeta.
        if "razon" not in request.GET:
            f.razon = empresa_activa(request)
        elif request.GET["razon"].isdigit():
            f.razon = RazonSocial.objects.filter(pk=request.GET["razon"]).first()
    propias = solo_propias(request.user, "reportes")
    vendedores = []
    if propias:
        f.vendedor = request.user
    elif "vendedor" in reporte.filtros:
        modelo = get_user_model()
        # Quien ya vendió sigue en el filtro aunque cambie de rol: su historia sigue en el reporte.
        vendedores = list(usuarios_que_venden(conservar=Venta.objects.values("vendedor")))
        if request.GET.get("vendedor", "").isdigit():
            f.vendedor = modelo.objects.filter(pk=request.GET["vendedor"]).first()
    f.clave = request.GET.get("clave", "").strip()[:60]
    f.agrupar = request.GET.get("agrupar") if request.GET.get("agrupar") in ("producto", "linea", "marca") else "producto"
    f.corte = _fecha(request.GET.get("corte", ""), hoy.replace(day=1) - timedelta(days=1))
    f.tipo_ot = request.GET.get("tipo_ot") if request.GET.get("tipo_ot") in TipoOT.values else ""
    return f, periodo, vendedores, propias


def _subtitulo(reporte, f, periodo) -> str:
    partes = [f"Corte al {fecha_corta(f.corte)}" if "corte" in reporte.filtros else periodo.etiqueta]
    if "periodo" not in reporte.filtros and "corte" not in reporte.filtros:
        partes = [f"Al {fecha_corta(timezone.localdate())}"]
    partes.append(f.razon.nombre_corto if f.razon else "Todas las razones sociales")
    if f.vendedor is not None:
        partes.append(nombre(f.vendedor))
    if f.tipo_ot:
        partes.append(TipoOT(f.tipo_ot).label)
    return " · ".join(partes)


def _grafica(resultado):
    if not resultado.grafica:
        return ""
    titulo, datos, tipo = resultado.grafica
    if tipo == "barras":
        filas = [graficas.Fila(e, v, dinero(v, centavos=False) if isinstance(v, float) else str(v)) for e, v in datos]
        return graficas.adaptable("medios", [(a, graficas.barras(filas, titulo=titulo, ancho=a))
                                             for a in graficas.LIENZOS_MEDIOS])  # fmt: skip
    return graficas.adaptable("anchos", [(a, graficas.columnas(datos, lambda n: dinero(n, centavos=False), titulo=titulo, ancho=a))
                                         for a in graficas.LIENZOS_ANCHOS])  # fmt: skip


@requiere("reportes.ver")
def reporte(request, clave):
    rep = POR_CLAVE.get(clave)
    if rep is None:
        raise Http404
    if not visible(request.user, rep):
        return permisos.sin_permiso(request, modulo=rep.permiso.split(".")[0] if rep.permiso else "reportes")
    f, periodo, vendedores, propias = _filtros(request, rep)
    resultado = rep.consulta(f)
    subtitulo = _subtitulo(rep, f, periodo)
    formato = request.GET.get("formato")
    if formato in ("xlsx", "pdf"):
        tabla = Tabla(rep.titulo, resultado.columnas, resultado.filas, subtitulo=subtitulo,
                      periodo=periodo if "periodo" in rep.filtros else None, totales=resultado.totales,
                      nota=" ".join(resultado.avisos),
                      vacio="Sin resultados. No hay información con estos filtros.")  # fmt: skip
        metadatos = Metadatos(por=nombre(request.user), filtros=[("Filtros", subtitulo)])
        if formato == "xlsx":
            return respuesta_excel(tabla, rep.titulo, metadatos=metadatos)
        svg = _grafica(resultado)
        figuras = [Figura(resultado.grafica[0], svg)] if svg else []
        return respuesta_pdf(tabla, rep.titulo, metadatos=metadatos, figuras=figuras, orientacion="horizontal")
    filas = [[(c, texto(fila.get(c.clave), c), fila.get("_url") if c.clave == resultado.enlace else "")
              for c in resultado.columnas] for fila in resultado.filas]  # fmt: skip
    totales = None
    if resultado.totales:
        totales = [(c, texto(resultado.totales.get(c.clave), c)) for c in resultado.columnas]
    datos = request.GET.copy()
    datos.pop("formato", None)
    return render(request, "reportes/reporte.html", {
        "reporte": rep, "resultado": resultado, "filas": filas, "totales": totales, "subtitulo": subtitulo,
        "periodo": periodo, "filtros": f, "vendedores": vendedores, "propias": propias,
        "razones": RazonSocial.objects.activas(), "agrupaciones": AGRUPACIONES, "tipos_ot": TipoOT.choices, "grafica": _grafica(resultado), "consulta": datos.urlencode(),
    })  # fmt: skip
