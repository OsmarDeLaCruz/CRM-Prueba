"""Toda escritura de ventas: captura del borrador, recálculo, cambios de estado, entregas, cancelación y copia.

Cada función abre su `transaction.atomic` (en la base de escritura del router), bloquea la venta con select_for_update
y vuelve a revisar el estado leído de la base: un botón de una página vieja («Enviar» en una venta que otra pestaña ya
aceptó) recibe `TransicionInvalida` con el motivo y no cambia nada (Creativo H26, el tablero viejo que repetía un
movimiento).
Los cambios se registran en djangom.auditoria dentro de la misma transacción; los de estado con `estado="estado"`.

Errores: ValidationError con el texto para el usuario. Los de una partida van con la llave `partidas-<i>-<campo>`
(el nombre del control en el formset de la captura), los del encabezado con el nombre del campo.
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, router, transaction
from django.db.models import Max, Sum
from django.utils import timezone

from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.candados import bloquear
from djangom.catalogo import precio_con_origen, precios_para
from djangom.conf import ajuste
from djangom.documentos.servicios import (
    FISCAL_LIBRE,
    aplicar_montos,
    decimal_de,
    folio,
    limites_fecha,
    texto_fiscal,
)
from djangom.impuestos import ConfiguracionFiscal, ErrorImpuestos, Partida, calcular
from djangom.impuestos.calculo import decimales_de, redondear
from djangom.organizacion.activa import para_alta
from djangom.sat import CLAVE_PROD_SERV_GENERICA, ClaveUnidad, FormaPago, MetodoPago, Moneda
from djangom.texto import abreviar

from . import calculo_documento, inventario
from .models import (
    Condicion,
    Entrega,
    EstadoEntrega,
    EstadoNota,
    PartidaEntrega,
    PartidaNota,
    PartidaVenta,
    TipoDescuento,
    Venta,
)
from .models import Estado as E

CAMPOS_VENTA = (
    "cliente", "direccion_entrega", "vendedor", "lista", "moneda", "tipo_cambio", "condicion", "dias_credito",
    "metodo_pago", "forma_pago", "uso_cfdi", "fecha", "vigencia", "notas", "notas_internas",
)  # fmt: skip
# Los ajustes de todo el documento (T2-03): van aparte de CAMPOS_VENTA porque no pasan por VentaForm.
CAMPOS_DOCUMENTO = ("descuento_documento_tipo", "descuento_documento", "fiscal_documento")
CAMPOS_AUDITADOS = (*CAMPOS_VENTA, *CAMPOS_DOCUMENTO, "total")
CERO = Decimal("0")


class TransicionInvalida(ValidationError):
    """La acción no aplica al estado en que está la venta (leído de la base, no de la página)."""


@dataclass
class DatosPartida:
    """Lo que se captura de una partida. Sin `precio_unitario`, el sugerido del catálogo (precio_de con la lista,
    la cantidad y la fecha de la venta). `id` es el de una partida que ya existe en el borrador: conserva su copia
    del producto. `fiscal` solo cuenta en una partida libre (sin producto)."""

    producto: object = None
    descripcion: str = ""
    cantidad: Decimal = Decimal("1")
    precio_unitario: Decimal | None = None
    descuento_porcentaje: Decimal = CERO
    id: int | None = None
    fiscal: dict | None = None


def _copiar_producto(partida: PartidaVenta, producto, fiscal_libre: dict | None) -> None:
    """La copia del producto en la partida (o lo de una partida libre). Desde aquí la partida no mira al catálogo."""
    partida.producto = producto
    if producto is None:
        unidad = ajuste("VENTAS_UNIDAD_LIBRE", ClaveUnidad.H87)
        partida.codigo = ""
        partida.unidad = unidad
        partida.unidad_texto = ClaveUnidad(unidad).label if unidad in ClaveUnidad.values else unidad
        partida.clave_prod_serv = CLAVE_PROD_SERV_GENERICA
        partida.fiscal = texto_fiscal(fiscal_libre or ajuste("VENTAS_FISCAL_LIBRE", FISCAL_LIBRE))
        partida.inventariable = False
        partida.costo_unitario = None
        return
    partida.codigo = producto.codigo
    partida.unidad = producto.unidad
    partida.unidad_texto = producto.unidad_legible
    partida.clave_prod_serv = producto.clave_prod_serv
    partida.fiscal = texto_fiscal(producto.config_impuestos())
    partida.inventariable = producto.inventariable
    partida.costo_unitario = producto.costo


def _sugeridos(lista, fecha, pares) -> dict:
    """{(pk del producto, cantidad): Precio} del catálogo para los pares (producto, cantidad): una llamada a
    precios_para por cantidad distinta y no precio_con_origen por partida (banco de carga 2026-10-31)."""
    por_cantidad: dict = {}
    for producto, cantidad in pares:
        por_cantidad.setdefault(cantidad, {})[producto.pk] = producto
    return {
        (pk, cantidad): precio
        for cantidad, productos in por_cantidad.items()
        for pk, precio in precios_para(productos.values(), lista, cantidad, fecha).items()
    }


def _precio(venta: Venta, partida: PartidaVenta, capturado: Decimal | None, precios=None) -> tuple[Decimal, str]:
    """(precio, origen). Sin precio capturado, el del catálogo en la moneda de la venta. Un producto sin precio de
    catálogo no se guarda en cero (Creativo H18: el sello sin precio proponía $0.00). `precios`: los de `_sugeridos`,
    ya pedidos para todas las partidas."""
    sugerido = None
    if partida.producto is not None:
        sugerido = (precios or {}).get((partida.producto.pk, partida.cantidad))
        if sugerido is None:
            sugerido = precio_con_origen(partida.producto, venta.lista, partida.cantidad, venta.fecha)
    if capturado is None:
        if sugerido is None:
            raise ValidationError({"precio_unitario": "Escribe el precio."})
        if not sugerido.monto:
            raise ValidationError({"precio_unitario": "Sin precio de catálogo: escribe el precio."})
        if sugerido.moneda != venta.moneda:
            raise ValidationError(
                {"precio_unitario": f"El precio de catálogo es en {sugerido.moneda} y la venta en {venta.moneda}: "
                 "escribe el precio."}
            )  # fmt: skip
        return sugerido.monto, sugerido.origen
    if partida.producto is not None and partida.producto.sin_precio and not capturado:
        raise ValidationError({"precio_unitario": "Sin precio de catálogo: escribe el precio."})
    if sugerido is not None and sugerido.moneda == venta.moneda and sugerido.monto == capturado:
        return capturado, sugerido.origen
    return capturado, "manual"


def _preparar_una(venta: Venta, datos: DatosPartida, existente: PartidaVenta | None, precios=None) -> PartidaVenta:
    partida = existente or PartidaVenta(venta=venta)
    errores: dict[str, list[str]] = {}
    try:
        partida.cantidad = decimal_de(datos.cantidad, 4, "La cantidad")
        if partida.cantidad <= 0:
            raise ValidationError("La cantidad debe ser mayor que cero.")
    except ValidationError as error:
        errores["cantidad"] = error.messages
    precio = None
    if datos.precio_unitario not in (None, ""):
        try:
            precio = decimal_de(datos.precio_unitario, 4, "El precio")
            if precio < 0:
                raise ValidationError("El precio no puede ser negativo.")
        except ValidationError as error:
            errores["precio_unitario"] = error.messages
    try:
        descuento = decimal_de(datos.descuento_porcentaje or CERO, 2, "El descuento")
        if not CERO <= descuento <= 100:
            raise ValidationError("El descuento va de 0 a 100 %.")
        partida.descuento_porcentaje = descuento
    except ValidationError as error:
        errores["descuento_porcentaje"] = error.messages
    producto = datos.producto
    if producto is not None and not producto.activo and (existente is None or existente.producto_id != producto.pk):
        errores["producto"] = [f"«{producto}» está archivado en el catálogo."]
    descripcion = " ".join((datos.descripcion or "").split())
    if existente is None or existente.producto_id != getattr(producto, "pk", None):
        _copiar_producto(partida, producto, datos.fiscal)
    elif producto is None and datos.fiscal:
        partida.fiscal = texto_fiscal(datos.fiscal)
    partida.descripcion = descripcion or (producto.nombre if producto is not None else "")
    if not partida.descripcion:
        errores["descripcion"] = ["Escribe qué se vende, o elige un producto."]
    if errores:
        raise ValidationError(errores)
    try:
        partida.precio_unitario, partida.origen_precio = _precio(venta, partida, precio, precios)
    except ValidationError as error:
        raise ValidationError(error.message_dict) from None
    return partida


def _con_producto(partidas: list[DatosPartida]):
    """(producto, cantidad) de las partidas con producto y cantidad válida, para pedir sus precios juntos; las demás
    las revisa _preparar_una con su mensaje."""
    for datos in partidas:
        if datos.producto is None:
            continue
        try:
            yield datos.producto, decimal_de(datos.cantidad, 4, "La cantidad")
        except ValidationError:
            continue


def preparar(venta: Venta, partidas: list[DatosPartida]) -> list[PartidaVenta]:
    """Las partidas listas para calcular y guardar (sin guardar), en el orden dado. ValidationError con todas las
    llaves `partidas-<i>-<campo>` a la vez, para pintarlas juntas."""
    tope = ajuste("VENTAS_MAX_PARTIDAS", 200)
    if len(partidas) > tope:
        # Creativo N47: un POST con miles de partidas construía y pintaba miles de renglones.
        raise ValidationError(f"Una venta lleva hasta {tope} partidas.")
    existentes = {p.pk: p for p in venta.partidas.select_related("producto")} if venta.pk else {}
    precios = _sugeridos(venta.lista, venta.fecha, _con_producto(partidas))
    preparadas, errores = [], {}
    for i, datos in enumerate(partidas):
        try:
            preparadas.append(_preparar_una(venta, datos, existentes.get(datos.id), precios))
        except ValidationError as error:
            for campo, mensajes in error.message_dict.items():
                errores[f"partidas-{i}-{campo}"] = mensajes
    if errores:
        raise ValidationError(errores)
    return preparadas


def _descuentos_de_documento(partidas: list, moneda: str, venta: Venta | None) -> list[Decimal] | None:
    """El descuento en monto de cada partida: el suyo más su parte del descuento del documento (calculo_documento).
    None sin descuento de documento: cada partida va con su porcentaje, como siempre."""
    if venta is None or not venta.descuento_documento:
        return None
    try:
        decimales = decimales_de(moneda)
    except ErrorImpuestos as error:
        raise ValidationError(str(error)) from None
    importes = [redondear(p.cantidad * p.precio_unitario, decimales) for p in partidas]
    propios = [
        redondear(i * (p.descuento_porcentaje or CERO) / 100, decimales)
        for i, p in zip(importes, partidas, strict=True)
    ]
    bases = [i - d for i, d in zip(importes, propios, strict=True)]
    monto = calculo_documento.monto_objetivo(
        venta.descuento_documento_tipo, venta.descuento_documento, bases, decimales
    )
    return [d + r for d, r in zip(propios, calculo_documento.repartir(monto, bases, decimales), strict=True)]


def calculo(partidas, moneda: str, *, venta: Venta | None = None):
    """El documento de djangom.impuestos para estas partidas (DocumentoCalculado), o None sin partidas. Única puerta
    de los montos: la usan el recálculo, la vista previa de la captura, el detalle, el PDF y las notas de crédito.

    Con `venta`, sus ajustes de documento (T2-03, coebsa comercial/servicios.py:98-132): `fiscal_documento` pisa la
    configuración fiscal de cada partida antes de desglosar y `descuento_documento` se reparte por partida sobre su
    propio descuento. Quien muestra o acredita montos de una venta la pasa: sin ella, la cuenta es otra."""
    partidas = list(partidas)
    if not partidas:
        return None
    fiscal = venta.fiscal_documento if venta is not None and venta.fiscal_documento else None
    descuentos = _descuentos_de_documento(partidas, moneda, venta)
    if descuentos is None:
        entrada = [
            Partida(
                p.cantidad, p.precio_unitario, fiscal or p.fiscal, descuento_porcentaje=p.descuento_porcentaje or None
            )
            for p in partidas
        ]
    else:
        entrada = [
            Partida(p.cantidad, p.precio_unitario, fiscal or p.fiscal, descuento=d)
            for p, d in zip(partidas, descuentos, strict=True)
        ]
    try:
        return calcular(entrada, redondeo=ajuste("VENTAS_REDONDEO", "partida"), moneda=moneda)
    except ErrorImpuestos as error:
        raise ValidationError(str(error)) from None


def recalcular(venta: Venta) -> None:
    """Vuelve a calcular y guardar los montos de la venta y de sus partidas con djangom.impuestos."""
    partidas = list(venta.partidas.all())
    aplicar_montos(venta, partidas, calculo(partidas, venta.moneda, venta=venta))
    PartidaVenta.objects.bulk_update(partidas, ["importe", "descuento", "traslados", "retenciones", "total"])
    venta.save(update_fields=["subtotal", "descuento", "traslados", "retenciones", "total", "actualizado"])


def _revisar_documento(venta: Venta) -> None:
    """Valida y normaliza los ajustes de documento (CAMPOS_DOCUMENTO). ValidationError por campo. Que el monto no pase
    del subtotal lo revisa `calculo`, que ya tiene las partidas."""
    errores = {}
    venta.descuento_documento_tipo = venta.descuento_documento_tipo or TipoDescuento.PORCENTAJE
    if venta.descuento_documento_tipo not in TipoDescuento.values:
        errores["descuento_documento_tipo"] = "El descuento del documento es «porcentaje» o «monto»."
    try:
        descuento = decimal_de(venta.descuento_documento or CERO, 2, "El descuento")
        if descuento < 0:
            raise ValidationError("El descuento no puede ser negativo.")
        if venta.descuento_documento_tipo == TipoDescuento.PORCENTAJE and descuento > 100:
            raise ValidationError("El descuento va de 0 a 100 %.")
        venta.descuento_documento = descuento
    except ValidationError as error:
        errores["descuento_documento"] = error.messages
    if venta.fiscal_documento:
        try:
            ConfiguracionFiscal.desde_dict(venta.fiscal_documento)
            venta.fiscal_documento = texto_fiscal(venta.fiscal_documento)
        except (ErrorImpuestos, TypeError, AttributeError, ValueError) as error:
            errores["fiscal_documento"] = f"Configuración fiscal inválida: {error}"
    else:
        venta.fiscal_documento = None
    if errores:
        raise ValidationError(errores)


def _revisar_encabezado(venta: Venta, *, revisar_fecha: bool, revisar_cliente: bool) -> None:
    """Valida y completa el encabezado (método y forma de pago, uso del CFDI, tipo de cambio). ValidationError por
    campo."""
    errores = {}
    cliente = venta.cliente if venta.cliente_id else None
    if cliente is None:
        errores["cliente"] = "Elige el cliente."
    elif revisar_cliente and not (cliente.activo and cliente.es_cliente):
        errores["cliente"] = f"«{cliente}» no está activo como cliente."
    if venta.direccion_entrega_id and cliente and venta.direccion_entrega.contacto_id != cliente.pk:
        errores["direccion_entrega"] = "Esa dirección es de otro contacto."
    if venta.moneda == Moneda.MXN:
        venta.tipo_cambio = Decimal("1")
    elif not venta.tipo_cambio or venta.tipo_cambio <= 0 or venta.tipo_cambio == 1:
        errores["tipo_cambio"] = f"Escribe el tipo de cambio de {venta.moneda} a pesos."
    if venta.lista_id and venta.lista.moneda != venta.moneda:
        errores["lista"] = f"La lista «{venta.lista}» es en {venta.lista.moneda} y la venta en {venta.moneda}."
    if venta.condicion == Condicion.CONTADO:
        venta.dias_credito = 0
    elif not venta.dias_credito:
        errores["dias_credito"] = "Escribe cuántos días de crédito."
    venta.metodo_pago = venta.metodo_pago or (
        MetodoPago.PPD if venta.condicion == Condicion.CREDITO else MetodoPago.PUE
    )
    if venta.metodo_pago == MetodoPago.PPD:
        # Anexo 20: con pago en parcialidades o diferido la forma de pago del comprobante es 99 (por definir).
        if venta.forma_pago and venta.forma_pago != FormaPago.C99:
            errores["forma_pago"] = "Con pago diferido (PPD) la forma de pago es «99 Por definir»."
        venta.forma_pago = FormaPago.C99
    if not venta.uso_cfdi and cliente is not None:
        venta.uso_cfdi = cliente.uso_cfdi
    if revisar_fecha and venta.fecha:
        desde, hasta = limites_fecha()
        if not desde <= venta.fecha <= hasta:
            errores["fecha"] = f"Revisa la fecha: va del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}."
    if venta.vigencia and venta.fecha and venta.vigencia < venta.fecha:
        errores["vigencia"] = "La vigencia no puede terminar antes de la fecha de la cotización."
    try:
        _revisar_documento(venta)
    except ValidationError as error:
        errores.update(error.message_dict)
    if errores:
        raise ValidationError(errores)


def _resumen_partidas(partidas) -> str:
    texto = "; ".join(f"{p.cantidad.normalize():f} × {abreviar(p.descripcion, 40)}" for p in partidas)
    return texto[:300] or "Sin partidas"


def _db() -> str:
    """La base de escritura del router: las transacciones y los candados van ahí."""
    return router.db_for_write(Venta)


def _bloquear(venta: Venta) -> Venta:
    # of=("self",): Postgres no bloquea el lado nulo de un LEFT JOIN (direccion_entrega es opcional) y lanzaba
    # NotSupportedError en cada transición; el candado solo hace falta en la venta.
    return Venta.objects.select_for_update(of=("self",)).select_related("cliente", "direccion_entrega").get(pk=venta.pk)


def guardar_borrador(venta: Venta | None, usuario, datos: dict, partidas: list[DatosPartida] | None, *, token=None,
                     organizacion=None, padre: Venta | None = None):  # fmt: skip
    """Da de alta (venta None) o corrige un borrador: encabezado (`datos`, solo las llaves dadas de CAMPOS_VENTA) y,
    si se pasan, todas sus partidas en orden (las que no vengan se quitan). Recalcula con djangom.impuestos.

    El alta lleva `organizacion` o, sin ella, la activa (organizacion.para_alta); después ya no cambia.

    El alta toma el folio de cotización y es idempotente por `token`: el mismo formulario enviado dos veces devuelve
    la venta ya creada (Creativo, token_alta, auditoría 2026-10-09). Si los dos envíos llegan a la vez, los dos ven
    que el token no existe y el segundo choca con la clave única al guardar: se devuelve la venta del primero.

    `padre` (solo en el alta, lo pasa `nueva_version`): la versión siguiente de esa cotización, con su folio y «-V<n>»
    en vez de un folio nuevo de la serie.
    """
    try:
        return _guardar_borrador(venta, usuario, datos, partidas, token, organizacion, padre)
    except IntegrityError:
        if venta is None and token and (ya := Venta.objects.filter(token_alta=token).first()) is not None:
            return ya
        raise


CAMPOS_PARTIDA = [f.name for f in PartidaVenta._meta.concrete_fields if not f.primary_key]


def _guardar_partidas(preparadas: list[PartidaVenta]) -> None:
    """Las altas en un INSERT y los cambios en un UPDATE, con los mismos campos que escribía save() en cada una
    (banco de carga 2026-10-31: hasta 200 save() con la venta bloqueada)."""
    PartidaVenta.objects.bulk_create([p for p in preparadas if p.pk is None])
    PartidaVenta.objects.bulk_update([p for p in preparadas if p.pk is not None], CAMPOS_PARTIDA)


def _guardar_borrador(venta, usuario, datos, partidas, token, organizacion, padre=None):
    with transaction.atomic(using=_db()):
        if venta is None:
            if token and (ya := Venta.objects.filter(token_alta=token).first()) is not None:
                return ya
            venta = Venta(
                creado_por=usuario, vendedor=usuario, token_alta=token or None,
                organizacion=organizacion or para_alta(usuario),
            )  # fmt: skip
            antes = None
        else:
            venta = _bloquear(venta)
            if not venta.editable:
                raise TransicionInvalida(f"Solo se edita un borrador; esta venta está {_estado(venta)}.")
            antes = foto(venta, CAMPOS_AUDITADOS)
            partidas_antes = _resumen_partidas(venta.partidas.all())
        fecha_antes, cliente_antes = venta.fecha, venta.cliente_id
        for campo, valor in datos.items():
            if campo not in CAMPOS_VENTA and campo not in CAMPOS_DOCUMENTO:
                raise ValueError(f"guardar_borrador no escribe «{campo}».")
            setattr(venta, campo, valor)
        if antes is None and not venta.vigencia and venta.fecha:
            venta.vigencia = venta.fecha + timedelta(days=ajuste("VENTAS_VIGENCIA_DIAS", 15))
        _revisar_encabezado(
            venta, revisar_fecha=antes is None or venta.fecha != fecha_antes,
            revisar_cliente=antes is None or venta.cliente_id != cliente_antes,
        )  # fmt: skip
        if partidas is None:
            preparadas = list(venta.partidas.all()) if venta.pk else []
        else:
            preparadas = preparar(venta, partidas)
        aplicar_montos(venta, preparadas, calculo(preparadas, venta.moneda, venta=venta))
        if antes is None and padre is not None:
            venta.padre, venta.version = padre, padre.version + 1
            venta.folio = f"{padre.folio_base}-V{venta.version}"
        elif antes is None:
            venta.folio = folio(
                "VENTAS_SERIE_COTIZACION", "cotizaciones", "VENTAS_PREFIJO_COTIZACION", "COT-", venta.fecha,
                venta.organizacion,
            )  # fmt: skip
        venta.save()
        if partidas is not None:
            venta.partidas.exclude(pk__in=[p.pk for p in preparadas if p.pk]).delete()
            for orden, partida in enumerate(preparadas, start=1):
                partida.venta, partida.orden = venta, orden
            _guardar_partidas(preparadas)
        if antes is None:
            registrar(
                venta, usuario, Evento.CREADO, nota=f"Cotización {venta.folio}.", datos={"total": str(venta.total)}
            )
        else:
            cambios = cambios_entre(antes, venta, CAMPOS_AUDITADOS)
            despues = _resumen_partidas(preparadas)
            if despues != partidas_antes:
                cambios["Partidas"] = [partidas_antes, despues]
            registrar(venta, usuario, Evento.CAMPO, cambios)
    return venta


def vista_previa(venta: Venta, partidas: list[DatosPartida]):
    """(partidas preparadas, documento) sin guardar nada: el recálculo de la captura en el servidor."""
    _revisar_documento(venta)
    preparadas = preparar(venta, partidas)
    documento = calculo(preparadas, venta.moneda, venta=venta)
    aplicar_montos(venta, preparadas, documento)
    return preparadas, documento


def _datos_de(partida: PartidaVenta) -> DatosPartida:
    return DatosPartida(
        producto=partida.producto, descripcion=partida.descripcion, cantidad=partida.cantidad,
        precio_unitario=partida.precio_unitario, descuento_porcentaje=partida.descuento_porcentaje, id=partida.pk,
    )  # fmt: skip


def agregar_partida(venta: Venta, usuario, datos: DatosPartida) -> PartidaVenta:
    """Agrega una partida al final del borrador y recalcula."""
    with transaction.atomic(using=_db()):
        venta = _bloquear(venta)
        actuales = [_datos_de(p) for p in venta.partidas.select_related("producto")]
        venta = guardar_borrador(venta, usuario, {}, [*actuales, datos])
        return venta.partidas.order_by("-orden").first()


def _partidas_bloqueadas(partida: PartidaVenta) -> tuple[Venta, list[DatosPartida]]:
    """La venta bloqueada y sus partidas leídas ya con el candado: leídas antes, se perdería en silencio lo que otra
    pestaña agregó o quitó entre la lectura y el guardado (guardar_borrador quita las que no vienen)."""
    venta = _bloquear(partida.venta)
    lista = [_datos_de(p) for p in venta.partidas.select_related("producto")]
    if not any(d.id == partida.pk for d in lista):
        raise TransicionInvalida("Esa partida ya no está en la venta: otra persona la quitó.")
    return venta, lista


def quitar_partida(partida: PartidaVenta, usuario) -> Venta:
    with transaction.atomic(using=_db()):
        venta, lista = _partidas_bloqueadas(partida)
        return guardar_borrador(venta, usuario, {}, [d for d in lista if d.id != partida.pk])


def mover_partida(partida: PartidaVenta, usuario, posicion: int) -> Venta:
    """Lleva la partida a `posicion` (desde 1) y recorre las demás."""
    with transaction.atomic(using=_db()):
        venta, lista = _partidas_bloqueadas(partida)
        actual = next(i for i, d in enumerate(lista) if d.id == partida.pk)
        lista.insert(max(0, min(posicion - 1, len(lista) - 1)), lista.pop(actual))
        return guardar_borrador(venta, usuario, {}, lista)


def _estado(venta: Venta) -> str:
    return venta.get_estado_display().lower()


def _exigir(venta: Venta, destino: str, accion: str) -> None:
    if not venta.puede_pasar_a(destino):
        raise TransicionInvalida(f"No se puede {accion}: está {_estado(venta)}.")


def _cambiar_estado(venta: Venta, usuario, destino: str, nota: str = "", datos: dict | None = None) -> None:
    antes = foto(venta, ["estado"])
    venta.estado = destino
    venta.save()
    registrar(
        venta, usuario, Evento.ESTADO, cambios_entre(antes, venta, ["estado"]), nota, estado="estado", datos=datos
    )


def _congelar_cliente(venta: Venta) -> None:
    """Los datos fiscales del cliente y el texto de la dirección como están hoy (ver Venta.datos_cliente)."""
    c = venta.cliente
    venta.datos_cliente = {
        "nombre": c.nombre, "razon_social": c.razon_social, "rfc": c.rfc, "regimen_fiscal": c.regimen_fiscal,
        "cp_fiscal": c.cp_fiscal, "correo": c.correo,
    }  # fmt: skip
    venta.entrega_en = venta.direccion_entrega.texto if venta.direccion_entrega_id else ""


def _exigir_sin_notas(venta: Venta, accion: str) -> None:
    """Lo devuelto con una nota ya volvió al almacén: revertir la entrega entera lo metería dos veces."""
    if PartidaNota.objects.filter(partida__venta=venta, nota__estado=EstadoNota.VIGENTE).exists():
        raise TransicionInvalida(f"Tiene notas de crédito vigentes: cancélalas antes de {accion}.")


def _exigir_partidas(venta: Venta, accion: str) -> None:
    if not venta.partidas.exists():
        raise TransicionInvalida(f"Agrega al menos una partida antes de {accion}.")


def enviar(venta: Venta, usuario, nota: str = "") -> Venta:
    """Borrador → enviada: la cotización queda congelada (ya no se edita) con los datos del cliente de hoy."""
    with transaction.atomic(using=_db()):
        venta = _bloquear(venta)
        _exigir(venta, E.ENVIADA, "enviar")
        _exigir_partidas(venta, "enviarla")
        _congelar_cliente(venta)
        venta.enviada_el = timezone.now()
        _cambiar_estado(venta, usuario, E.ENVIADA, nota)
    return venta


def reabrir(venta: Venta, usuario, nota: str = "") -> Venta:
    """Enviada → borrador, para corregirla (el cliente pidió cambios). La bitácora conserva que ya se había enviado."""
    with transaction.atomic(using=_db()):
        venta = _bloquear(venta)
        if venta.estado != E.ENVIADA:
            raise TransicionInvalida(f"Solo una cotización enviada vuelve a borrador; esta está {_estado(venta)}.")
        _cambiar_estado(venta, usuario, E.BORRADOR, nota)
    return venta


def entregado_por_partida(venta: Venta) -> dict[int, Decimal]:
    """{pk de partida: cantidad entregada} contando solo las entregas vigentes (no revertidas)."""
    filas = (
        PartidaEntrega.objects.filter(partida__venta=venta, entrega__estado=EstadoEntrega.REGISTRADA)
        .values("partida").annotate(suma=Sum("cantidad"))
    )  # fmt: skip
    return {f["partida"]: f["suma"] for f in filas}


def pendientes(venta: Venta) -> dict[int, Decimal]:
    """{pk de partida: cantidad que falta entregar}, sin las ya completas. Lo acreditado ya no se entrega y lo que regresó
    deja de contar como entregado."""
    entregado = entregado_por_partida(venta)
    faltan = {p.pk: p.cantidad - entregado.get(p.pk, CERO) for p in venta.partidas.all()}
    filas = (
        PartidaNota.objects.filter(partida__venta=venta, nota__estado=EstadoNota.VIGENTE)
        .order_by().values("partida").annotate(cantidad=Sum("cantidad"), regresa=Sum("regresa"))
    )  # fmt: skip
    for fila in filas:
        faltan[fila["partida"]] += fila["regresa"] - fila["cantidad"]
    return {pk: cantidad for pk, cantidad in faltan.items() if cantidad > 0}


def aceptar(venta: Venta, usuario, nota: str = "", *, reservar: bool = True) -> Venta:
    """Borrador o enviada → pedido: toma el folio de pedido y, con inventario, reserva lo que se va a entregar.
    `reservar=False`: lo que sale en el acto de otro almacén (mostrador) no aparta nada en el almacén por defecto."""
    with transaction.atomic(using=_db()):
        venta = _bloquear(venta)
        _exigir(venta, E.ACEPTADA, "aceptar como pedido")
        _exigir_partidas(venta, "aceptarla")
        _congelar_cliente(venta)
        venta.aceptada_el = timezone.now()
        venta.folio_pedido = folio(
            "VENTAS_SERIE_PEDIDO", "pedidos", "VENTAS_PREFIJO_PEDIDO", "PED-", timezone.localdate(), venta.organizacion
        )
        _cambiar_estado(venta, usuario, E.ACEPTADA, nota, datos={"folio_pedido": venta.folio_pedido})
        if reservar:
            inventario.sincronizar_reservas(venta, usuario, pendientes(venta))
    return venta


def _estado_por_entregas(venta: Venta) -> str:
    if venta.partidas.exists() and not pendientes(venta):
        return E.ENTREGADA
    return E.ENTREGA_PARCIAL if any(entregado_por_partida(venta).values()) else E.ACEPTADA


def _mover_por_entregas(venta: Venta, usuario, nota: str, datos: dict, *, reservar: bool = True) -> None:
    nuevo = _estado_por_entregas(venta)
    venta.entregada_el = timezone.now() if nuevo == E.ENTREGADA else None
    if nuevo != venta.estado:
        _cambiar_estado(venta, usuario, nuevo, nota, datos)
    else:
        venta.save()
        registrar(venta, usuario, Evento.NOTA, nota=nota, datos=datos)
    inventario.sincronizar_reservas(venta, usuario, pendientes(venta) if reservar else {})


def registrar_entrega(venta: Venta, usuario, cantidades: dict, *, fecha=None, notas: str = "", almacen_id=None,
                      reservar: bool = True):  # fmt: skip
    """Registra lo que sale ahora de un pedido ({pk de partida: cantidad}; ceros y vacíos se ignoran). No deja
    entregar más de lo que falta de cada partida. Con inventario, cada partida inventariable lleva su salida.
    `reservar=False`: lo que falte no se vuelve a apartar ni se toca el almacén por defecto (ver `aceptar`).
    ValidationError con la llave `cantidad_<pk>` en la partida que no cuadra."""
    with transaction.atomic(using=_db()):
        venta = _bloquear(venta)
        if venta.estado not in (E.ACEPTADA, E.ENTREGA_PARCIAL):
            raise TransicionInvalida(f"Solo un pedido por entregar recibe entregas; esta venta está {_estado(venta)}.")
        partidas = {p.pk: p for p in venta.partidas.all()}
        faltan = pendientes(venta)
        errores, salen = {}, {}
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
                errores[f"cantidad_{pk}"] = [f"De «{partidas[pk].descripcion[:60]}» solo falta entregar {falta:f}."]
            elif cantidad:
                salen[pk] = cantidad
        fecha = fecha or timezone.localdate()
        if fecha > timezone.localdate():
            errores["fecha"] = ["La entrega no puede ser de una fecha futura."]
        elif venta.aceptada_el and fecha < timezone.localdate(venta.aceptada_el):
            errores["fecha"] = ["La entrega no puede ser de antes de que se aceptara el pedido."]
        if errores:
            raise ValidationError(errores)
        if not salen:
            raise ValidationError("Escribe cuánto se entrega de al menos una partida.")
        numero = (venta.entregas.aggregate(n=Max("numero"))["n"] or 0) + 1
        entrega = Entrega.objects.create(
            venta=venta, numero=numero, fecha=fecha, notas=(notas or "").strip(), almacen_id=almacen_id,
            creado_por=usuario,
        )  # fmt: skip
        PartidaEntrega.objects.bulk_create(
            [PartidaEntrega(entrega=entrega, partida=partidas[pk], cantidad=c) for pk, c in salen.items()]
        )
        inventario.salidas(entrega, usuario, reservas=reservar)
        detalle = "; ".join(f"{c.normalize():f} × {abreviar(partidas[pk].descripcion, 40)}" for pk, c in salen.items())
        _mover_por_entregas(venta, usuario, f"Entrega {numero}: {detalle}", {"entrega": numero}, reservar=reservar)
    return entrega


def revertir_entrega(entrega: Entrega, usuario, motivo: str, *, reservar: bool = True) -> Entrega:
    """Deshace una entrega equivocada: queda como revertida (con su motivo), sus salidas de inventario se revierten
    y la venta vuelve al estado que dicen las entregas que quedan. `reservar=False`: lo que vuelve a faltar no se
    aparta (una venta que se cancela enseguida; apartarlo podría fallar en un almacén por defecto sin existencia)."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe por qué se revierte la entrega."})
    with transaction.atomic(using=_db()):
        venta = _bloquear(entrega.venta)
        entrega = Entrega.objects.select_for_update().get(pk=entrega.pk)
        if not entrega.vigente:
            raise TransicionInvalida(f"La entrega {entrega.numero} ya estaba revertida.")
        if venta.estado == E.CANCELADA:
            raise TransicionInvalida("La venta está cancelada.")
        _exigir_sin_notas(venta, "revertir la entrega")
        inventario.revertir(entrega, usuario, motivo)
        entrega.estado, entrega.revertida_el, entrega.motivo_reversion = EstadoEntrega.REVERTIDA, timezone.now(), motivo
        entrega.save(update_fields=["estado", "revertida_el", "motivo_reversion"])
        _mover_por_entregas(
            venta, usuario, f"Se revirtió la entrega {entrega.numero}: {motivo}", {"revertida": entrega.numero},
            reservar=reservar,
        )  # fmt: skip
    return entrega


