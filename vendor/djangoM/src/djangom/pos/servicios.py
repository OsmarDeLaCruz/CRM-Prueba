"""Toda escritura del mostrador: cajas, turnos, movimientos de efectivo, la venta completa, sus reversos y el cierre.

Cada función abre su `transaction.atomic` en la base de escritura del router y bloquea el turno antes de revisar su estado:
un cierre espera a la venta en curso y una venta que llega tarde ve el turno cerrado. Orden de candados de una venta:
turno, existencias, consecutivo de inventario, contacto, consecutivo de cobros. Cancelar y devolver llaman a ventas antes
que a pagos para respetarlo: el cliente de mostrador es el mismo contacto en todas las ventas de todas las cajas.

shortcut: cancelar y devolver toman venta y luego contacto, y `pagos` toma contacto y luego documentos. Contra un cobro o un
reverso desde `pagos` sobre la misma venta, Postgres aborta una de las dos con deadlock: no queda nada a medias, pero esa
operación falla y hay que repetirla. Tomar aquí el contacto primero choca con `vender` (existencia y luego contacto) en cada
venta; cuando aparezca en uso real, que `pagos` bloquee documentos antes que contacto.

Errores: ValidationError con el texto para el usuario; `TurnoCerrado` si el turno ya no recibe nada.
"""

import hashlib
import json
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, router, transaction
from django.utils import timezone

from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.documentos.models import Condicion
from djangom.documentos.servicios import folio as siguiente_folio
from djangom.organizacion.activa import para_alta
from djangom.pagos import servicios as pagos
from djangom.pagos.saldos import saldo_de
from djangom.pagos.servicios import a_decimal as _a_decimal
from djangom.sat import FormaPago
from djangom.ventas import notas
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Estado as EstadoVenta
from djangom.ventas.models import EstadoEntrega, EstadoNota

from . import consultas
from . import corte as calculos
from .consultas import Linea
from .corte import Recibido
from .models import (
    ArqueoForma,
    Caja,
    EstadoMostrador,
    EstadoTurno,
    MovimientoCaja,
    ReciboTurno,
    TipoMovimiento,
    Turno,
    VentaMostrador,
)

__all__ = [
    "Linea", "Recibido", "TurnoCerrado", "abrir_turno", "cancelar_venta", "cerrar_turno", "devolver_parcial",
    "devolver_venta",
    "guardar_caja", "marcar_facturadas", "registrar_movimiento", "revertir_movimiento", "vender",
]  # fmt: skip

CAMPOS_CAJA = ("nombre", "almacen", "lista", "cliente", "moneda", "activa")
OTRO_USO = "Esta clave ya se usó para otra operación: recarga la pantalla y vuelve a capturarla."


class TurnoCerrado(ValidationError):
    """El turno ya cerró: no recibe ventas, movimientos ni reversos."""


def _db() -> str:
    return router.db_for_write(Turno)


def _turno_abierto(turno: Turno) -> Turno:
    """El turno con candado; TurnoCerrado si ya cerró."""
    bloqueado = Turno.objects.select_for_update(of=("self",)).select_related("caja").get(pk=turno.pk)
    if not bloqueado.abierto:
        raise TurnoCerrado(f"El turno {bloqueado.folio} ya está cerrado: no cambia.")
    return bloqueado


def guardar_caja(usuario, datos: dict, caja: Caja | None = None) -> Caja:
    """Da de alta o corrige una caja (solo las llaves dadas de CAMPOS_CAJA). Una caja con turno abierto no cambia de almacén
    ni de moneda: el turno vende y cuenta con los de su apertura."""
    with transaction.atomic(using=_db()):
        antes = None
        if caja is None:
            caja = Caja(organizacion=para_alta(usuario))
        else:
            caja = Caja.objects.select_for_update().get(pk=caja.pk)
            antes = foto(caja, CAMPOS_CAJA)
            abierto = consultas.turno_abierto_de(caja)
            cambia = (
                datos.get("almacen", caja.almacen) != caja.almacen or datos.get("moneda", caja.moneda) != caja.moneda
            )
            if abierto is not None and cambia:
                raise ValidationError(
                    f"La caja tiene abierto el turno {abierto}: ciérralo antes de cambiar almacén o moneda."
                )
        for campo, valor in datos.items():
            if campo not in CAMPOS_CAJA:
                raise ValueError(f"guardar_caja no escribe «{campo}».")
            setattr(caja, campo, valor)
        caja.nombre = " ".join((caja.nombre or "").split())
        if not caja.nombre:
            raise ValidationError({"nombre": "Escribe el nombre de la caja."})
        if not caja.almacen_id:
            raise ValidationError({"almacen": "Elige de qué almacén salen sus ventas."})
        if caja.lista_id and caja.lista.moneda != caja.moneda:
            raise ValidationError(
                {"lista": f"La lista «{caja.lista}» es en {caja.lista.moneda} y la caja en {caja.moneda}."}
            )
        caja.save()
        if antes is None:
            registrar(caja, usuario, Evento.CREADO, nota=f"Caja {caja.nombre}.")
        else:
            registrar(caja, usuario, Evento.CAMPO, cambios_entre(antes, caja, CAMPOS_CAJA))
    return caja


