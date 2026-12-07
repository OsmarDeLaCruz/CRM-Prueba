"""Vistas del embudo: lista (página, htmx y JSON), exportar, detalle, alta y edición (también en el <dialog> del
detalle del contacto), mover, ganar, perder, reabrir, «Crear cotización» y «Quitar documento». El tablero está en `tablero` y los
indicadores en `vistas_indicadores`.

Permisos del módulo «embudo»: ver (lista, detalle, exportar), editar (alta, edición, mover, ganar, perder, reabrir,
crear y quitar documento; crearlo pide además DJANGOM["EMBUDO_PERMISO_DOCUMENTO"]) y administrar (importar). Cada oportunidad sale de `permisos.obtener`: una ajena responde 404.
"""

from urllib.parse import urlencode

from django.apps import apps
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.contactos.forms import nombre_de_usuario
from djangom.contactos.models import Contacto
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.permisos import requiere
from djangom.web.vistas import errores_de, es_htmx, id_entero, paginar, quiere_json, responder

from . import consultas, servicios
from .formularios import MoverForm, OportunidadForm, PerderForm
from .models import Etapa, Oportunidad, origenes
from .tablero import con_siguiente_actividad, responsables_visibles

HISTORIAL_MAX = 100


def _visibles(request):
    return permisos.visibles(request.user, Oportunidad)


def _url_detalle(o) -> str:
    return reverse("djangom_embudo:detalle", args=[o.pk])


def _destino(request, o) -> str:
    """El detalle si el usuario la sigue viendo (con «solo mis oportunidades» pudo pasarla a otro); si no, la lista."""
    if _visibles(request).filter(pk=o.pk).exists():
        return _url_detalle(o)
    return reverse("djangom_embudo:lista")


def filtrar(request):
    return consultas.filtrar(request.user, request.GET)


def _consulta_sin_pagina(request) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k != "pagina" and v])


def _sin_periodo(request) -> str:
    """La consulta de la lista sin los parámetros del periodo de cierre (el enlace «Cualquier fecha»)."""
    pares = [
        (k, v) for k, v in request.GET.items() if not k.startswith(f"{consultas.PREFIJO_CIERRE}_") and k != "pagina"
    ]
    return urlencode(pares)


def _fila_json(o) -> dict:
    return {
        "id": o.pk, "titulo": o.titulo, "contacto": o.contacto.nombre, "etapa": o.etapa.nombre,
        "tipo": o.etapa.tipo, "monto": str(o.monto), "moneda": o.moneda, "probabilidad": o.probabilidad_efectiva,
        "ponderado": str(o.monto_ponderado),
        "cierre_estimado": o.cierre_estimado.isoformat() if o.cierre_estimado else None,
        "fecha_cierre": o.fecha_cierre.isoformat() if o.fecha_cierre else None, "url": _url_detalle(o),
    }  # fmt: skip


@requiere("embudo.ver")
def lista(request):
    qs, filtros, periodo = filtrar(request)
    pagina = paginar(request, con_siguiente_actividad(qs), ajuste("EMBUDO_POR_PAGINA", 50))
    if quiere_json(request):
        return JsonResponse({
            "ok": True, "total": pagina.paginator.count, "pagina": pagina.number,
            "paginas": pagina.paginator.num_pages, "resultados": [_fila_json(o) for o in pagina],
        })  # fmt: skip
    contexto = {
        "pagina": pagina,
        "oportunidades": pagina.object_list,
        "filtros": filtros,
        "periodo": periodo,
        "consulta": _consulta_sin_pagina(request),
        "sin_periodo": _sin_periodo(request),
        "hay_filtros": any(filtros[k] for k in ("q", "etapa", "responsable", "origen"))
        or filtros["estado"] != "abiertas"
        or periodo is not None,
        "estados": consultas.ESTADOS,
        "etapas": Etapa.objects.filter(activa=True),
        "origenes": origenes(),
        "responsables": responsables_visibles(request),
        "puede_editar": permisos.puede(request.user, "embudo.editar"),
        "puede_administrar": permisos.puede(request.user, "embudo.administrar"),
        "hoy": timezone.localdate(),
        "seccion": "lista",
    }
    if es_htmx(request):
        return render(request, "djangom/embudo/_resultados.html", contexto)
    return render(request, "djangom/embudo/lista.html", contexto)


