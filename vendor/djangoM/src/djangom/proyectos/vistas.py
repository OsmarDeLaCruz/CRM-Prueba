"""Pantallas de referencia de proyectos (docs/dominio.md, «Interfaz»): funcionales, con los componentes `dm-`. Un CRM hace
las suyas sobre `acciones` y `consultas`. Todo lo que escribe va por `acciones.ejecutar`.

Permisos del módulo «proyectos»: ver (listados, detalle, exportar), editar (horas, alta, los proyectos a su cargo) y
administrar (paquetes, cualquier proyecto). Lo ajeno responde 404.
"""

from urllib.parse import urlencode

from django.apps import apps
from django.contrib.auth import get_user_model
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.exportar import Metadatos, respuesta_excel
from djangom.permisos import requiere
from djangom.web.vistas import errores_de, id_entero, paginar, responder

from . import consultas
from .acciones import permiso_de_proyecto
from .formularios import CorregirForm, HorasForm, MotivoForm, PaqueteForm, ProyectoForm
from .models import PaqueteHoras, Proyecto, RegistroHoras, estados

HISTORIAL_MAX = 100
HORAS_EN_DETALLE = 30


def _a_formulario(form, error: acciones.ErrorDeAccion) -> None:
    for e in error.errores or [{"campo": "", "mensaje": error.mensaje}]:
        form.add_error(e["campo"] if e["campo"] in form.fields else None, e["mensaje"])


def _consulta_sin_pagina(request) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k != "pagina" and v])


def _form_pagina(request, form, titulo: str, volver: str, **extra):
    status = 422 if form.is_bound and form.errors else 200
    contexto = {"form": form, "titulo": titulo, "volver": volver, **extra}
    return render(request, "djangom/proyectos/form.html", contexto, status=status)


def _guardar(request, form, nombre: str, datos, mensaje: str, destino, titulo: str, volver: str, **extra):
    """Valida `form` y corre la acción con `datos()`: al salir, a `destino(valor)`; si no, la página con sus errores."""
    if form.is_valid():
        try:
            valor = acciones.ejecutar(nombre, request.user, datos()).valor
        except acciones.NoEncontrado:
            raise Http404 from None
        except acciones.SinPermiso as error:
            return responder(request, volver, error.mensaje, ok=False)
        except acciones.ErrorDeAccion as error:
            _a_formulario(form, error)
        else:
            return responder(request, destino(valor), mensaje)
    return _form_pagina(request, form, titulo, volver, **extra)


def _boton(request, nombre: str, datos: dict, destino: str, mensaje: str):
    """Un botón del detalle: una regla de negocio vuelve como aviso."""
    try:
        acciones.ejecutar(nombre, request.user, datos)
    except acciones.NoEncontrado:
        raise Http404 from None
    except acciones.ErrorDeAccion as error:
        return responder(request, destino, error.mensaje, ok=False)
    return responder(request, destino, mensaje)


def _destino_de_proyecto(request, proyecto) -> str:
    """El detalle si lo sigue viendo (pudo pasárselo a otro); si no, el listado."""
    if permisos.visibles(request.user, Proyecto).filter(pk=proyecto.pk).exists():
        return proyecto.get_absolute_url()
    return reverse("djangom_proyectos:lista")


@requiere("proyectos.ver")
def lista(request):
    qs, filtros = consultas.filtrar_proyectos(request.user, request.GET)
    pagina = paginar(request, qs, ajuste("PROYECTOS_POR_PAGINA", 50))
    cuentas = consultas.saldos_de(pagina.object_list)
    return render(request, "djangom/proyectos/lista.html", {
        "filas": [{"p": p, "saldo": cuentas[p.pk]} for p in pagina.object_list],
        "pagina": pagina, "filtros": filtros, "estados": estados(), "consulta": _consulta_sin_pagina(request),
        "puede_editar": permisos.puede(request.user, "proyectos.editar"),
    })  # fmt: skip


@requiere("proyectos.ver")
def detalle(request, pk):
    proyecto = permisos.obtener(request.user, Proyecto.objects.select_related("contacto", "responsable"), pk=pk)
    saldo = consultas.saldo_de(proyecto)
    paquetes = {p.pk: p for p in proyecto.paquetes.all()}
    horas_vistas = permisos.visibles(request.user, proyecto.horas.select_related("usuario")).filter(anulado=False)
    return render(request, "djangom/proyectos/detalle.html", {
        "p": proyecto, "saldo": saldo, "estados": estados(),
        "paquetes": [{"modelo": paquetes[s.id], "saldo": s} for s in saldo.paquetes],
        "cancelados": [p for p in paquetes.values() if not p.activo],
        "horas": horas_vistas[:HORAS_EN_DETALLE],
        "registros": historial(proyecto)[:HISTORIAL_MAX],
        "puede_registrar": permisos.puede(request.user, "proyectos.editar") and not proyecto.cerrado,
        "puede_cambiar": permisos.puede(request.user, permiso_de_proyecto(request.user, proyecto, None)),
        "puede_paquetes": permisos.puede(request.user, "proyectos.administrar"),
        "con_actividades": apps.is_installed("djangom.actividades"),
    })  # fmt: skip


