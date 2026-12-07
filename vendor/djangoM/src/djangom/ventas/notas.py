"""Notas de crédito: lo que se le deja de cobrar a una venta, por líneas y cantidades. Sirve con o sin mostrador.

`emitir` y `cancelar` trabajan con la venta bloqueada y releen lo acreditado con el candado: dos notas a la vez no pasan
de lo vendido. Orden de candados: venta, existencias, consecutivo de inventario, consecutivo de notas, el mismo de una
entrega; el folio de la nota va al final para que nadie lo retenga esperando una existencia.

ventas no importa pagos: el saldo sale de `exigible` y `exigible_sql`, que la fuente de ventas le da a djangom.pagos. Lo
que una nota deja pagado de más se devuelve por pagos. Una nota no timbra: `por_timbrar` y `marcar_timbrada` son todo lo
que un futuro `cfdi` necesita de aquí. Una cancelada es como si nunca hubiera sido, también en saldos de fechas pasadas.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Case, DecimalField, F, OuterRef, Subquery, Sum, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from djangom import permisos
from djangom.auditoria import Evento, registrar
from djangom.documentos.servicios import decimal_de, folio
from djangom.impuestos.calculo import decimales_de
from djangom.organizacion.activa import de_organizacion
from djangom.texto import abreviar

from . import inventario, servicios
from .calculo_nota import RETENCION, TRASLADO, Impuesto, NotaCalculada, Renglon, Totales, acumular, calcular_nota
from .models import Estado, EstadoFiscalNota, EstadoNota, NotaCredito, PartidaNota, PartidaVenta, Venta
from .servicios import TransicionInvalida

CERO = Decimal("0")
OTRO_USO = "Esta clave ya se usó para otra nota: recarga la pantalla y vuelve a capturarla."
DINERO_SQL = DecimalField(max_digits=30, decimal_places=2)


def _renglon_de(linea: PartidaNota) -> Renglon:
    impuestos = tuple(Impuesto.de_dict(i) for i in linea.impuestos)
    return Renglon(linea.cantidad, linea.importe, linea.descuento, impuestos)


def _vigentes(venta: Venta):
    return PartidaNota.objects.filter(partida__venta=venta, nota__estado=EstadoNota.VIGENTE)


def acreditado_por_partida(venta: Venta) -> dict[int, Decimal]:
    """{pk de partida: cantidad acreditada por notas vigentes}."""
    filas = _vigentes(venta).order_by().values("partida").annotate(suma=Sum("cantidad"))
    return {f["partida"]: f["suma"] for f in filas}


def disponible_por_partida(venta: Venta) -> dict[int, Decimal]:
    """{pk de partida: cantidad que todavía se puede acreditar}, también las que ya no tienen nada."""
    acreditado = acreditado_por_partida(venta)
    return {p.pk: p.cantidad - acreditado.get(p.pk, CERO) for p in venta.partidas.all()}


def _vendidos(venta: Venta, partidas: list[PartidaVenta]) -> dict[int, Renglon]:
    """Lo vendido de cada partida con cada impuesto, de la misma cuenta que usó la venta."""
    calculado = servicios.calculo(partidas, venta.moneda, venta=venta)
    vendidos = {}
    for partida, c in zip(partidas, calculado.partidas if calculado else (), strict=True):
        impuestos = [
            Impuesto(tipo, i.impuesto, i.tipo_factor, "" if i.tasa is None else str(i.tasa), i.base, i.importe)
            for tipo, lineas in ((TRASLADO, c.traslados), (RETENCION, c.retenciones))
            for i in lineas
        ]
        vendidos[partida.pk] = Renglon(partida.cantidad, c.importe, c.descuento, tuple(impuestos))
    return vendidos


def _limpiar(partidas: dict[int, PartidaVenta], cantidades: dict, nombre="cantidad") -> dict[int, Decimal]:
    """{pk: cantidad} sin ceros ni vacíos. Una partida ajena es un error: esto mueve dinero, no se ignora en silencio."""
    errores, limpias = {}, {}
    for pk, valor in cantidades.items():
        if valor in (None, ""):
            continue
        if pk not in partidas:
            errores[f"{nombre}_{pk}"] = ["Esa partida no es de esta venta."]
            continue
        try:
            cantidad = decimal_de(valor, 4, "La cantidad")
        except ValidationError as error:
            errores[f"{nombre}_{pk}"] = error.messages
            continue
        if cantidad < 0:
            errores[f"{nombre}_{pk}"] = ["La cantidad no puede ser negativa."]
        elif cantidad:
            limpias[pk] = cantidad
    if errores:
        raise ValidationError(errores)
    return limpias


def _calcular(venta: Venta, cantidades: dict) -> tuple[NotaCalculada, dict, dict[int, Decimal]]:
    """(cálculo, partidas por pk, cantidades limpias). ValidationError si no acredita nada o se pasa de lo vendido."""
    lista = list(venta.partidas.select_related("producto"))
    partidas = {p.pk: p for p in lista}
    limpias = _limpiar(partidas, cantidades)
    if not limpias:
        raise ValidationError("Escribe cuánto se acredita de al menos una partida.")
    filas: dict[int, list] = {}
    for linea in _vigentes(venta):
        filas.setdefault(linea.partida_id, []).append(_renglon_de(linea))
    ya = {pk: acumular(renglones) for pk, renglones in filas.items()}
    notas = NotaCredito.objects.filter(venta=venta, estado=EstadoNota.VIGENTE).aggregate(
        subtotal=Sum("subtotal"), descuento=Sum("descuento"), traslados=Sum("traslados"),
        retenciones=Sum("retenciones"), total=Sum("total"),
    )  # fmt: skip
    documento = Totales(venta.subtotal, venta.descuento, venta.traslados, venta.retenciones, venta.total)
    acreditado = Totales(**{clave: valor or CERO for clave, valor in notas.items()})
    calculada = calcular_nota(
        _vendidos(venta, lista), ya, limpias, documento=documento, acreditado=acreditado,
        decimales=decimales_de(venta.moneda),
    )  # fmt: skip
    return calculada, partidas, limpias


def previa(venta: Venta, cantidades: dict) -> NotaCalculada:
    """Lo que acreditaría una nota, sin guardar nada."""
    return _calcular(venta, cantidades)[0]


def hecha(clave, venta_id: int, cantidades: dict) -> NotaCredito | None:
    """La nota de esa clave, con `repetida=True`, si es la misma operación; la misma clave con otro contenido es un error."""
    nota = NotaCredito.objects.filter(clave=clave).select_related("venta").first() if clave else None
    if nota is None:
        return None
    pedidas = {pk: decimal_de(c, 4, "La cantidad") for pk, c in cantidades.items() if c not in (None, "")}
    pedidas = {pk: c for pk, c in pedidas.items() if c}
    if nota.venta_id != venta_id or pedidas != dict(nota.partidas.values_list("partida_id", "cantidad")):
        raise ValidationError(OTRO_USO)
    nota.repetida = True
    return nota


def _regresan(partidas, limpias, regresan, venta) -> dict[int, Decimal]:
    """Lo que vuelve físicamente. Lo acreditado cubre primero lo que falta entregar, que nunca salió; sin `regresan`, o con
    una partida en None, solo vuelve lo que pase de eso, hasta donde se haya entregado y no haya vuelto. Con 3 de 5
    entregadas, una nota de 2 no regresa nada y una de 3 regresa 1."""
    entregado = servicios.entregado_por_partida(venta)
    faltan = servicios.pendientes(venta)
    filas = _vigentes(venta).order_by().values("partida").annotate(suma=Sum("regresa"))
    ya = {f["partida"]: f["suma"] for f in filas}
    tope = {pk: min(c, max(entregado.get(pk, CERO) - ya.get(pk, CERO), CERO)) for pk, c in limpias.items()}
    por_defecto = {pk: min(max(c - faltan.get(pk, CERO), CERO), tope[pk]) for pk, c in limpias.items()}
    if regresan is None:
        return por_defecto
    pedidas = _limpiar(partidas, regresan, "regresa")
    errores = {}
    for pk, cantidad in pedidas.items():
        if cantidad > tope.get(pk, CERO):
            errores[f"regresa_{pk}"] = [f"De esa partida pueden regresar {tope.get(pk, CERO).normalize():f}."]
    if errores:
        raise ValidationError(errores)
    return {**{pk: por_defecto.get(pk, CERO) for pk, valor in regresan.items() if valor is None}, **pedidas}


def _mover_venta(venta: Venta, usuario, nota: str, datos: dict, reservar: bool) -> None:
    """Lo acreditado cambia lo que falta entregar: el estado y las reservas se ponen al día."""
    venta.save(update_fields=["acreditado", "actualizado"])
    nuevo = servicios._estado_por_entregas(venta)
    if nuevo != venta.estado:
        if nuevo == Estado.ENTREGADA:
            venta.entregada_el = timezone.now()
        elif venta.estado == Estado.ENTREGADA:
            venta.entregada_el = None
        servicios._cambiar_estado(venta, usuario, nuevo, nota, datos)
    else:
        registrar(venta, usuario, Evento.NOTA, nota=nota, datos=datos)
    if reservar:
        inventario.sincronizar_reservas(venta, usuario, servicios.pendientes(venta))


def emitir(venta: Venta, usuario, cantidades: dict, motivo: str, *, clave=None, fecha: date | None = None,
           regresan: dict | None = None, almacen_id=None, reservar: bool = True, factura_origen: str = "",
           origen: str = "") -> NotaCredito:  # fmt: skip
    """Acredita {pk de partida: cantidad} de un pedido. Hereda organización, moneda y tipo de cambio de la venta. No mueve
    dinero: lo que quede pagado de más sale como saldo negativo del documento, y se devuelve por pagos.

    `regresan` ({pk: cantidad}): lo que vuelve físicamente, si no es lo que toca por defecto (ver `_regresan`), como lo dañado
    que no regresa al almacén; la partida en None toma el defecto y la que no viene no regresa nada.
    `almacen_id`: a dónde entra; sin él, al de su última entrega. `reservar=False`: una venta que no aparta nada.
    `origen`: el módulo que la emite como parte de una operación suya; esa nota no se cancela desde ventas.
    Idempotente por `clave`: el mismo envío devuelve la nota hecha con `repetida=True`."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo de la nota."})
    try:
        with transaction.atomic(using=servicios._db()):
            if (ya := hecha(clave, venta.pk, cantidades)) is not None:
                return ya
            venta = servicios._bloquear(venta)
            # Otra vez con el candado: el envío gemelo pudo terminar mientras este esperaba a la venta.
            if (ya := hecha(clave, venta.pk, cantidades)) is not None:
                return ya
            return _emitir(venta, usuario, cantidades, motivo, clave, fecha, regresan, almacen_id, reservar,
                           factura_origen, origen)  # fmt: skip
    except IntegrityError:
        if (ya := hecha(clave, venta.pk, cantidades)) is not None:
            return ya
        raise