@requiere("embudo.ver")
def exportar(request):
    qs, filtros, periodo = filtrar(request)
    columnas = [
        Columna("titulo", "Oportunidad", ancho=34),
        Columna("contacto", "Contacto", ancho=30),
        Columna("etapa", "Etapa"),
        Columna("monto", "Monto", "dinero"),
        Columna("moneda", "Moneda"),
        Columna("probabilidad", "Probabilidad", "porcentaje"),
        Columna("ponderado", "Ponderado", "dinero"),
        Columna("cierre_estimado", "Cierre estimado", "fecha"),
        Columna("fecha_cierre", "Cerrada el", "fecha"),
        Columna("motivo", "Motivo de pérdida", ancho=24),
        Columna("origen", "Origen"),
        Columna("responsable", "Responsable"),
        Columna("creado", "Alta", "fecha"),
    ]
    filas = [
        {
            "titulo": o.titulo, "contacto": o.contacto.nombre, "etapa": o.etapa.nombre, "monto": o.monto,
            "moneda": o.moneda, "probabilidad": o.probabilidad_efectiva / 100, "ponderado": o.monto_ponderado,
            "cierre_estimado": o.cierre_estimado, "fecha_cierre": o.fecha_cierre,
            "motivo": o.motivo_perdida.nombre if o.motivo_perdida else "", "origen": o.get_origen_display(),
            "responsable": nombre_de_usuario(o.responsable) if o.responsable else "",
            "creado": timezone.localdate(o.creado),
        }
        for o in qs
    ]  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Estado", consultas.ESTADOS[filtros["estado"]])]
    if periodo is not None:
        elegidos.append(("Cierre", periodo.etiqueta))
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Oportunidades", columnas, filas), "Oportunidades", metadatos=metadatos)


def _con_adjuntos() -> bool:
    if not apps.is_installed("djangom.adjuntos"):
        return False
    return "djangom_embudo.oportunidad" in {m.lower() for m in ajuste("ADJUNTOS_MODELOS", ())}


@requiere("embudo.ver")
def detalle(request, pk):
    o = permisos.obtener(
        request.user, Oportunidad.objects.select_related("contacto", "persona", "etapa", "responsable"), pk=pk
    )
    puede_editar = permisos.puede(request.user, "embudo.editar")
    contexto = {
        "o": o,
        "linea": consultas.linea_de_etapas(o),
        "registros": historial(o)[:HISTORIAL_MAX],
        "con_adjuntos": _con_adjuntos(),
        "con_actividades": apps.is_installed("djangom.actividades"),
        "puede_editar": puede_editar,
        "puede_ver_contacto": permisos.visibles(request.user, Contacto).filter(pk=o.contacto_id).exists(),
        "form_perder": PerderForm(),
        "form_mover": MoverForm(abiertas_solo=not o.etapa.abierta, initial={"etapa": o.etapa_id}),
        "ultima_abierta": None if o.etapa.abierta else servicios.ultima_abierta(o),
        "crear_documento": puede_editar
        and servicios.creador_de_documento() is not None
        and not o.documento_id
        and _puede_crear_documento(request.user),
        "texto_documento": ajuste("EMBUDO_TEXTO_DOCUMENTO", "Crear cotización"),
        "hoy": timezone.localdate(),
    }
    return render(request, "djangom/embudo/detalle.html", contexto)


def _puede_crear_documento(usuario) -> bool:
    permiso = servicios.permiso_de_documento()
    return not permiso or permisos.puede(usuario, permiso)


def _pagina_form(o=None, contacto=None) -> dict:
    titulo = f"Editar {o}" if o else (f"Nueva oportunidad · {contacto}" if contacto else "Nueva oportunidad")
    return {"o": o, "titulo": titulo, "contacto_fijo": contacto}


def _ids(datos: dict) -> dict:
    """Los datos del formulario como los pide la acción: las relaciones por id."""
    return {k: getattr(v, "pk", v) for k, v in datos.items()}


def _a_formulario(form, error: acciones.ErrorDeAccion) -> None:
    """Los errores de la acción en el formulario, cada uno en su campo si el formulario lo tiene."""
    for e in error.errores or [{"campo": "", "mensaje": error.mensaje}]:
        form.add_error(e["campo"] if e["campo"] in form.fields else None, e["mensaje"])


def _guardar(request, form, o=None, contacto=None):
    """Valida y guarda por la acción; con error, la página del formulario (422) o el JSON de `responder`."""
    defecto = _url_detalle(o) if o else reverse("djangom_embudo:lista")
    if form.is_valid():
        try:
            if o is None:
                guardada = acciones.ejecutar("embudo.crear", request.user, _ids(form.datos())).valor
                mensaje = f"Se dio de alta «{guardada}»."
            else:
                guardada = acciones.ejecutar("embudo.editar", request.user, {"id": o.pk, **_ids(form.datos())}).valor
                mensaje = "Se guardaron los cambios."
        except acciones.ErrorDeAccion as error:
            _a_formulario(form, error)
        else:
            return responder(
                request, _destino(request, guardada), mensaje, datos={"id": guardada.pk, "url": _url_detalle(guardada)}
            )
    return responder(
        request, defecto, errores_de(form), ok=False, form=form, plantilla="djangom/embudo/form.html",
        contexto=_pagina_form(o, contacto),
    )  # fmt: skip


def _contacto_pedido(request):
    """El contacto de ?contacto= (alta desde su detalle), si el usuario lo ve; si no, 404."""
    pk = id_entero(request.GET.get("contacto") or request.POST.get("contacto_fijo") or "")
    if pk is None:
        return None
    return permisos.obtener(request.user, Contacto, pk=pk)


