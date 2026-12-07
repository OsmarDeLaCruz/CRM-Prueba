"""Pantallas de referencia de comisiones (docs/dominio.md, «Interfaz»): funcionales, con los componentes `dm-`. Un CRM hace
las suyas sobre `acciones` y `consultas`. Todo lo que escribe va por `acciones.ejecutar`.

Permisos del módulo «comisiones»: ver (las suyas, lo ajeno responde 404) y administrar (lo demás).
"""

from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.exportar import Metadatos, respuesta_excel
from djangom.permisos import requiere
from djangom.web.vistas import id_entero, paginar, responder

from . import consultas
from .apps import MODULO
from .formularios import AjusteForm, ReglaForm
from .models import Comision, PeriodoComision, ReglaComision, TipoComision

VER = f"{MODULO}.ver"
ADMINISTRAR = f"{MODULO}.administrar"
PAGAR = "pagos.administrar"
HISTORIAL_MAX = 100


def _consulta_sin_pagina(request) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k != "pagina" and v])


def _a_formulario(form, error: acciones.ErrorDeAccion) -> None:
    for e in error.errores or [{"campo": "", "mensaje": error.mensaje}]:
        form.add_error(e["campo"] if e["campo"] in form.fields else None, e["mensaje"])


def _form_pagina(request, form, titulo: str, volver: str, **extra):
    status = 422 if form.is_bound and form.errors else 200
    return render(request, "djangom/comisiones/form.html", {"form": form, "titulo": titulo, "volver": volver, **extra},
                  status=status)  # fmt: skip


def _guardar(request, form, nombre: str, datos, mensaje: str, destino: str, titulo: str, **extra):
    if form.is_valid():
        try:
            acciones.ejecutar(nombre, request.user, datos())
        except acciones.NoEncontrado:
            raise Http404 from None
        except acciones.ErrorDeAccion as error:
            _a_formulario(form, error)
        else:
            return responder(request, destino, mensaje)
    return _form_pagina(request, form, titulo, destino, **extra)


def _boton(request, nombre: str, datos: dict, destino: str, mensaje: str):
    """Un botón: una regla de negocio vuelve como aviso."""
    try:
        acciones.ejecutar(nombre, request.user, datos)
    except acciones.NoEncontrado:
        raise Http404 from None
    except acciones.ErrorDeAccion as error:
        return responder(request, destino, error.mensaje, ok=False)
    return responder(request, destino, mensaje)


@requiere(VER)
def lista(request):
    qs, filtros, periodo = consultas.filtrar(request.user, request.GET)
    pagina = paginar(request, qs, ajuste("COMISIONES_POR_PAGINA", 50))
    administra = permisos.puede(request.user, ADMINISTRAR)
    agrupar = request.GET.get("agrupar") if request.GET.get("agrupar") in consultas.AGRUPAR else "comisionista"
    return render(request, "djangom/comisiones/lista.html", {
        "comisiones": pagina.object_list, "pagina": pagina, "filtros": filtros, "periodo": periodo,
        "consulta": _consulta_sin_pagina(request), "totales": consultas.totales(qs), "agrupar": agrupar,
        "agrupados": consultas.agrupados(qs, agrupar), "tipos": TipoComision.choices, "administra": administra,
        "personas": consultas.personas() if administra else [], "puede_pagar": permisos.puede(request.user, PAGAR),
    })  # fmt: skip


@requiere(VER)
def exportar(request):
    qs, _, periodo = consultas.filtrar(request.user, request.GET)
    metadatos = Metadatos(por=consultas.nombre_de(request.user), filtros=[("Periodo", periodo.etiqueta)])
    return respuesta_excel(consultas.tabla(qs, periodo), "Comisiones", metadatos=metadatos)


@requiere(VER)
def detalle(request, pk):
    base = Comision.objects.select_related("comisionista", "regla", "revierte", "reverso", "pagada_por", "pago")
    comision = permisos.obtener(request.user, base, pk=pk)
    return render(request, "djangom/comisiones/detalle.html", {
        "c": comision, "registros": historial(comision)[:HISTORIAL_MAX],
        "administra": permisos.puede(request.user, ADMINISTRAR), "puede_pagar": permisos.puede(request.user, PAGAR),
    })  # fmt: skip


@require_POST
@requiere(ADMINISTRAR)
def marcar_pagadas(request):
    ids = [i for i in (id_entero(v) for v in request.POST.getlist("ids")) if i]
    destino = reverse("djangom_comisiones:lista")
    datos = {"ids": ids, "referencia": request.POST.get("referencia", "").strip()}
    return _boton(request, "comisiones.marcar_pagadas", datos, destino, "Se marcaron como pagadas.")


@require_POST
@requiere(ADMINISTRAR)
def revertir_pago(request, pk):
    comision = permisos.obtener(request.user, Comision, pk=pk)
    datos = {"id": pk, "motivo": request.POST.get("motivo", "").strip()}
    return _boton(request, "comisiones.revertir_pago", datos, comision.get_absolute_url(), "Se revirtió el pago.")


@require_POST
@requiere(ADMINISTRAR)
def desmarcar(request, pk):
    comision = permisos.obtener(request.user, Comision, pk=pk)
    datos = {"ids": [pk], "motivo": request.POST.get("motivo", "").strip()}
    return _boton(request, "comisiones.desmarcar_pagadas", datos, comision.get_absolute_url(), "Se quitó la marca de pago.")