def _emitir(venta, usuario, cantidades, motivo, clave, fecha, regresan, almacen_id, reservar, factura_origen, origen):
    if venta.estado not in Estado.pedidos():
        raise TransicionInvalida(f"Solo un pedido lleva notas de crédito; esta venta está {servicios._estado(venta)}.")
    fecha = fecha or timezone.localdate()
    if fecha > timezone.localdate():
        raise ValidationError({"fecha": "La nota no puede ser de una fecha futura."})
    if venta.aceptada_el and fecha < timezone.localdate(venta.aceptada_el):
        raise ValidationError({"fecha": "La nota no puede ser de antes de que se aceptara el pedido."})
    calculada, partidas, limpias = _calcular(venta, cantidades)
    vuelven = _regresan(partidas, limpias, regresan, venta)
    lineas = []
    for pk, renglon in calculada.renglones.items():
        lineas.append(PartidaNota(
            partida=partidas[pk], cantidad=renglon.cantidad, regresa=vuelven.get(pk, CERO), importe=renglon.importe,
            descuento=renglon.descuento, traslados=renglon.traslados, retenciones=renglon.retenciones,
            total=renglon.total, impuestos=[i.como_dict() for i in renglon.impuestos],
        ))  # fmt: skip
    inventario.devoluciones(
        lineas, venta, usuario, f"Devolución de {venta}: {abreviar(motivo, 120)}", almacen_id=almacen_id,
        reservas=reservar,
    )  # fmt: skip
    t = calculada.totales
    nota = NotaCredito.objects.create(
        folio=folio("VENTAS_SERIE_NOTAS", "notas_credito", "VENTAS_PREFIJO_NOTAS", "NC-", fecha, venta.organizacion),
        venta=venta, organizacion=venta.organizacion, factura_origen=(factura_origen or "").strip()[:80], fecha=fecha,
        motivo=motivo, origen=origen, moneda=venta.moneda, tipo_cambio=venta.tipo_cambio, subtotal=t.subtotal,
        descuento=t.descuento, traslados=t.traslados, retenciones=t.retenciones, total=t.total, clave=clave,
        creado_por=usuario,
    )  # fmt: skip
    for linea in lineas:
        linea.nota = nota
    PartidaNota.objects.bulk_create(lineas)
    venta.acreditado += t.total
    detalle = "; ".join(f"{ln.cantidad.normalize():f} × {abreviar(ln.partida.descripcion, 40)}" for ln in lineas)
    _mover_venta(
        venta, usuario, f"Nota de crédito {nota.folio} por ${t.total:,.2f}: {detalle[:200]}", {"nota": nota.folio},
        reservar,
    )  # fmt: skip
    registrar(nota, usuario, Evento.CREADO, nota=motivo, datos={"total": str(t.total), "venta": venta.pk})
    nota.venta = venta
    nota.repetida = False
    return nota


