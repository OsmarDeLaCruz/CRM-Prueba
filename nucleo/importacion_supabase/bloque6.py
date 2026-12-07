"""Bloque 6: finanzas y bitácora de productos: costo de venta (con sus partidas), esquemas y comisiones, historial de
costos de los productos y cambios de clave.

- Un costo de venta se ata a la cotización raíz (versión 1) o, si no tuvo cotización, a la remisión, como pide el modelo
  de ahora; si dos filas de entonces caen en la misma venta se importa la primera y se avisa.
- `historial_costos` (cambios de costo de un producto) pasa a la bitácora del producto con la fecha de entonces.
- `producto_costos` no se importa: es una fila por producto con su último costo, y eso ya vive en la ficha del producto
  (bloque 1). Si el último costo de entonces difiere del de la ficha, se avisa.
- Las comisiones necesitan la cuenta del vendedor: sin ella no se importan y se reportan.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from djangom.auditoria import Evento
from djangom.auditoria.bitacora import nuevo_registro
from djangom.auditoria.models import Registro
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto

from comercial.models import Cotizacion
from finanzas.models import Comision, CostoVenta, EsquemaComision, PartidaCosto
from operacion.models import Remision

from .base import Contexto, datos_del_modelo, decimal, fecha, fecha_hora, texto

CERO = Decimal("0")
LOTE = 500


def importar(ctx: Contexto) -> None:
    costos_venta(ctx)
    esquemas(ctx)
    comisiones(ctx)
    historial_de_costos(ctx)
    cambios_de_clave(ctx)
    ultimo_costo(ctx)


def _documento(ctx: Contexto, fila: dict):
    """(cotización raíz, cotización, remisión, empresa) del documento al que pertenece el costo."""
    if fila.get("documento_tipo") == "remision":
        remision = ctx.objeto("remisiones", fila["documento_id"], Remision)
        return None, None, remision, remision.razon_social if remision else None
    cotizacion = ctx.objeto("cotizaciones", fila["documento_id"], Cotizacion)
    if cotizacion is None:
        return None, None, None, None
    return cotizacion.raiz, cotizacion, None, cotizacion.razon_social


def costos_venta(ctx: Contexto) -> None:
    partidas = {}
    for p in ctx.origen.filas("costos_venta_partidas"):
        partidas.setdefault(p["costo_venta_id"], []).append(p)
    # Una sola fila por venta: la de la versión más reciente de la cotización (la vigente) se importa primero.
    def version(fila):
        cot = ctx.objeto("cotizaciones", fila["documento_id"], Cotizacion) if fila.get("documento_tipo") != "remision" else None
        return -(cot.version if cot else 0)

    for fila in sorted(ctx.origen.filas("costos_venta"), key=version):
        if ctx.objeto_id("costos_venta", fila["id"]):
            ctx.informe.existentes["costos_venta"] += 1
            continue
        raiz, cotizacion, remision, razon = _documento(ctx, fila)
        cliente = ctx.objeto("clientes", fila.get("cliente_id"), Contacto)
        if razon is None or cliente is None:
            ctx.informe.error(f"Costo de venta {fila['folio']}: falta su documento o su cliente.")
            continue
        venta = cotizacion.venta if cotizacion else remision
        try:
            with transaction.atomic():
                costo = CostoVenta.objects.create(
                    razon_social=razon, cotizacion_raiz=raiz, cotizacion=cotizacion, remision=remision,
                    documento_folio=texto(fila["folio"], 30), cliente=cliente, vendedor=ctx.usuario_de(fila.get("vendedor_id")),
                    fecha=fecha(fila["fecha"]), moneda=fila.get("moneda") or "MXN",
                    tipo_cambio=getattr(venta, "tipo_cambio", None) or Decimal("1"),
                    ingreso=decimal(fila.get("ingreso_total"), CERO, 2),
                    costo_estimado=decimal(fila.get("costo_estimado"), CERO, 2), costo_real=decimal(fila.get("costo_real"), None, 2),
                    utilidad_real=decimal(fila.get("utilidad_real"), None, 2),
                    estado_revision=fila.get("estado_revision") or "pendiente", revisado_en=fecha_hora(fila.get("revisado_en")),
                    revisado_por=ctx.usuario_de(fila.get("revisado_por")), cobrada_en=fecha_hora(fila.get("cobrada_en")),
                    cancelada_en=fecha_hora(fila.get("cancelada_en")),
                )  # fmt: skip
                CostoVenta.objects.filter(pk=costo.pk).update(creado=fecha_hora(fila["created_at"]),
                                                               actualizado=fecha_hora(fila["updated_at"]))  # fmt: skip
                for p in sorted(partidas.get(fila["id"], []), key=lambda x: int(x.get("orden") or 0)):
                    cantidad = decimal(p.get("cantidad"), Decimal("1"), 4) or Decimal("1")
                    detalle = PartidaCosto.objects.create(
                        costo_venta=costo, orden=int(p.get("orden") or 0), producto=ctx.objeto("productos", p.get("producto_id"), Producto),
                        codigo=texto(p.get("codigo"), 40), descripcion=(p.get("descripcion") or "").strip() or "Partida",
                        cantidad=cantidad, precio_unitario=(decimal(p.get("ingreso_partida"), CERO, 4) / cantidad).quantize(Decimal("0.0001")),
                        costo_estimado_unitario=decimal(p.get("costo_estimado_unitario"), CERO, 4),
                        costo_real_unitario=decimal(p.get("costo_real_unitario"), None, 4), notas=(p.get("notas") or "").strip(),
                    )  # fmt: skip
                    ctx.ligar("costos_venta_partidas", p["id"], detalle)
                ctx.ligar("costos_venta", fila["id"], costo)
        except IntegrityError:
            ctx.informe.aviso(f"Costo de venta {fila['folio']}: la venta ya tiene el costo de su versión más reciente; este no se repite.")
            continue
        except ValidationError as e:
            ctx.informe.error(f"Costo de venta {fila['folio']}: {e}")
            continue
        ctx.informe.creados["costos_venta"] += 1


def esquemas(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("esquemas_comision"):
        if ctx.objeto_id("esquemas_comision", fila["id"]):
            ctx.informe.existentes["esquemas_comision"] += 1
            continue
        datos = datos_del_modelo(EsquemaComision, fila, ctx, f"Esquema {fila['nombre']}", omitir=("activo",))
        try:
            with transaction.atomic():
                esquema = EsquemaComision.objects.create(vendedor=ctx.usuario_de(fila.get("aplica_a_vendedor_id")),
                                                         activo=bool(fila.get("activo", True)), **datos)  # fmt: skip
                ctx.ligar("esquemas_comision", fila["id"], esquema)
        except IntegrityError:
            ctx.informe.aviso(f"Esquema {fila['nombre']}: ya hay uno activo para ese vendedor; este queda inactivo.")
            with transaction.atomic():
                esquema = EsquemaComision.objects.create(vendedor=ctx.usuario_de(fila.get("aplica_a_vendedor_id")),
                                                         activo=False, **datos)  # fmt: skip
                ctx.ligar("esquemas_comision", fila["id"], esquema)
        ctx.informe.creados["esquemas_comision"] += 1


def comisiones(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("comisiones"):
        if ctx.objeto_id("comisiones", fila["id"]):
            ctx.informe.existentes["comisiones"] += 1
            continue
        vendedor = ctx.usuario_de(fila.get("vendedor_id"))
        esquema = ctx.objeto("esquemas_comision", fila.get("esquema_id"), EsquemaComision)
        raiz, cotizacion, remision, _ = _documento(ctx, {"documento_tipo": fila.get("documento_tipo"), "documento_id": fila["documento_id"]})
        costo = CostoVenta.objects.filter(cotizacion_raiz=raiz).first() if raiz else CostoVenta.objects.filter(remision=remision).first()
        if vendedor is None or esquema is None or costo is None:
            ctx.informe.error(f"Comisión {fila['id']}: falta la cuenta del vendedor, su esquema o su costo de venta.")
            continue
        periodo = fecha(fila["periodo"]).replace(day=1)
        datos = datos_del_modelo(Comision, fila, ctx, f"Comisión {fila['id']}", omitir=("periodo",))
        comision = Comision.objects.create(periodo=periodo, vendedor=vendedor, costo_venta=costo, esquema=esquema, **datos)
        ctx.ligar("comisiones", fila["id"], comision)
        ctx.informe.creados["comisiones"] += 1


def historial_de_costos(ctx: Contexto) -> None:
    """Cada cambio de costo, en la bitácora del producto y con su fecha (en lotes, son casi dos mil)."""
    pendientes, ligas = [], []
    for fila in ctx.origen.filas("historial_costos"):
        if ctx.objeto_id("historial_costos", fila["id"]):
            ctx.informe.existentes["historial_costos"] += 1
            continue
        producto = ctx.objeto("productos", fila.get("producto_id"), Producto)
        if producto is None:
            ctx.informe.error(f"Historial de costo {fila['id']}: su producto no se importó.")
            continue
        cambios = {f"Costo ({fila.get('moneda') or 'MXN'})": [fila.get("costo_anterior"), fila.get("costo_nuevo")]}
        pendientes.append(nuevo_registro(
            producto, ctx.usuario_de(fila.get("usuario_id")), Evento.CAMPO, cambios, texto(fila.get("notas")),
            origen=texto(fila.get("origen"), 30), datos={"referencia": fila.get("referencia_id"), "tipo_cambio": fila.get("tipo_cambio")},
            fecha=fecha_hora(fila["fecha"]),
        ))  # fmt: skip
        ligas.append(fila["id"])
        if len(pendientes) >= LOTE:
            _guardar_lote(ctx, pendientes, ligas)
            pendientes, ligas = [], []
    _guardar_lote(ctx, pendientes, ligas)


def _guardar_lote(ctx: Contexto, registros: list[Registro], ligas: list[str]) -> None:
    if not registros:
        return
    with transaction.atomic():
        for registro, uuid in zip(Registro.objects.bulk_create(registros), ligas, strict=True):
            ctx.ligar("historial_costos", uuid, registro)
    ctx.informe.creados["historial_costos"] += len(registros)


def cambios_de_clave(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("producto_historial_claves"):
        if ctx.objeto_id("producto_historial_claves", fila["id"]):
            ctx.informe.existentes["producto_historial_claves"] += 1
            continue
        producto = ctx.objeto("productos", fila.get("producto_id"), Producto)
        if producto is None:
            ctx.informe.error(f"Cambio de clave {fila['id']}: su producto no se importó.")
            continue
        registro = nuevo_registro(producto, ctx.usuario_de(fila.get("usuario_id")), Evento.CAMPO,
                                  {"Clave": [fila.get("clave_anterior"), fila.get("clave_nueva")]},
                                  fecha=fecha_hora(fila["created_at"]))  # fmt: skip
        registro.save()
        ctx.ligar("producto_historial_claves", fila["id"], registro)
        ctx.informe.creados["producto_historial_claves"] += 1


def ultimo_costo(ctx: Contexto) -> None:
    """`producto_costos` ya está en la ficha del producto; solo se avisa de los que no coinciden."""
    productos = {p["id"]: p for p in ctx.origen.filas("productos")}
    for fila in ctx.origen.filas("producto_costos"):
        producto = productos.get(fila["producto_id"])
        if producto is None:
            continue
        ficha, costo = decimal(producto.get("costo_ultimo"), CERO, 4), decimal(fila.get("costo"), CERO, 4)
        if abs(ficha - costo) > Decimal("0.005"):
            ctx.informe.aviso(f"Producto {producto['clave']}: producto_costos dice {costo} {fila.get('moneda')} "
                              f"({fila.get('origen')}, {fila.get('fecha')}), la ficha trae {ficha}; se queda la ficha.")  # fmt: skip
