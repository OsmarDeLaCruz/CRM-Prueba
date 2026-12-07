"""Las pestañas de vistas de una lista para una petición: predefinidas, compartidas por otros y las propias.

La activa es la primera, en ese orden, cuya consulta coincide con la de la página. Si ninguna coincide y la página
lleva filtros, se ofrece guardarla; si la activa es propia, editarla o borrarla.
"""

from dataclasses import dataclass

from django.db.models import Q
from django.http import QueryDict

from .registro import Lista, lista_de, normalizar, puede_ver

PREDEFINIDA, COMPARTIDA, PROPIA = "predefinida", "compartida", "propia"


@dataclass(frozen=True)
class Pestana:
    nombre: str
    consulta: str
    url: str
    tipo: str
    activa: bool
    cuenta: int | None = None
    vista: object = None  # la VistaGuardada, salvo en las predefinidas


@dataclass(frozen=True)
class Barra:
    lista: Lista
    pestanas: list[Pestana]
    consulta: str  # la de la página, normalizada
    activa: Pestana | None
    puede_guardar: bool

    @property
    def propia(self):
        """La VistaGuardada activa si es del usuario (para editar y borrar)."""
        return self.activa.vista if self.activa and self.activa.tipo == PROPIA else None


def contar(request, lista: Lista, consulta: str) -> int | None:
    """`lista.contar` una sola vez por consulta y petición."""
    if lista.contar is None:
        return None
    cache = request.__dict__.setdefault("_djangom_vistas_cuentas", {})
    clave = (lista.ruta, consulta)
    if clave not in cache:
        cache[clave] = lista.contar(request, QueryDict(consulta))
    return cache[clave]


def ruta_de(request) -> str:
    coincidencia = getattr(request, "resolver_match", None)
    return coincidencia.view_name if coincidencia else ""


def barra(request, ruta: str | None = None) -> Barra | None:
    """None si la lista no está registrada o el usuario no la ve."""
    from .models import VistaGuardada

    lista = lista_de(ruta or ruta_de(request))
    if lista is None or not puede_ver(request.user, lista):
        return None
    actual = normalizar(request.GET, lista.ignorar)
    candidatas = [(p.nombre, c, PREDEFINIDA, None) for p, c in zip(lista.predefinidas, lista.consultas, strict=True)]
    guardadas = VistaGuardada.objects.filter(Q(usuario=request.user) | Q(compartida=True), ruta=lista.ruta)
    guardadas = sorted(guardadas, key=lambda v: (v.usuario_id == request.user.pk, v.orden, v.creada, v.pk))
    candidatas += [
        (v.nombre, v.consulta, PROPIA if v.usuario_id == request.user.pk else COMPARTIDA, v) for v in guardadas
    ]
    pestanas, activa = [], None
    for nombre, consulta, tipo, vista in candidatas:
        es_activa = activa is None and consulta == actual
        url = f"{request.path}?{consulta}" if consulta else request.path
        pestana = Pestana(nombre, consulta, url, tipo, es_activa, contar(request, lista, consulta), vista)
        pestanas.append(pestana)
        if es_activa:
            activa = pestana
    return Barra(lista, pestanas, actual, activa, puede_guardar=activa is None and bool(actual))
