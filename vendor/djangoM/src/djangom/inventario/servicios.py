"""La única forma de mover inventario, y la API que ventas y compras llaman.

    from djangom.inventario import servicios as inventario
    with transaction.atomic():                                   # la transacción del pedido
        inventario.reservar(producto, None, 3, referencia=pedido, usuario=u)       # None: el almacén por defecto
        inventario.salida(producto, None, 3, referencia=pedido, usuario=u)         # consume lo que el pedido apartó
    inventario.entrada(producto, almacen, 10, Decimal("12.50"), referencia=compra, usuario=u)
    inventario.revertir(movimiento, u, "Se capturó dos veces")
    inventario.disponible(producto)                              # existencia − apartado, en todos los almacenes

Reglas:
- Todo es atómico (en la base de escritura del router) y queda en djangom.auditoria. Cada movimiento toma su folio de
  la serie DJANGOM["INVENTARIO_SERIE_MOVIMIENTOS"] («inventario», INV-000001 si nadie la configuró) en la misma
  transacción; cada conteo, de INVENTARIO_SERIE_CONTEOS («conteos_inventario», CF-0001).
- La existencia de cada producto y almacén se bloquea (`select_for_update`) antes de revisarla y se escribe en la
  transacción que inserta el movimiento. Dos salidas de la última pieza: la segunda espera a la primera, ve cero y
  falla con SinExistencia. En SQLite quien serializa es el candado de escritura (transaction_mode IMMEDIATE, como
  pide djangom.folios).
- Orden de candados, el mismo en todo camino (en Postgres, otro orden entre dos transacciones es un deadlock): primero
  el documento que se toca (el conteo, el movimiento que se revierte), luego las existencias en orden de
  (producto_id, almacen_id), luego las reservas de esas existencias y al final el consecutivo del folio (la fila de
  djangom.folios de la serie de movimientos, que queda bloqueada hasta el commit). Una reserva solo se bloquea teniendo
  ya bloqueada su existencia. Una transacción con varios movimientos bloquea todas sus existencias antes del primero
  con `bloquear_existencias` (aplicar_conteo, las salidas de una entrega, las entradas de una recepción): si no,
  espera la del siguiente producto teniendo ya el consecutivo. Ventas y compras recorren sus partidas por producto_id.
- Sin existencias negativas salvo DJANGOM["INVENTARIO_PERMITIR_NEGATIVO"] = True. Una salida o un traspaso no pueden
  tomar lo apartado para otros documentos; un ajuste o un reverso solo miran la existencia (corrigen lo que hay).
- El costo promedio y el costo de cada movimiento: `djangom.inventario.costo`.
- Nada se corrige editando: `revertir` agrega el movimiento contrario. `recalcular_existencias` reconstruye el saldo
  desde el libro y dice si el saldo guardado difiere (no debería nunca).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import reduce
from operator import or_

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.db.models import (
    Case,
    Count,
    DecimalField,
    Exists,
    ExpressionWrapper,
    F,
    OuterRef,
    Q,
    Sum,
    Value,
    When,
    Window,
)
from django.utils import timezone

from djangom import conf
from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.auditoria.bitacora import clave, nuevo_registro
from djangom.auditoria.models import Registro
from djangom.candados import bloquear
from djangom.catalogo.models import Producto, descendientes
from djangom.folios.models import Consecutivo, Serie
from djangom.folios.servicios import SerieDesconocida, fijar_ultimo, siguiente
from djangom.formato import decimal_de

from . import costo as reglas
from .models import Almacen, Conteo, ConteoPartida, EstadoConteo, Existencia, Movimiento, Reserva, Tipo

CERO = Decimal("0")
CUATRO = Decimal("0.0001")


class _Cantidad(DecimalField):
    """Una suma de cantidades leída a 4 decimales, como las columnas: SQLite la devuelve sin escala (15, 7.5) o
    como flotante, y Postgres con la escala de la columna. `cero_simple`: un cero sale Decimal("0"), como el
    max(neto, CERO) con que el kardex calculaba lo que entra y sale."""

    def __init__(self, *args, cero_simple: bool = False, **kwargs):
        self.cero_simple = cero_simple
        super().__init__(*args, max_digits=28, decimal_places=4, **kwargs)

    def from_db_value(self, value, expression, connection):
        if value is None:
            return None
        valor = Decimal(value).quantize(CUATRO)
        return CERO if self.cero_simple and not valor else valor


SALDO = _Cantidad()  # una suma de cantidades puede pasar de max_digits=14
MAXIMO = Decimal("9999999999.9999")  # lo que cabe en max_digits=14 con 4 decimales
SERIES = {
    "movimientos": ("INVENTARIO_SERIE_MOVIMIENTOS", "inventario", {"prefijo": "INV-", "formato": "{prefijo}{numero}", "relleno": 6}),
    "conteos": ("INVENTARIO_SERIE_CONTEOS", "conteos_inventario", {"prefijo": "CF-", "formato": "{prefijo}{numero}", "relleno": 4}),
}  # fmt: skip
CAMPOS_ALMACEN = ["nombre", "clave", "activo", "por_defecto", "notas"]
CAMPOS_EXISTENCIA = ["cantidad", "costo_promedio", "reservado"]
CAMPOS_MOVIMIENTO = ["tipo", "producto", "origen", "destino", "cantidad", "costo_unitario"]


class SinExistencia(ValidationError):
    """No alcanza: el movimiento o la reserva dejaría la existencia (o lo disponible) bajo cero."""


def _db() -> str:
    return router.db_for_write(Movimiento)


def permitir_negativo() -> bool:
    return bool(conf.ajuste("INVENTARIO_PERMITIR_NEGATIVO", False))


def n(valor: Decimal) -> str:
    """Una cantidad sin ceros de más, para los mensajes: «3», «2.5», «-1.25»."""
    texto = f"{valor.normalize():f}"
    return "0" if texto in ("-0", "0") else texto


def a_cantidad(valor, nombre: str = "La cantidad", *, positiva: bool = True) -> Decimal:
    """Un número de hasta 4 decimales; con `positiva`, mayor que cero. ValidationError con `nombre` si no lo es."""
    numero = decimal_de(valor, 4, nombre, maximo=MAXIMO, miles=True)
    if positiva and numero <= 0:
        raise ValidationError(f"{nombre} tiene que ser mayor que cero.")
    return numero


def a_costo(valor, nombre: str = "El costo unitario") -> Decimal:
    numero = a_cantidad(valor, nombre, positiva=False)
    if numero < 0:
        raise ValidationError(f"{nombre} no puede ser negativo.")
    return numero


def _usuario(usuario):
    """request.user anónimo cuenta como sin usuario."""
    return usuario if usuario is not None and getattr(usuario, "is_authenticated", False) else None


def _referencia(objeto) -> dict:
    if objeto is None:
        return {}
    return {
        "referencia_tipo": ContentType.objects.get_for_model(objeto),
        "referencia_id": clave(objeto),
        "referencia_texto": str(objeto)[:200],
    }


def _de_la_referencia(objeto) -> dict:
    return {"referencia_tipo": ContentType.objects.get_for_model(objeto), "referencia_id": clave(objeto)}


# Los modelos cuyos movimientos revierte su propio módulo (la recepción de una compra, la entrega de una venta): revertir
# solo el movimiento dejaría el documento registrado sin sus piezas. Llave: label del modelo en minúsculas.
DOCUMENTOS: dict[str, Callable] = {}


def registrar_documento(modelo, aviso: Callable) -> None:
    """Declara (en el ready() del módulo dueño) que los movimientos con `modelo` de referencia se revierten desde su
    documento. `aviso(movimiento)` sigue al folio en el mensaje: «es de la recepción 1 de OC-0001: revierte la
    recepción desde compras.»"""
    DOCUMENTOS[modelo._meta.label_lower] = aviso


def documento_que_revierte(movimiento: Movimiento) -> str:
    """El aviso si el movimiento lo revierte el módulo de su documento; "" si se revierte desde inventario."""
    if movimiento.referencia_tipo_id is None:
        return ""
    tipo = ContentType.objects.get_for_id(movimiento.referencia_tipo_id)
    aviso = DOCUMENTOS.get(f"{tipo.app_label}.{tipo.model}")
    return aviso(movimiento) if aviso is not None else ""


def _folio(cual: str, fecha) -> str:
    llave, defecto, config = SERIES[cual]
    serie = conf.ajuste(llave, defecto)
    try:
        return siguiente(serie, fecha=fecha)
    except SerieDesconocida:
        # Sin configurar, la serie se crea con su formato por defecto; el proyecto la cambia en FOLIOS_SERIES antes del
        # primer movimiento o en la base después.
        Serie.objects.get_or_create(clave=serie, defaults=config)
        return siguiente(serie, fecha=fecha)


def _folios(cual: str, fecha, cuantos: int) -> list[str]:
    """`cuantos` folios seguidos de la serie, con el consecutivo bloqueado una vez y no uno por movimiento: el primero
    con siguiente() (que crea la serie si falta) y el resto apartado con fijar_ultimo, en la misma transacción."""
    if cuantos <= 0:
        return []
    primero = _folio(cual, fecha)
    if cuantos == 1:
        return [primero]
    db = router.db_for_write(Consecutivo)
    serie = Serie.objects.using(db).get(clave=conf.ajuste(SERIES[cual][0], SERIES[cual][1]))
    dia = timezone.localdate(fecha)
    ultimo = Consecutivo.objects.using(db).get(serie=serie, periodo=serie.periodo_de(dia)).ultimo
    fijar_ultimo(serie.clave, ultimo + cuantos - 1, fecha=fecha, using=db)
    return [primero, *(serie.formatear(numero, dia) for numero in range(ultimo + 1, ultimo + cuantos))]


def almacen_por_defecto() -> Almacen:
    """El marcado por defecto; si no hay y solo hay un almacén activo, ése. ValidationError si no se puede decidir."""
    almacen = Almacen.objects.filter(por_defecto=True, activo=True).first()
    if almacen is not None:
        return almacen
    activos = list(Almacen.objects.filter(activo=True)[:2])
    if len(activos) == 1:
        return activos[0]
    raise ValidationError("No hay almacén por defecto: marca uno en Almacenes o di en cuál.")


def _validar_producto(producto: Producto) -> None:
    if not producto.inventariable:
        raise ValidationError(f"«{producto}» no lleva inventario: en el catálogo no es inventariable.")


def _bloquear(producto: Producto, almacenes) -> dict[int, Existencia]:
    """Las existencias del producto en esos almacenes, creadas si faltan y bloqueadas, siempre en orden de pk (dos
    traspasos en sentidos contrarios no se esperan uno al otro para siempre)."""
    bloqueadas = {}
    for almacen in sorted(almacenes, key=lambda a: a.pk):
        existencia = Existencia.objects.select_for_update().get_or_create(producto=producto, almacen=almacen)[0]
        existencia.almacen = almacen
        bloqueadas[almacen.pk] = existencia
    return bloqueadas


def bloquear_existencias(pares) -> dict[tuple[int, int], Existencia]:
    """Bloquea (y crea si faltan) las existencias de [(producto, almacén o None: el por defecto)] en orden de
    (producto_id, almacen_id), y las devuelve por esa llave. Una transacción que va a hacer varios movimientos la llama
    antes del primero: el primero toma el consecutivo del folio y lo tiene hasta el commit, y esperar con él la
    existencia del siguiente producto cruza con un movimiento de ese producto (deadlock en Postgres). Dentro de la
    transacción del documento. Una consulta por par, a propósito: así el orden de candados es el de la lista."""
    pares = list(pares)
    defecto = almacen_por_defecto() if any(almacen is None for _, almacen in pares) else None
    bloqueadas = {}
    with transaction.atomic(using=_db()):
        for producto_id, almacen_id in sorted({(p.pk, (a or defecto).pk) for p, a in pares}):
            bloqueadas[(producto_id, almacen_id)] = Existencia.objects.select_for_update().get_or_create(
                producto_id=producto_id, almacen_id=almacen_id
            )[0]
    return bloqueadas


def _costo_de_salida(existencia: Existencia, producto: Producto) -> Decimal:
    """El promedio del almacén; si no tiene existencia ni promedio, la referencia del catálogo o cero (costo.py)."""
    if existencia.cantidad > 0 or existencia.costo_promedio > 0:
        return existencia.costo_promedio
    return reglas.redondear(producto.costo or CERO)


def _guardar_saldo(existencia: Existencia, saldo: reglas.Saldo) -> None:
    existencia.cantidad, existencia.costo_promedio = saldo.cantidad, saldo.promedio
    existencia.save(update_fields=["cantidad", "costo_promedio", "reservado", "actualizado"])


def _revisar_alcance(existencia: Existencia, producto, cantidad: Decimal, exigir: str, propias: Decimal) -> None:
    if permitir_negativo():
        return
    almacen = existencia.almacen
    if exigir == "existencia":
        if cantidad > existencia.cantidad:
            raise SinExistencia(
                f"No alcanza: de {producto.codigo} hay {n(existencia.cantidad)} en {almacen} y se quieren sacar "
                f"{n(cantidad)}."
            )
        return
    ajeno = existencia.reservado - propias
    libre = existencia.cantidad - ajeno
    if cantidad > libre:
        detalle = (
            f" ({n(existencia.cantidad)} en existencia, {n(ajeno)} apartadas para otros documentos)" if ajeno else ""
        )
        raise SinExistencia(
            f"No alcanza: de {producto.codigo} hay {n(max(libre, CERO))} disponibles en {almacen}{detalle} y se piden "
            f"{n(cantidad)}."
        )


def _descontar_reservas(existencia: Existencia, reservas, cantidad: Decimal, usuario, motivo: str) -> None:
    """Baja de las reservas (en orden) hasta `cantidad`; deja `existencia.reservado` al día sin guardarla."""
    for reserva in reservas:
        if cantidad <= 0:
            break
        toma = min(cantidad, reserva.cantidad)
        cantidad -= toma
        antes = reserva.cantidad
        reserva.cantidad -= toma
        existencia.reservado = max(existencia.reservado - toma, CERO)
        cambios = {"cantidad": [n(antes), n(reserva.cantidad)]}
        if reserva.cantidad == 0:
            reserva.activa, reserva.cerrada = False, timezone.now()
            cambios["activa"] = [True, False]
        reserva.save(update_fields=["cantidad", "activa", "cerrada"])
        registrar(
            reserva, usuario, Evento.ESTADO if not reserva.activa else Evento.CAMPO, cambios, motivo, estado="activa"
        )


def _mover(tipo, producto, cantidad, *, origen=None, destino=None, costo=None, ref=None, usuario=None, motivo="",
           revierte=None, exigir="disponible") -> Movimiento:  # fmt: skip
    """Inserta el movimiento y mueve las existencias de origen y destino en la misma transacción.

    `costo` None: el de salida de origen o, en un ajuste que suma, el promedio de destino. `ref`: los campos de la
    referencia ya armados. `exigir`: «disponible» (salida, traspaso: no toma lo apartado para otros) o «existencia».
    """
    usuario = _usuario(usuario)
    ref = ref or {}
    motivo = (motivo or "").strip()[:200]
    with transaction.atomic(using=_db()):
        if revierte is None:
            _validar_producto(producto)
            if destino is not None and not destino.activo:
                raise ValidationError(f"El almacén «{destino}» está inactivo: no recibe entradas.")
        existencias = _bloquear(producto, [a for a in (origen, destino) if a is not None])
        salida = existencias.get(origen.pk) if origen is not None else None
        llegada = existencias.get(destino.pk) if destino is not None else None
        reservas = []
        if salida is not None:
            if exigir == "disponible" and ref.get("referencia_tipo") is not None:
                reservas = list(
                    Reserva.objects.select_for_update()
                    .filter(producto=producto, almacen=origen, activa=True, **{k: ref[k] for k in ("referencia_tipo", "referencia_id")})
                    .order_by("pk")
                )  # fmt: skip
            _revisar_alcance(salida, producto, cantidad, exigir, sum((r.cantidad for r in reservas), CERO))
            if costo is None:
                costo = _costo_de_salida(salida, producto)
        if costo is None:
            costo = _costo_de_salida(llegada, producto)
        ahora = timezone.now()
        movimiento = Movimiento(
            folio=_folio("movimientos", ahora), tipo=tipo, producto=producto, origen=origen, destino=destino,
            cantidad=cantidad, costo_unitario=costo, fecha=ahora, motivo=motivo, usuario=usuario, revierte=revierte,
            **ref,
        )  # fmt: skip
        movimiento.save()
        if salida is not None:
            _descontar_reservas(salida, reservas, cantidad, usuario, f"Salida {movimiento.folio}")
            _guardar_saldo(salida, reglas.salir(_saldo(salida), cantidad, costo))
        if llegada is not None:
            _guardar_saldo(llegada, reglas.entrar(_saldo(llegada), cantidad, costo))
        cambios = cambios_entre(dict.fromkeys(CAMPOS_MOVIMIENTO), movimiento, CAMPOS_MOVIMIENTO, modelo=Movimiento)
        datos = {"producto": producto.pk, **({"revierte": revierte.folio} if revierte else {})}
        registrar(movimiento, usuario, Evento.CREADO, cambios, motivo, datos=datos)
    return movimiento


def _saldo(existencia: Existencia) -> reglas.Saldo:
    return reglas.Saldo(existencia.cantidad, existencia.costo_promedio)


def entrada(producto, almacen, cantidad, costo, *, referencia=None, usuario=None, motivo="") -> Movimiento:
    """Entran `cantidad` piezas a `almacen` (None: el por defecto) a `costo` unitario (el de la compra; puede ser 0)."""
    cantidad, costo = a_cantidad(cantidad), a_costo(costo)
    return _mover(
        Tipo.ENTRADA, producto, cantidad, destino=almacen or almacen_por_defecto(), costo=costo,
        ref=_referencia(referencia), usuario=usuario, motivo=motivo,
    )  # fmt: skip


def salida(producto, almacen, cantidad, *, referencia=None, usuario=None, motivo="") -> Movimiento:
    """Salen `cantidad` piezas de `almacen` (None: el por defecto) al costo promedio. Con `referencia`, consume lo
    que ese documento tenía apartado ahí (y puede usarlo: lo apartado para él no le estorba)."""
    return _mover(
        Tipo.SALIDA, producto, a_cantidad(cantidad), origen=almacen or almacen_por_defecto(),
        ref=_referencia(referencia), usuario=usuario, motivo=motivo,
    )  # fmt: skip


def traspaso(producto, origen, destino, cantidad, *, referencia=None, usuario=None, motivo="") -> Movimiento:
    """Pasan `cantidad` piezas de `origen` a `destino` al promedio de origen (que entra al promedio de destino)."""
    if origen is None or destino is None or origen.pk == destino.pk:
        raise ValidationError("Un traspaso va de un almacén a otro distinto.")
    return _mover(
        Tipo.TRASPASO, producto, a_cantidad(cantidad), origen=origen, destino=destino, ref=_referencia(referencia),
        usuario=usuario, motivo=motivo,
    )  # fmt: skip


def ajuste(producto, almacen, cantidad, *, costo=None, referencia=None, usuario=None, motivo="") -> Movimiento:
    """Corrige la existencia de `almacen` en `cantidad` con signo (positiva suma, negativa resta). Lo que suma entra a
    `costo` o, sin él, al promedio; lo que resta sale al promedio (`costo` se ignora)."""
    cantidad = a_cantidad(cantidad, positiva=False)
    if cantidad == 0:
        raise ValidationError("Un ajuste de cero no mueve nada.")
    almacen = almacen or almacen_por_defecto()
    comun = {"ref": _referencia(referencia), "usuario": usuario, "motivo": motivo, "exigir": "existencia"}
    if cantidad > 0:
        costo = None if costo in (None, "") else a_costo(costo)
        return _mover(Tipo.AJUSTE, producto, cantidad, destino=almacen, costo=costo, **comun)
    return _mover(Tipo.AJUSTE, producto, -cantidad, origen=almacen, **comun)


def revertir(movimiento: Movimiento, usuario=None, motivo: str = "", *, desde_documento: bool = False) -> Movimiento:
    """Agrega el movimiento contrario (mismo tipo, origen y destino cambiados, mismo costo y referencia) y lo devuelve.

    Cada movimiento se revierte una vez; un reverso no se revierte (se registra el movimiento de nuevo). Revertir una
    entrada cuyas piezas ya salieron falla con SinExistencia, salvo con existencias negativas permitidas. Un movimiento
    de un documento registrado (`registrar_documento`) solo lo revierte su módulo, que pasa `desde_documento=True`.
    """
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError("Escribe por qué se revierte el movimiento.")
    with transaction.atomic(using=_db()):
        original = (
            Movimiento.objects.select_for_update(of=("self",))
            .select_related("producto", "origen", "destino")
            .get(pk=movimiento.pk)
        )
        if original.revierte_id is not None:
            raise ValidationError(
                f"{original.folio} ya es un reverso: para deshacerlo, registra el movimiento original otra vez."
            )
        ya = Movimiento.objects.filter(revierte=original).first()
        if ya is not None:
            raise ValidationError(f"{original.folio} ya se revirtió con {ya.folio}.")
        if not desde_documento and (aviso := documento_que_revierte(original)):
            raise ValidationError(f"{original.folio} {aviso}")
        ref = {
            "referencia_tipo": original.referencia_tipo, "referencia_id": original.referencia_id,
            "referencia_texto": original.referencia_texto,
        }  # fmt: skip
        reverso = _mover(
            original.tipo, original.producto, original.cantidad, origen=original.destino, destino=original.origen,
            costo=original.costo_unitario, ref=ref, usuario=usuario, motivo=motivo, revierte=original,
            exigir="existencia",
        )  # fmt: skip
        registrar(original, _usuario(usuario), Evento.NOTA, nota=f"Revertido con {reverso.folio}: {motivo}")
    return reverso


# Reservas


def reservar(producto, almacen, cantidad, *, referencia, usuario=None) -> Reserva:
    """Aparta `cantidad` en `almacen` (None: el por defecto) para el documento `referencia`. Siempre exige lo
    disponible, aun con existencias negativas permitidas: apartar lo que no hay no aparta nada."""
    if referencia is None:
        raise ValueError("Una reserva es para un documento: pasa `referencia`.")
    cantidad = a_cantidad(cantidad)
    almacen = almacen or almacen_por_defecto()
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        _validar_producto(producto)
        existencia = _bloquear(producto, [almacen])[almacen.pk]
        if cantidad > existencia.disponible:
            raise SinExistencia(
                f"No alcanza para apartar: de {producto.codigo} hay {n(max(existencia.disponible, CERO))} disponibles "
                f"en {almacen} y se quieren apartar {n(cantidad)}."
            )
        existencia.reservado += cantidad
        existencia.save(update_fields=["reservado", "actualizado"])
        reserva = Reserva.objects.create(
            producto=producto, almacen=almacen, cantidad=cantidad, usuario=usuario, **_referencia(referencia)
        )
        registrar(reserva, usuario, Evento.CREADO, {"cantidad": [None, n(cantidad)]}, datos={"producto": producto.pk})
    return reserva


def liberar(referencia, *, cantidad=None, usuario=None, motivo: str = "Liberada") -> Decimal:
    """Cierra todo lo que `referencia` tenía apartado (un pedido cancelado o ya surtido) y devuelve cuánto liberó.

    Con una `Reserva` en vez del documento libera solo ésa: entera, o `cantidad` de ella (sigue activa con lo que
    quede). Liberar más de lo que aparta es ValidationError: ni la reserva ni lo apartado quedan negativos."""
    usuario = _usuario(usuario)
    if isinstance(referencia, Reserva):
        return _liberar_reserva(referencia, cantidad, usuario, motivo)
    if cantidad is not None:
        raise ValueError("Liberar una cantidad es de una reserva: pasa la Reserva, no el documento.")
    total = CERO
    with transaction.atomic(using=_db()):
        # Existencias antes que reservas, como _mover: bloquear primero las reservas trababa a liberar con una salida
        # del mismo documento. Una reserva de otra existencia que aparezca después de leer los pares queda para la
        # siguiente liberación, como si se hubiera creado después de ésta.
        filtro = {"activa": True, **_de_la_referencia(referencia)}
        pares = sorted(set(Reserva.objects.filter(**filtro).values_list("producto_id", "almacen_id")))
        existencias = {
            par: Existencia.objects.select_for_update().get_or_create(producto_id=par[0], almacen_id=par[1])[0]
            for par in pares
        }
        if not existencias:
            return total
        de_los_pares = reduce(or_, (Q(producto_id=p, almacen_id=a) for p, a in pares))
        reservas = (
            Reserva.objects.select_for_update()
            .filter(de_los_pares, **filtro)
            .order_by("producto_id", "almacen_id", "pk")
        )
        for reserva in reservas:
            existencia = existencias[(reserva.producto_id, reserva.almacen_id)]
            total += reserva.cantidad
            _descontar_reservas(existencia, [reserva], reserva.cantidad, usuario, motivo)
            existencia.save(update_fields=["reservado", "actualizado"])
    return total


def _liberar_reserva(reserva: Reserva, cantidad, usuario, motivo: str) -> Decimal:
    cantidad = None if cantidad is None else a_cantidad(cantidad, "La cantidad a liberar")
    with transaction.atomic(using=_db()):
        # El orden de candados del módulo: la existencia antes que su reserva.
        existencia = bloquear(Existencia.objects.all()).get(
            producto_id=reserva.producto_id, almacen_id=reserva.almacen_id
        )
        reserva = bloquear(Reserva.objects.all()).get(pk=reserva.pk)
        if not reserva.activa:
            if cantidad is None:
                return CERO
            raise ValidationError("La reserva ya está cerrada: no aparta nada que liberar.")
        cantidad = reserva.cantidad if cantidad is None else cantidad
        if cantidad > reserva.cantidad:
            raise ValidationError(f"La reserva aparta {n(reserva.cantidad)}; no se pueden liberar {n(cantidad)}.")
        _descontar_reservas(existencia, [reserva], cantidad, usuario, motivo)
        existencia.save(update_fields=["reservado", "actualizado"])
    return cantidad


# Consultas


def existencia(producto, almacen=None) -> Decimal:
    """Lo que hay del producto en `almacen`, o en todos."""
    qs = Existencia.objects.filter(producto=producto)
    if almacen is not None:
        qs = qs.filter(almacen=almacen)
    return qs.aggregate(total=Sum("cantidad"))["total"] or CERO


def disponible(producto, almacen=None) -> Decimal:
    """Existencia − apartado, en `almacen` o en todos."""
    qs = Existencia.objects.filter(producto=producto)
    if almacen is not None:
        qs = qs.filter(almacen=almacen)
    return qs.aggregate(total=Sum(F("cantidad") - F("reservado")))["total"] or CERO


def _inicio(dia) -> datetime:
    return timezone.make_aware(datetime.combine(dia, time.min))


def _en(almacen_id) -> tuple[Q, Q]:
    """(entra, sale) de un almacén, o del total si no se da (un traspaso entra y sale: no cambia el total)."""
    if almacen_id is None:
        return Q(destino__isnull=False), Q(origen__isnull=False)
    return Q(destino_id=almacen_id), Q(origen_id=almacen_id)


@dataclass
class Kardex:
    """El kardex de un periodo: `movimientos` es un queryset (se pagina o se corta sin leer el periodo entero) y cada
    movimiento trae `entra`, `sale`, `saldo` (el corrido) y `revertido`, calculados en la base."""

    inicial: Decimal
    final: Decimal
    cantidad: int  # movimientos en el periodo
    movimientos: object


def kardex_del_periodo(producto, almacen=None, desde=None, hasta=None) -> Kardex:
    """El kardex del producto en `almacen` (o en todos) entre dos fechas incluidas, con tres consultas fijas: los
    saldos y el conteo en un agregado, y los renglones (o la página) con el saldo corrido como Window(Sum).

    Orden: el periodo se corta por `fecha` y dentro de él manda el del libro (pk), el mismo con que se rehace el saldo
    (saldos_del_libro). Un movimiento con fecha anterior a `desde` cuenta en el saldo inicial aunque su pk sea mayor que
    la de un renglón del periodo; así el saldo final es siempre inicial + lo del periodo, y el del último renglón."""
    almacen_id = almacen.pk if almacen is not None else None
    entra, sale = _en(almacen_id)
    base = Movimiento.objects.filter(producto=producto).filter(entra | sale).order_by()
    mas = Case(When(entra, then=F("cantidad")), default=Value(CERO), output_field=_Cantidad(cero_simple=True))
    menos = Case(When(sale, then=F("cantidad")), default=Value(CERO), output_field=_Cantidad(cero_simple=True))
    neto = ExpressionWrapper(mas - menos, output_field=SALDO)
    en_periodo = Q()
    if desde is not None:
        en_periodo &= Q(fecha__gte=_inicio(desde))
    if hasta is not None:
        en_periodo &= Q(fecha__lt=_inicio(hasta + timedelta(days=1)))
    sumas = base.aggregate(
        dm_periodo=Sum(neto, filter=en_periodo) if en_periodo else Sum(neto),
        dm_cantidad=Count("pk", filter=en_periodo) if en_periodo else Count("pk"),
        **({"dm_antes": Sum(neto, filter=Q(fecha__lt=_inicio(desde)))} if desde is not None else {}),
    )
    inicial = sumas.get("dm_antes") or CERO
    corrido = Window(Sum(neto), order_by=F("pk").asc())
    movimientos = (
        base.filter(en_periodo)
        .select_related("origen", "destino", "usuario", "revierte")
        .annotate(
            entra=mas,
            sale=menos,
            saldo=ExpressionWrapper(Value(inicial, output_field=SALDO) + corrido, output_field=SALDO),
            revertido=Exists(Movimiento.objects.filter(revierte=OuterRef("pk"))),
        )
        .order_by("pk")
    )
    final = (inicial + sumas["dm_periodo"]).quantize(CUATRO) if sumas["dm_cantidad"] else inicial
    return Kardex(inicial, final, sumas["dm_cantidad"], movimientos)


def kardex(producto, almacen=None, desde=None, hasta=None) -> tuple[Decimal, list[Movimiento]]:
    """(saldo al empezar, movimientos) del producto en `almacen` (o en todos) entre dos fechas incluidas. Cada
    movimiento trae `entra`, `sale` y `saldo` (el corrido); el orden es el del libro (ver kardex_del_periodo). Lee
    el periodo entero: una pantalla pagina `kardex_del_periodo(...).movimientos`."""
    k = kardex_del_periodo(producto, almacen, desde, hasta)
    return k.inicial, list(k.movimientos)


# Recalcular


@dataclass(frozen=True)
class Diferencia:
    producto_id: int
    almacen_id: int
    campo: str
    guardado: Decimal
    esperado: Decimal

    def __str__(self) -> str:
        return (
            f"Producto {self.producto_id}, almacén {self.almacen_id}: {self.campo} guardado {n(self.guardado)}, "
            f"el libro da {n(self.esperado)}"
        )


def saldos_del_libro(productos=None, *, hasta=None, almacen=None) -> dict[tuple[int, int], reglas.Saldo]:
    """{(producto, almacén): Saldo} rehaciendo el libro en su orden con las reglas de costo.py; de todos los
    productos o solo de los pks de `productos`. Con `hasta` (datetime), solo los movimientos anteriores: el orden del
    libro es el de su fecha, porque no se registran movimientos atrasados. Con `almacen`, solo los saldos de ése (el
    costo de cada movimiento ya está en el renglón: el promedio de un almacén no depende de los otros)."""
    saldos: dict = {}
    filas = Movimiento.objects.order_by("pk")
    if productos is not None:
        filas = filas.filter(producto_id__in=productos)
    if hasta is not None:
        filas = filas.filter(fecha__lt=hasta)
    if almacen is not None:
        filas = filas.filter(Q(origen=almacen) | Q(destino=almacen))
    filas = filas.values_list("producto_id", "origen_id", "destino_id", "cantidad", "costo_unitario")
    solo = None if almacen is None else almacen.pk
    for producto_id, origen_id, destino_id, cantidad, costo in filas.iterator():
        if origen_id is not None and solo in (None, origen_id):
            llave = (producto_id, origen_id)
            saldos[llave] = reglas.salir(saldos.get(llave, reglas.Saldo()), cantidad, costo)
        if destino_id is not None and solo in (None, destino_id):
            llave = (producto_id, destino_id)
            saldos[llave] = reglas.entrar(saldos.get(llave, reglas.Saldo()), cantidad, costo)
    return saldos


@dataclass(frozen=True)
class Valuacion:
    existencia: Decimal
    costo_unitario: Decimal | None  # None si la existencia suma cero (p. ej. +5 en un almacén y −5 en otro)
    costo_total: Decimal


def valuar(corte=None, almacen=None, productos=None) -> dict[int, Valuacion]:
    """{pk de producto: existencia, costo unitario y costo total}: lo que vale el inventario, con costo promedio
    ponderado móvil almacén por almacén. El total es la suma de cada almacén (existencia × su promedio) a centavos; el
    unitario, esa suma sin redondear entre la existencia, a 4 decimales. Solo productos con existencia distinta de cero.

    Sin `corte`, el saldo vivo (`Existencia`). Con `corte`, el libro rehecho hasta ese día incluido (una fecha) o ese
    instante (un datetime): el promedio de entonces, no el de hoy. `almacen`: solo el suyo; `productos`: pks u
    objetos. Solo lectura. Un datetime sin zona es ValueError: no se adivina en qué zona se pensó el corte."""
    if isinstance(corte, datetime) and timezone.is_naive(corte):
        raise ValueError("El corte de valuar() necesita un datetime con zona horaria (o una fecha).")
    pks = None if productos is None else [getattr(p, "pk", p) for p in productos]
    if corte is None:
        filas = Existencia.objects.exclude(cantidad=0)
        if pks is not None:
            filas = filas.filter(producto_id__in=pks)
        if almacen is not None:
            filas = filas.filter(almacen=almacen)
        filas = filas.values_list("producto_id", "almacen_id", "cantidad", "costo_promedio")
        saldos = {(p, a): reglas.Saldo(c, promedio) for p, a, c, promedio in filas.iterator()}
    else:
        hasta = corte + timedelta(microseconds=1) if isinstance(corte, datetime) else _inicio(corte + timedelta(days=1))
        saldos = saldos_del_libro(pks, hasta=hasta, almacen=almacen)
    por_producto: dict[int, list[reglas.Saldo]] = {}
    for (producto_id, _), saldo in saldos.items():
        if saldo.cantidad:
            por_producto.setdefault(producto_id, []).append(saldo)
    valuaciones = {}
    for pk, lista in por_producto.items():
        existencia = sum((s.cantidad for s in lista), CERO)
        valor = sum((s.valor for s in lista), CERO)
        unitario = reglas.redondear(valor / existencia) if existencia else None
        valuaciones[pk] = Valuacion(existencia, unitario, valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return valuaciones


def _apartado(productos=None) -> dict[tuple[int, int], Decimal]:
    reservas = Reserva.objects.filter(activa=True)
    if productos is not None:
        reservas = reservas.filter(producto_id__in=productos)
    filas = reservas.order_by().values("producto_id", "almacen_id").annotate(total=Sum("cantidad"))
    return {(f["producto_id"], f["almacen_id"]): f["total"] for f in filas}


def _comparar(guardadas: dict, libro: dict, apartado: dict, llaves) -> tuple[list[Diferencia], dict]:
    """(diferencias, {llave: lo esperado} de las que difieren) entre el saldo guardado y el libro."""
    diferencias, a_corregir = [], {}
    for llave in sorted(llaves):
        guardada = guardadas.get(llave)
        saldo = libro.get(llave, reglas.Saldo())
        esperado = {
            "cantidad": saldo.cantidad,
            "costo_promedio": saldo.promedio,
            "reservado": apartado.get(llave, CERO),
        }
        for campo, valor in esperado.items():
            actual = getattr(guardada, campo) if guardada is not None else CERO
            if actual != valor:
                diferencias.append(Diferencia(*llave, campo, actual, valor))
                a_corregir[llave] = esperado
    return diferencias, a_corregir


def recalcular_existencias(*, corregir: bool = False, usuario=None) -> list[Diferencia]:
    """Reconstruye cantidad y promedio desde el libro y lo apartado desde las reservas activas, y devuelve en qué
    difiere el saldo guardado (vacío: el saldo materializado dice la verdad).

    Con `corregir`, además deja el saldo como dice el libro, con su registro en la bitácora (origen «recalculo»).
    El libro entero se rehace sin transacción ni candados (banco de carga 2026-10-31: bloquear todas las existencias
    mientras se recorría el libro detenía el inventario); solo las llaves con diferencia se bloquean, en orden de
    (producto_id, almacen_id), y se vuelven a comparar con el libro de sus productos ya bloqueadas: lo que se corrige
    y lo que se devuelve es lo que difiere con la fila bloqueada, no una diferencia de un instante. Sin corregir solo
    lee: con movimientos en curso puede dar diferencias de un instante que no son reales.
    """
    usuario = _usuario(usuario)
    guardadas = {(e.producto_id, e.almacen_id): e for e in Existencia.objects.order_by()}
    libro = saldos_del_libro()
    apartado = _apartado()
    diferencias, a_corregir = _comparar(guardadas, libro, apartado, set(guardadas) | set(libro) | set(apartado))
    if not corregir or not a_corregir:
        return diferencias
    with transaction.atomic(using=_db()):
        guardadas = {}
        for producto_id, almacen_id in sorted(a_corregir):
            guardadas[(producto_id, almacen_id)] = Existencia.objects.select_for_update().get_or_create(
                producto_id=producto_id, almacen_id=almacen_id
            )[0]
        productos = {producto_id for producto_id, _ in a_corregir}
        diferencias, a_corregir = _comparar(guardadas, saldos_del_libro(productos), _apartado(productos), guardadas)
        for llave, esperado in a_corregir.items():
            existencia = guardadas[llave]
            antes = foto(existencia, CAMPOS_EXISTENCIA)
            for campo, valor in esperado.items():
                setattr(existencia, campo, valor)
            existencia.save()
            registrar(
                existencia, usuario, Evento.CAMPO, cambios_entre(antes, existencia, CAMPOS_EXISTENCIA),
                "Recalculado desde el libro de movimientos.", origen="recalculo",
            )  # fmt: skip
    return diferencias


# Conteo físico


def crear_conteo(almacen: Almacen, *, usuario=None, categoria=None, notas: str = "") -> Conteo:
    """Abre un conteo del almacén con una partida por producto inventariable (activo, o archivado con existencia
    ahí), de la `categoria` y sus subcategorías si se da, con la existencia de este momento como `sistema`."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        if not almacen.activo:
            raise ValidationError(f"El almacén «{almacen}» está inactivo.")
        productos = Producto.objects.filter(inventariable=True)
        if categoria is not None:
            productos = productos.filter(categoria_id__in={categoria.pk} | descendientes(categoria.pk))
        saldos = dict(Existencia.objects.filter(almacen=almacen).values_list("producto_id", "cantidad"))
        ids = [pk for pk, activo in productos.values_list("pk", "activo") if activo or saldos.get(pk)]
        if not ids:
            raise ValidationError("No hay productos inventariables que contar con esos filtros.")
        ahora = timezone.now()
        conteo = Conteo.objects.create(
            folio=_folio("conteos", ahora),
            almacen=almacen,
            notas=(notas or "").strip(),
            creado=ahora,
            creado_por=usuario,
        )
        ConteoPartida.objects.bulk_create(
            ConteoPartida(conteo=conteo, producto_id=pk, sistema=saldos.get(pk, CERO)) for pk in ids
        )
        cambios = cambios_entre({"almacen": None}, conteo, ["almacen"], modelo=Conteo)
        registrar(
            conteo, usuario, Evento.CREADO, cambios, f"{len(ids)} producto{'s' if len(ids) != 1 else ''} por contar."
        )
    return conteo


