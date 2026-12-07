"""Material no inventariado (Almacén): piezas especiales y lo que no lleva inventario de djangoM, con su control simple
de cantidad por empresa. Lista con búsqueda y filtros; ficha con sus movimientos (entradas y salidas con fecha,
responsable, motivo, cliente, OT o remisión y foto), avanzar o cancelar una salida y convertir a inventariado.

Ver pide «inventario.ver»; registrar, avanzar, cancelar y convertir, «inventario.editar». Escrituras por
almacen.servicios_no_inventariado. La empresa activa decide de quién son los saldos; lo nuevo va a ella o, con «Todas», a la empresa por defecto.
Con «Todas» (Dirección, Administración y quien no tiene empresas asignadas) se ve el desglose por empresa y las
salidas apartadas de todas.
"""

from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from djangom.catalogo.models import Producto
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import errores_de, paginar, responder

from nucleo.empresa import de_mis_empresas, empresa_activa, empresa_por_defecto, filtrar_por_empresa
from nucleo.models import RazonSocial

from . import servicios_no_inventariado as noinv
from .forms_no_inventariado import SIGUIENTE_TEXTO, AvanzarForm, ConvertirForm, FiltroNoInventariado, MovimientoForm
from .models import SALIDA_VIVA, MovimientoNoInventariado, TipoMovimientoNoInv
from .vistas_comun import mensaje_de, permisos_de, url

TONOS = {"reservado": "aviso", "pendiente": "activo", "entregado": "bien", "cancelado": "neutro"}


def _productos():
    return Producto.objects.filter(inventariable=False, activo=True).order_by("codigo")


def _desglose(por_empresa: dict, nombres: dict) -> list:
    """[(nombre corto, Saldo)] de las empresas con existencia o algo por entregar, en orden de nombre."""
    return sorted(((nombres.get(r, "—"), s) for r, s in por_empresa.items() if s.existencia or s.reservado),
                  key=lambda fila: fila[0])  # fmt: skip


def _nombres_de_empresas() -> dict:
    return dict(RazonSocial.objects.values_list("pk", "nombre_corto"))


def _salidas_por_entregar(request, productos=None):
    """Salidas reservadas o pendientes de entrega, de la empresa activa (con «Todas», de todas), las más viejas primero."""
    qs = (MovimientoNoInventariado.objects.filter(tipo=TipoMovimientoNoInv.SALIDA, estado__in=SALIDA_VIVA)
          .select_related("producto", "razon_social", "responsable", "cliente", "orden_trabajo", "remision")
          .order_by("fecha", "pk"))  # fmt: skip
    if productos is not None:
        qs = qs.filter(producto__in=productos)
    return de_mis_empresas(filtrar_por_empresa(qs, request), request.user)


def _detalle(producto, ancla="") -> str:
    return reverse("almacen:no_inventariado_detalle", args=[producto.pk]) + (f"#{ancla}" if ancla else "")


@requiere("inventario.ver")
def lista(request):
    filtro = FiltroNoInventariado(request.GET or None)
    q = (request.GET.get("q") or "").strip()[:120]
    estado = request.GET.get("estado") or ""
    razon = empresa_activa(request)
    productos = buscar(_productos(), q, ["codigo", "nombre"]) if q else _productos()
    saldos = noinv.saldos(razon_social=razon)
    por_empresa = noinv.saldos_por_empresa() if razon is None else {}
    nombres = _nombres_de_empresas() if por_empresa else {}
    filas = [(p, saldos.get(p.pk, noinv.Saldo()), _desglose(por_empresa.get(p.pk, {}), nombres)) for p in productos]
    if estado == "con_existencia":
        filas = [f for f in filas if f[1].existencia > 0]
    elif estado == "reservado":
        filas = [f for f in filas if f[1].reservado > 0]
    elif estado == "sin_existencia":
        filas = [f for f in filas if f[1].existencia <= 0]
    return render(request, "almacen/no_inventariado/lista.html", {
        "pagina": paginar(request, filas, 50), "filtro": filtro, "q": q, "estado": estado, "razon": razon,
        "hay_filtros": bool(q or estado), "puede": permisos_de(request),
        "salidas": list(_salidas_por_entregar(request, productos if q else None)[:100]),
        "consulta": urlencode([(k, v) for k, v in (("q", q), ("estado", estado)) if v]),
    })  # fmt: skip


def _movimientos(request, producto):
    qs = (MovimientoNoInventariado.objects.filter(producto=producto)
          .select_related("razon_social", "responsable", "cliente", "orden_trabajo", "remision"))  # fmt: skip
    return de_mis_empresas(filtrar_por_empresa(qs, request), request.user)


