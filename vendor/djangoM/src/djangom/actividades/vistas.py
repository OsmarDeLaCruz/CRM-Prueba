"""Vistas de actividades: «Mi agenda», detalle, y alta, edición, completar, reprogramar y cancelar.

Cada formulario sirve en página (sin JS) y dentro de un <dialog>: actividades.js pide el mismo URL con la cabecera
HX-Request, recibe solo el fragmento del diálogo y envía el formulario igual que htmx (un proyecto con htmx no
necesita el JS: el fragmento trae hx-post). La respuesta sale de djangom.web.vistas.responder: 204 con HX-Redirect al
guardar, el fragmento con sus errores si no; JSON a fetch; aviso y redirect (o la página con 422) a un formulario normal.

Permisos: «actividades.ver» para mirar y «actividades.editar» para escribir; cada actividad se lee con
permisos.obtener (lo ajeno responde 404) y el objeto relacionado con permisos.exigir.

Toda escritura va por el ejecutor (`acciones.ejecutar("actividades.…")`, ver acciones.py), el mismo camino que usa un
agente: el formulario pinta y valida, el ejecutor revisa permiso, alcance y reglas, y deja Ejecucion y Evento. Un
ErrorDeAccion se muestra con el mismo mensaje que antes daba la excepción del servicio.
"""

from urllib.parse import urlsplit

from django.http import Http404, QueryDict
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_safe

from djangom import acciones, permisos
from djangom.auditoria.bitacora import historial
from djangom.conf import ajuste
from djangom.fechas import dia_largo
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.web.vistas import errores_de, es_htmx, es_segura, id_entero, pagina_de_origen, responder

from . import servicios
from .apps import MODULO
from .formularios import ActividadForm, CancelarForm, CompletarForm, ReprogramarForm
from .models import Actividad, tipos

PAGINA = "djangom/actividades/formulario.html"
DIALOGO = "djangom/actividades/_dialogo.html"


def plantilla_base() -> str:
    return ajuste("PLANTILLA_BASE", "djangom/base.html")


def _parcial(request) -> bool:
    """¿Pide solo el fragmento del diálogo? (htmx o actividades.js, que mandan HX-Request)."""
    return es_htmx(request)


def _agenda_url() -> str:
    return reverse("djangom_actividades:agenda")


def _detalle_url(actividad: Actividad) -> str:
    return reverse("djangom_actividades:detalle", args=[actividad.pk])


def _obtener(request, pk: int) -> Actividad:
    return permisos.obtener(request.user, Actividad.objects.select_related("responsable"), pk=pk)


def _regreso(request) -> str:
    """A dónde volver después de guardar: `next` si viene, si no la página desde la que se abrió el formulario
    (HX-Current-URL o Referer). Nunca el formulario mismo ni otro sitio."""
    candidato = request.POST.get("next") or request.GET.get("next") or ""
    if not candidato:
        candidato = pagina_de_origen(request) if _parcial(request) else request.headers.get("Referer", "")
    if not es_segura(request, candidato) or urlsplit(candidato).path == request.path:
        return ""
    return candidato


def _contexto_form(request, *, titulo: str, accion: str, boton: str, form, actividad=None, **extra) -> dict:
    regreso = _regreso(request)
    return {
        "plantilla_base": plantilla_base(),
        "titulo": titulo,
        "accion": accion,
        "boton": boton,
        "form": form,
        "actividad": actividad,
        "next": regreso,
        "volver": regreso or (_detalle_url(actividad) if actividad else _agenda_url()),
        **extra,
    }


def _enviado(request):
    """Los datos del POST, aunque venga vacío (completar con un clic): `request.POST or None` lo dejaría sin enviar."""
    return request.POST if request.method == "POST" else None


def _mostrar(request, contexto: dict, status: int = 200):
    return render(request, DIALOGO if _parcial(request) else PAGINA, contexto, status=status)


def _error(request, contexto: dict, form, defecto: str):
    """Errores de validación: el fragmento (htmx) o la página (422) con lo escrito, o JSON con errores por campo."""
    plantilla = DIALOGO if _parcial(request) else PAGINA
    return responder(request, defecto, errores_de(form), ok=False, form=form, plantilla=plantilla, contexto=contexto)


def _cerrada(request, actividad: Actividad, error: Exception):
    return responder(request, _detalle_url(actividad), str(error), ok=False)


def _con_id(datos: dict, *campos: str) -> dict:
    """Los datos de un formulario para la entrada de la acción: los usuarios viajan por id."""
    return {k: (v.pk if k in campos and v is not None else v) for k, v in datos.items()}


# --- Agenda --------------------------------------------------------------------------------------------------------


def _sin(params: QueryDict, claves) -> str:
    copia = params.copy()
    for c in claves:
        copia.pop(c, None)
    return copia.urlencode()


