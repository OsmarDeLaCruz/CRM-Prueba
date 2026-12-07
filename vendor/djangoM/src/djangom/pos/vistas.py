"""Pantallas de referencia de turnos, cajas y consulta de ventas. Toda escritura va por `acciones.ejecutar`.

La pantalla de cobro vive en `vistas_cobro`. Son para probar y mostrar el comportamiento: cada CRM hace la suya sobre
`consultas`, `servicios` y las acciones.
"""

from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.exportar import DependenciaFaltante, Metadatos, disposicion, respuesta_excel
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.sat import FormaPago
from djangom.ventas import notas
from djangom.web.vistas import id_entero, paginar

from . import consultas, tickets
from .apps import MODULO
from .corte import formas
from .forms import CajaForm
from .models import Caja, EstadoMostrador, EstadoTurno, MovimientoCaja, Turno, VentaMostrador

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"


def ejecutar(request, nombre: str, datos: dict):
    """La acción como la ve la pantalla: un rechazo vuelve como ValidationError por campo."""
    try:
        return acciones.ejecutar(nombre, request.user, datos).valor
    except acciones.ErrorDeAccion as error:
        por_campo: dict[str, list[str]] = {}
        for e in error.errores if isinstance(error, acciones.ReglaDeNegocio) else []:
            por_campo.setdefault(e["campo"] or "__all__", []).append(e["mensaje"])
        raise ValidationError(por_campo or {"__all__": [error.mensaje]}) from error


def textos_de(error: ValidationError) -> list[str]:
    return [texto for textos in error.message_dict.values() for texto in textos]


def _avisar(request, nombre: str, datos: dict, exito: str) -> bool:
    """Corre la acción y deja el aviso para la página siguiente. True si se hizo."""
    try:
        ejecutar(request, nombre, datos)
    except ValidationError as error:
        for texto in textos_de(error):
            messages.error(request, texto)
        return False
    messages.success(request, exito)
    return True


def _caja_elegida(request):
    pk = id_entero(request.GET.get("caja") or "")
    return consultas.cajas_de(request.user).filter(pk=pk).first() if pk else None


@require_safe
@requiere(VER)
def turnos(request):
    periodo, aviso = periodo_y_aviso(request.GET, timezone.localdate())
    caja = _caja_elegida(request)
    estado = request.GET.get("estado") if request.GET.get("estado") in EstadoTurno.values else ""
    qs = consultas.turnos_de(request.user, caja=caja, estado=estado, periodo=periodo)
    cajas = list(consultas.cajas_de(request.user))
    abiertos = {t.caja_id: t for t in Turno.objects.filter(caja__in=cajas, estado=EstadoTurno.ABIERTO)}
    return render(request, "djangom/pos/turnos.html", {
        "pagina": paginar(request, qs, ajuste("POS_POR_PAGINA", 50)),
        "periodo": periodo,
        "aviso_periodo": aviso,
        "cajas": cajas,
        "caja_elegida": caja,
        "estado": estado,
        "estados": EstadoTurno.choices,
        "abiertos": [{"caja": c, "turno": abiertos.get(c.pk)} for c in cajas if c.activa],
        "puede_editar": permisos.puede(request.user, EDITAR),
        "puede_administrar": permisos.puede(request.user, ADMINISTRAR),
    })  # fmt: skip


@require_POST
@requiere(EDITAR)
def abrir(request):
    datos = {"caja": id_entero(request.POST.get("caja") or "") or 0, "fondo": request.POST.get("fondo") or "0"}
    if not _avisar(request, "pos.abrir_turno", datos, "Turno abierto."):
        return redirect("djangom_pos:turnos")
    abierto = consultas.turno_abierto_de(permisos.obtener(request.user, Caja, pk=datos["caja"]))
    return redirect("djangom_pos:cobrar", pk=abierto.pk)


@require_safe
@requiere(VER)
def turno(request, pk):
    objeto = permisos.obtener(request.user, Turno.objects.select_related("caja", "abrio", "cerro"), pk=pk)
    corte = consultas.corte_de(objeto)
    claves = list(dict.fromkeys([*formas(), *(linea.forma for linea in corte.lineas)]))
    ventas = consultas.ventas_de(request.user, turno=objeto).order_by("pk")
    formas_por_venta = consultas.formas_de(ventas)
    return render(request, "djangom/pos/turno.html", {
        "turno": objeto,
        "corte": corte,
        "lineas": [{"linea": linea, "nombre": consultas.nombre_forma(linea.forma)} for linea in corte.lineas],
        "por_contar": [{"forma": f, "nombre": consultas.nombre_forma(f)} for f in claves],
        "movimientos": objeto.movimientos.select_related("usuario", "revierte"),
        "ajustes": consultas.ajustes_fuera_de_turno(objeto),
        "filas_venta": [{"m": m, "formas": _formas_texto(formas_por_venta[m.pk])} for m in ventas],
        "totales": consultas.totales_de(ventas),
        "clave": uuid4(),
        "registros": historial(objeto),
        "puede_editar": permisos.puede(request.user, EDITAR),
    })  # fmt: skip


