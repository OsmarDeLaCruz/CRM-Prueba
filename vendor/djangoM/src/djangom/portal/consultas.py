"""Lecturas del personal: lo mismo en las pantallas del CRM y en las acciones. Texto del cliente: quien las pase a un
agente marca el contexto (ver acciones.py)."""

from djangom import permisos
from djangom.periodo import periodo_y_aviso

from .models import CuentaPortal, RevisionDocumento, Solicitud


def cuentas(usuario, *, activa: bool | None = None, contacto: int | None = None):
    qs = permisos.visibles(usuario, CuentaPortal).select_related("contacto")
    if activa is not None:
        qs = qs.filter(activa=activa)
    return qs.filter(contacto_id=contacto) if contacto else qs


def documentos(usuario, *, estatus: str = ""):
    qs = permisos.visibles(usuario, RevisionDocumento).select_related("adjunto", "adjunto__tipo", "contacto", "cuenta")
    return qs.filter(estatus=estatus) if estatus else qs


def solicitudes(usuario, parametros, hoy, *, estado: str = ""):
    """Las solicitudes con su periodo (mes específico o rango; sin periodo, todas) y el aviso si se ajustó."""
    qs = permisos.visibles(usuario, Solicitud).select_related("contacto", "cuenta")
    if estado:
        qs = qs.filter(estado=estado)
    periodo, aviso = periodo_y_aviso(parametros, hoy, defecto=None)
    if periodo is not None:
        qs = qs.filter(creada__date__range=(periodo.desde, periodo.hasta))
    return qs, periodo, aviso
