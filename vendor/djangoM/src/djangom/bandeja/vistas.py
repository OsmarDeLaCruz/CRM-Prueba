"""Pantallas de referencia: lista, conversación y responder. Cada CRM hace las suyas con `consultas`, `servicios` y las
acciones; estas no llevan más que los componentes `dm-` y sirven para probar el módulo. Toda escritura va por
`acciones.ejecutar`. A una petición con HX-Request se responde solo la región que cambia."""

from urllib.parse import urlencode

from django.contrib import messages
from django.core.handlers.asgi import ASGIRequest
from django.http import Http404, JsonResponse, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.adjuntos.descarga import servir
from djangom.conf import ajuste
from djangom.periodo import periodo_y_aviso
from djangom.web.vistas import es_htmx, id_entero, paginar

from . import canales, consultas, servicios, tiempo_real
from .acciones import EDITAR, VER
from .models import AdjuntoDeMensaje, Bandeja, Conversacion, EstadoAdjunto, EstadoConversacion, Mensaje

POR_PAGINA = 30


def _base() -> str:
    return ajuste("PLANTILLA_BASE", "djangom/base.html")


def _tiempo_real(request) -> dict:
    return {
        "url_cambios": reverse("djangom_bandeja:cambios"),
        "url_sse": reverse("djangom_bandeja:eventos") if ajuste("BANDEJA_SSE", True) else "",
        "cursor": tiempo_real.cursor_actual(request.user),
        "sondeo": ajuste("BANDEJA_SONDEO_SEGUNDOS", 15),
    }


@require_safe
@permisos.requiere(VER)
def lista(request):
    usuario, get = request.user, request.GET
    periodo, aviso = periodo_y_aviso(get, timezone.localdate(), defecto=None)
    asignado = get.get("asignado", "")
    filtros = {"bandeja": id_entero(get.get("bandeja")), "estado": get.get("estado", ""), "asignado": asignado,
               "q": get.get("q", "").strip()[:200], "aviso": aviso}  # fmt: skip
    estado = filtros["estado"] if filtros["estado"] in EstadoConversacion.values else None
    qs = consultas.conversaciones(usuario, bandeja_id=filtros["bandeja"], estado=estado,
                                  asignado=asignado if asignado in ("yo", "nadie") else None, q=filtros["q"],
                                  periodo=periodo)  # fmt: skip
    consulta = {k: v for k, v in get.items() if k != "pagina"}
    contexto = {
        "plantilla_base": _base(), "pagina": paginar(request, qs, POR_PAGINA), "filtros": filtros, "periodo": periodo,
        "consulta": urlencode(consulta), "bandejas": permisos.visibles(usuario, Bandeja),
        "estados": EstadoConversacion.choices, **_tiempo_real(request),
    }  # fmt: skip
    if es_htmx(request):
        return render(request, "djangom/bandeja/_filas.html", contexto)
    return render(request, "djangom/bandeja/lista.html", contexto)


def _opciones(c: Conversacion) -> dict:
    """Sin el canal instalado la conversación se puede leer, pero no contestar."""
    try:
        return servicios.opciones_de_envio(c)
    except canales.CanalDesconocido:
        return {"puede_escribir": False, "puede_adjuntar": False, "plantillas": [],
                "ventana": {"abierta": False, "cierra_en": None, "requiere_plantilla": False}}  # fmt: skip


@require_safe
@permisos.requiere(VER)
def conversacion(request, pk):
    c = permisos.obtener(
        request.user, Conversacion.objects.select_related("bandeja", "identidad__contacto", "asignado_a"), pk=pk
    )
    contexto = {"plantilla_base": _base(), "c": c, "mensajes": consultas.ultimos_mensajes(c)}
    if es_htmx(request):
        return render(request, "djangom/bandeja/_mensajes.html", contexto)
    contexto.update({
        "opciones": _opciones(c), "agentes": servicios.agentes_de(c.bandeja), "estados": EstadoConversacion.choices,
        "puede_editar": permisos.puede(request.user, EDITAR), "tiene_bot": c.bandeja.bot_id is not None,
        **_tiempo_real(request),
    })  # fmt: skip
    return render(request, "djangom/bandeja/conversacion.html", contexto)