def abrir_turno(caja: Caja, usuario, fondo, *, notas: str = "") -> Turno:
    """Abre un turno con su fondo. Una caja tiene a lo más uno abierto, también si dos lo abren a la vez."""
    fondo = _a_decimal(fondo, "fondo")
    if fondo < 0:
        raise ValidationError({"fondo": "El fondo no puede ser negativo."})
    try:
        with transaction.atomic(using=_db()):
            caja = Caja.objects.select_for_update().get(pk=caja.pk)
            if not caja.activa:
                raise ValidationError(f"La caja «{caja}» está inactiva.")
            if (abierto := consultas.turno_abierto_de(caja)) is not None:
                raise ValidationError(f"La caja «{caja}» ya tiene abierto el turno {abierto}.")
            ahora = timezone.now()
            turno = Turno.objects.create(
                folio=siguiente_folio(
                    "POS_SERIE_TURNOS", "turnos_caja", "POS_PREFIJO_TURNOS", "TUR-", timezone.localdate(ahora),
                    caja.organizacion,
                ),
                caja=caja, organizacion=caja.organizacion, fondo=fondo, abierto_el=ahora, abrio=usuario,
                notas=(notas or "").strip(),
            )  # fmt: skip
            registrar(turno, usuario, Evento.CREADO, nota=f"Fondo ${fondo:,.2f}.", datos={"fondo": str(fondo)})
    except IntegrityError:
        raise ValidationError(f"La caja «{caja}» ya tiene un turno abierto.") from None
    return turno


def _revisar_efectivo(turno: Turno, monto: Decimal) -> None:
    linea = consultas.corte_de(turno).linea(calculos.forma_efectivo())
    if monto > linea.esperado:
        raise ValidationError(
            {"monto": f"En la caja debe haber ${linea.esperado:,.2f}: no se pueden sacar ${monto:,.2f}."}
        )


def registrar_movimiento(turno: Turno, usuario, tipo: str, monto, motivo: str, *, clave=None) -> MovimientoCaja:
    """Entrada o retiro de efectivo que no es un cobro, con su motivo. Un retiro no se lleva más efectivo del que debe
    haber. Con `clave` de un movimiento igual ya hecho lo devuelve con `repetido=True`, sin mover nada."""
    if tipo not in TipoMovimiento.values:
        raise ValidationError({"tipo": "Elige entrada o retiro."})
    monto = _a_decimal(monto, "monto")
    if monto <= 0:
        raise ValidationError({"monto": "El monto tiene que ser mayor que cero."})
    motivo = " ".join((motivo or "").split())[:200]
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo del movimiento."})

    def repetido():
        hecho = MovimientoCaja.objects.filter(clave=clave).first() if clave else None
        if hecho is None:
            return None
        if (hecho.turno_id, hecho.tipo, hecho.monto) != (turno.pk, tipo, monto):
            raise ValidationError(OTRO_USO)
        hecho.repetido = True
        return hecho

    try:
        with transaction.atomic(using=_db()):
            if (hecho := repetido()) is not None:
                return hecho
            abierto = _turno_abierto(turno)
            if (hecho := repetido()) is not None:
                return hecho
            if tipo == TipoMovimiento.RETIRO:
                _revisar_efectivo(abierto, monto)
            movimiento = MovimientoCaja.objects.create(
                turno=abierto, organizacion=abierto.organizacion, tipo=tipo, monto=monto, motivo=motivo, clave=clave,
                usuario=usuario,
            )  # fmt: skip
            registrar(
                abierto, usuario, Evento.NOTA, nota=f"{movimiento}: {motivo}", datos={"movimiento": movimiento.pk}
            )
    except IntegrityError:
        if (hecho := repetido()) is not None:
            return hecho
        raise
    return movimiento


