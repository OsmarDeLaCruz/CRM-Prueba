"""API de folios: `siguiente()` da el folio de un documento nuevo y `fijar_ultimo()` respeta los folios importados.

Ver el docstring de `djangom.folios` para la regla de la transacción y el comportamiento en SQLite y Postgres.
"""

from datetime import date, datetime

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import router, transaction
from django.db.transaction import TransactionManagementError
from django.utils import timezone

from djangom.conf import ajuste

from .formato import FORMATO_POR_DEFECTO, Reinicio, validar_formato
from .models import Consecutivo, Serie

CAMPOS_DE_SERIE = frozenset({"prefijo", "formato", "relleno", "reinicio"})


class SerieDesconocida(LookupError):
    """La serie no está en la base ni en `DJANGOM["FOLIOS_SERIES"]`."""


class DatoInvalido(ValueError):
    """El último folio no es un entero de 0 en adelante. Subclase de ValueError para no romper a quien ya lo atrapaba;
    la acción declara esta, no ValueError."""


def siguiente(
    serie: str,
    *,
    fecha: date | datetime | None = None,
    prefijo: str | None = None,
    using: str | None = None,
) -> str:
    """El siguiente folio de la serie para un documento de esa `fecha` (hoy, en la zona local, si no se pasa).

    DEBE llamarse dentro de la transacción que guarda el documento: si esa transacción se revierte, el número no se
    gasta. Fuera de una transacción lanza TransactionManagementError, porque el número quedaría confirmado aunque el
    documento no se guardara (un hueco).

    `prefijo` reemplaza al de la serie en este folio: varios prefijos que comparten una sola numeración (MED-0656,
    ODO-0657…). `using` elige la base; por defecto, la de escritura del router.
    """
    db = using or router.db_for_write(Consecutivo)
    if not transaction.get_connection(db).in_atomic_block:
        raise TransactionManagementError(
            f"siguiente({serie!r}) se llama dentro de la transacción del documento (transaction.atomic); "
            "fuera de ella el número se gastaría aunque el documento no se guarde."
        )
    dia = _dia(fecha)
    with transaction.atomic(using=db):
        definicion = _serie(serie, db)
        consecutivo = _consecutivo_bloqueado(definicion, definicion.periodo_de(dia), db)
        consecutivo.ultimo += 1
        consecutivo.save(update_fields=["ultimo"])
        return definicion.formatear(consecutivo.ultimo, dia, prefijo=prefijo)


def fijar_ultimo(serie: str, numero: int, *, fecha: date | datetime | None = None, using: str | None = None) -> int:
    """Deja el último número de la serie (del periodo de `fecha`) en al menos `numero` y devuelve el que quedó.

    Para un CRM que migra con folios existentes: tras importarlos, el siguiente folio sigue después del más alto.
    Nunca baja el contador: si ya va más adelante, no lo toca (bajarlo repetiría folios ya entregados).
    """
    if isinstance(numero, bool) or not isinstance(numero, int) or numero < 0:
        raise DatoInvalido(f"El último folio tiene que ser un entero de 0 en adelante, no {numero!r}.")
    db = using or router.db_for_write(Consecutivo)
    dia = _dia(fecha)
    with transaction.atomic(using=db):
        definicion = _serie(serie, db)
        consecutivo = _consecutivo_bloqueado(definicion, definicion.periodo_de(dia), db)
        if numero > consecutivo.ultimo:
            consecutivo.ultimo = numero
            consecutivo.save(update_fields=["ultimo"])
        return consecutivo.ultimo


def _dia(fecha: date | datetime | None) -> date:
    if fecha is None:
        return timezone.localdate()
    if isinstance(fecha, datetime):
        return timezone.localdate(fecha) if timezone.is_aware(fecha) else fecha.date()
    return fecha


def _serie(clave: str, db: str) -> Serie:
    """La serie de la base; si no existe y está en el ajuste FOLIOS_SERIES, se crea con esa configuración."""
    existente = Serie.objects.using(db).filter(clave=clave).first()
    if existente is not None:
        return existente
    configuradas = ajuste("FOLIOS_SERIES", {})
    if clave not in configuradas:
        raise SerieDesconocida(f"La serie de folios «{clave}» no existe ni está en DJANGOM['FOLIOS_SERIES'].")
    config = configuradas[clave]
    sobrantes = set(config) - CAMPOS_DE_SERIE
    if sobrantes:
        raise ImproperlyConfigured(
            f"DJANGOM['FOLIOS_SERIES'][{clave!r}] trae campos desconocidos: {', '.join(sorted(sobrantes))}."
        )
    try:
        validar_formato(config.get("formato", FORMATO_POR_DEFECTO), config.get("reinicio", Reinicio.NUNCA))
    except ValidationError as error:
        raise ImproperlyConfigured(f"DJANGOM['FOLIOS_SERIES'][{clave!r}]: {' '.join(error.messages)}") from error
    # get_or_create: si otra transacción la crea al mismo tiempo, choca con la clave única y se lee la suya.
    return Serie.objects.using(db).get_or_create(clave=clave, defaults=dict(config))[0]


def _consecutivo_bloqueado(serie: Serie, periodo: str, db: str) -> Consecutivo:
    """El consecutivo del periodo con su fila bloqueada hasta el final de la transacción (Postgres).

    Si dos transacciones crean el mismo periodo a la vez, la segunda espera en la restricción única, recibe
    IntegrityError dentro del savepoint de get_or_create y vuelve a leer, ya bloqueando la fila de la primera."""
    return Consecutivo.objects.using(db).select_for_update().get_or_create(serie=serie, periodo=periodo)[0]
