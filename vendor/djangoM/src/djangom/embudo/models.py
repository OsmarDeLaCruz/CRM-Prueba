"""Modelos de djangom.embudo: Etapa (configurable), MotivoPerdida (catálogo) y Oportunidad.

La probabilidad de una oportunidad es la de su etapa salvo que se escriba otra (`probabilidad` no vacía); en una
etapa ganada es 100 y en una perdida 0 siempre: así el pronóstico no cuenta dos veces lo ya cerrado ni lo perdido.
Una sola función da la probabilidad que vale (`probabilidad_de`) y otra el monto ponderado (`ponderado`); la
plantilla y los indicadores usan esas, nunca su propia cuenta.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone

from djangom.conf import ajuste
from djangom.texto import CampoBusqueda

TONOS = [("neutro", "Gris"), ("activo", "Azul"), ("aviso", "Ámbar"), ("bien", "Verde"), ("error", "Rojo")]
CENTAVO = Decimal("0.01")
ORIGENES_DEFECTO = (
    ("recomendacion", "Recomendación"),
    ("sitio", "Sitio web"),
    ("redes", "Redes sociales"),
    ("llamada", "Llamada o correo"),
    ("evento", "Evento"),
    ("cartera", "Cliente de cartera"),
    ("otro", "Otro"),
)


def origenes() -> list[tuple[str, str]]:
    """De dónde llegó una oportunidad (DJANGOM["EMBUDO_ORIGENES"]). Es `choices` como función: cambiar el catálogo
    en settings no pide una migración (como los tipos de djangom.actividades)."""
    return [(str(v), str(e)) for v, e in ajuste("EMBUDO_ORIGENES", ORIGENES_DEFECTO)]


def monedas() -> list[tuple[str, str]]:
    return [(m, m) for m in ajuste("EMBUDO_MONEDAS", ["MXN", "USD"])]


class TipoEtapa(models.TextChoices):
    ABIERTA = "abierta", "Abierta"
    GANADA = "ganada", "Ganada"
    PERDIDA = "perdida", "Perdida"


def ponderado(monto, probabilidad) -> Decimal:
    """Monto × probabilidad / 100, a centavos con redondeo comercial (medio hacia arriba). Cada oportunidad se
    redondea antes de sumar: el total del pronóstico es la suma de lo que muestra cada fila."""
    return (Decimal(monto or 0) * Decimal(probabilidad or 0) / 100).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def probabilidad_de(tipo: str, propia: int | None, de_etapa: int | None) -> int:
    """La probabilidad que vale: 100 ganada, 0 perdida; en una abierta, la escrita o, si no hay, la de la etapa."""
    if tipo == TipoEtapa.GANADA:
        return 100
    if tipo == TipoEtapa.PERDIDA:
        return 0
    return int(propia if propia is not None else (de_etapa or 0))


class Etapa(models.Model):
    """Una columna del embudo (gardenia `Etapa`). El orden decide la de entrada y el sentido de la conversión.

    `tipo` reemplaza el «cuenta como venta» de gardenia: abierta (en curso), ganada o perdida. Puede haber varias
    abiertas y, si el giro lo pide, más de una ganada o perdida («Ganada con anticipo»). Una etapa con historia no se
    borra: se desactiva (sale del tablero y de los formularios; sus oportunidades conservan su etapa).
    """

    nombre = models.CharField(max_length=60)
    orden = models.PositiveSmallIntegerField(default=0)
    probabilidad = models.PositiveSmallIntegerField(
        "probabilidad por defecto (%)",
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="La que toma una oportunidad al llegar a esta etapa, si no se escribe otra.",
    )
    tipo = models.CharField(max_length=10, choices=TipoEtapa.choices, default=TipoEtapa.ABIERTA)
    tono = models.CharField(max_length=10, choices=TONOS, default="neutro", help_text="Color de la columna.")
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "pk"]
        verbose_name = "etapa"
        verbose_name_plural = "etapas"
        constraints = [
            models.UniqueConstraint(
                Lower("nombre"),
                name="dm_embudo_etapa_unica",
                violation_error_message="Ya hay una etapa con ese nombre.",
            ),
            models.CheckConstraint(condition=Q(probabilidad__lte=100), name="dm_embudo_etapa_probabilidad"),
        ]

    def __str__(self) -> str:
        return self.nombre

    def clean(self):
        self.nombre = " ".join((self.nombre or "").split())
        if self.tipo == TipoEtapa.GANADA:
            self.probabilidad = 100
        elif self.tipo == TipoEtapa.PERDIDA:
            self.probabilidad = 0

    @property
    def abierta(self) -> bool:
        return self.tipo == TipoEtapa.ABIERTA

    @property
    def ganada(self) -> bool:
        return self.tipo == TipoEtapa.GANADA

    @property
    def perdida(self) -> bool:
        return self.tipo == TipoEtapa.PERDIDA


class MotivoPerdida(models.Model):
    """Por qué se perdió una oportunidad («Precio», «Eligió otra opción»). Catálogo: lo que se escribe aparte va en
    la nota de la pérdida. Uno con historia no se borra: se desactiva."""

    nombre = models.CharField(max_length=80)
    orden = models.PositiveSmallIntegerField(default=0)
    activo = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "nombre"]
        verbose_name = "motivo de pérdida"
        verbose_name_plural = "motivos de pérdida"
        constraints = [
            models.UniqueConstraint(
                Lower("nombre"), name="dm_embudo_motivo_unico", violation_error_message="Ese motivo ya existe."
            )
        ]

    def __str__(self) -> str:
        return self.nombre

    def clean(self):
        self.nombre = " ".join((self.nombre or "").split())


class Oportunidad(models.Model):
    """Una venta posible con un contacto: cuánto, con qué probabilidad, para cuándo y en qué etapa va.

    `etapa_desde` es cuándo llegó a su etapa actual (los «días en la etapa» de la tarjeta sin leer la bitácora);
    el historial completo de etapas está en djangom.auditoria, que es de donde salen los tiempos por etapa.
    `fecha_cierre` es el día real en que se ganó o se perdió (vacía mientras está abierta); `cierre_estimado`, el
    que se espera. `documento` apunta a la cotización (o pedido) de otro módulo sin depender de él.
    `creado` no es auto_now_add: una importación de oportunidades viejas conserva su fecha de alta.
    """

    titulo = models.CharField("título", max_length=200)
    contacto = models.ForeignKey("djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="oportunidades")
    persona = models.ForeignKey(
        "djangom_contactos.PersonaDeContacto",
        verbose_name="persona de contacto",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    etapa = models.ForeignKey(Etapa, on_delete=models.PROTECT, related_name="oportunidades")
    etapa_desde = models.DateTimeField("en la etapa desde", default=timezone.now)
    monto = models.DecimalField("monto estimado", max_digits=14, decimal_places=2, default=Decimal("0"))
    moneda = models.CharField(max_length=3, choices=monedas, default="MXN")
    probabilidad = models.PositiveSmallIntegerField(
        "probabilidad (%)",
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Vacía: la de la etapa.",
    )
    cierre_estimado = models.DateField("cierre estimado", null=True, blank=True)
    origen = models.CharField(max_length=30, choices=origenes, blank=True)
    motivo_perdida = models.ForeignKey(
        MotivoPerdida, verbose_name="motivo de pérdida", null=True, blank=True, on_delete=models.PROTECT,
        related_name="oportunidades",
    )  # fmt: skip
    nota_perdida = models.TextField("nota de la pérdida", blank=True)
    fecha_cierre = models.DateField("cerrada el", null=True, blank=True)
    documento_tipo = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.PROTECT, related_name="+", verbose_name="tipo de documento"
    )
    documento_id = models.CharField("documento", max_length=64, blank=True)
    documento = GenericForeignKey("documento_tipo", "documento_id")
    notas = models.TextField(blank=True)
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(default=timezone.now, editable=False)
    actualizado = models.DateTimeField(auto_now=True)
    busqueda = CampoBusqueda("titulo", "notas")  # texto.buscar, sin recalcular por fila

    class Meta:
        ordering = ["-creado", "-pk"]
        verbose_name = "oportunidad"
        verbose_name_plural = "oportunidades"
        indexes = [
            models.Index(fields=["etapa", "cierre_estimado"], name="dm_opo_etapa_cierre"),
            models.Index(fields=["responsable", "etapa"], name="dm_opo_responsable"),
            models.Index(fields=["fecha_cierre"], name="dm_opo_fecha_cierre"),
            models.Index(fields=["creado"], name="dm_opo_creado"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(probabilidad__isnull=True) | Q(probabilidad__lte=100), name="dm_opo_probabilidad"
            ),
            models.CheckConstraint(condition=Q(monto__gte=0), name="dm_opo_monto_positivo"),
            models.CheckConstraint(
                condition=Q(documento_tipo__isnull=True, documento_id="")
                | Q(documento_tipo__isnull=False) & ~Q(documento_id=""),
                name="dm_opo_documento_completo",
            ),
        ]

    def __str__(self) -> str:
        return self.titulo

    def get_absolute_url(self) -> str:
        return reverse("djangom_embudo:detalle", args=[self.pk])

    def clean(self):
        self.titulo = " ".join((self.titulo or "").split())
        self.moneda = (self.moneda or "MXN").strip().upper()
        errores = {}
        if self.persona_id and self.contacto_id and self.persona.contacto_id != self.contacto_id:
            errores["persona"] = ["Esa persona es de otro contacto."]
        if self.etapa_id and self.etapa.perdida and not self.motivo_perdida_id:
            errores["motivo_perdida"] = ["Elige el motivo de la pérdida."]
        if errores:
            raise ValidationError(errores)

    @property
    def abierta(self) -> bool:
        return self.etapa.abierta

    @property
    def probabilidad_efectiva(self) -> int:
        return probabilidad_de(self.etapa.tipo, self.probabilidad, self.etapa.probabilidad)

    @property
    def probabilidad_propia(self) -> bool:
        """Si la probabilidad se escribió a mano (en una etapa abierta) en vez de tomar la de la etapa."""
        return self.etapa.abierta and self.probabilidad is not None

    @property
    def monto_ponderado(self) -> Decimal:
        return ponderado(self.monto, self.probabilidad_efectiva)

    def dias_en_etapa(self, ahora=None) -> int:
        return max(0, ((ahora or timezone.now()) - self.etapa_desde).days)

    def atrasada(self, hoy=None) -> bool:
        """Abierta con el cierre estimado ya pasado."""
        return bool(self.abierta and self.cierre_estimado and self.cierre_estimado < (hoy or timezone.localdate()))