def cancelar(nota: NotaCredito, usuario, motivo: str, *, reservar: bool = True) -> NotaCredito:
    """Deshace una nota capturada por error: lo que regresó vuelve a salir y el saldo sube. Lo ya devuelto por pagos no se
    toca: queda como saldo por cobrar hasta que alguien revierta esa devolución en pagos. `reservar=False`: una venta que no
    aparta nada, la misma que se le pasó a `emitir`."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe por qué se cancela la nota."})
    with transaction.atomic(using=servicios._db()):
        venta = servicios._bloquear(nota.venta)
        nota = NotaCredito.objects.select_for_update().get(pk=nota.pk)
        if not nota.vigente:
            raise TransicionInvalida(f"La nota {nota} ya estaba cancelada.")
        if nota.origen:
            raise TransicionInvalida(f"La nota {nota} es de {nota.origen}: se corrige allá, no se cancela aquí.")
        if nota.estado_fiscal == EstadoFiscalNota.TIMBRADA:
            raise TransicionInvalida(f"La nota {nota} ya está timbrada: cancela primero el comprobante.")
        inventario.revertir_devoluciones(nota, usuario, motivo)
        nota.estado, nota.cancelada_el, nota.motivo_cancelacion = EstadoNota.CANCELADA, timezone.now(), motivo
        nota.save(update_fields=["estado", "cancelada_el", "motivo_cancelacion"])
        venta.acreditado -= nota.total
        _mover_venta(venta, usuario, f"Se canceló la nota {nota}: {motivo}", {"nota": nota.folio}, reservar)
        registrar(nota, usuario, Evento.NOTA, nota=f"Cancelada: {motivo}", datos={"estado": nota.estado})
    return nota


def marcar_timbrada(nota: NotaCredito, usuario, referencia: str) -> NotaCredito:
    """Anota la referencia del egreso que devolvió quien timbra. Es todo lo que `ventas` sabe del comprobante."""
    referencia = (referencia or "").strip()[:80]
    if not referencia:
        raise ValidationError({"referencia": "Escribe la referencia del comprobante."})
    with transaction.atomic(using=servicios._db()):
        nota = NotaCredito.objects.select_for_update().get(pk=nota.pk)
        if not nota.vigente:
            raise TransicionInvalida(f"La nota {nota} está cancelada.")
        if nota.estado_fiscal == EstadoFiscalNota.TIMBRADA:
            raise TransicionInvalida(f"La nota {nota} ya está timbrada con {nota.referencia_fiscal}.")
        nota.estado_fiscal, nota.referencia_fiscal = EstadoFiscalNota.TIMBRADA, referencia
        nota.save(update_fields=["estado_fiscal", "referencia_fiscal"])
        registrar(nota, usuario, Evento.NOTA, nota=f"Timbrada: {referencia}.", datos={"referencia": referencia})
    return nota


def por_timbrar():
    """Las notas vigentes que esperan su egreso, de la más vieja a la más nueva: la entrada de un futuro `cfdi`."""
    return (
        NotaCredito.objects.filter(estado=EstadoNota.VIGENTE, estado_fiscal=EstadoFiscalNota.POR_TIMBRAR)
        .select_related("venta__cliente").order_by("fecha", "pk")
    )  # fmt: skip


def notas_de(usuario, *, venta=None, estado: str = "", estado_fiscal: str = "", periodo=None):
    """Las notas que `usuario` ve, por venta, estado, estado fiscal y fecha."""
    qs = de_organizacion(permisos.visibles(usuario, NotaCredito.objects.select_related("venta__cliente")))
    if venta:
        qs = qs.filter(venta=venta)
    if estado:
        qs = qs.filter(estado=estado)
    if estado_fiscal:
        qs = qs.filter(estado_fiscal=estado_fiscal)
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    return qs


def exigible(venta: Venta, al: date) -> Decimal:
    """Lo que la venta exige a la fecha `al`: su total menos las notas vigentes hasta ese día. Lo lee djangom.pagos."""
    if not venta.acreditado:
        return venta.total
    notas = NotaCredito.objects.filter(venta=venta, estado=EstadoNota.VIGENTE, fecha__lte=al)
    return venta.total - (notas.aggregate(s=Sum("total"))["s"] or CERO)


def exigible_sql(al: date):
    """`exigible` en la base. La subconsulta corre solo en las ventas con notas, que son las menos."""
    notas = (
        NotaCredito.objects.filter(venta=OuterRef("pk"), estado=EstadoNota.VIGENTE, fecha__lte=al)
        .order_by().values("venta").annotate(s=Sum("total")).values("s")
    )  # fmt: skip
    return Case(
        When(acreditado=0, then=F("total")),
        default=F("total") - Coalesce(Subquery(notas, output_field=DINERO_SQL), Value(CERO), output_field=DINERO_SQL),
        output_field=DINERO_SQL,
    )


def de_contacto(contacto, moneda: str, desde: date, hasta: date, *, usuario=None):
    """Las notas vigentes del contacto en esas fechas y en la organización activa, para su estado de cuenta; con
    `usuario`, solo las que él ve (las de sus ventas, con «solo mis ventas»)."""
    notas = NotaCredito.objects.filter(
        venta__cliente=contacto, moneda=moneda, estado=EstadoNota.VIGENTE, fecha__range=(desde, hasta)
    )
    notas = notas if usuario is None else permisos.visibles(usuario, notas)
    return de_organizacion(notas).select_related("venta").order_by("fecha", "pk")
