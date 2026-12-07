"""Acción de auditoría: el historial de un registro, lo que pinta historial.html en su ficha, para que un agente lo
lea igual (docs/plataforma.md, «Contratos → acciones»).

auditoria.historial (lee, «auditoria.ver»): por objeto («app.modelo» y su id), del más reciente al más viejo, con el
mismo filtro de periodo de las pantallas (mes específico, trimestre, año, rango o atajo; nunca una ventana fija) y por
evento. Solo de objetos que el usuario ve (`permisos.obtener`): lo ajeno responde «no encontrado».

AUDITORIA_MODELOS ({"app.modelo": "modulo"}) acota qué modelos se leen y pide además «ver» de su módulo.
shortcut: sin el ajuste, cualquier modelo con un registro que el usuario vea por `permisos.visibles`; un modelo sin
alcance por fila queda visible para todo rol con «auditoria.ver». Fijar AUDITORIA_MODELOS al entregar.
El módulo es AUDITORIA_MODULO («auditoria»), que djangom.auditoria registra al arrancar salvo
AUDITORIA_REGISTRAR_MODULO=False.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.http import Http404
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, PeriodoIn, accion
from djangom.conf import ajuste
from djangom.periodo import periodo_y_aviso
from djangom.periodo.entrada import periodo_a_json

from .bitacora import historial as historial_de
from .models import Evento

MODULO = ajuste("AUDITORIA_MODULO", "auditoria")
TOPE = 200
SIN_ACCION = {
    "Auditado": "mixin de modelos, no una operación",
    "cambios_entre": "la usan los servicios al escribir",
    "foto": "la usan los servicios al escribir",
    "nuevo_registro": "la escriben los servicios de cada módulo, dentro de su acción",
    "registrar": "la escriben los servicios de cada módulo, dentro de su acción",
    "registros_de": "bloque de consulta de auditoria.historial",
    "historial": "la cubre auditoria.historial",
    "ultimo_paso_a": "subquery para la analítica de cada módulo",
    "a_json": "función pura: el valor de un cambio en JSON",
    "clave": "función pura: el object_id de un registro",
    "normal": "función pura de comparación de valores",
    "texto_de": "función pura: el texto de un objeto para la bitácora",
}


class HistorialIn(PeriodoIn):
    objeto: str = Field(min_length=3, max_length=120, description="«app.modelo», como djangom_contactos.contacto.")
    id: str = Field(min_length=1, max_length=64)
    evento: str = Field("", description="creado, campo, estado, borrado, archivado o nota; vacío, todos.")
    limite: int = Field(50, ge=1, le=TOPE)


def _objeto(usuario, etiqueta: str, pk: str):
    app_label, _, modelo = etiqueta.lower().partition(".")
    try:
        clase = ContentType.objects.get_by_natural_key(app_label, modelo).model_class()
    except ContentType.DoesNotExist:
        raise Http404("Registro no encontrado") from None
    if clase is None:
        raise Http404("Registro no encontrado")
    modelos = ajuste("AUDITORIA_MODELOS", None)
    if modelos is not None:
        modulo = {k.lower(): v for k, v in modelos.items()}.get(f"{app_label}.{modelo}")
        if modulo is None or not permisos.puede(usuario, modulo, "ver"):
            raise Http404("Registro no encontrado")
    try:
        return permisos.obtener(usuario, clase, pk=clase._meta.pk.to_python(pk))
    except (ValidationError, ValueError):
        raise Http404("Registro no encontrado") from None


@accion("auditoria.historial", permiso=f"{MODULO}.ver", efecto=Efecto.LEE, entrada=HistorialIn)
def historial(usuario, datos: HistorialIn):
    """La bitácora de un registro: quién, cuándo, qué evento y qué cambió de qué a qué."""
    if datos.evento and datos.evento not in Evento.values:
        raise ValidationError({"evento": f"Evento desconocido: {datos.evento!r}."})
    objeto = _objeto(usuario, datos.objeto, datos.id)
    qs = historial_de(objeto)
    periodo, aviso = periodo_y_aviso(datos.parametros(), defecto=None)
    if periodo is not None:
        qs = qs.filter(fecha__gte=periodo.inicio_dt(), fecha__lt=periodo.fin_dt())
    if datos.evento:
        qs = qs.filter(evento=datos.evento)
    filas = list(qs[: datos.limite])
    total = qs.count() if len(filas) == datos.limite else len(filas)
    return {
        "objeto": {"ref": f"{datos.objeto.lower()}:{datos.id}", "texto": str(objeto)},
        "periodo": periodo_a_json(periodo),
        "aviso": aviso,
        "total": total,
        "registros": [
            {
                "fecha": r.fecha,
                "quien": r.quien,
                "evento": r.evento,
                "frase": r.frase,
                "via": r.via,
                "nota": r.nota,
                "origen": r.origen,
                "cambios": [{"campo": ln.etiqueta, "antes": ln.antes, "despues": ln.despues} for ln in r.lineas],
            }
            for r in filas
        ],  # fmt: skip
    }
