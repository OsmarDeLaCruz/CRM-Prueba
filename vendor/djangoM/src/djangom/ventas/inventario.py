"""Enganche opcional con djangom.inventario: reservas al aceptar, salidas al entregar, reversión y liberación.

Solo habla con el contrato público de `djangom.inventario.servicios`:

    reservar(producto, almacen, cantidad, *, referencia, usuario)
    liberar(referencia)
    salida(producto, almacen, cantidad, *, referencia, usuario, motivo)  → el movimiento
    entrada(producto, almacen, cantidad, costo, *, referencia, usuario, motivo)  → el movimiento
    bloquear_existencias([(producto, almacen)])                          antes de varias salidas
    revertir(movimiento, usuario, motivo, *, desde_documento=True)
    disponible(producto, almacen=None)

y con el modelo `Almacen` (uno marcado `por_defecto`). Sin el módulo instalado, o con
DJANGOM["VENTAS_INVENTARIO"] = False, todo aquí es un no-op y ventas funciona igual.

Reservas y salidas llevan la venta como referencia. Tras cada cambio se liberan todas y
se vuelve a reservar lo que falta entregar (`sincronizar_reservas`): así no depende de si una salida consume o no la
reserva de su referencia. Los errores del inventario (sin existencia, almacén cerrado) llegan como ValidationError con
su mensaje y revierten la transacción de la venta.
"""

from django.apps import apps

from djangom.conf import ajuste
from djangom.documentos.servicios import llamar_inventario


def activo() -> bool:
    return bool(ajuste("VENTAS_INVENTARIO", True)) and apps.is_installed("djangom.inventario")


def _servicios():
    from importlib import import_module

    return import_module("djangom.inventario.servicios")


def referencia(venta):
    """El documento al que quedan ligadas reservas y salidas: la venta misma (inventario la guarda por ContentType)."""
    return venta


def almacenes() -> list:
    """Los almacenes para elegir al entregar; [] sin inventario."""
    if not activo():
        return []
    return list(apps.get_model("djangom_inventario", "Almacen").objects.filter(activo=True))


def almacen(almacen_id=None):
    """El almacén pedido; None sin inventario o sin id (inventario usa entonces el marcado por defecto)."""
    if not activo() or not almacen_id:
        return None
    return apps.get_model("djangom_inventario", "Almacen").objects.filter(pk=almacen_id).first()


def _inventariables(venta):
    """Las partidas inventariables en orden de producto: cada reserva bloquea la existencia, y dos ventas con los
    mismos productos en otro orden se esperarían una a la otra (deadlock en Postgres)."""
    partidas = venta.partidas.select_related("producto").order_by("producto_id", "pk")
    return [p for p in partidas if p.inventariable and p.producto_id]


def sincronizar_reservas(venta, usuario, pendientes: dict[int, object]) -> None:
    """Libera las reservas de la venta y reserva otra vez lo pendiente de cada partida inventariable ({pk: cantidad}).
    Con `pendientes` vacío (cancelada, entregada) solo libera."""
    if not activo():
        return
    servicios = _servicios()
    ref = referencia(venta)
    llamar_inventario(servicios.liberar, ref)
    destino = almacen()
    for partida in _inventariables(venta):
        cantidad = pendientes.get(partida.pk)
        if cantidad:
            llamar_inventario(servicios.reservar, partida.producto, destino, cantidad, referencia=ref, usuario=usuario)


def salidas(entrega, usuario, *, reservas: bool = True) -> None:
    """Una salida por cada partida inventariable de la entrega; guarda en cada PartidaEntrega con qué movimiento.
    `reservas=False`: la venta no aparta nada, así que no hay que resolver ni bloquear el almacén por defecto."""
    if not activo():
        return
    servicios = _servicios()
    destino = almacen(entrega.almacen_id)
    motivo = f"Entrega {entrega.numero} de {entrega.venta}"
    hechas = [  # orden de producto, como _inventariables
        pe for pe in entrega.partidas.select_related("partida__producto").order_by("partida__producto_id", "pk")
        if pe.partida.inventariable and pe.partida.producto_id
    ]  # fmt: skip
    # Todas las existencias antes de la primera salida, que toma el folio (orden de candados de djangom.inventario):
    # las del almacén de la entrega y las del de las reservas (el por defecto), que se vuelven a apartar después.
    pares = [(pe.partida.producto, destino) for pe in hechas]
    if reservas:
        pares += [(p.producto, None) for p in _inventariables(entrega.venta)]
    llamar_inventario(servicios.bloquear_existencias, pares)
    for pe in hechas:
        partida = pe.partida
        movimiento = llamar_inventario(
            servicios.salida, partida.producto, destino, pe.cantidad, referencia=referencia(entrega.venta),
            usuario=usuario, motivo=motivo,
        )  # fmt: skip
        if movimiento is not None and getattr(movimiento, "pk", None) is not None:
            pe.movimiento = {"modelo": movimiento._meta.label, "pk": movimiento.pk}
            pe.save(update_fields=["movimiento"])


