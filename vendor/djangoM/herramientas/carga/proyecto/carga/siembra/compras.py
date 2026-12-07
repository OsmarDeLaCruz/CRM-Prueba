"""Compras: 5 mil órdenes a escala 1 en 3 años con unas 25 mil partidas, sus recepciones y unas 4 mil facturas de
proveedor (UUID únicos).

Como lo dejan los servicios: la partida copia el producto y lleva el costo de referencia del catálogo; los montos salen
de `compras.servicios.calculo` y `aplicar_montos`; folios OC- en orden de fecha con el Consecutivo en el último; enviar
congela `datos_proveedor`; cada PartidaRecepcion lleva `costo_en_pesos`. Las recepciones quedan en el almacén por
defecto (`almacen_id` vacío, como sin elegir otro) y su entrada al inventario la pone la siembra de inventario, que arma
el libro en orden de fecha. Las facturas nacen por pagar: lo pagado sale de djangom.pagos (su siembra las paga y
deja `estado` como lo deja `sincronizar_estado`).
"""

import uuid
from datetime import timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from djangom.auditoria.models import Evento, Registro
from djangom.catalogo.models import Producto
from djangom.compras.models import (
    FacturaProveedor,
    OrdenCompra,
    PartidaCompra,
    PartidaRecepcion,
    Recepcion,
)
from djangom.compras.servicios import calculo, costo_en_pesos, datos_de_proveedor
from djangom.contactos.models import Contacto
from djangom.documentos.servicios import aplicar_montos, texto_fiscal

from .base import Contexto
from .inventario import almacenes
from .ventas import momento, serie

DEPENDE = ("contactos", "catalogo")


def _registro(tipo, objeto, evento, fecha, usuario, **extra) -> Registro:
    return Registro(content_type=tipo, object_id=str(objeto.pk), objeto_texto=str(objeto)[:200], evento=evento,
                    fecha=fecha, usuario=usuario, **extra)  # fmt: skip


def _destino(ctx: Contexto, dias: int) -> str:
    if dias > 60:
        return ctx.azar.choices(("recibida", "cancelada", "recibida_parcial"), (88, 9, 3))[0]
    return ctx.azar.choices(("recibida", "enviada", "borrador", "recibida_parcial", "cancelada"), (35, 35, 12, 12, 6))[
        0
    ]