def _conteo_abierto(conteo: Conteo) -> Conteo:
    conteo = bloquear(Conteo.objects.all()).select_related("almacen").get(pk=conteo.pk)
    if not conteo.abierto:
        raise ValidationError(f"El conteo {conteo.folio} ya está {conteo.get_estado_display().lower()}.")
    return conteo


def capturar_conteo(conteo: Conteo, contados: dict, usuario=None) -> int:
    """Guarda lo contado: {pk de partida: cantidad, o None/"" para «sin contar»}. Devuelve cuántas cambiaron."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        conteo = _conteo_abierto(conteo)
        partidas = conteo.partidas.select_related("producto").in_bulk(list(contados))
        if len(partidas) != len(contados):
            raise ValidationError("Una de las partidas no es de este conteo: recarga la página.")
        cambiaron = []
        for pk, valor in contados.items():
            partida = partidas[pk]
            nuevo = None
            if valor not in (None, ""):
                nuevo = a_cantidad(valor, f"Lo contado de {partida.producto.codigo}", positiva=False)
                if nuevo < 0:
                    raise ValidationError(f"Lo contado de {partida.producto.codigo} no puede ser negativo.")
            if partida.contado != nuevo:
                partida.contado = nuevo
                cambiaron.append(partida)
        ConteoPartida.objects.bulk_update(cambiaron, ["contado"])
        if cambiaron:
            registrar(
                conteo,
                usuario,
                Evento.CAMPO,
                {},
                f"Capturó {len(cambiaron)} partida{'s' if len(cambiaron) != 1 else ''}.",
            )
    return len(cambiaron)


def aplicar_conteo(conteo: Conteo, usuario=None) -> list[Movimiento]:
    """Un ajuste de (contado − sistema) por cada partida contada con diferencia, con el conteo como referencia; las
    no contadas no se tocan. Todo o nada: si un ajuste no cabe (dejaría negativo), no se aplica ninguno."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        conteo = _conteo_abierto(conteo)
        # Por producto_id, el orden de candados del módulo; por código trababa con una venta multiproducto.
        partidas = [
            p for p in conteo.partidas.select_related("producto").exclude(contado=None).order_by("producto_id")
            if p.contado != p.sistema
        ]  # fmt: skip
        existencias = bloquear_existencias([(p.producto, conteo.almacen) for p in partidas])
        movimientos = _ajustes_en_lote(conteo, partidas, existencias, usuario)
        _cerrar_conteo(
            conteo, EstadoConteo.APLICADO, usuario, f"{len(movimientos)} ajuste{'s' if len(movimientos) != 1 else ''}."
        )
    return movimientos


