"""Pantallas de operación (fase E): una ejecución con sus pasos (reintentar, cancelar), las aprobaciones pendientes
del usuario (aprobar, rechazar con motivo), sus avisos (marcar leídos) y el consumo del paso «ia».

Permisos: la ejecución pide `automatizaciones.ver` y sus entradas, salidas y variables solo se ven con `administrar`,
como en la acción `automatizaciones.ejecucion`; reintentar y cancelar piden `editar`. Aprobaciones y avisos piden
«avisos.ver» y solo muestran los propios: uno ajeno responde 404. El consumo de IA pide `administrar`. Toda
escritura va por el ejecutor.
"""

from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom import contexto as reloj  # las vistas usan `contexto` para el de la plantilla
from djangom.periodo import periodo_y_aviso
from djangom.permisos import requiere
from djangom.web.vistas import MensajeDeError, id_entero, paginar, responder

from . import acciones as acciones_autom
from . import formulario, legible
from .esquema import enlace_valido
from .models import Aprobacion, Aviso, EjecucionDeRegla, Estado, EstadoAprobacion, Regla
from .vistas_reglas import _codificar, _ejecutar, navegacion

VER, EDITAR, ADMINISTRAR = acciones_autom.VER, acciones_autom.EDITAR, acciones_autom.ADMINISTRAR
VER_AVISOS = acciones_autom.VER_AVISOS
VIVAS = (Estado.PENDIENTE, Estado.ESPERANDO, Estado.APROBACION)
POR_PAGINA = 50


def _url_ejecucion(ejecucion) -> str:
    return reverse("djangom_automatizaciones:ejecucion", args=[ejecucion.pk])


@requiere(VER)
def ejecucion(request, pk):
    ejecucion = get_object_or_404(EjecucionDeRegla.objects.select_related("regla"), pk=pk)
    pasos = list(ejecucion.pasos_ejecutados.select_related("accion_ejecucion"))
    for paso in pasos:
        paso.etiqueta = legible.TIPOS_PASO.get(paso.tipo, "Registro" if paso.tipo == "log" else paso.tipo)
    puede_editar = permisos.puede(request.user, EDITAR)
    contexto = {
        "ejecucion": ejecucion,
        "pasos": pasos,
        "completo": permisos.puede(request.user, ADMINISTRAR),
        "reintentable": puede_editar and ejecucion.estado == Estado.FALLIDA,
        "cancelable": puede_editar and ejecucion.estado in VIVAS,
        "aprobaciones": ejecucion.aprobaciones.select_related("decidida_por"),
        "nav": navegacion(request, "reglas"),
    }
    return render(request, "djangom/automatizaciones/ejecucion.html", contexto)


def _operar(request, pk: int, accion: str, hecho: str):
    ejecucion = get_object_or_404(EjecucionDeRegla, pk=pk)
    try:
        _ejecutar(request, accion, {"id": ejecucion.pk})
    except acciones.ErrorDeAccion as error:
        return responder(request, _url_ejecucion(ejecucion), error.mensaje, ok=False)
    return responder(request, _url_ejecucion(ejecucion), hecho)


@require_POST
@requiere(EDITAR)
def reintentar(request, pk):
    return _operar(request, pk, "automatizaciones.reintentar", "La ejecución vuelve a correr desde el paso que falló.")


@require_POST
@requiere(EDITAR)
def cancelar(request, pk):
    return _operar(request, pk, "automatizaciones.cancelar", "Se canceló la ejecución.")


def _pendientes(usuario):
    return Aprobacion.objects.filter(
        aprobadores=usuario, estado=EstadoAprobacion.PENDIENTE, caduca_en__gt=reloj.ahora()
    ).select_related("ejecucion__regla")


@requiere(VER_AVISOS)
def aprobaciones(request):
    pagina = paginar(request, _pendientes(request.user), POR_PAGINA)
    contexto = {"pagina": pagina, "aprobaciones": pagina.object_list, "consulta": "",
                "nav": navegacion(request, "aprobaciones")}  # fmt: skip
    return render(request, "djangom/automatizaciones/aprobaciones.html", contexto)


def _propia(request, pk: int) -> Aprobacion:
    aprobacion = (
        Aprobacion.objects.filter(pk=pk, aprobadores=request.user)
        .select_related("ejecucion__regla", "decidida_por")
        .first()
    )
    if aprobacion is None:
        raise Http404("No se encontró la aprobación.")
    return aprobacion


def _contexto_aprobacion(request, aprobacion, errores=None, motivo="") -> dict:
    return {
        "aprobacion": aprobacion,
        "pendiente": aprobacion.estado == EstadoAprobacion.PENDIENTE and aprobacion.caduca_en > reloj.ahora(),
        "errores": errores or {},
        "motivo": motivo,
        "nav": navegacion(request, "aprobaciones"),
    }


