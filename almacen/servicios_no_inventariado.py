"""Escrituras y saldos del material no inventariado (almacen.MovimientoNoInventariado): piezas especiales y lo que no
lleva inventario de djangoM. Control simple de cantidad por empresa, sin costo.

- entrada: suma a la existencia.
- salida: aparta (reservado), pasa a pendiente de entrega y, al entregarse, resta; cancelada ya no cuenta.
- convertir: el producto pasa a inventariado con una entrada inicial en el inventario de djangoM (cantidad y costo), y lo
  que quedaba aquí se cierra con un movimiento «Pasó a inventariado». La conversión queda en la bitácora del producto.
"""

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone
from djangom.auditoria import Evento, registrar
from djangom.catalogo.models import Producto

from .models import SALIDA_VIVA, SIGUIENTE_SALIDA, EstadoSalidaNoInv, MovimientoNoInventariado, TipoMovimientoNoInv

T, E = TipoMovimientoNoInv, EstadoSalidaNoInv
CERO = Decimal("0")


_SUMAS = {
    "entra": Sum("cantidad", filter=Q(tipo=T.ENTRADA)),
    "sale": Sum("cantidad", filter=Q(tipo=T.SALIDA, estado=E.ENTREGADO) | Q(tipo=T.CONVERSION)),
    "reservado": Sum("cantidad", filter=Q(tipo=T.SALIDA, estado__in=SALIDA_VIVA)),
}


def _saldo_de(fila: dict) -> "Saldo":
    return Saldo((fila["entra"] or CERO) - (fila["sale"] or CERO), fila["reservado"] or CERO)


@dataclass
class Saldo:
    existencia: Decimal = CERO  # entradas menos lo entregado y lo convertido
    reservado: Decimal = CERO  # salidas reservadas o pendientes de entrega

    @property
    def disponible(self) -> Decimal:
        return self.existencia - self.reservado


def saldos(productos=None, razon_social=None) -> dict[int, Saldo]:
    """{pk de producto: Saldo}, de una empresa o de todas."""
    qs = MovimientoNoInventariado.objects.all()
    if productos is not None:
        qs = qs.filter(producto__in=productos)
    if razon_social is not None:
        qs = qs.filter(razon_social=razon_social)
    return {f["producto"]: _saldo_de(f) for f in qs.values("producto").annotate(**_SUMAS)}


def saldo(producto, razon_social) -> Saldo:
    return saldos([producto], razon_social).get(producto.pk, Saldo())


def _producto_no_inventariado(producto) -> Producto:
    producto = Producto.objects.select_for_update().get(pk=producto.pk)
    if producto.inventariable:
        raise ValidationError(f"{producto.codigo} ya lleva inventario: sus movimientos van en Inventario.")
    return producto


def _cantidad(cantidad) -> Decimal:
    cantidad = Decimal(cantidad or 0)
    if cantidad <= 0:
        raise ValidationError({"cantidad": "La cantidad debe ser mayor que cero."})
    return cantidad


def registrar_entrada(producto, razon_social, usuario, *, cantidad, motivo="", fecha=None, foto=None, cliente=None,
                      orden_trabajo=None, remision=None) -> MovimientoNoInventariado:  # fmt: skip
    if razon_social is None:
        raise ValidationError("Selecciona una razón social en el encabezado: cada empresa lleva su material.")
    with transaction.atomic():
        producto = _producto_no_inventariado(producto)
        mov = MovimientoNoInventariado.objects.create(
            producto=producto, razon_social=razon_social, tipo=T.ENTRADA, cantidad=_cantidad(cantidad),
            fecha=fecha or timezone.localdate(), responsable=usuario, motivo=(motivo or "")[:300], foto=foto or "",
            cliente=cliente, orden_trabajo=orden_trabajo, remision=remision,
        )  # fmt: skip
        registrar(producto, usuario, Evento.NOTA, nota=f"Material no inventariado: entrada de {mov.cantidad.normalize():f}")
    return mov


def registrar_salida(producto, razon_social, usuario, *, cantidad, motivo="", fecha=None, foto=None, cliente=None,
                     orden_trabajo=None, remision=None) -> MovimientoNoInventariado:  # fmt: skip
    """Aparta lo que sale (reservado). No puede llevarse más de lo disponible en esa empresa."""
    if razon_social is None:
        raise ValidationError("Selecciona una razón social en el encabezado: cada empresa lleva su material.")
    if not (motivo or "").strip() and cliente is None and orden_trabajo is None and remision is None:
        raise ValidationError({"motivo": "Di para qué sale: el motivo, el cliente, la OT o la remisión."})
    with transaction.atomic():
        producto = _producto_no_inventariado(producto)
        cantidad = _cantidad(cantidad)
        hay = saldo(producto, razon_social).disponible
        if cantidad > hay:
            raise ValidationError({"cantidad": f"Hay {hay.normalize():f} disponible de {producto.codigo}."})
        mov = MovimientoNoInventariado.objects.create(
            producto=producto, razon_social=razon_social, tipo=T.SALIDA, estado=E.RESERVADO, cantidad=cantidad,
            fecha=fecha or timezone.localdate(), responsable=usuario, motivo=(motivo or "")[:300], foto=foto or "",
            cliente=cliente or getattr(orden_trabajo, "cliente", None) or getattr(remision, "cliente", None),
            orden_trabajo=orden_trabajo, remision=remision,
        )  # fmt: skip
        registrar(producto, usuario, Evento.NOTA, nota=f"Material no inventariado: salida de {cantidad.normalize():f} reservada")
    return mov