def revertir_movimiento(movimiento: MovimientoCaja, usuario, motivo: str) -> MovimientoCaja:
    """Deshace un movimiento con otro del tipo contrario, en su mismo turno y mientras siga abierto."""
    motivo = " ".join((motivo or "").split())[:200]
    if not motivo:
        raise ValidationError({"motivo": "Escribe por qué se revierte."})
    with transaction.atomic(using=_db()):
        turno = _turno_abierto(movimiento.turno)
        if movimiento.revierte_id is not None:
            raise ValidationError("Un reverso no se revierte: registra el movimiento otra vez.")
        if MovimientoCaja.objects.filter(revierte=movimiento).exists():
            raise ValidationError("Ese movimiento ya estaba revertido.")
        contrario = TipoMovimiento.RETIRO if movimiento.tipo == TipoMovimiento.ENTRADA else TipoMovimiento.ENTRADA
        if contrario == TipoMovimiento.RETIRO:
            _revisar_efectivo(turno, movimiento.monto)
        reverso = MovimientoCaja.objects.create(
            turno=turno, organizacion=turno.organizacion, tipo=contrario, monto=movimiento.monto, motivo=motivo,
            revierte=movimiento, usuario=usuario,
        )  # fmt: skip
        registrar(
            turno, usuario, Evento.NOTA, nota=f"Se revirtió «{movimiento}»: {motivo}", datos={"movimiento": reverso.pk}
        )
    return reverso


def _huella(turno, cliente, lineas, recibidos, tipo_cambio) -> str:
    """El contenido del envío: una clave repetida solo cuenta como reintento si pide exactamente lo mismo."""
    texto = json.dumps({
        "turno": turno.pk,
        "cliente": getattr(cliente, "pk", None),
        "tipo_cambio": str(tipo_cambio or ""),
        "lineas": [[linea.producto.pk, f"{Decimal(str(linea.cantidad)).normalize():f}"] for linea in lineas],
        "recibidos": [[r.forma, f"{r.monto:.2f}", r.referencia] for r in recibidos],
    }, sort_keys=True)  # fmt: skip
    return hashlib.sha256(texto.encode()).hexdigest()


def _hecha(clave, huella: str) -> VentaMostrador | None:
    hecha = VentaMostrador.objects.filter(clave=clave).select_related("venta", "turno").first()
    if hecha is None:
        return None
    if hecha.huella != huella:
        raise ValidationError(OTRO_USO)
    hecha.repetida = True
    return hecha


def _limpiar_recibidos(recibidos: list[Recibido]) -> list[Recibido]:
    """Montos en centavos y formas que la caja acepta. Los que vienen en cero son las cajas vacías de la pantalla."""
    aceptadas, salida = calculos.formas(), []
    for r in recibidos:
        if r.forma not in aceptadas:
            raise ValidationError({"cobros": f"La caja no acepta la forma de pago «{r.forma}»."})
        monto = _a_decimal(r.monto, "cobros")
        if monto < 0:
            raise ValidationError({"cobros": "Lo recibido no puede ser negativo."})
        if monto:
            salida.append(Recibido(r.forma, monto, (r.referencia or "").strip()[:100]))
    return salida


