"""El catálogo: cada operación del CRM declarada una vez, con su permiso, su efecto y su esquema de entrada.

    class EnviarIn(Entrada):
        id: int
        nota: str = ""

    @accion("ventas.enviar", permiso="ventas.editar", efecto=Efecto.ESCRIBE, entrada=EnviarIn, modelo=Venta,
            evento="ventas.enviada", servicio=servicios.enviar)
    def enviar(usuario, venta, datos):
        "Borrador → enviada: la cotización queda congelada."
        return servicios.enviar(venta, usuario, datos.nota)

Con `modelo`, la función recibe (usuario, objeto, datos) y el ejecutor ya buscó el objeto entre los que el usuario ve;
sin `modelo`, recibe (usuario, datos). Las acciones viven en `acciones.py` de cada módulo y se cargan en `ready()`.

`permiso` también puede ser una función `(usuario, objeto, datos) -> "modulo.nivel"` que lo calcula según el objeto o
la entrada. Llamada con los tres en None devuelve el permiso mínimo: el que se revisa antes del esquema y el que decide
si la acción aparece en el catálogo. Con el objeto ya buscado, el ejecutor revisa además el que devuelve:

    def permiso_de_cobro(usuario, pago, datos):
        return "pagos.administrar" if datos is not None and datos.monto > 50_000 else "pagos.editar"

`solo_personas=True` (o el texto del motivo) marca lo que decide una persona en el CRM (crear tokens, aprobar una
confirmación, escribirle al asistente): ninguna vía de agente la ejecuta ni la ve en el catálogo. La revisa el alcance,
antes del esquema, así que ningún transporte (MCP, REST, CLI, asistente, automatización) tiene que esconderla a mano.

`permiso=CUENTA_PROPIA` es lo que hace una persona sobre su propia cuenta (sus datos, su contraseña): no cuelga de un
módulo y basta una sesión activa. Solo vale con `solo_personas` (un agente con el token de la persona no le cambia el
acceso) y sin `modelo` (la función recibe (usuario, datos) y solo toca a `usuario`); cualquier otro permiso sigue pasando
por `permisos.puede`, y un permiso calculado no puede devolver este.

`contamina=lambda objeto: objeto.contaminado` (solo con `modelo`) dice cuándo el registro mismo trae texto de terceros: en
una vía de agente la llamada cuenta como contaminada antes de las compuertas. La marca del contexto no cruza llamadas de
transportes sin estado (MCP, REST): un agente pudo leer ese texto en la llamada anterior.
"""

import inspect
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from django.core.exceptions import ImproperlyConfigured
from pydantic import BaseModel, ConfigDict

from .errores import AccionDesconocida

CUENTA_PROPIA = "cuenta.propia"
NOMBRE = re.compile(r"^[a-z][a-z_]*(\.[a-z][a-z_]*)+$")


class Efecto(StrEnum):
    LEE = "lee"
    ESCRIBE = "escribe"
    CONFIGURACION = "configuracion"
    DESTRUCTIVA = "destructiva"
    DINERO = "dinero"
    FISCAL = "fiscal"


