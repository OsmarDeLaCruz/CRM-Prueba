"""Finanzas: costo real de cada venta y comisiones de los vendedores.

Una venta, una fila de costo (el original contaba la V2 y la remisión de la misma venta como ventas aparte).
La llave es la cotización raíz (versión 1) o, si la venta no tuvo cotización, la remisión de venta.
Los cobros son de djangom.pagos (una sola tabla de pagos) y el saldo sale solo de ahí (`servicios.estados_de_cobro`).
`cobrada_en` marca el momento de la comisión; sin filas de pago, es un cobro de antes y sigue contando como cobrado.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

DINERO = {"max_digits": 14, "decimal_places": 2}
CUATRO = {"max_digits": 14, "decimal_places": 4}
MONEDAS = [("MXN", "MXN"), ("USD", "USD"), ("EUR", "EUR")]
CERO = Decimal("0")
PORCENTAJE = {
    "max_digits": 5, "decimal_places": 2, "default": CERO,
    "validators": [MinValueValidator(0), MaxValueValidator(100)],
}  # fmt: skip


def _usuario(**extra):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", **extra
    )


class EstadoRevision(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    EN_REVISION = "en_revision", "En revisión"
    CONFIRMADO = "confirmado", "Confirmado"


class CostoVenta(models.Model):
    """El costo real de una venta, para la utilidad y la comisión. `documento_folio` es el del documento vigente
    (la versión aceptada o la remisión); si una versión nueva reemplaza a la aceptada, la fila se cancela y la
    versión que se acepte después la reactiva con sus partidas: nunca hay dos filas para la misma venta."""

    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="costos_venta", verbose_name="razón social"
    )
    cotizacion_raiz = models.OneToOneField(
        "comercial.Cotizacion", null=True, blank=True, on_delete=models.PROTECT, related_name="costo_venta",
        verbose_name="cotización (versión 1)",
    )  # fmt: skip
    cotizacion = models.ForeignKey(
        "comercial.Cotizacion", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="versión vigente",
    )  # fmt: skip
    remision = models.OneToOneField(
        "operacion.Remision", null=True, blank=True, on_delete=models.PROTECT, related_name="costo_venta",
        verbose_name="remisión (venta sin cotización)",
    )  # fmt: skip
    documento_folio = models.CharField("folio del documento", max_length=30)
    cliente = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="+")
    vendedor = _usuario()
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    moneda = models.CharField(max_length=3, choices=MONEDAS, default="MXN")
    tipo_cambio = models.DecimalField("tipo de cambio", max_digits=14, decimal_places=6, default=Decimal("1"))
    ingreso = models.DecimalField("ingreso (sin IVA)", default=CERO, **DINERO)
    costo_estimado = models.DecimalField("costo estimado", default=CERO, editable=False, **DINERO)
    costo_real = models.DecimalField("costo real", null=True, blank=True, editable=False, **DINERO)
    utilidad_real = models.DecimalField("utilidad real", null=True, blank=True, editable=False, **DINERO)
    estado_revision = models.CharField(
        "revisión", max_length=12, choices=EstadoRevision.choices, default=EstadoRevision.PENDIENTE, db_index=True
    )
    revisado_en = models.DateTimeField(null=True, blank=True, editable=False)
    revisado_por = _usuario(editable=False)
    cobrada_en = models.DateTimeField(null=True, blank=True, editable=False)
    cancelada_en = models.DateTimeField(null=True, blank=True, editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["fecha", "pk"]
        verbose_name = "costo de venta"
        verbose_name_plural = "costos de venta"
        constraints = [
            models.CheckConstraint(
                condition=Q(cotizacion_raiz__isnull=False, remision__isnull=True)
                | Q(cotizacion_raiz__isnull=True, remision__isnull=False),
                name="finanzas_costo_una_llave",
            ),
        ]

    def __str__(self):
        return f"Costo de {self.documento_folio}"

    @property
    def vigente(self) -> bool:
        return self.cancelada_en is None

    @property
    def total(self) -> Decimal:
        """Lo que el cliente paga, con IVA, del documento vigente; `ingreso` es sin IVA y sirve para la utilidad."""
        return self.remision.total if self.remision_id else self.cotizacion.venta.total


class PartidaCosto(models.Model):
    costo_venta = models.ForeignKey(CostoVenta, on_delete=models.CASCADE, related_name="partidas")
    orden = models.PositiveSmallIntegerField(default=0)
    producto = models.ForeignKey(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    codigo = models.CharField("código", max_length=40, blank=True)
    descripcion = models.TextField("descripción")
    cantidad = models.DecimalField(**CUATRO)
    precio_unitario = models.DecimalField("precio unitario", **CUATRO)
    costo_estimado_unitario = models.DecimalField("costo al cierre", default=CERO, **CUATRO)
    costo_real_unitario = models.DecimalField("costo real unitario", null=True, blank=True, **CUATRO)
    notas = models.TextField(blank=True)

    class Meta:
        ordering = ["costo_venta", "orden", "pk"]
        verbose_name = "partida de costo"
        verbose_name_plural = "partidas de costo"
        constraints = [
            models.CheckConstraint(
                condition=Q(costo_real_unitario__isnull=True) | Q(costo_real_unitario__gte=0),
                name="finanzas_partida_costo_no_negativo",
            )
        ]

    def __str__(self):
        return f"{self.cantidad.normalize():f} × {self.descripcion[:60]}"


class TipoEsquema(models.TextChoices):
    VENTA = "porcentaje_venta", "Porcentaje de venta"
    UTILIDAD = "porcentaje_utilidad", "Porcentaje de utilidad"
    MIXTO = "mixto", "Mixto"
    TABULADOR = "tabulador", "Tabulador por % de utilidad"


class BaseTabulador(models.TextChoices):
    UTILIDAD = "utilidad", "Utilidad"
    VENTA = "venta", "Venta"


class Momento(models.TextChoices):
    FACTURAR = "facturar", "Al facturar"
    COBRAR = "cobrar", "Al cobrar"


class EsquemaComision(models.Model):
    """Cómo se paga la comisión. Uno con vendedor gana sobre el general (sin vendedor)."""

    nombre = models.CharField(max_length=120)
    tipo = models.CharField(max_length=20, choices=TipoEsquema.choices, default=TipoEsquema.VENTA)
    momento = models.CharField("se genera", max_length=10, choices=Momento.choices, default=Momento.FACTURAR)
    porcentaje = models.DecimalField("porcentaje sobre venta", **PORCENTAJE)
    porcentaje_utilidad = models.DecimalField("porcentaje sobre utilidad", **PORCENTAJE)
    # Solo para el tabulador: el porcentaje del tramo se aplica sobre la utilidad o sobre la venta.
    base_tabulador = models.CharField(
        "el tabulador se aplica sobre", max_length=10, choices=BaseTabulador.choices, default=BaseTabulador.UTILIDAD,
    )  # fmt: skip
    vendedor = _usuario(help_text="Vacío: esquema general.")
    activo = models.BooleanField(default=True)
    condiciones = models.TextField(blank=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "esquema de comisión"
        verbose_name_plural = "esquemas de comisión"
        constraints = [
            models.UniqueConstraint(
                fields=["vendedor"], condition=Q(activo=True, vendedor__isnull=False),
                name="finanzas_un_esquema_activo_por_vendedor",
            ),
            models.UniqueConstraint(
                fields=["activo"], condition=Q(activo=True, vendedor__isnull=True),
                name="finanzas_un_esquema_general_activo",
            ),
        ]  # fmt: skip

    def __str__(self):
        return self.nombre


class TramoComision(models.Model):
    """Un renglón del tabulador de un esquema: desde qué % de utilidad de la venta (utilidad ÷ venta) se paga ese % de
    comisión. Vale el tramo más alto que la venta alcanza; por debajo del primero no hay comisión."""

    esquema = models.ForeignKey(EsquemaComision, on_delete=models.CASCADE, related_name="tramos")
    utilidad_desde = models.DecimalField("utilidad desde (%)", **PORCENTAJE)
    porcentaje = models.DecimalField("comisión (%)", **PORCENTAJE)

    class Meta:
        ordering = ["esquema", "utilidad_desde"]
        verbose_name = "tramo de comisión"
        verbose_name_plural = "tramos de comisión"
        constraints = [
            models.UniqueConstraint(fields=["esquema", "utilidad_desde"], name="finanzas_tramo_unico"),
        ]

    def __str__(self):
        return f"desde {self.utilidad_desde.normalize():f} % de utilidad: {self.porcentaje.normalize():f} %"


class EstadoComision(models.TextChoices):
    CALCULADA = "calculada", "Calculada"
    CONFIRMADA = "confirmada", "Confirmada"
    PAGADA = "pagada", "Pagada"


class Comision(models.Model):
    """La comisión de una venta en un periodo (día 1 del mes). `monto_base` y `monto_comision` van en pesos."""

    periodo = models.DateField(db_index=True)
    vendedor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    costo_venta = models.ForeignKey(CostoVenta, on_delete=models.PROTECT, related_name="comisiones")
    esquema = models.ForeignKey(EsquemaComision, on_delete=models.PROTECT, related_name="comisiones")
    base_calculo = models.CharField("base", max_length=10, choices=[("venta", "Venta"), ("utilidad", "Utilidad"),
                                                                    ("mixta", "Venta y utilidad")])  # fmt: skip
    monto_base = models.DecimalField("monto base (MXN)", **DINERO)
    porcentaje_aplicado = models.DecimalField("porcentaje aplicado", max_digits=5, decimal_places=2)
    monto_comision = models.DecimalField("comisión (MXN)", **DINERO)
    estado = models.CharField(max_length=10, choices=EstadoComision.choices, default=EstadoComision.CALCULADA)
    pagada_en = models.DateTimeField(null=True, blank=True, editable=False)
    cancelada_en = models.DateTimeField(null=True, blank=True, editable=False)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-periodo", "-pk"]
        verbose_name = "comisión"
        verbose_name_plural = "comisiones"
        constraints = [
            models.UniqueConstraint(
                fields=["costo_venta"], condition=Q(cancelada_en__isnull=True), name="finanzas_una_comision_por_venta"
            ),
            models.CheckConstraint(
                condition=Q(periodo__day=1), name="finanzas_comision_periodo_dia_uno"
            ),
        ]

    def __str__(self):
        return f"Comisión de {self.costo_venta.documento_folio}"


class PeriodoComision(models.Model):
    """Un mes cerrado: sus comisiones calculadas pasaron a confirmadas y ya no se recalculan."""

    periodo = models.DateField(unique=True)
    cerrado_en = models.DateTimeField(default=timezone.now)
    cerrado_por = _usuario()
    comisiones = models.PositiveIntegerField("comisiones confirmadas", default=0)

    class Meta:
        ordering = ["-periodo"]
        verbose_name = "periodo de comisiones cerrado"
        verbose_name_plural = "periodos de comisiones cerrados"
        constraints = [models.CheckConstraint(condition=Q(periodo__day=1), name="finanzas_periodo_dia_uno")]

    def __str__(self):
        return f"{self.periodo:%Y-%m}"
