"""Candados de fila para servicios: `bloquear(qs)` en vez de `qs.select_for_update()`.

    from djangom.candados import bloquear

    venta = bloquear(Venta.objects.select_related("cliente")).get(pk=venta.pk)

Aplica `select_for_update(of=("self",))`: bloquea solo las filas del modelo de `qs`, no las de su `select_related`.
Sin `of`, Postgres rechaza el FOR UPDATE si el `select_related` sigue una FK nula («FOR UPDATE cannot be applied to
the nullable side of an outer join»), y con una FK obligatoria bloquea de paso la fila relacionada, que abre esperas
y candados cruzados que nadie pidió. SQLite ignora los dos casos, por eso la suite local salía verde (djangoM
`aplicar_anticipo`, coebsa, Creativo). En bases sin `FOR UPDATE OF` (MySQL) cae a `select_for_update()` simple.
La regla la vigila tests/test_candados.py; ver docs/dominio.md «Escritura».
"""

from django.db import connections
from django.db.models import QuerySet


def bloquear(qs: QuerySet, *tambien: str, **opciones) -> QuerySet:
    """`qs` con FOR UPDATE solo sobre su modelo y las relaciones nombradas en `tambien` (deben ir en su
    `select_related` y ser FK obligatorias); `opciones` (nowait, skip_locked, no_key) pasan a select_for_update.
    `tambien` es para cuando la fila relacionada es la que serializa: hermanos que se reordenan bajo un mismo
    padre, o una identidad compartida que se valida antes de escribir."""
    if connections[qs.db].features.has_select_for_update_of:
        return qs.select_for_update(of=("self", *tambien), **opciones)
    return qs.select_for_update(**opciones)
