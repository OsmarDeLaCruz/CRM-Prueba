"""Decide si un trabajo corre aquí mismo o va a Procrastinate."""

import logging

from django.db import connection

from djangom.conf import ajuste

log = logging.getLogger(__name__)


def en_linea() -> bool:
    valor = ajuste("BANDEJA_EN_LINEA", None)
    return connection.vendor != "postgresql" if valor is None else bool(valor)


def despachar(encolar, *args, en_el_momento) -> None:
    """`encolar(*args)` con la cola, o `en_el_momento()` en línea. Si encolar falla corre en el momento: un mensaje del
    cliente no espera a que vuelva la cola."""
    if not en_linea():
        try:
            encolar(*args)
            return
        except Exception:
            log.exception("No se pudo encolar %s%s; corre en línea", encolar.__name__, args)
    en_el_momento()