@requiere("proyectos.editar")
def nuevo(request):
    pk = id_entero(request.GET.get("contacto") or "")
    contacto = permisos.obtener(request.user, Contacto, pk=pk) if pk else None
    titulo, volver = "Nuevo proyecto", reverse("djangom_proyectos:lista")
    if request.method != "POST":
        form = ProyectoForm(usuario=request.user, contacto=contacto, initial={"responsable": request.user.pk})
        return _form_pagina(request, form, titulo, volver)
    form = ProyectoForm(request.POST, usuario=request.user, contacto=contacto)
    return _guardar(
        request, form, "proyectos.crear", lambda: form.datos(), "Se dio de alta el proyecto.",
        lambda p: _destino_de_proyecto(request, p), titulo, volver,
    )  # fmt: skip


@requiere("proyectos.editar")
def editar(request, pk):
    proyecto = permisos.obtener(request.user, Proyecto, pk=pk)
    titulo, volver = f"Editar {proyecto}", proyecto.get_absolute_url()
    if request.method != "POST":
        inicial = {"miembros": list(proyecto.miembros.all())}
        return _form_pagina(request, ProyectoForm(instance=proyecto, usuario=request.user, initial=inicial), titulo, volver)
    form = ProyectoForm(request.POST, instance=proyecto, usuario=request.user)
    return _guardar(
        request, form, "proyectos.editar", lambda: {"id": pk, **form.datos()}, "Se guardaron los cambios.",
        lambda p: _destino_de_proyecto(request, p), titulo, volver,
    )  # fmt: skip


@requiere("proyectos.editar")
@require_POST
def cambiar_estado(request, pk):
    proyecto = permisos.obtener(request.user, Proyecto, pk=pk)
    datos = {"id": pk, "estado": request.POST.get("estado", "")}
    return _boton(request, "proyectos.cambiar_estado", datos, proyecto.get_absolute_url(), "Se cambió el estado.")


@requiere("proyectos.administrar")
def paquete_nuevo(request, pk):
    proyecto = permisos.obtener(request.user, Proyecto, pk=pk)
    titulo, volver = f"Paquete de horas de {proyecto}", proyecto.get_absolute_url()
    if request.method != "POST":
        return _form_pagina(request, PaqueteForm(), titulo, volver)
    form = PaqueteForm(request.POST)
    return _guardar(
        request, form, "proyectos.paquete_crear", lambda: {"proyecto": pk, **form.cleaned_data},
        "Se agregó el paquete.", lambda _: volver, titulo, volver,
    )  # fmt: skip


@requiere("proyectos.administrar")
def paquete_editar(request, pk):
    paquete = permisos.obtener(request.user, PaqueteHoras.objects.select_related("proyecto"), pk=pk)
    volver = paquete.proyecto.get_absolute_url()
    if request.method != "POST":
        return _form_pagina(request, PaqueteForm(instance=paquete), "Editar paquete", volver)
    form = PaqueteForm(request.POST, instance=paquete)
    return _guardar(
        request, form, "proyectos.paquete_editar", lambda: {"id": pk, **form.cleaned_data},
        "Se guardó el paquete.", lambda _: volver, "Editar paquete", volver,
    )  # fmt: skip


@requiere("proyectos.administrar")
@require_POST
def paquete_cancelar(request, pk):
    paquete = permisos.obtener(request.user, PaqueteHoras.objects.select_related("proyecto"), pk=pk)
    volver = paquete.proyecto.get_absolute_url()
    form = MotivoForm(request.POST)
    if not form.is_valid():
        return responder(request, volver, errores_de(form), ok=False, form=form)
    datos = {"id": pk, **form.cleaned_data}
    return _boton(request, "proyectos.paquete_cancelar", datos, volver, "Se canceló el paquete.")


def _personas_del_filtro(usuario) -> list[dict]:
    """Solo quienes tienen horas que este usuario ve: un rol limitado no recibe la lista del equipo."""
    ids = permisos.visibles(usuario, RegistroHoras).order_by().values("usuario")
    Usuario = get_user_model()
    filas = Usuario._default_manager.filter(pk__in=ids).order_by(Usuario.USERNAME_FIELD)
    return [{"id": u.pk, "nombre": consultas.nombre_de(u)} for u in filas]