@require_safe
@permisos.requiere(f"{MODULO}.ver")
def agenda(request):
    """«Mi agenda»: vencidas, hoy, próximas y lo cerrado, con filtro de responsable, tipo y periodo opcional."""
    hoy = timezone.localdate()
    usuario = request.user
    administra = permisos.nivel_de(usuario, MODULO) == "administrar"
    qs = servicios.visibles(usuario)

    responsable = request.GET.get("responsable") or "yo"
    responsable_id = id_entero(responsable)
    if responsable_id == usuario.pk:
        responsable = "yo"
    if responsable == "yo":
        qs = qs.filter(responsable=usuario)
    elif administra and responsable_id is not None:
        qs = qs.filter(responsable_id=responsable_id)
        responsable = str(responsable_id)
    else:
        responsable = "todas"
    tipo = request.GET.get("tipo", "")
    if tipo not in dict(tipos()):
        tipo = ""
    if tipo:
        qs = qs.filter(tipo=tipo)

    periodo, aviso = periodo_y_aviso(request.GET, hoy, defecto=None)
    sin_periodo = _sin(request.GET, CLAVES_PERIODO)
    contexto = {
        "plantilla_base": plantilla_base(),
        "agenda": servicios.agenda(qs, hoy, periodo),
        "hoy": hoy,
        "hoy_largo": dia_largo(hoy, hoy),
        "periodo": periodo,
        "aviso_periodo": aviso,
        "filtros": {"responsable": responsable, "tipo": tipo},
        "administra": administra,
        "con_responsable": responsable != "yo",
        "responsables": [u for u in servicios.responsables() if u.pk != usuario.pk] if administra else [],
        "tipos": tipos(),
        "puede_editar": permisos.puede(usuario, f"{MODULO}.editar"),
        "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "url_aqui": request.get_full_path(),
    }
    return render(request, "djangom/actividades/agenda.html", contexto)


@require_safe
@permisos.requiere(f"{MODULO}.ver")
def detalle(request, pk: int):
    actividad = _obtener(request, pk)
    siguientes = servicios.visibles(request.user, actividad.siguientes.all()).select_related("responsable")
    anterior = None
    if actividad.anterior_id:
        anterior = servicios.visibles(request.user).filter(pk=actividad.anterior_id).first()
    return render(
        request,
        "djangom/actividades/detalle.html",
        {
            "plantilla_base": plantilla_base(),
            "actividad": actividad,
            "anterior": anterior,
            "siguientes": list(siguientes),
            "registros": historial(actividad),
            "hoy": timezone.localdate(),
            "puede_editar": permisos.puede(request.user, f"{MODULO}.editar"),
            "url_aqui": request.get_full_path(),
        },
    )


# --- Alta y edición ------------------------------------------------------------------------------------------------


def _objeto_pedido(request):
    """El objeto de ?objeto=app.modelo:pk (o del campo `objeto` del POST), si el usuario lo ve; None sin referencia."""
    ref = request.POST.get("objeto") or request.GET.get("objeto") or ""
    if not ref:
        return None, ""
    objeto = servicios.objeto_de_ref(ref)
    if objeto is None:
        raise Http404("Registro no encontrado")
    permisos.exigir(request.user, objeto)
    return objeto, ref


@require_http_methods(["GET", "POST"])
@permisos.requiere(f"{MODULO}.editar")
def nueva(request):
    objeto, ref = _objeto_pedido(request)
    defecto = _agenda_url()
    if objeto is not None and hasattr(objeto, "get_absolute_url"):
        defecto = objeto.get_absolute_url()
    titulo = f"Agendar actividad · {objeto}" if objeto is not None else "Agendar actividad"
    if request.method == "POST":
        form = ActividadForm(request.POST, usuario=request.user, objeto=objeto)
    else:
        form = ActividadForm(usuario=request.user, objeto=objeto, initial={"vence": timezone.localdate()})
    contexto = _contexto_form(
        request,
        titulo=titulo,
        accion=reverse("djangom_actividades:nueva"),
        boton="Agendar",
        form=form,
        objeto=objeto,
        ref=ref,
    )
    if request.method != "POST":
        return _mostrar(request, contexto)
    if not form.is_valid():
        return _error(request, contexto, form, defecto)
    try:
        hecho = acciones.ejecutar(
            "actividades.crear", request.user, {**_con_id(form.datos(), "responsable"), "objeto": ref}
        )
    except acciones.ErrorDeAccion as error:
        return responder(request, defecto, error.mensaje, ok=False)
    actividad = hecho.valor
    return responder(
        request,
        defecto,
        f"Actividad agendada para el {dia_largo(actividad.vence)}.",
        datos={"id": actividad.pk, "url": _detalle_url(actividad)},
    )