def vender(turno: Turno, usuario, lineas: list[Linea], recibidos: list[Recibido], *, clave, cliente=None,
           tipo_cambio=None, notas: str = "") -> VentaMostrador:  # fmt: skip
    """La venta de mostrador completa, todo o nada: la `Venta` (borrador → pedido), su entrega con salida del almacén de la
    caja y un recibo de `pagos` por cada forma de pago. Sale liquidada; el crédito no pasa por la caja.

    Idempotente por `clave` (UUID que manda quien envía): el mismo envío, aunque el turno ya haya cerrado, devuelve la venta
    hecha con `repetida=True` y sin cobrar; la misma clave con otro contenido es un error que no dice de quién es."""
    if not clave:
        raise ValidationError({"clave": "Falta la clave del envío."})
    if not lineas:
        raise ValidationError({"lineas": "Agrega al menos un producto."})
    recibidos = _limpiar_recibidos(recibidos)
    huella = _huella(turno, cliente, lineas, recibidos, tipo_cambio)
    try:
        with transaction.atomic(using=_db()):
            if (hecha := _hecha(clave, huella)) is not None:
                return hecha
            turno = _turno_abierto(turno)
            # Otra vez con el candado: el envío gemelo pudo terminar mientras este esperaba al turno.
            if (hecha := _hecha(clave, huella)) is not None:
                return hecha
            return _vender(turno, usuario, lineas, recibidos, clave, huella, cliente, tipo_cambio, notas)
    except IntegrityError:
        if (hecha := _hecha(clave, huella)) is not None:
            return hecha
        raise


def _vender(turno, usuario, lineas, recibidos, clave, huella, cliente, tipo_cambio, notas) -> VentaMostrador:
    caja = turno.caja
    if not caja.activa:
        raise ValidationError(f"La caja «{caja}» está inactiva: ya no vende. Sí se puede devolver y cerrar su turno.")
    if not caja.almacen.activo:
        raise ValidationError(f"El almacén «{caja.almacen}» está inactivo.")
    previa, _, _ = consultas.previa(caja, lineas, cliente, tipo_cambio)
    reparto = calculos.repartir_cobro(previa.total, recibidos)
    datos = {
        "cliente": previa.cliente, "lista": caja.lista, "moneda": caja.moneda, "tipo_cambio": previa.tipo_cambio,
        "condicion": Condicion.CONTADO, "forma_pago": reparto.principal, "fecha": timezone.localdate(),
        "notas": (notas or "").strip(),
    }  # fmt: skip
    partidas = [ventas.DatosPartida(producto=linea.producto, cantidad=linea.cantidad) for linea in lineas]
    venta = ventas.guardar_borrador(None, usuario, datos, partidas, organizacion=turno.organizacion)
    venta = ventas.aceptar(venta, usuario, f"Venta de mostrador, turno {turno.folio}.", reservar=False)
    ventas.registrar_entrega(
        venta, usuario, {p.pk: p.cantidad for p in venta.partidas.all()}, almacen_id=caja.almacen_id, reservar=False,
        notas=f"Mostrador, turno {turno.folio}.",
    )  # fmt: skip
    hecha = VentaMostrador.objects.create(
        turno=turno, organizacion=turno.organizacion, venta=venta, clave=clave, huella=huella, cambio=reparto.cambio,
        usuario=usuario,
    )  # fmt: skip
    for cobro in reparto.cobros:
        filas = pagos.registrar_cobro(
            venta.cliente, cobro.monto, documentos=[(venta, cobro.monto)], forma_pago=cobro.forma,
            referencia=cobro.referencia, usuario=usuario, moneda=venta.moneda, tipo_cambio=venta.tipo_cambio,
        )  # fmt: skip
        ReciboTurno.objects.create(turno=turno, mostrador=hecha, grupo=filas[0].grupo)
    registrar(turno, usuario, Evento.NOTA, nota=f"Venta {venta}: ${venta.total:,.2f}.", datos={"venta": venta.pk})
    hecha.repetida = False
    return hecha


def _deshacer_venta(hecha: VentaMostrador, usuario, motivo: str) -> None:
    """Lo que toca a ventas e inventario al cancelar o devolver: revierte las entregas y cancela la venta."""
    if hecha.estado != EstadoMostrador.VIGENTE:
        raise ValidationError(f"La venta {hecha} ya estaba {hecha.get_estado_display().lower()}.")
    if hecha.factura:
        raise ValidationError(f"La venta {hecha} ya está en la factura {hecha.factura}: resuélvelo primero ahí.")
    venta = hecha.venta
    if venta.notas_credito.filter(estado=EstadoNota.VIGENTE).exists():
        raise ValidationError(f"La venta {hecha} ya tiene devoluciones parciales: devuelve por partes lo que queda.")
    for entrega in venta.entregas.filter(estado=EstadoEntrega.REGISTRADA).order_by("-numero"):
        ventas.revertir_entrega(entrega, usuario, motivo, reservar=False)
    venta.refresh_from_db()
    if venta.estado != EstadoVenta.CANCELADA:
        ventas.cancelar(venta, usuario, motivo)
    venta.refresh_from_db()


