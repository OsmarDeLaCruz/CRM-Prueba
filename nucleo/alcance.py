"""Hasta dónde llega un rol con «solo lo propio» (Ventas) en remisiones, OT, solicitudes y órdenes de compra, para que listado, ficha,
PDF, Excel, paleta y relacionados pregunten lo mismo. Los roles sin «P» pasan de largo."""

from django.db.models import Q

from finanzas.comun import solo_propias

from .empresa import de_mis_empresas


def remisiones_visibles(usuario, qs):
    """Las de sus empresas y, con «solo lo propio», las de sus ventas: las que lleva como vendedor o las que salen de una
    cotización u OT suya."""
    qs = de_mis_empresas(qs, usuario)
    if not solo_propias(usuario, "remisiones"):
        return qs
    return qs.filter(
        Q(vendedor=usuario) | Q(cotizacion__venta__vendedor=usuario) | Q(orden_trabajo__vendedor=usuario)
        | Q(orden_trabajo__cotizacion__venta__vendedor=usuario)
    )  # fmt: skip


def ordenes_visibles(usuario, qs):
    """Las que se compran para una cotización u OT suya, ya sea por la ficha de la orden o por sus solicitudes: una
    orden que junta varias solicitudes no lleva OT en la ficha. Siempre dentro de las empresas de la cuenta."""
    qs = de_mis_empresas(qs, usuario, "coebsa__razon_social")
    if not solo_propias(usuario, "ordenes_compra"):
        return qs
    from djangom.compras.models import OrdenCompra

    por_solicitud = OrdenCompra.objects.filter(
        Q(partidas__solicitudes__solicitud__orden_trabajo__vendedor=usuario)
        | Q(partidas__solicitudes__solicitud__cotizacion__venta__vendedor=usuario)
    ).values("pk")  # fmt: skip
    return qs.filter(
        Q(coebsa__cotizacion__venta__vendedor=usuario) | Q(coebsa__orden_trabajo__vendedor=usuario)
        | Q(coebsa__orden_trabajo__cotizacion__venta__vendedor=usuario) | Q(pk__in=por_solicitud)
    )  # fmt: skip


def ots_visibles(usuario, qs, prefijo: str = ""):
    """Las OT que abrió como vendedor o que salen de una cotización suya. `prefijo` es la relación hacia la OT
    («orden_trabajo__» desde una solicitud). No filtra por empresa: eso lo hace cada vista."""
    if not solo_propias(usuario, "ordenes_trabajo"):
        return qs
    return qs.filter(Q(**{f"{prefijo}vendedor": usuario}) | Q(**{f"{prefijo}cotizacion__venta__vendedor": usuario}))


def solicitudes_visibles(usuario, qs):
    """Las que pidió, o las de una OT o cotización suya. Con «solo lo propio» en órdenes de compra (Ventas)."""
    if not solo_propias(usuario, "ordenes_compra"):
        return qs
    return qs.filter(
        Q(solicitante=usuario) | Q(orden_trabajo__vendedor=usuario) | Q(orden_trabajo__cotizacion__venta__vendedor=usuario)
        | Q(cotizacion__venta__vendedor=usuario)
    )  # fmt: skip


def ve_costos_de_compra(usuario) -> bool:
    """Lo que se paga al proveedor. Quien vende no lo ve ni en lo suyo: con el precio de venta deduciría el margen."""
    return not solo_propias(usuario, "ordenes_compra")


def remisiona_ot(usuario, ot) -> bool:
    """¿Puede sacar una remisión de esta OT? Una remisión de OT ajena no la podría abrir después de guardarla."""
    if not solo_propias(usuario, "remisiones"):
        return True
    return usuario.pk in (ot.vendedor_id, ot.cotizacion.venta.vendedor_id if ot.cotizacion_id else None)


def remisiona_cotizacion(usuario, cotizacion) -> bool:
    return not solo_propias(usuario, "remisiones") or cotizacion.venta.vendedor_id == usuario.pk


def sin_campos(registros, ocultos) -> list:
    """Los registros de la bitácora sin los cambios de `ocultos`, para la persona que no debe verlos; un cambio que se
    queda sin campos desaparece. Solo toca los objetos en memoria, no la bitácora."""
    visibles = []
    for registro in registros:
        quedan = {campo: par for campo, par in registro.cambios.items() if campo not in ocultos}
        if registro.es_cambio and registro.cambios and not quedan:
            continue
        registro.cambios = quedan
        visibles.append(registro)
    return visibles
