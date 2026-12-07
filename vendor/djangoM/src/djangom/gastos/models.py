"""Modelos de djangom.gastos: la categoría, con su tope y su configuración fiscal, y el gasto.

Los montos del gasto (`subtotal`, `descuento`, `traslados`, `retenciones`, `total`, `total_mxn`) son `editable=False`: los
escribe solo `servicios`, con `calculo`. Nada se borra: un gasto se cancela y una categoría se desactiva. Todo cambio
pasa por servicios.py, que deja la bitácora.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from djangom.documentos.models import DINERO
from djangom.organizacion.mixin import PorOrganizacion
from djangom.sat import FormaPago, Moneda
from djangom.texto import CampoBusqueda


class Estado(models.TextChoices):
    BORRADOR = "borrador", "Borrador"
    ENVIADO = "enviado", "Enviado"
    APROBADO = "aprobado", "Aprobado"
    RECHAZADO = "rechazado", "Rechazado"
    REEMBOLSADO = "reembolsado", "Reembolsado"
    CANCELADO = "cancelado", "Cancelado"

    @classmethod
    def contables(cls) -> list[str]:
        """Los que ya son gasto de la empresa: lo que suma el reporte si no se pide otro estado."""
        return [cls.APROBADO, cls.REEMBOLSADO]


TRANSICIONES = {
    Estado.BORRADOR: {Estado.ENVIADO, Estado.CANCELADO},
    Estado.ENVIADO: {Estado.APROBADO, Estado.RECHAZADO, Estado.CANCELADO},
    Estado.APROBADO: {Estado.REEMBOLSADO, Estado.CANCELADO},
    Estado.RECHAZADO: {Estado.BORRADOR, Estado.CANCELADO},
    Estado.REEMBOLSADO: set(),
    Estado.CANCELADO: set(),
}

TONOS = {
    Estado.BORRADOR: "neutro",
    Estado.ENVIADO: "aviso",
    Estado.APROBADO: "activo",
    Estado.RECHAZADO: "error",
    Estado.REEMBOLSADO: "bien",
    Estado.CANCELADO: "neutro",
}


class FormaPagoGasto(models.TextChoices):
    """Quién puso el dinero, que es lo que decide si hay reembolso. No es la forma de pago del SAT."""

    EMPLEADO = "empleado", "Del empleado"
    EMPRESA = "empresa", "De la empresa"


class CategoriaGasto(PorOrganizacion, models.Model):
    """Sin organización vale para todas. `tope` es por gasto y en pesos; sin él, no hay tope. `fiscal` es el dict de
    `djangom.catalogo` (ver djangom.impuestos); vacío, el de DJANGOM["GASTOS_FISCAL"]."""

    nombre = models.CharField(max_length=120)
    tope = models.DecimalField(
        "tope por gasto (pesos)", max_digits=14, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))],
    )  # fmt: skip
    exige_comprobante = models.BooleanField("exige comprobante", default=True)
    fiscal = models.JSONField("configuración fiscal", default=dict, blank=True)
    activo = models.BooleanField(default=True)
    orden = models.PositiveSmallIntegerField(default=0)
    extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["orden", "nombre", "pk"]
        verbose_name = "categoría de gasto"
        verbose_name_plural = "categorías de gasto"
        constraints = [
            models.UniqueConstraint(
                fields=["organizacion", "nombre"], condition=Q(organizacion__isnull=False),
                name="dm_gastocat_nombre_org",
            ),
            # NULL no choca con NULL en un índice único: las que valen para todas necesitan el suyo.
            models.UniqueConstraint(fields=["nombre"], condition=Q(organizacion__isnull=True), name="dm_gastocat_nombre"),
        ]  # fmt: skip

    def __str__(self) -> str:
        return self.nombre


class Gasto(PorOrganizacion, models.Model):
    """Lo que alguien gastó. `importe` es lo capturado; lo demás sale de él (o del CFDI, si `cfdi` trae algo).

    `revisado_por` es quien aprobó o rechazó. `pago` es la fila de djangom.pagos del reembolso, única mientras esté viva: al
    revertirla se suelta y el gasto vuelve a aprobado. Reembolsado sin `pago` es un histórico de cuando solo se guardaba la
    referencia: ese dinero no está en la tabla de pagos. `reembolso_*` no lleva monto: se reembolsa el total."""

    folio = models.CharField(max_length=40, unique=True, editable=False)
    hecho_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="gastos", verbose_name="quién lo hizo"
    )
    categoria = models.ForeignKey(CategoriaGasto, on_delete=models.PROTECT, related_name="gastos", verbose_name="categoría")
    proveedor = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="gastos"
    )
    concepto = models.CharField(max_length=200)
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    moneda = models.CharField(max_length=3, choices=Moneda.choices, default=Moneda.MXN)
    tipo_cambio = models.DecimalField(
        "tipo de cambio", max_digits=14, decimal_places=6, default=Decimal("1"), validators=[MinValueValidator(0)]
    )
    importe = models.DecimalField("importe capturado", max_digits=14, decimal_places=2)
    incluye_impuestos = models.BooleanField("el importe incluye impuestos", default=True)
    fiscal = models.JSONField("configuración fiscal", default=dict, blank=True)
    subtotal = models.DecimalField(**DINERO)
    descuento = models.DecimalField(**DINERO)
    traslados = models.DecimalField("impuestos trasladados", **DINERO)
    retenciones = models.DecimalField("impuestos retenidos", **DINERO)
    total = models.DecimalField(**DINERO)
    total_mxn = models.DecimalField("total en pesos", **DINERO)
    forma_pago = models.CharField(
        "forma de pago", max_length=8, choices=FormaPagoGasto.choices, default=FormaPagoGasto.EMPLEADO
    )
    uuid = models.CharField("folio fiscal (UUID)", max_length=36, blank=True)
    # Lo que se leyó del XML: lo escribió el emisor, es texto de terceros.
    cfdi = models.JSONField("datos del CFDI", default=dict, blank=True, editable=False)
    avisos = models.JSONField(default=list, blank=True, editable=False)
    notas = models.TextField(blank=True)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.BORRADOR, editable=False)
    enviado_el = models.DateTimeField(null=True, blank=True, editable=False)
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    revisado_el = models.DateTimeField(null=True, blank=True, editable=False)
    motivo_rechazo = models.TextField("motivo de rechazo", blank=True, editable=False)
    reembolso_referencia = models.CharField("referencia del reembolso", max_length=100, blank=True, editable=False)
    reembolso_fecha = models.DateField("fecha del reembolso", null=True, blank=True, editable=False)
    reembolso_forma_pago = models.CharField(
        "forma de pago del reembolso", max_length=2, choices=FormaPago.choices, blank=True, editable=False
    )
    reembolsado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    pago = models.OneToOneField(
        "djangom_pagos.Pago", null=True, blank=True, on_delete=models.PROTECT, related_name="gasto_reembolsado",
        editable=False, verbose_name="pago del reembolso",
    )  # fmt: skip
    motivo_cancelacion = models.TextField("motivo de cancelación", blank=True, editable=False)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)
    busqueda = CampoBusqueda("folio", "concepto", "uuid")

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "gasto"
        verbose_name_plural = "gastos"
        indexes = [
            models.Index(fields=["estado", "fecha"], name="dm_gasto_estado_fecha"),
            models.Index(fields=["hecho_por", "fecha"], name="dm_gasto_persona_fecha"),
            models.Index(fields=["categoria", "fecha"], name="dm_gasto_categoria_fecha"),
        ]
        constraints = [
            # Cancelar libera el UUID: lo cancelado no se reembolsa y no vuelve a ningún otro estado.
            models.UniqueConstraint(
                fields=["uuid"], condition=~Q(uuid="") & ~Q(estado="cancelado"), name="dm_gasto_uuid_unico"
            ),
            models.CheckConstraint(condition=Q(importe__gt=0), name="dm_gasto_importe_positivo"),
            models.CheckConstraint(condition=Q(tipo_cambio__gt=0), name="dm_gasto_tipo_cambio_positivo"),
            models.CheckConstraint(
                condition=Q(revisado_por__isnull=True) | ~Q(revisado_por=F("hecho_por")),
                name="dm_gasto_sin_autorrevision",
            ),
            models.CheckConstraint(
                condition=~Q(estado="reembolsado") | (Q(forma_pago="empleado") & ~Q(reembolso_referencia="")),
                name="dm_gasto_reembolso_con_referencia",
            ),
        ]  # fmt: skip

    def __str__(self) -> str:
        return self.folio

    def get_absolute_url(self) -> str:
        return reverse("djangom_gastos:detalle", args=[self.pk])

    @property
    def tono(self) -> str:
        return TONOS.get(self.estado, "neutro")

    @property
    def editable(self) -> bool:
        return self.estado == Estado.BORRADOR
