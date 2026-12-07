"""`requiere(modulo, nivel)` para vistas de función y `RequierePermiso` para vistas de clase, y la respuesta 403.

La respuesta sigue a djangom.web: a fetch y a htmx, JSON `{"ok": false, "error"}` con 403 (sin X-CRM-Error, que
el JS de djangom.ui reserva para el CSRF vencido); a una página normal, 403.html con el texto en `exception` (cimejal
`solo_direccion`: «403 amable (o JSON)»). Sin sesión (si SesionRequeridaMiddleware no la atajó antes), lo mismo que
ese middleware: login con next para una página, 401 JSON para fetch y HX-Redirect para htmx.

Un módulo puede traer su propio 403 (`registrar_modulo(..., mensaje_sin_permiso=, plantilla_sin_permiso=)`): la
página y el JSON dicen lo mismo. Con `editar`, una vista que se ve con un nivel y se cambia con otro (la ficha que
Contabilidad lee y la ejecutiva edita) pide el segundo a todo lo que no sea GET o HEAD.
"""

from functools import wraps

from django.core.exceptions import ImproperlyConfigured
from django.http import JsonResponse
from django.shortcuts import render

from ..conf import ajuste
from ..web.middleware import respuesta_sin_sesion
from ..web.vistas import es_htmx, quiere_json
from ._registro import NIVELES_CON_PERMISO, registro
from .nucleo import partir, puede

MENSAJE_SIN_PERMISO = "No tienes permiso para esto. Si lo necesitas, pídeselo al administrador."
METODOS_DE_LECTURA = frozenset({"GET", "HEAD"})  # lo demás (POST, PUT, PATCH, DELETE, OPTIONS) pide `editar`


def sin_permiso(request, mensaje: str | None = None, modulo: str | None = None):
    """403 para quien entró pero no puede. El texto: `mensaje`, el del módulo o DJANGOM["PERMISOS_MENSAJE"]; la
    plantilla: la del módulo o DJANGOM["PERMISOS_PLANTILLA_403"] (por defecto 403.html, que el proyecto puede poner
    dentro de su marco para no dejar a nadie sin salida). Fetch y htmx reciben el mismo texto en JSON."""
    del_modulo = registro.modulos.get(modulo) if modulo else None
    mensaje = (
        mensaje or (del_modulo and del_modulo.mensaje_sin_permiso) or ajuste("PERMISOS_MENSAJE", MENSAJE_SIN_PERMISO)
    )
    if es_htmx(request) or quiere_json(request):
        return JsonResponse({"ok": False, "error": mensaje}, status=403)
    plantilla = (del_modulo and del_modulo.plantilla_sin_permiso) or ajuste("PERMISOS_PLANTILLA_403", "403.html")
    contexto = {"exception": mensaje, "mensaje": mensaje, "modulo": del_modulo}
    return render(request, plantilla, contexto, status=403)


def revisar(request, permiso: str, nivel: str | None = None, mensaje: str | None = None):
    """None si el usuario de la petición tiene el permiso; si no, la respuesta que corresponde."""
    usuario = getattr(request, "user", None)
    if usuario is None or not usuario.is_authenticated:
        return respuesta_sin_sesion(request)
    modulo, nivel = partir(permiso, nivel)
    if not puede(usuario, modulo, nivel):
        return sin_permiso(request, mensaje, modulo)
    return None


def _validar_forma(permiso: str, nivel: str | None) -> None:
    """Al decorar solo se revisa la forma: los módulos se registran en ready() y la vista puede importarse antes."""
    if nivel is None:
        _, _, nivel = str(permiso).partition(".")
    if nivel not in NIVELES_CON_PERMISO:
        raise ImproperlyConfigured(f"requiere({permiso!r}): nivel inválido {nivel!r}.")


def _permiso_del_metodo(request, permiso: str, nivel: str | None, editar: str | None) -> tuple[str, str | None]:
    if editar and request.method not in METODOS_DE_LECTURA:
        return editar, None
    return permiso, nivel


def requiere(permiso: str, nivel: str | None = None, *, editar: str | None = None, mensaje: str | None = None):
    """Decorador: `@requiere("ventas.editar")` o `@requiere("ventas", "editar")`.

    `editar`: el permiso que piden los métodos que cambian algo (todo menos GET y HEAD) en una vista que se ve con
    otro: `@requiere("eventos.ver", editar="eventos.editar")` (cimejal: Contabilidad lee la ficha, no la cambia).

    Para las filas, la vista además saca el registro con `permisos.obtener(request.user, Modelo, pk=pk)`: el
    permiso del módulo dice si entra a la sección; el alcance, qué registros de la sección son suyos.
    """
    _validar_forma(permiso, nivel)
    if editar is not None:
        _validar_forma(editar, None)

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            respuesta = revisar(request, *_permiso_del_metodo(request, permiso, nivel, editar), mensaje)
            return respuesta if respuesta is not None else vista(request, *args, **kwargs)

        return envoltura

    return decorador


class RequierePermiso:
    """Mixin de vistas de clase (va primero en las bases): `permiso = "ventas.ver"` y, si los métodos que cambian
    algo piden otro, `permiso_editar = "ventas.editar"`."""

    permiso: str = ""
    permiso_editar: str = ""
    mensaje_sin_permiso: str | None = None

    def dispatch(self, request, *args, **kwargs):
        if not self.permiso:
            raise ImproperlyConfigured(f'{type(self).__name__} necesita `permiso` (p. ej. "ventas.ver").')
        partir(self.permiso)
        if self.permiso_editar:
            partir(self.permiso_editar)
        necesario, _ = _permiso_del_metodo(request, self.permiso, None, self.permiso_editar or None)
        respuesta = revisar(request, necesario, None, self.mensaje_sin_permiso)
        if respuesta is not None:
            return respuesta
        return super().dispatch(request, *args, **kwargs)