@requiere(ADMINISTRAR)
def ajuste_nuevo(request):
    titulo, destino = "Nuevo ajuste", reverse("djangom_comisiones:lista")
    if request.method != "POST":
        return _form_pagina(request, AjusteForm(), titulo, destino)
    form = AjusteForm(request.POST)
    return _guardar(request, form, "comisiones.ajustar", form.datos, "Se registró el ajuste.", destino, titulo)


@require_POST
@requiere(ADMINISTRAR)
def ajuste_revertir(request, pk):
    comision = permisos.obtener(request.user, Comision, pk=pk)
    datos = {"id": pk, "motivo": request.POST.get("motivo", "").strip()}
    return _boton(request, "comisiones.revertir_ajuste", datos, comision.get_absolute_url(), "Se revirtió el ajuste.")


@requiere(VER)
def periodos(request):
    qs = permisos.visibles(request.user, PeriodoComision).select_related("cerrado_por", "organizacion")
    pagina = paginar(request, qs, ajuste("COMISIONES_POR_PAGINA", 50))
    return render(request, "djangom/comisiones/periodos.html", {
        "periodos": pagina.object_list, "pagina": pagina, "consulta": "",
        "administra": permisos.puede(request.user, ADMINISTRAR),
    })  # fmt: skip


def _mes_en_post(request) -> str:
    return request.POST.get("mes", "").strip()


@require_POST
@requiere(ADMINISTRAR)
def calcular(request):
    destino = reverse("djangom_comisiones:periodos")
    try:
        hecho = acciones.ejecutar("comisiones.calcular", request.user, {"mes": _mes_en_post(request)})
    except acciones.ErrorDeAccion as error:
        return responder(request, destino, error.mensaje, ok=False)
    v = hecho.valor
    mensaje = f"{v['creadas']} nuevas, {v['reversas']} reversas, {v['sin_cambios']} sin cambios, {v['sin_regla']} sin regla."
    if v["en_mes_posterior"]:
        mensaje += f" {v['en_mes_posterior']} ya están en un mes posterior: recalcula ese mes si sigue abierto."
    for omitidas in v.get("sin_organizacion", []):
        mensaje += (
            f" {omitidas['etiqueta']}: {omitidas['cuantos']} sin organización, ${omitidas['monto']:,.2f} sin impuestos, "
            "no comisionan hasta asignarles una y recalcular."
        )
    return responder(request, destino, mensaje)


@require_POST
@requiere(ADMINISTRAR)
def cerrar(request):
    datos = {"mes": _mes_en_post(request)}
    destino = reverse("djangom_comisiones:periodos")
    return _boton(request, "comisiones.cerrar_periodo", datos, destino, "Se cerró el periodo.")


@require_POST
@requiere(ADMINISTRAR)
def reabrir(request):
    datos = {"mes": _mes_en_post(request), "motivo": request.POST.get("motivo", "").strip()}
    destino = reverse("djangom_comisiones:periodos")
    return _boton(request, "comisiones.reabrir_periodo", datos, destino, "Se reabrió el periodo.")


@requiere(ADMINISTRAR)
def reglas(request):
    qs = permisos.visibles(request.user, ReglaComision).select_related("comisionista")
    pagina = paginar(request, qs, ajuste("COMISIONES_POR_PAGINA", 50))
    return render(request, "djangom/comisiones/reglas.html", {"reglas": pagina.object_list, "pagina": pagina, "consulta": ""})


@requiere(ADMINISTRAR)
def regla_nueva(request):
    titulo, destino = "Nueva regla", reverse("djangom_comisiones:reglas")
    if request.method != "POST":
        return _form_pagina(request, ReglaForm(), titulo, destino)
    form = ReglaForm(request.POST)
    return _guardar(request, form, "comisiones.regla_crear", form.datos, "Se creó la regla.", destino, titulo)


@requiere(ADMINISTRAR)
def regla_editar(request, pk):
    regla = permisos.obtener(request.user, ReglaComision, pk=pk)
    titulo, destino = regla.nombre, reverse("djangom_comisiones:reglas")
    extra = {"regla": regla, "registros": historial(regla)[:HISTORIAL_MAX]}
    if request.method != "POST":
        inicial = {
            "nombre": regla.nombre, "comisionista": regla.comisionista_id, "fuente": regla.fuente,
            "categoria": regla.categoria, "modo": regla.modo, "porcentaje": regla.porcentaje, "monto": regla.monto,
            "vigente_desde": regla.vigente_desde, "vigente_hasta": regla.vigente_hasta, "nota": regla.nota,
        }  # fmt: skip
        return _form_pagina(request, ReglaForm(initial=inicial), titulo, destino, **extra)
    form = ReglaForm(request.POST)
    return _guardar(request, form, "comisiones.regla_editar", lambda: {"id": pk, **form.datos()}, "Se guardó la regla.",
                    destino, titulo, **extra)  # fmt: skip


@require_POST
@requiere(ADMINISTRAR)
def regla_eliminar(request, pk):
    destino = reverse("djangom_comisiones:reglas")
    return _boton(request, "comisiones.regla_eliminar", {"id": pk}, destino, "Se borró la regla.")