def _marcar(hecha: VentaMostrador, estado: str, turno: Turno, motivo: str) -> None:
    hecha.estado, hecha.deshecha_en, hecha.motivo = estado, turno, motivo
    hecha.save(update_fields=["estado", "deshecha_en", "motivo"])


def _motivo(motivo: str) -> str:
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo."})
    return motivo


def _bloquear_hecha(hecha: VentaMostrador) -> VentaMostrador:
    return VentaMostrador.objects.select_for_update(of=("self",)).select_related("venta", "turno").get(pk=hecha.pk)


def cancelar_venta(hecha: VentaMostrador, usuario, motivo: str) -> VentaMostrador:
    """Deshace una venta dentro del turno abierto donde se hizo: mercancía de vuelta y cada recibo revertido en su misma
    forma de pago, salvo el que `pagos` ya revirtió. En el corte queda en cero. Si su turno ya cerró, TurnoCerrado: se usa
    `devolver_venta`."""
    motivo = _motivo(motivo)
    with transaction.atomic(using=_db()):
        turno = _turno_abierto(hecha.turno)
        hecha = _bloquear_hecha(hecha)
        _deshacer_venta(hecha, usuario, motivo)
        en_efectivo = consultas.cobrado_por_forma(hecha).get(calculos.forma_efectivo(), Decimal("0"))
        if en_efectivo > 0:
            _revisar_efectivo(turno, en_efectivo)
        for grupo in list(hecha.recibos.values_list("grupo", flat=True)):
            if not consultas.recibo_vivo(grupo):
                continue
            filas = pagos.revertir_recibo(grupo, motivo, usuario)
            ReciboTurno.objects.create(turno=turno, mostrador=hecha, grupo=filas[0].grupo)
        _marcar(hecha, EstadoMostrador.CANCELADA, turno, motivo)
        registrar(turno, usuario, Evento.NOTA, nota=f"Se canceló {hecha}: {motivo}", datos={"venta": hecha.venta_id})
    return hecha


def devolver_venta(hecha: VentaMostrador, usuario, motivo: str, *, turno: Turno | None = None,
                   forma_pago: str = "") -> VentaMostrador:  # fmt: skip
    """El cliente regresa toda la venta: mercancía al almacén, venta cancelada y el dinero sale como devolución en el turno
    abierto de la misma caja (`turno`, o el que tenga abierto), aunque la venta sea de un turno ya cerrado, que no cambia.
    Regresa en la forma en que entró, o toda en `forma_pago`; lo que `pagos` ya revirtió no sale otra vez."""
    motivo = _motivo(motivo)
    if forma_pago and forma_pago not in FormaPago.values:
        raise ValidationError({"forma_pago": "Elige una forma de pago del catálogo del SAT."})
    with transaction.atomic(using=_db()):
        destino = turno or consultas.turno_abierto_de(hecha.turno.caja)
        if destino is None:
            raise TurnoCerrado(f"La caja «{hecha.turno.caja}» no tiene turno abierto: abre uno para devolver.")
        destino = _turno_abierto(destino)
        hecha = _bloquear_hecha(hecha)
        if destino.caja_id != hecha.turno.caja_id:
            raise ValidationError("La devolución va en un turno de la misma caja donde se vendió.")
        _deshacer_venta(hecha, usuario, motivo)
        venta = hecha.venta
        cobrado = consultas.cobrado_por_forma(hecha)
        salen = {forma_pago: sum(cobrado.values(), Decimal("0"))} if forma_pago else cobrado
        for forma, monto in salen.items():
            if monto <= 0:
                continue
            if forma == calculos.forma_efectivo():
                _revisar_efectivo(destino, monto)
            filas = pagos.registrar_devolucion(
                venta.cliente, monto, documento=venta, forma_pago=forma, usuario=usuario, moneda=venta.moneda,
                tipo_cambio=venta.tipo_cambio, notas=motivo,
            )  # fmt: skip
            ReciboTurno.objects.create(turno=destino, mostrador=hecha, grupo=filas[0].grupo)
        _marcar(hecha, EstadoMostrador.DEVUELTA, destino, motivo)
        registrar(
            destino, usuario, Evento.NOTA, nota=f"Devolución de {hecha}: {motivo}", datos={"venta": hecha.venta_id}
        )
    return hecha


