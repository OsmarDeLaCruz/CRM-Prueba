"""Vistas de referencia: lista, exportar, detalle, alta, edición, comentar, asignar, estado, prioridad, reabrir e
indicadores. Prueban el comportamiento; cada CRM hace las suyas. Toda escritura pasa por `acciones.ejecutar`."""

from urllib.parse import urlencode

from django.apps import apps
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.contactos.forms import nombre_de_usuario
from djangom.contactos.models import Contacto
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.periodo import barra_periodo, periodo_de
from djangom.permisos import requiere
from djangom.web.vistas import errores_de, id_entero, paginar, responder

from . import consultas, indicadores, servicios
from .apps import MODULO
from .formularios import ComentarioForm, TicketForm
from .models import Categoria, Estado, Prioridad, Ticket
from .reloj import GrupoEstado

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
HISTORIAL_MAX = 100


def _url_detalle(t) -> str:
    return reverse("djangom_servicio:detalle", args=[t.pk])


def _destino(request, pk: int) -> str:
    """El detalle si lo sigue viendo: con alcance limitado, quien lo asigna a otra persona vuelve a la lista."""
    if permisos.visibles(request.user, Ticket).filter(pk=pk).exists():
        return reverse("djangom_servicio:detalle", args=[pk])
    return reverse("djangom_servicio:lista")


def _sin_pagina(request) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k != "pagina" and v])


@requiere(VER)
def lista(request):
    qs, filtros, periodo = consultas.filtrar(request.user, request.GET)
    pagina = paginar(request, qs, ajuste("SERVICIO_POR_PAGINA", 50))
    contexto = {
        "pagina": pagina,
        "tickets": pagina.object_list,
        "filtros": filtros,
        "periodo": periodo,
        "consulta": _sin_pagina(request),
        "grupos": consultas.GRUPOS,
        "estados": Estado.objects.filter(activo=True),
        "prioridades": Prioridad.choices,
        "categorias": Categoria.objects.filter(activa=True),
        "puede_editar": permisos.puede(request.user, EDITAR),
        "seccion": "cola" if filtros["asignado"] == "sin" else "lista",
    }
    return render(request, "djangom/servicio/lista.html", contexto)


@requiere(VER)
def exportar(request):
    qs, filtros, periodo = consultas.filtrar(request.user, request.GET)
    columnas = [
        Columna("folio", "Folio"),
        Columna("asunto", "Asunto", ancho=40),
        Columna("contacto", "Contacto", ancho=30),
        Columna("estado", "Estado"),
        Columna("prioridad", "Prioridad"),
        Columna("asignado", "Asignado"),
        Columna("creado", "Creado", "fecha"),
        Columna("vencido", "Vencido"),
    ]
    filas = [
        {
            "folio": t.folio, "asunto": t.asunto, "contacto": t.contacto.nombre, "estado": t.estado.nombre,
            "prioridad": t.get_prioridad_display(), "asignado": nombre_de_usuario(t.asignado) if t.asignado else "",
            "creado": timezone.localdate(t.creado), "vencido": "Sí" if t.reloj.vencido else "No",
        }
        for t in qs
    ]  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Grupo", consultas.GRUPOS[filtros["grupo"]])]
    if periodo is not None:
        elegidos.append(("Alta", periodo.etiqueta))
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Tickets", columnas, filas), "Tickets", metadatos=metadatos)


def _con_adjuntos() -> bool:
    if not apps.is_installed("djangom.adjuntos"):
        return False
    return "djangom_servicio.ticket" in {m.lower() for m in ajuste("ADJUNTOS_MODELOS", ())}


@requiere(VER)
def detalle(request, pk):
    t = permisos.obtener(
        request.user, Ticket.objects.select_related("contacto", "estado", "categoria", "asignado"), pk=pk
    )
    puede_editar = permisos.puede(request.user, EDITAR)
    puede_escribir = puede_editar and servicios.puede_escribir(t, request.user)
    contexto = {
        "t": t,
        "comentarios": consultas.comentarios_para(request.user, t),
        "registros": historial(t)[:HISTORIAL_MAX],
        "puede_editar": puede_editar,
        "puede_escribir": puede_escribir,
        "form_comentario": ComentarioForm() if puede_escribir and t.estado.grupo != GrupoEstado.CERRADO else None,
        "estados": Estado.objects.filter(activo=True),
        "prioridades": Prioridad.choices,
        "asignables": servicios.asignables() if puede_escribir else [],
        "con_adjuntos": _con_adjuntos(),
        "puede_ver_contacto": permisos.visibles(request.user, Contacto).filter(pk=t.contacto_id).exists(),
    }
    return render(request, "djangom/servicio/detalle.html", contexto)


def _pagina_form(t=None) -> dict:
    return {"t": t, "titulo": f"Editar {t}" if t else "Nuevo ticket"}


def _a_formulario(form, error: acciones.ErrorDeAccion) -> None:
    for e in error.errores or [{"campo": "", "mensaje": error.mensaje}]:
        form.add_error(e["campo"] if e["campo"] in form.fields else None, e["mensaje"])


