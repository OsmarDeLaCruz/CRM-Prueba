"""Importar datos desde Excel (Configuración): clientes, proveedores, productos e históricos con djangom.importar.

Solo Dirección y Administración (banderas es_direccion o es_admin), como la tarjeta del original.
"""

from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.urls import reverse_lazy
from djangom import permisos
from djangom.conf import ajuste
from djangom.importar.vistas import VistaImportar

from nucleo.empresa import empresa_activa, empresa_por_defecto
from nucleo.roles import bandera
from operacion.importacion_equipos import ImportarEquiposEntregados

from . import fotos_masivas
from . import importaciones_historicos as historicos
from .importaciones import ImportarClientes, ImportarProductos, ImportarProveedores


def puede_importar(usuario) -> bool:
    return bandera(usuario, "es_direccion") or bandera(usuario, "es_admin")


class _Vista(VistaImportar):
    plantilla = "catalogos/importar/previa.html"

    def dispatch(self, request, *args, **kwargs):
        if not puede_importar(request.user):
            return permisos.sin_permiso(request, modulo="configuracion")
        return super().dispatch(request, *args, **kwargs)

    def crear_importacion(self):
        return self.importacion(usuario=self.request.user)

    def contexto(self, **extra) -> dict:
        return {**super().contexto(**extra), "base": ajuste("PLANTILLA_BASE", "djangom/base.html")}


class VistaClientes(_Vista):
    importacion = ImportarClientes
    titulo = "Importar clientes"
    url_exito = reverse_lazy("catalogos:clientes")


class VistaProveedores(_Vista):
    importacion = ImportarProveedores
    titulo = "Importar proveedores"
    url_exito = reverse_lazy("catalogos:proveedores")


class VistaProductos(_Vista):
    importacion = ImportarProductos
    titulo = "Importar productos e inventario"
    url_exito = reverse_lazy("catalogos:productos")

    def crear_importacion(self):
        return self.importacion(usuario=self.request.user, razon_social=empresa_activa(self.request))


class VistaCotizacionesHistoricas(_Vista):
    importacion = historicos.ImportarCotizacionesHistoricas
    titulo = "Importar cotizaciones históricas"
    plantilla = "catalogos/importar/historico.html"
    # Un export de Exa/Access trae filas rotas: como el original, se importan las buenas y las demás se corrigen aparte.
    permitir_saltar_errores = True
    url_exito = reverse_lazy("catalogos:historicos")

    def crear_importacion(self):
        # Sin columna «Razón social», la empresa activa del encabezado (la del original se elegía en un selector).
        return self.importacion(usuario=self.request.user, razon_social=empresa_por_defecto(self.request))

    def contexto(self, **extra) -> dict:
        return {**super().contexto(**extra), "plantilla_tipo": "cotizaciones"}


class VistaOrdenesHistoricas(_Vista):
    importacion = historicos.ImportarOrdenesHistoricas
    titulo = "Importar órdenes de trabajo históricas"
    plantilla = "catalogos/importar/historico.html"
    # Un export de Exa/Access trae filas rotas: como el original, se importan las buenas y las demás se corrigen aparte.
    permitir_saltar_errores = True
    url_exito = reverse_lazy("catalogos:historicos")

    def contexto(self, **extra) -> dict:
        return {**super().contexto(**extra), "plantilla_tipo": "ot"}


class VistaEquiposEntregados(_Vista):
    importacion = ImportarEquiposEntregados
    titulo = "Importar equipos entregados"
    plantilla = "catalogos/importar/equipos.html"
    permitir_saltar_errores = True
    url_exito = reverse_lazy("operacion:equipos")

    def crear_importacion(self):
        return self.importacion(usuario=self.request.user, razon_social=empresa_por_defecto(self.request))

    def contexto(self, **extra) -> dict:
        return {**super().contexto(**extra), "plantilla_tipo": "equipos"}


PLANTILLAS = {
    "cotizaciones": (historicos.ImportarCotizacionesHistoricas, "plantilla-cotizaciones-historicas.xlsx"),
    "ot": (historicos.ImportarOrdenesHistoricas, "plantilla-ot-historicas.xlsx"),
    "equipos": (ImportarEquiposEntregados, "plantilla-equipos-entregados.xlsx"),
}


def plantilla(request, tipo):
    if not puede_importar(request.user):
        return permisos.sin_permiso(request, modulo="configuracion")
    if tipo not in PLANTILLAS:
        raise Http404
    clase, nombre = PLANTILLAS[tipo]
    respuesta = HttpResponse(historicos.plantilla(clase()),
                             content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")  # fmt: skip
    respuesta["Content-Disposition"] = f'attachment; filename="{nombre}"'
    return respuesta


def importar_fotos(request):
    """Carga masiva de fotos de productos: cada archivo se llama como la clave del producto (catalogos.fotos_masivas)."""
    if not puede_importar(request.user):
        return permisos.sin_permiso(request, modulo="configuracion")
    resultados = None
    if request.method == "POST":
        archivos = request.FILES.getlist("fotos")
        resultados = fotos_masivas.asociar(archivos, request.user)
    return render(request, "catalogos/importar/fotos.html", {
        "resultados": resultados, "asociadas": sum(r.asociada for r in resultados or []),
        "truncado": resultados is not None and len(request.FILES.getlist("fotos")) > fotos_masivas.MAXIMO_POR_CARGA,
        "maximo": fotos_masivas.MAXIMO_POR_CARGA, "peso": fotos_masivas.FOTO_MAX_MB, "acepta": fotos_masivas.ACEPTA,
    })  # fmt: skip


def inicio(request):
    if not puede_importar(request.user):
        return permisos.sin_permiso(request, modulo="configuracion")
    return render(request, "catalogos/importar/inicio.html")
