"""Toda escritura de compras: captura de la orden, recálculo, cambios de estado, recepciones y cancelación. Las de la
factura del proveedor y su pago viven en `facturas` y se reexportan aquí.

Mismo contrato que djangom.ventas.servicios: cada función abre su `transaction.atomic` (en la base de escritura del
router, `facturas._db`), bloquea la orden con select_for_update y revisa el estado leído de la base (un botón de una
página vieja recibe `TransicionInvalida` y no cambia nada); los cambios quedan en djangom.auditoria en la misma transacción, los de estado con `estado="estado"`.
Errores: ValidationError con el texto para el usuario; los de una partida con la llave `partidas-<i>-<campo>`.

Las piezas que sirven igual en ventas (validar un decimal, copiar la configuración fiscal como texto, escribir los
montos del documento calculado, tomar un folio que crea su serie, los límites de la fecha) vienen de
`djangom.documentos.servicios`.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max, Sum
from django.utils import timezone

from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.candados import bloquear
from djangom.conf import ajuste
from djangom.documentos.models import Condicion
from djangom.documentos.servicios import (
    FISCAL_LIBRE,
    aplicar_montos,
    decimal_de,
    folio,
    limites_fecha,
    texto_fiscal,
)
from djangom.impuestos import ErrorImpuestos, Partida, calcular
from djangom.organizacion.activa import para_alta
from djangom.sat import CLAVE_PROD_SERV_GENERICA, ClaveUnidad, Moneda
from djangom.texto import abreviar

from . import inventario
from .facturas import (  # noqa: F401 - la API de facturas también se pide desde aquí
    _db,
    cancelar_factura,
    pagar_factura,
    registrar_factura,
    sincronizar_estado,
)
from .models import Estado as E
from .models import EstadoRecepcion, OrdenCompra, PartidaCompra, PartidaRecepcion, Recepcion

CAMPOS_ORDEN = (
    "proveedor", "almacen_id", "comprador", "moneda", "tipo_cambio", "condicion", "dias_credito", "fecha",
    "fecha_esperada", "notas", "notas_internas",
)  # fmt: skip
CAMPOS_AUDITADOS = (*CAMPOS_ORDEN, "total")
CERO = Decimal("0")
CIEN = Decimal("100")
CUATRO = Decimal("0.0001")


class TransicionInvalida(ValidationError):
    """La acción no aplica al estado en que está la orden (leído de la base, no de la página)."""


@dataclass
class DatosPartida:
    """Lo que se captura de una partida. Sin `costo_unitario`, el costo de referencia del catálogo (solo en una orden
    en pesos: el catálogo lo guarda en pesos). `id` es el de una partida que ya existe en el borrador: conserva su
    copia del producto. `fiscal` solo cuenta en una partida libre."""

    producto: object = None
    descripcion: str = ""
    cantidad: Decimal = Decimal("1")
    costo_unitario: Decimal | None = None
    descuento_porcentaje: Decimal = CERO
    id: int | None = None
    fiscal: dict | None = None


def _copiar_producto(partida: PartidaCompra, producto, fiscal_libre: dict | None) -> None:
    """La copia del producto en la partida (o lo de una partida libre). Desde aquí la partida no mira al catálogo."""
    partida.producto = producto
    if producto is None:
        unidad = ajuste("COMPRAS_UNIDAD_LIBRE", ClaveUnidad.H87)
        partida.codigo = ""
        partida.unidad = unidad
        partida.unidad_texto = ClaveUnidad(unidad).label if unidad in ClaveUnidad.values else unidad
        partida.clave_prod_serv = CLAVE_PROD_SERV_GENERICA
        partida.fiscal = texto_fiscal(fiscal_libre or ajuste("COMPRAS_FISCAL_LIBRE", FISCAL_LIBRE))
        partida.inventariable = False
        return
    partida.codigo = producto.codigo
    partida.unidad = producto.unidad
    partida.unidad_texto = producto.unidad_legible
    partida.clave_prod_serv = producto.clave_prod_serv
    partida.fiscal = texto_fiscal(producto.config_impuestos())
    partida.inventariable = producto.inventariable


def _costo(orden: OrdenCompra, partida: PartidaCompra, capturado: Decimal | None) -> Decimal:
    """El costo capturado o, sin él, el de referencia del catálogo (en pesos)."""
    if capturado is not None:
        return capturado
    producto = partida.producto
    if producto is None or producto.costo is None:
        raise ValidationError({"costo_unitario": "Escribe el costo."})
    if orden.moneda != Moneda.MXN:
        raise ValidationError(
            {"costo_unitario": f"El costo del catálogo es en pesos y la orden en {orden.moneda}: escribe el costo."}
        )
    return producto.costo


def _preparar_una(orden: OrdenCompra, datos: DatosPartida, existente: PartidaCompra | None) -> PartidaCompra:
    partida = existente or PartidaCompra(orden=orden)
    errores: dict[str, list[str]] = {}
    try:
        partida.cantidad = decimal_de(datos.cantidad, 4, "La cantidad")
        if partida.cantidad <= 0:
            raise ValidationError("La cantidad debe ser mayor que cero.")
    except ValidationError as error:
        errores["cantidad"] = error.messages
    costo = None
    if datos.costo_unitario not in (None, ""):
        try:
            costo = decimal_de(datos.costo_unitario, 4, "El costo")
            if costo < 0:
                raise ValidationError("El costo no puede ser negativo.")
        except ValidationError as error:
            errores["costo_unitario"] = error.messages
    try:
        descuento = decimal_de(datos.descuento_porcentaje or CERO, 2, "El descuento")
        if not CERO <= descuento <= CIEN:
            raise ValidationError("El descuento va de 0 a 100 %.")
        partida.descuento_porcentaje = descuento
    except ValidationError as error:
        errores["descuento_porcentaje"] = error.messages
    producto = datos.producto
    if producto is not None and not producto.activo and (existente is None or existente.producto_id != producto.pk):
        errores["producto"] = [f"«{producto}» está archivado en el catálogo."]
    if existente is None or existente.producto_id != getattr(producto, "pk", None):
        _copiar_producto(partida, producto, datos.fiscal)
    elif producto is None and datos.fiscal:
        partida.fiscal = texto_fiscal(datos.fiscal)
    descripcion = " ".join((datos.descripcion or "").split())
    partida.descripcion = descripcion or (producto.nombre if producto is not None else "")
    if not partida.descripcion:
        errores["descripcion"] = ["Escribe qué se compra, o elige un producto."]
    if errores:
        raise ValidationError(errores)
    try:
        partida.costo_unitario = _costo(orden, partida, costo)
    except ValidationError as error:
        raise ValidationError(error.message_dict) from None
    return partida


def preparar(orden: OrdenCompra, partidas: list[DatosPartida]) -> list[PartidaCompra]:
    """Las partidas listas para calcular y guardar (sin guardar), en el orden dado. ValidationError con todas las
    llaves `partidas-<i>-<campo>` a la vez."""
    tope = ajuste("COMPRAS_MAX_PARTIDAS", 200)
    if len(partidas) > tope:
        raise ValidationError(f"Una orden lleva hasta {tope} partidas.")
    existentes = {p.pk: p for p in orden.partidas.select_related("producto")} if orden.pk else {}
    preparadas, errores = [], {}
    for i, datos in enumerate(partidas):
        try:
            preparadas.append(_preparar_una(orden, datos, existentes.get(datos.id)))
        except ValidationError as error:
            for campo, mensajes in error.message_dict.items():
                errores[f"partidas-{i}-{campo}"] = mensajes
    if errores:
        raise ValidationError(errores)
    return preparadas


def calculo(partidas, moneda: str, cantidades: dict | None = None):
    """El documento de djangom.impuestos para estas partidas (DocumentoCalculado), o None sin partidas. Única puerta
    de los montos: recálculo, vista previa, detalle, PDF y lo recibido. Con `cantidades` ({pk: cantidad}) calcula esas
    cantidades en lugar de las pedidas (las que no estén, en cero, no entran)."""
    entrada = []
    for p in partidas:
        cantidad = p.cantidad if cantidades is None else cantidades.get(p.pk, CERO)
        if cantidad > 0:
            entrada.append(
                Partida(cantidad, p.costo_unitario, p.fiscal, descuento_porcentaje=p.descuento_porcentaje or None)
            )
    if not entrada:
        return None
    try:
        return calcular(entrada, redondeo=ajuste("COMPRAS_REDONDEO", "partida"), moneda=moneda)
    except ErrorImpuestos as error:
        raise ValidationError(str(error)) from None


def recalcular(orden: OrdenCompra) -> None:
    """Vuelve a calcular y guardar los montos de la orden y de sus partidas con djangom.impuestos."""
    partidas = list(orden.partidas.all())
    aplicar_montos(orden, partidas, calculo(partidas, orden.moneda))
    PartidaCompra.objects.bulk_update(partidas, ["importe", "descuento", "traslados", "retenciones", "total"])
    orden.save(update_fields=["subtotal", "descuento", "traslados", "retenciones", "total", "actualizado"])


def _revisar_encabezado(orden: OrdenCompra, *, revisar_fecha: bool, revisar_proveedor: bool) -> None:
    errores = {}
    proveedor = orden.proveedor if orden.proveedor_id else None
    if proveedor is None:
        errores["proveedor"] = "Elige el proveedor."
    elif revisar_proveedor and not (proveedor.activo and proveedor.es_proveedor):
        errores["proveedor"] = f"«{proveedor}» no está activo como proveedor."
    if orden.moneda == Moneda.MXN:
        orden.tipo_cambio = Decimal("1")
    elif not orden.tipo_cambio or orden.tipo_cambio <= 0 or orden.tipo_cambio == 1:
        errores["tipo_cambio"] = f"Escribe el tipo de cambio de {orden.moneda} a pesos."
    if orden.condicion == Condicion.CONTADO:
        orden.dias_credito = 0
    elif not orden.dias_credito:
        errores["dias_credito"] = "Escribe cuántos días de crédito."
    if orden.almacen_id and inventario.activo():
        destino = inventario.almacen(orden.almacen_id)
        if destino is None or not destino.activo:
            errores["almacen_id"] = "Elige un almacén activo."
    if revisar_fecha and orden.fecha:
        desde, hasta = limites_fecha()
        if not desde <= orden.fecha <= hasta:
            errores["fecha"] = f"Revisa la fecha: va del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}."
    if orden.fecha_esperada and orden.fecha and orden.fecha_esperada < orden.fecha:
        errores["fecha_esperada"] = "No se puede esperar antes de la fecha de la orden."
    if errores:
        raise ValidationError(errores)


def _resumen_partidas(partidas) -> str:
    texto = "; ".join(f"{p.cantidad.normalize():f} × {abreviar(p.descripcion, 40)}" for p in partidas)
    return texto[:300] or "Sin partidas"


def _bloquear(orden: OrdenCompra) -> OrdenCompra:
    return bloquear(OrdenCompra.objects.all()).select_related("proveedor").get(pk=orden.pk)


def _estado(orden: OrdenCompra) -> str:
    return orden.get_estado_display().lower()


def guardar_borrador(orden: OrdenCompra | None, usuario, datos: dict, partidas: list[DatosPartida] | None, *,
                     token=None, organizacion=None) -> OrdenCompra:  # fmt: skip
    """Da de alta (orden None) o corrige un borrador: encabezado (`datos`, solo llaves de CAMPOS_ORDEN) y, si se pasan,
    todas sus partidas en orden (las que no vengan se quitan). Recalcula con djangom.impuestos. El alta toma el folio
    y es idempotente por `token`, también con los dos envíos a la vez (ver ventas.servicios.guardar_borrador)."""
    try:
        return _guardar_borrador(orden, usuario, datos, partidas, token, organizacion)
    except IntegrityError:
        if orden is None and token and (ya := OrdenCompra.objects.filter(token_alta=token).first()) is not None:
            return ya
        raise


CAMPOS_PARTIDA = [f.name for f in PartidaCompra._meta.concrete_fields if not f.primary_key]


def _guardar_partidas(preparadas: list[PartidaCompra]) -> None:
    """Las altas en un INSERT y los cambios en un UPDATE, con los mismos campos que escribía save() en cada una
    (banco de carga 2026-10-31: hasta 200 save() con la orden bloqueada)."""
    PartidaCompra.objects.bulk_create([p for p in preparadas if p.pk is None])
    PartidaCompra.objects.bulk_update([p for p in preparadas if p.pk is not None], CAMPOS_PARTIDA)


def _guardar_borrador(orden, usuario, datos, partidas, token, organizacion):
    with transaction.atomic(using=_db()):
        if orden is None:
            if token and (ya := OrdenCompra.objects.filter(token_alta=token).first()) is not None:
                return ya
            orden = OrdenCompra(
                creado_por=usuario, comprador=usuario, token_alta=token or None,
                organizacion=organizacion or para_alta(usuario),
            )  # fmt: skip
            antes = None
        else:
            orden = _bloquear(orden)
            if not orden.editable:
                raise TransicionInvalida(f"Solo se edita un borrador; esta orden está {_estado(orden)}.")
            antes = foto(orden, CAMPOS_AUDITADOS)
            partidas_antes = _resumen_partidas(orden.partidas.all())
        fecha_antes, proveedor_antes = orden.fecha, orden.proveedor_id
        for campo, valor in datos.items():
            if campo not in CAMPOS_ORDEN:
                raise ValueError(f"guardar_borrador no escribe «{campo}».")
            setattr(orden, campo, valor)
        _revisar_encabezado(
            orden, revisar_fecha=antes is None or orden.fecha != fecha_antes,
            revisar_proveedor=antes is None or orden.proveedor_id != proveedor_antes,
        )  # fmt: skip
        preparadas = (list(orden.partidas.all()) if orden.pk else []) if partidas is None else preparar(orden, partidas)
        aplicar_montos(orden, preparadas, calculo(preparadas, orden.moneda))
        if antes is None:
            orden.folio = folio("COMPRAS_SERIE", "compras", "COMPRAS_PREFIJO", "OC-", orden.fecha, orden.organizacion)
        orden.save()
        if partidas is not None:
            orden.partidas.exclude(pk__in=[p.pk for p in preparadas if p.pk]).delete()
            for posicion, partida in enumerate(preparadas, start=1):
                partida.orden, partida.posicion = orden, posicion
            _guardar_partidas(preparadas)
        if antes is None:
            registrar(
                orden, usuario, Evento.CREADO, nota=f"Orden de compra {orden.folio}.", datos={"total": str(orden.total)}
            )
        else:
            cambios = cambios_entre(antes, orden, CAMPOS_AUDITADOS)
            despues = _resumen_partidas(preparadas)
            if despues != partidas_antes:
                cambios["Partidas"] = [partidas_antes, despues]
            registrar(orden, usuario, Evento.CAMPO, cambios)
    return orden


def vista_previa(orden: OrdenCompra, partidas: list[DatosPartida]):
    """(partidas preparadas, documento) sin guardar nada: el recálculo de la captura en el servidor."""
    preparadas = preparar(orden, partidas)
    documento = calculo(preparadas, orden.moneda)
    aplicar_montos(orden, preparadas, documento)
    return preparadas, documento


def _exigir(orden: OrdenCompra, destino: str, accion: str) -> None:
    if not orden.puede_pasar_a(destino):
        raise TransicionInvalida(f"No se puede {accion}: está {_estado(orden)}.")


def _cambiar_estado(orden: OrdenCompra, usuario, destino: str, nota: str = "", datos: dict | None = None) -> None:
    antes = foto(orden, ["estado"])
    orden.estado = destino
    orden.save()
    registrar(
        orden, usuario, Evento.ESTADO, cambios_entre(antes, orden, ["estado"]), nota, estado="estado", datos=datos
    )


def datos_de_proveedor(proveedor) -> dict:
    return {"nombre": proveedor.nombre, "razon_social": proveedor.razon_social, "rfc": proveedor.rfc,
            "regimen_fiscal": proveedor.regimen_fiscal, "cp_fiscal": proveedor.cp_fiscal,
            "correo": proveedor.correo, "telefono": proveedor.telefono}  # fmt: skip


def enviar(orden: OrdenCompra, usuario, nota: str = "") -> OrdenCompra:
    """Borrador → enviada: la orden queda congelada (ya no se edita) con los datos del proveedor de hoy."""
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        _exigir(orden, E.ENVIADA, "enviar")
        if not orden.partidas.exists():
            raise TransicionInvalida("Agrega al menos una partida antes de enviarla.")
        orden.datos_proveedor = datos_de_proveedor(orden.proveedor)
        orden.enviada_el = timezone.now()
        _cambiar_estado(orden, usuario, E.ENVIADA, nota)
    return orden


def reabrir(orden: OrdenCompra, usuario, nota: str = "") -> OrdenCompra:
    """Enviada → borrador, para corregirla. No si ya tuvo recepciones (aunque estén revertidas): sus partidas son
    historia del almacén."""
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        if orden.estado != E.ENVIADA:
            raise TransicionInvalida(f"Solo una orden enviada vuelve a borrador; esta está {_estado(orden)}.")
        if orden.recepciones.exists():
            raise TransicionInvalida("Ya tuvo recepciones: no se puede regresar a borrador.")
        _cambiar_estado(orden, usuario, E.BORRADOR, nota)
    return orden


def recibido_por_partida(orden: OrdenCompra) -> dict[int, Decimal]:
    """{pk de partida: cantidad recibida} contando solo las recepciones vigentes (no revertidas)."""
    filas = (
        PartidaRecepcion.objects.filter(partida__orden=orden, recepcion__estado=EstadoRecepcion.REGISTRADA)
        .values("partida").annotate(suma=Sum("cantidad"))
    )  # fmt: skip
    return {f["partida"]: f["suma"] for f in filas}


def pendientes(orden: OrdenCompra) -> dict[int, Decimal]:
    """{pk de partida: cantidad que falta recibir}, sin las ya completas."""
    recibido = recibido_por_partida(orden)
    faltan = {p.pk: p.cantidad - recibido.get(p.pk, CERO) for p in orden.partidas.all()}
    return {pk: cantidad for pk, cantidad in faltan.items() if cantidad > 0}


def valor_recibido(orden: OrdenCompra):
    """El documento calculado (djangom.impuestos) de lo recibido hasta hoy de la orden, o None si no ha llegado nada:
    contra su total se compara la factura del proveedor."""
    recibido = recibido_por_partida(orden)
    return calculo(list(orden.partidas.all()), orden.moneda, cantidades=recibido) if recibido else None


def costo_en_pesos(orden: OrdenCompra, partida: PartidaCompra) -> Decimal:
    """El costo unitario con que la partida entra al inventario: el pactado menos su descuento, en pesos con el tipo
    de cambio de la orden, a 4 decimales. Sin impuestos: el IVA de una compra se acredita, no es costo."""
    neto = partida.costo_unitario * (CIEN - (partida.descuento_porcentaje or CERO)) / CIEN
    return (neto * orden.tipo_cambio).quantize(CUATRO, rounding=ROUND_HALF_UP)


def _estado_por_recepciones(orden: OrdenCompra) -> str:
    recibido = recibido_por_partida(orden)
    partidas = list(orden.partidas.all())
    if partidas and all(recibido.get(p.pk, CERO) >= p.cantidad for p in partidas):
        return E.RECIBIDA
    return E.RECIBIDA_PARCIAL if any(recibido.values()) else E.ENVIADA


def _mover_por_recepciones(orden: OrdenCompra, usuario, nota: str, datos: dict) -> None:
    nuevo = _estado_por_recepciones(orden)
    orden.recibida_el = timezone.now() if nuevo == E.RECIBIDA else None
    if nuevo != orden.estado:
        _cambiar_estado(orden, usuario, nuevo, nota, datos)
    else:
        orden.save()
        registrar(orden, usuario, Evento.NOTA, nota=nota, datos=datos)


def _cantidades(orden, partidas: dict, cantidades: dict) -> dict:
    """{pk: cantidad} válidas y mayores que cero; ValidationError con `cantidad_<pk>` en la que no cuadra (no se
    recibe más de lo que falta)."""
    faltan = pendientes(orden)
    errores, entran = {}, {}
    for pk, valor in cantidades.items():
        if valor in (None, "") or pk not in partidas:
            continue
        try:
            cantidad = decimal_de(valor, 4, "La cantidad")
        except ValidationError as error:
            errores[f"cantidad_{pk}"] = error.messages
            continue
        if cantidad < 0:
            errores[f"cantidad_{pk}"] = ["La cantidad no puede ser negativa."]
        elif cantidad > faltan.get(pk, CERO):
            falta = faltan.get(pk, CERO).normalize()
            errores[f"cantidad_{pk}"] = [f"De «{partidas[pk].descripcion[:60]}» solo falta recibir {falta:f}."]
        elif cantidad:
            entran[pk] = cantidad
    if errores:
        raise ValidationError(errores)
    return entran


def _costos_reales(orden, partidas: dict, entran: dict, costos: dict | None) -> dict[int, Decimal]:
    """{pk: costo en pesos} de las partidas que entran con su costo de factura. El costo viene en la moneda de la orden,
    unitario, sin impuestos y ya con descuento; aquí pasa a pesos con el tipo de cambio de la orden, a 4 decimales.
    ValidationError con `costo_<pk>` si es negativo, no es número o la partida no es de esta orden. Un costo de una
    partida de la orden que no entra en esta recepción se ignora, como su cantidad en cero."""
    errores, salida = {}, {}
    for pk, valor in (costos or {}).items():
        if valor in (None, ""):
            continue
        if pk not in partidas:
            errores[f"costo_{pk}"] = ["Esa partida no es de esta orden."]
            continue
        try:
            costo = decimal_de(valor, 4, "El costo")
        except ValidationError as error:
            errores[f"costo_{pk}"] = error.messages
            continue
        if costo < 0:
            errores[f"costo_{pk}"] = ["El costo no puede ser negativo."]
        elif pk in entran:
            salida[pk] = (costo * orden.tipo_cambio).quantize(CUATRO, rounding=ROUND_HALF_UP)
    if errores:
        raise ValidationError(errores)
    return salida


def recibir(orden: OrdenCompra, usuario, cantidades: dict, *, fecha=None, notas: str = "", almacen_id=None,
            costos: dict | None = None):  # fmt: skip
    """Registra lo que llegó ahora de una orden ({pk de partida: cantidad}; ceros y vacíos se ignoran). No deja
    recibir más de lo que falta de cada partida. Con inventario, cada partida inventariable entra al almacén
    (`almacen_id`, el de la orden o el por defecto) a `costo_en_pesos`.

    `costos` ({pk de partida: costo unitario}) es el costo real de la factura del proveedor, cuando no es el pactado en
    la orden: la partida entra a ese costo (ver `_costos_reales`) y la orden no cambia (coebsa e120109 lo simulaba
    pisando el costo de la partida y devolviéndolo)."""
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        if orden.estado not in E.por_recibir():
            raise TransicionInvalida(f"Solo una orden enviada recibe mercancía; esta está {_estado(orden)}.")
        partidas = {p.pk: p for p in orden.partidas.all()}
        entran = _cantidades(orden, partidas, cantidades)
        reales = _costos_reales(orden, partidas, entran, costos)
        fecha = fecha or timezone.localdate()
        if fecha > timezone.localdate():
            raise ValidationError({"fecha": "La recepción no puede ser de una fecha futura."})
        if orden.enviada_el and fecha < timezone.localdate(orden.enviada_el):
            raise ValidationError({"fecha": "La recepción no puede ser de antes de que se enviara la orden."})
        if not entran:
            raise ValidationError("Escribe cuánto llegó de al menos una partida.")
        almacen_id = almacen_id or orden.almacen_id
        if almacen_id and inventario.activo() and inventario.almacen(almacen_id) is None:
            raise ValidationError({"almacen": "Ese almacén no existe."})
        numero = (orden.recepciones.aggregate(n=Max("numero"))["n"] or 0) + 1
        recepcion = Recepcion.objects.create(
            orden=orden, numero=numero, fecha=fecha, notas=(notas or "").strip(), almacen_id=almacen_id,
            creado_por=usuario,
        )  # fmt: skip
        PartidaRecepcion.objects.bulk_create([
            PartidaRecepcion(recepcion=recepcion, partida=partidas[pk], cantidad=c,
                             costo_unitario=reales.get(pk) if pk in reales else costo_en_pesos(orden, partidas[pk]))
            for pk, c in entran.items()
        ])  # fmt: skip
        inventario.entradas(recepcion, usuario)
        detalle = "; ".join(f"{c.normalize():f} × {abreviar(partidas[pk].descripcion, 40)}" for pk, c in entran.items())
        _mover_por_recepciones(orden, usuario, f"Recepción {numero}: {detalle}", {"recepcion": numero})
    return recepcion


def revertir_recepcion(recepcion: Recepcion, usuario, motivo: str) -> Recepcion:
    """Deshace una recepción equivocada: queda como revertida (con su motivo), sus entradas de inventario se revierten
    (si las piezas ya salieron, el inventario lo impide) y la orden vuelve al estado que dicen las que quedan."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe por qué se revierte la recepción."})
    with transaction.atomic(using=_db()):
        orden = _bloquear(recepcion.orden)
        recepcion = Recepcion.objects.select_for_update().get(pk=recepcion.pk)
        if not recepcion.vigente:
            raise TransicionInvalida(f"La recepción {recepcion.numero} ya estaba revertida.")
        if orden.estado == E.CANCELADA:
            raise TransicionInvalida("La orden está cancelada.")
        inventario.revertir(recepcion, usuario, motivo)
        recepcion.estado = EstadoRecepcion.REVERTIDA
        recepcion.revertida_el, recepcion.motivo_reversion = timezone.now(), motivo
        recepcion.save(update_fields=["estado", "revertida_el", "motivo_reversion"])
        _mover_por_recepciones(
            orden, usuario, f"Se revirtió la recepción {recepcion.numero}: {motivo}", {"revertida": recepcion.numero}
        )
    return recepcion


def cancelar(orden: OrdenCompra, usuario, motivo: str) -> OrdenCompra:
    """Cancela con motivo. Con recepciones vigentes no se puede: primero se revierten (lo que entró al almacén no
    sale solo porque la orden se cancele)."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo de la cancelación."})
    with transaction.atomic(using=_db()):
        orden = _bloquear(orden)
        if orden.estado == E.CANCELADA:
            raise TransicionInvalida("Ya estaba cancelada.")
        vigentes = orden.recepciones.filter(estado=EstadoRecepcion.REGISTRADA).count()
        if vigentes:
            cuales = f"{vigentes} recepciones registradas" if vigentes > 1 else "una recepción registrada"
            raise TransicionInvalida(f"Tiene {cuales}: reviértela{'s' if vigentes > 1 else ''} antes de cancelar.")
        _exigir(orden, E.CANCELADA, "cancelar")
        orden.cancelada_el, orden.motivo_cancelacion = timezone.now(), motivo
        _cambiar_estado(orden, usuario, E.CANCELADA, motivo)
    return orden
