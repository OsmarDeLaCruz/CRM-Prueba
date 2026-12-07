"""Alerta de cotización duplicada: al guardar (y al duplicar) se compara la cotización con las demás del mismo cliente.

Se parece cuando tiene las mismas partidas con las mismas cantidades (el producto, o la descripción si es libre). Sus
propias versiones no cuentan, y tampoco las canceladas o reemplazadas. La alerta solo la ven Dirección y
Administración, que deciden si es una cotización nueva (sigue su curso) o una duplicada (se cancela). El vendedor no
ve el aviso ni de quién es la otra cotización.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from djangom import permisos
from djangom.auditoria import Evento, registrar

from nucleo.empresa import de_mis_empresas

from .models import AlertaDuplicada, Cotizacion, EstadoAlertaDuplicada, EstadoCotizacion

A = EstadoAlertaDuplicada
ROLES_QUE_REVISAN = ("direccion", "administracion")
MAXIMO_A_COMPARAR = 300
# Con una de las dos así ya no hay nada que decidir.
CERRADAS = (EstadoCotizacion.CANCELADA, EstadoCotizacion.REEMPLAZADA)


def puede_revisar(usuario) -> bool:
    """Solo Dirección y Administración."""
    if not getattr(usuario, "is_active", False):
        return False
    if usuario.is_superuser:
        return True
    rol = permisos.rol_de(usuario)
    return rol is not None and all(parte.clave in ROLES_QUE_REVISAN for parte in rol.partes)


def firma(cotizacion: Cotizacion) -> tuple:
    """Lo que identifica a la cotización para compararla: sus partidas (producto o descripción) con su cantidad."""
    return tuple(sorted(
        (f"p{p.producto_id}" if p.producto_id else "d" + " ".join(p.descripcion.lower().split()),
         format(p.cantidad.normalize(), "f"))
        for p in cotizacion.venta.partidas.all()
    ))  # fmt: skip


def _familia(cotizacion: Cotizacion) -> set[int]:
    """La cotización con todas sus versiones, anteriores y siguientes."""
    raiz = cotizacion
    while raiz.padre_id:
        raiz = raiz.padre
    familia, actual = {raiz.pk}, raiz
    while (siguiente := Cotizacion.objects.filter(padre=actual).first()) is not None:
        familia.add(siguiente.pk)
        actual = siguiente
    return familia


def parecidas(cotizacion: Cotizacion) -> list[Cotizacion]:
    mia = firma(cotizacion)
    if not mia:
        return []
    candidatas = (Cotizacion.objects.filter(venta__cliente_id=cotizacion.venta.cliente_id)
                  .exclude(pk__in=_familia(cotizacion))
                  .exclude(estado__in=CERRADAS).filter(autoguardada_por__isnull=True)
                  .select_related("venta").prefetch_related("venta__partidas")
                  .order_by("-pk")[:MAXIMO_A_COMPARAR])  # fmt: skip
    return [c for c in candidatas if firma(c) == mia]


def revisar(cotizacion: Cotizacion) -> None:
    """Deja las alertas de `cotizacion` al día con lo que acaba de guardarse: crea la que falte y quita las pendientes
    que ya no aplican (se corrigió el borrador), en los dos sentidos porque parecerse es simétrico. Una pareja lleva
    una sola alerta, sin importar cuál se guardó primero, y una ya resuelta no vuelve a levantarse."""
    actuales = [c.pk for c in parecidas(cotizacion)]
    AlertaDuplicada.objects.filter(estado=A.PENDIENTE).filter(
        Q(cotizacion=cotizacion) & ~Q(parecida__in=actuales) | Q(parecida=cotizacion) & ~Q(cotizacion__in=actuales)
    ).delete()
    al_reves = set(AlertaDuplicada.objects.filter(parecida=cotizacion, cotizacion__in=actuales)
                   .values_list("cotizacion", flat=True))  # fmt: skip
    for otra in actuales:
        if otra not in al_reves:
            AlertaDuplicada.objects.get_or_create(cotizacion=cotizacion, parecida_id=otra)


def pendientes(usuario=None):
    """Las alertas por revisar de cotizaciones ya guardadas (no las de un borrador que el autoguardado dejó a medias)
    entre dos cotizaciones que siguen vivas. Con `usuario`, solo las de sus empresas (nucleo.empresa)."""
    qs = (AlertaDuplicada.objects.filter(estado=A.PENDIENTE, cotizacion__autoguardada_por__isnull=True)
          .exclude(cotizacion__estado__in=CERRADAS).exclude(parecida__estado__in=CERRADAS))  # fmt: skip
    return qs if usuario is None else de_mis_empresas(qs, usuario, "cotizacion__razon_social")


def marcar_visibles(alertas, usuario) -> list:
    """Pone `parecida_visible` en cada alerta: la parecida puede ser de otra empresa que `usuario` no abre, y entonces
    no se muestra su folio ni su vendedor."""
    alertas = list(alertas)
    visibles = set(de_mis_empresas(Cotizacion.objects.filter(pk__in=[a.parecida_id for a in alertas]), usuario)
                   .values_list("pk", flat=True))  # fmt: skip
    for a in alertas:
        a.parecida_visible = a.parecida_id in visibles
    return alertas


def resolver(alerta: AlertaDuplicada, usuario, decision: str) -> AlertaDuplicada:
    """«nueva»: la cotización sigue su curso. «duplicada»: queda marcada y se cancela con el motivo si su estado lo
    permite (una perdida o rechazada solo queda marcada; quien llama lo sabe por `alerta.cotizacion.estado`). En los
    dos casos se anota en su historial quién decidió."""
    from . import servicios

    if decision not in (A.NUEVA, A.DUPLICADA):
        raise ValidationError("Elige si es una cotización nueva o una duplicada.")
    with transaction.atomic():
        alerta = AlertaDuplicada.objects.select_for_update().select_related("cotizacion", "parecida").get(pk=alerta.pk)
        if alerta.estado != A.PENDIENTE:
            raise ValidationError("Esta alerta ya se revisó.")
        cot, otra = alerta.cotizacion, alerta.parecida
        alerta.estado, alerta.resuelta_por, alerta.resuelta_en = decision, usuario, timezone.now()
        alerta.save(update_fields=["estado", "resuelta_por", "resuelta_en"])
        if decision == A.NUEVA:
            # Es nueva: también lo son las demás parecidas que seguían por revisar.
            AlertaDuplicada.objects.filter(cotizacion=cot, estado=A.PENDIENTE).update(
                estado=A.NUEVA, resuelta_por=usuario, resuelta_en=alerta.resuelta_en)
            registrar(cot, usuario, Evento.NOTA, nota=f"Revisada: es una cotización nueva (se parecía a {otra.folio}).")
        else:
            AlertaDuplicada.objects.filter(cotizacion=cot, estado=A.PENDIENTE).update(
                estado=A.DUPLICADA, resuelta_por=usuario, resuelta_en=alerta.resuelta_en)
            registrar(cot, usuario, Evento.NOTA, nota=f"Revisada: duplicada de {otra.folio}.")
            if cot.puede_pasar_a(EstadoCotizacion.CANCELADA):
                servicios.cambiar_estado(cot, usuario, EstadoCotizacion.CANCELADA, motivo=f"Duplicada de {otra.folio}")
                cot.refresh_from_db(fields=["estado"])
    return alerta