def _ajustes_en_lote(conteo: Conteo, partidas, existencias: dict, usuario) -> list[Movimiento]:
    """Los ajustes del conteo con las mismas reglas que `ajuste` (costo de salida o promedio, sin negativos, costo
    promedio de costo.py), pero con las existencias ya bloqueadas, los folios apartados de una vez y las escrituras en
    lote: banco de carga 2026-10-31, un conteo de miles de partidas hacía una docena de consultas por partida."""
    almacen = conteo.almacen
    motivo = f"Conteo físico {conteo.folio}"[:200]
    ref = _referencia(conteo)
    planes = []
    for partida in partidas:
        producto, cantidad = partida.producto, a_cantidad(partida.contado - partida.sistema, positiva=False)
        _validar_producto(producto)
        existencia = existencias[(producto.pk, almacen.pk)]
        existencia.almacen = almacen
        costo = _costo_de_salida(existencia, producto)
        if cantidad > 0:
            if not almacen.activo:
                raise ValidationError(f"El almacén «{almacen}» está inactivo: no recibe entradas.")
            saldo = reglas.entrar(_saldo(existencia), cantidad, costo)
            lugar = {"destino": almacen}
        else:
            cantidad = -cantidad
            _revisar_alcance(existencia, producto, cantidad, "existencia", CERO)
            saldo = reglas.salir(_saldo(existencia), cantidad, costo)
            lugar = {"origen": almacen}
        existencia.cantidad, existencia.costo_promedio = saldo.cantidad, saldo.promedio
        planes.append((producto, cantidad, costo, lugar))
    if not planes:
        return []
    ahora = timezone.now()
    folios = _folios("movimientos", ahora, len(planes))
    movimientos = Movimiento.objects.bulk_create([
        Movimiento(folio=folio, tipo=Tipo.AJUSTE, producto=producto, cantidad=cantidad, costo_unitario=costo,
                   fecha=ahora, motivo=motivo, usuario=usuario, **lugar, **ref)
        for folio, (producto, cantidad, costo, lugar) in zip(folios, planes, strict=True)
    ])  # fmt: skip
    tocadas = list(existencias.values())
    for existencia in tocadas:
        existencia.actualizado = ahora  # bulk_update no aplica auto_now
    Existencia.objects.bulk_update(tocadas, ["cantidad", "costo_promedio", "actualizado"])
    Registro.objects.bulk_create([
        nuevo_registro(
            m, usuario, Evento.CREADO, cambios_entre(dict.fromkeys(CAMPOS_MOVIMIENTO), m, CAMPOS_MOVIMIENTO, modelo=Movimiento),
            motivo, datos={"producto": m.producto_id},
        )
        for m in movimientos
    ])  # fmt: skip
    return movimientos


