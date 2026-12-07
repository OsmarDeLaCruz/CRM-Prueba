"""Escrituras de abasto: solicitudes de compra, órdenes desde solicitudes, doble firma y recepción.

La orden de compra es de djangom.compras (guardar_borrador, enviar, recibir, cancelar); aquí se envuelve con lo de
COEBSA. La recepción mete la entrada a inventario (djangoM, al costo de la orden o al de la factura si se corrigió),
actualiza el último costo del producto y aparta lo recibido para la OT o el cliente que lo pidió.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from djangom.auditoria import Evento, cambios_entre, foto, historial, registrar
from djangom.catalogo import servicios as catalogo
from djangom.compras import servicios as compras
from djangom.compras.models import EstadoRecepcion, OrdenCompra, PartidaCompra, PartidaRecepcion
from djangom.documentos.servicios import decimal_de
from djangom.formato import precio
from djangom.inventario.models import Existencia
from djangom.sat import Moneda

from nucleo import roles
from nucleo.folios import folio
from nucleo.montos import a_mxn

from .models import (
    POR_ATENDER,
    Autorizador,
    EstadoSolicitud,
    FichaOrdenCompra,
    FichaPartidaCompra,
    FichaProveedor,
    FichaRecepcion,
    OrigenSolicitud,
    PartidaSolicitud,
    SolicitudCompra,
    Urgencia,
)

S = EstadoSolicitud
CERO = Decimal("0")
ANTES_DE_COMPRA = (S.PENDIENTE, S.EN_COTIZACION, S.AUTORIZADA)


def crear_solicitud(usuario, *, razon_social, partidas: list[dict], origen=OrigenSolicitud.MANUAL, cliente=None,
                    orden_trabajo=None, cotizacion=None, urgencia="normal", notas="",
                    proveedor_sugerido=None) -> SolicitudCompra:  # fmt: skip
    """`partidas`: dicts con producto o descripción, cantidad y, si vienen de ahí, material_ot o partida_venta."""
    if not partidas:
        raise ValidationError("Una solicitud de compra lleva al menos una partida.")
    with transaction.atomic():
        solicitud = SolicitudCompra.objects.create(
            folio=folio(razon_social, "solicitud_compra"), razon_social=razon_social, solicitante=usuario,
            cliente=cliente, orden_trabajo=orden_trabajo, cotizacion=cotizacion, origen=origen, urgencia=urgencia,
            notas=notas, proveedor_sugerido=proveedor_sugerido,
        )  # fmt: skip
        for p in partidas:
            producto = p.get("producto")
            PartidaSolicitud.objects.create(
                solicitud=solicitud, producto=producto, codigo=p.get("codigo") or (producto.codigo if producto else ""),
                descripcion=p.get("descripcion") or (producto.nombre if producto else ""), cantidad=p["cantidad"],
                material_ot=p.get("material_ot"), partida_venta=p.get("partida_venta"),
            )  # fmt: skip
        n = len(partidas)
        registrar(solicitud, usuario, Evento.CREADO,
                  nota=f"{n} {'partida' if n == 1 else 'partidas'}, origen {OrigenSolicitud(origen).label.lower()}")  # fmt: skip
    return solicitud


def cambiar_estado_solicitud(solicitud: SolicitudCompra, usuario, destino: str, motivo: str = "") -> SolicitudCompra:
    """Transición válida (TRANSICIONES_SOLICITUD) con bitácora. Rechazar y cancelar piden motivo."""
    motivo = (motivo or "").strip()
    if destino in (S.RECHAZADA, S.CANCELADA) and not motivo:
        raise ValidationError({"motivo": "Escribe el motivo."})
    with transaction.atomic():
        solicitud = SolicitudCompra.objects.select_for_update().get(pk=solicitud.pk)
        if not solicitud.puede_pasar_a(destino):
            raise ValidationError(
                f"La solicitud {solicitud.folio} está {solicitud.get_estado_display().lower()}: no pasa a "
                f"{S(destino).label.lower()}."
            )
        antes = foto(solicitud, ["estado"])
        solicitud.estado = destino
        if destino == S.RECHAZADA:
            solicitud.motivo_rechazo = motivo
        if destino in (S.AUTORIZADA, S.EN_COTIZACION, S.RECHAZADA):
            solicitud.atendida_por = usuario
        solicitud.save()
        registrar(solicitud, usuario, Evento.ESTADO, cambios_entre(antes, solicitud, ["estado"]), motivo, estado="estado")
    return solicitud


def cancelar_pendientes(usuario, motivo: str, **filtro) -> int:
    """Cancela las solicitudes por atender (aún sin orden de compra) que cumplan `filtro`."""
    pendientes = SolicitudCompra.objects.filter(estado__in=[S.PENDIENTE, S.EN_COTIZACION, S.AUTORIZADA], **filtro)
    n = 0
    for solicitud in pendientes:
        cambiar_estado_solicitud(solicitud, usuario, S.CANCELADA, motivo)
        n += 1
    return n


def retirar_material_ot(material, usuario, motivo: str) -> None:
    """Saca de sus solicitudes las partidas de un material de OT que se quita, para que no se compre de más. Si la
    solicitud se queda sin partidas, se cancela. Una partida ya ordenada (o de una solicitud ya en compra) rechaza
    el quitar: la orden de compra no se toca desde aquí, Compras la resuelve primero. Lo ya recibido tampoco se quita."""
    with transaction.atomic():
        # Primero la solicitud: si Compras la está ordenando, este quitar espera y lee su estado ya confirmado.
        list(SolicitudCompra.objects.select_for_update().filter(
            pk__in=PartidaSolicitud.objects.filter(material_ot=material).values("solicitud_id")
        ))  # fmt: skip
        partidas = list(
            PartidaSolicitud.objects.select_for_update(of=("self",)).select_related("solicitud")
            .filter(material_ot=material).exclude(solicitud__estado__in=[S.CANCELADA, S.RECHAZADA])
        )  # fmt: skip
        for p in partidas:
            if PartidaRecepcion.objects.filter(partida=p.partida_compra_id, recepcion__estado=EstadoRecepcion.REGISTRADA).exists():
                raise ValidationError(
                    f"El material ya llegó (solicitud {p.solicitud.folio}): lo recibido no se quita de la orden de "
                    "trabajo. Si algo sigue pendiente, avisa a Compras."
                )
            if p.cantidad_ordenada > 0 or p.solicitud.estado not in ANTES_DE_COMPRA:
                raise ValidationError(
                    f"El material ya está en compra (solicitud {p.solicitud.folio}): avisa a Compras para "
                    "quitarlo de la orden y vuelve a intentar."
                )
        for p in partidas:
            solicitud = p.solicitud
            p.delete()
            nota = f"Se quitó de la solicitud: {p.descripcion} (material de la OT cancelado)"
            if solicitud.partidas.exists():
                registrar(solicitud, usuario, Evento.NOTA, nota=nota)
            else:
                cambiar_estado_solicitud(
                    solicitud, usuario, S.CANCELADA, f"{nota}; la solicitud se quedó sin partidas. {motivo}".strip()
                )


def descuento_fijo_de(proveedor_id) -> Decimal:
    ficha = FichaProveedor.objects.filter(pk=proveedor_id).first()
    return ficha.descuento_fijo if ficha else CERO


def descuentos_fijos() -> dict[str, str]:
    """{id del proveedor: descuento} de los que tienen uno, para precargarlo en la captura."""
    filas = FichaProveedor.objects.filter(descuento_fijo__gt=0).values_list("contacto_id", "descuento_fijo")
    return {str(pk): f"{descuento.normalize():f}" for pk, descuento in filas}


def _folio_de_empresa(orden: OrdenCompra, razon_social) -> None:
    """djangoM numera todas las órdenes en una sola serie y no conoce la razón social: el folio con prefijo reemplaza
    al suyo en la misma transacción del alta, antes de que nadie lo vea. Aquel número se gasta sin consecuencias."""
    orden.folio = folio(razon_social, "orden_compra", fecha=orden.fecha)
    orden.save(update_fields=["folio", "actualizado"])
    historial(orden).filter(evento=Evento.CREADO).update(nota=f"Orden de compra {orden.folio}.")


def costos_para_orden(productos, razon_social=None) -> dict:
    """{pk de producto: costo de partida para una orden nueva}. `Producto.costo` queda neto de descuento porque de ahí
    sale el margen, pero la partida guarda el costo antes de descuento: si ese costo vino de la última recepción con
    descuento, se regresa al bruto para no descontarlo dos veces. Editado a mano o sin descuento, va tal cual.
    Incluye recepciones revertidas: revertir no le regresa su costo anterior al producto.
    Sin `Producto.costo`, el último de la ficha si está en pesos, la moneda de estas órdenes; ya viene antes de descuento.
    Sin ninguno, el promedio del almacén de `razon_social`, en pesos; no se sabe si hubo descuento y se toma tal cual."""
    from almacen.models import FichaProducto

    productos = list(productos)
    sin_costo = [p for p in productos if not p.costo]
    fichas = {f.producto_id: f.costo_ultimo for f in FichaProducto.objects.filter(
        producto__in=sin_costo, moneda_costo=Moneda.MXN, costo_ultimo__gt=0)}  # fmt: skip
    promedios = {}
    if razon_social is not None and razon_social.almacen_id:
        promedios = dict(Existencia.objects.filter(
            producto__in=sin_costo, almacen_id=razon_social.almacen_id, costo_promedio__gt=0,
        ).values_list("producto_id", "costo_promedio"))  # fmt: skip
    ultimas = (
        PartidaRecepcion.objects.filter(partida__producto__in=productos).order_by()
        .values("partida__producto").annotate(ultima=Max("pk")).values_list("ultima", flat=True)
    )  # fmt: skip
    recibidas = {
        r.partida.producto_id: r for r in PartidaRecepcion.objects.filter(pk__in=list(ultimas)).select_related("partida")
    }
    costos = {}
    for producto in productos:
        costo, recibida = producto.costo, recibidas.get(producto.pk)
        descuento = recibida.partida.descuento_porcentaje if recibida else None
        if recibida and recibida.costo_unitario == costo and descuento and descuento < 100:
            costo = (costo / (1 - descuento / 100)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        costos[producto.pk] = costo or fichas.get(producto.pk) or promedios.get(producto.pk, costo)
    return costos


def costo_para_orden(producto):
    return costos_para_orden([producto])[producto.pk]


def costo_neto_de_ficha(ficha):
    """Lo pagado por pieza, en la moneda de la ficha. `costo_ultimo` guarda lo de antes de descuento porque de ahí parte
    la siguiente orden: si salió de la última recepción (su neto en pesos cuadra con ella) se le quita su descuento;
    capturado a mano después, va tal cual."""
    recibida = (
        PartidaRecepcion.objects.filter(partida__producto=ficha.producto_id).select_related("partida__orden")
        .order_by("-pk").first()
    )  # fmt: skip
    if recibida is None or not recibida.partida.descuento_porcentaje:
        return ficha.costo_ultimo
    orden = recibida.partida.orden
    neto = ficha.costo_ultimo * (100 - recibida.partida.descuento_porcentaje) / 100
    cuatro = Decimal("0.0001")
    if orden.moneda != ficha.moneda_costo or (neto * orden.tipo_cambio).quantize(cuatro, ROUND_HALF_UP) != recibida.costo_unitario:
        return ficha.costo_ultimo
    return neto.quantize(cuatro, ROUND_HALF_UP)


def llenar_costos_en_blanco(partidas, moneda, razon_social=None) -> None:
    """Sin costo capturado, djangoM toma `Producto.costo`, que está neto, y la partida lo descontaría otra vez. Ese costo
    es en pesos: en otra moneda se deja vacío para que djangoM pida escribirlo."""
    if moneda != Moneda.MXN:
        return
    en_blanco = [d for d in partidas if d.producto and d.costo_unitario in (None, "")]
    costos = costos_para_orden((d.producto for d in en_blanco), razon_social)
    for datos in en_blanco:
        datos.costo_unitario = costos[datos.producto.pk]


def _costo_de_componente(partida_solicitud, moneda):
    """El costo capturado en el acoplamiento del que salió el material, solo en la moneda de la orden: el tipo de cambio
    con que se capturó no se conoce y convertirlo a ciegas escondería el aviso de «sin costo»."""
    material = partida_solicitud.material_ot
    componente = material.componente if material else None
    return componente.costo_unitario if componente and componente.moneda == moneda else None


def oc_desde_solicitudes(usuario, *, razon_social, proveedor, solicitudes) -> OrdenCompra:
    """Una orden en borrador con lo pendiente por ordenar de cada solicitud autorizada (todas de `razon_social`), al
    costo conocido antes de descuento (0 si no hay: el comprador lo corrige) y con el descuento fijo del proveedor. Las
    solicitudes pasan a «en compra»."""
    solicitudes = list(solicitudes)
    if not solicitudes:
        raise ValidationError("Elige al menos una solicitud.")
    if any(s.razon_social_id != razon_social.pk for s in solicitudes):
        raise ValidationError("Las solicitudes de una orden son de una sola razón social.")
    with transaction.atomic():
        renglones = []
        vigentes = SolicitudCompra.objects.select_for_update().order_by("pk").in_bulk([s.pk for s in solicitudes])
        solicitudes = [vigentes[s.pk] for s in solicitudes]
        for s in solicitudes:
            if s.estado != S.AUTORIZADA:
                raise ValidationError(
                    f"La solicitud {s.folio} está {s.get_estado_display().lower()}: la orden se genera de una "
                    "solicitud autorizada."
                )
            for p in s.partidas.select_related("producto", "material_ot__componente"):
                if p.por_ordenar > 0:
                    renglones.append(p)
        if not renglones:
            raise ValidationError("No hay nada pendiente por ordenar.")
        descuento = descuento_fijo_de(proveedor.pk)
        costos = costos_para_orden((p.producto for p in renglones if p.producto), razon_social)
        orden = compras.guardar_borrador(
            None, usuario, {"proveedor": proveedor, "comprador": usuario},
            [compras.DatosPartida(
                producto=p.producto, descripcion=p.descripcion, cantidad=p.por_ordenar,
                costo_unitario=costos.get(p.producto_id) or _costo_de_componente(p, Moneda.MXN) or CERO,
                descuento_porcentaje=descuento,
            ) for p in renglones],
        )  # fmt: skip
        _folio_de_empresa(orden, razon_social)
        for p, partida_compra in zip(renglones, orden.partidas.order_by("posicion", "pk"), strict=True):
            p.cantidad_ordenada += p.por_ordenar
            p.partida_compra = partida_compra
            p.save(update_fields=["cantidad_ordenada", "partida_compra"])
        unica = solicitudes[0] if len(solicitudes) == 1 else None
        FichaOrdenCompra.objects.create(
            orden=orden, razon_social=razon_social, para_cliente=unica.cliente if unica else None,
            orden_trabajo=unica.orden_trabajo if unica else None, cotizacion=unica.cotizacion if unica else None,
        )  # fmt: skip
        for s in solicitudes:
            cambiar_estado_solicitud(s, usuario, S.EN_COMPRA, f"Orden {orden.folio}")
    return orden


def _solicitudes_de(orden: OrdenCompra):
    return SolicitudCompra.objects.filter(partidas__partida_compra__orden=orden).distinct()


def partidas_sin_costo(orden: OrdenCompra):
    return orden.partidas.filter(costo_unitario=0)


def _exigir_costos(orden: OrdenCompra) -> None:
    faltan = [p.descripcion[:60] for p in partidas_sin_costo(orden)]
    if faltan:
        raise ValidationError(f"Captura el costo antes de mandarla a firma: {', '.join(faltan)}.")


def autorizar_oc(orden: OrdenCompra, usuario) -> FichaOrdenCompra:
    """Doble firma: la primera, de quien tenga la bandera «autorizar_compra»; la que completa, de un Autorizador
    activo distinto del primero (si el autorizador firma primero, queda autorizada de una vez). Un autorizador con
    monto máximo no autoriza una orden que lo rebase (en pesos)."""
    with transaction.atomic():
        ficha = FichaOrdenCompra.objects.select_for_update(of=("self",)).select_related("orden").get(pk=orden.pk)
        if ficha.autorizada:
            raise ValidationError("La orden ya está autorizada.")
        if ficha.orden.estado != "borrador":
            raise ValidationError("Solo se autoriza una orden en borrador.")
        autorizador = Autorizador.objects.filter(usuario=usuario, activo=True).first()
        if autorizador is None and not roles.bandera(usuario, "autorizar_compra"):
            raise ValidationError("No tienes permiso para autorizar compras.")
        _exigir_costos(ficha.orden)
        if autorizador is not None and autorizador.monto_maximo is not None:
            total = a_mxn(ficha.orden.total, ficha.orden.moneda, ficha.orden.tipo_cambio)
            if total is None or total > autorizador.monto_maximo:
                raise ValidationError(f"La orden rebasa tu monto máximo de ${autorizador.monto_maximo:,.2f} MXN.")
        ahora = timezone.now()
        if autorizador is not None and ficha.primera_firma_id != usuario.pk:
            ficha.autorizada_por, ficha.autorizada_en = usuario, ahora
            if ficha.primera_firma_id is None:
                ficha.primera_firma, ficha.primera_firma_en = usuario, ahora
            nota = "Autorizada"
        elif ficha.primera_firma_id is None:
            ficha.primera_firma, ficha.primera_firma_en = usuario, ahora
            nota = "Primera firma. Falta la de un autorizador de compras."
        else:
            raise ValidationError("La segunda firma la da un autorizador distinto de quien firmó primero.")
        ficha.save()
        registrar(ficha.orden, usuario, Evento.NOTA, nota=nota)
    return ficha


def enviar_oc(orden: OrdenCompra, usuario) -> OrdenCompra:
    """Al proveedor, solo autorizada. Sus solicitudes pasan a «ordenada»."""
    with transaction.atomic():
        if not FichaOrdenCompra.objects.filter(pk=orden.pk, autorizada_en__isnull=False).exists():
            raise ValidationError("La orden se envía al proveedor ya autorizada.")
        _exigir_costos(orden)
        orden = compras.enviar(orden, usuario)
        for s in _solicitudes_de(orden).filter(estado=S.EN_COMPRA):
            cambiar_estado_solicitud(s, usuario, S.ORDENADA, f"Orden {orden.folio} enviada")
    return orden


def cancelar_oc(orden: OrdenCompra, usuario, motivo: str) -> OrdenCompra:
    """Cancela la orden y regresa sus solicitudes a «autorizada» con lo ordenado en cero."""
    with transaction.atomic():
        solicitudes = list(_solicitudes_de(orden))
        orden = compras.cancelar(orden, usuario, motivo)
        PartidaSolicitud.objects.filter(partida_compra__orden=orden).update(cantidad_ordenada=CERO, partida_compra=None)
        for s in solicitudes:
            if s.puede_pasar_a(S.AUTORIZADA):
                cambiar_estado_solicitud(s, usuario, S.AUTORIZADA, f"Se canceló la orden {orden.folio}")
    return orden


def _costos_corregidos(orden: OrdenCompra, cantidades: dict, costos: dict | None) -> dict[int, tuple]:
    """{pk de partida: (costo de la orden, costo de la factura)} de lo que llega hoy a otro costo. ValidationError con
    `costo_<pk>` en el que no cuadra."""
    partidas = {p.pk: p for p in orden.partidas.all()}
    errores, corregidos = {}, {}
    for pk, valor in (costos or {}).items():
        if valor in (None, "") or pk not in partidas or not cantidades.get(pk):
            continue
        try:
            costo = decimal_de(valor, 4, "El costo")
        except ValidationError as error:
            errores[f"costo_{pk}"] = error.messages
            continue
        if costo == partidas[pk].costo_unitario:
            continue
        if costo <= 0:
            errores[f"costo_{pk}"] = ["El costo de la factura debe ser mayor que cero."]
            continue
        corregidos[pk] = (partidas[pk].costo_unitario, costo)
    if errores:
        raise ValidationError(errores)
    return corregidos


def _recibir_al_costo_de_factura(orden: OrdenCompra, usuario, cantidades: dict, corregidos: dict, **datos):
    """compras.recibir calcula el costo de la entrada a inventario desde la partida y no acepta otro. Se le presta el de
    la factura y se devuelve el pactado en la misma transacción: la orden enviada no cambia y lo real queda en
    PartidaRecepcion y en el movimiento.
    shortcut: depende de cómo lee la partida compras.recibir, cuando djangoM acepte costos en recibir, pasárselos."""
    for pk, (_, costo) in corregidos.items():
        PartidaCompra.objects.filter(pk=pk).update(costo_unitario=costo)
    recepcion = compras.recibir(orden, usuario, cantidades, **datos)
    for pk, (pactado, _) in corregidos.items():
        PartidaCompra.objects.filter(pk=pk).update(costo_unitario=pactado)
    return recepcion


def recibir_oc(orden: OrdenCompra, usuario, cantidades: dict, *, fecha=None, notas: str = "", factura: str = "",
               folio_fiscal: str = "", folio_guia: str = "", medio: str = "paqueteria", costos: dict | None = None,
               factura_registrada=None):  # fmt: skip
    """Registra lo que llegó ({pk de PartidaCompra: cantidad}; djangoM no deja recibir de más) con su entrada a
    inventario, el último costo del producto, el apartado para quien lo pidió y el avance de las solicitudes.
    `costos` ({pk: costo unitario en la moneda de la orden, antes de su descuento}) corrige el de esta recepción cuando
    la factura llegó con otro precio; cada corrección queda en el historial de la orden. `factura_registrada` (una
    FacturaProveedor del mismo proveedor) liga esta entrada física con la factura: segundo paso del flujo factura →
    recepción; la factura queda además ligada a la orden y su serie, folio y UUID pasan a la ficha."""
    from almacen import servicios as almacen
    from almacen.models import FichaProducto, Origen
    from operacion.models import EstadoMaterial

    with transaction.atomic():
        ficha_oc = FichaOrdenCompra.objects.select_related("razon_social").get(pk=orden.pk)
        # Lo recibido entra al almacén de la razón social que compra, no al por defecto.
        destino = almacen.almacen_de(ficha_oc.razon_social)
        orden = OrdenCompra.objects.select_for_update().get(pk=orden.pk)
        corregidos = _costos_corregidos(orden, cantidades, costos)
        recepcion = _recibir_al_costo_de_factura(orden, usuario, cantidades, corregidos, fecha=fecha, notas=notas,
                                                 almacen_id=destino.pk)  # fmt: skip
        if factura_registrada is not None:
            if factura_registrada.proveedor_id != orden.proveedor_id:
                raise ValidationError({"factura_registrada": "Esa factura es de otro proveedor."})
            factura = factura or factura_registrada.numero
            folio_fiscal = folio_fiscal or factura_registrada.uuid
            factura_registrada.ordenes.add(orden)
        FichaRecepcion.objects.create(
            recepcion=recepcion, factura_proveedor=factura, folio_fiscal=folio_fiscal, folio_guia=folio_guia,
            medio=medio, factura=factura_registrada,
        )  # fmt: skip
        for llegada in recepcion.partidas.select_related("partida__producto"):
            costo = llegada.partida.costo_unitario
            if llegada.partida_id in corregidos:
                pactado, costo = corregidos[llegada.partida_id]
                registrar(orden, usuario, Evento.NOTA, datos={
                    "recepcion": recepcion.numero, "partida": llegada.partida_id, "costo_orden": str(pactado),
                    "costo_factura": str(costo),
                }, nota=(
                    f"Recepción {recepcion.numero}: el costo de «{llegada.partida.descripcion[:60]}» pasó de "
                    f"{precio(pactado, orden.moneda)} a {precio(costo, orden.moneda)}"
                    f"{f' por la factura {factura}' if factura else ''}."
                ))  # fmt: skip
            producto = llegada.partida.producto
            if producto is not None:
                ficha, _ = FichaProducto.objects.get_or_create(producto=producto)
                ficha.costo_ultimo, ficha.moneda_costo = costo, orden.moneda
                ficha.costo_ultimo_fecha = recepcion.fecha
                ficha.save(update_fields=["costo_ultimo", "moneda_costo", "costo_ultimo_fecha"])
                catalogo.actualizar_producto(producto, {"costo": llegada.costo_unitario}, usuario,
                                             nota=f"Último costo, recepción de {orden.folio}")  # fmt: skip
            total = compras.recibido_por_partida(orden).get(llegada.partida_id, CERO)
            for ps in PartidaSolicitud.objects.filter(partida_compra=llegada.partida).select_related(
                "solicitud", "producto", "material_ot"
            ):
                _apartar_lo_recibido(almacen, Origen, EstadoMaterial, ps, llegada.cantidad, total, usuario,
                                     producto=producto if llegada.partida.inventariable else None)  # fmt: skip
        for s in _solicitudes_de(orden).filter(estado=S.ORDENADA):
            completas = all(
                p.partida_compra_id is None or compras.pendientes(orden).get(p.partida_compra_id, CERO) == 0
                for p in s.partidas.all()
            )
            if completas:
                cambiar_estado_solicitud(s, usuario, S.RECIBIDA, f"Recepción {recepcion.numero} de {orden.folio}")
        _atender_faltantes_recibidos(orden, usuario)
    return recepcion


def _atender_faltantes_recibidos(orden: OrdenCompra, usuario) -> None:
    """El faltante del taller cuya solicitud (de esta OC) ya llegó completa se da por atendido; la OT sigue esperando
    material hasta que el taller la reanude, y la campana le avisa que ya llegó (resolución «Material recibido en…»)."""
    from operacion.models import EstadoFaltante, FaltanteOT
    from operacion.servicios import atender_faltantes

    faltantes = FaltanteOT.objects.filter(
        estado=EstadoFaltante.PENDIENTE, solicitud__in=_solicitudes_de(orden), solicitud__estado=S.RECIBIDA
    ).select_related("orden_trabajo")  # fmt: skip
    for faltante in faltantes:
        if faltante.solicitud.partidas.filter(partida_compra__isnull=True).exists():
            continue
        atender_faltantes(faltante.orden_trabajo, usuario, f"Material recibido en {orden.folio}", [faltante])


def _apartar_lo_recibido(almacen, Origen, EstadoMaterial, ps, recibido, total_recibido, usuario,  # noqa: N803
                         producto=None) -> None:  # fmt: skip
    """Lo que llegó para una OT queda apartado para su material; lo que llegó para una cotización, para el cliente.
    Si lo disponible no alcanza (otro lo tomó), el material queda «por comprar» y se ve en el semáforo. Lo que no entra
    al almacén no se aparta: al llegar completo (`total_recibido`, con las recepciones anteriores) ya está en manos de la
    OT y queda surtido, porque ninguna salida de almacén podría marcarlo después."""
    solicitud = ps.solicitud
    # Manda lo que entró por la orden: Compras puede ponerle producto a una partida que se pidió como libre.
    producto = producto or ps.producto
    if producto is None or not producto.inventariable:
        if ps.material_ot_id is not None and total_recibido >= ps.cantidad:
            from operacion.models import MaterialOT
            from operacion.servicios import nota_ot

            material = ps.material_ot
            if MaterialOT.objects.filter(pk=material.pk, estado=EstadoMaterial.REQUIERE_COMPRA).update(estado=EstadoMaterial.SURTIDO):
                nota_ot(material.orden_trabajo, usuario, f"Material recibido: {material}")
        return
    if ps.material_ot is not None:
        material = ps.material_ot
        if material.estado != EstadoMaterial.REQUIERE_COMPRA or almacen.disponible(producto, solicitud.razon_social) < material.cantidad:
            return
        almacen.apartar(
            producto, material.cantidad, origen=Origen.ORDEN_TRABAJO, razon_social=solicitud.razon_social,
            usuario=usuario, cliente=material.orden_trabajo.cliente, orden_trabajo=material.orden_trabajo,
            material_ot=material,
        )  # fmt: skip
        material.estado = EstadoMaterial.APARTADO
        material.producto = producto
        material.save(update_fields=["estado", "producto"])
    elif solicitud.cotizacion_id:
        cantidad = min(Decimal(recibido), ps.cantidad)
        almacen.apartar(
            producto, cantidad, origen=Origen.COTIZACION, razon_social=solicitud.razon_social, usuario=usuario,
            cliente=solicitud.cliente, cotizacion=solicitud.cotizacion,
        )  # fmt: skip


def marcar_urgente(solicitud: SolicitudCompra, usuario, urgente: bool) -> SolicitudCompra:
    """Sube o baja la urgencia de una solicitud por atender, con bitácora (el original hacía UPDATE directo)."""
    with transaction.atomic():
        solicitud = SolicitudCompra.objects.select_for_update().get(pk=solicitud.pk)
        if solicitud.estado not in POR_ATENDER:
            raise ValidationError(f"La solicitud {solicitud.folio} ya no está por atender.")
        destino = Urgencia.URGENTE if urgente else Urgencia.NORMAL
        if solicitud.urgencia == destino:
            return solicitud
        antes = foto(solicitud, ["urgencia"])
        solicitud.urgencia = destino
        solicitud.save(update_fields=["urgencia", "actualizado"])
        registrar(solicitud, usuario, Evento.CAMPO, cambios_entre(antes, solicitud, ["urgencia"]))
    return solicitud


def solicitud_por_minimos(usuario, *, razon_social) -> SolicitudCompra:
    """Una solicitud «inventario mínimo» con lo que falta para llegar al mínimo de cada producto bajo mínimo, sin los
    que ya tienen una solicitud abierta (por atender u ordenada)."""
    from almacen.servicios import almacen_de, bajo_minimo

    # Mínimos y solicitudes abiertas, los de esa empresa: cada una repone su propio almacén.
    abiertos = PartidaSolicitud.objects.filter(
        solicitud__estado__in=[*POR_ATENDER, S.ORDENADA], solicitud__razon_social=razon_social, producto__isnull=False
    ).values("producto")
    partidas = [
        {"producto": p, "cantidad": p.minimo - p.existencia}
        for p in bajo_minimo(almacen_de(razon_social)).exclude(pk__in=abiertos).order_by("codigo")
    ]
    if not partidas:
        raise ValidationError("No hay productos bajo mínimo sin solicitud abierta.")
    return crear_solicitud(usuario, razon_social=razon_social, partidas=partidas,
                           origen=OrigenSolicitud.INVENTARIO_MINIMO, notas="Reposición a mínimos.")  # fmt: skip


def ocs_desde_solicitudes(usuario, solicitudes, proveedor=None) -> list[OrdenCompra]:
    """Una orden por (razón social, proveedor): el sugerido de cada solicitud o, si no tiene, `proveedor`. Cada orden
    va en su transacción: si una falla, las anteriores quedan y el error dice cuántas se crearon."""
    grupos: dict[tuple, list] = {}
    for s in solicitudes:
        efectivo = s.proveedor_sugerido or proveedor
        if efectivo is None:
            raise ValidationError({"proveedor": "Elige el proveedor para las solicitudes sin proveedor sugerido."})
        grupos.setdefault((s.razon_social, efectivo), []).append(s)
    if not grupos:
        raise ValidationError("Elige al menos una solicitud.")
    hechas = []
    for (razon, efectivo), lista in grupos.items():
        try:
            hechas.append(oc_desde_solicitudes(usuario, razon_social=razon, proveedor=efectivo, solicitudes=lista))
        except ValidationError as error:
            if not hechas:
                raise
            folios = ", ".join(o.folio for o in hechas)
            raise ValidationError(f"Se crearon {folios}; las de {efectivo} no: {error.messages[0]}") from error
    return hechas


CAMPOS_FICHA_OC = ("razon_social", "para_cliente", "orden_trabajo", "cotizacion", "referencia_cotizacion_proveedor",
                   "link_cotizacion_proveedor", "condiciones_pago", "tiempo_entrega")  # fmt: skip


def _huella(orden: OrdenCompra) -> tuple:
    """Lo que, si cambia, obliga a volver a autorizar: proveedor, moneda y partidas."""
    partidas = tuple(orden.partidas.order_by("posicion", "pk").values_list(
        "producto_id", "descripcion", "cantidad", "costo_unitario", "descuento_porcentaje"))  # fmt: skip
    return orden.proveedor_id, orden.moneda, partidas


def _guardar_entregas(orden: OrdenCompra, usuario, entregas: list[str] | None) -> None:
    """El tiempo de entrega de cada partida, en el mismo orden en que se pasaron a guardar_borrador."""
    if entregas is None:
        return
    actuales = dict(FichaPartidaCompra.objects.filter(partida__orden=orden).values_list("partida_id", "tiempo_entrega"))
    cambios = []
    for partida, texto in zip(orden.partidas.order_by("posicion", "pk"), entregas, strict=False):
        if texto != actuales.get(partida.pk, ""):
            FichaPartidaCompra.objects.update_or_create(partida=partida, defaults={"tiempo_entrega": texto})
            cambios.append(f"{partida.descripcion[:40]}: {texto or 'el general'}")
    if cambios:
        registrar(orden, usuario, Evento.NOTA, nota=f"Tiempo de entrega por partida. {'; '.join(cambios)}"[:500])


def razon_de_orden(orden: OrdenCompra | None):
    """La razón social de una orden ya guardada; None en el alta, donde aún la trae el formulario."""
    ficha = FichaOrdenCompra.objects.select_related("razon_social").filter(pk=orden.pk).first() if orden and orden.pk else None
    return ficha.razon_social if ficha else None


def guardar_oc(orden: OrdenCompra | None, usuario, datos: dict, partidas, ficha: dict, *, token=None,
               entregas: list[str] | None = None) -> OrdenCompra:  # fmt: skip
    """Alta o edición del borrador (djangom.compras.guardar_borrador) con su ficha COEBSA. La razón social no cambia
    al editar. Si cambian proveedor, moneda o partidas de una orden con firmas, las firmas se borran: hay que volver a
    autorizarla (en el original, la autorizada regresaba a borrador). `entregas`: el tiempo de entrega de cada partida."""
    ficha = {c: v for c, v in ficha.items() if c in CAMPOS_FICHA_OC}
    with transaction.atomic():
        # La huella de antes sale de la base: al validar, el ModelForm ya escribió el POST en `orden`.
        antes = _huella(OrdenCompra.objects.select_for_update().get(pk=orden.pk)) if orden is not None else None
        llenar_costos_en_blanco(partidas or [], datos.get("moneda", (orden or OrdenCompra()).moneda),
                                razon_de_orden(orden) or ficha.get("razon_social"))  # fmt: skip
        orden = compras.guardar_borrador(orden, usuario, datos, partidas, token=token)
        existente = FichaOrdenCompra.objects.select_for_update().filter(pk=orden.pk).first()
        if existente is None:
            if not ficha.get("razon_social"):
                raise ValidationError({"razon_social": "Elige la razón social."})
            _folio_de_empresa(orden, ficha["razon_social"])
            FichaOrdenCompra.objects.create(orden=orden, **ficha)
            _guardar_entregas(orden, usuario, entregas)
            return orden
        ficha.pop("razon_social", None)
        previo = foto(existente, list(ficha))
        for campo, valor in ficha.items():
            setattr(existente, campo, valor)
        firmada = existente.primera_firma_id or existente.autorizada_en
        if firmada and antes is not None and antes != _huella(orden):
            existente.primera_firma = existente.autorizada_por = None
            existente.primera_firma_en = existente.autorizada_en = None
            registrar(orden, usuario, Evento.NOTA, nota="Cambió proveedor, moneda o partidas: se borraron las firmas.")
        existente.save()
        cambios = cambios_entre(previo, existente, list(ficha))
        if cambios:
            registrar(orden, usuario, Evento.CAMPO, cambios)
        _guardar_entregas(orden, usuario, entregas)
    return orden


def guardar_autorizador(autorizador: Autorizador | None, usuario, datos: dict) -> Autorizador:
    """Alta o cambio de un autorizador de compras (usuario, monto máximo, activo). Nunca se borra: se desactiva."""
    campos = ["monto_maximo", "activo"]
    with transaction.atomic():
        if autorizador is None:
            if Autorizador.objects.filter(usuario=datos["usuario"]).exists():
                raise ValidationError({"usuario": "Ya es autorizador de compras."})
            autorizador = Autorizador.objects.create(
                usuario=datos["usuario"], monto_maximo=datos.get("monto_maximo"), activo=datos.get("activo", True)
            )
            registrar(autorizador, usuario, Evento.CREADO)
            return autorizador
        antes = foto(autorizador, campos)
        autorizador.monto_maximo, autorizador.activo = datos.get("monto_maximo"), datos.get("activo", True)
        autorizador.save()
        registrar(autorizador, usuario, Evento.CAMPO, cambios_entre(antes, autorizador, campos))
    return autorizador