@requiere("inventario.ver")
def detalle(request, pk):
    producto = get_object_or_404(Producto, pk=pk)
    movimientos = list(_movimientos(request, producto))
    if producto.inventariable and not movimientos:
        raise Http404  # nunca fue material no inventariado: su lugar es el kárdex
    for m in movimientos:
        m.tono = TONOS.get(m.estado, "neutro")
        m.siguiente = SIGUIENTE_TEXTO.get(m.estado, "") if m.tipo == TipoMovimientoNoInv.SALIDA else ""
        m.url_ot = url("operacion:ot_detalle", m.orden_trabajo_id) if m.orden_trabajo_id else ""
        m.url_remision = url("operacion:remision_detalle", m.remision_id) if m.remision_id else ""
    razon = empresa_activa(request)
    saldo = noinv.saldo(producto, razon) if razon else noinv.saldos([producto]).get(producto.pk, noinv.Saldo())
    desglose = [] if razon else _desglose(noinv.saldos_por_empresa([producto]).get(producto.pk, {}), _nombres_de_empresas())
    return render(request, "almacen/no_inventariado/detalle.html", {
        "producto": producto, "movimientos": movimientos, "saldo": saldo, "desglose": desglose, "razon": razon, "puede": permisos_de(request),
        "razon_escritura": empresa_por_defecto(request),
        "form_entrada": MovimientoForm(prefix="entrada"), "form_salida": MovimientoForm(prefix="salida"),
        "form_convertir": ConvertirForm(initial={"cantidad": max(saldo.existencia, 0)}),
        "url_kardex": url("almacen:producto_kardex", producto.pk) if producto.inventariable else "",
        "miga": producto.codigo,
    })  # fmt: skip


def _editable(request, pk):
    return get_object_or_404(Producto, pk=pk)


def _documentos(request, form) -> dict:
    """La OT y la remisión por folio, de las empresas de la cuenta. ValidationError por campo si no existen."""
    from operacion.models import OrdenTrabajo, Remision

    datos, errores = {}, {}
    for campo, modelo in (("orden_trabajo", OrdenTrabajo), ("remision", Remision)):
        folio = (form.cleaned_data.get(campo) or "").strip()
        datos[campo] = None
        if folio:
            datos[campo] = de_mis_empresas(modelo.objects.all(), request.user).filter(folio__iexact=folio).first()
            if datos[campo] is None:
                errores[campo] = f"No hay {'una orden de trabajo' if campo == 'orden_trabajo' else 'una remisión'} {folio}."
    if errores:
        raise ValidationError(errores)
    return datos


def _registrar(request, pk, cual):
    producto = _editable(request, pk)
    form = MovimientoForm(request.POST, request.FILES, prefix=cual)
    if form.is_valid():
        try:
            d = form.cleaned_data
            funcion = noinv.registrar_entrada if cual == "entrada" else noinv.registrar_salida
            funcion(producto, empresa_por_defecto(request), request.user, cantidad=d["cantidad"], motivo=d["motivo"],
                    fecha=d["fecha"], foto=d["foto"], cliente=d["cliente"], **_documentos(request, form))  # fmt: skip
        except ValidationError as error:
            return responder(request, _detalle(producto, cual), mensaje_de(error), ok=False)
        texto = "Se registró la entrada." if cual == "entrada" else "Se reservó la salida: queda por entregar."
        return responder(request, _detalle(producto, "movimientos"), texto)
    return responder(request, _detalle(producto, cual), errores_de(form), ok=False)


@require_POST
@requiere("inventario.editar")
def entrada(request, pk):
    return _registrar(request, pk, "entrada")


@require_POST
@requiere("inventario.editar")
def salida(request, pk):
    return _registrar(request, pk, "salida")


def _movimiento(request, pk, mov_pk):
    producto = _editable(request, pk)
    mov = get_object_or_404(_movimientos(request, producto), pk=mov_pk)
    return producto, mov


@require_POST
@requiere("inventario.editar")
def avanzar(request, pk, mov_pk):
    producto, mov = _movimiento(request, pk, mov_pk)
    form = AvanzarForm(request.POST, request.FILES)
    try:
        mov = noinv.avanzar(mov, request.user, foto=form.cleaned_data.get("foto") if form.is_valid() else None)
    except ValidationError as error:
        return responder(request, _detalle(producto, "movimientos"), mensaje_de(error), ok=False)
    return responder(request, _detalle(producto, "movimientos"), f"La salida quedó {mov.get_estado_display().lower()}.")


@require_POST
@requiere("inventario.editar")
def cancelar(request, pk, mov_pk):
    producto, mov = _movimiento(request, pk, mov_pk)
    try:
        noinv.cancelar(mov, request.user)
    except ValidationError as error:
        return responder(request, _detalle(producto, "movimientos"), mensaje_de(error), ok=False)
    return responder(request, _detalle(producto, "movimientos"), "Se canceló la salida.")


@require_POST
@requiere("inventario.editar")
def convertir(request, pk):
    producto = _editable(request, pk)
    form = ConvertirForm(request.POST)
    if not form.is_valid():
        return responder(request, _detalle(producto, "convertir"), errores_de(form), ok=False)
    try:
        noinv.convertir(producto, empresa_por_defecto(request), request.user, cantidad=form.cleaned_data["cantidad"],
                        costo=form.cleaned_data.get("costo"))  # fmt: skip
    except ValidationError as error:
        return responder(request, _detalle(producto, "convertir"), mensaje_de(error), ok=False)
    return responder(request, url("almacen:producto_kardex", producto.pk),
                     f"{producto.codigo} ya lleva inventario: su entrada inicial está en el kárdex.")  # fmt: skip