@requiere("proyectos.ver")
def horas(request):
    qs, filtros, periodo = consultas.filtrar_horas(request.user, request.GET)
    pagina = paginar(request, qs, ajuste("PROYECTOS_POR_PAGINA", 50))
    agrupar = request.GET.get("agrupar") if request.GET.get("agrupar") in consultas.AGRUPAR else "proyecto"
    return render(request, "djangom/proyectos/horas.html", {
        "registros": pagina.object_list, "pagina": pagina, "filtros": filtros, "periodo": periodo,
        "consulta": _consulta_sin_pagina(request), "agrupar": agrupar, "agrupados": consultas.horas_por(qs, agrupar),
        "proyectos": permisos.visibles(request.user, Proyecto), "personas": _personas_del_filtro(request.user),
        "puede_editar": permisos.puede(request.user, "proyectos.editar"),
    })  # fmt: skip


@requiere("proyectos.ver")
def horas_exportar(request):
    qs, filtros, periodo = consultas.filtrar_horas(request.user, request.GET)
    elegidos = [("Periodo", periodo.etiqueta), ("Facturable", filtros["facturable"])]
    metadatos = Metadatos(por=consultas.nombre_de(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(consultas.tabla_horas(qs, periodo), "Horas", metadatos=metadatos)


def _puede_cargar_a_otros(usuario) -> bool:
    if permisos.puede(usuario, "proyectos.administrar"):
        return True
    return permisos.visibles(usuario, Proyecto).filter(responsable=usuario).exists()


@requiere("proyectos.editar")
def horas_nuevas(request):
    titulo, volver = "Registrar horas", reverse("djangom_proyectos:horas")
    otros = _puede_cargar_a_otros(request.user)
    if request.method != "POST":
        inicial = {"fecha": timezone.localdate(), "proyecto": id_entero(request.GET.get("proyecto") or "")}
        return _form_pagina(request, HorasForm(usuario=request.user, puede_cargar_a_otros=otros, initial=inicial),
                            titulo, volver)  # fmt: skip
    form = HorasForm(request.POST, usuario=request.user, puede_cargar_a_otros=otros)
    return _guardar(
        request, form, "proyectos.horas_registrar", lambda: form.datos(), "Se registraron las horas.",
        lambda r: r.proyecto.get_absolute_url(), titulo, volver,
    )  # fmt: skip


@requiere("proyectos.editar")
def horas_corregir(request, pk):
    registro = permisos.obtener(request.user, RegistroHoras.objects.select_related("proyecto", "usuario"), pk=pk)
    titulo, volver = f"Corregir {registro}", reverse("djangom_proyectos:horas")
    extra = {"registros": historial(registro)[:HISTORIAL_MAX], "anular": registro}
    if request.method != "POST":
        inicial = {c: getattr(registro, c) for c in ("fecha", "horas", "facturable", "descripcion")}
        form = CorregirForm(usuario=request.user, initial={**inicial, "proyecto": registro.proyecto_id})
        return _form_pagina(request, form, titulo, volver, **extra)
    form = CorregirForm(request.POST, usuario=request.user)
    return _guardar(
        request, form, "proyectos.horas_corregir", lambda: {"id": pk, **form.datos()}, "Se corrigieron las horas.",
        lambda r: r.proyecto.get_absolute_url(), titulo, volver, **extra,
    )  # fmt: skip


@requiere("proyectos.editar")
@require_POST
def horas_anular(request, pk):
    registro = permisos.obtener(request.user, RegistroHoras, pk=pk)
    volver = reverse("djangom_proyectos:horas")
    form = MotivoForm(request.POST)
    if not form.is_valid():
        return responder(request, volver, errores_de(form), ok=False, form=form)
    datos = {"id": registro.pk, **form.cleaned_data}
    return _boton(request, "proyectos.horas_anular", datos, volver, "Se anularon las horas.")


def contexto_del_contacto(request, contacto) -> dict:
    """La sección «Proyectos» del detalle de un contacto (djangom.contactos.secciones): solo los que el usuario ve."""
    proyectos = list(permisos.visibles(request.user, contacto.proyectos.all())[:30])
    cuentas = consultas.saldos_de(proyectos)
    return {
        "filas": [{"p": p, "saldo": cuentas[p.pk]} for p in proyectos],
        "puede_editar_proyectos": permisos.puede(request.user, "proyectos.editar") and contacto.activo,
    }
