"""Modelos de djangom.inventario: almacenes, el libro de movimientos (kardex), el saldo por producto y almacén, las
reservas y el conteo físico.

El libro (`Movimiento`) solo se agrega: un movimiento nunca se edita ni se borra, y una corrección es un renglón nuevo
de reverso (`revierte`). Es la lección de los POS de Hatch: «otro dispositivo con copia vieja lo revierte» no pasa si
nadie actualiza un renglón que otro pudo haber leído. `Existencia` es el saldo materializado de ese libro y solo cambia
en la transacción que inserta el movimiento (`servicios`); `servicios.recalcular_existencias` lo comprueba.
"""

from decimal import Decimal

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import Q
from django.utils import timezone

from djangom.catalogo.models import Producto

DECIMALES = 4
# Cantidades y costos unitarios a 4 decimales (docs/dominio.md): 0.0125 kg, $0.9358 la pieza de un millar.
CANTIDAD = {"max_digits": 14, "decimal_places": DECIMALES}
CERO = Decimal("0")


class Almacen(models.Model):
    """Un lugar donde hay existencias: bodega, tienda, camioneta. Uno es el almacén por defecto, el que usan ventas y
    compras cuando no dicen otro. No se borra: se desactiva (ya no recibe entradas, pero su historia sigue)."""

    nombre = models.CharField(max_length=120, unique=True)
    clave = models.CharField(max_length=20, unique=True, help_text="Corta, para el Excel y los reportes: «CEN», «T1».")
    activo = models.BooleanField(default=True)
    por_defecto = models.BooleanField("almacén por defecto", default=False)
    notas = models.TextField(blank=True)
    extra = models.JSONField(default=dict, blank=True)
    creado = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["-por_defecto", "nombre"]
        verbose_name = "almacén"
        verbose_name_plural = "almacenes"
        constraints = [
            models.UniqueConstraint(fields=["por_defecto"], condition=Q(por_defecto=True), name="dm_inventario_un_almacen_por_defecto"),
            models.CheckConstraint(condition=~Q(por_defecto=True, activo=False), name="dm_inventario_defecto_activo"),
        ]  # fmt: skip

    def __str__(self) -> str:
        return self.nombre


class Tipo(models.TextChoices):
    ENTRADA = "entrada", "Entrada"
    SALIDA = "salida", "Salida"
    AJUSTE = "ajuste", "Ajuste"
    TRASPASO = "traspaso", "Traspaso"


class LibroQuerySet(models.QuerySet):
    """El libro no se reescribe ni en masa."""

    def update(self, **kwargs):
        raise TypeError(
            "Los movimientos de inventario no se editan: una corrección es un reverso (servicios.revertir)."
        )

    def delete(self):
        raise TypeError(
            "Los movimientos de inventario no se borran: una corrección es un reverso (servicios.revertir)."
        )


class Referencia(models.Model):
    """El documento que origina un registro (un pedido, una compra, un conteo), por GenericFK con object_id de texto
    para que quepa una pk entera o UUID, como djangom.auditoria. `referencia_texto` lo nombra aunque ya no exista."""

    referencia_tipo = models.ForeignKey(
        ContentType, null=True, blank=True, on_delete=models.PROTECT, related_name="+", verbose_name="tipo de documento"
    )
    referencia_id = models.CharField("documento", max_length=64, blank=True)
    referencia = GenericForeignKey("referencia_tipo", "referencia_id")
    referencia_texto = models.CharField("documento", max_length=200, blank=True)

    class Meta:
        abstract = True


