"""Modelos de djangom.compras: la orden de compra con sus partidas, sus recepciones y las facturas del proveedor.

Los montos de la orden y de cada partida (`subtotal`, `descuento`, `traslados`, `retenciones`, `total`) son
`editable=False`: los escribe solo `servicios.recalcular`, con djangom.impuestos. La partida guarda una copia de lo
que el CFDI pide del producto (código, unidad, clave SAT, configuración fiscal): cambiar el catálogo no toca lo ya
pedido. Los montos de la factura del proveedor no se calculan: son los de su CFDI (o los que se capturan sin él).
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from djangom.documentos.models import CUATRO, DINERO, Condicion
from djangom.organizacion.mixin import PorOrganizacion
from djangom.sat import ClaveUnidad, FormaPago, MetodoPago, Moneda
from djangom.texto import CampoBusqueda

CERO = Decimal("0")
# Los montos de la factura del proveedor sí se escriben desde fuera (su CFDI o la captura), por eso son editables.
IMPORTE = {"max_digits": 14, "decimal_places": 2, "default": Decimal("0.00")}


class Estado(models.TextChoices):
    BORRADOR = "borrador", "Borrador"
    ENVIADA = "enviada", "Enviada"
    RECIBIDA_PARCIAL = "recibida_parcial", "Recibida en parte"
    RECIBIDA = "recibida", "Recibida"
    CANCELADA = "cancelada", "Cancelada"

    @classmethod
    def abiertas(cls) -> list[str]:
        """Algo falta: enviarla o recibirla."""
        return [cls.BORRADOR, cls.ENVIADA, cls.RECIBIDA_PARCIAL]

    @classmethod
    def por_recibir(cls) -> list[str]:
        return [cls.ENVIADA, cls.RECIBIDA_PARCIAL]

    @classmethod
    def comprometidas(cls) -> list[str]:
        """Las que ya son un compromiso con el proveedor (lo que cuenta como comprado)."""
        return [cls.ENVIADA, cls.RECIBIDA_PARCIAL, cls.RECIBIDA]


TONOS = {
    Estado.BORRADOR: "neutro",
    Estado.ENVIADA: "aviso",
    Estado.RECIBIDA_PARCIAL: "activo",
    Estado.RECIBIDA: "bien",
    Estado.CANCELADA: "error",
}

# A dónde puede ir cada estado por una acción del usuario. Las recepciones mueven entre enviada, parcial y recibida
# (servicios._estado_por_recepciones); revertir una recepción puede devolver una recibida a parcial o a enviada.
TRANSICIONES = {
    Estado.BORRADOR: {Estado.ENVIADA, Estado.CANCELADA},
    Estado.ENVIADA: {Estado.BORRADOR, Estado.RECIBIDA_PARCIAL, Estado.RECIBIDA, Estado.CANCELADA},
    Estado.RECIBIDA_PARCIAL: {Estado.ENVIADA, Estado.RECIBIDA_PARCIAL, Estado.RECIBIDA, Estado.CANCELADA},
    Estado.RECIBIDA: {Estado.ENVIADA, Estado.RECIBIDA_PARCIAL},
    Estado.CANCELADA: set(),
}


class OrdenCompra(PorOrganizacion, models.Model):
    """Lo que se le pide a un proveedor. `almacen_id` es el almacén de destino de djangom.inventario (sin FK: el módulo
    es opcional); vacío, el marcado por defecto."""

    folio = models.CharField(max_length=30, unique=True, editable=False)
    estado = models.CharField(max_length=16, choices=Estado.choices, default=Estado.BORRADOR, db_index=True)
    proveedor = models.ForeignKey(
        "djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="ordenes_compra",
        verbose_name="proveedor",
    )  # fmt: skip
    almacen_id = models.PositiveBigIntegerField("almacén de destino", null=True, blank=True)
    comprador = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # Los datos fiscales del proveedor como estaban al enviarla: el PDF no cambia si alguien corrige su ficha después.
    datos_proveedor = models.JSONField(default=dict, blank=True, editable=False)
    moneda = models.CharField(max_length=3, choices=Moneda.choices, default=Moneda.MXN)
    tipo_cambio = models.DecimalField(
        "tipo de cambio", max_digits=14, decimal_places=6, default=Decimal("1"), validators=[MinValueValidator(0)]
    )
    condicion = models.CharField(
        "condición de pago", max_length=10, choices=Condicion.choices, default=Condicion.CONTADO
    )
    dias_credito = models.PositiveSmallIntegerField("días de crédito", default=0)
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    fecha_esperada = models.DateField("se espera el", null=True, blank=True)
    notas = models.TextField("notas para el proveedor", blank=True)
    notas_internas = models.TextField("notas internas", blank=True)
    enviada_el = models.DateTimeField(null=True, blank=True, editable=False)
    recibida_el = models.DateTimeField(null=True, blank=True, editable=False)
    cancelada_el = models.DateTimeField(null=True, blank=True, editable=False)
    motivo_cancelacion = models.TextField("motivo de cancelación", blank=True, editable=False)
    subtotal = models.DecimalField(**DINERO)
    descuento = models.DecimalField(**DINERO)
    traslados = models.DecimalField("impuestos trasladados", **DINERO)
    retenciones = models.DecimalField("impuestos retenidos", **DINERO)
    total = models.DecimalField(**DINERO)
    # Un reenvío del mismo formulario (doble clic, red lenta) devuelve la orden ya creada.
    token_alta = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)
    busqueda = CampoBusqueda("folio")  # texto.buscar, sin recalcular por fila

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "orden de compra"
        verbose_name_plural = "órdenes de compra"
        indexes = [
            models.Index(fields=["estado", "fecha"], name="dm_oc_estado_fecha"),
            models.Index(fields=["proveedor", "fecha"], name="dm_oc_proveedor_fecha"),
            models.Index(fields=["comprador", "fecha"], name="dm_oc_comprador_fecha"),
        ]
        constraints = [models.CheckConstraint(condition=Q(tipo_cambio__gt=0), name="dm_oc_tipo_cambio_positivo")]

    def __str__(self) -> str:
        return self.folio

    @property
    def titulo(self) -> str:
        return f"Orden de compra {self.folio}"

    @property
    def editable(self) -> bool:
        return self.estado == Estado.BORRADOR

    @property
    def tono(self) -> str:
        return TONOS.get(self.estado, "neutro")

    @property
    def atrasada(self) -> bool:
        """Por recibir y ya pasó la fecha en que se esperaba."""
        return (
            self.estado in Estado.por_recibir() and self.fecha_esperada is not None
            and self.fecha_esperada < timezone.localdate()
        )  # fmt: skip

    def puede_pasar_a(self, estado: str) -> bool:
        return estado in TRANSICIONES.get(self.estado, set())


class PartidaCompra(models.Model):
    """Una línea de la orden: de un producto del catálogo o libre. `codigo`, `unidad`, `unidad_texto`,
    `clave_prod_serv`, `fiscal` e `inventariable` son la copia del producto al capturarla; `costo_unitario` es el
    precio pactado con el proveedor, en la moneda de la orden y sin impuestos."""

    orden = models.ForeignKey(OrdenCompra, on_delete=models.CASCADE, related_name="partidas")
    posicion = models.PositiveIntegerField("orden en la lista", default=0)
    producto = models.ForeignKey(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    codigo = models.CharField("código", max_length=40, blank=True)
    descripcion = models.TextField("descripción")
    unidad = models.CharField("clave de unidad SAT", max_length=3, default=ClaveUnidad.H87)
    unidad_texto = models.CharField("unidad", max_length=30, blank=True)
    clave_prod_serv = models.CharField("clave de producto o servicio SAT", max_length=8, blank=True)
    fiscal = models.JSONField("configuración fiscal", default=dict)
    inventariable = models.BooleanField(default=False)
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    costo_unitario = models.DecimalField("costo unitario", validators=[MinValueValidator(0)], **CUATRO)
    descuento_porcentaje = models.DecimalField(
        "descuento %", max_digits=5, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(0)]
    )
    importe = models.DecimalField(**DINERO)
    descuento = models.DecimalField(**DINERO)
    traslados = models.DecimalField("impuestos trasladados", **DINERO)
    retenciones = models.DecimalField("impuestos retenidos", **DINERO)
    total = models.DecimalField(**DINERO)

    class Meta:
        ordering = ["posicion", "pk"]
        verbose_name = "partida de compra"
        verbose_name_plural = "partidas de compra"
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_partida_compra_cantidad_positiva"),
            models.CheckConstraint(condition=Q(costo_unitario__gte=0), name="dm_partida_compra_costo_no_negativo"),
            models.CheckConstraint(
                condition=Q(descuento_porcentaje__gte=0, descuento_porcentaje__lte=100),
                name="dm_partida_compra_descuento_porcentaje",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.cantidad.normalize():f} × {self.descripcion[:60]}"

    @property
    def libre(self) -> bool:
        return self.producto_id is None


class EstadoRecepcion(models.TextChoices):
    REGISTRADA = "registrada", "Registrada"
    REVERTIDA = "revertida", "Revertida"


class Recepcion(models.Model):
    """Lo que llegó de una orden en una ocasión. No se borra: una recepción equivocada se revierte (queda en la
    historia y saca del almacén lo que había entrado)."""

    orden = models.ForeignKey(OrdenCompra, on_delete=models.PROTECT, related_name="recepciones")
    numero = models.PositiveSmallIntegerField("número")
    fecha = models.DateField(default=timezone.localdate)
    notas = models.TextField(blank=True)
    estado = models.CharField(max_length=10, choices=EstadoRecepcion.choices, default=EstadoRecepcion.REGISTRADA)
    almacen_id = models.PositiveBigIntegerField("almacén", null=True, blank=True)
    revertida_el = models.DateTimeField(null=True, blank=True, editable=False)
    motivo_reversion = models.TextField("motivo de la reversión", blank=True, editable=False)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["orden", "numero"]
        verbose_name = "recepción"
        verbose_name_plural = "recepciones"
        constraints = [models.UniqueConstraint(fields=["orden", "numero"], name="dm_recepcion_numero_unico")]

    def __str__(self) -> str:
        return f"Recepción {self.numero} de {self.orden}"

    @property
    def vigente(self) -> bool:
        return self.estado == EstadoRecepcion.REGISTRADA


class PartidaRecepcion(models.Model):
    """Cuánto llegó de una partida en una recepción. `costo_unitario` es el costo en pesos con que entró al inventario
    (el de la partida con su descuento, por el tipo de cambio de la orden); `movimiento` apunta a esa entrada
    ({"modelo": "app.Modelo", "pk": …}) para revertirla, vacío sin inventario o si la partida no es inventariable."""

    recepcion = models.ForeignKey(Recepcion, on_delete=models.CASCADE, related_name="partidas")
    partida = models.ForeignKey(PartidaCompra, on_delete=models.PROTECT, related_name="recepciones")
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    costo_unitario = models.DecimalField("costo unitario en pesos", default=CERO, editable=False, **CUATRO)
    movimiento = models.JSONField(default=dict, blank=True, editable=False)

    class Meta:
        ordering = ["recepcion", "partida__posicion", "pk"]
        verbose_name = "partida recibida"
        verbose_name_plural = "partidas recibidas"
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_partida_recepcion_cantidad_positiva"),
            models.UniqueConstraint(fields=["recepcion", "partida"], name="dm_partida_recepcion_una_vez"),
        ]

    def __str__(self) -> str:
        return f"{self.cantidad.normalize():f} de {self.partida}"


class EstadoFactura(models.TextChoices):
    POR_PAGAR = "por_pagar", "Por pagar"
    PAGADA_PARCIAL = "pagada_parcial", "Pagada en parte"
    PAGADA = "pagada", "Pagada"
    CANCELADA = "cancelada", "Cancelada"

    @classmethod
    def vigentes(cls) -> list[str]:
        return [cls.POR_PAGAR, cls.PAGADA_PARCIAL, cls.PAGADA]


TONOS_FACTURA = {
    EstadoFactura.POR_PAGAR: "aviso",
    EstadoFactura.PAGADA_PARCIAL: "activo",
    EstadoFactura.PAGADA: "bien",
    EstadoFactura.CANCELADA: "error",
}


class FacturaProveedor(PorOrganizacion, models.Model):
    """El CFDI que nos emitió el proveedor (o la factura capturada a mano, sin CFDI). Lo que se le debe es su `total`;
    lo pagado y el saldo salen solo de djangom.pagos (la factura es su documento genérico). `estado` es un reflejo
    de ese saldo que mantiene `servicios.sincronizar_estado` cada vez que pagos inserta una fila de la factura."""

    proveedor = models.ForeignKey(
        "djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="facturas_proveedor",
        verbose_name="proveedor",
    )  # fmt: skip
    uuid = models.CharField("folio fiscal (UUID)", max_length=36, blank=True)
    serie = models.CharField(max_length=25, blank=True)
    folio = models.CharField(max_length=40, blank=True)
    fecha = models.DateField("fecha de la factura", db_index=True)
    vencimiento = models.DateField("vence el", db_index=True)
    rfc_emisor = models.CharField("RFC del emisor", max_length=13, blank=True)
    nombre_emisor = models.CharField("nombre del emisor", max_length=300, blank=True)
    subtotal = models.DecimalField(**IMPORTE)
    descuento = models.DecimalField(**IMPORTE)
    traslados = models.DecimalField("impuestos trasladados", **IMPORTE)
    retenciones = models.DecimalField("impuestos retenidos", **IMPORTE)
    total = models.DecimalField(**IMPORTE)
    moneda = models.CharField(max_length=3, choices=Moneda.choices, default=Moneda.MXN)
    tipo_cambio = models.DecimalField(
        "tipo de cambio", max_digits=14, decimal_places=6, default=Decimal("1"), validators=[MinValueValidator(0)]
    )
    metodo_pago = models.CharField("método de pago", max_length=3, choices=MetodoPago.choices, blank=True)
    forma_pago = models.CharField("forma de pago", max_length=2, choices=FormaPago.choices, blank=True)
    ordenes = models.ManyToManyField(OrdenCompra, blank=True, related_name="facturas", verbose_name="órdenes de compra")
    estado = models.CharField(
        max_length=16, choices=EstadoFactura.choices, default=EstadoFactura.POR_PAGAR, db_index=True, editable=False
    )
    # Lo que se leyó del XML (conceptos e impuestos) y los avisos al registrarla (diferencias contra lo recibido).
    cfdi = models.JSONField("datos del CFDI", default=dict, blank=True, editable=False)
    avisos = models.JSONField(default=list, blank=True, editable=False)
    notas = models.TextField(blank=True)
    cancelada_el = models.DateTimeField(null=True, blank=True, editable=False)
    motivo_cancelacion = models.TextField("motivo de cancelación", blank=True, editable=False)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)
    busqueda = CampoBusqueda("serie", "folio", "uuid")  # texto.buscar, sin recalcular por fila

    class Meta:
        ordering = ["vencimiento", "pk"]
        verbose_name = "factura de proveedor"
        verbose_name_plural = "facturas de proveedor"
        indexes = [
            models.Index(fields=["proveedor", "fecha"], name="dm_fprov_proveedor_fecha"),
            models.Index(fields=["estado", "vencimiento"], name="dm_fprov_estado_vence"),
        ]
        constraints = [
            # Un CFDI se registra una sola vez; la factura sin CFDI no lleva UUID. Cancelar libera el UUID, como en
            # gastos: una cancelada no vuelve a ningún otro estado.
            models.UniqueConstraint(
                fields=["uuid"], condition=~Q(uuid="") & ~Q(estado="cancelada"), name="dm_fprov_uuid_unico"
            ),
            models.CheckConstraint(condition=Q(total__gt=0), name="dm_fprov_total_positivo"),
            models.CheckConstraint(condition=Q(tipo_cambio__gt=0), name="dm_fprov_tipo_cambio_positivo"),
        ]

    def __str__(self) -> str:
        return self.titulo

    @property
    def numero(self) -> str:
        """«A-123», o el inicio del UUID si el CFDI no trae serie ni folio."""
        return f"{self.serie}{'-' if self.serie and self.folio else ''}{self.folio}" or self.uuid[:8] or f"#{self.pk}"

    @property
    def titulo(self) -> str:
        return f"Factura {self.numero}"

    @property
    def tono(self) -> str:
        return TONOS_FACTURA.get(self.estado, "neutro")

    @property
    def vigente(self) -> bool:
        return self.estado != EstadoFactura.CANCELADA
