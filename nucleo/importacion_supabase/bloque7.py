"""Bloque 7: almacén: apartados de material, tomas físicas y equivalencias de clave.

- Un apartado activo vuelve a apartar el material de verdad (`almacen.servicios.apartar`): baja lo disponible del
  almacén de su empresa como en la base anterior. Los consumidos y liberados se importan como historia, sin reserva.
- Cada apartado se liga a su origen (remisión, orden de trabajo o cotización aceptada), al material de la OT y a la
  partida de la remisión que lo usó.
- Una toma física cerrada pasa como conteo «aplicado» con sus partidas; no se vuelve a aplicar (la existencia que
  cuadró ya está en la del bloque 1).
- `movimientos_inventario` (290) no se reconstruye: la existencia llega como saldo inicial (bloque 1) y el detalle queda
  en el respaldo.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from djangom.auditoria import Evento, registrar
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Conteo, ConteoPartida, EstadoConteo
from djangom.inventario.servicios import SinExistencia

from almacen import servicios as almacen
from almacen.models import Apartado, Equivalencia, EstadoApartado, Etapa
from comercial.models import Cotizacion
from nucleo.models import RazonSocial
from operacion.models import MaterialOT, OrdenTrabajo, PartidaRemision, Remision

from .base import Contexto, decimal, fecha, fecha_hora, texto

ORIGENES = {"remision": ("remisiones", Remision), "orden_trabajo": ("ordenes_trabajo", OrdenTrabajo),
            "cotizacion_aceptada": ("cotizaciones", Cotizacion)}  # fmt: skip
CERO = Decimal("0")


def importar(ctx: Contexto) -> None:
    apartados(ctx)
    tomas(ctx)
    equivalencias(ctx)


def _elegir(valor, opciones, defecto):
    valor = texto(valor)
    return valor if valor in opciones else defecto


def _origen(ctx: Contexto, fila: dict):
    tabla, modelo = ORIGENES.get(fila.get("origen_tipo"), (None, None))
    return (ctx.objeto(tabla, fila.get("origen_id"), modelo), fila["origen_tipo"]) if tabla else (None, None)


def apartados(ctx: Contexto) -> None:
    material_de = {m["apartado_id"]: m["id"] for m in ctx.origen.filas("ot_materiales") if m.get("apartado_id")}
    partida_de = {p["apartado_id"]: p["id"] for p in ctx.origen.filas("remision_partidas") if p.get("apartado_id")}
    productos = {p["id"]: p for p in ctx.origen.filas("productos")}
    for fila in ctx.origen.filas("apartados"):
        if ctx.objeto_id("apartados", fila["id"]):
            ctx.informe.existentes["apartados"] += 1
            continue
        producto = ctx.objeto("productos", fila["producto_id"], Producto)
        documento, tipo = _origen(ctx, fila)
        if producto is None or documento is None:
            ctx.informe.error(f"Apartado {fila['id']}: falta su producto o su {fila.get('origen_tipo')}.")
            continue
        razon = documento.razon_social
        estado = _elegir(fila.get("estado"), EstadoApartado.values, EstadoApartado.ACTIVO)
        cantidad = decimal(fila.get("cantidad"), Decimal("1"), 4)
        union = {"remision": {"remision": documento}, "orden_trabajo": {"orden_trabajo": documento},
                 "cotizacion_aceptada": {"cotizacion": documento}}[tipo]  # fmt: skip
        union["material_ot"] = ctx.objeto("ot_materiales", material_de.get(fila["id"]), MaterialOT)
        union["partida_remision"] = ctx.objeto("remision_partidas", partida_de.get(fila["id"]), PartidaRemision)
        usuario = ctx.usuario_de(fila.get("created_by"))
        cliente = ctx.objeto("clientes", fila.get("cliente_id"), Contacto)
        dueno = ctx.objeto("razones_sociales", productos[fila["producto_id"]].get("razon_social_id"), RazonSocial) or razon
        almacen_del_dueno = almacen.almacen_de(dueno)
        try:
            with transaction.atomic():
                # El material sale del almacén de la empresa dueña del producto, aunque el documento sea de otra (como
                # en la base anterior); la pantalla de almacén ya avisa de esos apartados «de antes de separar».
                apartado = Apartado.objects.create(
                    producto=producto, almacen=almacen_del_dueno, cantidad=cantidad,
                    consumido=cantidad if estado == EstadoApartado.CONSUMIDO else CERO, razon_social=razon, cliente=cliente,
                    origen=tipo, fecha_limite=fecha(fila.get("fecha_limite")), creado_por=usuario, estado=estado, **union,
                )  # fmt: skip
                if estado == EstadoApartado.ACTIVO:
                    inventario.reservar(producto, almacen_del_dueno, cantidad, referencia=apartado, usuario=usuario)
                    registrar(apartado, usuario, Evento.CREADO, {"cantidad": [None, str(cantidad)]},
                              f"Para {apartado.origen_folio} (importado de Supabase)")  # fmt: skip
                Apartado.objects.filter(pk=apartado.pk).update(
                    etapa=_elegir(fila.get("etapa_preparacion"), Etapa.values, Etapa.PENDIENTE),
                    creado=fecha_hora(fila.get("fecha_apartado") or fila["created_at"]),
                    entregado_en=fecha_hora(fila.get("entregado_en")), liberado_en=fecha_hora(fila.get("liberado_en")),
                    motivo_liberacion=texto(fila.get("motivo_liberacion")),
                )  # fmt: skip
                ctx.ligar("apartados", fila["id"], apartado)
        except SinExistencia as e:
            ctx.informe.error(f"Apartado {fila['id']} (activo): {e}")
            continue
        except (ValidationError, IntegrityError) as e:
            ctx.informe.error(f"Apartado {fila['id']}: {e}")
            continue
        ctx.informe.creados["apartados"] += 1


def tomas(ctx: Contexto) -> None:
    conteos = {}
    for c in ctx.origen.filas("toma_conteos"):
        conteos.setdefault(c["toma_id"], []).append(c)
    for fila in ctx.origen.filas("tomas_inventario"):
        if ctx.objeto_id("tomas_inventario", fila["id"]):
            ctx.informe.existentes["tomas_inventario"] += 1
            continue
        razon = ctx.objeto("razones_sociales", fila["razon_social_id"], RazonSocial)
        if razon is None:
            ctx.informe.error(f"Toma {fila['nombre']}: su empresa no se importó.")
            continue
        estado = {"cerrada": EstadoConteo.APLICADO, "cancelada": EstadoConteo.CANCELADO}.get(fila.get("estado"), EstadoConteo.ABIERTO)
        try:
            with transaction.atomic():
                conteo = Conteo.objects.create(
                    folio=inventario._folio("conteos", fecha_hora(fila["created_at"])), almacen=almacen.almacen_de(razon),
                    estado=estado, notas="\n".join(t for t in (texto(fila.get("nombre")), texto(fila.get("notas"))) if t),
                    creado_por=ctx.usuario_de(fila.get("created_by")), cerrado=fecha_hora(fila.get("cerrada_en")),
                    cerrado_por=ctx.usuario_de(fila.get("cerrada_por")),
                )  # fmt: skip
                Conteo.objects.filter(pk=conteo.pk).update(creado=fecha_hora(fila["created_at"]))
                for c in conteos.get(fila["id"], []):
                    producto = ctx.objeto("productos", c["producto_id"], Producto)
                    if producto is None:
                        raise ValidationError(f"el producto {c['producto_id']} no se importó.")
                    partida = ConteoPartida.objects.create(conteo=conteo, producto=producto,
                                                           sistema=decimal(c.get("existencia_sistema"), CERO, 4),
                                                           contado=decimal(c.get("cantidad_contada"), None, 4))  # fmt: skip
                    ctx.ligar("toma_conteos", c["id"], partida)
                ctx.ligar("tomas_inventario", fila["id"], conteo)
        except (ValidationError, IntegrityError) as e:
            ctx.informe.error(f"Toma {fila['nombre']}: {e}")
            continue
        ctx.informe.creados["tomas_inventario"] += 1


def equivalencias(ctx: Contexto) -> None:
    for fila in ctx.origen.filas("producto_equivalencias"):
        if ctx.objeto_id("producto_equivalencias", fila["id"]):
            ctx.informe.existentes["producto_equivalencias"] += 1
            continue
        producto = ctx.objeto("productos", fila["producto_id"], Producto)
        if producto is None:
            ctx.informe.error(f"Equivalencia {fila['clave_alterna']}: su producto no se importó.")
            continue
        try:
            with transaction.atomic():
                equivalencia = Equivalencia.objects.create(producto=producto, clave_alterna=texto(fila["clave_alterna"], 60),
                                                           fuente=texto(fila.get("fuente"), 80), notas=(fila.get("notas") or "").strip())  # fmt: skip
                ctx.ligar("producto_equivalencias", fila["id"], equivalencia)
        except IntegrityError:
            ctx.informe.aviso(f"Equivalencia {fila['clave_alterna']} de {producto.codigo}: ya existía.")
            continue
        ctx.informe.creados["producto_equivalencias"] += 1