def devolver_parcial(hecha: VentaMostrador, usuario, cantidades: dict, motivo: str, *, clave, turno: Turno | None = None,
                     forma_pago: str = "", regresan: dict | None = None):  # fmt: skip
    """El cliente regresa una parte de la venta: {pk de partida: cantidad}. Queda una nota de crédito en `ventas`, entra al
    almacén solo lo devuelto y solo si el producto se inventaría, y el dinero sale por `pagos` en el turno abierto de la misma
    caja (`turno`, o el que tenga abierto), aunque la venta sea de un turno ya cerrado, que no cambia.

    Sale lo que la nota deje pagado de más, en la forma en que entró o toda en `forma_pago`: lo que `pagos` ya revirtió no sale
    otra vez. Una venta ya facturada también se puede: la nota lleva la referencia de la factura. `regresan`: lo que vuelve
    al almacén, si no es todo (ver `notas.emitir`). Idempotente por `clave`: el mismo envío, aunque el turno ya haya cerrado,
    devuelve la nota hecha con `repetida=True` y sin mover nada. Devuelve la nota."""
    motivo = _motivo(motivo)
    if not clave:
        raise ValidationError({"clave": "Falta la clave del envío."})
    if forma_pago and forma_pago not in FormaPago.values:
        raise ValidationError({"forma_pago": "Elige una forma de pago del catálogo del SAT."})
    try:
        with transaction.atomic(using=_db()):
            if (ya := notas.hecha(clave, hecha.venta_id, cantidades)) is not None:
                return ya
            destino = turno or consultas.turno_abierto_de(hecha.turno.caja)
            if destino is None:
                raise TurnoCerrado(f"La caja «{hecha.turno.caja}» no tiene turno abierto: abre uno para devolver.")
            destino = _turno_abierto(destino)
            # Otra vez con el candado: el envío gemelo pudo terminar mientras este esperaba al turno.
            if (ya := notas.hecha(clave, hecha.venta_id, cantidades)) is not None:
                return ya
            return _devolver_parte(hecha, destino, usuario, cantidades, motivo, clave, forma_pago, regresan)
    except IntegrityError:
        if (ya := notas.hecha(clave, hecha.venta_id, cantidades)) is not None:
            return ya
        raise


def _devolver_parte(hecha, destino, usuario, cantidades, motivo, clave, forma_pago, regresan):
    hecha = _bloquear_hecha(hecha)
    if destino.caja_id != hecha.turno.caja_id:
        raise ValidationError("La devolución va en un turno de la misma caja donde se vendió.")
    if hecha.estado != EstadoMostrador.VIGENTE:
        raise ValidationError(f"La venta {hecha} ya estaba {hecha.get_estado_display().lower()}.")
    nota = notas.emitir(
        hecha.venta, usuario, cantidades, motivo, clave=clave, regresan=regresan, reservar=False,
        factura_origen=hecha.factura, origen="pos",
    )  # fmt: skip
    if nota.repetida:
        return nota
    venta = nota.venta
    monto = calculos.monto_a_reembolsar(nota.total, saldo_de(venta))
    for forma, parte in calculos.repartir_reembolso(monto, consultas.cobrado_por_forma(hecha), forma_pago):
        if forma == calculos.forma_efectivo():
            _revisar_efectivo(destino, parte)
        filas = pagos.registrar_devolucion(
            venta.cliente, parte, documento=venta, forma_pago=forma, referencia=nota.folio, usuario=usuario,
            moneda=venta.moneda, tipo_cambio=venta.tipo_cambio, notas=motivo,
        )  # fmt: skip
        ReciboTurno.objects.create(turno=destino, mostrador=hecha, grupo=filas[0].grupo)
    if not any(notas.disponible_por_partida(venta).values()):
        _marcar(hecha, EstadoMostrador.DEVUELTA, destino, motivo)
    registrar(
        destino, usuario, Evento.NOTA, nota=f"Devolución parcial de {hecha}, nota {nota}: ${monto:,.2f}. {motivo}",
        datos={"venta": venta.pk, "nota": nota.pk},
    )  # fmt: skip
    return nota


