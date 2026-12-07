"""El único modelo de dinero de djangoM: `Pago`, una fila por cada peso que entra o sale, y nada más.

Signo: `monto` va con signo respecto al saldo de su lado. Positivo baja lo que se debe (el cliente paga o se le paga al
proveedor); negativo lo sube (devolución, reverso de un cobro, la aplicación que consume un anticipo). Así cualquier
saldo es una sola suma, `total − Σ monto`, sin CASE por tipo que alguien pueda olvidar en un reporte. `direccion`
dice de qué lado está la fila (cobro a un cliente o pago a un proveedor) y nunca se mezclan en una suma.

Documento: `venta` (FK al pedido de la cobranza: djangom.ventas o el modelo de `destino.modelo_venta`) o la referencia genérica
`documento_tipo`/`documento_id` (los de otros módulos: compras), o ninguno (anticipo o saldo a favor del contacto).
La FK y no solo la genérica: con PROTECT una venta con cobros no se puede borrar y las consultas de la bandeja son un
JOIN. Las dos no van juntas (restricción).

Anticipo: una fila sin documento. Aplicarlo a un documento no mueve dinero: son dos filas del mismo grupo, una
negativa sin documento (tipo «aplicación») y una positiva en el documento, las dos con `en_caja=False` y `anticipo`
apuntando a la fila del anticipo. El dinero que entró o salió (la caja) es la suma de las filas con `en_caja`; el saldo
a favor del contacto, la suma de las filas sin documento; lo que queda de un anticipo, su monto más las filas sin
documento que lo consumen (`anticipo` = él: aplicaciones, devoluciones y sus reversos, y el reverso del anticipo).

Beneficiario: quien recibe o da el dinero es `contacto` (cliente o proveedor) o, solo en un pago saliente, `persona` (un
usuario del sistema: el reembolso de un gasto, el pago de una comisión). Exactamente uno (restricción). Un pago a una
persona es de tipo «directo»: no entra al reparto de documentos ni a los saldos de un contacto, sí a la caja.

Solo se inserta: ni `save()` sobre una fila existente ni `delete()`, tampoco en masa (`PagoQuerySet`). Una corrección
es un reverso, una fila nueva con el monto contrario que apunta a la original con `revierte` (OneToOne: cada fila se
revierte una sola vez). En 2romano una corrección de abono era pisada por una copia vieja; aquí no hay qué pisar.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.validators import MinValueValidator
from django.db import models, router, transaction
from django.db.models import F, Max, Q, Sum, Value
from django.db.models.functions import Greatest
from django.utils import timezone

from djangom.organizacion.mixin import PorOrganizacion
from djangom.pagos.destino import modelo_venta
from djangom.sat import FormaPago, Moneda

CERO = Decimal("0")
CENTAVO = Decimal("0.01")


class Direccion(models.TextChoices):
    COBRO = "cobro", "Cobro a cliente"
    PAGO = "pago", "Pago saliente"


class Tipo(models.TextChoices):
    ANTICIPO = "anticipo", "Anticipo"
    ABONO = "abono", "Abono"
    LIQUIDACION = "liquidacion", "Liquidación"
    APLICACION = "aplicacion", "Aplicación de anticipo"
    DEVOLUCION = "devolucion", "Devolución"
    REVERSO = "reverso", "Reverso"
    DIRECTO = "directo", "Pago a persona"

    @classmethod
    def positivos(cls) -> list[str]:
        return [cls.ANTICIPO, cls.ABONO, cls.LIQUIDACION, cls.DIRECTO]

    @classmethod
    def negativos(cls) -> list[str]:
        return [cls.APLICACION, cls.DEVOLUCION]


TONOS = {
    Tipo.ANTICIPO: "activo",
    Tipo.ABONO: "neutro",
    Tipo.LIQUIDACION: "bien",
    Tipo.APLICACION: "neutro",
    Tipo.DEVOLUCION: "aviso",
    Tipo.REVERSO: "error",
    Tipo.DIRECTO: "neutro",
}

NO_SE_EDITA = "Un pago no se edita: una corrección es un reverso (servicios.revertir)."
NO_SE_BORRA = "Un pago no se borra: una corrección es un reverso (servicios.revertir)."


class PagoQuerySet(models.QuerySet):
    """Ni en masa se reescribe ni se borra."""

    def update(self, **kwargs):
        raise TypeError(NO_SE_EDITA)

    def bulk_create(self, objs, *args, **kwargs):
        using = self._db or router.db_for_write(self.model)
        with transaction.atomic(using=using):
            creados = super().bulk_create(objs, *args, **kwargs)
            recalcular_acumulados({p.venta_id for p in creados if p.venta_id is not None}, using=using)
        return creados

    def delete(self):
        raise TypeError(NO_SE_BORRA)

    def caja(self):
        """Las filas que movieron dinero: sin las parejas que aplican un anticipo."""
        return self.filter(en_caja=True)

    def sin_documento(self):
        return self.filter(venta__isnull=True, documento_tipo__isnull=True)


class Pago(PorOrganizacion, models.Model):
    """Una fila de dinero. Un recibo son las filas de un mismo `grupo` (un cobro repartido en varios documentos), con un
    solo folio de la serie de su dirección. El grupo es también la llave de idempotencia: reenviar el mismo formulario
    (doble clic) devuelve el recibo ya hecho en vez de cobrar dos veces."""

    folio = models.CharField("folio del recibo", max_length=40, editable=False, db_index=True)
    grupo = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)
    direccion = models.CharField("dirección", max_length=6, choices=Direccion.choices)
    tipo = models.CharField(max_length=12, choices=Tipo.choices)
    contacto = models.ForeignKey(
        "djangom_contactos.Contacto", null=True, blank=True, on_delete=models.PROTECT, related_name="pagos",
        verbose_name="contacto",
    )  # fmt: skip
    persona = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="pagos_recibidos",
        verbose_name="persona beneficiaria",
    )  # fmt: skip
    venta = models.ForeignKey(modelo_venta(), null=True, blank=True, on_delete=models.PROTECT, related_name="pagos")
    documento_tipo = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        verbose_name="tipo de documento",
    )  # fmt: skip
    documento_id = models.CharField("documento", max_length=64, blank=True)
    documento = GenericForeignKey("documento_tipo", "documento_id")
    # El folio del documento como estaba al pagar: el recibo lo nombra aunque el documento cambie o no exista.
    documento_texto = models.CharField("documento", max_length=200, blank=True)
    monto = models.DecimalField(max_digits=14, decimal_places=2)
    moneda = models.CharField(max_length=3, choices=Moneda.choices, default=Moneda.MXN)
    tipo_cambio = models.DecimalField(
        "tipo de cambio", max_digits=14, decimal_places=6, default=Decimal("1"), validators=[MinValueValidator(0)]
    )
    fecha = models.DateField("fecha de pago", default=timezone.localdate, db_index=True)
    forma_pago = models.CharField("forma de pago", max_length=2, choices=FormaPago.choices, blank=True)
    referencia = models.CharField("referencia bancaria", max_length=100, blank=True)
    anticipo = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="aplicaciones", editable=False
    )
    # False solo en las dos filas que aplican un anticipo (y en sus reversos): no entró ni salió dinero.
    en_caja = models.BooleanField("movió dinero", default=True, editable=False)
    revierte = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reverso", editable=False
    )
    notas = models.TextField(blank=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    creado = models.DateTimeField(auto_now_add=True)

    objects = PagoQuerySet.as_manager()

    class Meta:
        ordering = ["fecha", "pk"]
        verbose_name = "pago"
        verbose_name_plural = "pagos"
        indexes = [
            models.Index(fields=["contacto", "direccion", "fecha"], name="dm_pago_contacto"),
            # Lo pagado de un documento a una fecha (la subconsulta de saldos.anotados): documento y luego fecha.
            models.Index(fields=["documento_tipo", "documento_id", "fecha"], name="dm_pago_documento_fecha"),
            models.Index(fields=["venta", "fecha"], name="dm_pago_venta_fecha"),
            models.Index(fields=["direccion", "fecha"], name="dm_pago_direccion_fecha"),
            models.Index(fields=["persona", "fecha"], name="dm_pago_persona_fecha"),
        ]
        constraints = [
            models.CheckConstraint(condition=~Q(monto=0), name="dm_pago_monto_no_cero"),
            models.CheckConstraint(condition=Q(tipo_cambio__gt=0), name="dm_pago_tipo_cambio_positivo"),
            models.CheckConstraint(
                condition=(
                    Q(tipo__in=Tipo.positivos(), monto__gt=0)
                    | Q(tipo__in=Tipo.negativos(), monto__lt=0)
                    | Q(tipo=Tipo.REVERSO, revierte__isnull=False)
                ),
                name="dm_pago_signo_del_tipo",
            ),  # fmt: skip
            models.CheckConstraint(
                condition=Q(venta__isnull=True) | Q(documento_tipo__isnull=True), name="dm_pago_un_documento"
            ),
            models.CheckConstraint(
                condition=(
                    (~Q(tipo=Tipo.APLICACION) | Q(en_caja=False, anticipo__isnull=False))
                    & (~Q(tipo__in=[Tipo.ANTICIPO, Tipo.DEVOLUCION]) | Q(en_caja=True))
                ),
                name="dm_pago_caja_del_tipo",
            ),  # fmt: skip
            # El anticipo y su aplicación no llevan documento; el abono y la liquidación sí.
            models.CheckConstraint(
                condition=(
                    ~Q(tipo__in=[Tipo.ANTICIPO, Tipo.APLICACION]) | Q(venta__isnull=True, documento_tipo__isnull=True)
                ),
                name="dm_pago_anticipo_sin_documento",
            ),  # fmt: skip
            models.CheckConstraint(
                condition=(
                    ~Q(tipo__in=[Tipo.ABONO, Tipo.LIQUIDACION])
                    | Q(venta__isnull=False)
                    | Q(documento_tipo__isnull=False)
                ),
                name="dm_pago_abono_con_documento",
            ),  # fmt: skip
            models.CheckConstraint(
                condition=(
                    Q(contacto__isnull=False, persona__isnull=True)
                    | Q(direccion=Direccion.PAGO, contacto__isnull=True, persona__isnull=False)
                ),
                name="dm_pago_un_beneficiario",
            ),  # fmt: skip
            models.CheckConstraint(
                condition=(
                    (Q(persona__isnull=True) & ~Q(tipo=Tipo.DIRECTO))
                    | Q(persona__isnull=False, tipo__in=[Tipo.DIRECTO, Tipo.REVERSO])
                ),
                name="dm_pago_directo_a_persona",
            ),  # fmt: skip
        ]

    def __str__(self) -> str:
        return f"{self.folio} · {self.get_tipo_display()} {self.monto:,.2f} {self.moneda}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError(NO_SE_EDITA)
        using = kwargs.get("using") or router.db_for_write(Pago, instance=self)
        with transaction.atomic(using=using):
            super().save(*args, **kwargs)
            if self.venta_id is not None and self.direccion == Direccion.COBRO:
                _sumar_al_acumulado(self, using)

    def delete(self, *args, **kwargs):
        raise TypeError(NO_SE_BORRA)

    @property
    def tono(self) -> str:
        return TONOS.get(self.tipo, "neutro")

    @property
    def tiene_documento(self) -> bool:
        return self.venta_id is not None or self.documento_tipo_id is not None

    @property
    def beneficiario_nombre(self) -> str:
        if self.contacto_id is not None:
            return self.contacto.nombre
        return self.persona.get_full_name() or self.persona.get_username()

    @property
    def revertido(self) -> bool:
        try:
            return self.reverso is not None
        except Pago.reverso.RelatedObjectDoesNotExist:
            return False


class AcumuladoVenta(models.Model):
    """Lo cobrado de una venta (Σ monto de sus pagos de cobro) y la fecha del último, para que saldos no sume los pagos
    de cada venta en cada consulta. Lo mantienen Pago.save y bulk_create: un pago no se edita ni se borra, así que
    solo se suma. Lo leen solo las cuentas a una fecha `al` ≥ `hasta`; antes de eso, saldos suma los pagos (Fuente.acumulado).

    Banco de carga, 2026-10-31: la bandeja sumaba los pagos de las 22 mil ventas abiertas por subconsulta en cada una
    de sus tres consultas (200 ms en local, p50 6.7 s en el VPS)."""

    venta = models.OneToOneField(
        modelo_venta(), primary_key=True, on_delete=models.CASCADE, related_name="acumulado_cobros"
    )
    cobrado = models.DecimalField(max_digits=18, decimal_places=2, default=CERO)
    hasta = models.DateField("fecha del último pago")

    class Meta:
        verbose_name = "acumulado de cobros de una venta"
        verbose_name_plural = "acumulados de cobros de ventas"

    def __str__(self) -> str:
        return f"Cobrado {self.cobrado:,.2f} de la venta {self.venta_id} al {self.hasta:%d/%m/%Y}"


def _sumar_al_acumulado(pago: Pago, using: str) -> None:
    # Crear vacío y luego sumar con F(): dos pagos simultáneos de la misma venta no se pisan (el UPDATE bloquea la fila).
    monto = Decimal(str(pago.monto))
    fecha = pago.fecha if not isinstance(pago.fecha, str) else date.fromisoformat(pago.fecha)
    if isinstance(fecha, datetime):
        fecha = fecha.date()
    AcumuladoVenta.objects.using(using).bulk_create(
        [AcumuladoVenta(venta_id=pago.venta_id, cobrado=CERO, hasta=fecha)], ignore_conflicts=True
    )
    sumadas = (
        AcumuladoVenta.objects.using(using)
        .filter(venta_id=pago.venta_id)
        .update(cobrado=F("cobrado") + monto, hasta=Greatest("hasta", Value(fecha)))
    )
    if sumadas != 1:
        # La fila existe pero esta transacción no la ve (REPEATABLE READ con otra que la creó después): se rehace desde
        # la tabla de pagos en vez de perder el cobro en silencio (consejo 2026-10-31).
        recalcular_acumulados({pago.venta_id}, using=using)


def recalcular_acumulados(ventas=None, using: str = "default") -> None:
    """Rehace desde la tabla de pagos el acumulado de esas ventas (pks), o de todas si no se dan. Lo usa bulk_create, la
    migración que lo crea y el comando `recalcular_acumulados`; también sirve para reparar si alguien escribió pagos
    por SQL.

    Consejo 2026-10-31: el upsert sin candado pisaba un Pago.save simultáneo (que suma con UPDATE F()). Ahora va por
    lotes de 500 ventas y cada lote, en su transacción, crea las filas que falten y las bloquea, luego suma los pagos y
    luego escribe: un cobro que llega mientras tanto espera al candado y suma sobre lo rehecho, o ya estaba confirmado
    y entra en la suma. Seguro de correr con cobros en curso."""
    pagos = Pago.objects.using(using).filter(direccion=Direccion.COBRO, venta__isnull=False).order_by()
    if ventas is None:
        ventas = pagos.values_list("venta_id", flat=True).distinct()
    ventas = sorted(ventas)  # en orden: dos recálculos simultáneos toman los candados igual y no se interbloquean
    for i in range(0, len(ventas), 500):
        lote = ventas[i : i + 500]
        with transaction.atomic(using=using):
            # Primero la fila de cada venta, aunque falte (el caso tras desplegar la 0003): sin fila no había qué bloquear
            # y un cobro entre la suma y el upsert se perdía (consejo 2026-10-31). La fila nueva queda tomada por esta
            # transacción hasta el commit, así que el Pago.save simultáneo espera y suma encima.
            AcumuladoVenta.objects.using(using).bulk_create(
                [AcumuladoVenta(venta_id=v, cobrado=CERO, hasta=date.min) for v in lote], ignore_conflicts=True
            )
            list(AcumuladoVenta.objects.using(using).select_for_update().filter(venta_id__in=lote).order_by("venta_id"))
            filas = pagos.filter(venta_id__in=lote).values("venta_id").annotate(c=Sum("monto"), h=Max("fecha"))
            AcumuladoVenta.objects.using(using).bulk_create(
                [AcumuladoVenta(venta_id=f["venta_id"], cobrado=f["c"], hasta=f["h"]) for f in filas],
                batch_size=1000, update_conflicts=True, unique_fields=["venta"], update_fields=["cobrado", "hasta"],
            )  # fmt: skip
