"""«Falta material»: el taller dice qué falta (tipo, texto y cantidad opcional), la OT pasa a esperar material y el
faltante sale en los pendientes del vendedor y de Compras. Compras lo convierte en solicitud de compra reusando
servicios.solicitar_compra_ot (cada partida entra como material libre de la OT, para que el ciclo de compra, recepción
y apartado sea el mismo de siempre)."""

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from djangom.auditoria import Evento, registrar

from . import servicios
from .models import OT_ABIERTAS, EstadoOT, FaltanteOT, MaterialOT, PartidaFaltante, TipoFaltante

MAX_PARTIDAS = 10
MAX_CANTIDAD = Decimal("1000000")


def partidas_de(tipos, descripciones, cantidades) -> list[dict]:
    """Las líneas capturadas en el diálogo (listas paralelas del POST); las vacías se ignoran."""
    partidas = []
    for tipo, texto, cantidad in zip(tipos, descripciones, cantidades, strict=False):
        texto = (texto or "").strip()
        cantidad = (cantidad or "").strip()
        if not texto and not cantidad:
            continue
        if not texto:
            raise ValidationError("Escribe qué falta en cada línea con cantidad.")
        if tipo not in TipoFaltante.values:
            raise ValidationError("Elige el tipo: base, sello, cople u otro.")
        valor = None
        if cantidad:
            try:
                valor = Decimal(cantidad.replace(",", "."))
            except InvalidOperation:
                raise ValidationError(f"La cantidad «{cantidad}» no es un número.") from None
            if not valor.is_finite() or valor <= 0 or valor >= MAX_CANTIDAD:
                raise ValidationError("La cantidad debe ser mayor que cero.")
        partidas.append({"tipo": tipo, "descripcion": texto[:300], "cantidad": valor})
    if not partidas:
        raise ValidationError("Escribe al menos una línea con lo que falta.")
    if len(partidas) > MAX_PARTIDAS:
        raise ValidationError(f"Hasta {MAX_PARTIDAS} líneas por reporte.")
    return partidas


def reportar_faltante(ot, usuario, partidas: list[dict], nota: str = "") -> FaltanteOT:
    """Guarda qué falta, lo anota en la bitácora y pasa la OT a «Esperando material» (si no lo estaba)."""
    with transaction.atomic():
        ot = servicios._bloquear(ot)
        if ot.estado not in OT_ABIERTAS:
            raise ValidationError(f"La OT {ot.folio} está {ot.get_estado_display().lower()}: ya no espera material.")
        faltante = FaltanteOT.objects.create(orden_trabajo=ot, reportado_por=usuario, nota=(nota or "").strip()[:500])
        PartidaFaltante.objects.bulk_create(PartidaFaltante(faltante=faltante, **p) for p in partidas)
        resumen = str(faltante)
        if ot.estado != EstadoOT.ESPERANDO_MATERIAL:
            servicios._estado(ot, usuario, EstadoOT.ESPERANDO_MATERIAL, f"Falta material: {resumen}"[:500])
        registrar(ot, usuario, Evento.NOTA, nota=f"Falta material: {resumen}" + (f". {faltante.nota}" if faltante.nota else ""))
    return faltante


def comprar_faltante(faltante: FaltanteOT, usuario):
    """Una solicitud de compra con las partidas del faltante (cantidad 1 si no la dijeron)."""
    with transaction.atomic():
        faltante = FaltanteOT.objects.select_for_update(of=("self",)).select_related("orden_trabajo").get(pk=faltante.pk)
        ot = faltante.orden_trabajo
        if not faltante.pendiente or faltante.solicitud_id:
            raise ValidationError("Ese faltante ya tiene solicitud o ya se atendió.")
        if ot.bloqueada:
            raise ValidationError(f"La OT {ot.folio} ya no pide material.")
        materiales = [
            MaterialOT.objects.create(orden_trabajo=ot, descripcion=str(p)[:300], cantidad=p.cantidad or Decimal("1"),
                                      creado_por=usuario)
            for p in faltante.partidas.all()
        ]  # fmt: skip
        solicitud = servicios.solicitar_compra_ot(ot, usuario, materiales)
        faltante.solicitud = solicitud
        faltante.save(update_fields=["solicitud"])
        servicios.nota_ot(ot, usuario, f"Solicitud de compra {solicitud.folio} por el faltante: {faltante}")
    return solicitud


def atender_faltante(faltante: FaltanteOT, usuario, resolucion: str = "") -> FaltanteOT:
    resolucion = (resolucion or "").strip() or "se resolvió"
    with transaction.atomic():
        ot = servicios._bloquear(faltante.orden_trabajo)
        if not servicios.atender_faltantes(ot, usuario, resolucion, [faltante]):
            raise ValidationError("Ese faltante ya estaba atendido.")
    faltante.refresh_from_db()
    return faltante

