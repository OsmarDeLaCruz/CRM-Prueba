"""Folios de COEBSA sobre djangom.folios: una serie por razón social y documento, con reinicio anual.

    folio(razon, "orden_trabajo")   # COE-OT-2026-0003
    folio(razon, "orden_compra")    # COE-OC-26-0003 (las órdenes de compra llevan el año en dos dígitos)
    folio_cotizacion()              # 38551 (una sola numeración para las tres razones, como el original)

Se llaman dentro de la transacción que guarda el documento (djangom.folios lo exige). La serie se crea la primera vez
que se pide; el prefijo de la razón social es único, así que dos razones nunca comparten folio.
"""

from djangom.folios.formato import Reinicio
from djangom.folios.models import Serie
from djangom.folios.servicios import fijar_ultimo, siguiente

SIGLAS = {
    "orden_trabajo": "OT",
    "levantamiento": "LV",
    "remision": "REM",
    "equipo": "EQ",
    "solicitud_compra": "SC",
    "orden_compra": "OC",
}
SERIE_COTIZACION = "coebsa-cotizacion"
# Documentos cuyo folio lleva el año en dos dígitos ({anio2}) en lugar de cuatro: solo las órdenes de compra (30 nov 2026).
ANIO_CORTO = frozenset({"orden_compra"})


def clave_serie(razon, documento: str) -> str:
    return f"{documento}-{razon.prefijo_folios}"


def folio(razon, documento: str, fecha=None) -> str:
    """El siguiente folio `<PREFIJO>-<SIGLA>-<AAAA>-<NNNN>` del documento para la razón social (el año de dos dígitos en
    las órdenes de compra: `COE-OC-26-0001`)."""
    sigla = SIGLAS[documento]
    clave = clave_serie(razon, documento)
    Serie.objects.get_or_create(
        clave=clave,
        defaults={
            "prefijo": razon.prefijo_folios,
            "formato": "{prefijo}-" + sigla + ("-{anio2}-{numero}" if documento in ANIO_CORTO else "-{anio}-{numero}"),
            "relleno": 4,
            "reinicio": Reinicio.ANUAL,
        },
    )
    return siguiente(clave, fecha=fecha)


def _serie_cotizacion() -> None:
    Serie.objects.get_or_create(
        clave=SERIE_COTIZACION, defaults={"prefijo": "", "formato": "{numero}", "relleno": 5, "reinicio": Reinicio.NUNCA}
    )


def folio_cotizacion(fecha=None) -> str:
    """El siguiente número de cotización, sin prefijo (38551). Las versiones le agregan -V2, -V3 sin gastar número."""
    _serie_cotizacion()
    return siguiente(SERIE_COTIZACION, fecha=fecha)


def continuar_cotizaciones(ultimo: int) -> int:
    """Que la numeración siga después de `ultimo` (la secuencia heredada del sistema anterior, 38xxx)."""
    _serie_cotizacion()
    return fijar_ultimo(SERIE_COTIZACION, ultimo)
