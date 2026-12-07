"""Bloque 3b: cotizaciones (venta de djangoM + ficha COEBSA), sus partidas, componentes y versiones.

Se escribe directo y no por `comercial.servicios.guardar_cotizacion`, que daría folios nuevos, fecharía todo hoy y
recalcularía precios: aquí se conservan el folio, las fechas, los precios y los importes que el cliente ya vio. Los
montos se calculan con la misma función de djangoM (`ventas.calculo`) y se comparan con los de la base anterior.

- Estado: borrador, enviada, aceptada (pedido, con folio PED-<folio>) y cancelada pasan tal cual; perdida queda
  «perdida» sobre una venta enviada. Una versión sustituida por otra queda «reemplazada» con su venta cancelada, como
  hace `nueva_version`.
- Folio interno de la venta: COT-<folio>, para no chocar con la serie de ventas de djangoM.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from djangom.auditoria import Evento, registrar
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto, PersonaDeContacto
from djangom.documentos.servicios import aplicar_montos
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Estado as EstadoVenta
from djangom.ventas.models import PartidaVenta, Venta

from comercial.models import (
    UNIDADES_SAT,
    Componente,
    Cotizacion,
    EstadoCotizacion,
    Levantamiento,
    PartidaCotizacion,
    TipoPartida,
    UnidadMedida,
)
from nucleo.models import RazonSocial, TerminosCondiciones
from nucleo.montos import fiscal_iva

from .base import Contexto, decimal, fecha, fecha_hora, texto

E = EstadoCotizacion
CERO = Decimal("0")
TOLERANCIA = Decimal("0.01")
ESTADO_VENTA = {"borrador": EstadoVenta.BORRADOR, "enviada": EstadoVenta.ENVIADA, "aceptada": EstadoVenta.ACEPTADA,
                "cancelada": EstadoVenta.CANCELADA}  # fmt: skip


def importar(ctx: Contexto) -> None:
    cotizaciones(ctx)
    versiones(ctx)
    componentes(ctx)


def _estado(fila: dict, es_padre: bool) -> tuple[str, str]:
    """(estado de la cotización, estado de la venta)."""
    viejo = fila["estado"]
    if es_padre:
        return E.REEMPLAZADA, EstadoVenta.CANCELADA
    if viejo in E.values:
        return viejo, ESTADO_VENTA.get(viejo, EstadoVenta.ENVIADA)
    return E.ENVIADA, EstadoVenta.ENVIADA


def _unidad(valor) -> str:
    clave = texto(valor).lower()
    return clave if clave in UnidadMedida.values else ""


def _venta(ctx: Contexto, fila: dict, cliente: Contacto, estado_venta: str) -> Venta:
    aceptada = fecha_hora(fila.get("aceptada_en")) or (fecha_hora(fila["created_at"]) if estado_venta == "aceptada" else None)
    vendedor = ctx.usuario_de(fila.get("vendedor_id"))
    extra = {}
    perfil = ctx.perfil(fila.get("vendedor_id"))
    if perfil and vendedor is None:
        extra["vendedor_anterior"] = perfil.get("nombre_completo") or perfil.get("email") or ""
    venta = Venta(
        folio=f"COT-{fila['folio']}", folio_pedido=f"PED-{fila['folio']}" if estado_venta == "aceptada" else "",
        estado=estado_venta, cliente=cliente, vendedor=vendedor, creado_por=ctx.usuario_de(fila.get("created_by")),
        moneda=fila.get("moneda") or "MXN", tipo_cambio=decimal(fila.get("tipo_cambio"), Decimal("1")) or Decimal("1"),
        fecha=fecha(fila["fecha"]), vigencia=fecha(fila.get("fecha_vencimiento")),
        notas=(fila.get("notas_observaciones") or "").strip(), notas_internas=(fila.get("notas") or "").strip(),
        enviada_el=fecha_hora(fila.get("enviada_en")), aceptada_el=aceptada,
        cancelada_el=fecha_hora(fila.get("cancelada_en")), motivo_cancelacion=(fila.get("motivo_cancelacion") or "").strip(),
        subtotal=CERO, descuento=CERO, traslados=CERO, retenciones=CERO, total=CERO, extra=extra,
    )  # fmt: skip
    if estado_venta != EstadoVenta.BORRADOR:
        c = cliente
        venta.datos_cliente = {"nombre": c.nombre, "razon_social": c.razon_social, "rfc": c.rfc,
                               "regimen_fiscal": c.regimen_fiscal, "cp_fiscal": c.cp_fiscal, "correo": c.correo}  # fmt: skip
    venta.save()
    Venta.objects.filter(pk=venta.pk).update(creado=fecha_hora(fila["created_at"]),
                                             actualizado=fecha_hora(fila["updated_at"]))  # fmt: skip
    return venta


def _descuento(ctx: Contexto, fila: dict, venta: Venta) -> Decimal:
    """El descuento global en %. La base anterior también admitía un monto fijo; el de ahora solo porcentaje, así que
    un monto se convierte (con 2 decimales) y el original queda en las notas internas de la venta."""
    porcentaje = decimal(fila.get("descuento_porcentaje"), CERO, 2)
    monto = decimal(fila.get("descuento_monto"), CERO, 2)
    if porcentaje > 0 or monto <= 0:
        return porcentaje
    base = sum((decimal(p.get("importe"), CERO, 2) for p in ctx.origen.filas("cotizacion_partidas")
                if p["cotizacion_id"] == fila["id"]), CERO)  # fmt: skip
    if base <= 0:
        return CERO
    porcentaje = min((monto / base * 100).quantize(Decimal("0.01")), Decimal("100"))
    nota = f"Descuento original: ${monto} (convertido a {porcentaje}%)."
    venta.notas_internas = "\n".join(x for x in (venta.notas_internas, nota) if x)
    venta.save(update_fields=["notas_internas"])
    ctx.informe.aviso(f"Cotización {fila['folio']}: descuento de ${monto} convertido a {porcentaje}%.")
    return porcentaje


def _partidas(ctx: Contexto, fila: dict, venta: Venta, fiscal: dict, descuento: Decimal) -> list[PartidaVenta]:
    hechas = []
    partidas = sorted((p for p in ctx.origen.filas("cotizacion_partidas") if p["cotizacion_id"] == fila["id"]),
                      key=lambda p: (int(p.get("orden") or 0), p["created_at"]))  # fmt: skip
    for orden, p in enumerate(partidas, start=1):
        producto = ctx.objeto("productos", p.get("producto_id"), Producto)
        unidad = _unidad(p.get("unidad"))
        partida = PartidaVenta(
            venta=venta, orden=orden, producto=producto,
            codigo=texto(p.get("codigo"), 40) or (producto.codigo if producto else ""),
            descripcion=(p.get("descripcion") or "").strip() or (producto.nombre if producto else "Partida"),
            unidad=UNIDADES_SAT.get(unidad, producto.unidad if producto else "H87"),
            unidad_texto=UnidadMedida(unidad).label.lower() if unidad else (producto.unidad_texto if producto else ""),
            clave_prod_serv=producto.clave_prod_serv if producto else "", fiscal=dict(fiscal),
            inventariable=bool(producto and producto.inventariable),
            cantidad=decimal(p.get("cantidad"), Decimal("1"), 4) or Decimal("1"),
            precio_unitario=max(decimal(p.get("precio_unitario"), CERO, 4), CERO), origen_precio="manual",
            descuento_porcentaje=descuento, importe=CERO, descuento=CERO, traslados=CERO, retenciones=CERO, total=CERO,
        )  # fmt: skip
        partida.save()
        tipo = p.get("tipo") if p.get("tipo") in TipoPartida.values else TipoPartida.CATALOGO
        entrega = texto(p.get("tiempo_entrega_partida"), 120)
        ficha = getattr(producto, "ficha", None) if producto else None
        PartidaCotizacion.objects.create(
            partida=partida, tipo=tipo, marca=texto(p.get("marca"), 60), unidad=unidad,
            familia=getattr(ficha, "familia", "") or "", tiempo_entrega=entrega, entrega_automatica=False,
            notas_internas=(p.get("notas_internas") or "").strip(),
        )  # fmt: skip
        ctx.ligar("cotizacion_partidas", p["id"], partida)
        hechas.append(partida)
    return hechas


def _montos(ctx: Contexto, fila: dict, venta: Venta, partidas: list[PartidaVenta]) -> None:
    """Calcula con la regla de djangoM y avisa si no coincide con lo que la base anterior le mostró al cliente."""
    resultado = ventas.calculo(partidas, venta.moneda)
    if resultado is not None:
        aplicar_montos(venta, partidas, resultado)
        PartidaVenta.objects.bulk_update(partidas, ["importe", "descuento", "traslados", "retenciones", "total"])
        venta.save(update_fields=["subtotal", "descuento", "traslados", "retenciones", "total"])
    antes = decimal(fila.get("total"), CERO, 2)
    if abs(venta.total - antes) > TOLERANCIA:
        ctx.informe.aviso(f"Cotización {fila['folio']}: total de ahora {venta.total}, total de entonces {antes}.")


def cotizaciones(ctx: Contexto) -> None:
    filas = ctx.origen.filas("cotizaciones")
    padres = {f["cotizacion_padre_id"] for f in filas if f.get("cotizacion_padre_id")}
    # Las versiones se crean después de su padre (el padre es OneToOne y la versión lo exige).
    for fila in sorted(filas, key=lambda f: (int(f.get("version") or 1), f["created_at"])):
        if ctx.objeto_id("cotizaciones", fila["id"]):
            ctx.informe.existentes["cotizaciones"] += 1
            continue
        razon = ctx.objeto("razones_sociales", fila["razon_social_id"], RazonSocial)
        cliente = ctx.objeto("clientes", fila.get("cliente_id"), Contacto)
        padre = None
        if fila.get("cotizacion_padre_id"):
            padre = ctx.objeto("cotizaciones", fila["cotizacion_padre_id"], Cotizacion)
        if razon is None or cliente is None or (fila.get("cotizacion_padre_id") and padre is None):
            ctx.informe.error(f"Cotización {fila['folio']}: falta su empresa, su cliente o su versión anterior.")
            continue
        estado, estado_venta = _estado(fila, fila["id"] in padres)
        try:
            with transaction.atomic():
                venta = _venta(ctx, fila, cliente, estado_venta)
                aplica = bool(fila.get("aplica_iva", True))
                tasa = decimal(fila.get("iva_porcentaje"), Decimal("16"), 2)
                descuento = _descuento(ctx, fila, venta)
                partidas = _partidas(ctx, fila, venta, fiscal_iva(aplica, tasa), descuento)
                _montos(ctx, fila, venta, partidas)
                terminos = ctx.objeto("terminos_condiciones", fila.get("terminos_id"), TerminosCondiciones)
                cotizacion = Cotizacion.objects.create(
                    venta=venta, razon_social=razon, folio=fila["folio"], version=int(fila.get("version") or 1),
                    padre=padre, estado=estado, persona=ctx.objeto("cliente_contactos", fila.get("contacto_id"), PersonaDeContacto),
                    atencion_a=texto(fila.get("atencion_a"), 160), vigencia_dias=int(fila.get("vigencia_dias") or 0),
                    descuento_porcentaje=descuento, aplica_iva=aplica, tasa_iva=tasa,
                    tiempo_entrega=texto(fila.get("tiempo_entrega_texto"), 200),
                    condiciones_pago=texto(fila.get("condiciones_pago_texto"), 200),
                    lugar_entrega=texto(fila.get("lugar_entrega"), 200) or "LAB, Guadalajara", terminos=terminos,
                    terminos_texto=(fila.get("terminos_texto") or "").strip(),
                    levantamiento=ctx.objeto("levantamientos", fila.get("levantamiento_id"), Levantamiento),
                    oc_cliente=texto(fila.get("oc_cliente"), 60), etiquetas=list(fila.get("etiquetas") or []),
                    motivo_perdida=texto(fila.get("motivo_perdida"), 200), competidor=texto(fila.get("competidor"), 120),
                    seguimiento_desde=fecha_hora(fila.get("enviada_en")) if estado in (E.ENVIADA, E.EN_SEGUIMIENTO) else None,
                    convertida_en=fecha_hora(fila.get("convertida_en")),
                )  # fmt: skip
                Cotizacion.objects.filter(pk=cotizacion.pk).update(
                    creado=fecha_hora(fila["created_at"]), actualizado=fecha_hora(fila["updated_at"]))
                registrar(cotizacion, ctx.usuario_de(fila.get("created_by")), Evento.CREADO,
                          nota=f"Cotización {cotizacion.folio} (importada de Supabase)", fecha=fecha_hora(fila["created_at"]))
                ctx.ligar("cotizaciones", fila["id"], cotizacion)
        except ValidationError as e:
            ctx.informe.error(f"Cotización {fila['folio']}: {'; '.join(e.messages)}")
            continue
        ctx.informe.creados["cotizaciones"] += 1


def versiones(ctx: Contexto) -> None:
    """La versión sustituida anota cuándo lo fue: el día en que se creó la versión que la reemplaza."""
    for fila in ctx.origen.filas("cotizaciones"):
        if not fila.get("cotizacion_padre_id"):
            continue
        padre = ctx.objeto("cotizaciones", fila["cotizacion_padre_id"], Cotizacion)
        if padre is not None and padre.reemplazada_en is None:
            Cotizacion.objects.filter(pk=padre.pk).update(reemplazada_en=fecha_hora(fila["created_at"]))
            ctx.informe.creados["versiones enlazadas"] += 1


def componentes(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("partida_componentes"):
        if ctx.objeto_id("partida_componentes", fila["id"]):
            ctx.informe.existentes["partida_componentes"] += 1
            continue
        partida = ctx.objeto("cotizacion_partidas", fila["partida_id"], PartidaVenta)
        if partida is None:
            ctx.informe.error(f"Componente {fila['id']}: su partida no se importó.")
            continue
        componente = Componente.objects.create(
            partida=partida, orden=Componente.objects.filter(partida=partida).count() + 1,
            producto=ctx.objeto("productos", fila.get("producto_id"), Producto),
            descripcion=texto(fila.get("descripcion"), 300) or "Componente",
            cantidad=decimal(fila.get("cantidad"), Decimal("1"), 4) or Decimal("1"),
            costo_unitario=max(decimal(fila.get("costo_unitario"), CERO, 4), CERO), moneda=fila.get("moneda") or "MXN",
            requiere_compra=bool(fila.get("requiere_compra")), marca=texto(fila.get("marca"), 60),
            notas=(fila.get("notas") or "").strip(),
        )  # fmt: skip
        ctx.ligar("partida_componentes", fila["id"], componente)
        ctx.informe.creados["partida_componentes"] += 1