@requiere(VER_AVISOS)
def aprobacion(request, pk):
    contexto = _contexto_aprobacion(request, _propia(request, pk))
    return render(request, "djangom/automatizaciones/aprobacion.html", contexto)


def _decidir(request, pk: int, accion: str, hecho: str):
    motivo = (request.POST.get("motivo") or "").strip()[:1000]
    aprobacion = _propia(request, pk)
    try:
        _ejecutar(request, accion, {"id": aprobacion.pk, "motivo": motivo})
    except acciones.ErrorDeAccion as error:
        errores: dict[str, list[str]] = {}
        for e in error.errores or [{"campo": "", "mensaje": error.mensaje}]:
            campo = "motivo" if e.get("campo") == "motivo" else formulario.GENERAL
            errores.setdefault(campo, []).append(formulario.traducir(e.get("mensaje", "")))
        if errores.get("motivo") and accion.endswith("rechazar"):
            errores["motivo"] = ["Escribe por qué la rechazas."]
        mensaje = MensajeDeError(next(iter(errores.values()))[0])
        mensaje.errores = errores
        aprobacion.refresh_from_db()
        url = reverse("djangom_automatizaciones:aprobacion", args=[aprobacion.pk])
        return responder(request, url, mensaje, ok=False, plantilla="djangom/automatizaciones/aprobacion.html",
                         contexto=_contexto_aprobacion(request, aprobacion, errores, motivo))  # fmt: skip
    return responder(request, reverse("djangom_automatizaciones:aprobaciones"), hecho)


@require_POST
@requiere(VER_AVISOS)
def aprobar(request, pk):
    return _decidir(request, pk, "automatizaciones.aprobar", "Aprobaste la solicitud: la automatización sigue.")


@require_POST
@requiere(VER_AVISOS)
def rechazar(request, pk):
    return _decidir(request, pk, "automatizaciones.rechazar", "Rechazaste la solicitud: la automatización terminó.")


VISTAS_AVISOS = {"todos": "Todos", "no_leidos": "Sin leer", "leidos": "Leídos"}


@requiere(VER_AVISOS)
def avisos(request):
    ver = request.GET.get("ver") if request.GET.get("ver") in VISTAS_AVISOS else "todos"
    qs = Aviso.objects.filter(usuario=request.user)
    if ver != "todos":
        qs = qs.filter(leido=ver == "leidos")
    pagina = paginar(request, qs, POR_PAGINA)
    for aviso in pagina:
        aviso.enlace_seguro = aviso.enlace if aviso.enlace and enlace_valido(aviso.enlace) else ""
    contexto = {
        "pagina": pagina,
        "avisos": pagina.object_list,
        "ver": ver,
        "vistas": VISTAS_AVISOS,
        "consulta": _codificar([("ver", ver)]) if ver != "todos" else "",
        "hay_sin_leer": Aviso.objects.filter(usuario=request.user, leido=False).exists(),
        "nav": navegacion(request, "avisos"),
    }
    return render(request, "djangom/automatizaciones/avisos.html", contexto)


@require_POST
@requiere(VER_AVISOS)
def marcar_leido(request):
    ids = [i for i in (id_entero(v) for v in request.POST.getlist("id")) if i is not None][: acciones_autom.TOPE]
    todos = request.POST.get("todos") == "1"
    destino = reverse("djangom_automatizaciones:avisos")
    if not ids and not todos:
        return responder(request, destino, "Elige qué avisos marcar.", ok=False)
    marcados = _ejecutar(request, "automatizaciones.marcar_leido", {"ids": ids, "todos": todos}).salida["marcados"]
    return responder(request, destino, f"Se marcaron {marcados} aviso{'s' if marcados != 1 else ''} como leído"
                     f"{'s' if marcados != 1 else ''}.")  # fmt: skip


@requiere(ADMINISTRAR)
def consumo(request):
    """La misma lectura que `automatizaciones.consumo_ia`, sin pasar por el ejecutor: ver una página no es una
    operación que la bitácora tenga que guardar."""
    periodo, aviso = periodo_y_aviso(request.GET, reloj.hoy(), defecto="este_mes")
    regla = id_entero(request.GET.get("regla") or "")
    datos = acciones_autom.ConsumoIAIn(regla=regla, desde=periodo.desde, hasta=periodo.hasta)
    contexto = {
        "periodo": periodo,
        "aviso_periodo": aviso,
        "regla_elegida": regla,
        "reglas": Regla.objects.filter(consumos_ia__isnull=False).distinct().only("pk", "nombre"),
        "consumo": acciones_autom.consumo_ia(request.user, datos),
        "nav": navegacion(request, "consumo"),
    }
    return render(request, "djangom/automatizaciones/consumo.html", contexto)