def avanzar(mov: MovimientoNoInventariado, usuario, foto=None) -> MovimientoNoInventariado:
    """Reservado → pendiente de entrega → entregado (resta de la existencia). La foto de evidencia, si llega."""
    with transaction.atomic():
        mov = MovimientoNoInventariado.objects.select_for_update().get(pk=mov.pk)
        if mov.estado not in SIGUIENTE_SALIDA:
            raise ValidationError(f"Esa salida está {mov.get_estado_display().lower()}: ya no avanza.")
        mov.estado = SIGUIENTE_SALIDA[mov.estado]
        campos = ["estado"]
        if mov.estado == E.ENTREGADO:
            mov.entregado_en = timezone.now()
            campos.append("entregado_en")
        if foto:
            mov.foto = foto
            campos.append("foto")
        mov.save(update_fields=campos)
        registrar(mov.producto, usuario, Evento.NOTA,
                  nota=f"Material no inventariado: salida de {mov.cantidad.normalize():f} {mov.get_estado_display().lower()}")  # fmt: skip
    return mov


def cancelar(mov: MovimientoNoInventariado, usuario) -> MovimientoNoInventariado:
    with transaction.atomic():
        mov = MovimientoNoInventariado.objects.select_for_update().get(pk=mov.pk)
        if not mov.viva:
            raise ValidationError("Solo se cancela una salida reservada o pendiente de entrega.")
        mov.estado = E.CANCELADO
        mov.save(update_fields=["estado"])
        registrar(mov.producto, usuario, Evento.NOTA, nota=f"Material no inventariado: salida de {mov.cantidad.normalize():f} cancelada")
    return mov


def convertir(producto, razon_social, usuario, *, cantidad, costo) -> Producto:
    """El producto pasa a inventariado: entrada inicial de `cantidad` a `costo` en el almacén de la empresa (inventario de
    djangoM) y lo que quedaba aquí se cierra. No se convierte con salidas reservadas o pendientes: se entregan o se
    cancelan antes. Las demás empresas que tuvieran existencia aquí se cierran también (quedan en la bitácora)."""
    from . import servicios as almacen

    if razon_social is None:
        raise ValidationError("Selecciona una razón social en el encabezado: la entrada inicial va a su almacén.")
    cantidad = Decimal(cantidad or 0)
    if cantidad < 0:
        raise ValidationError({"cantidad": "La cantidad no puede ser negativa."})
    costo = Decimal(costo or 0)
    if cantidad > 0 and costo <= 0:
        raise ValidationError({"costo": "Captura el costo unitario de la entrada inicial."})
    with transaction.atomic():
        producto = _producto_no_inventariado(producto)
        vivas = MovimientoNoInventariado.objects.filter(producto=producto, tipo=T.SALIDA, estado__in=SALIDA_VIVA)
        if vivas.exists():
            raise ValidationError("Tiene salidas reservadas o pendientes de entrega: entrégalas o cancélalas antes.")
        cierres = [MovimientoNoInventariado(producto=producto, razon_social_id=razon_pk, tipo=T.CONVERSION,
                                            cantidad=s.existencia, responsable=usuario,
                                            motivo="Pasó a inventariado")
                   for razon_pk, s in _saldos_por_empresa(producto).items() if s.existencia > 0]  # fmt: skip
        MovimientoNoInventariado.objects.bulk_create(cierres)
        producto.inventariable = True
        producto.save(update_fields=["inventariable"])
        if cantidad > 0:
            almacen.ajustar(producto, almacen.almacen_de(razon_social), cantidad, costo=costo, usuario=usuario,
                            motivo="Entrada inicial al convertir a inventariado")  # fmt: skip
        antes = "; ".join(f"{c.razon_social_id}: {c.cantidad.normalize():f}" for c in cierres) or "sin existencia"
        registrar(producto, usuario, Evento.CAMPO, {"inventariable": [False, True]},
                  nota=f"Convertido a inventariado: entrada inicial {cantidad.normalize():f} a {costo} en "
                       f"{razon_social.nombre_corto}; existencia no inventariada cerrada ({antes}).")  # fmt: skip
    return producto


def saldos_por_empresa(productos=None) -> dict[int, dict[int, Saldo]]:
    """{pk de producto: {pk de razón social: Saldo}}: el desglose que se ve con «Todas»."""
    qs = MovimientoNoInventariado.objects.all()
    if productos is not None:
        qs = qs.filter(producto__in=productos)
    resultado: dict[int, dict[int, Saldo]] = {}
    for f in qs.values("producto", "razon_social").annotate(**_SUMAS):
        resultado.setdefault(f["producto"], {})[f["razon_social"]] = _saldo_de(f)
    return resultado


def _saldos_por_empresa(producto) -> dict[int, Saldo]:
    """{pk de razón social: Saldo} del producto."""
    return saldos_por_empresa([producto]).get(producto.pk, {})