@requiere("embudo.editar")
def nueva(request):
    contacto = _contacto_pedido(request)
    if request.method == "POST":
        prefijo = "opo" if request.POST.get("dialogo") else None
        form = OportunidadForm(request.POST, usuario=request.user, contacto=contacto, prefix=prefijo)
        return _guardar(request, form, contacto=contacto)
    inicial = {"responsable": request.user.pk, "titulo": (request.GET.get("titulo") or "")[:200]}
    form = OportunidadForm(initial=inicial, usuario=request.user, contacto=contacto)
    return render(request, "djangom/embudo/form.html", {"form": form, **_pagina_form(contacto=contacto)})


@requiere("embudo.editar")
def editar(request, pk):
    o = permisos.obtener(request.user, Oportunidad.objects.select_related("etapa"), pk=pk)
    if request.method == "POST":
        return _guardar(request, OportunidadForm(request.POST, instance=o, usuario=request.user), o)
    form = OportunidadForm(instance=o, usuario=request.user)
    return render(request, "djangom/embudo/form.html", {"form": form, **_pagina_form(o)})


def _accion(request, pk, nombre: str, datos, mensaje: str, form=None):
    """Una acción de etapa desde el detalle: `datos` (dict, o función de la oportunidad que se evalúa con el formulario
    ya válido) va a la acción `nombre`; una regla de negocio vuelve como aviso."""
    o = permisos.obtener(request.user, Oportunidad.objects.select_related("etapa"), pk=pk)
    defecto = _url_detalle(o)
    if form is not None and not form.is_valid():
        return responder(request, defecto, errores_de(form), ok=False, form=form)
    entrada = {"id": o.pk, **(datos(o) if callable(datos) else datos)}
    try:
        o = acciones.ejecutar(nombre, request.user, entrada).valor
    except acciones.NoEncontrado:
        raise Http404("Oportunidad no encontrada") from None
    except acciones.ErrorDeAccion as error:
        return responder(request, defecto, error.mensaje, ok=False)
    return responder(request, _destino(request, o), mensaje.format(o=o), datos={"id": o.pk, "etapa": o.etapa_id})


@require_POST
@requiere("embudo.editar")
def ganar(request, pk):
    nota = (request.POST.get("nota") or "")[:1000]
    return _accion(request, pk, "embudo.ganar", {"nota": nota}, "«{o}» se ganó.")


@require_POST
@requiere("embudo.editar")
def perder(request, pk):
    form = PerderForm(request.POST)

    def datos(o):
        return {"motivo": form.cleaned_data["motivo"].pk, "nota": form.cleaned_data["nota"]}

    return _accion(request, pk, "embudo.perder", datos, "«{o}» quedó como perdida.", form)


@require_POST
@requiere("embudo.editar")
def reabrir(request, pk):
    etapa_pk = id_entero(request.POST.get("etapa") or "")
    etapa = get_object_or_404(Etapa, pk=etapa_pk, activa=True) if etapa_pk else None
    return _accion(
        request, pk, "embudo.reabrir", {"etapa": etapa.pk if etapa else None}, "«{o}» está abierta otra vez."
    )


@require_POST
@requiere("embudo.editar")
def mover(request, pk):
    form = MoverForm(request.POST)

    def datos(o):
        return {"etapa": form.cleaned_data["etapa"].pk}

    return _accion(request, pk, "embudo.mover", datos, "«{o}» pasó a «{o.etapa}».", form)


@require_POST
@requiere("embudo.editar")
def crear_documento(request, pk):
    """«Crear cotización»: la función de DJANGOM["EMBUDO_CREAR_DOCUMENTO"]; lleva al documento si tiene URL."""
    o = permisos.obtener(request.user, Oportunidad, pk=pk)
    if servicios.creador_de_documento() is None:
        return responder(request, _url_detalle(o), "No hay un documento configurado para crear.", ok=False)
    try:
        documento = acciones.ejecutar("embudo.crear_documento", request.user, {"id": o.pk}).valor
    except acciones.ErrorDeAccion as error:
        return responder(request, _url_detalle(o), error.mensaje, ok=False)
    url = documento.get_absolute_url() if hasattr(documento, "get_absolute_url") else _url_detalle(o)
    return responder(request, url, f"Se creó «{documento}».", datos={"url": url})


@require_POST
@requiere("embudo.editar")
def quitar_documento(request, pk):
    """«Quitar documento»: deja la oportunidad sin documento para crear otro (la cotización se canceló o era de otro
    cliente). El documento no se borra; solo el enlace, auditado."""
    return _accion(
        request, pk, "embudo.enlazar_documento", {"documento": None}, "Se quitó el documento; puedes crear otro."
    )


def contexto_del_contacto(request, contacto) -> dict:
    """La sección «Oportunidades» del detalle de un contacto (djangom.contactos.secciones)."""
    qs = (
        _visibles(request)
        .filter(contacto=contacto)
        .select_related("etapa", "responsable")
        .order_by("fecha_cierre", "cierre_estimado", "-creado")
    )
    puede_editar = permisos.puede(request.user, "embudo.editar")
    form = None
    if puede_editar and contacto.activo:
        form = OportunidadForm(
            usuario=request.user, contacto=contacto, prefix="opo", initial={"responsable": request.user.pk}
        )
    return {"oportunidades": list(qs[:30]), "form_oportunidad": form, "puede_editar_embudo": puede_editar}