def _guardar(request, form, t=None):
    defecto = _url_detalle(t) if t else reverse("djangom_servicio:lista")
    if form.is_valid():
        nombre = "servicio.editar" if t else "servicio.crear"
        entrada = {"id": t.pk, **form.datos()} if t else form.datos()
        try:
            hecho = acciones.ejecutar(nombre, request.user, entrada)
        except acciones.ErrorDeAccion as error:
            _a_formulario(form, error)
        else:
            pk = t.pk if t else hecho.valor.pk
            return responder(request, _destino(request, pk), "Se guardó el ticket.", datos={"id": pk})
    return responder(
        request, defecto, errores_de(form), ok=False, form=form, plantilla="djangom/servicio/form.html",
        contexto=_pagina_form(t),
    )  # fmt: skip


def _contacto_pedido(request):
    """?contacto= abre el alta desde la ficha, si el usuario lo ve; si no, 404."""
    pk = id_entero(request.GET.get("contacto") or "")
    return permisos.obtener(request.user, Contacto, pk=pk) if pk is not None else None


@requiere(EDITAR)
def nuevo(request):
    contacto = _contacto_pedido(request)
    if request.method == "POST":
        return _guardar(request, TicketForm(request.POST, usuario=request.user, contacto=contacto))
    form = TicketForm(usuario=request.user, contacto=contacto)
    return render(request, "djangom/servicio/form.html", {"form": form, **_pagina_form()})


@requiere(EDITAR)
def editar(request, pk):
    t = permisos.obtener(request.user, Ticket, pk=pk)
    if request.method == "POST":
        return _guardar(request, TicketForm(request.POST, instance=t, usuario=request.user), t)
    form = TicketForm(instance=t, usuario=request.user)
    return render(request, "djangom/servicio/form.html", {"form": form, **_pagina_form(t)})


def _accion(request, pk, nombre: str, datos: dict, mensaje: str):
    t = permisos.obtener(request.user, Ticket, pk=pk)
    try:
        acciones.ejecutar(nombre, request.user, {"id": t.pk, **datos})
    except acciones.NoEncontrado:
        raise Http404("Ticket no encontrado") from None
    except acciones.ErrorDeAccion as error:
        return responder(request, _url_detalle(t), error.mensaje, ok=False)
    return responder(request, _destino(request, t.pk), mensaje, datos={"id": t.pk})


@require_POST
@requiere(EDITAR)
def comentar(request, pk):
    form = ComentarioForm(request.POST)
    if not form.is_valid():
        return responder(request, reverse("djangom_servicio:detalle", args=[pk]), errores_de(form), ok=False, form=form)
    return _accion(request, pk, "servicio.comentar", form.cleaned_data, "Se agregó el comentario.")


@require_POST
@requiere(EDITAR)
def asignar(request, pk):
    return _accion(
        request, pk, "servicio.asignar", {"asignado": id_entero(request.POST.get("asignado") or "")},
        "Se cambió la asignación.",
    )  # fmt: skip


@require_POST
@requiere(EDITAR)
def tomar(request, pk):
    """Quien perdió la carrera vuelve a la lista con el motivo, no a un 404: venía de una pantalla donde el ticket estaba."""
    try:
        acciones.ejecutar("servicio.tomar", request.user, {"id": pk})
    except acciones.ErrorDeAccion as error:
        return responder(request, reverse("djangom_servicio:lista"), error.mensaje, ok=False)
    return responder(request, reverse("djangom_servicio:detalle", args=[pk]), "El ticket ya es tuyo.", datos={"id": pk})


@require_POST
@requiere(EDITAR)
def cambiar_estado(request, pk):
    estado = id_entero(request.POST.get("estado") or "")
    if estado is None:
        return responder(request, reverse("djangom_servicio:detalle", args=[pk]), "Elige un estado.", ok=False)
    nota = (request.POST.get("nota") or "")[:1000]
    return _accion(request, pk, "servicio.cambiar_estado", {"estado": estado, "nota": nota}, "Se cambió el estado.")


@require_POST
@requiere(EDITAR)
def cambiar_prioridad(request, pk):
    prioridad = request.POST.get("prioridad")
    if prioridad not in Prioridad.values:
        return responder(request, reverse("djangom_servicio:detalle", args=[pk]), "Elige una prioridad.", ok=False)
    return _accion(request, pk, "servicio.cambiar_prioridad", {"prioridad": prioridad}, "Se cambió la prioridad.")


@require_POST
@requiere(EDITAR)
def reabrir(request, pk):
    motivo = (request.POST.get("motivo") or "")[:1000]
    return _accion(request, pk, "servicio.reabrir", {"motivo": motivo}, "El ticket está abierto otra vez.")


@requiere(VER)
def ver_indicadores(request):
    periodo = periodo_de(request.GET, timezone.localdate(), defecto="este_mes")
    contexto = {
        "periodo": periodo,
        "barra": barra_periodo(periodo, request.GET),
        "cifras": indicadores.resumen(permisos.visibles(request.user, Ticket), periodo),
        "seccion": "indicadores",
    }
    return render(request, "djangom/servicio/indicadores.html", contexto)


def contexto_del_contacto(request, contacto) -> dict:
    """La sección de la ficha del contacto: sus tickets que el usuario ve, los más nuevos primero."""
    qs = permisos.visibles(request.user, Ticket).filter(contacto=contacto).select_related("estado", "asignado")
    return {"tickets": list(qs[:30]), "puede_editar_servicio": permisos.puede(request.user, EDITAR)}