def cancelar_conteo(conteo: Conteo, usuario=None, motivo: str = "") -> Conteo:
    """Cierra el conteo sin tocar las existencias."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        conteo = _conteo_abierto(conteo)
        _cerrar_conteo(conteo, EstadoConteo.CANCELADO, usuario, (motivo or "").strip())
    return conteo


def _cerrar_conteo(conteo: Conteo, estado: str, usuario, nota: str) -> None:
    conteo.estado, conteo.cerrado, conteo.cerrado_por = estado, timezone.now(), usuario
    conteo.save(update_fields=["estado", "cerrado", "cerrado_por"])
    registrar(conteo, usuario, Evento.ESTADO, {"estado": [EstadoConteo.ABIERTO, estado]}, nota, estado="estado")


def movidos_desde(conteo: Conteo) -> set[int]:
    """Los productos del conteo que tuvieron movimientos en su almacén después de abrirlo: su `sistema` ya no es la
    existencia de hoy (el ajuste igual corrige solo la diferencia contada)."""
    entra, sale = _en(conteo.almacen_id)
    return set(
        Movimiento.objects.filter(entra | sale, fecha__gt=conteo.creado)
        .exclude(referencia_tipo=ContentType.objects.get_for_model(Conteo), referencia_id=clave(conteo))
        .values_list("producto_id", flat=True)
    )


# Almacenes


def guardar_almacen(datos: dict, usuario=None, almacen: Almacen | None = None) -> Almacen:
    """Crea (`almacen=None`) o cambia un almacén. Marcarlo por defecto le quita la marca al anterior. No se desactiva
    el almacén por defecto ni uno con existencias (se traspasan antes)."""
    usuario = _usuario(usuario)
    with transaction.atomic(using=_db()):
        nuevo = almacen is None
        almacen = Almacen() if nuevo else Almacen.objects.select_for_update().get(pk=almacen.pk)
        antes = dict.fromkeys(CAMPOS_ALMACEN) if nuevo else foto(almacen, CAMPOS_ALMACEN)
        for campo, valor in datos.items():
            if campo not in CAMPOS_ALMACEN and campo != "extra":
                raise ValueError(f"Almacén: no se escribe «{campo}» desde aquí.")
            setattr(almacen, campo, valor)
        almacen.nombre = " ".join((almacen.nombre or "").split())
        almacen.clave = "".join((almacen.clave or "").split()).upper()
        if not almacen.activo:
            if almacen.por_defecto:
                raise ValidationError(
                    {"activo": "El almacén por defecto no se desactiva: marca otro por defecto antes."}
                )
            if not nuevo and Existencia.objects.filter(almacen=almacen).exclude(cantidad=0).exists():
                raise ValidationError(
                    {"activo": "Tiene existencias: traspásalas a otro almacén antes de desactivarlo."}
                )
        if almacen.por_defecto:
            for otro in Almacen.objects.select_for_update().filter(por_defecto=True).exclude(pk=almacen.pk):
                otro.por_defecto = False
                otro.save(update_fields=["por_defecto"])
                registrar(
                    otro,
                    usuario,
                    Evento.CAMPO,
                    {"por_defecto": [True, False]},
                    f"Ahora el almacén por defecto es «{almacen.nombre}».",
                )
        almacen.full_clean()
        almacen.save()
        evento = Evento.CREADO if nuevo else Evento.CAMPO
        registrar(almacen, usuario, evento, cambios_entre(antes, almacen, CAMPOS_ALMACEN))
    return almacen