def sembrar(ctx: Contexto) -> dict:
    a = ctx.azar
    hoy = timezone.localdate(ctx.hoy)
    defecto = almacenes()[0]  # los de inventario: una recepción sin almacén cae en el por defecto
    proveedores = list(Contacto.objects.filter(es_proveedor=True, activo=True)) or list(Contacto.objects.all()[:50])
    habituales = proveedores[: max(1, min(200, len(proveedores)))]
    productos = list(Producto.objects.filter(activo=True, inventariable=True))
    compradores = ctx.jefes[: max(1, len(ctx.jefes) // 2)]

    ordenes, partidas_de = [], {}
    for _ in range(ctx.n(5_000)):
        dias = a.randint(0, 3 * 365)
        fecha = hoy - timedelta(days=dias)
        prov = a.choice(habituales) if a.random() < 0.8 else a.choice(proveedores)
        credito = a.random() < 0.7
        o = OrdenCompra(
            estado=_destino(ctx, dias), proveedor=prov, comprador=a.choice(compradores), moneda="MXN",
            condicion="credito" if credito else "contado", dias_credito=a.choice((15, 30, 30, 60)) if credito else 0,
            fecha=fecha, fecha_esperada=fecha + timedelta(days=a.randint(5, 20)),
            notas="Entregar en andén 2." if a.random() < 0.2 else "",
        )  # fmt: skip
        partidas = []
        for pos in range(1, a.choice((1, 2, 3, 4, 5, 5, 6, 8, 10)) + 1):
            prod = a.choice(productos)
            partidas.append(PartidaCompra(
                posicion=pos, producto=prod, codigo=prod.codigo, descripcion=prod.nombre, unidad=prod.unidad,
                unidad_texto=prod.unidad_legible, clave_prod_serv=prod.clave_prod_serv,
                fiscal=texto_fiscal(prod.config_impuestos()), inventariable=True,
                cantidad=Decimal(a.choice((10, 12, 20, 24, 50, 100, 200))), costo_unitario=prod.costo or Decimal("1"),
                descuento_porcentaje=Decimal(a.choice((0, 0, 0, 3, 5))),
            ))  # fmt: skip
        aplicar_montos(o, partidas, calculo(partidas, o.moneda))
        alta = momento(fecha, ctx)
        if o.estado != "borrador" and not (o.estado == "cancelada" and a.random() < 0.4):
            o.enviada_el = min(alta + timedelta(hours=a.randint(1, 30)), ctx.hoy)
            o.datos_proveedor = datos_de_proveedor(prov)
        if o.estado == "cancelada":
            o.cancelada_el = min((o.enviada_el or alta) + timedelta(days=a.randint(1, 10)), ctx.hoy)
            o.motivo_cancelacion = "El proveedor no tenía existencia."
        o._alta = alta
        ordenes.append(o)
        partidas_de[id(o)] = partidas

    ordenes.sort(key=lambda o: (o.fecha, o._alta))
    s = serie("compras", "OC-", len(ordenes))
    for i, o in enumerate(ordenes, start=1):
        o.folio = s.formatear(i, o.fecha)
    ordenes = OrdenCompra.objects.bulk_create(ordenes, batch_size=2000)
    todas = []
    for o in ordenes:
        for p in partidas_de[id(o)]:
            p.orden = o
            todas.append(p)
    PartidaCompra.objects.bulk_create(todas, batch_size=5000)

    # Recepciones: completas en las recibidas (a veces en dos), la mitad de las partidas en las recibidas en parte.
    recepciones, tandas = [], []
    for o in ordenes:
        partidas = partidas_de[id(o)]
        if o.estado == "recibida":
            if len(partidas) > 1 and a.random() < 0.15:
                corte = a.randint(1, len(partidas) - 1)
                grupos = [partidas[:corte], partidas[corte:]]
            else:
                grupos = [partidas]
        elif o.estado == "recibida_parcial":
            grupos = [partidas[: max(1, len(partidas) // 2)]]
            if len(partidas) == 1:
                grupos = [[partidas[0]]]
                partidas[0]._parcial = True
        else:
            continue
        dia = min(timezone.localdate(o.enviada_el) + timedelta(days=a.randint(2, 15)), hoy)
        for numero, grupo in enumerate(grupos, start=1):
            recepciones.append(Recepcion(orden=o, numero=numero, fecha=dia, creado_por=o.comprador))
            tandas.append(grupo)
            dia = min(dia + timedelta(days=a.randint(1, 10)), hoy)
        if o.estado == "recibida":
            o.recibida_el = momento(recepciones[-1].fecha, ctx)
    Recepcion.objects.bulk_create(recepciones, batch_size=5000)
    PartidaRecepcion.objects.bulk_create(
        [PartidaRecepcion(recepcion=r, partida=p, costo_unitario=costo_en_pesos(r.orden, p),
                          cantidad=p.cantidad / 2 if getattr(p, "_parcial", False) else p.cantidad)
         for r, grupo in zip(recepciones, tandas, strict=True) for p in grupo],
        batch_size=5000,
    )  # fmt: skip
    OrdenCompra.objects.bulk_update([o for o in ordenes if o.recibida_el], ["recibida_el"], batch_size=2000)

    # Facturas del proveedor: una por orden recibida (la mayoría), con la fecha de la última recepción.
    ultima = {}
    for r in recepciones:
        ultima[r.orden_id] = r.fecha
    facturas, de_orden = [], []
    for o in ordenes:
        if o.pk not in ultima or a.random() > 0.85:
            continue
        fecha = ultima[o.pk]
        facturas.append(FacturaProveedor(
            proveedor=o.proveedor, uuid=str(uuid.UUID(int=a.getrandbits(128), version=4)).upper(),
            serie=a.choice(("A", "F", "")), folio=str(a.randint(100, 99_999)), fecha=fecha,
            vencimiento=fecha + timedelta(days=o.dias_credito), rfc_emisor=o.proveedor.rfc,
            nombre_emisor=o.proveedor.razon_social or o.proveedor.nombre, subtotal=o.subtotal, descuento=o.descuento,
            traslados=o.traslados, retenciones=o.retenciones, total=o.total, moneda="MXN",
            metodo_pago="PPD" if o.dias_credito else "PUE", forma_pago="" if o.dias_credito else "03",
            creado_por=o.comprador,
        ))  # fmt: skip
        de_orden.append(o)
    facturas = FacturaProveedor.objects.bulk_create(facturas, batch_size=2000)
    FacturaProveedor.ordenes.through.objects.bulk_create(
        [FacturaProveedor.ordenes.through(facturaproveedor_id=f.pk, ordencompra_id=o.pk)
         for f, o in zip(facturas, de_orden, strict=True)],
        batch_size=5000,
    )  # fmt: skip

    t_orden = ContentType.objects.get_for_model(OrdenCompra)
    t_factura = ContentType.objects.get_for_model(FacturaProveedor)
    filas = []
    por_orden = {}
    for r in recepciones:
        por_orden.setdefault(r.orden_id, []).append(r)
    for o in ordenes:
        quien = o.comprador
        filas.append(_registro(t_orden, o, Evento.CREADO, o._alta, quien, nota=f"Orden {o.folio}.",
                               datos={"total": str(o.total)}))  # fmt: skip
        anterior = "borrador"
        if o.enviada_el:
            filas.append(_registro(t_orden, o, Evento.ESTADO, o.enviada_el, quien, cambios={"estado": [anterior, "enviada"]},
                                   estado_campo="estado", estado_valor="enviada"))  # fmt: skip
            anterior = "enviada"
        hechas = por_orden.get(o.pk, [])
        for r in hechas:
            nuevo = o.estado if r is hechas[-1] else "recibida_parcial"
            filas.append(_registro(t_orden, o, Evento.ESTADO if nuevo != anterior else Evento.NOTA, momento(r.fecha, ctx),
                                   quien, nota=f"Recepción {r.numero}", datos={"recepcion": r.numero},
                                   **({"cambios": {"estado": [anterior, nuevo]}, "estado_campo": "estado",
                                       "estado_valor": nuevo} if nuevo != anterior else {})))  # fmt: skip
            anterior = nuevo
        if o.cancelada_el:
            filas.append(_registro(t_orden, o, Evento.ESTADO, o.cancelada_el, quien, nota=o.motivo_cancelacion,
                                   cambios={"estado": [anterior, "cancelada"]}, estado_campo="estado",
                                   estado_valor="cancelada"))  # fmt: skip
    for f in facturas:
        filas.append(_registro(t_factura, f, Evento.CREADO, momento(f.fecha, ctx), f.creado_por,
                               nota=f"Factura {f.numero} por ${f.total:,.2f}"))  # fmt: skip
    Registro.objects.bulk_create(filas, batch_size=5000)

    # Órdenes por recibir con lo que falta de cada partida: el escenario recibe una pieza de una de ellas.
    recibido = {}
    for grupo in tandas:
        for p in grupo:
            recibido[p.pk] = recibido.get(p.pk, 0) + (p.cantidad / 2 if getattr(p, "_parcial", False) else p.cantidad)
    por_recibir = []
    for o in ordenes:
        if o.estado in ("enviada", "recibida_parcial"):
            faltan = [p.pk for p in partidas_de[id(o)] if p.cantidad - recibido.get(p.pk, 0) >= 10]
            if faltan:
                por_recibir.append({"pk": o.pk, "partidas": faltan})
    meses = sorted({f"{o.fecha:%Y-%m}" for o in ordenes})
    return {
        "almacen": defecto.pk,
        "pks": [o.pk for o in a.sample(ordenes, min(2000, len(ordenes)))],
        "borradores": [o.pk for o in ordenes if o.estado == "borrador"][:300],
        "por_recibir": a.sample(por_recibir, min(500, len(por_recibir))),
        "proveedores": list({o.proveedor_id for o in ordenes})[:500],
        "facturas": [f.pk for f in a.sample(facturas, min(2000, len(facturas)))],
        "folios": [o.folio for o in a.sample(ordenes, min(200, len(ordenes)))],
        "productos": [p.pk for p in a.sample(productos, min(300, len(productos)))],
        "prefijos": ["to", "tor", "ca", "cab", "pi", "pin"],
        "meses": meses[-24:],
        "palabras": ["perez", "industrial", "quimica", "oc-0", "gomez"],
        "jefes": [u.username for u in ctx.jefes],
    }
