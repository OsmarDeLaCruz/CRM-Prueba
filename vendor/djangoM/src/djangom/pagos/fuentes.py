"""De qué documentos sale lo que se cobra o se paga: una `Fuente` por modelo de documento.

pagos no sabe qué es un pedido ni una compra: cada módulo dice, por su fuente, quién debe, cuánto se cobra a una fecha,
cuándo vence y cómo se nombra. Las ventas se registran solas si djangom.ventas está instalado; compras y cualquier
modelo del CRM, con `registrar_fuente` en su ready(). Las filas del pedido de `destino.modelo_venta` van por la FK
`Pago.venta` (`campo_pago="venta"`); las de cualquier otro documento, por la referencia genérica.

Vencimiento de una venta: la fecha en que se volvió pedido (`aceptada_el`, en la zona local) más sus `dias_credito`.
Se cuenta desde el pedido y no desde `fecha` (la de la cotización): una cotización aceptada dos semanas después no
nace con dos semanas de atraso. Contado (0 días) vence el mismo día del pedido.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.db.models import Case, DateField, F, Q, QuerySet, When
from django.db.models.functions import TruncDate
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .models import CERO, Direccion


@dataclass(frozen=True)
class Fuente:
    """Cómo se cobra un modelo de documento.

    - `contacto`: nombre del campo FK al contacto que debe (o a quien se le debe).
    - `abiertos(qs)`: los documentos que pueden tener saldo (para la venta: los pedidos y los cancelados).
    - `fecha(doc)`: el día en que el documento se volvió exigible (el cargo del estado de cuenta), o None.
    - `cancelado(doc)`: el día en que dejó de serlo, o None.
    - `dias_credito(doc)`: días entre `fecha` y el vencimiento.
    - `titulo(doc)` y `url(doc)`: cómo se nombra y a dónde lleva.
    - `busqueda` y `vendedor`: los campos que usan la búsqueda y el filtro por vendedor de la bandeja; la búsqueda, de
      preferencia por columnas texto.CampoBusqueda («busqueda», «cliente__busqueda_fiscal»), que no se recalculan por fila.
    - `fecha_sql`, `cancelado_sql` y `vence_sql`: `fecha`, `cancelado` y `vencimiento` como expresiones del ORM (fecha
      o NULL), para que la bandeja, la antigüedad y los saldos filtren, ordenen, paginen y sumen en la base. Tienen que
      dar lo mismo que sus pares en Python (las pruebas lo comparan). Sin ellas la fuente se lee entera en Python.
    - `exigible(doc, al)` y `exigible_sql(al)`: lo que el documento exige a una fecha, si no es su `total` (una venta con
      notas de crédito). Tienen que dar lo mismo. `acreditaciones(contacto, moneda, desde, hasta)`: lo que el estado de
      cuenta muestra como abono por eso, [(fecha, concepto, documento, monto, url)]. Tiene que aceptar `usuario=` (quien
      consulta; None como servicio) y dejar fuera lo de documentos que no ve: sin él, check djangom_pagos.E002.
    - `acumulado`: la relación desde el documento a una fila con `cobrado` (Σ monto de sus pagos de la dirección de la
      fuente) y `hasta` (fecha del último), que pagos mantiene (models.AcumuladoVenta); con ella las cuentas a una fecha
      ≥ `hasta` no suman los pagos por fila. Vacía: siempre se suman.
    """

    modelo: type
    direccion: str
    contacto: str
    abiertos: Callable[[QuerySet], QuerySet]
    fecha: Callable[[object], date | None]
    cancelado: Callable[[object], date | None]
    dias_credito: Callable[[object], int]
    titulo: Callable[[object], str]
    url: Callable[[object], str] = lambda doc: ""
    campo_pago: str = ""
    busqueda: tuple[str, ...] = ()
    vendedor: str = ""
    fecha_sql: Any = None
    cancelado_sql: Any = None
    vence_sql: Any = None
    acumulado: str = ""
    exigible: Callable[[object, date], Decimal] | None = None
    exigible_sql: Callable[[date], Any] | None = None
    acreditaciones: Callable[..., list] | None = None

    @property
    def en_sql(self) -> bool:
        # Un `exigible` sin su versión en SQL no se puede sumar en la base: daría el total donde Python da otra cosa.
        en_python = self.exigible is not None and self.exigible_sql is None
        return self.fecha_sql is not None and self.vence_sql is not None and not en_python

    def cobrable(self, doc, al: date | None = None) -> Decimal:
        """Lo que el documento exige a la fecha `al` (hoy si no se da): su total desde que se volvió exigible y hasta
        que se canceló; cero antes y después."""
        al = al or timezone.localdate()
        inicio, fin = self.fecha(doc), self.cancelado(doc)
        if inicio is None or inicio > al or (fin is not None and fin <= al):
            return CERO
        return self.exigible(doc, al) if self.exigible is not None else doc.total

    def vencimiento(self, doc) -> date | None:
        inicio = self.fecha(doc)
        return None if inicio is None else inicio + timedelta(days=self.dias_credito(doc) or 0)

    def filtro(self, pks) -> Q:
        """Las filas de Pago de estos documentos."""
        if self.campo_pago:
            return Q(**{f"{self.campo_pago}__in": list(pks)})
        tipo = ContentType.objects.get_for_model(self.modelo)
        return Q(documento_tipo=tipo, documento_id__in=[str(pk) for pk in pks])

    def clave_de(self, pago) -> str:
        """El pk (como texto) del documento de esta fuente al que va la fila."""
        if self.campo_pago:
            return str(getattr(pago, f"{self.campo_pago}_id"))
        return pago.documento_id

    def asignar(self, datos: dict, doc) -> None:
        """Los campos de Pago que apuntan a `doc`."""
        if self.campo_pago:
            datos[self.campo_pago] = doc
        else:
            datos["documento_tipo"] = ContentType.objects.get_for_model(self.modelo)
            datos["documento_id"] = str(doc.pk)
        datos["documento_texto"] = self.titulo(doc)[:200]

    def contacto_de(self, doc):
        return getattr(doc, self.contacto)

    def contacto_id_de(self, doc):
        return getattr(doc, f"{self.contacto}_id")


_fuentes: dict[str, Fuente] = {}


def _llave(modelo) -> str:
    return modelo._meta.label_lower


def registrar_fuente(fuente: Fuente) -> Fuente:
    """Registra (o reemplaza) la fuente de su modelo."""
    if fuente.direccion not in Direccion.values:
        raise ValueError(f"Dirección desconocida: {fuente.direccion!r}.")
    _fuentes[_llave(fuente.modelo)] = fuente
    return fuente


def quitar_fuente(modelo) -> None:
    _fuentes.pop(_llave(modelo), None)


def fuentes(direccion: str | None = None) -> list[Fuente]:
    return [f for f in _fuentes.values() if direccion is None or f.direccion == direccion]


def fuente_de(doc) -> Fuente:
    fuente = _fuentes.get(_llave(type(doc)))
    if fuente is None:
        raise LookupError(f"{type(doc).__name__} no está registrado como documento de pagos (registrar_fuente).")
    return fuente


def ref_de(doc) -> str:
    """El documento como lo nombran las acciones: «djangom_ventas.venta:7» (modelo y pk), sin ambigüedad entre fuentes."""
    return f"{_llave(type(doc))}:{doc.pk}"


def fuente_de_ref(ref: str) -> tuple[Fuente, str] | None:
    """(fuente, pk) de una referencia de `ref_de`; None si su modelo no es un documento de pagos."""
    llave, _, pk = ref.partition(":")
    fuente = _fuentes.get(llave)
    return None if fuente is None or not pk else (fuente, pk)


def fuente_del_pago(pago) -> Fuente | None:
    if pago.venta_id is not None:
        return _fuentes.get(_llave(type(pago)._meta.get_field("venta").related_model))
    if pago.documento_tipo_id is not None:
        # get_for_id va a la caché de ContentType: sin ella, una consulta por fila en las listas de pagos.
        tipo = ContentType.objects.get_for_id(pago.documento_tipo_id)
        return _fuentes.get(tipo.app_label + "." + tipo.model)
    return None


def documento_del_pago(pago):
    return pago.venta if pago.venta_id is not None else pago.documento


def cancelado_el_sql(estado_cancelado: str, campo: str = "cancelada_el"):
    """El día local de `campo` si el documento está en `estado_cancelado`; si no, NULL (el `cancelado` de la fuente)."""
    return Case(When(estado=estado_cancelado, then=TruncDate(campo)), default=None, output_field=DateField())


# --- Ventas ------------------------------------------------------------------------------------------------------


def _local(momento) -> date | None:
    return None if momento is None else timezone.localdate(momento)


def _url_venta(venta) -> str:
    try:
        return reverse("djangom_ventas:detalle", args=[venta.pk])
    except NoReverseMatch:
        return ""


def fuente_ventas() -> Fuente:
    from djangom.ventas import notas
    from djangom.ventas.models import Estado, Venta

    def acreditaciones(contacto, moneda, desde, hasta, usuario=None):
        return [
            (n.fecha, f"Nota de crédito {n.folio}", str(n.venta), n.total, _url_venta(n.venta))
            for n in notas.de_contacto(contacto, moneda, desde, hasta, usuario=usuario)
        ]

    return Fuente(
        modelo=Venta,
        direccion=Direccion.COBRO,
        contacto="cliente",
        abiertos=lambda qs: qs.filter(aceptada_el__isnull=False),
        fecha=lambda v: _local(v.aceptada_el),
        cancelado=lambda v: _local(v.cancelada_el) if v.estado == Estado.CANCELADA else None,
        dias_credito=lambda v: v.dias_credito,
        titulo=lambda v: f"Pedido {v.folio_pedido}" if v.folio_pedido else f"Cotización {v.folio}",
        url=_url_venta,
        campo_pago="venta",
        busqueda=("busqueda", "cliente__busqueda_fiscal"),  # sin correo ni razón social (consejo 2026-10-31)
        vendedor="vendedor",
        # Las columnas guardadas de la venta (Venta.dia_pedido y Venta.vence), no la conversión de zona por fila.
        fecha_sql=F("dia_pedido"),
        cancelado_sql=cancelado_el_sql(Estado.CANCELADA),
        vence_sql=F("vence"),
        acumulado="acumulado_cobros",
        exigible=notas.exigible,
        exigible_sql=notas.exigible_sql,
        acreditaciones=acreditaciones,
    )
