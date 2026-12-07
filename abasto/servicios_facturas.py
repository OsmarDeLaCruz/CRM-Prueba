"""Facturas de proveedor en Compras (pendientes del 20 nov, bloque 5). La factura y su pago son de djangom.compras
(`registrar_factura`: CFDI, UUID único, montos, órdenes, vencimiento; `pagar_factura` con djangom.pagos); aquí la razón
social que la recibe, sus partidas (capturadas o leídas del XML) y lo que se compara contra la orden y la recepción.

- registrar: alta con ficha y partidas. Sin vencimiento capturado y sin orden, vence a los días de crédito del
  proveedor (FichaProveedor); con orden, a los de la orden (djangoM).
- comparativo: por partida de sus órdenes, lo pedido, lo recibido con esta factura y lo facturado, con su costo, y las
  diferencias de cantidad o precio. Las partidas de la factura que no son de una orden van aparte.
- historial: lo facturado por un proveedor en un periodo, renglón por renglón.
- compras_de_producto: cada compra de un producto (órdenes ya comprometidas) con la variación del costo.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from djangom.catalogo.models import Producto
from djangom.compras import facturas as dm_facturas
from djangom.compras.models import Estado as EstadoOrden
from djangom.compras.models import EstadoRecepcion, FacturaProveedor, PartidaCompra, PartidaRecepcion

from .models import FichaFacturaProveedor, FichaOrdenCompra, FichaProveedor, PartidaFacturaProveedor

CERO = Decimal("0")
CENTAVO = Decimal("0.01")
TOLERANCIA_COSTO = Decimal("0.01")  # un centavo por unidad: lo de menos es redondeo


def _redondear(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def costo_neto(partida: PartidaCompra) -> Decimal:
    """El costo unitario de la partida de la orden después de su descuento: lo que se compara contra la factura."""
    return partida.costo_unitario * (1 - (partida.descuento_porcentaje or CERO) / 100)


def _producto_por_codigo(codigo: str):
    codigo = (codigo or "").strip()
    return Producto.objects.filter(codigo__iexact=codigo).first() if codigo else None


def _partidas_del_xml(factura) -> list[dict]:
    return [{"codigo": c.get("no_identificacion") or "", "descripcion": c.get("descripcion") or "",
             "cantidad": Decimal(c.get("cantidad") or 0), "costo_unitario": Decimal(c.get("valor_unitario") or 0)}
            for c in factura.cfdi.get("conceptos", [])]  # fmt: skip


def _ligar(fila: dict, de_ordenes: list[PartidaCompra], usadas: set) -> PartidaCompra | None:
    """La partida de las órdenes que corresponde: mismo producto o, sin producto, mismo código."""
    for p in de_ordenes:
        if p.pk in usadas:
            continue
        if fila["producto"] is not None and p.producto_id == fila["producto"].pk:
            return p
        if fila["producto"] is None and fila["codigo"] and p.codigo.lower() == fila["codigo"].lower():
            return p
    return None


def guardar_partidas(factura, filas: list[dict]) -> list[PartidaFacturaProveedor]:
    """Reemplaza las partidas de la factura. Cada fila: codigo o producto, descripcion, cantidad, costo_unitario."""
    de_ordenes = list(PartidaCompra.objects.filter(orden__in=factura.ordenes.all()).select_related("producto"))
    usadas, nuevas = set(), []
    for n, fila in enumerate(filas, start=1):
        cantidad, costo = Decimal(fila.get("cantidad") or 0), Decimal(fila.get("costo_unitario") or 0)
        if cantidad <= 0:
            continue
        datos = {"codigo": (fila.get("codigo") or "").strip()[:40],
                 "producto": fila.get("producto") or _producto_por_codigo(fila.get("codigo"))}  # fmt: skip
        ligada = _ligar(datos, de_ordenes, usadas)
        if ligada is not None:
            usadas.add(ligada.pk)
        descripcion = (fila.get("descripcion") or "").strip() or (datos["producto"].nombre if datos["producto"] else "")
        nuevas.append(PartidaFacturaProveedor(
            factura=factura, orden=n, producto=datos["producto"], partida_compra=ligada, codigo=datos["codigo"],
            descripcion=(descripcion or (ligada.descripcion if ligada else "Sin descripción"))[:300],
            cantidad=cantidad, costo_unitario=costo, importe=_redondear(cantidad * costo),
        ))  # fmt: skip
    PartidaFacturaProveedor.objects.filter(factura=factura).delete()
    return PartidaFacturaProveedor.objects.bulk_create(nuevas)


def registrar(usuario, razon_social, datos: dict, *, ordenes=(), xml=None, pdf=None,
              partidas: list[dict] | None = None) -> FacturaProveedor:  # fmt: skip
    """Alta de la factura de un proveedor para `razon_social`. Sin `partidas`, salen de los conceptos del XML. Las
    diferencias contra la orden quedan en los avisos de la factura (no impiden el alta: la mercancía puede llegar
    después, o con otro precio)."""
    if razon_social is None:
        raise ValidationError({"razon_social": "Elige la razón social que recibe la factura."})
    ordenes = list(ordenes)
    otras = [o.folio for o in ordenes
             if FichaOrdenCompra.objects.filter(pk=o.pk).exclude(razon_social=razon_social).exists()]  # fmt: skip
    if otras:
        raise ValidationError({"ordenes": f"La orden {otras[0]} es de otra razón social."})
    if xml is not None:
        xml = _revisar_receptor(xml, razon_social)
    with transaction.atomic():
        factura = dm_facturas.registrar_factura(usuario, datos, ordenes=ordenes, xml=xml, pdf=pdf)
        # djangoM revisa un solo RFC de empresa (COMPRAS_RFC_EMPRESA, vacío aquí): el receptor ya se revisó contra la
        # razón social elegida (_revisar_receptor), así que su aviso de «no configurado» sobra.
        avisos = [a for a in factura.avisos if "COMPRAS_RFC_EMPRESA" not in a]
        if avisos != factura.avisos:
            factura.avisos = avisos
            factura.save(update_fields=["avisos"])
        FichaFacturaProveedor.objects.create(factura=factura, razon_social=razon_social)
        if not datos.get("vencimiento") and not ordenes:
            ficha = FichaProveedor.objects.filter(contacto=factura.proveedor).first()
            if ficha and ficha.dias_credito:
                from datetime import timedelta

                factura.vencimiento = factura.fecha + timedelta(days=ficha.dias_credito)
                factura.save(update_fields=["vencimiento"])
        guardar_partidas(factura, partidas if partidas else _partidas_del_xml(factura))
        diferencias = [d for fila in comparativo(factura) for d in fila["diferencias"]]
        if diferencias:
            factura.avisos = [*factura.avisos, *diferencias]
            factura.save(update_fields=["avisos"])
    return factura


def _revisar_receptor(xml, razon_social) -> bytes:
    """El CFDI tiene que ser para la razón social que lo recibe (son tres: djangoM solo sabe revisar uno). Devuelve los
    bytes del XML, que djangoM vuelve a leer (el archivo subido ya se consumió)."""
    from djangom.compras import cfdi_recibido
    from djangom.sat import normalizar_rfc

    contenido = cfdi_recibido._bytes(xml)
    cfdi = cfdi_recibido.leer(contenido)
    propio = normalizar_rfc(razon_social.rfc or "")
    if not propio:
        raise ValidationError({"razon_social": f"{razon_social.nombre_corto} no tiene RFC: captúralo en Configuración "
                                               "› Razones sociales para revisar a quién se emitió el CFDI."})  # fmt: skip
    if cfdi.receptor_rfc != propio:
        raise ValidationError({"xml": f"El CFDI se emitió a {cfdi.receptor_rfc}, no a {razon_social.nombre_corto} "
                                      f"({propio})."})  # fmt: skip
    return contenido


def _recibido_con(factura) -> dict[int, Decimal]:
    """{pk de partida de la orden: cantidad} de las recepciones vigentes ligadas a esta factura."""
    filas = (PartidaRecepcion.objects.filter(recepcion__coebsa__factura=factura)
             .exclude(recepcion__estado=EstadoRecepcion.REVERTIDA)
             .values("partida").annotate(n=Sum("cantidad")))  # fmt: skip
    return {f["partida"]: f["n"] for f in filas}


def comparativo(factura) -> list[dict]:
    """Por partida de las órdenes de la factura y por renglón facturado sin orden: pedido, recibido con esta factura,
    facturado, costo de la orden y de la factura y las diferencias (texto) de cantidad o precio."""
    recibido = _recibido_con(factura)
    hay_recepciones = factura.recepciones_coebsa.exists()
    facturado: dict[int, list[PartidaFacturaProveedor]] = {}
    sueltas = []
    for p in PartidaFacturaProveedor.objects.filter(factura=factura).select_related("producto"):
        if p.partida_compra_id:
            facturado.setdefault(p.partida_compra_id, []).append(p)
        else:
            sueltas.append(p)
    filas = []
    for partida in PartidaCompra.objects.filter(orden__in=factura.ordenes.all()).select_related("orden", "producto"):
        suyas = facturado.get(partida.pk, [])
        cantidad_fact = sum((p.cantidad for p in suyas), CERO)
        costo_fact = suyas[0].costo_unitario if suyas else None
        neto = costo_neto(partida)
        diferencias = []
        nombre = f"{partida.orden.folio} · {(partida.codigo or partida.descripcion)[:40]}"
        if suyas and cantidad_fact > partida.cantidad:
            diferencias.append(f"{nombre}: se facturan {cantidad_fact.normalize():f} y se pidieron "
                               f"{partida.cantidad.normalize():f}.")  # fmt: skip
        if suyas and abs(costo_fact - neto) > TOLERANCIA_COSTO:
            diferencias.append(f"{nombre}: la factura cobra {costo_fact.normalize():f} por unidad y la orden "
                               f"{_redondear(neto)}.")  # fmt: skip
        if hay_recepciones and suyas and recibido.get(partida.pk, CERO) != cantidad_fact:
            diferencias.append(f"{nombre}: se recibieron {recibido.get(partida.pk, CERO).normalize():f} con esta "
                               f"factura y se facturan {cantidad_fact.normalize():f}.")  # fmt: skip
        filas.append({"orden": partida.orden, "codigo": partida.codigo, "descripcion": partida.descripcion,
                      "pedido": partida.cantidad, "recibido": recibido.get(partida.pk, CERO), "facturado": cantidad_fact,
                      "costo_orden": neto, "costo_factura": costo_fact, "diferencias": diferencias})  # fmt: skip
    for p in sueltas:
        filas.append({"orden": None, "codigo": p.codigo, "descripcion": p.descripcion, "pedido": None, "recibido": None,
                      "facturado": p.cantidad, "costo_orden": None, "costo_factura": p.costo_unitario,
                      "diferencias": []})  # fmt: skip
    return filas


def facturas_para_recibir(orden):
    """Las facturas vigentes del proveedor de la orden y de su razón social que se pueden ligar a una recepción: las
    que ya facturan esa orden primero."""
    from djangom.compras.models import EstadoFactura

    ficha = FichaOrdenCompra.objects.filter(pk=orden.pk).first()
    qs = FacturaProveedor.objects.filter(proveedor=orden.proveedor).exclude(estado=EstadoFactura.CANCELADA)
    if ficha is not None:
        qs = qs.filter(coebsa__razon_social=ficha.razon_social)
    return sorted(qs.order_by("-fecha", "-pk")[:30], key=lambda f: not f.ordenes.filter(pk=orden.pk).exists())


def historial(proveedor, desde, hasta, razon_social=None) -> list[dict]:
    """Lo facturado por `proveedor` entre `desde` y `hasta`: un renglón por partida (o por factura, si no trae
    partidas), con su factura, producto, cantidad, costo, importe y moneda."""
    from djangom.compras.models import EstadoFactura

    facturas = (FacturaProveedor.objects.filter(proveedor=proveedor, fecha__range=(desde, hasta))
                .exclude(estado=EstadoFactura.CANCELADA).order_by("fecha", "pk"))  # fmt: skip
    if razon_social is not None:
        facturas = facturas.filter(coebsa__razon_social=razon_social)
    filas = []
    for f in facturas.prefetch_related("partidas_coebsa__producto"):
        partidas = list(f.partidas_coebsa.all())
        base = {"factura": f, "fecha": f.fecha, "numero": f.numero, "moneda": f.moneda, "estado": f.get_estado_display()}
        if not partidas:
            filas.append({**base, "codigo": "", "descripcion": "(sin partidas)", "cantidad": None, "costo": None,
                          "importe": f.subtotal})  # fmt: skip
        for p in partidas:
            filas.append({**base, "codigo": p.producto.codigo if p.producto else p.codigo, "descripcion": p.descripcion,
                          "cantidad": p.cantidad, "costo": p.costo_unitario, "importe": p.importe})  # fmt: skip
    return filas


def compras_de_producto(producto, usuario) -> list[dict]:
    """Cada compra del producto en órdenes comprometidas de las empresas de la cuenta, de la más reciente a la más
    vieja, con la variación de su costo contra la compra anterior visible en la misma moneda."""
    from nucleo.empresa import de_mis_empresas

    visibles = PartidaCompra.objects.filter(producto=producto, orden__estado__in=EstadoOrden.comprometidas())
    partidas = list(de_mis_empresas(visibles, usuario, "orden__coebsa__razon_social")
                    .select_related("orden__proveedor").order_by("orden__fecha", "orden__pk", "pk"))  # fmt: skip
    filas, anterior = [], {}
    for p in partidas:
        costo = costo_neto(p)
        previo = anterior.get(p.orden.moneda)
        variacion = ((costo - previo) / previo * 100).quantize(Decimal("0.1")) if previo else None
        anterior[p.orden.moneda] = costo
        filas.append({"fecha": p.orden.fecha, "orden": p.orden, "proveedor": p.orden.proveedor, "cantidad": p.cantidad,
                      "costo": _redondear(costo), "moneda": p.orden.moneda, "variacion": variacion})  # fmt: skip
    return list(reversed(filas))
