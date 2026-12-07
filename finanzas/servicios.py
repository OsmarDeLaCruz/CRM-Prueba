"""Costo de venta (una fila por venta) y comisiones.

Cómo nace el costo:
- Al convertir una cotización aceptada (`generar_costo_cotizacion`), con la cotización raíz (versión 1) como llave.
- Al facturar una remisión de venta sin cotización (`costo_por_remision`). Si la remisión viene de una cotización, no
  crea nada: la venta ya tiene su fila. Préstamo, prueba y traslado no son venta.
- Una versión nueva cancela la fila (`cancelar_costo`); la versión que se acepte después la reactiva con sus partidas.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from djangom.auditoria import Evento, registrar
from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.fuentes import Fuente, fuente_de
from djangom.pagos.models import Direccion

from nucleo.montos import a_mxn, tipo_cambio_de

from .models import (
    BaseTabulador,
    Comision,
    CostoVenta,
    EsquemaComision,
    EstadoComision,
    EstadoRevision,
    Momento,
    PartidaCosto,
    PeriodoComision,
    TipoEsquema,
)

CERO = Decimal("0")
CENTAVO = Decimal("0.01")


def _q(valor) -> Decimal:
    return Decimal(valor).quantize(CENTAVO, rounding=ROUND_HALF_UP)


# Cálculos (una función por concepto, con casos dorados en finanzas/tests)


def costo_estimado_unitario(partida, moneda: str) -> Decimal:
    """Costo por unidad de una partida de cotización en la moneda de la venta: la suma de su acoplamiento si lo tiene
    (las piezas son por unidad, como en `comercial.servicios.costo_de_piezas`; cada una convertida con el tipo de
    cambio de los parámetros), si no el costo que la partida copió del producto."""
    componentes = list(partida.componentes.all())
    if not componentes:
        return Decimal(partida.costo_unitario or 0)
    destino = tipo_cambio_de(moneda) or Decimal("1")
    total = CERO
    for c in componentes:
        en_pesos = c.cantidad * c.costo_unitario * (tipo_cambio_de(c.moneda) or CERO)
        total += en_pesos / destino
    return total.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def monto_comision(esquema: EsquemaComision, venta_mxn: Decimal | None, utilidad_mxn: Decimal | None):
    """(base, porcentaje aplicado, monto base, comisión) en pesos, o None si falta el dato que el esquema pide.

    Venta: venta × %venta. Utilidad: utilidad × %utilidad. Mixto: la suma de las dos; su porcentaje aplicado es el
    efectivo sobre la venta. Tabulador: el % del tramo que alcanza la utilidad de la venta, sobre la utilidad o la venta."""
    if esquema.tipo == TipoEsquema.VENTA:
        if venta_mxn is None:
            return None
        return "venta", esquema.porcentaje, _q(venta_mxn), _q(venta_mxn * esquema.porcentaje / 100)
    if utilidad_mxn is None:
        return None
    if esquema.tipo == TipoEsquema.TABULADOR:
        if venta_mxn is None or venta_mxn <= 0:
            return None
        porcentaje = porcentaje_del_tabulador(esquema, utilidad_mxn / venta_mxn * 100)
        base = venta_mxn if esquema.base_tabulador == BaseTabulador.VENTA else utilidad_mxn
        return esquema.base_tabulador, porcentaje, _q(base), _q(base * porcentaje / 100)
    if esquema.tipo == TipoEsquema.UTILIDAD:
        return "utilidad", esquema.porcentaje_utilidad, _q(utilidad_mxn), _q(utilidad_mxn * esquema.porcentaje_utilidad / 100)
    if venta_mxn is None or venta_mxn <= 0:
        return None
    monto = _q(venta_mxn * esquema.porcentaje / 100) + _q(utilidad_mxn * esquema.porcentaje_utilidad / 100)
    return "mixta", _q(monto / venta_mxn * 100), _q(venta_mxn), monto


def porcentaje_del_tabulador(esquema: EsquemaComision, margen: Decimal) -> Decimal:
    """El % de comisión del tramo más alto que alcanza `margen` (la utilidad como % de la venta); 0 si no llega al primero."""
    tramos = [t for t in esquema.tramos.all() if t.utilidad_desde <= margen]
    return max(tramos, key=lambda t: t.utilidad_desde).porcentaje if tramos else CERO


def utilidad(ingreso: Decimal, partidas) -> tuple[Decimal, Decimal]:
    """(costo real, utilidad) con el costo real de cada partida (o el estimado si aún no se captura)."""
    costo = sum(
        (p.cantidad * (p.costo_real_unitario if p.costo_real_unitario is not None else p.costo_estimado_unitario)
         for p in partidas), CERO,
    )  # fmt: skip
    return _q(costo), _q(Decimal(ingreso) - costo)


# Costo de venta


def _armar_partidas(costo: CostoVenta, renglones) -> None:
    costo.partidas.all().delete()
    estimado = CERO
    for orden, r in enumerate(renglones, start=1):
        PartidaCosto.objects.create(costo_venta=costo, orden=orden, **r)
        estimado += r["cantidad"] * r["costo_estimado_unitario"]
    costo.costo_estimado = _q(estimado)


def generar_costo_cotizacion(cotizacion, usuario=None) -> CostoVenta:
    """La fila de costo de la venta de `cotizacion` (aceptada). Idempotente: con la misma versión no hace nada; con
    otra versión de la misma cadena reemplaza los datos en la misma fila."""
    venta = cotizacion.venta
    raiz = cotizacion.raiz
    with transaction.atomic():
        costo = CostoVenta.objects.select_for_update().filter(cotizacion_raiz=raiz).first()
        if costo is not None and costo.vigente and costo.cotizacion_id == cotizacion.pk:
            return costo
        if costo is not None and costo.estado_revision == EstadoRevision.CONFIRMADO and costo.vigente:
            raise ValidationError(f"El costo de {costo.documento_folio} ya está confirmado.")
        nueva = costo is None
        costo = costo or CostoVenta(cotizacion_raiz=raiz)
        costo.razon_social, costo.cotizacion, costo.documento_folio = cotizacion.razon_social, cotizacion, cotizacion.folio
        costo.cliente, costo.vendedor = venta.cliente, venta.vendedor
        costo.fecha, costo.moneda, costo.tipo_cambio = timezone.localdate(), venta.moneda, venta.tipo_cambio
        costo.ingreso = venta.subtotal - venta.descuento
        costo.estado_revision, costo.cancelada_en = EstadoRevision.PENDIENTE, None
        costo.costo_real = costo.utilidad_real = None
        costo.save()
        _armar_partidas(costo, [
            {"producto": p.producto, "codigo": p.codigo, "descripcion": p.descripcion, "cantidad": p.cantidad,
             "precio_unitario": p.precio_unitario,
             "costo_estimado_unitario": costo_estimado_unitario(p, venta.moneda)}
            for p in venta.partidas.select_related("producto").prefetch_related("componentes")
        ])  # fmt: skip
        costo.save(update_fields=["costo_estimado"])
        registrar(costo, usuario, Evento.CREADO if nueva else Evento.NOTA,
                  nota=f"Venta {cotizacion.folio}" if nueva else f"Ahora con la versión {cotizacion.folio}")
        calcular_comision(costo, usuario, Momento.FACTURAR)
    return costo


def costo_por_remision(remision, usuario=None) -> CostoVenta | None:
    """Al facturar una remisión: la fila de la cotización si viene de una (no crea otra), la suya si es venta sin
    cotización, None si no es venta."""
    if remision.cotizacion_id:
        return CostoVenta.objects.filter(cotizacion_raiz=remision.cotizacion.raiz).first()
    if remision.tipo != "venta":
        return None
    with transaction.atomic():
        costo, creada = CostoVenta.objects.get_or_create(
            remision=remision,
            defaults={
                "razon_social": remision.razon_social, "documento_folio": remision.folio, "cliente": remision.cliente,
                "vendedor": remision.vendedor, "moneda": remision.moneda, "tipo_cambio": remision.tipo_cambio,
                "ingreso": remision.subtotal,
            },
        )  # fmt: skip
        if creada:
            costos = {}
            for p in remision.partidas.select_related("producto"):
                costos[p.pk] = Decimal(p.producto.costo or 0) if p.producto_id else CERO
            _armar_partidas(costo, [
                {"producto": p.producto, "codigo": p.codigo, "descripcion": p.descripcion, "cantidad": p.cantidad,
                 "precio_unitario": p.precio_unitario, "costo_estimado_unitario": costos[p.pk]}
                for p in remision.partidas.select_related("producto")
            ])  # fmt: skip
            costo.save(update_fields=["costo_estimado"])
            registrar(costo, usuario, Evento.CREADO, nota=f"Remisión de venta {remision.folio}")
            calcular_comision(costo, usuario, Momento.FACTURAR)
    return costo


def cancelar_costo(cotizacion, usuario=None, nota: str = "") -> CostoVenta | None:
    """Cancela la fila de la cadena de `cotizacion` (y su comisión aún no pagada)."""
    with transaction.atomic():
        costo = CostoVenta.objects.select_for_update().filter(cotizacion_raiz=cotizacion.raiz).first()
        if costo is None or not costo.vigente:
            return costo
        costo.cancelada_en = timezone.now()
        costo.save(update_fields=["cancelada_en"])
        costo.comisiones.filter(cancelada_en__isnull=True).exclude(estado=EstadoComision.PAGADA).update(
            cancelada_en=timezone.now()
        )
        registrar(costo, usuario, Evento.NOTA, nota=nota or "Cancelada")
    return costo


def confirmar_costos(costo: CostoVenta, usuario, reales: dict) -> CostoVenta:
    """`reales` = {pk de partida: (costo real unitario, notas)}. Todas las partidas deben traer costo >= 0."""
    with transaction.atomic():
        costo = CostoVenta.objects.select_for_update().get(pk=costo.pk)
        if not costo.vigente:
            raise ValidationError("Esta venta está cancelada.")
        if costo.estado_revision == EstadoRevision.CONFIRMADO:
            raise ValidationError("Los costos ya están confirmados.")
        partidas = list(costo.partidas.all())
        for p in partidas:
            if p.pk not in reales:
                raise ValidationError(f"Falta el costo real de «{p.descripcion[:60]}».")
            valor, notas = reales[p.pk]
            valor = Decimal(valor)
            if valor < 0:
                raise ValidationError("Un costo no puede ser negativo.")
            p.costo_real_unitario, p.notas = valor, notas or ""
            p.save(update_fields=["costo_real_unitario", "notas"])
        costo.costo_real, costo.utilidad_real = utilidad(costo.ingreso, partidas)
        costo.estado_revision, costo.revisado_en, costo.revisado_por = (
            EstadoRevision.CONFIRMADO, timezone.now(), usuario
        )  # fmt: skip
        costo.save()
        registrar(costo, usuario, Evento.ESTADO, {"estado_revision": ["pendiente", "confirmado"]}, estado="estado_revision")
        calcular_comision(costo, usuario, Momento.FACTURAR)
    return costo


def corregir_costos(costo: CostoVenta, usuario, reales: dict, motivo: str) -> CostoVenta:
    """Cambia el costo real de una venta que ya tenía los costos confirmados (`reales` como en `confirmar_costos`).
    Pide el motivo y deja en el historial el costo y la utilidad de antes y de después. La comisión se vuelve a calcular
    mientras siga «calculada»; una ya confirmada o pagada no se toca y el aviso queda en el historial."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError("Escribe el motivo de la corrección.")
    with transaction.atomic():
        costo = CostoVenta.objects.select_for_update().get(pk=costo.pk)
        if not costo.vigente:
            raise ValidationError("Esta venta está cancelada.")
        if costo.estado_revision != EstadoRevision.CONFIRMADO:
            raise ValidationError("Los costos aún no están confirmados: confírmalos.")
        partidas = list(costo.partidas.all())
        antes = {"costo_real": str(costo.costo_real), "utilidad_real": str(costo.utilidad_real)}
        for p in partidas:
            if p.pk not in reales:
                raise ValidationError(f"Falta el costo real de «{p.descripcion[:60]}».")
            valor, notas = reales[p.pk]
            valor = Decimal(valor)
            if valor < 0:
                raise ValidationError("Un costo no puede ser negativo.")
            p.costo_real_unitario, p.notas = valor, notas or ""
            p.save(update_fields=["costo_real_unitario", "notas"])
        costo.costo_real, costo.utilidad_real = utilidad(costo.ingreso, partidas)
        costo.save()
        despues = {"costo_real": str(costo.costo_real), "utilidad_real": str(costo.utilidad_real)}
        registrar(costo, usuario, Evento.CAMPO, {k: [antes[k], despues[k]] for k in antes if antes[k] != despues[k]},
                  f"Corrección de costos: {motivo}")  # fmt: skip
        _recalcular_comision(costo, usuario)
    return costo