def _formas_texto(formas_venta: dict) -> str:
    return ", ".join(f"{consultas.nombre_forma(f)}: ${m:,.2f}" for f, m in formas_venta.items() if m)


@require_POST
@requiere(EDITAR)
def movimiento(request, pk):
    _avisar(request, "pos.registrar_movimiento", {
        "turno": pk, "tipo": request.POST.get("tipo") or "", "monto": request.POST.get("monto") or "0",
        "motivo": request.POST.get("motivo") or "", "clave": request.POST.get("clave") or None,
    }, "Movimiento registrado.")  # fmt: skip
    return redirect("djangom_pos:turno", pk=pk)


@require_POST
@requiere(EDITAR)
def revertir_movimiento(request, pk):
    objeto = permisos.obtener(request.user, MovimientoCaja, pk=pk)
    datos = {"id": pk, "motivo": request.POST.get("motivo") or "Captura equivocada"}
    _avisar(request, "pos.revertir_movimiento", datos, "Movimiento revertido.")
    return redirect("djangom_pos:turno", pk=objeto.turno_id)


@require_POST
@requiere(EDITAR)
def cerrar(request, pk):
    contado = {
        clave.removeprefix("contado_"): valor.strip()
        for clave, valor in request.POST.items()
        if clave.startswith("contado_") and valor.strip()
    }
    _avisar(request, "pos.cerrar_turno", {"id": pk, "contado": contado, "notas": request.POST.get("notas") or ""},
            "Turno cerrado.")  # fmt: skip
    return redirect("djangom_pos:turno", pk=pk)


@require_safe
@requiere(ADMINISTRAR)
def cajas(request):
    return render(request, "djangom/pos/cajas.html", {"cajas": consultas.cajas_de(request.user)})


@requiere(ADMINISTRAR)
def caja_form(request, pk=None):
    caja = permisos.obtener(request.user, Caja, pk=pk) if pk else None
    inicial = {"activa": True, "moneda": "MXN"}
    if caja:
        inicial = {"nombre": caja.nombre, "almacen": caja.almacen_id, "lista": caja.lista_id,
                   "cliente": caja.cliente_id, "moneda": caja.moneda, "activa": caja.activa}  # fmt: skip
    form = CajaForm(request.POST or None, initial=inicial)
    if request.method == "POST" and form.is_valid():
        try:
            nombre, datos = (
                ("pos.editar_caja", {"id": pk, **form.datos()}) if caja else ("pos.crear_caja", form.datos())
            )
            ejecutar(request, nombre, datos)
            messages.success(request, "Caja guardada.")
            return redirect("djangom_pos:cajas")
        except ValidationError as error:
            for texto in textos_de(error):
                form.add_error(None, texto)
    return render(request, "djangom/pos/caja_form.html", {"form": form, "caja": caja})


def _filtros_ventas(request):
    g = request.GET
    periodo, aviso = periodo_y_aviso(g, timezone.localdate())
    caja = _caja_elegida(request)
    turno_pk = id_entero(g.get("turno") or "")
    estado = g.get("estado") if g.get("estado") in EstadoMostrador.values else ""
    no_facturadas = g.get("no_facturadas") == "1"
    qs = consultas.ventas_de(
        request.user, caja=caja, turno=turno_pk, periodo=periodo, estado=estado, no_facturadas=no_facturadas
    )
    filtros = {"caja": caja, "turno": turno_pk, "estado": estado, "no_facturadas": no_facturadas}
    return qs, periodo, aviso, filtros


@require_safe
@requiere(VER)
def ventas(request):
    qs, periodo, aviso, filtros = _filtros_ventas(request)
    pagina = paginar(request, qs, ajuste("POS_POR_PAGINA", 50))
    formas_por_venta = consultas.formas_de(pagina.object_list)
    consulta = request.GET.urlencode()
    return render(request, "djangom/pos/ventas.html", {
        "pagina": pagina,
        "filas": [{"m": m, "formas": _formas_texto(formas_por_venta[m.pk])} for m in pagina.object_list],
        "totales": consultas.totales_de(qs),
        "periodo": periodo,
        "aviso_periodo": aviso,
        "cajas": consultas.cajas_de(request.user),
        "filtros": filtros,
        "estados": EstadoMostrador.choices,
        "consulta": consulta,
        "claves_periodo": CLAVES_PERIODO,
    })  # fmt: skip