@require_http_methods(["GET", "POST"])
@permisos.requiere(f"{MODULO}.editar")
def editar(request, pk: int):
    actividad = _obtener(request, pk)
    if not actividad.pendiente:
        return _cerrada(request, actividad, servicios.ActividadCerrada("Una actividad cerrada ya no se edita."))
    form = ActividadForm(_enviado(request), instance=actividad, usuario=request.user)
    contexto = _contexto_form(
        request,
        titulo="Editar actividad",
        accion=reverse("djangom_actividades:editar", args=[pk]),
        boton="Guardar",
        form=form,
        actividad=actividad,
    )
    if request.method != "POST":
        return _mostrar(request, contexto)
    if not form.is_valid():
        return _error(request, contexto, form, _detalle_url(actividad))
    # form.is_valid() ya copió los datos a la instancia: los servicios releen la fila de la base y comparan contra ella.
    try:
        acciones.ejecutar("actividades.editar", request.user, {"id": pk, **_con_id(form.datos(), "responsable")})
    except acciones.ErrorDeAccion as error:
        return _cerrada(request, actividad, error)
    return responder(request, _detalle_url(actividad), "Actividad guardada.", datos={"id": actividad.pk})


# --- Completar, reprogramar, cancelar ------------------------------------------------------------------------------


@require_http_methods(["GET", "POST"])
@permisos.requiere(f"{MODULO}.editar")
def completar(request, pk: int):
    """Un clic (POST sin campos) la marca como hecha; el diálogo agrega resultado y siguiente paso."""
    actividad = _obtener(request, pk)
    form = CompletarForm(_enviado(request), actividad=actividad, usuario=request.user)
    contexto = _contexto_form(
        request,
        titulo=f"Completar · {actividad.titulo}",
        accion=reverse("djangom_actividades:completar", args=[pk]),
        boton="Marcar como hecha",
        form=form,
        actividad=actividad,
        grupo_siguiente=True,
    )
    if not actividad.pendiente:
        return _cerrada(request, actividad, servicios.ActividadCerrada())
    if request.method != "POST":
        return _mostrar(request, contexto)
    if not form.is_valid():
        return _error(request, contexto, form, _detalle_url(actividad))
    datos = {"id": pk, "resultado": form.cleaned_data["resultado"]}
    if (siguiente := form.siguiente()) is not None:
        datos["siguiente"] = _con_id(siguiente, "responsable")
    try:
        hecho = acciones.ejecutar("actividades.completar", request.user, datos)
    except acciones.ErrorDeAccion as error:
        return _cerrada(request, actividad, error)
    siguiente = hecho.valor["siguiente"]
    mensaje = "Actividad hecha."
    datos = {"id": actividad.pk}
    if siguiente is not None:
        mensaje += f" Siguiente paso agendado para el {dia_largo(siguiente.vence)}."
        datos["siguiente"] = siguiente.pk
    return responder(request, _detalle_url(actividad), mensaje, datos=datos)


@require_http_methods(["GET", "POST"])
@permisos.requiere(f"{MODULO}.editar")
def reprogramar(request, pk: int):
    actividad = _obtener(request, pk)
    if not actividad.pendiente:
        return _cerrada(request, actividad, servicios.ActividadCerrada())
    form = ReprogramarForm(_enviado(request), actividad=actividad)
    contexto = _contexto_form(
        request,
        titulo=f"Reprogramar · {actividad.titulo}",
        accion=reverse("djangom_actividades:reprogramar", args=[pk]),
        boton="Reprogramar",
        form=form,
        actividad=actividad,
    )
    if request.method != "POST":
        return _mostrar(request, contexto)
    if not form.is_valid():
        return _error(request, contexto, form, _detalle_url(actividad))
    d = form.cleaned_data
    datos = {"id": pk, "vence": d["vence"], "motivo": d.get("motivo", "")}
    if "hora" in request.POST:  # sin el campo hora en el POST se conserva la que tenía (cimejal)
        datos["hora"] = d.get("hora")
    try:
        hecho = acciones.ejecutar("actividades.reprogramar", request.user, datos)
    except acciones.ErrorDeAccion as error:
        return _cerrada(request, actividad, error)
    return responder(
        request, _detalle_url(actividad), f"Actividad movida al {dia_largo(hecho.valor.vence)}.", datos={"id": pk}
    )


@require_http_methods(["GET", "POST"])
@permisos.requiere(f"{MODULO}.editar")
def cancelar(request, pk: int):
    actividad = _obtener(request, pk)
    if not actividad.pendiente:
        return _cerrada(request, actividad, servicios.ActividadCerrada())
    form = CancelarForm(_enviado(request))
    contexto = _contexto_form(
        request,
        titulo=f"Cancelar · {actividad.titulo}",
        accion=reverse("djangom_actividades:cancelar", args=[pk]),
        boton="Cancelar actividad",
        form=form,
        actividad=actividad,
        peligro=True,
    )
    if request.method != "POST":
        return _mostrar(request, contexto)
    if not form.is_valid():
        return _error(request, contexto, form, _detalle_url(actividad))
    try:
        acciones.ejecutar(
            "actividades.cancelar", request.user, {"id": pk, "motivo": form.cleaned_data.get("motivo", "")}
        )
    except acciones.ErrorDeAccion as error:
        return _cerrada(request, actividad, error)
    return responder(request, _detalle_url(actividad), "Actividad cancelada.", datos={"id": pk})