def _recalcular_comision(costo: CostoVenta, usuario) -> None:
    """Con el costo corregido, la comisión «calculada» se recalcula; la ya confirmada o pagada se deja y se anota."""
    comision = costo.comisiones.filter(cancelada_en__isnull=True).select_related("esquema").first()
    if comision is None:
        calcular_comision(costo, usuario, Momento.FACTURAR)
        return
    if comision.estado != EstadoComision.CALCULADA:
        registrar(costo, usuario, Evento.NOTA,
                  nota=f"La comisión ya está {comision.get_estado_display().lower()}: no se recalculó con la corrección.")  # fmt: skip
        return
    calculo = monto_comision(comision.esquema, a_mxn(costo.ingreso, costo.moneda, costo.tipo_cambio),
                             a_mxn(costo.utilidad_real, costo.moneda, costo.tipo_cambio))  # fmt: skip
    if calculo is None:
        return
    base, porcentaje, monto_base, monto = calculo
    if (comision.monto_comision, comision.porcentaje_aplicado, comision.monto_base) != (monto, porcentaje, monto_base):
        registrar(comision, usuario, Evento.CAMPO, {"monto_comision": [str(comision.monto_comision), str(monto)]},
                  "Recalculada por la corrección de costos.")  # fmt: skip
        comision.base_calculo, comision.monto_base, comision.porcentaje_aplicado, comision.monto_comision = (
            base, monto_base, porcentaje, monto)  # fmt: skip
        comision.save(update_fields=["base_calculo", "monto_base", "porcentaje_aplicado", "monto_comision"])