@require_safe
@requiere(VER)
def exportar(request):
    qs, periodo, _, filtros = _filtros_ventas(request)
    titulo = "Ventas no facturadas" if filtros["no_facturadas"] else "Ventas de mostrador"
    tabla = consultas.tabla_ventas(qs, periodo=periodo, titulo=titulo)
    por = request.user.get_full_name() or request.user.get_username()
    try:
        return respuesta_excel(tabla, titulo, metadatos=Metadatos(por=por))
    except DependenciaFaltante as error:
        return HttpResponse(str(error), status=501, content_type="text/plain; charset=utf-8")


def _mostrador(request, pk) -> VentaMostrador:
    return permisos.obtener(request.user, VentaMostrador.objects.select_related("venta__cliente", "turno__caja"), pk=pk)


@require_safe
@requiere(VER)
def venta(request, pk):
    objeto = _mostrador(request, pk)
    notas_credito = list(notas.notas_de(request.user, venta=objeto.venta_id))
    return render(request, "djangom/pos/venta.html", {
        **tickets.contexto(objeto),
        "formas_devolucion": [{"forma": f, "nombre": consultas.nombre_forma(f)} for f in formas()],
        "nueva": request.GET.get("nueva") == "1" and objeto.turno.abierto,
        "puede_administrar": permisos.puede(request.user, ADMINISTRAR),
        "registros": historial(objeto),
        "notas_credito": [
            {"nota": n, "reembolsos": list(consultas.reembolsos_de(n))}
            for n in notas_credito
        ],
        "con_notas_vigentes": any(n.vigente for n in notas_credito),
        "devuelve_parte": any(ln["disponible"] for ln in consultas.lineas_devolvibles(objeto)),
    })  # fmt: skip


@require_safe
@requiere(VER)
def ticket(request, pk):
    return HttpResponse(tickets.html_de(_mostrador(request, pk)))


@require_safe
@requiere(VER)
def ticket_pdf(request, pk):
    objeto = _mostrador(request, pk)
    try:
        archivo = tickets.pdf_de(objeto)
    except DependenciaFaltante as error:
        return HttpResponse(str(error), status=501, content_type="text/plain; charset=utf-8")
    respuesta = HttpResponse(archivo, content_type="application/pdf")
    respuesta["Content-Disposition"] = disposicion(tickets.nombre_pdf(objeto), adjunto=False)
    return respuesta


@require_POST
@requiere(ADMINISTRAR)
def cancelar(request, pk):
    _avisar(request, "pos.cancelar_venta", {"id": pk, "motivo": request.POST.get("motivo") or ""}, "Venta cancelada.")
    return redirect("djangom_pos:venta", pk=pk)


@require_POST
@requiere(ADMINISTRAR)
def devolver(request, pk):
    forma = request.POST.get("forma_pago") or ""
    if forma and forma not in FormaPago.values:
        raise Http404
    datos = {"id": pk, "motivo": request.POST.get("motivo") or "", "forma_pago": forma}
    _avisar(request, "pos.devolver_venta", datos, "Devolución registrada.")
    return redirect("djangom_pos:venta", pk=pk)


@require_http_methods(["GET", "POST"])
@requiere(ADMINISTRAR)
def devolver_parte(request, pk):
    objeto = _mostrador(request, pk)
    lineas = consultas.lineas_devolvibles(objeto)
    if objeto.estado != EstadoMostrador.VIGENTE or not any(ln["disponible"] for ln in lineas):
        messages.error(request, "Esta venta ya no tiene nada que devolver.")
        return redirect("djangom_pos:venta", pk=pk)
    p = request.POST
    errores = []
    if request.method == "POST":
        pedidas = [
            {"partida": ln["partida"], "cantidad": p.get(f"cantidad_{ln['partida']}")}
            for ln in lineas if (p.get(f"cantidad_{ln['partida']}") or "").strip()
        ]  # fmt: skip
        datos = {
            "id": pk, "lineas": pedidas, "motivo": p.get("motivo") or "", "forma_pago": p.get("forma_pago") or "",
            "clave": p.get("clave") or "",
        }  # fmt: skip
        try:
            ejecutar(request, "pos.devolver_parcial", datos)
        except ValidationError as error:
            errores = textos_de(error)
        else:
            messages.success(request, "Devolución registrada.")
            return redirect("djangom_pos:venta", pk=pk)
    for ln in lineas:
        ln["capturado"] = p.get(f"cantidad_{ln['partida']}", "")
    return render(request, "djangom/pos/devolver_parte.html", {
        "mostrador": objeto,
        "lineas": lineas,
        "errores": errores,
        "motivo": p.get("motivo", ""),
        "forma_pago": p.get("forma_pago", ""),
        "clave": p.get("clave") or uuid4(),
        "formas_devolucion": [{"forma": f, "nombre": consultas.nombre_forma(f)} for f in formas()],
    }, status=400 if errores else 200)  # fmt: skip
