"""Históricos del sistema anterior: cotizaciones de Exa y órdenes de trabajo de Access (especificación 10.6 y
`ordenes_trabajo_historicas` de 2-operacion 1.1).

Van a tablas propias de solo lectura y no a Cotizacion/Venta ni a OrdenTrabajo: la especificación pide que no generen
oportunidades, costos de venta ni comisiones, y en los modelos vivos una cotización tomaría folio de la serie actual,
entraría al forecast y a los reportes de ventas, y una OT podría apartar o consumir material. Aquí solo se consultan
(ficha del cliente y búsqueda); la única escritura es la importación, idempotente por `folio`, el del sistema anterior.
El cliente y el vendedor se ligan si se encuentran y siempre se guarda el texto original, como el original
(`cliente_texto_historico`, `vendedor_texto`); `datos_originales` conserva el renglón tal cual llegó.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone

DOS = {"max_digits": 14, "decimal_places": 2}


class EstadoCotizacionHistorica(models.TextChoices):
    ENVIADA = "enviada", "Enviada"
    EN_SEGUIMIENTO = "en_seguimiento", "En seguimiento"
    ACEPTADA = "aceptada", "Aceptada"
    PERDIDA = "perdida", "Perdida"
    RECHAZADA = "rechazada", "Rechazada"
    CANCELADA = "cancelada", "Cancelada"
    VENCIDA = "vencida", "Vencida"


class _Historico(models.Model):
    folio = models.CharField("folio original", max_length=40, unique=True)
    fecha = models.DateField(null=True, blank=True)
    cliente = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    cliente_texto = models.CharField("cliente (como venía)", max_length=200, blank=True)
    vendedor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    vendedor_texto = models.CharField("vendedor (como venía)", max_length=120, blank=True)
    datos_originales = models.JSONField(default=dict, blank=True)
    importado = models.DateTimeField(default=timezone.now, editable=False)
    importado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )

    class Meta:
        abstract = True
        ordering = ["-fecha", "-pk"]

    def __str__(self):
        return self.folio


class CotizacionHistorica(_Historico):
    razon_social = models.ForeignKey(
        "nucleo.RazonSocial", on_delete=models.PROTECT, related_name="+", verbose_name="razón social"
    )
    total = models.DecimalField(**DOS)
    moneda = models.CharField(max_length=3, default="MXN")
    estado = models.CharField(
        max_length=16, choices=EstadoCotizacionHistorica.choices, default=EstadoCotizacionHistorica.ENVIADA
    )

    class Meta(_Historico.Meta):
        verbose_name = "cotización histórica"
        verbose_name_plural = "cotizaciones históricas"


class OrdenTrabajoHistorica(_Historico):
    bomba = models.CharField(max_length=200, blank=True)
    motor = models.CharField(max_length=200, blank=True)
    sello = models.CharField(max_length=200, blank=True)
    cople = models.CharField(max_length=200, blank=True)
    recorte = models.CharField(max_length=120, blank=True)
    numero_serie = models.CharField("número de serie", max_length=120, blank=True, db_index=True)

    class Meta(_Historico.Meta):
        verbose_name = "orden de trabajo histórica"
        verbose_name_plural = "órdenes de trabajo históricas"


class EstadoSolicitudProducto(models.TextChoices):
    PENDIENTE = "pendiente", "Por revisar"
    APROBADA = "aprobada", "Aprobada"
    ELIMINADA = "eliminada", "Eliminada"


class SolicitudProducto(models.Model):
    """Producto que alguien pidió desde una cotización (nombre y descripción) y que ya se usa de inmediato con una clave
    provisional (SOL-NNNN). Dirección lo aprueba o lo elimina en Configuración › Solicitudes de producto; al aprobarlo,
    Almacén completa la clave, el precio y los demás datos. Eliminarlo borra el producto si nadie lo usó; si ya está en
    una cotización, lo desactiva (la historia conserva su clave)."""

    producto = models.OneToOneField(
        "djangom_catalogo.Producto", null=True, blank=True, on_delete=models.SET_NULL, related_name="solicitud"
    )
    codigo = models.CharField("clave provisional", max_length=40)
    nombre = models.CharField(max_length=200)
    descripcion = models.TextField("descripción", blank=True)
    estado = models.CharField(max_length=10, choices=EstadoSolicitudProducto.choices,
                              default=EstadoSolicitudProducto.PENDIENTE, db_index=True)  # fmt: skip
    solicitado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    cotizacion_folio = models.CharField("cotización", max_length=40, blank=True)
    creada = models.DateTimeField(default=timezone.now, editable=False)
    resuelta_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    resuelta = models.DateTimeField(null=True, blank=True, editable=False)
    motivo = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-creada", "-pk"]
        verbose_name = "solicitud de producto"
        verbose_name_plural = "solicitudes de producto"

    def __str__(self):
        return f"{self.codigo} · {self.nombre}"

    @property
    def por_completar(self) -> bool:
        """Aprobada y a la que Almacén aún le falta ponerle su clave o su precio."""
        p = self.producto
        return (self.estado == EstadoSolicitudProducto.APROBADA and p is not None
                and (p.codigo.startswith(PREFIJO_SOLICITUD) or p.sin_precio))  # fmt: skip


PREFIJO_SOLICITUD = "SOL-"