# Cobros: cada uno es una fila de djangom.pagos sobre la fila de costo, la única llave estable de la venta (la versión
# de la cotización puede cambiar, y una venta sin cotización no tiene Venta de djangoM).


def fuente_costos() -> Fuente:
    return Fuente(
        modelo=CostoVenta,
        direccion=Direccion.COBRO,
        contacto="cliente",
        abiertos=lambda qs: qs.filter(cancelada_en__isnull=True),
        fecha=lambda c: c.fecha,
        cancelado=lambda c: timezone.localdate(c.cancelada_en) if c.cancelada_en else None,
        dias_credito=lambda c: c.cotizacion.venta.dias_credito if c.cotizacion_id else 0,
        titulo=lambda c: f"Venta {c.documento_folio}",
        url=lambda c: reverse("finanzas:costo_detalle", args=[c.pk]),
        busqueda=("documento_folio", "cliente__nombre"),
        vendedor="vendedor",
    )


@dataclass(frozen=True)
class EstadoCobro:
    total: Decimal
    pagado: Decimal
    saldo: Decimal
    cobrada: bool
    parcial: bool = False
    sin_filas: bool = False  # Cobro registrado antes de que hubiera filas de pago.


def estados_de_cobro(costos) -> dict[int, EstadoCobro]:
    """{pk: estado} con una consulta a la tabla de pagos. Cobrada es saldo cero con al menos un cobro: una venta de
    $0 no se cobró. Traer `cotizacion__venta` y `remision` con select_related evita una consulta por fila."""
    costos = list(costos)
    if not costos:
        return {}
    pagados = saldos.pagado_por_documento(fuente_de(costos[0]), [c.pk for c in costos])
    estados = {}
    for c in costos:
        total, pagado = c.total, pagados.get(str(c.pk))
        if pagado is None and c.cobrada_en:
            estados[c.pk] = EstadoCobro(total, total, CERO, True, sin_filas=True)
            continue
        pagado = pagado or CERO
        saldo = total - pagado
        estados[c.pk] = EstadoCobro(total, pagado, saldo, cobrada=pagado > 0 and saldo <= 0, parcial=pagado > 0 and saldo > 0)
    return estados


