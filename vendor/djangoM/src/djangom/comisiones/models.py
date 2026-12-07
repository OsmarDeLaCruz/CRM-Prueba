"""Reglas de comisión, las filas calculadas y los periodos.

`Comision` no se reescribe ni se borra, como `djangom.pagos.Pago`: monto, base y regla quedan como se calcularon, y una
corrección es otra fila. Solo cambia lo que dice si ya se pagó. Sin columna de estado: «confirmada» es que su mes esté
cerrado y «revertida» es que otra fila la revierta, así que revertir no toca una fila de un mes cerrado.
"""

from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from djangom.auditoria import Auditado
from djangom.organizacion.mixin import PorOrganizacion

CERO = Decimal("0")
CENTAVO = Decimal("0.01")
DINERO = {"max_digits": 14, "decimal_places": 2}
PORCENTAJE = {"max_digits": 7, "decimal_places": 4, "validators": [MinValueValidator(0), MaxValueValidator(100)]}
NO_SE_EDITA = "Una comisión no se edita: una corrección es otra fila (servicios.calcular, servicios.ajustar)."
NO_SE_BORRA = "Una comisión no se borra: una corrección es otra fila (servicios.calcular, servicios.ajustar)."
# Lo único que cambia de una fila; `organizacion` lo toca solo asignar_huerfanos, con un QuerySet pelón.
MUTABLES = {"pagada_el", "pagada_por", "referencia_pago", "pago"}


class Modo(models.TextChoices):
    PORCENTAJE = "porcentaje", "Porcentaje de la base"
    MONTO = "monto", "Monto fijo por base"


class TipoComision(models.TextChoices):
    CALCULADA = "calculada", "Calculada"
    AJUSTE = "ajuste", "Ajuste"
    REVERSA = "reversa", "Reversa"


class EstadoPeriodo(models.TextChoices):
    ABIERTO = "abierto", "Abierto"
    CERRADO = "cerrado", "Cerrado"


class ReglaComision(Auditado, PorOrganizacion, models.Model):
    """Cuánto paga qué. Vacío en comisionista, fuente o categoría: aplica a todos. Sin organización: a todas."""

    campos_auditados = ("nombre", "comisionista", "fuente", "categoria", "modo", "porcentaje", "monto", "vigente_desde",
                        "vigente_hasta", "nota")  # fmt: skip

    nombre = models.CharField(max_length=120)
    comisionista = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Vacío: regla general.",
    )  # fmt: skip
    fuente = models.CharField(max_length=60, blank=True, help_text="Vacío: todas las fuentes.")
    categoria = models.CharField("categoría", max_length=60, blank=True, help_text="Vacío: todas las categorías.")
    modo = models.CharField(max_length=10, choices=Modo.choices, default=Modo.PORCENTAJE)
    porcentaje = models.DecimalField(null=True, blank=True, help_text="Por ciento: 12.5 es 12.5 %.", **PORCENTAJE)
    monto = models.DecimalField(null=True, blank=True, validators=[MinValueValidator(0)], **DINERO)
    vigente_desde = models.DateField("vigente desde")
    vigente_hasta = models.DateField("vigente hasta", null=True, blank=True, help_text="Vacío: sigue vigente.")
    nota = models.CharField(max_length=200, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nombre", "-vigente_desde", "pk"]
        verbose_name = "regla de comisión"
        verbose_name_plural = "reglas de comisión"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(modo=Modo.PORCENTAJE, porcentaje__isnull=False, monto__isnull=True)
                    | Q(modo=Modo.MONTO, monto__isnull=False, porcentaje__isnull=True)
                ),
                name="dm_regla_comision_modo",
            ),  # fmt: skip
        ]

    def __str__(self) -> str:
        return self.nombre

    def vigente_en(self, fecha: date) -> bool:
        return self.vigente_desde <= fecha and (self.vigente_hasta is None or fecha <= self.vigente_hasta)

    def clean(self):
        errores = {}
        if self.vigente_hasta and self.vigente_desde and self.vigente_hasta < self.vigente_desde:
            errores["vigente_hasta"] = "La vigencia termina antes de empezar."
        if self.modo == Modo.PORCENTAJE and self.porcentaje is None:
            errores["porcentaje"] = "Escribe el porcentaje."
        if self.modo == Modo.MONTO and self.monto is None:
            errores["monto"] = "Escribe el monto."
        if errores:
            raise ValidationError(errores)
        # El modo elegido manda: lo que venga del otro no se guarda, así cambiar de modo no choca con la restricción.
        if self.modo == Modo.PORCENTAJE:
            self.monto = None
        else:
            self.porcentaje = None
        self._sin_solape()

    def _sin_solape(self) -> None:
        """Dos reglas del mismo alcance no pueden regir el mismo día: no habría cómo elegir."""
        if self.vigente_desde is None:
            return
        otras = ReglaComision.objects.filter(
            organizacion_id=self.organizacion_id, comisionista_id=self.comisionista_id, fuente=self.fuente,
            categoria=self.categoria,
        ).exclude(pk=self.pk)  # fmt: skip
        if self.vigente_hasta:
            otras = otras.filter(vigente_desde__lte=self.vigente_hasta)
        choque = otras.filter(Q(vigente_hasta__isnull=True) | Q(vigente_hasta__gte=self.vigente_desde)).first()
        if choque is not None:
            hasta = f"{choque.vigente_hasta:%d/%m/%Y}" if choque.vigente_hasta else "sin fin"
            raise ValidationError({
                "vigente_desde": f"Se encima con «{choque}» ({choque.vigente_desde:%d/%m/%Y} a {hasta}). Cierra primero "
                "la vigencia de esa."
            })  # fmt: skip


class ComisionQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if not set(kwargs) <= MUTABLES:
            raise TypeError(NO_SE_EDITA)
        return super().update(**kwargs)

    def delete(self):
        raise TypeError(NO_SE_BORRA)


class Comision(PorOrganizacion, models.Model):
    """Una fila de comisión. `periodo` es el día 1 del mes en que cuenta. La suma de `monto` de cualquier conjunto es su
    neto, con las reversas y los ajustes ya dentro."""

    tipo = models.CharField(max_length=10, choices=TipoComision.choices, default=TipoComision.CALCULADA)
    periodo = models.DateField(db_index=True)
    fecha = models.DateField(help_text="La de la base, la del reverso o la de captura del ajuste.")
    comisionista = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    fuente = models.CharField(max_length=60, blank=True)
    clave = models.CharField(max_length=120, blank=True, help_text="La de la base dentro de su fuente.")
    categoria = models.CharField("categoría", max_length=60, blank=True)
    referencia = models.CharField(max_length=200, blank=True)
    base = models.DecimalField(default=CERO, **DINERO)
    porcentaje = models.DecimalField(null=True, blank=True, max_digits=7, decimal_places=4)
    regla = models.ForeignKey(
        ReglaComision, null=True, blank=True, on_delete=models.PROTECT, related_name="comisiones"
    )
    monto = models.DecimalField(**DINERO)
    motivo = models.TextField(blank=True)
    revierte = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reverso", editable=False
    )
    pagada_el = models.DateField("pagada el", null=True, blank=True)
    pagada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    referencia_pago = models.CharField("referencia del pago", max_length=120, blank=True)
    # Varias filas de una persona salen en un pago, por su neto. Pagada sin `pago`: se compensó en cero (no salió dinero) o
    # es un histórico de cuando solo se guardaba la referencia.
    pago = models.ForeignKey(
        "djangom_pagos.Pago", null=True, blank=True, on_delete=models.PROTECT, related_name="comisiones", editable=False
    )
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    creado = models.DateTimeField(default=timezone.now, editable=False)

    objects = ComisionQuerySet.as_manager()

    class Meta:
        ordering = ["-periodo", "-pk"]
        verbose_name = "comisión"
        verbose_name_plural = "comisiones"
        indexes = [
            models.Index(fields=["fuente", "clave"], name="dm_comision_fuente_clave"),
            models.Index(fields=["comisionista", "periodo"], name="dm_comision_persona_periodo"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(periodo__day=1), name="dm_comision_periodo_dia_uno"),
            models.CheckConstraint(
                condition=Q(tipo=TipoComision.REVERSA, revierte__isnull=False)
                | (~Q(tipo=TipoComision.REVERSA) & Q(revierte__isnull=True)),
                name="dm_comision_reversa_apunta",
            ),
            models.CheckConstraint(condition=Q(tipo=TipoComision.CALCULADA) | ~Q(motivo=""), name="dm_comision_motivo"),
        ]

    def __str__(self) -> str:
        return f"Comisión {self.referencia or self.pk}"

    def save(self, *args, **kwargs):
        campos = kwargs.get("update_fields")
        if not self._state.adding and not (campos and set(campos) <= MUTABLES):
            raise TypeError(NO_SE_EDITA)
        super().save(*args, **kwargs)

    def get_absolute_url(self) -> str:
        return reverse("djangom_comisiones:detalle", args=[self.pk])

    def delete(self, *args, **kwargs):
        raise TypeError(NO_SE_BORRA)

    @property
    def revertida(self) -> bool:
        try:
            return self.reverso is not None
        except Comision.reverso.RelatedObjectDoesNotExist:
            return False

    @property
    def pagada(self) -> bool:
        return self.pagada_el is not None


class PeriodoComision(models.Model):
    """Un mes de una organización. Sin fila, o con estado abierto: abierto. Nace al primer cálculo o cierre.

    Sin PorOrganizacion: asignar_huerfanos reescribe a los que lo usan, y la fila sin organización chocaría con la de la
    organización del mismo mes. Un mes cerrado antes de la primera organización sigue cerrado para todas
    (`consultas.cierre_de`)."""

    mes = models.DateField()
    organizacion = models.ForeignKey(
        "djangom_organizacion.Organizacion", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False, verbose_name="organización",
    )  # fmt: skip
    estado = models.CharField(max_length=10, choices=EstadoPeriodo.choices, default=EstadoPeriodo.ABIERTO)
    cerrado_el = models.DateTimeField(null=True, blank=True, editable=False)
    cerrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    comisiones = models.PositiveIntegerField("filas al cerrar", default=0)
    total = models.DecimalField("neto al cerrar", default=CERO, **DINERO)

    class Meta:
        ordering = ["-mes", "pk"]
        verbose_name = "periodo de comisiones"
        verbose_name_plural = "periodos de comisiones"
        constraints = [
            models.CheckConstraint(condition=Q(mes__day=1), name="dm_periodo_comision_dia_uno"),
            models.UniqueConstraint(
                fields=["mes", "organizacion"], condition=Q(organizacion__isnull=False), name="dm_periodo_comision_mes_org"
            ),
            models.UniqueConstraint(
                fields=["mes"], condition=Q(organizacion__isnull=True), name="dm_periodo_comision_mes_sin_org"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.mes:%Y-%m}"

    @property
    def cerrado(self) -> bool:
        return self.estado == EstadoPeriodo.CERRADO
