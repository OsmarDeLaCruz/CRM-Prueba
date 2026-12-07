"""Bloque 5: compras: solicitudes de compra, órdenes de compra (con su ficha COEBSA) y recepciones.

- Las órdenes de compra de djangoM llevan su folio visible: el de la base anterior (15559…) se conserva con el prefijo
  de la empresa (`COE-OC-15559`), porque cada empresa numeraba las suyas y el número se repetía entre ellas.
- Las recepciones se escriben directo, sin pasar por el almacén: la existencia que recibieron ya está en
  `productos.existencia` del bloque 1 y volver a entrarla la duplicaría.
- La orden de compra firmada por dos autorizadores conserva las dos firmas; una sola firma es la «primera firma».
- Las solicitudes se ligan con el material de su orden de trabajo y con la partida de la orden de compra que las surtió.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from djangom.catalogo.models import Producto
from djangom.compras import servicios as compras
from djangom.compras.models import Estado as EstadoOC
from djangom.compras.models import OrdenCompra, PartidaCompra, PartidaRecepcion, Recepcion
from djangom.contactos.models import Contacto
from djangom.documentos.servicios import aplicar_montos

from abasto.models import (
    EstadoSolicitud,
    FichaOrdenCompra,
    FichaPartidaCompra,
    FichaRecepcion,
    MedioRecepcion,
    OrigenSolicitud,
    PartidaSolicitud,
    SolicitudCompra,
    Urgencia,
)
from comercial.models import Cotizacion
from nucleo.models import RazonSocial
from nucleo.montos import fiscal_iva
from operacion.models import MaterialOT, OrdenTrabajo

from .base import Contexto, decimal, fecha, fecha_hora, texto

CERO = Decimal("0")
TOLERANCIA = Decimal("0.01")


def importar(ctx: Contexto) -> None:
    solicitudes(ctx)
    ordenes_compra(ctx)
    recepciones(ctx)
    enlaces(ctx)


def _elegir(valor, opciones, defecto):
    valor = texto(valor)
    return valor if valor in opciones else defecto


def solicitudes(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("solicitudes_compra"):
        if ctx.objeto_id("solicitudes_compra", fila["id"]):
            ctx.informe.existentes["solicitudes_compra"] += 1
            continue
        razon = ctx.objeto("razones_sociales", fila["razon_social_id"], RazonSocial)
        if razon is None:
            ctx.informe.error(f"Solicitud {fila['folio']}: su empresa no se importó.")
            continue
        notas = [texto(fila.get("notas"))]
        if fila.get("requerida_para"):
            notas.append(f"Requerida para: {fila['requerida_para']}")
        if fila.get("motivo_cancelacion"):
            notas.append(f"Cancelada: {texto(fila['motivo_cancelacion'])}")
        estado = _elegir(fila.get("estado"), EstadoSolicitud.values, EstadoSolicitud.PENDIENTE)
        try:
            with transaction.atomic():
                solicitud = SolicitudCompra.objects.create(
                    folio=fila["folio"], razon_social=razon, fecha=fecha(fila["fecha"]),
                    solicitante=ctx.usuario_de(fila.get("solicitante_id")),
                    cliente=ctx.objeto("clientes", fila.get("cliente_id"), Contacto),
                    orden_trabajo=ctx.objeto("ordenes_trabajo", fila.get("orden_trabajo_id"), OrdenTrabajo),
                    cotizacion=ctx.objeto("cotizaciones", fila.get("cotizacion_id"), Cotizacion),
                    origen=_elegir(fila.get("origen_tipo"), OrigenSolicitud.values, OrigenSolicitud.MANUAL),
                    urgencia=_elegir(fila.get("urgencia"), Urgencia.values, Urgencia.NORMAL), estado=estado,
                    notas="\n".join(n for n in notas if n), motivo_rechazo=texto(fila.get("motivo_rechazo")),
                    proveedor_sugerido=ctx.objeto("proveedores", fila.get("proveedor_sugerido_id"), Contacto),
                    atendida_por=ctx.usuario_de(fila.get("atendida_por")),
                )  # fmt: skip
                SolicitudCompra.objects.filter(pk=solicitud.pk).update(creado=fecha_hora(fila["created_at"]),
                                                                       actualizado=fecha_hora(fila["updated_at"]))  # fmt: skip
                ctx.ligar("solicitudes_compra", fila["id"], solicitud)
        except (ValidationError, IntegrityError) as e:
            ctx.informe.error(f"Solicitud {fila['folio']}: {e}")
            continue
        ctx.informe.creados["solicitudes_compra"] += 1
    for fila in ctx.origen.filas("solicitud_compra_partidas"):
        if ctx.objeto_id("solicitud_compra_partidas", fila["id"]):
            ctx.informe.existentes["solicitud_compra_partidas"] += 1
            continue
        solicitud = ctx.objeto("solicitudes_compra", fila["solicitud_id"], SolicitudCompra)
        if solicitud is None:
            ctx.informe.error(f"Partida de solicitud {fila['id']}: su solicitud no se importó.")
            continue
        producto = ctx.objeto("productos", fila.get("producto_id"), Producto)
        partida = PartidaSolicitud.objects.create(
            solicitud=solicitud, producto=producto, codigo=texto(fila.get("codigo"), 40) or (producto.codigo if producto else ""),
            descripcion=texto(fila.get("descripcion"), 300) or "Partida",
            cantidad=decimal(fila.get("cantidad"), Decimal("1"), 4) or Decimal("1"),
            cantidad_ordenada=max(decimal(fila.get("cantidad_ordenada"), CERO, 4), CERO),
        )  # fmt: skip
        ctx.ligar("solicitud_compra_partidas", fila["id"], partida)
        ctx.informe.creados["solicitud_compra_partidas"] += 1


def _datos_proveedor(proveedor: Contacto, fila: dict) -> dict:
    return {"nombre": proveedor.nombre, "razon_social": proveedor.razon_social, "rfc": proveedor.rfc,
            "correo": proveedor.correo, "contacto": texto(fila.get("contacto_proveedor"))}  # fmt: skip


def ordenes_compra(ctx: Contexto) -> None:
    partidas_por_orden: dict[str, list[dict]] = {}
    for p in ctx.origen.filas("oc_partidas"):
        partidas_por_orden.setdefault(p["orden_compra_id"], []).append(p)
    for fila in ctx.origen.filas("ordenes_compra"):
        if ctx.objeto_id("ordenes_compra", fila["id"]):
            ctx.informe.existentes["ordenes_compra"] += 1
            continue
        razon = ctx.objeto("razones_sociales", fila["razon_social_id"], RazonSocial)
        proveedor = ctx.objeto("proveedores", fila.get("proveedor_id"), Contacto)
        if razon is None or proveedor is None:
            ctx.informe.error(f"Orden de compra {fila['folio']}: falta su empresa o su proveedor.")
            continue
        try:
            with transaction.atomic():
                orden = _orden(ctx, fila, razon, proveedor, sorted(partidas_por_orden.get(fila["id"], []),
                                                                    key=lambda p: int(p.get("orden") or 0)))  # fmt: skip
                ctx.ligar("ordenes_compra", fila["id"], orden)
        except (ValidationError, IntegrityError) as e:
            ctx.informe.error(f"Orden de compra {fila['folio']}: {e}")
            continue
        ctx.informe.creados["ordenes_compra"] += 1


def _orden(ctx: Contexto, fila: dict, razon: RazonSocial, proveedor: Contacto, partidas: list[dict]) -> OrdenCompra:
    estado = _elegir(fila.get("estado"), EstadoOC.values, EstadoOC.BORRADOR)
    folio = f"{razon.prefijo_folios}-OC-{texto(fila['folio'])}"[:30]
    tasa = (decimal(fila.get("tasa_iva"), Decimal("0.16")) or Decimal("0.16")) * 100
    orden = OrdenCompra(
        folio=folio, estado=estado, proveedor=proveedor, almacen_id=razon.almacen_id,
        datos_proveedor=_datos_proveedor(proveedor, fila) if estado != EstadoOC.BORRADOR else {},
        moneda=fila.get("moneda") or "MXN", tipo_cambio=decimal(fila.get("tipo_cambio"), Decimal("1")) or Decimal("1"),
        fecha=fecha(fila["fecha"]), fecha_esperada=fecha(fila.get("fecha_entrega_estimada")),
        notas=(fila.get("notas") or "").strip(), enviada_el=fecha_hora(fila.get("enviada_en")),
        recibida_el=fecha_hora(fila.get("recibida_en")), cancelada_el=fecha_hora(fila.get("cancelada_en")),
        motivo_cancelacion=(fila.get("motivo_cancelacion") or "").strip(),
        creado_por=ctx.usuario_de(fila.get("created_by")), subtotal=CERO, descuento=CERO, traslados=CERO,
        retenciones=CERO, total=CERO,
    )  # fmt: skip
    orden.save()
    OrdenCompra.objects.filter(pk=orden.pk).update(creado=fecha_hora(fila["created_at"]),
                                                   actualizado=fecha_hora(fila["updated_at"]))  # fmt: skip
    fiscal = fiscal_iva(True, tasa.quantize(Decimal("0.01")))
    hechas = []
    for posicion, p in enumerate(partidas, start=1):
        producto = ctx.objeto("productos", p.get("producto_id"), Producto)
        partida = PartidaCompra.objects.create(
            orden=orden, posicion=posicion, producto=producto,
            codigo=texto(p.get("codigo"), 40) or (producto.codigo if producto else ""),
            descripcion=(p.get("descripcion") or "").strip() or "Partida", unidad=producto.unidad if producto else "H87",
            unidad_texto=producto.unidad_texto if producto else "", clave_prod_serv=producto.clave_prod_serv if producto else "",
            fiscal=dict(fiscal), inventariable=bool(producto and producto.inventariable),
            cantidad=decimal(p.get("cantidad"), Decimal("1"), 4) or Decimal("1"),
            costo_unitario=max(decimal(p.get("precio_unitario"), CERO, 4), CERO),
            descuento_porcentaje=decimal(p.get("descuento_pct"), CERO, 2), importe=CERO, descuento=CERO, traslados=CERO,
            retenciones=CERO, total=CERO,
        )  # fmt: skip
        FichaPartidaCompra.objects.create(partida=partida, tiempo_entrega=texto(p.get("fecha_entrega_partida"), 120))
        ctx.ligar("oc_partidas", p["id"], partida)
        hechas.append(partida)
    resultado = compras.calculo(hechas, orden.moneda)
    if resultado is not None:
        aplicar_montos(orden, hechas, resultado)
        PartidaCompra.objects.bulk_update(hechas, ["importe", "descuento", "traslados", "retenciones", "total"])
        orden.save(update_fields=["subtotal", "descuento", "traslados", "retenciones", "total"])
    antes = decimal(fila.get("total"), CERO, 2)
    if abs(orden.total - antes) > TOLERANCIA:
        ctx.informe.aviso(f"Orden de compra {fila['folio']}: total de ahora {orden.total}, total de entonces {antes}.")
    firmada = bool(fila.get("autorizada_por_2"))
    FichaOrdenCompra.objects.create(
        orden=orden, razon_social=razon, para_cliente=ctx.objeto("clientes", fila.get("para_cliente_id"), Contacto),
        orden_trabajo=ctx.objeto("ordenes_trabajo", fila.get("orden_trabajo_id"), OrdenTrabajo),
        cotizacion=ctx.objeto("cotizaciones", fila.get("cotizacion_id"), Cotizacion),
        referencia_cotizacion_proveedor=texto(fila.get("referencia_cotizacion_proveedor"), 80),
        link_cotizacion_proveedor=texto(fila.get("link_cotizacion_proveedor"))[:200],
        condiciones_pago=texto(fila.get("condiciones_pago"), 200), tiempo_entrega=texto(fila.get("tiempo_entrega_texto"), 200),
        primera_firma=ctx.usuario_de(fila.get("autorizada_por")),
        primera_firma_en=fecha_hora(fila.get("autorizada_en")) if fila.get("autorizada_por") else None,
        autorizada_por=ctx.usuario_de(fila.get("autorizada_por_2")) if firmada else None,
        autorizada_en=fecha_hora(fila.get("autorizada_en")) if firmada else None,
    )  # fmt: skip
    return orden


def recepciones(ctx: Contexto) -> None:
    partidas_por_recepcion: dict[str, list[dict]] = {}
    for p in ctx.origen.filas("recepcion_partidas"):
        partidas_por_recepcion.setdefault(p["recepcion_id"], []).append(p)
    for fila in ctx.origen.filas("recepciones"):
        if ctx.objeto_id("recepciones", fila["id"]):
            ctx.informe.existentes["recepciones"] += 1
            continue
        orden = ctx.objeto("ordenes_compra", fila["orden_compra_id"], OrdenCompra)
        if orden is None:
            ctx.informe.error(f"Recepción {fila['id']}: su orden de compra no se importó.")
            continue
        try:
            with transaction.atomic():
                recepcion = Recepcion.objects.create(
                    orden=orden, numero=orden.recepciones.count() + 1, fecha=fecha(fila["fecha"]),
                    notas=(fila.get("notas") or "").strip(), almacen_id=orden.almacen_id,
                    creado_por=ctx.usuario_de(fila.get("usuario_id") or fila.get("created_by")),
                )  # fmt: skip
                Recepcion.objects.filter(pk=recepcion.pk).update(creado=fecha_hora(fila["created_at"]))
                medio = _elegir(fila.get("medio_recepcion"), MedioRecepcion.values, MedioRecepcion.PAQUETERIA)
                FichaRecepcion.objects.create(
                    recepcion=recepcion, factura_proveedor=texto(fila.get("factura_proveedor"), 60),
                    folio_fiscal=texto(fila.get("folio_factura"), 36), folio_guia=texto(fila.get("folio_guia"), 60), medio=medio,
                )  # fmt: skip
                for p in partidas_por_recepcion.get(fila["id"], []):
                    partida = ctx.objeto("oc_partidas", p["oc_partida_id"], PartidaCompra)
                    if partida is None:
                        raise ValidationError(f"la partida {p['oc_partida_id']} de la orden no se importó.")
                    detalle = PartidaRecepcion.objects.create(
                        recepcion=recepcion, partida=partida, cantidad=decimal(p.get("cantidad_recibida"), Decimal("1"), 4),
                        costo_unitario=max(decimal(p.get("costo_unitario_real"), CERO, 4), CERO),
                        movimiento={"importado": "Supabase"},
                    )  # fmt: skip
                    ctx.ligar("recepcion_partidas", p["id"], detalle)
                ctx.ligar("recepciones", fila["id"], recepcion)
        except (ValidationError, IntegrityError) as e:
            ctx.informe.error(f"Recepción {fila['id']}: {e}")
            continue
        ctx.informe.creados["recepciones"] += 1


def enlaces(ctx: Contexto) -> None:
    """Cada partida de solicitud con la partida de la orden que la surtió y con el material de su orden de trabajo."""
    for p in ctx.origen.filas("oc_partidas"):
        origen = ctx.objeto("solicitud_compra_partidas", p.get("solicitud_partida_id"), PartidaSolicitud)
        compra = ctx.objeto("oc_partidas", p["id"], PartidaCompra)
        if origen is not None and compra is not None and origen.partida_compra_id is None:
            PartidaSolicitud.objects.filter(pk=origen.pk).update(partida_compra=compra)
            ctx.informe.creados["solicitudes ligadas a su orden de compra"] += 1
    for m in ctx.origen.filas("ot_materiales"):
        material = ctx.objeto("ot_materiales", m["id"], MaterialOT)
        solicitud = ctx.objeto("solicitudes_compra", m.get("solicitud_compra_id"), SolicitudCompra)
        if material is None or solicitud is None:
            continue
        candidatas = [x for x in solicitud.partidas.filter(material_ot__isnull=True) if x.producto_id == material.producto_id]
        if len(candidatas) >= 1:
            PartidaSolicitud.objects.filter(pk=candidatas[0].pk).update(material_ot=material)
            ctx.informe.creados["solicitudes ligadas a su material"] += 1