def admite_cobro(costo: CostoVenta) -> bool:
    """Una venta por remisión se puede cobrar antes de confirmar sus costos; la de cotización, no."""
    return bool(costo.remision_id) or costo.estado_revision == EstadoRevision.CONFIRMADO


def registrar_cobro(costo: CostoVenta, usuario, *, monto, fecha, forma_pago: str, referencia: str = "", grupo=None) -> CostoVenta:
    """Un cobro, total o parcial. Un monto mayor al saldo lo rechaza pagos. `grupo`: reenviar el mismo formulario no
    cobra otra vez. Las comisiones que se generan al cobrar nacen con el cobro que deja el saldo en cero."""
    if fecha is None:
        raise ValidationError({"fecha": "Indica la fecha del cobro."})
    if not forma_pago:
        raise ValidationError({"forma_pago": "Elige la forma de pago."})
    with transaction.atomic():
        costo = CostoVenta.objects.select_for_update().get(pk=costo.pk)
        if not costo.vigente:
            raise ValidationError("Esta venta está cancelada.")
        if not admite_cobro(costo):
            raise ValidationError("Confirma los costos antes de registrar el cobro.")
        if estados_de_cobro([costo])[costo.pk].cobrada:
            raise ValidationError("El cobro ya estaba registrado.")
        pagos.registrar_cobro(costo.cliente, monto, documentos=[(costo, monto)], forma_pago=forma_pago, fecha=fecha,
                              referencia=referencia, usuario=usuario, moneda=costo.moneda,
                              tipo_cambio=costo.tipo_cambio, grupo=grupo)  # fmt: skip
        if estados_de_cobro([costo])[costo.pk].cobrada and costo.cobrada_en is None:
            costo.cobrada_en = timezone.now()
            costo.save(update_fields=["cobrada_en"])
            calcular_comision(costo, usuario, Momento.COBRAR)
    return costo