def _recoger_reversos(turno: Turno) -> None:
    """Liga al turno lo que `pagos` le revirtió mientras estuvo abierto. `pagos` no bloquea el turno: lo que confirme después
    de esto ya no entra en el arqueo, y queda como ajuste fuera de turno."""
    ligas = dict(ReciboTurno.objects.filter(turno=turno).values_list("grupo", "mostrador_id"))
    reversos = dict(consultas.reversos_sin_recoger(turno).values_list("grupo", "revierte__grupo"))
    ReciboTurno.objects.bulk_create([
        ReciboTurno(turno=turno, mostrador_id=ligas[original], grupo=grupo) for grupo, original in reversos.items()
    ])  # fmt: skip


def cerrar_turno(turno: Turno, usuario, contado: dict, *, notas: str = "") -> Turno:
    """Cierra con el arqueo {forma: contado}: guarda lo esperado junto a lo contado y el turno ya no cambia. Se exige lo
    contado del efectivo y de toda forma con algo esperado; una forma de más es dinero que sobra y entra como diferencia."""
    errores, limpio = {}, {}
    for forma, valor in contado.items():
        if valor in (None, ""):
            continue
        try:
            limpio[forma] = _a_decimal(valor, f"contado_{forma}")
            if limpio[forma] < 0:
                errores[f"contado_{forma}"] = ["Lo contado no puede ser negativo."]
        except ValidationError as error:
            errores.update(error.message_dict)
    if errores:
        raise ValidationError(errores)
    with transaction.atomic(using=_db()):
        turno = _turno_abierto(turno)
        _recoger_reversos(turno)
        corte = consultas.corte_de(turno, limpio, solo_recibos=True)
        efectivo = calculos.forma_efectivo()
        faltan = {
            f"contado_{linea.forma}": f"Escribe lo contado de {consultas.nombre_forma(linea.forma)}."
            for linea in corte.lineas
            if linea.contado is None and (linea.esperado or linea.forma == efectivo)
        }
        if faltan:
            raise ValidationError(faltan)
        ArqueoForma.objects.bulk_create([
            ArqueoForma(turno=turno, forma_pago=linea.forma, esperado=linea.esperado,
                        contado=linea.contado or Decimal("0"))
            for linea in corte.lineas
        ])  # fmt: skip
        antes = foto(turno, ["estado"])
        turno.estado, turno.cerrado_el, turno.cerro = EstadoTurno.CERRADO, timezone.now(), usuario
        turno.notas = "\n".join(t for t in (turno.notas, (notas or "").strip()) if t)
        turno.save(update_fields=["estado", "cerrado_el", "cerro", "notas"])
        registrar(
            turno, usuario, Evento.ESTADO, cambios_entre(antes, turno, ["estado"]),
            f"Esperado ${corte.esperado:,.2f}, contado ${corte.contado or 0:,.2f}.", estado="estado",
            datos={"esperado": str(corte.esperado), "diferencia": str(corte.diferencia or 0)},
        )  # fmt: skip
    return turno


def marcar_facturadas(mostradores, usuario, factura: str) -> int:
    """Anota la referencia de la factura en ventas vigentes sin factura, todo o nada: lo que necesita quien timbre una
    factura global para no incluirlas otra vez. Aquí no se genera ningún CFDI. Devuelve cuántas quedaron."""
    factura = (factura or "").strip()[:80]
    if not factura:
        raise ValidationError({"factura": "Escribe la referencia de la factura."})
    with transaction.atomic(using=_db()):
        filas = list(VentaMostrador.objects.select_for_update(of=("self",)).filter(pk__in=[m.pk for m in mostradores]))
        for fila in filas:
            if fila.estado != EstadoMostrador.VIGENTE:
                raise ValidationError(f"La venta {fila} está {fila.get_estado_display().lower()}.")
            if fila.factura:
                raise ValidationError(f"La venta {fila} ya está en la factura {fila.factura}.")
            fila.factura = factura
        VentaMostrador.objects.bulk_update(filas, ["factura"])
        for fila in filas:
            registrar(fila, usuario, Evento.NOTA, nota=f"Factura {factura}.", datos={"factura": factura})
    return len(filas)