class Movimiento(Referencia):
    """Un renglón del kardex: `cantidad` (siempre positiva) sale de `origen` y entra a `destino` al `costo_unitario`.

    entrada: solo destino. salida: solo origen. traspaso: los dos, distintos. ajuste: uno de los dos (destino suma,
    origen resta). Un reverso es un movimiento del mismo tipo con origen y destino cambiados, al mismo costo, que
    apunta al original con `revierte`; cada movimiento se revierte una sola vez y un reverso no se revierte.

    El orden del libro es el de inserción (pk): en ese orden se calculó el costo promedio, y `fecha` es la de la
    captura (no se registran movimientos con fecha atrasada: cambiarían el costo de salidas ya hechas).
    """

    folio = models.CharField(max_length=40, unique=True, editable=False)
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    producto = models.ForeignKey(
        Producto,
        on_delete=models.PROTECT,
        related_name="movimientos_inventario",
        limit_choices_to={"inventariable": True},
    )
    origen = models.ForeignKey(
        Almacen, null=True, blank=True, on_delete=models.PROTECT, related_name="salidas", verbose_name="sale de"
    )
    destino = models.ForeignKey(
        Almacen, null=True, blank=True, on_delete=models.PROTECT, related_name="entradas", verbose_name="entra a"
    )
    cantidad = models.DecimalField(**CANTIDAD)
    costo_unitario = models.DecimalField("costo unitario", **CANTIDAD)
    fecha = models.DateTimeField(default=timezone.now, editable=False)
    motivo = models.CharField(max_length=200, blank=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    revierte = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reverso", editable=False
    )

    objects = LibroQuerySet.as_manager()

    class Meta:
        ordering = ["pk"]
        verbose_name = "movimiento de inventario"
        verbose_name_plural = "movimientos de inventario"
        indexes = [
            models.Index(fields=["producto", "fecha"], name="dm_inventario_mov_producto"),
            models.Index(fields=["referencia_tipo", "referencia_id"], name="dm_inventario_mov_referencia"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="dm_inventario_mov_cantidad_positiva"),
            models.CheckConstraint(condition=Q(costo_unitario__gte=0), name="dm_inventario_mov_costo_no_negativo"),
            # El reverso de una entrada sale (solo origen) y el de una salida entra (solo destino).
            models.CheckConstraint(
                condition=(
                    Q(tipo="entrada", revierte__isnull=True, origen__isnull=True, destino__isnull=False)
                    | Q(tipo="entrada", revierte__isnull=False, origen__isnull=False, destino__isnull=True)
                    | Q(tipo="salida", revierte__isnull=True, origen__isnull=False, destino__isnull=True)
                    | Q(tipo="salida", revierte__isnull=False, origen__isnull=True, destino__isnull=False)
                    | Q(tipo="traspaso", origen__isnull=False, destino__isnull=False)
                    | Q(tipo="ajuste", origen__isnull=True, destino__isnull=False)
                    | Q(tipo="ajuste", origen__isnull=False, destino__isnull=True)
                ),
                name="dm_inventario_mov_almacenes_del_tipo",
            ),
            models.CheckConstraint(
                condition=~Q(origen=models.F("destino")), name="dm_inventario_mov_traspaso_distinto"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.folio} · {self.get_tipo_display()} {self.cantidad.normalize():f} de {self.producto.codigo}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise TypeError(
                "Un movimiento de inventario no se edita: una corrección es un reverso (servicios.revertir)."
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Un movimiento de inventario no se borra: una corrección es un reverso (servicios.revertir).")

    @property
    def es_reverso(self) -> bool:
        return self.revierte_id is not None

    @property
    def importe(self) -> Decimal:
        """cantidad × costo unitario a centavos: lo que vale el movimiento."""
        return (self.cantidad * self.costo_unitario).quantize(Decimal("0.01"))

    def signo_en(self, almacen_id=None) -> Decimal:
        """Lo que el movimiento suma (+cantidad), resta (−cantidad) o deja igual en `almacen_id`; sin almacén, en el
        total de todos (un traspaso no cambia el total)."""
        if almacen_id is None:
            return (self.cantidad if self.destino_id else CERO) - (self.cantidad if self.origen_id else CERO)
        mas = self.cantidad if self.destino_id == almacen_id else CERO
        menos = self.cantidad if self.origen_id == almacen_id else CERO
        return mas - menos


class Existencia(models.Model):
    """Cuánto hay de un producto en un almacén, a qué costo promedio y cuánto está apartado.

    Es un saldo materializado del libro: solo lo escribe `servicios`, con la fila bloqueada (`select_for_update`) y en
    la misma transacción que inserta el movimiento o la reserva. `cantidad` puede quedar negativa solo con
    DJANGOM["INVENTARIO_PERMITIR_NEGATIVO"]. `disponible` = cantidad − reservado.
    """

    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="existencias")
    almacen = models.ForeignKey(Almacen, on_delete=models.PROTECT, related_name="existencias", verbose_name="almacén")
    cantidad = models.DecimalField(default=CERO, **CANTIDAD)
    costo_promedio = models.DecimalField("costo promedio", default=CERO, **CANTIDAD)
    reservado = models.DecimalField("apartado", default=CERO, **CANTIDAD)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["producto__codigo", "almacen__nombre"]
        constraints = [
            models.UniqueConstraint(fields=["producto", "almacen"], name="dm_inventario_una_existencia"),
            models.CheckConstraint(condition=Q(reservado__gte=0), name="dm_inventario_reservado_no_negativo"),
            models.CheckConstraint(condition=Q(costo_promedio__gte=0), name="dm_inventario_promedio_no_negativo"),
        ]

    def __str__(self) -> str:
        return f"{self.producto.codigo} en {self.almacen}: {self.cantidad.normalize():f}"

    @property
    def disponible(self) -> Decimal:
        return self.cantidad - self.reservado

    @property
    def valor(self) -> Decimal:
        return (self.cantidad * self.costo_promedio).quantize(Decimal("0.01"))


class Reserva(Referencia):
    """Piezas apartadas para un documento (un pedido): bajan lo disponible sin bajar la existencia.

    `cantidad` es lo que sigue apartado: una salida con la misma referencia lo va consumiendo y `servicios.liberar`
    la cierra. Cerrada (`activa=False`) ya no aparta nada; no se borra.
    """

    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="reservas_inventario")
    almacen = models.ForeignKey(Almacen, on_delete=models.PROTECT, related_name="reservas", verbose_name="almacén")
    cantidad = models.DecimalField(**CANTIDAD)
    activa = models.BooleanField(default=True)
    creada = models.DateTimeField(default=timezone.now, editable=False)
    cerrada = models.DateTimeField(null=True, blank=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["creada", "pk"]
        indexes = [
            models.Index(fields=["referencia_tipo", "referencia_id", "activa"], name="dm_inventario_res_referencia")
        ]
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gte=0), name="dm_inventario_reserva_no_negativa"),
            models.CheckConstraint(condition=Q(activa=False) | Q(cantidad__gt=0), name="dm_inventario_reserva_activa_con_cantidad"),
        ]  # fmt: skip

    def __str__(self) -> str:
        return f"{self.cantidad.normalize():f} de {self.producto.codigo} para {self.referencia_texto}"


