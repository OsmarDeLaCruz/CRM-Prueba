"""Lo que leen a la vez las vistas y las acciones: filtros de órdenes, faltantes, costos, retrasos y variación."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from djangom import permisos
from djangom.auditoria.bitacora import clave
from djangom.inventario.models import Existencia, Reserva
from djangom.organizacion.activa import de_organizacion
from djangom.periodo import periodo_y_aviso
from djangom.texto import buscar
from djangom.web.vistas import id_entero

from . import costos
from .models import CERO, ComponenteLista, EstadoLista, EstadoOrden, ListaMateriales, OrdenProduccion

CAMPOS_BUSQUEDA = ["busqueda", "producto__busqueda"]
RELACIONES = ("producto", "etapa", "responsable", "venta", "almacen_materiales", "almacen_destino")


def lista_vigente(producto) -> ListaMateriales | None:
    return ListaMateriales.objects.filter(producto=producto, estado=EstadoLista.VIGENTE).first()


def visibles(usuario):
    return de_organizacion(permisos.visibles(usuario, OrdenProduccion)).select_related(*RELACIONES)


def filtrar(usuario, params: Mapping):
    """(queryset, filtros, periodo por `fecha`) según q, estado, producto, responsable, etapa, venta y el periodo."""
    periodo, aviso = periodo_y_aviso(params, defecto=None)
    f = {
        "q": (params.get("q") or "").strip()[:120],
        "estado": params.get("estado") if params.get("estado") in EstadoOrden.values else "",
        "producto": id_entero(str(params.get("producto") or "")) or "",
        "responsable": id_entero(str(params.get("responsable") or "")) or "",
        "etapa": id_entero(str(params.get("etapa") or "")) or "",
        "venta": id_entero(str(params.get("venta") or "")) or "",
        "aviso": aviso,
    }
    qs = visibles(usuario)
    for campo in ("estado", "producto", "responsable", "etapa", "venta"):
        if f[campo]:
            qs = qs.filter(**{campo: f[campo]})
    if periodo is not None:
        qs = qs.filter(fecha__gte=periodo.desde, fecha__lte=periodo.hasta)
    if f["q"]:
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA)
    return qs.order_by("-fecha", "-pk"), f, periodo


# Faltantes


@dataclass(frozen=True)
class Faltante:
    """Un material contra el almacén de materiales de la orden. `disponible` ya descuenta todo lo apartado, también lo
    de esta orden; por eso lo suyo (`reservado`) se suma aparte al ver cuánto falta."""

    producto: object
    requerido: Decimal
    salido: Decimal
    pendiente: Decimal
    reservado: Decimal
    existencia: Decimal
    disponible: Decimal
    faltante: Decimal


def reservado_de(orden) -> dict[int, Decimal]:
    """{producto: lo que la orden tiene apartado}, en Python: ver models."""
    filas = Reserva.objects.filter(
        activa=True, referencia_tipo=ContentType.objects.get_for_model(OrdenProduccion), referencia_id=clave(orden)
    ).values_list("producto_id", "cantidad")
    total: dict[int, Decimal] = {}
    for producto_id, cantidad in filas:
        total[producto_id] = total.get(producto_id, CERO) + cantidad
    return total


def _plan(orden) -> list[tuple]:
    """[(producto, requerido, salido, pendiente)]: los materiales congelados o, antes de liberar, lo que pediría hoy la
    lista vigente."""
    if orden.lista_id is not None:
        materiales = orden.materiales.select_related("producto").prefetch_related("consumos")
        return [(m.producto, m.requerido, m.salido, m.pendiente) for m in materiales]
    lista = lista_vigente(orden.producto)
    if lista is None:
        return []
    componentes = ComponenteLista.objects.filter(lista=lista).select_related("producto")
    planes = [(c.producto, costos.requerido(c.cantidad, c.merma, orden.cantidad)) for c in componentes]
    return [(producto, cantidad, CERO, cantidad) for producto, cantidad in planes]


def faltantes(orden) -> list[Faltante]:
    """Cada material de la orden contra existencias y reservas de su almacén. Vacío si aún no hay lista que consultar."""
    plan = _plan(orden)
    saldos = {
        e.producto_id: e
        for e in Existencia.objects.filter(
            almacen_id=orden.almacen_materiales_id, producto__in=[fila[0].pk for fila in plan]
        )
    }
    propios = reservado_de(orden)
    filas = []
    for producto, requerido, salido, pendiente in plan:
        saldo = saldos.get(producto.pk)
        existencia = saldo.cantidad if saldo else CERO
        disponible = saldo.disponible if saldo else CERO
        reservado = propios.get(producto.pk, CERO)
        falta = max(pendiente - reservado - max(disponible, CERO), CERO)
        filas.append(Faltante(producto, requerido, salido, pendiente, reservado, existencia, disponible, falta))
    return filas


# Costos


@dataclass(frozen=True)
class ResumenCosto:
    estandar_total: Decimal
    real: Decimal  # lo que costaron las salidas vivas, con su merma
    absorbido: Decimal  # lo que ya entró al inventario dentro del producto
    sin_absorber: Decimal  # lo consumido que no ha entrado: en proceso o, terminada en corto, costo sin producto
    producido: Decimal
    costo_unitario: Decimal | None
    variacion: costos.Variacion


def bolsas_de(orden) -> list[costos.Bolsa]:
    absorbido: dict[str, Decimal] = {}
    for avance in orden.avances.all():
        if avance.reverso_id is None:
            for material, valor in avance.desglose.items():
                absorbido[material] = absorbido.get(material, CERO) + Decimal(valor)
    return [
        costos.Bolsa(str(m.pk), m.requerido, m.consumido, m.importe, absorbido.get(str(m.pk), CERO))
        for m in orden.materiales.all()
    ]


def costos_de(orden) -> ResumenCosto:
    materiales = list(orden.materiales.all())
    estandar = costos.costo_estandar((m.requerido, m.costo_estandar) for m in materiales)
    real = sum((m.importe for m in materiales), CERO)
    absorbido = sum((a.importe for a in orden.avances.all() if a.reverso_id is None), CERO)
    producido = orden.producido
    return ResumenCosto(
        estandar_total=estandar,
        real=real,
        absorbido=absorbido,
        sin_absorber=real - absorbido,
        producido=producido,
        costo_unitario=costos.costo_unitario(real, producido) if producido > 0 else None,
        variacion=costos.variacion(estandar, orden.cantidad, producido, real),
    )


# Retrasos y variación


def dias_de_retraso(orden, hoy=None) -> int:
    """Cuánto pasó de su compromiso: hasta que terminó o, si sigue abierta, hasta hoy. Cero si no va tarde."""
    if orden.fecha_compromiso is None or orden.estado == EstadoOrden.CANCELADA:
        return 0
    corte = timezone.localdate(orden.terminada_en) if orden.terminada_en else (hoy or timezone.localdate())
    return max((corte - orden.fecha_compromiso).days, 0)


def retrasos(usuario, params: Mapping, hoy=None):
    """(órdenes con `dias_retraso`, aviso, periodo): las abiertas vencidas y las terminadas después de su compromiso, por
    fecha compromiso. Sin periodo pedido, todas: una vencida de hace meses es justo la que no debe perderse."""
    hoy = hoy or timezone.localdate()
    periodo, aviso = periodo_y_aviso(params, hoy, defecto=None)
    qs = visibles(usuario).exclude(estado=EstadoOrden.CANCELADA).filter(fecha_compromiso__lt=hoy)
    if periodo is not None:
        qs = qs.filter(fecha_compromiso__gte=periodo.desde, fecha_compromiso__lte=periodo.hasta)
    filas = []
    for orden in qs.order_by("fecha_compromiso", "pk"):
        orden.dias_retraso = dias_de_retraso(orden, hoy)
        if orden.dias_retraso > 0:
            filas.append(orden)
    return filas, aviso, periodo


@dataclass(frozen=True)
class FilaVariacion:
    orden: OrdenProduccion
    producido: Decimal
    variacion: costos.Variacion
    sin_absorber: Decimal


def variacion_de_costo(usuario, params: Mapping):
    """(filas, totales, periodo, aviso): las terminadas en el periodo (el mes en curso si no se pide otro), estándar
    contra real. Lee el periodo entero porque los totales lo necesitan."""
    periodo, aviso = periodo_y_aviso(params, defecto="este_mes")
    qs = (
        visibles(usuario)
        .filter(estado=EstadoOrden.TERMINADA, terminada_en__gte=periodo.inicio_dt(), terminada_en__lt=periodo.fin_dt())
        .prefetch_related("materiales__consumos", "avances")
        .order_by("terminada_en", "pk")
    )
    filas = []
    for orden in qs:
        resumen = costos_de(orden)
        filas.append(FilaVariacion(orden, resumen.producido, resumen.variacion, resumen.sin_absorber))
    estandar = sum((f.variacion.estandar for f in filas), CERO)
    real = sum((f.variacion.real for f in filas), CERO)
    totales = {
        "estandar": estandar,
        "real": real,
        "diferencia": real - estandar,
        "fraccion": costos.redondear((real - estandar) / estandar) if estandar > 0 else None,
    }
    return filas, totales, periodo, aviso
