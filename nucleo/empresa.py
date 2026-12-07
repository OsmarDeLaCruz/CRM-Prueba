"""Empresa activa: la razón social con la que se trabaja, elegida en el encabezado y guardada en la sesión.

«Todas» (sin elección) no filtra nada. Una cuenta con empresas asignadas (nucleo.FichaUsuario, Configuración ›
Usuarios) solo elige entre esas y no tiene «Todas»: sin elección trabaja con la primera. Los módulos la usan así:

    from nucleo.empresa import empresa_activa, empresa_por_defecto, filtrar_por_empresa

    cotizaciones = filtrar_por_empresa(Cotizacion.objects.all(), request)          # listado
    form = CotizacionForm(initial={"razon_social": empresa_por_defecto(request)})   # documento nuevo
"""

from .models import RazonSocial

SESION_EMPRESA = "coebsa:empresa"
PREFIJO_COEBSA = "COE"
_CACHE = "_coebsa_empresa_activa"
_CACHE_ASIGNADAS = "_coebsa_empresas"


def empresas_de(usuario) -> list[RazonSocial] | None:
    """Las empresas activas asignadas a la cuenta, o None si no tiene ninguna: trabaja con todas. El superusuario
    nunca queda limitado. Una consulta por objeto usuario."""
    if usuario is None or not getattr(usuario, "is_authenticated", False) or usuario.is_superuser:
        return None
    if not hasattr(usuario, _CACHE_ASIGNADAS):
        asignadas = list(RazonSocial.objects.activas().filter(fichas_usuario__usuario_id=usuario.pk))
        setattr(usuario, _CACHE_ASIGNADAS, asignadas or None)
    return getattr(usuario, _CACHE_ASIGNADAS)


def olvidar_empresas(usuario) -> None:
    usuario.__dict__.pop(_CACHE_ASIGNADAS, None)


def empresa_activa(request) -> RazonSocial | None:
    """La razón social elegida, o None para «Todas». Una elección que ya no existe o se desactivó vuelve a «Todas»."""
    if hasattr(request, _CACHE):
        return getattr(request, _CACHE)
    sesion = getattr(request, "session", None)
    pk = sesion.get(SESION_EMPRESA) if sesion is not None else None
    asignadas = empresas_de(getattr(request, "user", None))
    if asignadas is not None:
        # Con empresas asignadas no hay «Todas»: la elegida si es suya; si no, la primera.
        empresa = next((e for e in asignadas if e.pk == pk), asignadas[0])
        setattr(request, _CACHE, empresa)
        return empresa
    empresa = RazonSocial.objects.activas().filter(pk=pk).first() if pk else None
    if pk and empresa is None:
        sesion.pop(SESION_EMPRESA, None)
    setattr(request, _CACHE, empresa)
    return empresa


def elegir_empresa(request, empresa: RazonSocial | None) -> None:
    """Guarda la elección en la sesión (None: «Todas»)."""
    if empresa is None:
        request.session.pop(SESION_EMPRESA, None)
    else:
        request.session[SESION_EMPRESA] = empresa.pk
    setattr(request, _CACHE, empresa)


def filtrar_por_empresa(qs, request, campo: str = "razon_social"):
    """`qs` limitado a la empresa activa por su FK `campo`; con «Todas», sin tocar."""
    empresa = empresa_activa(request)
    return qs if empresa is None else qs.filter(**{campo: empresa})


def de_mis_empresas(qs, usuario, campo: str = "razon_social"):
    """`qs` limitado a las empresas asignadas a la cuenta (por su FK `campo`), con o sin la empresa elegida en el
    encabezado: es el candado para abrir un documento por su URL. Sin empresas asignadas no filtra."""
    asignadas = empresas_de(usuario)
    return qs if asignadas is None else qs.filter(**{f"{campo}__in": [e.pk for e in asignadas]})


def empresa_por_defecto(request) -> RazonSocial | None:
    """La razón social que lleva un documento nuevo: la activa o, con «Todas», COEBSA (prefijo COE) y, si falta, la primera."""
    activas = RazonSocial.objects.activas()
    return empresa_activa(request) or activas.filter(prefijo_folios=PREFIJO_COEBSA).first() or activas.first()