# Comisiones


def esquema_de(vendedor) -> EsquemaComision | None:
    """El esquema activo del vendedor o, si no tiene, el general."""
    activos = EsquemaComision.objects.filter(activo=True)
    return activos.filter(vendedor=vendedor).first() or activos.filter(vendedor__isnull=True).first()


def _periodo(dia):
    return dia.replace(day=1)


def calcular_comision(costo: CostoVenta, usuario, momento: str) -> Comision | None:
    """La comisión de la venta si su esquema se genera en `momento` y ya hay los datos que pide (la de utilidad
    espera a que se confirmen costos). Una sola por venta; el periodo es el mes en que se genera."""
    if costo.vendedor_id is None or not costo.vigente:
        return None
    esquema = esquema_de(costo.vendedor)
    if esquema is None or esquema.momento != momento:
        return None
    if costo.comisiones.filter(cancelada_en__isnull=True).exists():
        return None
    venta_mxn = a_mxn(costo.ingreso, costo.moneda, costo.tipo_cambio)
    utilidad_mxn = a_mxn(costo.utilidad_real, costo.moneda, costo.tipo_cambio)
    calculo = monto_comision(esquema, venta_mxn, utilidad_mxn)
    if calculo is None:
        return None
    periodo = _periodo(timezone.localdate())
    if PeriodoComision.objects.filter(periodo=periodo).exists():
        raise ValidationError(f"El periodo {periodo:%Y-%m} ya está cerrado.")
    base, porcentaje, monto_base, comision = calculo
    resultado = Comision.objects.create(
        periodo=periodo, vendedor=costo.vendedor, costo_venta=costo, esquema=esquema, base_calculo=base,
        monto_base=monto_base, porcentaje_aplicado=porcentaje, monto_comision=comision,
    )  # fmt: skip
    registrar(resultado, usuario, Evento.CREADO, {"monto_comision": [None, str(comision)]})
    return resultado


def cerrar_periodo(periodo, usuario) -> PeriodoComision:
    """Confirma las comisiones calculadas de un mes ya terminado."""
    periodo = _periodo(periodo)
    if periodo >= _periodo(timezone.localdate()):
        raise ValidationError("Solo se cierra un mes que ya terminó.")
    with transaction.atomic():
        if PeriodoComision.objects.filter(periodo=periodo).exists():
            raise ValidationError(f"El periodo {periodo:%Y-%m} ya estaba cerrado.")
        n = Comision.objects.filter(
            periodo=periodo, estado=EstadoComision.CALCULADA, cancelada_en__isnull=True
        ).update(estado=EstadoComision.CONFIRMADA)
        cierre = PeriodoComision.objects.create(periodo=periodo, cerrado_por=usuario, comisiones=n)
        registrar(cierre, usuario, Evento.CREADO, nota=f"{n} comisiones confirmadas")
    return cierre


def marcar_pagada(comision: Comision, usuario) -> Comision:
    with transaction.atomic():
        comision = Comision.objects.select_for_update().get(pk=comision.pk)
        if comision.estado != EstadoComision.CONFIRMADA:
            raise ValidationError("Solo se paga una comisión confirmada (cierra antes el periodo).")
        comision.estado, comision.pagada_en = EstadoComision.PAGADA, timezone.now()
        comision.save(update_fields=["estado", "pagada_en"])
        registrar(comision, usuario, Evento.ESTADO, {"estado": ["confirmada", "pagada"]}, estado="estado")
    return comision


def guardar_esquema(form, usuario, tramos=None) -> EsquemaComision:
    """Alta o edición de un esquema desde su formulario ya validado; `tramos`, el formset de su tabulador."""
    nuevo = form.instance.pk is None
    with transaction.atomic():
        esquema = form.save()
        cambios = {k: [None, str(form.cleaned_data[k])] for k in form.changed_data}
        if esquema.tipo != TipoEsquema.TABULADOR:
            esquema.tramos.all().delete()  # otro tipo ya no usa el tabulador
        elif tramos is not None:
            tramos.instance = esquema
            if tramos.has_changed():
                cambios["tramos"] = [None, "; ".join(f"{t.utilidad_desde.normalize():f} % → {t.porcentaje.normalize():f} %"
                                                     for t in tramos.save())]  # fmt: skip
        registrar(esquema, usuario, Evento.CREADO if nuevo else Evento.CAMPO, cambios)
    return esquema