def revertir(entrega, usuario, motivo: str) -> None:
    """Revierte las salidas que acompañaron a la entrega."""
    if not activo():
        return
    servicios = _servicios()
    for pe in entrega.partidas.order_by("partida__producto_id", "pk"):  # orden de producto, como _inventariables
        if not pe.movimiento:
            continue
        movimiento = apps.get_model(pe.movimiento["modelo"])._default_manager.get(pk=pe.movimiento["pk"])
        llamar_inventario(servicios.revertir, movimiento, usuario, motivo, desde_documento=True)


def _ultima_salida(partida):
    """La última `PartidaEntrega` vigente de la partida: lo que regresa vuelve de donde salió y al costo con que salió."""
    from .models import EstadoEntrega, PartidaEntrega

    return (
        PartidaEntrega.objects.filter(partida=partida, entrega__estado=EstadoEntrega.REGISTRADA)
        .select_related("entrega").order_by("-entrega__numero").first()
    )  # fmt: skip


def _costo_de(hecha, partida):
    if hecha is not None and hecha.movimiento:
        movimiento = apps.get_model(hecha.movimiento["modelo"])._default_manager.get(pk=hecha.movimiento["pk"])
        return movimiento.costo_unitario
    return partida.costo_unitario or 0


def devoluciones(lineas: list, venta, usuario, motivo: str, *, almacen_id=None, reservas: bool = True) -> None:
    """Una entrada por cada `PartidaNota` (sin guardar) con algo que regresa, solo si el producto se inventaría; deja en
    cada línea a qué almacén entró y con qué movimiento. Sin `almacen_id`, al de la última entrega de la partida."""
    if not activo():
        return
    servicios = _servicios()
    regresan = sorted(
        (ln for ln in lineas if ln.regresa and ln.partida.inventariable and ln.partida.producto_id
         and ln.partida.producto.inventariable),
        key=lambda ln: (ln.partida.producto_id, ln.partida_id),
    )  # fmt: skip
    salidas_de = {ln.partida_id: _ultima_salida(ln.partida) for ln in regresan}
    for ln in regresan:
        hecha = salidas_de[ln.partida_id]
        ln.almacen_id = almacen_id or (hecha.entrega.almacen_id if hecha is not None else None)
    # Antes de la primera entrada, que toma el folio (orden de candados de djangom.inventario), como `salidas`.
    pares = [(ln.partida.producto, almacen(ln.almacen_id)) for ln in regresan]
    if reservas:
        pares += [(p.producto, None) for p in _inventariables(venta)]
    llamar_inventario(servicios.bloquear_existencias, pares)
    for ln in regresan:
        movimiento = llamar_inventario(
            servicios.entrada, ln.partida.producto, almacen(ln.almacen_id), ln.regresa,
            _costo_de(salidas_de[ln.partida_id], ln.partida), referencia=referencia(venta), usuario=usuario,
            motivo=motivo,
        )  # fmt: skip
        ln.movimiento = {"modelo": movimiento._meta.label, "pk": movimiento.pk}


def revertir_devoluciones(nota, usuario, motivo: str) -> None:
    """Revierte las entradas de la nota. Si esas piezas ya salieron otra vez, SinExistencia: la nota no se cancela."""
    if not activo():
        return
    servicios = _servicios()
    for ln in nota.partidas.order_by("partida__producto_id", "pk"):
        if ln.movimiento:
            movimiento = apps.get_model(ln.movimiento["modelo"])._default_manager.get(pk=ln.movimiento["pk"])
            llamar_inventario(servicios.revertir, movimiento, usuario, motivo, desde_documento=True)


def disponible(producto):
    """Existencia disponible del producto en todos los almacenes, o None sin inventario."""
    if not activo() or producto is None or not producto.inventariable:
        return None
    return _servicios().disponible(producto)


def aviso(movimiento) -> str:
    """Para djangom.inventario (registrar_documento): de qué entrega o nota es el movimiento y que se revierte desde ventas."""
    from .models import PartidaEntrega, PartidaNota

    devuelta = (
        PartidaNota.objects.filter(movimiento__modelo=movimiento._meta.label, movimiento__pk=movimiento.pk)
        .select_related("nota")
        .first()
    )
    if devuelta is not None:
        return f"es de la nota de crédito {devuelta.nota}: cancélala desde ventas."
    hecha = (
        PartidaEntrega.objects.filter(movimiento__modelo=movimiento._meta.label, movimiento__pk=movimiento.pk)
        .select_related("entrega__venta")
        .first()
    )
    if hecha is None:  # el reverso que hizo el propio documento: ya no está en ninguna partida
        return f"es de {movimiento.referencia_texto}: revierte la entrega desde ventas."
    return f"es de la entrega {hecha.entrega.numero} de {hecha.entrega.venta}: revierte la entrega desde ventas."
