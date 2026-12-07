"""Modelos de djangom.pos: caja, turno, movimientos de efectivo, arqueo y las ligas con ventas y pagos.

Lo cobrado no se guarda aquí: `ReciboTurno` solo dice qué `grupo` de `djangom.pagos.Pago` cae en qué turno. El arqueo sí
guarda lo esperado al cerrar, junto a lo contado: es lo que se firmó en ese corte.
"""

import uuid
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from djangom.organizacion.mixin import PorOrganizacion
from djangom.sat import FormaPago, Moneda

DINERO = {"max_digits": 14, "decimal_places": 2}
NO_SE_EDITA = "Un movimiento de caja no se edita ni se borra: una corrección es otro movimiento (revertir_movimiento)."


class Caja(PorOrganizacion, models.Model):
    """Un punto de cobro: de qué almacén salen sus ventas, con qué lista de precios y a qué cliente de mostrador."""

    nombre = models.CharField(max_length=80)
    almacen = models.ForeignKey(
        "djangom_inventario.Almacen", on_delete=models.PROTECT, related_name="+", verbose_name="almacén"
    )
    lista = models.ForeignKey(
        "djangom_catalogo.ListaPrecios", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="lista de precios",
    )  # fmt: skip
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="cliente de mostrador",
    )  # fmt: skip
    moneda = models.CharField(max_length=3, choices=Moneda.choices, default=Moneda.MXN)
    activa = models.BooleanField(default=True)
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nombre", "pk"]
        verbose_name = "caja"
        verbose_name_plural = "cajas"

    def __str__(self) -> str:
        return self.nombre


class EstadoTurno(models.TextChoices):
    ABIERTO = "abierto", "Abierto"
    CERRADO = "cerrado", "Cerrado"


class Turno(PorOrganizacion, models.Model):
    """De la apertura con su fondo al cierre con su arqueo."""

    folio = models.CharField(max_length=40, unique=True, editable=False)
    caja = models.ForeignKey(Caja, on_delete=models.PROTECT, related_name="turnos")
    estado = models.CharField(max_length=8, choices=EstadoTurno.choices, default=EstadoTurno.ABIERTO, db_index=True)
    fondo = models.DecimalField(**DINERO)
    abierto_el = models.DateTimeField(default=timezone.now, editable=False)
    abrio = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    cerrado_el = models.DateTimeField(null=True, blank=True, editable=False)
    cerro = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    notas = models.TextField(blank=True)

    class Meta:
        ordering = ["-abierto_el", "-pk"]
        verbose_name = "turno"
        verbose_name_plural = "turnos"
        constraints = [
            models.UniqueConstraint(fields=["caja"], condition=Q(estado="abierto"), name="dm_pos_un_turno_abierto"),
            models.CheckConstraint(condition=Q(fondo__gte=0), name="dm_pos_turno_fondo_no_negativo"),
        ]

    def __str__(self) -> str:
        return self.folio

    @property
    def abierto(self) -> bool:
        return self.estado == EstadoTurno.ABIERTO


class TipoMovimiento(models.TextChoices):
    ENTRADA = "entrada", "Entrada de efectivo"
    RETIRO = "retiro", "Retiro de efectivo"


class MovimientoQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise TypeError(NO_SE_EDITA)

    def delete(self):
        raise TypeError(NO_SE_EDITA)


class MovimientoCaja(PorOrganizacion, models.Model):
    """Efectivo que entra o sale de la caja y no es un cobro: morralla que traen, un gasto menor, un retiro a bóveda.
    Solo se inserta. `clave` hace idempotente la captura; `revierte` apunta al movimiento que este deshace."""

    turno = models.ForeignKey(Turno, on_delete=models.PROTECT, related_name="movimientos")
    tipo = models.CharField(max_length=8, choices=TipoMovimiento.choices)
    monto = models.DecimalField(**DINERO)
    motivo = models.CharField(max_length=200)
    clave = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    revierte = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reverso", editable=False
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    creado = models.DateTimeField(auto_now_add=True)

    objects = MovimientoQuerySet.as_manager()

    class Meta:
        ordering = ["pk"]
        verbose_name = "movimiento de caja"
        verbose_name_plural = "movimientos de caja"
        constraints = [models.CheckConstraint(condition=Q(monto__gt=0), name="dm_pos_movimiento_monto_positivo")]

    def __str__(self) -> str:
        return f"{self.get_tipo_display()} ${self.monto:,.2f}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise TypeError(NO_SE_EDITA)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError(NO_SE_EDITA)


class EstadoMostrador(models.TextChoices):
    VIGENTE = "vigente", "Vigente"
    CANCELADA = "cancelada", "Cancelada"
    DEVUELTA = "devuelta", "Devuelta"


class VentaMostrador(PorOrganizacion, models.Model):
    """La liga de una venta con el turno donde se hizo. `cambio` es lo único de dinero que no está en pagos: es efectivo
    que entró y salió en el acto, y nunca fue un cobro. `factura` la llena el módulo que timbre (marcar_facturadas)."""

    turno = models.ForeignKey(Turno, on_delete=models.PROTECT, related_name="ventas")
    venta = models.OneToOneField("djangom_ventas.Venta", on_delete=models.PROTECT, related_name="mostrador")
    clave = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    huella = models.CharField(max_length=64, editable=False)
    cambio = models.DecimalField(default=Decimal("0"), **DINERO)
    estado = models.CharField(
        max_length=9, choices=EstadoMostrador.choices, default=EstadoMostrador.VIGENTE, db_index=True
    )
    deshecha_en = models.ForeignKey(
        Turno, null=True, blank=True, on_delete=models.PROTECT, related_name="ventas_deshechas", editable=False
    )
    motivo = models.TextField(blank=True, editable=False)
    factura = models.CharField("referencia de la factura", max_length=80, blank=True, db_index=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        verbose_name = "venta de mostrador"
        verbose_name_plural = "ventas de mostrador"

    def __str__(self) -> str:
        return str(self.venta)


class ReciboTurno(models.Model):
    """Qué recibo de djangom.pagos (su `grupo`) cae en qué turno: cobro, reverso o devolución. Sin montos."""

    turno = models.ForeignKey(Turno, on_delete=models.PROTECT, related_name="recibos")
    mostrador = models.ForeignKey(VentaMostrador, on_delete=models.PROTECT, related_name="recibos")
    grupo = models.UUIDField(unique=True, editable=False)

    class Meta:
        ordering = ["pk"]
        verbose_name = "recibo del turno"
        verbose_name_plural = "recibos del turno"

    def __str__(self) -> str:
        return str(self.grupo)


class ArqueoForma(models.Model):
    """Lo esperado y lo contado de una forma de pago al cerrar el turno."""

    turno = models.ForeignKey(Turno, on_delete=models.PROTECT, related_name="arqueo")
    forma_pago = models.CharField("forma de pago", max_length=2, choices=FormaPago.choices)
    esperado = models.DecimalField(**DINERO)
    contado = models.DecimalField(**DINERO)

    class Meta:
        ordering = ["forma_pago"]
        verbose_name = "arqueo"
        verbose_name_plural = "arqueos"
        constraints = [models.UniqueConstraint(fields=["turno", "forma_pago"], name="dm_pos_arqueo_una_forma")]

    def __str__(self) -> str:
        return f"{self.turno} · {self.forma_pago}"

    @property
    def diferencia(self) -> Decimal:
        return self.contado - self.esperado
