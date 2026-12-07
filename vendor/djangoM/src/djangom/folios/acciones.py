"""Acciones de folios: ver las series con su último consecutivo y fijar ese último número al migrar folios existentes,
para que un agente lo haga igual que quien administra el CRM (docs/plataforma.md, «Contratos → acciones»).

folios no tiene vistas: no hay pantalla que migrar. `folios.fijar_ultimo` es configuración y pide el nivel
«administrar» del módulo «folios» (lo registra apps.py): un rol lo recibe con {"folios": "administrar"}; sin eso solo
lo ejecuta el administrador (superusuario o rol con `todo=True`).
"""

from datetime import date

from django.core.exceptions import ValidationError
from pydantic import Field

from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar
from djangom.conf import ajuste

from . import servicios
from .apps import MODULO
from .models import Serie

VER = f"{MODULO}.ver"
ADMINISTRAR = f"{MODULO}.administrar"
TOPE = 200

SIN_ACCION = {
    "validar_formato": "regla del formato de una serie: la aplican Serie.save y siguiente, no es una operación del usuario",
    "siguiente": (
        "solo se llama dentro de la transacción del documento que usa el folio: como acción suelta gastaría un número "
        "que ningún documento lleva (y falla fuera de una transacción)"
    ),
}


def _serie(serie: Serie, consecutivos: list, creada: bool) -> dict:
    return {
        "clave": serie.clave,
        "prefijo": serie.prefijo,
        "formato": serie.formato,
        "relleno": serie.relleno,
        "reinicio": serie.reinicio,
        "creada": creada,
        "consecutivos": [{"periodo": c.periodo, "ultimo": c.ultimo} for c in consecutivos],
    }


class SeriesIn(PaginaIn):
    clave: str = Field("", max_length=40, description="Una serie; vacío, todas.")
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("folios.series", permiso=VER, efecto=Efecto.LEE, entrada=SeriesIn, version=2)
def series(usuario, datos: SeriesIn):
    """Las series de folios y el último número de cada periodo. Una serie que solo está en DJANGOM['FOLIOS_SERIES'] y
    aún no se usó no existe en la base: sale con `creada: false` y sin consecutivos."""
    qs = Serie.objects.order_by("clave").prefetch_related("consecutivos")
    configuradas = ajuste("FOLIOS_SERIES", {})
    if datos.clave:
        qs = qs.filter(clave=datos.clave)
        configuradas = {k: v for k, v in configuradas.items() if k == datos.clave}
    todas = [_serie(s, sorted(s.consecutivos.all(), key=lambda c: c.periodo), True) for s in qs]
    existentes = {s["clave"] for s in todas}
    todas += [
        _serie(Serie(clave=clave, **config), [], False)
        for clave, config in sorted(configuradas.items())
        if clave not in existentes
    ]
    todas.sort(key=lambda s: s["clave"])
    filas, pagina = paginar(todas, datos)
    return {"series": filas, **pagina}


class FijarUltimoIn(Entrada):
    serie: str = Field(min_length=1, max_length=40)
    numero: int = Field(ge=0, description="El último folio usado; el siguiente será éste más uno.")
    fecha: date | None = Field(None, description="Elige el periodo si la serie reinicia; sin ella, hoy.")


@accion("folios.fijar_ultimo", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=FijarUltimoIn,
        evento="folios.ultimo_fijado", errores=(servicios.DatoInvalido,), servicio=servicios.fijar_ultimo)  # fmt: skip
def fijar_ultimo(usuario, datos: FijarUltimoIn):
    """Sube el último número de la serie (del periodo de `fecha`) a al menos `numero`, para respetar folios
    importados. Nunca lo baja: devuelve el que quedó en `ultimo`."""
    try:
        ultimo = servicios.fijar_ultimo(datos.serie, datos.numero, fecha=datos.fecha)
    except servicios.SerieDesconocida as error:
        raise ValidationError({"serie": str(error)}) from error
    return {"serie": datos.serie, "ultimo": ultimo, "solicitado": datos.numero}