class EstadoConteo(models.TextChoices):
    ABIERTO = "abierto", "Abierto"
    APLICADO = "aplicado", "Aplicado"
    CANCELADO = "cancelado", "Cancelado"


class Conteo(models.Model):
    """Toma física de un almacén. Al crearse congela la existencia del sistema de cada producto (`sistema` de cada
    partida); al aplicarse, cada partida contada con diferencia genera un ajuste de (contado − sistema). Así lo que se
    vendió mientras se contaba no se pierde: el ajuste corrige solo lo que el conteo encontró distinto."""

    folio = models.CharField(max_length=40, unique=True, editable=False)
    almacen = models.ForeignKey(Almacen, on_delete=models.PROTECT, related_name="conteos", verbose_name="almacén")
    estado = models.CharField(max_length=10, choices=EstadoConteo.choices, default=EstadoConteo.ABIERTO)
    notas = models.TextField(blank=True)
    creado = models.DateTimeField(default=timezone.now, editable=False)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    cerrado = models.DateTimeField(null=True, blank=True)
    cerrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["-creado", "-pk"]

    def __str__(self) -> str:
        return f"Conteo {self.folio}"

    @property
    def abierto(self) -> bool:
        return self.estado == EstadoConteo.ABIERTO


class ConteoPartida(models.Model):
    """Un producto del conteo: lo que decía el sistema al empezar y lo que se contó (vacío: todavía no se cuenta, y
    al aplicar no se toca)."""

    conteo = models.ForeignKey(Conteo, on_delete=models.CASCADE, related_name="partidas")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="partidas_conteo")
    sistema = models.DecimalField(**CANTIDAD)
    contado = models.DecimalField(null=True, blank=True, **CANTIDAD)

    class Meta:
        ordering = ["producto__codigo"]
        verbose_name = "partida de conteo"
        verbose_name_plural = "partidas de conteo"
        constraints = [
            models.UniqueConstraint(fields=["conteo", "producto"], name="dm_inventario_una_partida_por_producto"),
            models.CheckConstraint(condition=Q(contado__isnull=True) | Q(contado__gte=0), name="dm_inventario_contado_no_negativo"),
        ]  # fmt: skip

    def __str__(self) -> str:
        return f"{self.conteo.folio} · {self.producto.codigo}"

    @property
    def diferencia(self) -> Decimal | None:
        return None if self.contado is None else self.contado - self.sistema
