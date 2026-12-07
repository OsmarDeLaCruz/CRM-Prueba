"""Bloque 10: la bitácora de auditoría de la base anterior (`bitacora`), como historial de cada objeto importado.

La base anterior guardaba, por trigger, la fila completa antes y después de cada cambio. Aquí solo pasan los cambios
reales de cada campo (sin `updated_at` ni lo que no cambió) y cada uno queda en la bitácora del objeto de ahora, con su
fecha, su usuario (cuando ya exista la cuenta) y sus nombres de campo de entonces. Las altas (`INSERT`) no pasan: cada
objeto ya nace con su registro de creación. Los cambios sin diferencias reales y los de tablas sin equivalente se
cuentan en el informe y no se importan.
"""

from collections import Counter

from django.db import transaction
from djangom.auditoria import Evento
from djangom.auditoria.bitacora import nuevo_registro
from djangom.auditoria.models import Registro
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.embudo.models import Oportunidad

from comercial.models import Cotizacion, Levantamiento
from nucleo.models import EquivalenciaSupabase
from operacion.models import Equipo, Remision

from .base import Contexto, fecha_hora

DESTINOS = {"productos": ("productos", Producto), "cotizaciones": ("cotizaciones", Cotizacion),
            "oportunidades": ("oportunidades", Oportunidad), "remisiones": ("remisiones", Remision),
            "levantamientos": ("levantamientos", Levantamiento), "clientes": ("clientes", Contacto),
            "proveedores": ("proveedores", Contacto), "equipos": ("equipos", Equipo)}  # fmt: skip
IGNORAR = {"updated_at", "created_at"}
LOTE = 500


def importar(ctx: Contexto) -> None:
    bitacora(ctx)


def diferencias(antes, despues) -> dict:
    """{campo: [antes, después]} de lo que de verdad cambió entre dos fotos de la fila."""
    antes, despues = antes or {}, despues or {}
    return {k: [antes.get(k), despues.get(k)] for k in sorted(set(antes) | set(despues))
            if k not in IGNORAR and antes.get(k) != despues.get(k)}  # fmt: skip


def bitacora(ctx: Contexto) -> None:
    omitidas = Counter()
    pendientes: list[tuple[str, Registro]] = []
    for fila in ctx.origen.filas("bitacora"):
        if ctx.objeto_id("bitacora", fila["id"]):
            ctx.informe.existentes["bitacora"] += 1
            continue
        if fila["accion"] != "UPDATE":
            omitidas["altas e importaciones"] += 1
            continue
        destino = DESTINOS.get(fila["tabla"])
        objeto = ctx.objeto(destino[0], fila["registro_id"], destino[1]) if destino else None
        if objeto is None:
            omitidas[f"sin objeto de ahora ({fila['tabla']})"] += 1
            continue
        cambios = diferencias(fila.get("datos_antes"), fila.get("datos_despues"))
        if not cambios:
            omitidas["sin cambios reales"] += 1
            continue
        registro = nuevo_registro(objeto, ctx.usuario_de(fila.get("usuario_id")), Evento.CAMPO, cambios,
                                  "Cambio registrado en la base anterior", origen="supabase", fecha=fecha_hora(fila["fecha"]))  # fmt: skip
        pendientes.append((fila["id"], registro))
        if len(pendientes) >= LOTE:
            _guardar(ctx, pendientes)
            pendientes = []
    _guardar(ctx, pendientes)
    for motivo, n in omitidas.items():
        ctx.informe.aviso(f"Bitácora anterior, no se importan {n} filas: {motivo}.")


def _guardar(ctx: Contexto, pendientes: list[tuple[str, Registro]]) -> None:
    if not pendientes:
        return
    with transaction.atomic():
        guardados = Registro.objects.bulk_create([r for _, r in pendientes])
        EquivalenciaSupabase.objects.bulk_create([
            EquivalenciaSupabase(tabla="bitacora", uuid=uuid, destino=Registro._meta.label, objeto_id=str(r.pk))
            for (uuid, _), r in zip(pendientes, guardados, strict=True)
        ])  # fmt: skip
    ctx.informe.creados["bitacora"] += len(pendientes)
