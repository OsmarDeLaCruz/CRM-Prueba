"""Un CFDI se cuenta una sola vez: el mismo UUID no vive en dos módulos a la vez (un gasto y una factura de proveedor).

Cada módulo que guarda UUID se registra en su ready(), así que ninguno importa al otro y cada uno funciona sin el otro:

    uuid_fiscal.registrar("gastos", vivos=lambda: Gasto.objects.exclude(estado="cancelado"), describir=lambda g: g.folio)

y antes de guardar un UUID nuevo, dentro de su transacción:

    uuid_fiscal.exigir_libre(uuid, organizacion, modulo="gastos", using=alias)

`vivos` deja fuera lo cancelado; lo borrado ya no está. Así un documento cancelado o borrado libera el UUID.

Ámbito: la organización del documento, más lo que no tiene ninguna, como en `de_organizacion`. Lo sin organización entra
porque `asignar_huerfanos` puede ponerlo después en cualquiera; por lo mismo, un documento sin organización se revisa contra
todas, no contra la activa. El error dice dónde está el otro documento solo si comparten organización (o ninguno tiene):
de otra organización no se dice ni folio ni módulo. Cada módulo conserva además su propia regla dentro de su tabla.
`en_choque_al_asignar` le dice a `asignar_huerfanos` qué documentos no puede pasar a una organización sin repetir ahí un UUID.

Carrera: no hay índice único entre dos tablas. En Postgres, `pg_advisory_xact_lock` por UUID forma a las dos altas hasta
que la primera termina su transacción, y en READ COMMITTED (el default de Django) la segunda ya ve lo que la primera
guardó. SQLite serializa con `transaction_mode` IMMEDIATE, que ya pide djangom.folios. En otro motor no hay candado.
`en_choque_al_asignar` no lo toma: mientras un huérfano está vivo, toda alta con su UUID choca con él en cualquier
organización (lo sin organización ocupa en todas), así que entre la foto y el `update` de `asignar_huerfanos` nadie puede
poner ese UUID en la organización destino; y un huérfano nuevo que se cuele lo revisó su alta contra todas.

shortcut: `iexact` no usa índice, para encontrar también lo guardado en minúsculas; basta para cientos de miles de filas por
organización. Mejorarlo con un índice sobre UPPER(uuid) si un CRM lo rebasa.
"""

import hashlib
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import connections
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.db.models.functions import Upper

from djangom.organizacion.activa import de_organizacion


@dataclass(frozen=True)
class _Registro:
    vivos: Callable[[], QuerySet]
    describir: Callable[[object], str]


_REGISTROS: dict[str, _Registro] = {}


def registrar(modulo: str, vivos: Callable[[], QuerySet], describir: Callable[[object], str]) -> None:
    """En el ready() del módulo. `vivos` da los documentos que ocupan su UUID, con campos `uuid` y `organizacion`;
    `describir` dice cuál es uno, para el mensaje de error."""
    _REGISTROS[modulo] = _Registro(vivos, describir)


def normalizar(uuid: str | None) -> str:
    return (uuid or "").strip().upper()


def _formar(uuid: str, using: str) -> None:
    conexion = connections[using]
    if not conexion.in_atomic_block:
        raise RuntimeError("uuid_fiscal.exigir_libre va dentro de la transacción que guarda el documento.")
    if conexion.vendor != "postgresql":
        return
    resumen = hashlib.blake2b(f"djangom.uuid_fiscal:{uuid}".encode(), digest_size=8).digest()
    with conexion.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [int.from_bytes(resumen, "big", signed=True)])


def _mensaje(uuid: str, registro: _Registro, documento, organizacion) -> str:
    propia = getattr(organizacion, "pk", organizacion)
    if getattr(documento, "organizacion_id", None) in (None, propia):
        return (f"El CFDI {uuid} ya está registrado en {registro.describir(documento)}: se contaría dos veces. "
                "Cancela ese registro para usarlo aquí.")  # fmt: skip
    return f"El CFDI {uuid} ya está registrado en otra organización: se contaría dos veces."


def exigir_libre(uuid: str | None, organizacion, *, modulo: str, using: str) -> None:
    """ValidationError en `uuid` si está vivo en otro módulo registrado. `organizacion`: instancia, pk o None (sin ella se
    revisan todas). Solo al poner un UUID nuevo en un documento: lo que ya estaba repetido antes de esta regla se sigue
    pudiendo editar."""
    uuid = normalizar(uuid)
    otros = {nombre: r for nombre, r in _REGISTROS.items() if nombre != modulo}
    if not uuid or not otros:
        return
    _formar(uuid, using)
    for registro in otros.values():
        iguales = registro.vivos().using(using).filter(uuid__iexact=uuid)
        if organizacion is not None:
            iguales = de_organizacion(iguales, organizacion)
        documento = iguales.order_by("pk").first()
        if documento is not None:
            raise ValidationError({"uuid": _mensaje(uuid, registro, documento, organizacion)})


def en_choque_al_asignar(organizacion, *, using: str) -> dict[str, set[int]]:
    """{label del modelo: pks} de los documentos vivos sin organización cuyo UUID, sin distinguir mayúsculas, ya vive en
    otro documento de `organizacion` o sin organización (que pasaría con ellos), de cualquier módulo, el suyo incluido:
    asignarlos dejaría el CFDI contado dos veces en una misma organización. Dos huérfanos iguales se omiten los dos."""
    choques: dict[str, set[int]] = defaultdict(set)
    for nombre, registro in _REGISTROS.items():
        huerfanos = registro.vivos().using(using).filter(organizacion__isnull=True).exclude(uuid="")
        huerfanos = huerfanos.annotate(u=Upper("uuid"))
        for otro_nombre, otro in _REGISTROS.items():
            destino = otro.vivos().using(using).filter(Q(organizacion=organizacion) | Q(organizacion__isnull=True))
            iguales = destino.annotate(u=Upper("uuid")).filter(u=OuterRef("u"))
            if otro_nombre == nombre:
                iguales = iguales.exclude(pk=OuterRef("pk"))
            pks = huerfanos.filter(Exists(iguales)).values_list("pk", flat=True)
            choques[huerfanos.model._meta.label_lower].update(pks)
    return {label: pks for label, pks in choques.items() if pks}
