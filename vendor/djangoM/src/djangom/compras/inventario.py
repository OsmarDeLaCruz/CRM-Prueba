"""Enganche opcional con djangom.inventario: una entrada por partida recibida y su reverso.

Solo habla con el contrato público de `djangom.inventario.servicios`:

    entrada(producto, almacen, cantidad, costo, *, referencia, usuario, motivo)  → el movimiento
    bloquear_existencias([(producto, almacen)])                                  antes de varias entradas
    revertir(movimiento, usuario, motivo, *, desde_documento=True)

y con el modelo `Almacen`. Sin el módulo instalado, o con DJANGOM["COMPRAS_INVENTARIO"] = False, todo aquí es un
no-op y compras funciona igual. Las entradas llevan la orden como referencia (el kardex dice de qué compra vino cada
pieza). Los errores del inventario (revertir una entrada cuyas piezas ya salieron) llegan como ValidationError con su
mensaje y revierten la transacción de la compra; como en el adaptador de ventas (`documentos.servicios.llamar_inventario`).
"""

from django.apps import apps

from djangom.conf import ajuste
from djangom.documentos.servicios import llamar_inventario


def activo() -> bool:
    return bool(ajuste("COMPRAS_INVENTARIO", True)) and apps.is_installed("djangom.inventario")


def _servicios():
    from importlib import import_module

    return import_module("djangom.inventario.servicios")


def almacenes() -> list:
    """Los almacenes para elegir el destino; [] sin inventario."""
    if not activo():
        return []
    return list(apps.get_model("djangom_inventario", "Almacen").objects.filter(activo=True))


def almacen(almacen_id=None):
    """El almacén pedido; None sin inventario o sin id (inventario usa entonces el marcado por defecto)."""
    if not activo() or not almacen_id:
        return None
    return apps.get_model("djangom_inventario", "Almacen").objects.filter(pk=almacen_id).first()


def nombre_almacen(almacen_id) -> str:
    destino = almacen(almacen_id)
    return str(destino) if destino is not None else ""


def entradas(recepcion, usuario) -> None:
    """Una entrada por cada partida inventariable de la recepción, al costo en pesos que ya trae PartidaRecepcion;
    guarda en cada una con qué movimiento entró."""
    if not activo():
        return
    servicios = _servicios()
    destino = almacen(recepcion.almacen_id)
    motivo = f"Recepción {recepcion.numero} de {recepcion.orden}"
    # En orden de producto: cada llamada bloquea la existencia, y dos documentos con los mismos productos en otro
    # orden se esperarían uno al otro (deadlock en Postgres).
    hechas = [
        pr for pr in recepcion.partidas.select_related("partida__producto").order_by("partida__producto_id", "pk")
        if pr.partida.inventariable and pr.partida.producto_id
    ]  # fmt: skip
    # Todas las existencias antes de la primera entrada, que toma el folio (orden de candados de djangom.inventario).
    llamar_inventario(servicios.bloquear_existencias, [(pr.partida.producto, destino) for pr in hechas])
    for pr in hechas:
        partida = pr.partida
        movimiento = llamar_inventario(
            servicios.entrada, partida.producto, destino, pr.cantidad, pr.costo_unitario,
            referencia=recepcion.orden, usuario=usuario, motivo=motivo,
        )  # fmt: skip
        if movimiento is not None and getattr(movimiento, "pk", None) is not None:
            pr.movimiento = {"modelo": movimiento._meta.label, "pk": movimiento.pk}
            pr.save(update_fields=["movimiento"])


def revertir(recepcion, usuario, motivo: str) -> None:
    """Revierte las entradas que acompañaron a la recepción (aunque hoy el inventario esté apagado: lo que entró,
    sale)."""
    if not apps.is_installed("djangom.inventario"):
        return
    servicios = _servicios()
    for pr in recepcion.partidas.order_by("partida__producto_id", "pk"):  # el orden de las entradas
        if not pr.movimiento:
            continue
        movimiento = apps.get_model(pr.movimiento["modelo"])._default_manager.get(pk=pr.movimiento["pk"])
        llamar_inventario(servicios.revertir, movimiento, usuario, motivo, desde_documento=True)


def aviso(movimiento) -> str:
    """Para djangom.inventario (registrar_documento): de qué recepción es el movimiento y que se revierte desde compras."""
    from .models import PartidaRecepcion

    hecha = (
        PartidaRecepcion.objects.filter(movimiento__modelo=movimiento._meta.label, movimiento__pk=movimiento.pk)
        .select_related("recepcion__orden")
        .first()
    )
    if hecha is None:  # el reverso que hizo el propio documento: ya no está en ninguna partida
        return f"es de {movimiento.referencia_texto}: revierte la recepción desde compras."
    return (
        f"es de la recepción {hecha.recepcion.numero} de {hecha.recepcion.orden}: revierte la recepción desde compras."
    )
