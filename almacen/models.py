"""Almacén: lo que djangom.inventario y djangom.catalogo no cubren.

Existencias, movimientos, costo promedio y conteos físicos son de djangom.inventario. Aquí: la ficha COEBSA del
producto (marca, ubicaciones, último costo en su moneda), marcas, ubicaciones, equivalencias y los apartados, que son
reservas de djangoM con cliente, origen, etapa de preparación y fecha límite.

Mínimo de existencia: `Producto.extra["inventario_minimo"]` (lo lee djangom.inventario); solo se guarda si es > 0.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

CUATRO = {"max_digits": 14, "decimal_places": 4}
MONEDAS = [("MXN", "MXN"), ("USD", "USD"), ("EUR", "EUR")]


class Marca(models.Model):
    nombre = models.CharField(max_length=80, unique=True)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


# La ubicación que lleva todo producto por defecto; el nivel (o lo que lo ubique en el anaquel) se escribe libre.
CLAVE_ANAQUEL = "ANAQUEL"


class Ubicacion(models.Model):
    """Un lugar dentro de un almacén (anaquel, pasillo)."""

    almacen = models.ForeignKey("djangom_inventario.Almacen", on_delete=models.PROTECT, related_name="ubicaciones")
    clave = models.CharField(max_length=30)
    descripcion = models.CharField("descripción", max_length=120, blank=True)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ["almacen", "clave"]
        verbose_name = "ubicación"
        verbose_name_plural = "ubicaciones"
        constraints = [models.UniqueConstraint(fields=["almacen", "clave"], name="almacen_ubicacion_unica")]

    def __str__(self):
        return "Anaquel" if self.clave == CLAVE_ANAQUEL else f"{self.almacen.clave}-{self.clave}"


class FichaProducto(models.Model):
    """Lo de COEBSA sobre un producto del catálogo. `Producto.costo` es el costo de referencia en pesos; aquí el
    último costo en la moneda en que se compró, que es con el que se cotiza en dólares."""

    producto = models.OneToOneField(
        "djangom_catalogo.Producto", on_delete=models.CASCADE, related_name="ficha", primary_key=True
    )
    marca = models.ForeignKey(Marca, null=True, blank=True, on_delete=models.PROTECT, related_name="productos")
    linea = models.CharField("línea", max_length=80, blank=True)
    familia = models.CharField(max_length=80, blank=True)
    descripcion_corta = models.CharField("descripción corta", max_length=120, blank=True)
    nota_ubicacion = models.CharField(
        "nota de ubicación", max_length=200, blank=True,
        help_text="Para piezas grandes repartidas, p. ej. «cuerpo en patio, motor en A3».",
    )  # fmt: skip
    es_equipo = models.BooleanField("es equipo", default=False)
    margen_sugerido = models.DecimalField(
        "margen sugerido (%)", max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)]
    )
    costo_ultimo = models.DecimalField("último costo", null=True, blank=True, **CUATRO)
    moneda_costo = models.CharField("moneda del último costo", max_length=3, choices=MONEDAS, default="MXN")
    costo_ultimo_fecha = models.DateField("fecha del último costo", null=True, blank=True)
    imagen = models.ImageField(upload_to="productos/", blank=True)
    # Especificaciones técnicas del producto (fluido, flujo, NPSH…, comercial.ficha_tecnica): se capturan aquí, una sola
    # vez, y llegan solas a la ficha técnica del PDF de cada cotización que lo lleva.
    datos_tecnicos = models.JSONField("especificaciones técnicas", default=dict, blank=True)

    class Meta:
        verbose_name = "ficha de producto"
        verbose_name_plural = "fichas de producto"

    def __str__(self):
        return f"Ficha de {self.producto}"

    @property
    def foto(self):
        """La imagen que representa al producto: su foto. Vacío si no tiene."""
        return self.imagen or None

    def ubicaciones_texto(self, almacen=None) -> str:
        """Dónde está, para leerse al surtir: «CEN-A1 nivel 2 · CEN-A3» y la nota. Con `almacen`, solo las de ese
        almacén (el de la empresa activa). Lee `ubicaciones` con prefetch si viene."""
        partes = [str(u) for u in self.ubicaciones.all() if almacen is None or u.ubicacion.almacen_id == almacen.pk]
        if self.nota_ubicacion:
            partes.append(self.nota_ubicacion)
        return " · ".join(partes)


class UbicacionProducto(models.Model):
    """Un lugar donde está el producto: anaquel (ubicación de un almacén) y nivel. Un producto puede estar en varios;
    el primero (`orden`) es el principal."""

    ficha = models.ForeignKey(FichaProducto, on_delete=models.CASCADE, related_name="ubicaciones")
    ubicacion = models.ForeignKey(Ubicacion, on_delete=models.PROTECT, related_name="productos",
                                  verbose_name="ubicación")  # fmt: skip
    nivel = models.CharField(max_length=20, blank=True)
    orden = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["orden", "pk"]
        verbose_name = "ubicación del producto"
        verbose_name_plural = "ubicaciones del producto"
        constraints = [
            models.UniqueConstraint(fields=["ficha", "ubicacion", "nivel"], name="almacen_ubicacion_producto_unica")
        ]

    def __str__(self):
        return f"{self.ubicacion} nivel {self.nivel}" if self.nivel else str(self.ubicacion)


class Equivalencia(models.Model):
    """Clave alterna de un producto (la del fabricante, la de un distribuidor)."""

    producto = models.ForeignKey("djangom_catalogo.Producto", on_delete=models.CASCADE, related_name="equivalencias")
    clave_alterna = models.CharField("clave alterna", max_length=60)
    fuente = models.CharField(max_length=80, blank=True)
    notas = models.TextField(blank=True)

    class Meta:
        ordering = ["producto", "clave_alterna"]
        constraints = [
            models.UniqueConstraint(fields=["producto", "clave_alterna"], name="almacen_equivalencia_unica")
        ]

    def __str__(self):
        return f"{self.clave_alterna} = {self.producto.codigo}"


class EstadoApartado(models.TextChoices):
    ACTIVO = "activo", "Activo"
    CONSUMIDO = "consumido", "Consumido"
    LIBERADO = "liberado", "Liberado"
    VENCIDO = "vencido", "Vencido"


class Etapa(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    EN_PREPARACION = "en_preparacion", "En preparación"
    LISTO_ENVIO = "listo_envio", "Listo para envío"


ETAPA_SIGUIENTE = {Etapa.PENDIENTE: Etapa.EN_PREPARACION, Etapa.EN_PREPARACION: Etapa.LISTO_ENVIO}


class Origen(models.TextChoices):
    REMISION = "remision", "Remisión"
    ORDEN_TRABAJO = "orden_trabajo", "Orden de trabajo"
    COTIZACION = "cotizacion_aceptada", "Cotización aceptada"


class Apartado(models.Model):
    """Material comprometido para un cliente. Su `djangom_inventario.Reserva` (referencia = este apartado) es lo que
    baja lo disponible; aquí va quién, para qué y en qué etapa. `cantidad` es lo apartado; `consumido` lo que ya salió
    del almacén. No se borra: se consume, se libera (con motivo) o vence."""

    producto = models.ForeignKey("djangom_catalogo.Producto", on_delete=models.PROTECT, related_name="apartados")
    almacen = models.ForeignKey("djangom_inventario.Almacen", on_delete=models.PROTECT, related_name="apartados")
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    consumido = models.DecimalField(default=Decimal("0"), editable=False, **CUATRO)
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="apartados", verbose_name="razón social"
    )
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="apartados"
    )
    estado = models.CharField(max_length=10, choices=EstadoApartado.choices, default=EstadoApartado.ACTIVO, db_index=True)
    etapa = models.CharField(
        "etapa de preparación", max_length=16, choices=Etapa.choices, default=Etapa.PENDIENTE
    )
    origen = models.CharField(max_length=20, choices=Origen.choices)
    cotizacion = models.ForeignKey(
        "comercial.Cotizacion", null=True, blank=True, on_delete=models.PROTECT, related_name="apartados"
    )
    orden_trabajo = models.ForeignKey(
        "operacion.OrdenTrabajo", null=True, blank=True, on_delete=models.PROTECT, related_name="apartados"
    )
    material_ot = models.ForeignKey(
        "operacion.MaterialOT", null=True, blank=True, on_delete=models.PROTECT, related_name="apartados"
    )
    remision = models.ForeignKey(
        "operacion.Remision", null=True, blank=True, on_delete=models.PROTECT, related_name="apartados"
    )
    partida_remision = models.ForeignKey(
        "operacion.PartidaRemision", null=True, blank=True, on_delete=models.PROTECT, related_name="apartados"
    )
    fecha_limite = models.DateField("fecha límite", null=True, blank=True)
    entregado_en = models.DateTimeField(null=True, blank=True, editable=False)
    liberado_en = models.DateTimeField(null=True, blank=True, editable=False)
    motivo_liberacion = models.TextField("motivo de liberación", blank=True, editable=False)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    creado = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["-creado", "-pk"]
        indexes = [models.Index(fields=["estado", "creado"], name="almacen_apartado_estado")]
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="almacen_apartado_cantidad"),
            models.CheckConstraint(
                condition=Q(consumido__gte=0) & Q(consumido__lte=models.F("cantidad")),
                name="almacen_apartado_consumido",
            ),
            models.CheckConstraint(
                condition=(
                    Q(origen="remision", remision__isnull=False)
                    | Q(origen="orden_trabajo", orden_trabajo__isnull=False)
                    | Q(origen="cotizacion_aceptada", cotizacion__isnull=False)
                ),
                name="almacen_apartado_origen_completo",
            ),
        ]

    def __str__(self):
        return f"{self.cantidad.normalize():f} de {self.producto.codigo} · {self.origen_folio}"

    @property
    def origen_folio(self) -> str:
        documento = {
            Origen.REMISION: self.remision,
            Origen.ORDEN_TRABAJO: self.orden_trabajo,
            Origen.COTIZACION: self.cotizacion,
        }.get(self.origen)
        return str(documento) if documento is not None else ""

    @property
    def pendiente(self) -> Decimal:
        return self.cantidad - self.consumido

    @property
    def activo(self) -> bool:
        return self.estado == EstadoApartado.ACTIVO


# Material no inventariado (pendientes del 20 nov, bloque 4)


class TipoMovimientoNoInv(models.TextChoices):
    ENTRADA = "entrada", "Entrada"
    SALIDA = "salida", "Salida"
    CONVERSION = "conversion", "Pasó a inventariado"


class EstadoSalidaNoInv(models.TextChoices):
    RESERVADO = "reservado", "Reservado"
    PENDIENTE = "pendiente", "Pendiente de entrega"
    ENTREGADO = "entregado", "Entregado"
    CANCELADO = "cancelado", "Cancelado"


SALIDA_VIVA = (EstadoSalidaNoInv.RESERVADO, EstadoSalidaNoInv.PENDIENTE)
SIGUIENTE_SALIDA = {EstadoSalidaNoInv.RESERVADO: EstadoSalidaNoInv.PENDIENTE,
                    EstadoSalidaNoInv.PENDIENTE: EstadoSalidaNoInv.ENTREGADO}  # fmt: skip


class MovimientoNoInventariado(models.Model):
    """El «almacén» del material que no lleva inventario de djangoM (piezas especiales, `Producto.inventariable` falso):
    control simple de cantidad por empresa, sin costo. Una entrada suma; una salida aparta lo que se lleva (reservado),
    pasa a pendiente de entrega y, entregada, resta; cancelada no cuenta. «Pasó a inventariado» cierra lo que quedaba
    cuando el producto se convierte (almacen.servicios_no_inventariado.convertir)."""

    producto = models.ForeignKey("djangom_catalogo.Producto", on_delete=models.PROTECT, related_name="movimientos_no_inv")
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="+", verbose_name="razón social"
    )
    tipo = models.CharField(max_length=10, choices=TipoMovimientoNoInv.choices)
    estado = models.CharField(max_length=10, choices=EstadoSalidaNoInv.choices, blank=True, db_index=True,
                              help_text="Solo las salidas.")  # fmt: skip
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    motivo = models.CharField(max_length=300, blank=True)
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    orden_trabajo = models.ForeignKey(
        "operacion.OrdenTrabajo", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="orden de trabajo",
    )  # fmt: skip
    remision = models.ForeignKey(
        "operacion.Remision", null=True, blank=True, on_delete=models.PROTECT, related_name="+", verbose_name="remisión"
    )
    foto = models.ImageField("foto de evidencia", upload_to="no-inventariado/", blank=True)
    entregado_en = models.DateTimeField(null=True, blank=True, editable=False)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "movimiento de material no inventariado"
        verbose_name_plural = "movimientos de material no inventariado"
        indexes = [models.Index(fields=["producto", "razon_social"], name="almacen_noinv_producto")]
        constraints = [models.CheckConstraint(condition=Q(cantidad__gt=0), name="almacen_noinv_cantidad")]

    def __str__(self):
        return f"{self.get_tipo_display()} {self.cantidad.normalize():f} de {self.producto}"

    @property
    def viva(self) -> bool:
        return self.tipo == TipoMovimientoNoInv.SALIDA and self.estado in SALIDA_VIVA
