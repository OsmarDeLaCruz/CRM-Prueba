"""La página del tablero y el endpoint de mover una tarjeta. Las URL salen de `Tablero.rutas(nombre)`.

Mover recibe por POST `objeto` (pk), `columna` (destino) y `desde` (la columna en que la veía quien la movió):
- éxito: `responder` con el aviso y `{"columna": destino}` (JSON 200, 204 + HX-Redirect a htmx, redirect con aviso);
- negado (`MovimientoNegado` o ValidationError del servicio): `responder` con ok=False, el texto del servicio y nada
  guardado; tablero.js devuelve la tarjeta a su lugar (cimejal M6);
- ya no estaba en `desde` (otra persona lo movió con este tablero abierto): 409 con `columna`, la real, y nada
  guardado; antes se pisaba su cambio o se daba por propio (Creativo H26 y N13);
- ajeno o inexistente: 404, sin confirmar que existe (djangom.permisos);
- a una columna que `pide` un formulario: sin datos válidos, `responder` con ok=False y los errores por campo (400),
  que tablero.js pinta en el <dialog>; con ellos, `Tablero.mover(..., datos=cleaned_data)`.
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from djangom.conf import ajuste
from djangom.permisos.nucleo import puede
from djangom.permisos.vistas import revisar
from djangom.web.vistas import errores_de, es_htmx, quiere_json, responder, volver

from . import movimiento
from .nucleo import DECLARADAS, MovimientoNegado, Tablero

SUFIJO_MOVER = "_mover"


def _url_hermana(request, sufijo_quitar: str = "", sufijo_poner: str = "") -> str:
    """La URL de la otra vista del mismo tablero, con lo que capturó el include del proyecto («<int:obra>/tablero/»)."""
    match = request.resolver_match
    nombre = match.view_name
    if sufijo_quitar:
        nombre = nombre.removesuffix(sufijo_quitar)
    # Lo capturado por el include no está en captured_kwargs (Django solo pone ahí lo de la última ruta).
    capturado = {k: v for k, v in match.kwargs.items() if k not in match.extra_kwargs}
    return reverse(nombre + sufijo_poner, args=match.args, kwargs=capturado)


def _permiso_mover(t: Tablero) -> str | None:
    return t.permiso_mover or t.permiso_ver


@require_safe
def tablero(request, *args, tablero: type[Tablero], **kwargs):
    t = tablero()
    if t.permiso_ver and (respuesta := revisar(request, t.permiso_ver)) is not None:
        return respuesta
    t.preparar(request)
    permiso = _permiso_mover(t)
    puede_mover = request.user.is_authenticated and (not permiso or puede(request.user, permiso))
    nombre = request.resolver_match.url_name or "tablero"
    contexto = {
        "plantilla_base": ajuste("PLANTILLA_BASE", "djangom/base.html"),
        "tablero": t,
        "columnas": t.armar(request, puede_mover),
        "filtros": t.formulario_filtros(request),
        "puede_mover": puede_mover,
        "url_mover": _url_hermana(request, sufijo_poner=SUFIJO_MOVER),
        "tablero_id": f"dm-tablero-{nombre}",
        **t.contexto(request),
    }
    return render(request, t.plantilla, contexto)


def _texto(error: Exception) -> str:
    if isinstance(error, ValidationError):
        return " ".join(error.messages) or "No se pudo mover."
    return str(error) or "No se pudo mover."


def _ya_no_estaba(request, defecto: str, texto: str, columna: str):
    """409 a fetch y htmx con la columna real; a un formulario, el aviso y de vuelta al tablero."""
    if es_htmx(request) or quiere_json(request):
        return JsonResponse({"ok": False, "error": texto, "columna": columna, "recargar": True}, status=409)
    messages.error(request, texto, fail_silently=True)
    return volver(request, defecto)


def _correr(request, t, pk, columna, desde):
    """Por el ejecutor si el tablero tiene acciones (la misma revisión y bitácora que un agente); si no, directo.
    Lanza lo mismo en los dos caminos: Http404, YaSeMovio, FormularioInvalido, MovimientoNegado o ValidationError."""
    nombre = DECLARADAS.nombre(type(t), "mover")
    if nombre is None:
        with transaction.atomic():
            return movimiento.mover(t, request, pk, columna, desde, request.POST)
    from djangom import acciones

    propios = {"objeto", "columna", "desde", "csrfmiddlewaretoken"}
    datos = {
        "id": pk,
        "columna": columna,
        "desde": desde,
        "peticion": request,
        "datos": {k: v for k, v in request.POST.items() if k not in propios},
    }
    try:
        return acciones.ejecutar(nombre, request.user, datos).valor
    except acciones.NoEncontrado:
        raise Http404("Tarjeta no encontrada") from None
    except acciones.ReglaDeNegocio as error:
        raise (error.__cause__ or MovimientoNegado(error.mensaje)) from None
    except acciones.EntradaInvalida as error:
        raise MovimientoNegado(error.mensaje) from None


@require_POST
def mover(request, *args, tablero: type[Tablero], **kwargs):
    t = tablero()
    permiso = _permiso_mover(t)
    if permiso and (respuesta := revisar(request, permiso)) is not None:
        return respuesta
    t.preparar(request)
    defecto = _url_hermana(request, sufijo_quitar=SUFIJO_MOVER)
    columna = request.POST.get("columna", "")
    if t.columna(columna) is None:
        return responder(request, defecto, "Esa columna no existe en el tablero. Recarga la página.", ok=False)
    try:
        hecho = _correr(request, t, request.POST.get("objeto", ""), columna, request.POST.get("desde", ""))
    except movimiento.YaSeMovio as error:
        return _ya_no_estaba(request, defecto, str(error), error.columna)
    except movimiento.FormularioInvalido as error:
        return responder(request, defecto, errores_de(error.form), ok=False, form=error.form)
    except (MovimientoNegado, ValidationError) as error:
        return responder(request, defecto, _texto(error), ok=False)
    return responder(request, defecto, hecho["mensaje"], datos={"columna": hecho["columna"]})
