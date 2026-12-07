"""Acciones de cada tablero declarado con permiso: ver el tablero y mover una tarjeta, para que un agente haga lo
mismo que quien arrastra (docs/plataforma.md, «Contratos → acciones»).

Por tablero (clave: `Tablero.accion` o el nombre de la clase sin «Tablero», TableroPedidos → «pedidos»):

- tablero.<clave>.ver (lee, `permiso_ver`): las columnas con su total y hasta `limite` tarjetas cada una.
- tablero.<clave>.mover (escribe, `permiso_mover` o `permiso_ver`): con `desde`, si ya la movió otra persona no se
  mueve y se dice dónde está (el 409 de la pantalla); respeta `puede_mover` y el formulario de una columna que `pide`.

Lo que el include del proyecto captura en la URL («<int:obra>/tablero/») llega en `parametros`. Un tablero sin
permiso (basta la sesión) no tiene acciones. Los tableros que el proyecto declara en `tableros.py` de una app se
cargan al arrancar; los de otro archivo, cuando ese archivo se importa (las URL).
"""

from typing import Any

from django.http import HttpRequest, QueryDict
from django.urls import ResolverMatch
from django.utils.module_loading import autodiscover_modules
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema

from djangom.acciones import Efecto, Entrada, EntradaInvalida, accion

from . import movimiento
from .nucleo import DECLARADAS, MovimientoNegado

SIN_ACCION = {"mover": "la cubre tablero.<clave>.mover de cada tablero con permiso"}


class TableroIn(Entrada):
    parametros: dict[str, str] = Field(
        default_factory=dict, description='Lo que la URL del tablero captura (por ejemplo {"obra": "3"}).'
    )
    # Solo la vista web: su petición, para que el tablero vea los mismos filtros y la misma URL. Fuera del esquema y
    # de la bitácora; un JSON no puede traer un HttpRequest.
    peticion: SkipJsonSchema[Any] = Field(None, exclude=True)


class MoverIn(TableroIn):
    id: str = Field(max_length=200, description="La tarjeta (pk del registro).")
    columna: str = Field(min_length=1, max_length=100, description="El `valor` de la columna destino.")
    desde: str = Field("", max_length=100, description="Donde la viste; si ya está en otra, no se mueve.")
    datos: dict[str, str] = Field(default_factory=dict, description="Lo que pide la columna destino (`pide`).")


def _peticion(usuario, datos: TableroIn):
    if datos.peticion is not None:
        if not isinstance(datos.peticion, HttpRequest) or getattr(datos.peticion, "user", None) != usuario:
            raise EntradaInvalida("La petición no es de este usuario.")
        return datos.peticion
    request = HttpRequest()
    request.method = "POST"
    request.user = usuario
    request.GET, request.POST = QueryDict(), QueryDict()
    request.resolver_match = ResolverMatch(lambda r: None, (), dict(datos.parametros))
    return request


def _ver(cls, usuario, datos: TableroIn) -> dict:
    from djangom.permisos import puede

    t = cls()
    request = _peticion(usuario, datos)
    t.preparar(request)
    permiso = t.permiso_mover or t.permiso_ver
    columnas = []
    for armada in t.armar(request, not permiso or puede(usuario, permiso)):
        c = armada.columna
        columnas.append({
            "valor": c.valor, "titulo": c.titulo, "total": armada.total, "ocultas": armada.ocultas,
            "pide": list(armada.pide.fields) if armada.pide is not None else [],
            "tarjetas": [{"id": str(x.objeto.pk), "titulo": x.titulo, "fija": x.fija} for x in armada.tarjetas],
        })  # fmt: skip
    return {"titulo": t.titulo, "columnas": columnas}


def _mover(cls, usuario, datos: MoverIn) -> dict:
    t = cls()
    request = _peticion(usuario, datos)
    t.preparar(request)
    return movimiento.mover(t, request, datos.id, datos.columna, datos.desde, datos.datos)


def _registrar(cls, clave: str) -> bool:
    mover = cls.permiso_mover or cls.permiso_ver
    if not mover:
        return False
    verbos = [
        ("mover", _mover, Efecto.ESCRIBE, mover, MoverIn, "tablero.movido",
         "Pasa una tarjeta a otra columna. Con `desde`, si alguien más ya la movió no se mueve y se dice dónde está. "
         "Una columna que pide datos (`pide` en tablero.<clave>.ver) los recibe en `datos`."),
        ("ver", _ver, Efecto.LEE, cls.permiso_ver or mover, TableroIn, "",
         "Las columnas del tablero con su total y sus primeras tarjetas; una tarjeta `fija` no se puede mover."),
    ]  # fmt: skip
    for verbo, funcion, efecto, permiso, entrada, evento, descripcion in verbos:

        def correr(usuario, datos, _funcion=funcion, _clave=clave):
            return _funcion(DECLARADAS.clase(_clave), usuario, datos)

        # La acción es de quien declaró la clase: la instantánea del catálogo solo toma lo de djangom.*, y las clases de
        # un proyecto (o de las pruebas) aparecen según qué se haya importado.
        correr.__module__ = cls.__module__

        correr.__doc__ = descripcion
        accion(f"tablero.{clave}.{verbo}", permiso=permiso, efecto=efecto, entrada=entrada, evento=evento,
               errores=(MovimientoNegado, movimiento.YaSeMovio))(correr)  # fmt: skip
    return True


DECLARADAS.al_cargar(_registrar)
autodiscover_modules("tableros")
