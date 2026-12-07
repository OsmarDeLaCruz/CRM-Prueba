"""Modelos de djangom.ventas: la venta (cotización y pedido en un solo registro), sus partidas y sus entregas.

Los montos (`subtotal`, `descuento`, `traslados`, `retenciones`, `total` y los de cada partida) son `editable=False`:
los escribe solo `servicios.recalcular`, con djangom.impuestos. La partida guarda una copia de lo que el CFDI pide del
producto (código, unidad, clave SAT, configuración fiscal) y de su costo desde que se captura: cambiar el catálogo no
toca lo ya cotizado ni lo vendido (Creativo, PartidaPedido.precio_unitario).
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from djangom.documentos.expresiones import MasDias
from djangom.documentos.models import CUATRO, DINERO, Condicion
from djangom.organizacion.mixin import PorOrganizacion
from djangom.sat import ClaveUnidad, FormaPago, MetodoPago, Moneda, UsoCFDI
from djangom.texto import CampoBusqueda

CERO = Decimal("0")


class Estado(models.TextChoices):
    BORRADOR = "borrador", "Borrador"
    ENVIADA = "enviada", "Enviada"
    ACEPTADA = "aceptada", "Pedido"
    ENTREGA_PARCIAL = "entrega_parcial", "Entregada en parte"
    ENTREGADA = "entregada", "Entregada"
    CANCELADA = "cancelada", "Cancelada"
    REEMPLAZADA = "reemplazada", "Reemplazada por otra versión"

    @classmethod
    def cotizaciones(cls) -> list[str]:
        return [cls.BORRADOR, cls.ENVIADA]

    @classmethod
    def pedidos(cls) -> list[str]:
        """Las que ya son venta: aceptadas, con entregas o entregadas."""
        return [cls.ACEPTADA, cls.ENTREGA_PARCIAL, cls.ENTREGADA]

    @classmethod
    def vendidas(cls) -> list[str]:
        return cls.pedidos()

    @classmethod
    def abiertas(cls) -> list[str]:
        """Algo falta: cotizar, cerrar o entregar."""
        return [cls.BORRADOR, cls.ENVIADA, cls.ACEPTADA, cls.ENTREGA_PARCIAL]


class TipoDescuento(models.TextChoices):
    PORCENTAJE = "porcentaje", "Porcentaje"
    MONTO = "monto", "Monto"


TONOS = {
    Estado.BORRADOR: "neutro",
    Estado.ENVIADA: "aviso",
    Estado.ACEPTADA: "activo",
    Estado.ENTREGA_PARCIAL: "activo",
    Estado.ENTREGADA: "bien",
    Estado.CANCELADA: "error",
    Estado.REEMPLAZADA: "neutro",
}

# A dónde puede ir cada estado por una acción del usuario. Las entregas mueven entre aceptada, parcial y entregada
# (servicios._estado_por_entregas); revertir una entrega puede devolver una entregada a parcial o a pedido.
# «reemplazada» solo la pone servicios.nueva_version, y solo a una enviada: un borrador se corrige sin versión nueva y
# un pedido ya tiene reservas y entregas que una versión no sabe deshacer (se cancela y se duplica).
TRANSICIONES = {
    Estado.BORRADOR: {Estado.ENVIADA, Estado.ACEPTADA, Estado.CANCELADA},
    Estado.ENVIADA: {Estado.BORRADOR, Estado.ACEPTADA, Estado.CANCELADA, Estado.REEMPLAZADA},
    Estado.ACEPTADA: {Estado.ENTREGA_PARCIAL, Estado.ENTREGADA, Estado.CANCELADA},
    Estado.ENTREGA_PARCIAL: {Estado.ACEPTADA, Estado.ENTREGA_PARCIAL, Estado.ENTREGADA, Estado.CANCELADA},
    Estado.ENTREGADA: {Estado.ACEPTADA, Estado.ENTREGA_PARCIAL},
    Estado.CANCELADA: set(),
    Estado.REEMPLAZADA: set(),
}


class Venta(PorOrganizacion, models.Model):
    """Una cotización que, al aceptarse, es el pedido. Un solo registro y no dos tablas: el pedido es la misma venta
    con su folio de pedido, y así no hay que copiar partidas ni reconciliar dos totales (Creativo convertía la
    cotización en un pedido aparte y el total podía cambiar al convertir, `convertir_cotizacion`)."""

    folio = models.CharField("folio de cotización", max_length=30, unique=True, editable=False)
    folio_pedido = models.CharField("folio de pedido", max_length=30, blank=True, editable=False)
    # Versiones de una cotización (coebsa nueva_version): la 2 y siguientes apuntan a la que reemplazan y llevan el
    # folio de la primera con «-V<n>». Uno a uno: de una versión sale a lo más otra.
    version = models.PositiveSmallIntegerField("versión", default=1, editable=False)
    padre = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="siguiente_version", editable=False,
        verbose_name="versión anterior",
    )  # fmt: skip
    estado = models.CharField(max_length=16, choices=Estado.choices, default=Estado.BORRADOR, db_index=True)
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", on_delete=models.PROTECT, related_name="ventas", verbose_name="cliente"
    )
    direccion_entrega = models.ForeignKey(
        "djangom_contactos.Direccion", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="dirección de entrega",
    )  # fmt: skip
    # El texto de la dirección y los datos fiscales del cliente como estaban al enviar o aceptar: el PDF y la futura
    # factura no cambian si alguien corrige la ficha del cliente después.
    entrega_en = models.CharField("entregar en", max_length=400, blank=True, editable=False)
    datos_cliente = models.JSONField(default=dict, blank=True, editable=False)
    vendedor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    lista = models.ForeignKey(
        "djangom_catalogo.ListaPrecios", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="lista de precios",
    )  # fmt: skip
    moneda = models.CharField(max_length=3, choices=Moneda.choices, default=Moneda.MXN)
    tipo_cambio = models.DecimalField(
        "tipo de cambio", max_digits=14, decimal_places=6, default=Decimal("1"), validators=[MinValueValidator(0)]
    )
    condicion = models.CharField(
        "condición de pago", max_length=10, choices=Condicion.choices, default=Condicion.CONTADO
    )
    dias_credito = models.PositiveSmallIntegerField("días de crédito", default=0)
    metodo_pago = models.CharField("método de pago", max_length=3, choices=MetodoPago.choices, blank=True)
    forma_pago = models.CharField("forma de pago", max_length=2, choices=FormaPago.choices, blank=True)
    uso_cfdi = models.CharField("uso del CFDI", max_length=4, choices=UsoCFDI.choices, blank=True)
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    vigencia = models.DateField("vigente hasta", null=True, blank=True)
    notas = models.TextField("notas para el cliente", blank=True)
    notas_internas = models.TextField("notas internas", blank=True)
    enviada_el = models.DateTimeField(null=True, blank=True, editable=False)
    aceptada_el = models.DateTimeField(null=True, blank=True, editable=False)
    entregada_el = models.DateTimeField(null=True, blank=True, editable=False)
    cancelada_el = models.DateTimeField(null=True, blank=True, editable=False)
    motivo_cancelacion = models.TextField("motivo de cancelación", blank=True, editable=False)
    # Ajustes de todo el documento, que `servicios.calculo` aplica a cada partida al calcular: el descuento (un
    # porcentaje o un monto en la moneda de la venta) se reparte por partida sobre el descuento propio de cada una, y
    # `fiscal_documento`, si viene, pisa la configuración fiscal de todas (coebsa la pisaba con bulk_update). La copia
    # del producto en `PartidaVenta.fiscal` no cambia: quitar el ajuste regresa a ella.
    descuento_documento_tipo = models.CharField(
        "tipo de descuento del documento", max_length=10, choices=TipoDescuento.choices,
        default=TipoDescuento.PORCENTAJE,
    )  # fmt: skip
    descuento_documento = models.DecimalField(
        "descuento del documento", max_digits=14, decimal_places=2, default=Decimal("0"),
        validators=[MinValueValidator(0)],
    )  # fmt: skip
    fiscal_documento = models.JSONField("configuración fiscal del documento", null=True, blank=True)
    subtotal = models.DecimalField(**DINERO)
    descuento = models.DecimalField(**DINERO)
    traslados = models.DecimalField("impuestos trasladados", **DINERO)
    retenciones = models.DecimalField("impuestos retenidos", **DINERO)
    total = models.DecimalField(**DINERO)
    # La suma de sus notas de crédito vigentes: `total` nunca cambia y el saldo lo descuenta con esto. La escribe solo
    # `notas`; en cero, la cobranza no tiene que buscar notas documento por documento.
    acreditado = models.DecimalField(**DINERO)
    # Un reenvío del mismo formulario (doble clic, red lenta) devuelve la venta ya creada (Creativo, token_alta).
    token_alta = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)
    busqueda = CampoBusqueda("folio", "folio_pedido")  # texto.buscar, sin recalcular por fila
    # El día local en que se volvió pedido y su vencimiento (ese día más los días de crédito), guardados por la base:
    # la cobranza los filtra y ordena en cada documento abierto, y convertir la zona en cada fila costaba la mitad de
    # la consulta (banco de carga, 2026-10-31). El día es el de la zona del proyecto al migrar (TIME_ZONE): si cambia
    # la zona, hay que rehacer la columna.
    dia_pedido = models.GeneratedField(
        expression=TruncDate("aceptada_el"),
        output_field=models.DateField(),
        db_persist=True,
        verbose_name="día del pedido",
    )
    vence = models.GeneratedField(
        expression=MasDias(TruncDate("aceptada_el"), F("dias_credito")), output_field=models.DateField(),
        db_persist=True, verbose_name="vence",
    )  # fmt: skip

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "venta"
        verbose_name_plural = "ventas"
        indexes = [
            models.Index(fields=["estado", "fecha"], name="dm_venta_estado_fecha"),
            models.Index(fields=["cliente", "fecha"], name="dm_venta_cliente_fecha"),
            models.Index(fields=["vendedor", "fecha"], name="dm_venta_vendedor_fecha"),
            # Los totales del listado por moneda se leen del índice, sin recorrer la tabla.
            models.Index(fields=["estado", "moneda", "total"], name="dm_venta_estado_moneda_total"),
            # La página de la cobranza en orden de vencimiento, leída del índice (banco de carga, 2026-10-31: 18 ms a 1).
            models.Index(fields=["moneda", "vence"], condition=Q(aceptada_el__isnull=False), name="dm_venta_cobranza"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["folio_pedido"], condition=~Q(folio_pedido=""), name="dm_venta_folio_pedido_unico"
            ),
            models.CheckConstraint(condition=Q(tipo_cambio__gt=0), name="dm_venta_tipo_cambio_positivo"),
            models.CheckConstraint(
                condition=Q(version=1, padre__isnull=True) | Q(version__gt=1, padre__isnull=False),
                name="dm_venta_version_con_padre",
            ),
            models.CheckConstraint(
                condition=Q(descuento_documento__gte=0)
                & (Q(descuento_documento_tipo="monto") | Q(descuento_documento__lte=100)),
                name="dm_venta_descuento_documento",
            ),
        ]

    def __str__(self) -> str:
        return self.folio_pedido or self.folio

    @property
    def es_pedido(self) -> bool:
        return self.estado in Estado.pedidos() or bool(self.folio_pedido)

    @property
    def editable(self) -> bool:
        return self.estado == Estado.BORRADOR

    @property
    def tono(self) -> str:
        return TONOS.get(self.estado, "neutro")

    @property
    def titulo(self) -> str:
        """«Cotización COT-00012» o «Pedido PED-00004»."""
        return f"Pedido {self.folio_pedido}" if self.folio_pedido else f"Cotización {self.folio}"

    @property
    def vencida(self) -> bool:
        """Cotización cuya vigencia ya pasó. Se puede aceptar igual: el aviso es para quien la acepta."""
        return (
            self.estado in Estado.cotizaciones() and self.vigencia is not None
            and self.vigencia < timezone.localdate()
        )  # fmt: skip

    def puede_pasar_a(self, estado: str) -> bool:
        return estado in TRANSICIONES.get(self.estado, set())

    @property
    def folio_base(self) -> str:
        """El folio de la primera versión: el de esta sin su «-V<n>»."""
        return self.folio.removesuffix(f"-V{self.version}") if self.version > 1 else self.folio


class PartidaVenta(models.Model):
    """Una línea de la venta: de un producto del catálogo o libre (sin producto, el concepto escrito a mano).

    `codigo`, `unidad`, `unidad_texto`, `clave_prod_serv`, `fiscal` y `costo_unitario` son la copia del producto al
    capturar la partida. `fiscal` es el dict de `Producto.config_impuestos()` con las tasas como texto: lo que
    djangom.impuestos lee para calcularla.
    """

    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name="partidas")
    orden = models.PositiveIntegerField(default=0)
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
    costo_unitario = models.DecimalField("costo unitario", null=True, blank=True, **CUATRO)
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    precio_unitario = models.DecimalField("precio unitario", validators=[MinValueValidator(0)], **CUATRO)
    # De dónde salió el precio: «base», «fijo» o «descuento» de una lista (catalogo.precio_con_origen) o «manual».
    origen_precio = models.CharField("origen del precio", max_length=10, blank=True)
    descuento_porcentaje = models.DecimalField(
        "descuento %", max_digits=5, decimal_places=2, default=Decimal("0"), validators=[MinValueValidator(0)]
    )
    importe = models.DecimalField(**DINERO)
    descuento = models.DecimalField(**DINERO)
    traslados = models.DecimalField("impuestos trasladados", **DINERO)
    retenciones = models.DecimalField("impuestos retenidos", **DINERO)
    total = models.DecimalField(**DINERO)

    class Meta:
        ordering = ["orden", "pk"]
        verbose_name = "partida"
        verbose_name_plural = "partidas"
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_partida_venta_cantidad_positiva"),
            models.CheckConstraint(condition=Q(precio_unitario__gte=0), name="dm_partida_venta_precio_no_negativo"),
            models.CheckConstraint(
                condition=Q(descuento_porcentaje__gte=0, descuento_porcentaje__lte=100),
                name="dm_partida_venta_descuento_porcentaje",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.cantidad.normalize():f} × {self.descripcion[:60]}"

    @property
    def libre(self) -> bool:
        return self.producto_id is None


class EstadoEntrega(models.TextChoices):
    REGISTRADA = "registrada", "Registrada"
    REVERTIDA = "revertida", "Revertida"


class Entrega(models.Model):
    """Lo que salió de un pedido en una ocasión. No se borra: una entrega equivocada se revierte (queda en la historia
    y devuelve sus salidas de inventario). `almacen_id` es el de djangom.inventario (sin FK: el módulo es opcional)."""

    venta = models.ForeignKey(Venta, on_delete=models.PROTECT, related_name="entregas")
    numero = models.PositiveSmallIntegerField("número")
    fecha = models.DateField(default=timezone.localdate)
    notas = models.TextField(blank=True)
    estado = models.CharField(max_length=10, choices=EstadoEntrega.choices, default=EstadoEntrega.REGISTRADA)
    almacen_id = models.PositiveBigIntegerField("almacén", null=True, blank=True)
    revertida_el = models.DateTimeField(null=True, blank=True, editable=False)
    motivo_reversion = models.TextField("motivo de la reversión", blank=True, editable=False)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["venta", "numero"]
        verbose_name = "entrega"
        verbose_name_plural = "entregas"
        constraints = [models.UniqueConstraint(fields=["venta", "numero"], name="dm_entrega_numero_unico")]

    def __str__(self) -> str:
        return f"Entrega {self.numero} de {self.venta}"

    @property
    def vigente(self) -> bool:
        return self.estado == EstadoEntrega.REGISTRADA


class PartidaEntrega(models.Model):
    """Cuánto de una partida salió en una entrega. `movimiento` apunta a la salida de inventario que la acompañó
    ({"modelo": "app.Modelo", "pk": …}), para revertirla; vacío sin inventario o si la partida no es inventariable."""

    entrega = models.ForeignKey(Entrega, on_delete=models.CASCADE, related_name="partidas")
    partida = models.ForeignKey(PartidaVenta, on_delete=models.PROTECT, related_name="entregas")
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    movimiento = models.JSONField(default=dict, blank=True, editable=False)

    class Meta:
        ordering = ["entrega", "partida__orden", "pk"]
        verbose_name = "partida entregada"
        verbose_name_plural = "partidas entregadas"
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_partida_entrega_cantidad_positiva"),
            models.UniqueConstraint(fields=["entrega", "partida"], name="dm_partida_entrega_una_vez"),
        ]

    def __str__(self) -> str:
        return f"{self.cantidad.normalize():f} de {self.partida}"


class EstadoNota(models.TextChoices):
    VIGENTE = "vigente", "Vigente"
    CANCELADA = "cancelada", "Cancelada"


class EstadoFiscalNota(models.TextChoices):
    """El punto de entrada de un futuro `cfdi`: toma las notas por timbrar (`notas.por_timbrar`), emite el egreso con su
    PAC y deja la referencia con `notas.marcar_timbrada`. Aquí nada timbra."""

    POR_TIMBRAR = "por_timbrar", "Por timbrar"
    TIMBRADA = "timbrada", "Timbrada"


class NotaCredito(PorOrganizacion, models.Model):
    """Lo que se le deja de cobrar a una venta, por líneas y cantidades. `Venta.total` no cambia: el saldo resta las notas
    vigentes. No guarda dinero cobrado ni devuelto: el reembolso, si hay, es una fila de djangom.pagos.

    `factura_origen` es la referencia de la factura de la venta, si ya la tiene. `origen` es el módulo que la emitió como
    parte de una operación suya: esa nota no se cancela desde ventas, porque el módulo ya movió dinero con ella."""

    folio = models.CharField(max_length=30, unique=True, editable=False)
    venta = models.ForeignKey(Venta, on_delete=models.PROTECT, related_name="notas_credito")
    factura_origen = models.CharField("factura de origen", max_length=80, blank=True)
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    motivo = models.TextField()
    estado = models.CharField(max_length=10, choices=EstadoNota.choices, default=EstadoNota.VIGENTE, db_index=True)
    estado_fiscal = models.CharField(
        "estado fiscal", max_length=12, choices=EstadoFiscalNota.choices, default=EstadoFiscalNota.POR_TIMBRAR,
        db_index=True,
    )  # fmt: skip
    referencia_fiscal = models.CharField("referencia fiscal", max_length=80, blank=True, editable=False)
    origen = models.CharField(max_length=30, blank=True, editable=False)
    moneda = models.CharField(max_length=3, choices=Moneda.choices, default=Moneda.MXN)
    tipo_cambio = models.DecimalField("tipo de cambio", max_digits=14, decimal_places=6, default=Decimal("1"))
    subtotal = models.DecimalField(**DINERO)
    descuento = models.DecimalField(**DINERO)
    traslados = models.DecimalField("impuestos trasladados", **DINERO)
    retenciones = models.DecimalField("impuestos retenidos", **DINERO)
    total = models.DecimalField(**DINERO)
    cancelada_el = models.DateTimeField(null=True, blank=True, editable=False)
    motivo_cancelacion = models.TextField("motivo de cancelación", blank=True, editable=False)
    # Un reenvío (doble clic, red lenta) devuelve la nota hecha: repetirla acreditaría dos veces.
    clave = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "nota de crédito"
        verbose_name_plural = "notas de crédito"
        indexes = [models.Index(fields=["venta", "estado", "fecha"], name="dm_nota_venta_estado_fecha")]
        constraints = [models.CheckConstraint(condition=Q(total__gte=0), name="dm_nota_total_no_negativo")]

    def __str__(self) -> str:
        return self.folio

    @property
    def vigente(self) -> bool:
        return self.estado == EstadoNota.VIGENTE


class PartidaNota(models.Model):
    """Cuánto de una partida acredita una nota. `regresa` es lo que vuelve físicamente de lo entregado; el resto de la
    cantidad es lo que ya no se va a entregar o lo que el cliente se queda (mercancía dañada que no vuelve al almacén).
    `movimiento` es la entrada de inventario ({"modelo": "app.Modelo", "pk": …}), vacía si el producto no se inventaría.
    `impuestos` guarda cada impuesto con su base e importe, como el cálculo: lo que acumula la siguiente nota de la misma
    partida y lo que un egreso necesita."""

    nota = models.ForeignKey(NotaCredito, on_delete=models.CASCADE, related_name="partidas")
    partida = models.ForeignKey(PartidaVenta, on_delete=models.PROTECT, related_name="en_notas")
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    regresa = models.DecimalField(default=Decimal("0"), **CUATRO)
    almacen_id = models.PositiveBigIntegerField("almacén", null=True, blank=True)
    movimiento = models.JSONField(default=dict, blank=True, editable=False)
    importe = models.DecimalField(**DINERO)
    descuento = models.DecimalField(**DINERO)
    traslados = models.DecimalField("impuestos trasladados", **DINERO)
    retenciones = models.DecimalField("impuestos retenidos", **DINERO)
    total = models.DecimalField(**DINERO)
    impuestos = models.JSONField(default=list, blank=True, editable=False)

    class Meta:
        ordering = ["nota", "partida__orden", "pk"]
        verbose_name = "partida acreditada"
        verbose_name_plural = "partidas acreditadas"
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_partida_nota_cantidad_positiva"),
            models.CheckConstraint(
                condition=Q(regresa__gte=0, regresa__lte=F("cantidad")), name="dm_partida_nota_regresa_en_rango"
            ),
            models.UniqueConstraint(fields=["nota", "partida"], name="dm_partida_nota_una_vez"),
        ]

    def __str__(self) -> str:
        return f"{self.cantidad.normalize():f} de {self.partida}"
