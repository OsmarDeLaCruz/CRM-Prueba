"""La organización activa y el alcance por fila: lo que usan los documentos de cualquier módulo.

Se importa al cargar ventas, compras y pagos: nada de modelos concretos arriba, para que sin la app instalada se llegue al
system check (ver verificacion.py).
"""

from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef, Q

from djangom import contexto, permisos

SESION = "djangom_organizacion"
ELIGE = "Elige con qué organización trabajas: este documento tiene que quedar en una."
AJENA = "No perteneces a la organización activa."
MEZCLA = "Estos documentos son de distintas organizaciones: regístralo en una a la vez."


def _modelos():
    from .models import ActivaDeAgente, Membresia, Organizacion

    return Organizacion, Membresia, ActivaDeAgente


def _activas_y_opciones(usuario) -> tuple[list, list]:
    """(organizaciones activas, las que `usuario` puede usar). Con una sola no se pide membresía: un CRM que nunca armó
    miembros sigue igual."""
    Organizacion, Membresia, _ = _modelos()
    activas = list(Organizacion.objects.filter(activo=True))
    if len(activas) <= 1:
        return activas, activas
    if usuario is None or not getattr(usuario, "is_authenticated", False):
        return activas, []
    if permisos.es_admin(usuario):
        return activas, activas
    mias = set(Membresia.objects.filter(usuario=usuario).values_list("organizacion_id", flat=True))
    return activas, [o for o in activas if o.pk in mias]


def opciones_de(usuario) -> list:
    """Las organizaciones activas con las que `usuario` puede trabajar: las del selector."""
    return _activas_y_opciones(usuario)[1]


def activa() -> int | None:
    """El pk de la organización activa de la operación en curso; None es «Todas»."""
    return contexto.actual().organizacion_id


def de_sesion(usuario, sesion) -> int | None:
    """La activa de una petición web. Con una sola organización no hay activa: nada que filtrar. Una elección que ya no
    vale (desactivada, sin membresía) vuelve a «Todas», como coebsa."""
    activas, opciones = _activas_y_opciones(usuario)
    if len(activas) <= 1 or not opciones:
        return None
    if len(opciones) == 1:
        return opciones[0].pk
    pk = sesion.get(SESION) if sesion is not None else None
    if pk is None:
        return None
    if any(o.pk == pk for o in opciones):
        return pk
    sesion.pop(SESION, None)
    return None


def de_agente(usuario) -> int | None:
    """La activa de una llamada de agente: la que eligió esa credencial con organizacion.elegir o, si solo puede usar
    una, esa. Una elección que ya no vale se ignora."""
    activas, opciones = _activas_y_opciones(usuario)
    if len(activas) <= 1 or not opciones:
        return None
    if len(opciones) == 1:
        return opciones[0].pk
    _, _, ActivaDeAgente = _modelos()
    elegida = ActivaDeAgente.objects.filter(usuario=usuario, token_id=contexto.actual().token_id).first()
    if elegida is not None and any(o.pk == elegida.organizacion_id for o in opciones):
        return elegida.organizacion_id
    return None


def de_organizacion(qs, organizacion=None, *, campo: str = "organizacion"):
    """`qs` acotado a `organizacion` (instancia o pk; sin ella, la activa). Sin activa, sin tocar. Lo que no tiene
    organización entra siempre: es lo de antes de la primera y no debe desaparecer. Un modelo sin el campo tampoco se toca:
    pagos recorre fuentes de cualquier módulo."""
    pk = activa() if organizacion is None else getattr(organizacion, "pk", organizacion)
    if pk is None:
        return qs
    qs = qs.all()
    if campo == "organizacion" and not any(f.name == campo for f in qs.model._meta.get_fields()):
        return qs
    return qs.filter(Q(**{campo: pk}) | Q(**{f"{campo}__isnull": True}))


