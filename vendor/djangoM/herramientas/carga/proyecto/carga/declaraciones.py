"""Lo que declara un CRM sobre los módulos genéricos (hojas, tableros, importadores): sus rutas van en `extra`.

- Hoja de contactos en /hoja/contactos/ (djangom.hoja).
- El importador de contactos ya lo trae djangom.contactos (/contactos/importar/): aquí no se agrega nada.
- Exporte a PDF del listado de contactos (/exportes/contactos.pdf): ningún módulo trae PDF y djangom.exportar
  necesita uno para medirse. El Excel es el de cada módulo (/contactos/exportar/).
- Pantallas de automatizaciones en JSON (/ui/automatizaciones/…): el módulo aún no trae pantallas (fase E), solo
  acciones; son las vistas más delgadas que un CRM pondría sobre `acciones.ejecutar`.
"""

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.urls import path
from django.views.decorators.http import require_GET

from djangom import acciones
from djangom.acciones import ErrorDeAccion
from djangom.contactos.forms import nombre_de_usuario
from djangom.contactos.models import Contacto
from djangom.contactos.vistas import filtrar
from djangom.exportar import Columna as ColumnaExcel
from djangom.exportar import DependenciaFaltante, Metadatos, Tabla, respuesta_pdf
from djangom.hoja import Columna, Filtro, Hoja
from djangom.permisos import requiere

# El PDF de 20 mil filas son cientos de páginas y minutos de WeasyPrint en un worker: un CRM real lo acota.
# shortcut: tope fijo de filas; ofrecer el Excel para lo completo.
PDF_MAX_FILAS = 1000
ESTADOS_DE_ERROR = {"invalida": 400, "no_encontrado": 404}


class HojaContactos(Hoja):
    modelo = Contacto
    titulo = "Contactos"
    modulo = "contactos"
    columnas = [
        Columna("nombre", ancho=30),
        Columna("tipo"),
        Columna("nombre_comercial", ancho=24),
        Columna("telefono", ancho=16),
        Columna("correo", ancho=26),
        Columna("sitio", ancho=22),
        Columna("responsable", ancho=18),
        Columna("es_cliente"),
        Columna("es_proveedor"),
        Columna("activo"),
        Columna("creado"),
    ]
    filtros = [Filtro("tipo"), Filtro("responsable"), Filtro("es_cliente"), Filtro("activo")]
    busqueda = ("nombre", "nombre_comercial", "correo")
    busqueda_telefono = ("telefono",)
    periodo = "creado"
    orden = "nombre"
    nombre = "hoja_contactos"


@require_GET
@requiere("contactos.ver")
def contactos_pdf(request):
    qs, filtros = filtrar(request)
    filas = [
        {
            "nombre": c.nombre,
            "tipo": "Empresa" if c.es_empresa else "Persona",
            "correo": c.correo,
            "telefono": c.telefono_legible,
            "responsable": nombre_de_usuario(c.responsable) if c.responsable else "",
            "etiquetas": ", ".join(e.nombre for e in c.etiquetas.all()),
            "activo": "Sí" if c.activo else "No",
        }
        for c in qs[:PDF_MAX_FILAS]
    ]
    columnas = [
        ColumnaExcel("nombre", "Nombre", ancho=36),
        ColumnaExcel("tipo", "Tipo"),
        ColumnaExcel("correo", "Correo", ancho=28),
        ColumnaExcel("telefono", "Teléfono"),
        ColumnaExcel("responsable", "Responsable"),
        ColumnaExcel("etiquetas", "Etiquetas", ancho=24),
        ColumnaExcel("activo", "Activo"),
    ]
    elegidos = [
        (k, v) for k, v in (("Búsqueda", filtros["q"]), ("Tipo", filtros["tipo"]), ("Rol", filtros["rol"])) if v
    ]
    try:
        return respuesta_pdf(
            Tabla("Contactos", columnas, filas),
            "Contactos",
            metadatos=Metadatos(por=nombre_de_usuario(request.user), filtros=elegidos),
        )
    except DependenciaFaltante as error:
        return HttpResponse(str(error), status=503, content_type="text/plain; charset=utf-8")


def _accion(nombre: str):
    def vista(request, **kwargs):
        consulta = {k: v for k, v in request.GET.items() if k in ("regla", "estado", "mes", "desde", "hasta", "limite")}
        try:
            hecho = acciones.ejecutar(nombre, request.user, {**consulta, **kwargs})
        except ErrorDeAccion as error:
            estado = ESTADOS_DE_ERROR.get(error.resultado, 403)
            return JsonResponse({"ok": False, "error": error.mensaje}, status=estado)
        return JsonResponse({"ok": True, **hecho.salida})

    return login_required(require_GET(vista))


extra = [
    path("hoja/contactos/", HojaContactos.urls()),
    path("exportes/contactos.pdf", contactos_pdf, name="contactos_pdf"),
    path("ui/automatizaciones/", _accion("automatizaciones.listar"), name="ui_reglas"),
    path("ui/automatizaciones/ejecuciones/", _accion("automatizaciones.ejecuciones"), name="ui_ejecuciones"),
    path("ui/automatizaciones/ejecucion/<int:id>/", _accion("automatizaciones.ejecucion"), name="ui_ejecucion"),
    path("ui/automatizaciones/<int:id>/", _accion("automatizaciones.detalle"), name="ui_regla"),
]