class Entrada(BaseModel):
    """Base obligatoria de toda entrada: un campo que no está en el esquema es error, no se ignora."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def _es_permiso(valor) -> bool:
    return isinstance(valor, str) and "." in valor


@dataclass(frozen=True)
class Accion:
    nombre: str
    funcion: Callable
    permiso: str | Callable
    efecto: Efecto
    entrada: type[Entrada] | None = None
    modelo: type | None = None
    pk: str = "id"
    evento: str = ""
    version: int = 1
    externa: bool = False
    errores: tuple[type[Exception], ...] = ()
    servicio: Callable | None = None
    monto: Callable | None = None
    solo_personas: str = ""  # el motivo con que se niega a una vía de agente; vacío si un agente sí la ejecuta
    contamina: Callable | None = None  # objeto -> bool: el registro trae texto de terceros
    descripcion: str = field(default="", compare=False)

    @property
    def calculado(self) -> bool:
        return callable(self.permiso)

    @property
    def permiso_base(self) -> str:
        """El permiso mínimo: el fijo, o el que da la función calculada sin objeto ni datos."""
        return self.permiso(None, None, None) if callable(self.permiso) else self.permiso

    def permiso_para(self, usuario, objeto, datos) -> str:
        """El permiso que exige esta ejecución; con permiso fijo, el mismo de siempre."""
        if not callable(self.permiso):
            return self.permiso
        calculado = self.permiso(usuario, objeto, datos)
        if not _es_permiso(calculado) or calculado == CUENTA_PROPIA:
            raise ImproperlyConfigured(f"{self.nombre}: el permiso calculado {calculado!r} no es 'modulo.nivel'.")
        return calculado

    @property
    def cuenta_propia(self) -> bool:
        return self.permiso == CUENTA_PROPIA

    def permite(self, usuario) -> bool:
        """¿Puede `usuario` intentar esta acción? El permiso mínimo de su rol, o una sesión activa en la cuenta propia."""
        if self.cuenta_propia:
            return bool(getattr(usuario, "is_authenticated", False) and getattr(usuario, "is_active", False))
        from djangom import permisos

        return permisos.puede(usuario, self.permiso_base)

    @property
    def lee(self) -> bool:
        return self.efecto == Efecto.LEE

    def esquema(self) -> dict:
        """JSON Schema de la entrada: lo que ven MCP y la CLI."""
        if self.entrada is None:
            return {"type": "object", "properties": {}, "additionalProperties": False}
        return self.entrada.model_json_schema()


@dataclass(frozen=True)
class Repetida:
    """Lo que devuelve una acción cuando su servicio reconoce que la operación ya estaba hecha (un cobro reenviado con
    el mismo grupo): queda en la bitácora como hecha, pero sin evento, para que una automatización no la cuente dos
    veces."""

    valor: object = None
    motivo: str = ""


_catalogo: dict[str, Accion] = {}


def registrar(definicion: Accion) -> Accion:
    if not NOMBRE.match(definicion.nombre):
        raise ImproperlyConfigured(f"Nombre de acción inválido: {definicion.nombre!r} (modulo.verbo, en minúsculas).")
    if definicion.nombre in _catalogo:
        raise ImproperlyConfigured(f"Acción registrada dos veces: {definicion.nombre!r}.")
    try:
        base = definicion.permiso_base
    except Exception as error:
        raise ImproperlyConfigured(
            f"{definicion.nombre}: el permiso calculado debe aceptar (None, None, None) y dar el mínimo ({error})."
        ) from error
    if not _es_permiso(base):
        raise ImproperlyConfigured(f"{definicion.nombre}: `permiso` es obligatorio, como 'ventas.editar'.")
    if base == CUENTA_PROPIA and (
        definicion.calculado or not definicion.solo_personas or definicion.modelo is not None
    ):
        raise ImproperlyConfigured(
            f"{definicion.nombre}: CUENTA_PROPIA va fijo, con `solo_personas` y sin `modelo`: solo toca la cuenta propia."
        )
    if definicion.entrada is not None and not issubclass(definicion.entrada, Entrada):
        raise ImproperlyConfigured(f"{definicion.nombre}: la entrada debe heredar de djangom.acciones.Entrada.")
    if definicion.modelo is not None and (
        definicion.entrada is None or definicion.pk not in definicion.entrada.model_fields
    ):
        raise ImproperlyConfigured(
            f"{definicion.nombre}: con `modelo`, la entrada necesita el campo {definicion.pk!r}."
        )
    if definicion.version < 1:
        raise ImproperlyConfigured(f"{definicion.nombre}: la versión empieza en 1.")
    if definicion.monto is not None and (definicion.efecto != Efecto.DINERO or not callable(definicion.monto)):
        raise ImproperlyConfigured(
            f"{definicion.nombre}: `monto` es una función de los datos y solo va en efecto dinero."
        )
    if definicion.contamina is not None and (definicion.modelo is None or not callable(definicion.contamina)):
        raise ImproperlyConfigured(f"{definicion.nombre}: `contamina` es una función del objeto y requiere `modelo`.")
    if not isinstance(definicion.solo_personas, str):
        raise ImproperlyConfigured(f"{definicion.nombre}: `solo_personas` es True o el texto del motivo.")
    _catalogo[definicion.nombre] = definicion
    return definicion


def accion(
    nombre: str,
    *,
    permiso: str | Callable,
    efecto: Efecto,
    entrada: type[Entrada] | None = None,
    modelo: type | None = None,
    pk: str = "id",
    evento: str = "",
    version: int = 1,
    externa: bool = False,
    errores: tuple[type[Exception], ...] = (),
    servicio: Callable | None = None,
    monto: Callable | None = None,
    solo_personas: bool | str = False,
    contamina: Callable | None = None,
):
    """Registra la función como acción. `errores` son las excepciones propias del servicio que significan «regla de
        negocio» (un ValidationError ya lo es); `servicio` es la función de servicios.py que cubre, para la prueba de
        paridad; `externa` marca efectos fuera de la base, que no se pueden simular. `monto(datos)` (solo en efecto
        dinero) da el monto de la llamada, para los topes del alcance: `monto=lambda d: d.monto`. `solo_personas` (True o
    el motivo) la niega a toda vía de agente. `contamina(objeto)` marca la llamada de agente sobre un registro con texto
    de terceros."""
    if solo_personas is True:
        solo_personas = f"{nombre} la ejecuta una persona en el CRM, no un agente ni una integración."
    elif solo_personas is False:
        solo_personas = ""

    def decorar(funcion: Callable) -> Callable:
        registrar(
            Accion(
                nombre=nombre, funcion=funcion, permiso=permiso, efecto=Efecto(efecto), entrada=entrada,
                modelo=modelo, pk=pk, evento=evento, version=version, externa=externa, errores=tuple(errores),
                servicio=servicio, monto=monto, solo_personas=solo_personas, contamina=contamina,
                descripcion=inspect.getdoc(funcion) or "",
            )
        )  # fmt: skip
        return funcion

    return decorar


def obtener(nombre: str) -> Accion:
    try:
        return _catalogo[nombre]
    except KeyError:
        raise AccionDesconocida(f"No existe la acción {nombre!r}.") from None


def todas_por_nombre() -> dict[str, Accion]:
    return dict(_catalogo)


def todas() -> list[Accion]:
    return sorted(_catalogo.values(), key=lambda a: a.nombre)


def quitar(nombre: str) -> None:
    """Solo para pruebas que registran acciones de mentira."""
    _catalogo.pop(nombre, None)