def cancelar(venta: Venta, usuario, motivo: str) -> Venta:
    """Cancela con motivo y libera las reservas. Con entregas vigentes no se puede: primero se revierten (lo que ya
    salió no regresa al almacén solo porque la venta se cancele)."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo de la cancelación."})
    with transaction.atomic(using=_db()):
        venta = _bloquear(venta)
        vigentes = venta.entregas.filter(estado=EstadoEntrega.REGISTRADA).count()
        if venta.estado == E.CANCELADA:
            raise TransicionInvalida("Ya estaba cancelada.")
        _exigir_sin_notas(venta, "cancelar")
        if vigentes:
            plural = "s" if vigentes > 1 else ""
            raise TransicionInvalida(
                f"Tiene {vigentes} entrega{plural} registrada{plural}: reviértela{plural} antes de cancelar."
            )
        _exigir(venta, E.CANCELADA, "cancelar")
        venta.cancelada_el, venta.motivo_cancelacion = timezone.now(), motivo
        _cambiar_estado(venta, usuario, E.CANCELADA, motivo)
        inventario.sincronizar_reservas(venta, usuario, {})
    return venta


COPIAR = ("cliente", "direccion_entrega", "lista", "moneda", "tipo_cambio", "condicion", "dias_credito", "metodo_pago",
          "forma_pago", "uso_cfdi", "notas", "notas_internas", *CAMPOS_DOCUMENTO)  # fmt: skip


def _partidas_de_copia(venta: Venta, *, precios_de_hoy: bool) -> list[DatosPartida]:
    originales = list(venta.partidas.select_related("producto"))
    precios = {}
    if precios_de_hoy:
        con_producto = [(p.producto, p.cantidad) for p in originales if p.producto is not None]
        precios = _sugeridos(venta.lista, None, con_producto)
    partidas = []
    for p in originales:
        precio = None
        if not precios_de_hoy or p.producto is None or not precios[(p.producto.pk, p.cantidad)].monto:
            precio = p.precio_unitario
        partidas.append(DatosPartida(
            producto=p.producto, descripcion=p.descripcion, cantidad=p.cantidad, precio_unitario=precio,
            descuento_porcentaje=p.descuento_porcentaje, fiscal=p.fiscal if p.producto is None else None,
        ))  # fmt: skip
    return partidas


def duplicar(venta: Venta, usuario) -> Venta:
    """Un borrador nuevo con el mismo cliente, condiciones y partidas. Los productos van con el precio de hoy, como
    «Repetir» de Creativo (H84); si el producto ya no tiene precio de catálogo, con el de la venta original. La
    partida libre conserva su precio y su configuración fiscal. La copia es otra cotización: versión 1, sin cadena."""
    partidas = _partidas_de_copia(venta, precios_de_hoy=True)
    datos = {campo: getattr(venta, campo) for campo in COPIAR}
    datos.update(fecha=timezone.localdate(), vendedor=usuario)
    with transaction.atomic(using=_db()):
        copia = guardar_borrador(None, usuario, datos, partidas, organizacion=venta.organizacion)
        registrar(copia, usuario, Evento.NOTA, nota=f"Copia de {venta}.", datos={"copia_de": venta.pk})
    return copia


def nueva_version(venta: Venta, usuario, nota: str = "") -> Venta:
    """La versión siguiente de una cotización enviada (el cliente pidió cambios y la enviada debe quedar como se le
    mandó): un borrador con el folio de la primera más «-V<n>», las mismas partidas a los mismos precios (es la misma
    negociación, no una copia con los precios de hoy) y el mismo vendedor. La anterior queda «reemplazada», sin más
    transiciones. Las oportunidades de djangom.embudo enlazadas a la anterior pasan a la nueva
    (embudo.seguir_documento); la que se desligó antes ya no apunta a ninguna versión y no la sigue (coebsa 2f139db).

    La anterior va con candado mientras se copia: dos «Nueva versión» a la vez dan una versión y un TransicionInvalida,
    no dos hijas de la misma (coebsa servicios.nueva_version)."""
    with transaction.atomic(using=_db()):
        anterior = bloquear(Venta.objects.select_related("cliente", "direccion_entrega")).get(pk=venta.pk)
        if not anterior.puede_pasar_a(E.REEMPLAZADA):
            raise TransicionInvalida(
                f"Solo una cotización enviada tiene versión nueva; {anterior} está {_estado(anterior)}."
            )
        datos = {campo: getattr(anterior, campo) for campo in COPIAR}
        datos.update(fecha=timezone.localdate(), vendedor=anterior.vendedor)
        partidas = _partidas_de_copia(anterior, precios_de_hoy=False)
        nueva = guardar_borrador(None, usuario, datos, partidas, organizacion=anterior.organizacion, padre=anterior)
        registrar(nueva, usuario, Evento.NOTA, nota=f"Versión {nueva.version} de {anterior}.",
                  datos={"version_de": anterior.pk})  # fmt: skip
        _cambiar_estado(anterior, usuario, E.REEMPLAZADA, nota or f"Reemplazada por {nueva.folio}.")
        if apps.is_installed("djangom.embudo"):
            from djangom.embudo import servicios as embudo

            embudo.seguir_documento(anterior, nueva, usuario)
    return nueva
