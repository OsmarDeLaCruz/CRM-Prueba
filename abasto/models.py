"""Abasto: solicitudes de compra, autorizadores y lo de COEBSA sobre las órdenes de compra de djangom.compras.

La orden, sus partidas, sus recepciones (con la entrada a inventario) y la factura del proveedor son de
djangom.compras; aquí va la razón social, la doble firma, el origen (cliente, OT, cotización) y los datos de la
recepción que djangoM no guarda (guía, medio, factura y folio fiscal).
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


def _usuario(**extra):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", **extra
    )


class Autorizador(models.Model):
    """Quien completa la autorización de una orden de compra. `monto_maximo` (en pesos) es el tope de lo que puede
    autorizar; vacío, sin tope (el original no tenía umbral, defecto 16)."""

    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="autorizador")
    monto_maximo = models.DecimalField("monto máximo (MXN)", null=True, blank=True, **DINERO)
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "autorizador de compras"
        verbose_name_plural = "autorizadores de compras"

    def __str__(self):
        return str(self.usuario)


class FichaProveedor(models.Model):
    """Lo de COEBSA sobre un proveedor de djangom.contactos."""

    contacto = models.OneToOneField(
        "djangom_contactos.Contacto", on_delete=models.CASCADE, related_name="ficha_proveedor", primary_key=True
    )
    moneda = models.CharField("moneda por defecto", max_length=3, choices=MONEDAS, default="MXN")
    dias_credito = models.PositiveSmallIntegerField("días de crédito", default=0)
    tiempo_entrega_dias = models.PositiveSmallIntegerField("tiempo de entrega (días)", null=True, blank=True)
    descuento_fijo = models.DecimalField(
        "descuento fijo %", max_digits=5, decimal_places=2, default=CERO,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )  # fmt: skip
    marcas = models.ManyToManyField("almacen.Marca", blank=True, related_name="proveedores")

    class Meta:
        verbose_name = "ficha de proveedor"
        verbose_name_plural = "fichas de proveedor"

    def __str__(self):
        return f"Ficha de {self.contacto}"


class OrigenSolicitud(models.TextChoices):
    COTIZACION = "cotizacion", "Cotización"
    ORDEN_TRABAJO = "orden_trabajo", "Orden de trabajo"
    INVENTARIO_MINIMO = "inventario_minimo", "Inventario mínimo"
    MANUAL = "manual", "Manual"


class Urgencia(models.TextChoices):
    NORMAL = "normal", "Normal"
    URGENTE = "urgente", "Urgente"


class EstadoSolicitud(models.TextChoices):
    PENDIENTE = "pendiente", "Pendiente"
    EN_COTIZACION = "en_cotizacion", "En cotización"
    AUTORIZADA = "autorizada", "Autorizada"
    EN_COMPRA = "en_compra", "En compra"
    ORDENADA = "ordenada", "Ordenada"
    RECIBIDA = "recibida", "Recibida"
    SURTIDA = "surtida", "Surtida"
    RECHAZADA = "rechazada", "Rechazada"
    CANCELADA = "cancelada", "Cancelada"


S = EstadoSolicitud
# Las acciones del usuario (autorizar, cotizar, rechazar, cancelar) y las de las órdenes (en compra, ordenada,
# recibida) pasan por aquí; el original hacía UPDATE directo sin historial (defecto 18).
TRANSICIONES_SOLICITUD = {
    S.PENDIENTE: {S.EN_COTIZACION, S.AUTORIZADA, S.RECHAZADA, S.CANCELADA},
    S.EN_COTIZACION: {S.AUTORIZADA, S.RECHAZADA, S.CANCELADA},
    S.AUTORIZADA: {S.EN_COMPRA, S.CANCELADA},
    S.EN_COMPRA: {S.ORDENADA, S.AUTORIZADA, S.CANCELADA},
    S.ORDENADA: {S.RECIBIDA, S.AUTORIZADA},
    S.RECIBIDA: {S.SURTIDA},
    S.SURTIDA: set(),
    S.RECHAZADA: set(),
    S.CANCELADA: set(),
}
POR_ATENDER = [S.PENDIENTE, S.EN_COTIZACION, S.AUTORIZADA, S.EN_COMPRA]


class SolicitudCompra(models.Model):
    folio = models.CharField(max_length=30, unique=True, editable=False)
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="solicitudes_compra", verbose_name="razón social"
    )
    fecha = models.DateField(default=timezone.localdate, db_index=True)
    solicitante = _usuario()
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    orden_trabajo = models.ForeignKey(
        "operacion.OrdenTrabajo", null=True, blank=True, on_delete=models.PROTECT, related_name="solicitudes_compra"
    )
    cotizacion = models.ForeignKey(
        "comercial.Cotizacion", null=True, blank=True, on_delete=models.PROTECT, related_name="solicitudes_compra"
    )
    origen = models.CharField(max_length=20, choices=OrigenSolicitud.choices, default=OrigenSolicitud.MANUAL)
    urgencia = models.CharField(max_length=8, choices=Urgencia.choices, default=Urgencia.NORMAL)
    estado = models.CharField(max_length=14, choices=EstadoSolicitud.choices, default=S.PENDIENTE, db_index=True)
    notas = models.TextField(blank=True)
    motivo_rechazo = models.TextField("motivo de rechazo", blank=True, editable=False)
    proveedor_sugerido = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="proveedor sugerido",
    )  # fmt: skip
    atendida_por = _usuario(editable=False)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-fecha", "-pk"]
        verbose_name = "solicitud de compra"
        verbose_name_plural = "solicitudes de compra"

    def __str__(self):
        return self.folio

    def puede_pasar_a(self, estado: str) -> bool:
        return estado in TRANSICIONES_SOLICITUD.get(self.estado, set())


class PartidaSolicitud(models.Model):
    solicitud = models.ForeignKey(SolicitudCompra, on_delete=models.CASCADE, related_name="partidas")
    producto = models.ForeignKey(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    codigo = models.CharField("código", max_length=40, blank=True)
    descripcion = models.CharField("descripción", max_length=300)
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    cantidad_ordenada = models.DecimalField("cantidad ordenada", default=CERO, editable=False, **CUATRO)
    material_ot = models.ForeignKey(
        "operacion.MaterialOT", null=True, blank=True, on_delete=models.PROTECT, related_name="partidas_solicitud"
    )
    partida_venta = models.ForeignKey(
        "djangom_ventas.PartidaVenta", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="partida de la cotización",
    )  # fmt: skip
    partida_compra = models.ForeignKey(
        "djangom_compras.PartidaCompra", null=True, blank=True, on_delete=models.SET_NULL, related_name="solicitudes",
        verbose_name="partida de la orden de compra",
    )  # fmt: skip

    class Meta:
        ordering = ["solicitud", "pk"]
        verbose_name = "partida de solicitud"
        verbose_name_plural = "partidas de solicitud"
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="abasto_partida_solicitud_cantidad"),
            models.CheckConstraint(condition=Q(cantidad_ordenada__gte=0), name="abasto_partida_solicitud_ordenada"),
        ]

    def __str__(self):
        return f"{self.cantidad.normalize():f} × {self.descripcion[:60]}"

    @property
    def por_ordenar(self) -> Decimal:
        return max(self.cantidad - self.cantidad_ordenada, CERO)


class FichaOrdenCompra(models.Model):
    """Lo de COEBSA sobre una orden de compra de djangoM. La orden solo se envía al proveedor ya autorizada:
    la primera firma la da quien tenga la bandera `autorizar_compra`; la autorización la completa un `Autorizador`
    distinto del primero (o él solo, si firma primero)."""

    orden = models.OneToOneField(
        "djangom_compras.OrdenCompra", on_delete=models.CASCADE, related_name="coebsa", primary_key=True
    )
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="ordenes_compra", verbose_name="razón social"
    )
    para_cliente = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    orden_trabajo = models.ForeignKey(
        "operacion.OrdenTrabajo", null=True, blank=True, on_delete=models.PROTECT, related_name="ordenes_compra"
    )
    cotizacion = models.ForeignKey(
        "comercial.Cotizacion", null=True, blank=True, on_delete=models.PROTECT, related_name="ordenes_compra"
    )
    referencia_cotizacion_proveedor = models.CharField("cotización del proveedor", max_length=80, blank=True)
    link_cotizacion_proveedor = models.URLField("enlace a la cotización del proveedor", blank=True)
    condiciones_pago = models.CharField("condiciones de pago", max_length=200, blank=True)
    tiempo_entrega = models.CharField("tiempo de entrega", max_length=200, blank=True)
    primera_firma = _usuario(editable=False)
    primera_firma_en = models.DateTimeField(null=True, blank=True, editable=False)
    autorizada_por = _usuario(editable=False)
    autorizada_en = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "ficha de orden de compra"
        verbose_name_plural = "fichas de orden de compra"

    def __str__(self):
        return f"Ficha de {self.orden}"

    @property
    def autorizada(self) -> bool:
        return self.autorizada_en is not None


class FichaPartidaCompra(models.Model):
    """El tiempo de entrega de una partida, cuando no es el general de la orden. Sin fila, aplica el general."""

    partida = models.OneToOneField(
        "djangom_compras.PartidaCompra", on_delete=models.CASCADE, related_name="coebsa", primary_key=True
    )
    tiempo_entrega = models.CharField("tiempo de entrega", max_length=120, blank=True)

    class Meta:
        verbose_name = "ficha de partida de compra"
        verbose_name_plural = "fichas de partida de compra"

    def __str__(self):
        return f"Ficha de {self.partida}"


class MedioRecepcion(models.TextChoices):
    PAQUETERIA = "paqueteria", "Paquetería"
    ENTREGA_DIRECTA = "entrega_directa", "Entrega directa"


class FichaRecepcion(models.Model):
    recepcion = models.OneToOneField(
        "djangom_compras.Recepcion", on_delete=models.CASCADE, related_name="coebsa", primary_key=True
    )
    factura_proveedor = models.CharField("factura del proveedor", max_length=60, blank=True)
    folio_fiscal = models.CharField("folio fiscal", max_length=36, blank=True)
    folio_guia = models.CharField("guía o remisión", max_length=60, blank=True)
    medio = models.CharField(max_length=16, choices=MedioRecepcion.choices, default=MedioRecepcion.PAQUETERIA)
    # La factura registrada con la que se confirmó esta entrada física (flujo de dos pasos: factura y recepción).
    factura = models.ForeignKey(
        "djangom_compras.FacturaProveedor", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="recepciones_coebsa", verbose_name="factura registrada",
    )  # fmt: skip

    class Meta:
        verbose_name = "ficha de recepción"
        verbose_name_plural = "fichas de recepción"

    def __str__(self):
        return f"Ficha de {self.recepcion}"


# Facturas de proveedor (pendientes del 20 nov, bloque 5): la factura es de djangom.compras (CFDI, montos, órdenes,
# pagos); aquí su razón social y sus partidas.


class FichaFacturaProveedor(models.Model):
    factura = models.OneToOneField(
        "djangom_compras.FacturaProveedor", on_delete=models.CASCADE, related_name="coebsa", primary_key=True
    )
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="facturas_proveedor", verbose_name="razón social"
    )

    class Meta:
        verbose_name = "ficha de factura de proveedor"
        verbose_name_plural = "fichas de factura de proveedor"

    def __str__(self):
        return f"Ficha de {self.factura}"


class PartidaFacturaProveedor(models.Model):
    """Un renglón de la factura: producto (o descripción), cantidad y costo unitario antes de impuestos. Si coincide con
    una partida de sus órdenes, la liga (partida_compra) para compararla contra lo pedido y lo recibido."""

    factura = models.ForeignKey(
        "djangom_compras.FacturaProveedor", on_delete=models.CASCADE, related_name="partidas_coebsa"
    )
    orden = models.PositiveSmallIntegerField(default=1)
    producto = models.ForeignKey(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.PROTECT, related_name="partidas_factura"
    )
    partida_compra = models.ForeignKey(
        "djangom_compras.PartidaCompra", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="partida de la orden",
    )  # fmt: skip
    codigo = models.CharField("código", max_length=40, blank=True)
    descripcion = models.CharField("descripción", max_length=300)
    cantidad = models.DecimalField(validators=[MinValueValidator(Decimal("0.0001"))], **CUATRO)
    costo_unitario = models.DecimalField("costo unitario", validators=[MinValueValidator(0)], **CUATRO)
    importe = models.DecimalField(default=CERO, **DINERO)

    class Meta:
        ordering = ["factura", "orden", "pk"]
        verbose_name = "partida de factura de proveedor"
        verbose_name_plural = "partidas de factura de proveedor"
        constraints = [models.CheckConstraint(condition=Q(cantidad__gt=0), name="abasto_partida_factura_cantidad")]

    def __str__(self):
        return f"{self.cantidad.normalize():f} × {self.descripcion[:60]}"
