"""Modelos de djangom.produccion: lista de materiales versionada y órdenes con sus materiales, consumos y avances.

Nada con historia se borra. Un consumo o un avance apunta a su movimiento del libro de inventario; al revertirse guarda
también el movimiento contrario en `reverso` y deja de contar. Los totales salen de esas filas, en Python: una suma en
SQLite pasa por flotante y aquí se comparan importes exactos. Todo cambio pasa por servicios.py, que deja la bitácora.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone

from djangom.catalogo.models import Producto
from djangom.inventario.models import CANTIDAD, Almacen, Movimiento
from djangom.organizacion.mixin import PorOrganizacion
from djangom.texto import CampoBusqueda

CERO = Decimal("0")
# Más ancho que un importe a centavos: es la bolsa de costo que los avances se reparten sin que sobre ni falte.
IMPORTE = {"max_digits": 18, "decimal_places": 4}
MERMA = {"max_digits": 5, "decimal_places": 2}
MERMA_MAXIMA = Decimal("100")
TONOS = [("neutro", "Neutro"), ("activo", "Activo"), ("aviso", "Aviso"), ("bien", "Bien"), ("error", "Error")]


def _usuario(**extra):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", **extra
    )


class EstadoLista(models.TextChoices):
    BORRADOR = "borrador", "Borrador"
    VIGENTE = "vigente", "Vigente"
    RETIRADA = "retirada", "Retirada"


class ListaMateriales(models.Model):
    """Qué lleva una unidad de un producto, en una versión. Una sola vigente por producto."""

    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="listas_materiales")
    version = models.PositiveIntegerField("versión", editable=False)
    estado = models.CharField(max_length=10, choices=EstadoLista.choices, default=EstadoLista.BORRADOR, editable=False)
    notas = models.TextField(blank=True)
    extra = models.JSONField(default=dict, blank=True)
    publicada_en = models.DateTimeField(null=True, blank=True, editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    creado_por = _usuario(editable=False)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["producto__codigo", "-version"]
        verbose_name = "lista de materiales"
        verbose_name_plural = "listas de materiales"
        constraints = [
            models.UniqueConstraint(fields=["producto", "version"], name="dm_produccion_lista_version"),
            models.UniqueConstraint(
                fields=["producto"], condition=Q(estado="vigente"), name="dm_produccion_una_vigente",
                violation_error_message="Ese producto ya tiene una lista vigente.",
            ),
        ]  # fmt: skip

    def __str__(self) -> str:
        return f"{self.producto.codigo} v{self.version}"

    def get_absolute_url(self) -> str:
        return reverse("djangom_produccion:lista_materiales", args=[self.pk])

    @property
    def usada(self) -> bool:
        return self.ordenes.exists()


class ComponenteLista(models.Model):
    """Un material de la lista: `cantidad` por unidad del producto y `merma` esperada, en %, sobre esa cantidad."""

    lista = models.ForeignKey(ListaMateriales, on_delete=models.CASCADE, related_name="componentes")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="+", verbose_name="material")
    cantidad = models.DecimalField(**CANTIDAD)
    merma = models.DecimalField(
        "merma (%)", default=CERO, validators=[MinValueValidator(CERO), MaxValueValidator(MERMA_MAXIMA)], **MERMA
    )

    class Meta:
        ordering = ["pk"]
        verbose_name = "componente"
        verbose_name_plural = "componentes"
        constraints = [
            models.UniqueConstraint(fields=["lista", "producto"], name="dm_produccion_componente_unico"),
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_produccion_componente_cantidad"),
            models.CheckConstraint(condition=Q(merma__gte=0, merma__lte=100), name="dm_produccion_componente_merma"),
        ]

    def __str__(self) -> str:
        return f"{self.lista} · {self.producto.codigo}"


class Etapa(models.Model):
    """Una columna del tablero. No toca el inventario: el avance real lo dicen los consumos y los avances."""

    nombre = models.CharField(max_length=60)
    orden = models.PositiveSmallIntegerField(default=0)
    tono = models.CharField(max_length=10, choices=TONOS, default="neutro")
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["orden", "pk"]
        verbose_name = "etapa"
        verbose_name_plural = "etapas"
        constraints = [
            models.UniqueConstraint(
                Lower("nombre"), name="dm_produccion_etapa_unica",
                violation_error_message="Ya hay una etapa con ese nombre.",
            )
        ]  # fmt: skip

    def __str__(self) -> str:
        return self.nombre


class EstadoOrden(models.TextChoices):
    BORRADOR = "borrador", "Borrador"
    LIBERADA = "liberada", "Liberada"
    EN_PROCESO = "en_proceso", "En proceso"
    TERMINADA = "terminada", "Terminada"
    CANCELADA = "cancelada", "Cancelada"

    @classmethod
    def vivas(cls) -> list[str]:
        """Las que ya están en piso: reciben consumos y avances."""
        return [cls.LIBERADA, cls.EN_PROCESO]

    @classmethod
    def abiertas(cls) -> list[str]:
        return [cls.BORRADOR, cls.LIBERADA, cls.EN_PROCESO]


TONOS_ESTADO = {
    EstadoOrden.BORRADOR: "neutro",
    EstadoOrden.LIBERADA: "activo",
    EstadoOrden.EN_PROCESO: "activo",
    EstadoOrden.TERMINADA: "bien",
    EstadoOrden.CANCELADA: "error",
}


class OrdenProduccion(PorOrganizacion, models.Model):
    """Fabricar `cantidad` de `producto`. Al liberarse fija `lista` y congela sus materiales: lo que cambie después en
    el catálogo o en la lista no toca a esta orden."""

    folio = models.CharField(max_length=30, unique=True, editable=False)
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="ordenes_produccion")
    cantidad = models.DecimalField(**CANTIDAD)
    lista = models.ForeignKey(
        ListaMateriales, null=True, blank=True, on_delete=models.PROTECT, related_name="ordenes", editable=False
    )
    # Un solo sentido: ventas no sabe de producción y su sección se cuelga por registro.
    venta = models.ForeignKey(
        "djangom_ventas.Venta", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="venta de origen",
    )  # fmt: skip
    responsable = _usuario()
    almacen_materiales = models.ForeignKey(
        Almacen, on_delete=models.PROTECT, related_name="+", verbose_name="almacén de materiales"
    )
    almacen_destino = models.ForeignKey(
        Almacen, on_delete=models.PROTECT, related_name="+", verbose_name="almacén de destino"
    )
    etapa = models.ForeignKey(Etapa, null=True, blank=True, on_delete=models.PROTECT, related_name="ordenes")
    estado = models.CharField(
        max_length=12, choices=EstadoOrden.choices, default=EstadoOrden.BORRADOR, db_index=True, editable=False
    )
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    fecha_compromiso = models.DateField("fecha compromiso", null=True, blank=True, db_index=True)
    notas = models.TextField(blank=True)
    extra = models.JSONField(default=dict, blank=True)
    liberada_en = models.DateTimeField(null=True, blank=True, editable=False)
    iniciada_en = models.DateTimeField(null=True, blank=True, editable=False)
    terminada_en = models.DateTimeField(null=True, blank=True, editable=False)
    cancelada_en = models.DateTimeField(null=True, blank=True, editable=False)
    cancelada_por = _usuario(editable=False)
    motivo_cancelacion = models.TextField("motivo de cancelación", blank=True, editable=False)
    busqueda = CampoBusqueda("folio")
    creado = models.DateTimeField(auto_now_add=True)
    creado_por = _usuario(editable=False)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "orden de producción"
        verbose_name_plural = "órdenes de producción"
        constraints = [models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_produccion_orden_cantidad")]

    def __str__(self) -> str:
        return self.folio

    def get_absolute_url(self) -> str:
        return reverse("djangom_produccion:detalle", args=[self.pk])

    @property
    def viva(self) -> bool:
        return self.estado in EstadoOrden.vivas()

    @property
    def tono(self) -> str:
        return TONOS_ESTADO[EstadoOrden(self.estado)]

    @property
    def producido(self) -> Decimal:
        return sum((a.cantidad for a in self.avances.all() if a.reverso_id is None), CERO)


class MaterialOrden(models.Model):
    """Un componente congelado al liberar: lo que pedía la lista y el costo de referencia de ese día."""

    orden = models.ForeignKey(OrdenProduccion, on_delete=models.PROTECT, related_name="materiales")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="+", verbose_name="material")
    por_unidad = models.DecimalField("por unidad", **CANTIDAD)
    merma = models.DecimalField("merma (%)", default=CERO, **MERMA)
    requerido = models.DecimalField(**CANTIDAD)
    costo_estandar = models.DecimalField("costo estándar", **CANTIDAD)

    class Meta:
        ordering = ["pk"]
        verbose_name = "material de la orden"
        verbose_name_plural = "materiales de la orden"
        constraints = [
            models.UniqueConstraint(fields=["orden", "producto"], name="dm_produccion_material_unico"),
            models.CheckConstraint(condition=Q(requerido__gt=0), name="dm_produccion_material_requerido"),
        ]

    def __str__(self) -> str:
        return f"{self.orden.folio} · {self.producto.codigo}"

    def _vivos(self):
        return [c for c in self.consumos.all() if c.reverso_id is None]

    @property
    def consumido(self) -> Decimal:
        """Sin la merma real: es lo que cubre unidades."""
        return sum((c.cantidad for c in self._vivos() if not c.es_merma), CERO)

    @property
    def merma_real(self) -> Decimal:
        return sum((c.cantidad for c in self._vivos() if c.es_merma), CERO)

    @property
    def salido(self) -> Decimal:
        return self.consumido + self.merma_real

    @property
    def pendiente(self) -> Decimal:
        return max(self.requerido - self.salido, CERO)

    @property
    def importe(self) -> Decimal:
        return sum((c.importe for c in self._vivos()), CERO)


class ConsumoMaterial(models.Model):
    """Una salida de inventario para la orden. `es_merma`: se echó a perder; cuesta, pero no cubre unidades."""

    material = models.ForeignKey(MaterialOrden, on_delete=models.PROTECT, related_name="consumos")
    cantidad = models.DecimalField(**CANTIDAD)
    es_merma = models.BooleanField("es merma", default=False)
    costo_unitario = models.DecimalField("costo unitario", **CANTIDAD)
    importe = models.DecimalField(**IMPORTE)
    movimiento = models.OneToOneField(Movimiento, on_delete=models.PROTECT, related_name="+")
    reverso = models.OneToOneField(Movimiento, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    nota = models.CharField(max_length=200, blank=True)
    fecha = models.DateTimeField(default=timezone.now, editable=False)
    usuario = _usuario(editable=False)

    class Meta:
        ordering = ["pk"]
        verbose_name = "consumo de material"
        verbose_name_plural = "consumos de material"
        constraints = [models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_produccion_consumo_cantidad")]

    def __str__(self) -> str:
        return f"{self.material} · {self.cantidad.normalize():f}"


class AvanceProduccion(models.Model):
    """Producto que entra al almacén de destino. `desglose` es lo que absorbió de cada material
    ({pk del material: importe como texto}): al revertir un avance, ese costo vuelve a su bolsa."""

    orden = models.ForeignKey(OrdenProduccion, on_delete=models.PROTECT, related_name="avances")
    cantidad = models.DecimalField(**CANTIDAD)
    costo_unitario = models.DecimalField("costo unitario", **CANTIDAD)
    importe = models.DecimalField(**IMPORTE)
    desglose = models.JSONField(default=dict, blank=True, editable=False)
    movimiento = models.OneToOneField(Movimiento, on_delete=models.PROTECT, related_name="+")
    reverso = models.OneToOneField(Movimiento, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    nota = models.CharField(max_length=200, blank=True)
    fecha = models.DateTimeField(default=timezone.now, editable=False)
    usuario = _usuario(editable=False)

    class Meta:
        ordering = ["pk"]
        verbose_name = "avance de producción"
        verbose_name_plural = "avances de producción"
        constraints = [models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_produccion_avance_cantidad")]

    def __str__(self) -> str:
        return f"{self.orden.folio} · {self.cantidad.normalize():f}"
