"""Bloque 4: operación: órdenes de trabajo (con sus equipos, materiales y bitácora), remisiones, actas de equipo y
servicios, y las órdenes de trabajo históricas.

- `orden_trabajo_componentes` no se importa: cada renglón ya está en `ot_materiales` (misma orden y producto), que es lo
  que la OT de ahora usa para pedir y apartar material.
- Los archivos (firmas, adjuntos de la bitácora) llegan con el bloque de archivos.
- Los apartados de material y las solicitudes de compra se ligan después, en sus bloques.
- Los folios se conservan como estaban; la numeración sigue después del último de cada empresa.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from djangom.auditoria import Evento, registrar
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.ventas.models import PartidaVenta

from catalogos.models import OrdenTrabajoHistorica
from comercial.models import Cotizacion
from nucleo.models import RazonSocial
from operacion.models import (
    COMPONENTES_SERIE,
    Equipo,
    EquipoOT,
    EstadoMaterial,
    MaterialOT,
    OrdenTrabajo,
    PartidaRemision,
    Remision,
    SerieEquipo,
    ServicioEquipo,
)

from .base import (
    Contexto,
    continuar_serie,
    datos_del_modelo,
    decimal,
    fecha_hora,
    numero_de_folio,
    texto,
)

CERO = Decimal("0")


def importar(ctx: Contexto) -> None:
    ordenes(ctx)
    equipos_ot(ctx)
    materiales(ctx)
    bitacora(ctx)
    remisiones(ctx)
    partidas_remision(ctx)
    actas(ctx)
    servicios(ctx)
    historicas(ctx)
    folios(ctx)


def _usuarios(ctx: Contexto, fila: dict, **campos) -> dict:
    """{campo de ahora: cuenta} para los usuarios de la fila; los que no tienen cuenta quedan vacíos."""
    return {nuevo: ctx.usuario_de(fila.get(viejo)) for nuevo, viejo in campos.items()}


def _fechas(modelo, objeto, fila: dict) -> None:
    """Las marcas de tiempo de entonces (las del modelo son automáticas)."""
    modelo.objects.filter(pk=objeto.pk).update(creado=fecha_hora(fila["created_at"]),
                                               actualizado=fecha_hora(fila["updated_at"]))  # fmt: skip


def ordenes(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("ordenes_trabajo"):
        if ctx.objeto_id("ordenes_trabajo", fila["id"]):
            ctx.informe.existentes["ordenes_trabajo"] += 1
            continue
        razon = ctx.objeto("razones_sociales", fila["razon_social_id"], RazonSocial)
        cliente = ctx.objeto("clientes", fila.get("cliente_id"), Contacto)
        if razon is None or cliente is None:
            ctx.informe.error(f"OT {fila['folio']}: falta su empresa o su cliente.")
            continue
        datos = datos_del_modelo(OrdenTrabajo, fila, ctx, f"OT {fila['folio']}",
                                 omitir=("descripcion", "observaciones", "notas", "cantidad"))  # fmt: skip
        observaciones = "\n".join(t for t in (texto(fila.get("observaciones_generales")), texto(fila.get("notas"))) if t)
        try:
            with transaction.atomic():
                ot = OrdenTrabajo.objects.create(
                    razon_social=razon, cliente=cliente, cotizacion=ctx.objeto("cotizaciones", fila.get("cotizacion_id"), Cotizacion),
                    descripcion=(fila.get("descripcion_trabajo") or fila.get("descripcion") or "").strip() or "Trabajo",
                    observaciones=observaciones,
                    **_usuarios(ctx, fila, vendedor="vendedor_id", asignado_a="asignado_a", cerrada_por="cerrada_por",
                                cancelada_por="cancelada_por", creado_por="created_by"),
                    **datos,
                )  # fmt: skip
                _fechas(OrdenTrabajo, ot, fila)
                ctx.ligar("ordenes_trabajo", fila["id"], ot)
        except (ValidationError, IntegrityError) as e:
            ctx.informe.error(f"OT {fila['folio']}: {e}")
            continue
        ctx.informe.creados["ordenes_trabajo"] += 1


def equipos_ot(ctx: Contexto) -> None:
    renombres = {"motor_motorreductor": "motor", "cople_tamano_tipo": "cople", "solera_calzas_adicionales": "solera_calzas",
                 "base_1_material_calibre": "base_1_material", "base_2_material_calibre": "base_2_material"}  # fmt: skip
    for fila in ctx.origen.filas("ot_equipos"):
        if ctx.objeto_id("ot_equipos", fila["id"]):
            ctx.informe.existentes["ot_equipos"] += 1
            continue
        ot = ctx.objeto("ordenes_trabajo", fila["orden_trabajo_id"], OrdenTrabajo)
        if ot is None:
            ctx.informe.error(f"Equipo de OT {fila['id']}: su orden no se importó.")
            continue
        datos = datos_del_modelo(EquipoOT, fila, ctx, f"Equipo de OT {ot.folio}", renombres=renombres)
        equipo = EquipoOT.objects.create(orden_trabajo=ot, **datos)
        ctx.ligar("ot_equipos", fila["id"], equipo)
        ctx.informe.creados["ot_equipos"] += 1


def materiales(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("ot_materiales"):
        if ctx.objeto_id("ot_materiales", fila["id"]):
            ctx.informe.existentes["ot_materiales"] += 1
            continue
        ot = ctx.objeto("ordenes_trabajo", fila["orden_trabajo_id"], OrdenTrabajo)
        if ot is None:
            ctx.informe.error(f"Material {fila['id']}: su orden no se importó.")
            continue
        estado = fila.get("estado") if fila.get("estado") in EstadoMaterial.values else EstadoMaterial.PENDIENTE
        requerida, surtida = decimal(fila.get("cantidad_requerida"), Decimal("1"), 4), decimal(fila.get("cantidad_surtida"), CERO, 4)
        if CERO < surtida < requerida:
            ctx.informe.aviso(f"Material de {ot.folio} ({texto(fila.get('descripcion'), 40)}): surtido parcial {surtida} de "
                              f"{requerida}; el modelo de ahora solo guarda el estado.")  # fmt: skip
        material = MaterialOT.objects.create(
            orden_trabajo=ot, equipo=ctx.objeto("ot_equipos", fila.get("ot_equipo_id"), EquipoOT),
            producto=ctx.objeto("productos", fila.get("producto_id"), Producto),
            descripcion=texto(fila.get("descripcion"), 300) or "Material", cantidad=requerida or Decimal("1"), estado=estado,
            solicitado_almacen_en=fecha_hora(fila.get("solicitado_almacen_en")),
            solicitado_almacen_por=ctx.usuario_de(fila.get("solicitado_almacen_por")),
            creado_por=ctx.usuario_de(fila.get("created_by")),
        )  # fmt: skip
        MaterialOT.objects.filter(pk=material.pk).update(creado=fecha_hora(fila["created_at"]))
        ctx.ligar("ot_materiales", fila["id"], material)
        ctx.informe.creados["ot_materiales"] += 1


def bitacora(ctx: Contexto) -> None:
    """La bitácora de cada OT, como notas con la fecha de entonces."""
    for fila in ctx.origen.filas("ot_bitacora"):
        if ctx.objeto_id("ot_bitacora", fila["id"]):
            ctx.informe.existentes["ot_bitacora"] += 1
            continue
        ot = ctx.objeto("ordenes_trabajo", fila["orden_trabajo_id"], OrdenTrabajo)
        if ot is None:
            ctx.informe.error(f"Bitácora de OT {fila['id']}: su orden no se importó.")
            continue
        nota = texto(fila.get("descripcion")) or texto(fila.get("tipo")) or "Movimiento"
        registro = registrar(ot, ctx.usuario_de(fila.get("usuario_id")), Evento.NOTA, nota=nota,
                             datos={"tipo": fila.get("tipo"), "archivo": fila.get("archivo_url")},
                             fecha=fecha_hora(fila["fecha"]))  # fmt: skip
        ctx.ligar("ot_bitacora", fila["id"], registro)
        ctx.informe.creados["ot_bitacora"] += 1


def remisiones(ctx: Contexto) -> None:
    renombres = {"iva_porcentaje": "tasa_iva", "recibido_por_nombre": "recibido_por", "factura_o_salida": "factura"}
    for fila in ctx.origen.filas("remisiones"):
        if ctx.objeto_id("remisiones", fila["id"]):
            ctx.informe.existentes["remisiones"] += 1
            continue
        razon = ctx.objeto("razones_sociales", fila["razon_social_id"], RazonSocial)
        cliente = ctx.objeto("clientes", fila.get("cliente_id"), Contacto)
        if razon is None or cliente is None:
            ctx.informe.error(f"Remisión {fila['folio']}: falta su empresa o su cliente.")
            continue
        datos = datos_del_modelo(Remision, fila, ctx, f"Remisión {fila['folio']}", renombres=renombres,
                                 omitir=("observaciones", "folio"))  # fmt: skip
        # Cada empresa numeraba las suyas (1576 existe en dos): el prefijo de la empresa las distingue.
        datos["folio"] = f"{razon.prefijo_folios}-REM-{texto(fila['folio'])}"[:30]
        entregar = ", ".join(t for t in (texto(fila.get("direccion_entrega")), texto(fila.get("colonia")), texto(fila.get("cp"))) if t)
        try:
            with transaction.atomic():
                remision = Remision.objects.create(
                    razon_social=razon, cliente=cliente, cotizacion=ctx.objeto("cotizaciones", fila.get("cotizacion_id"), Cotizacion),
                    orden_trabajo=ctx.objeto("ordenes_trabajo", fila.get("orden_trabajo_id"), OrdenTrabajo),
                    entregar_en=entregar[:400], observaciones=(fila.get("observaciones") or "").strip(),
                    **_usuarios(ctx, fila, vendedor="vendedor_id", salida_confirmada_por="salida_confirmada_por",
                                creado_por="created_by"),
                    **datos,
                )  # fmt: skip
                _fechas(Remision, remision, fila)
                ctx.ligar("remisiones", fila["id"], remision)
        except (ValidationError, IntegrityError) as e:
            ctx.informe.error(f"Remisión {fila['folio']}: {e}")
            continue
        ctx.informe.creados["remisiones"] += 1


def _partida_de_venta(remision: Remision, producto) -> PartidaVenta | None:
    """La partida de la cotización que esta remisión entrega: la del mismo producto, si es una sola."""
    if remision.cotizacion_id is None or producto is None:
        return None
    candidatas = list(PartidaVenta.objects.filter(venta_id=remision.cotizacion.venta_id, producto=producto)[:2])
    return candidatas[0] if len(candidatas) == 1 else None


def partidas_remision(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("remision_partidas"):
        if ctx.objeto_id("remision_partidas", fila["id"]):
            ctx.informe.existentes["remision_partidas"] += 1
            continue
        remision = ctx.objeto("remisiones", fila["remision_id"], Remision)
        if remision is None:
            ctx.informe.error(f"Partida de remisión {fila['id']}: su remisión no se importó.")
            continue
        producto = ctx.objeto("productos", fila.get("producto_id"), Producto)
        cantidad = decimal(fila.get("cantidad"), Decimal("1"), 4) or Decimal("1")
        partida = PartidaRemision.objects.create(
            remision=remision, orden=int(fila.get("orden") or 0), producto=producto,
            partida_venta=_partida_de_venta(remision, producto), codigo=texto(fila.get("codigo"), 40),
            descripcion=(fila.get("descripcion") or "").strip() or (producto.nombre if producto else "Partida"),
            cantidad=cantidad, precio_unitario=max(decimal(fila.get("precio_unitario"), CERO, 4), CERO),
            importe=decimal(fila.get("importe"), CERO, 2),
            cantidad_devuelta=min(max(decimal(fila.get("cantidad_devuelta"), CERO, 4), CERO), cantidad),
        )  # fmt: skip
        ctx.ligar("remision_partidas", fila["id"], partida)
        ctx.informe.creados["remision_partidas"] += 1


def actas(ctx: Contexto) -> None:
    renombres = {"folio_acta": "folio", "factura_remision": "factura"}
    for fila in ctx.origen.filas("equipos"):
        if ctx.objeto_id("equipos", fila["id"]):
            ctx.informe.existentes["equipos"] += 1
            continue
        razon = ctx.objeto("razones_sociales", fila["razon_social_id"], RazonSocial)
        if razon is None:
            ctx.informe.error(f"Acta {fila['folio_acta']}: su empresa no se importó.")
            continue
        datos = datos_del_modelo(Equipo, fila, ctx, f"Acta {fila['folio_acta']}", renombres=renombres)
        try:
            with transaction.atomic():
                acta = Equipo.objects.create(
                    razon_social=razon, cliente=ctx.objeto("clientes", fila.get("cliente_id"), Contacto),
                    orden_trabajo=ctx.objeto("ordenes_trabajo", fila.get("orden_trabajo_id"), OrdenTrabajo),
                    equipo_ot=ctx.objeto("ot_equipos", fila.get("ot_equipo_id"), EquipoOT),
                    creado_por=ctx.usuario_de(fila.get("created_by")), **datos,
                )  # fmt: skip
                _fechas(Equipo, acta, fila)
                _series(acta, fila)
                ctx.ligar("equipos", fila["id"], acta)
        except (ValidationError, IntegrityError) as e:
            ctx.informe.error(f"Acta {fila['folio_acta']}: {e}")
            continue
        ctx.informe.creados["equipos"] += 1
    for fila in ctx.origen.filas("remisiones"):  # la remisión que entregó un acta
        acta = ctx.objeto("equipos", fila.get("equipo_id"), Equipo)
        remision = ctx.objeto("remisiones", fila["id"], Remision)
        if acta is not None and remision is not None and acta.remision_id is None:
            Equipo.objects.filter(pk=acta.pk).update(remision=remision)
            SerieEquipo.objects.filter(acta=acta, remision__isnull=True).update(remision=remision)


def _series(acta, fila: dict) -> None:
    """Las series del acta vieja (cuatro textos, con varias piezas separadas por comas) a una fila por pieza."""
    por_componente = {c: [p.strip()[:80] for p in str(fila.get(f"serie_{c}") or "").split(",") if p.strip()]
                      for c in COMPONENTES_SERIE}  # fmt: skip
    piezas = max((len(v) for v in por_componente.values()), default=0)
    SerieEquipo.objects.bulk_create([
        SerieEquipo(acta=acta, orden=n + 1, **{c: (v[n] if n < len(v) else "") for c, v in por_componente.items()})
        for n in range(piezas)
    ])  # fmt: skip


def servicios(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("equipo_servicios"):
        if ctx.objeto_id("equipo_servicios", fila["id"]):
            ctx.informe.existentes["equipo_servicios"] += 1
            continue
        acta = ctx.objeto("equipos", fila["equipo_id"], Equipo)
        if acta is None:
            ctx.informe.error(f"Servicio de equipo {fila['id']}: su acta no se importó.")
            continue
        datos = datos_del_modelo(ServicioEquipo, fila, ctx, "Servicio de equipo", omitir=("notas",))
        notas = "\n".join(t for t in (texto(fila.get("notas")), f"Refacciones: {texto(fila.get('refacciones_usadas'))}"
                                       if texto(fila.get("refacciones_usadas")) else "") if t)  # fmt: skip
        servicio = ServicioEquipo.objects.create(
            equipo=acta, orden_trabajo=ctx.objeto("ordenes_trabajo", fila.get("orden_trabajo_id"), OrdenTrabajo),
            notas=notas, creado_por=ctx.usuario_de(fila.get("created_by")), **datos,
        )  # fmt: skip
        ctx.ligar("equipo_servicios", fila["id"], servicio)
        ctx.informe.creados["equipo_servicios"] += 1


def historicas(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("ordenes_trabajo_historicas"):
        if ctx.objeto_id("ordenes_trabajo_historicas", fila["id"]):
            ctx.informe.existentes["ordenes_trabajo_historicas"] += 1
            continue
        datos = datos_del_modelo(OrdenTrabajoHistorica, fila, ctx, f"OT histórica {fila['folio']}",
                                 renombres={"cliente_texto": "cliente_texto", "vendedor_texto": "vendedor_texto"},
                                 omitir=("datos_originales",))  # fmt: skip
        historica = OrdenTrabajoHistorica.objects.create(
            cliente=ctx.objeto("clientes", fila.get("cliente_id"), Contacto), vendedor=ctx.usuario_de(fila.get("vendedor_id")),
            datos_originales=fila.get("datos_originales") or {}, **datos,
        )  # fmt: skip
        ctx.ligar("ordenes_trabajo_historicas", fila["id"], historica)
        ctx.informe.creados["ordenes_trabajo_historicas"] += 1


def folios(ctx: Contexto) -> None:
    """El siguiente folio de OT, acta y remisión de cada empresa sigue después del último que llegó."""
    for tabla, campo, documento in (("ordenes_trabajo", "folio", "orden_trabajo"), ("equipos", "folio_acta", "equipo")):
        mayor: dict[str, tuple[int, int]] = {}
        for fila in ctx.origen.filas(tabla):
            hallado = numero_de_folio(fila[campo])
            if hallado and hallado > mayor.get(fila["razon_social_id"], (0, 0)):
                mayor[fila["razon_social_id"]] = hallado
        for uuid, (anio, numero) in mayor.items():
            razon = ctx.objeto("razones_sociales", uuid, RazonSocial)
            if razon is not None:
                continuar_serie(razon, documento, numero, anio)