def _datos_responder(request, pk) -> dict:
    archivos = [{"nombre": f.name, "archivo": f} for f in request.FILES.getlist("archivos")]
    plantilla = request.POST.get("plantilla", "").strip()
    return {"id": pk, "texto": request.POST.get("texto", ""), "archivos": archivos,
            "plantilla": {"nombre": plantilla} if plantilla else None}  # fmt: skip


OPERACIONES = {
    "responder": ("bandeja.responder", _datos_responder),
    "anotar": ("bandeja.anotar", lambda r, pk: {"id": pk, "texto": r.POST.get("texto", "")}),
    "asignar": ("bandeja.asignar", lambda r, pk: {"id": pk, "usuario_id": id_entero(r.POST.get("usuario_id"))}),
    "tomar": ("bandeja.tomar", lambda r, pk: {"id": pk}),
    "devolver": ("bandeja.devolver_al_bot", lambda r, pk: {"id": pk}),
    "estado": ("bandeja.cambiar_estado", lambda r, pk: {"id": pk, "estado": r.POST.get("estado", "")}),
    "leida": ("bandeja.marcar_leida", lambda r, pk: {"id": pk}),
}


def _ejecutar(request, nombre: str, datos: dict) -> None:
    try:
        acciones.ejecutar(nombre, request.user, datos)
    except acciones.NoEncontrado:
        raise Http404("No se encontró.") from None
    except acciones.ErrorDeAccion as error:
        detalle = "; ".join(e["mensaje"] for e in error.errores if e.get("mensaje"))
        messages.error(request, detalle or error.mensaje)


@require_POST
@permisos.requiere(EDITAR)
def operar(request, pk, operacion):
    if operacion not in OPERACIONES:
        raise Http404("No existe esa operación.")
    nombre, armar = OPERACIONES[operacion]
    _ejecutar(request, nombre, armar(request, pk))
    return redirect("djangom_bandeja:conversacion", pk=pk)


@require_POST
@permisos.requiere(EDITAR)
def reintentar(request, pk):
    mensaje = permisos.obtener(request.user, Mensaje, pk=pk)
    _ejecutar(request, "bandeja.reintentar", {"id": pk})
    return redirect("djangom_bandeja:conversacion", pk=mensaje.conversacion_id)


@require_safe
@permisos.requiere(VER)
def adjunto(request, pk):
    fila = permisos.obtener(request.user, AdjuntoDeMensaje.objects.select_related("adjunto"), pk=pk)
    if fila.estado != EstadoAdjunto.LISTO or fila.adjunto is None:
        raise Http404("El archivo no está disponible.")
    return servir(fila.adjunto, descargar=True)


@require_safe
@permisos.requiere(VER)
def cambios(request):
    """El sondeo: la reserva cuando no hay SSE."""
    desde = id_entero(request.GET.get("desde"))
    if desde is None:
        return JsonResponse({"cursor": tiempo_real.cursor_actual(request.user), "cambios": []})
    filas = tiempo_real.leer(request.user, desde)
    return JsonResponse({"cursor": filas[-1]["id"] if filas else desde, "cambios": filas})


@require_safe
@permisos.requiere(VER)
def eventos(request):
    """SSE. Al reconectar, `Last-Event-ID` manda sobre `?desde`, que se quedó en el de la primera conexión."""
    if not ajuste("BANDEJA_SSE", True):
        raise Http404("SSE apagado.")
    desde = id_entero(request.headers.get("Last-Event-ID")) or id_entero(request.GET.get("desde"))
    if desde is None:
        desde = tiempo_real.cursor_actual(request.user)
    # Se resuelve aquí: el generador asíncrono no puede tocar la sesión perezosa.
    usuario = request.user._wrapped if hasattr(request.user, "_wrapped") else request.user
    generador = tiempo_real.flujo_asincrono if isinstance(request, ASGIRequest) else tiempo_real.flujo
    respuesta = StreamingHttpResponse(generador(usuario, desde), content_type="text/event-stream")
    respuesta["Cache-Control"] = "no-cache, no-store"
    respuesta["X-Accel-Buffering"] = "no"
    return respuesta