def _unica_o_mia(usuario, campo: str) -> Q:
    """`campo` (pk de organización) es de una membresía del usuario o es la única activa. En la misma consulta y sin leer
    antes cuántas hay: `visibles` corre en toda lista y un CRM sin organizaciones no debe pagar consultas de más."""
    Organizacion, Membresia, _ = _modelos()
    mias = Membresia.objects.filter(usuario=usuario).values("organizacion")
    otra = Organizacion.objects.filter(activo=True).exclude(pk=OuterRef(campo))
    return Q(**{f"{campo}__in": mias}) | ~Exists(otra)


def alcance_de_documento(usuario, qs):
    """La restricción de todo modelo con PorOrganizacion: se suma al alcance propio («solo mis ventas»), no lo reemplaza."""
    return qs.filter(Q(organizacion__isnull=True) | _unica_o_mia(usuario, "organizacion_id"))


def alcance_de_organizacion(usuario, qs):
    return qs.filter(_unica_o_mia(usuario, "pk"))


def para_alta(usuario, *, exigir: bool = True):
    """La organización que lleva un documento nuevo. None en un CRM sin organizaciones. Con varias posibles y ninguna
    activa, ValidationError (o None con `exigir=False`, para lo que ya tiene de dónde tomarla). Sin usuario (un proceso
    del sistema) manda `contexto.usar(organizacion=...)` sin revisar membresía."""
    Organizacion, _, _ = _modelos()
    pk = activa()
    if pk is not None and usuario is None:
        return Organizacion.objects.get(pk=pk)
    activas, opciones = _activas_y_opciones(usuario)
    if pk is not None:
        elegida = next((o for o in opciones if o.pk == pk), None)
        if elegida is None:
            raise ValidationError(AJENA)
        return elegida
    if not activas:
        return None
    if len(opciones) == 1:
        return opciones[0]
    if exigir:
        raise ValidationError(ELIGE)
    return None


def clave_con_alcance(usuario, nombre: str, version: int | str = 0, *, por_persona: bool = True) -> str:
    """Llave de caché para algo calculado con lo que `usuario` ve: `nombre`, `version` y su alcance.

    El alcance es su rol, sus membresías, la organización activa y, por defecto, la persona: dos cuentas que ven distinto
    nunca comparten llave (cimejal e59b72d: la lista de gestoras se guardaba bajo una llave global y AFAMJAL veía las de
    CIMEJAL). La persona va por defecto porque un rol con alcance «solo lo mío» ve distinto en cada cuenta y la llave
    no puede saberlo. `por_persona=False` comparte entre cuentas del mismo rol y membresías: solo para lo que no
    dependa de quién pregunta (catálogos, conteos por organización). Para invalidar todos los alcances se sube `version`.

        cache.get_or_set(clave_con_alcance(request.user, "gestoras", version), calcular)
    """
    if usuario is None or not getattr(usuario, "is_authenticated", False) or not usuario.is_active:
        alcance = "anonimo"
    elif permisos.es_admin(usuario):
        alcance = "todo"
    else:
        _, Membresia, _ = _modelos()
        mias = sorted(Membresia.objects.filter(usuario=usuario).values_list("organizacion_id", flat=True))
        rol = permisos.rol_de(usuario)
        organizaciones = "-".join(map(str, mias)) or "ninguna"
        alcance = f"rol-{rol.clave if rol else 'ninguno'}:org-{organizaciones}"
    if por_persona and alcance != "anonimo":
        alcance += f":u-{usuario.pk}"
    return f"{nombre}:v{version}:{alcance}:activa-{activa() or 'todas'}"


def varias_activas() -> bool:
    """¿Hay más de una activa? Solo entonces hay vistas por organización (ver de_sesion)."""
    Organizacion, _, _ = _modelos()
    return Organizacion.objects.filter(activo=True).count() > 1


def organizacion_comun(documentos):
    """La organización de estos documentos, o None si ninguno tiene. Lo sin organización no choca con nada: en un CRM con
    documentos de antes de la primera, un cobro puede llevar de los dos. ValidationError si son de dos distintas."""
    con_organizacion = [d for d in documentos if getattr(d, "organizacion_id", None) is not None]
    if len({d.organizacion_id for d in con_organizacion}) > 1:
        raise ValidationError(MEZCLA)
    return con_organizacion[0].organizacion if con_organizacion else None
