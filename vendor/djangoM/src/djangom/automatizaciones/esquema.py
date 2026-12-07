"""Esquema de una regla: disparador, condiciones y pasos, validados con pydantic al crear o editar.

    {"tipo": "evento", "evento": "ventas.*", "filtro": {"todas": [{"campo": "evento.salida.total", "op": ">",
     "valor": 1000}]}}
    {"tipo": "programado", "cron": "0 8 * * 1"}                    # lunes 8:00, en la zona horaria del proyecto
    {"tipo": "fecha", "modelo": "ventas.venta", "campo": "vigencia", "dias": -3}   # 3 días antes de la vigencia
    {"tipo": "webhook"}                                             # POST firmado a su URL propia
    {"tipo": "mensaje", "bot": 3}                                   # mensaje entrante a un bot (o a cualquiera)
    [{"tipo": "condicion", "alguna": [...]},
     {"tipo": "accion", "accion": "actividades.crear", "datos": {"titulo": "Llamar por {{evento.salida.texto}}"}},
     {"tipo": "webhook", "url": "https://n8n.cliente.mx/webhook/x", "cuerpo": {"id": "{{evento.object_id}}"}},
     {"tipo": "notificar", "rol": "ventas", "titulo": "Nueva venta", "texto": "{{evento.salida.texto}}"},
     {"tipo": "esperar", "duracion": {"dias": 2}}, {"tipo": "esperar", "hasta": "{{objeto.vence}}"},
     {"tipo": "aprobacion", "rol": "gerencia", "titulo": "Aprobar {{evento.salida.texto}}", "caduca_horas": 48},
     {"tipo": "ia", "tarea": "clasificar", "instrucciones": "¿Qué tan urgente es?", "entrada": "{{evento.salida.notas}}",
      "opciones": ["urgente", "normal"], "variable": "urgencia"}]

Un disparador sin `tipo` es de evento (la forma de la fase A). Lo que entra aquí ya es JSON con la forma correcta; que
cada acción exista, que la cuenta sea de servicio, que el modelo de una fecha esté en la lista blanca y que la URL de
un webhook saliente sea pública lo revisa `servicios._validar`.
"""

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag, field_validator, model_validator

OPERADORES = ("=", "!=", ">", ">=", "<", "<=", "contiene", "en", "existe")
PASOS_MAX = 50


class _Estricto(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Condicion(_Estricto):
    """`campo` es una ruta (`evento.salida.total`, `pasos.0.salida.id`). Con `existe`, `valor` es true o false."""

    campo: str = Field(min_length=1, max_length=200)
    op: Literal["=", "!=", ">", ">=", "<", "<=", "contiene", "en", "existe"]
    valor: Any = None

    @model_validator(mode="after")
    def _valor_del_operador(self):
        if self.op == "en" and not isinstance(self.valor, list):
            raise ValueError("El operador «en» necesita una lista en `valor`.")
        if self.op == "existe" and self.valor is not None and not isinstance(self.valor, bool):
            raise ValueError("El operador «existe» lleva true o false en `valor`.")
        return self


class Grupo(_Estricto):
    """Exactamente una de `todas` (y) o `alguna` (o); cada elemento es una condición o un grupo."""

    todas: list["Condicion | Grupo"] | None = Field(default=None, max_length=50)
    alguna: list["Condicion | Grupo"] | None = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def _una_sola(self):
        if (self.todas is None) == (self.alguna is None):
            raise ValueError("Un grupo lleva `todas` o `alguna`, uno solo.")
        return self


class DisparadorEvento(_Estricto):
    """`evento` es un patrón fnmatch sobre el nombre (`pagos.*`); `filtro`, condiciones sobre `evento.*`."""

    tipo: Literal["evento"] = "evento"
    evento: str = Field(min_length=1, max_length=80)
    filtro: Grupo | None = None


class DisparadorProgramado(_Estricto):
    """Cron de cinco campos (minuto, hora, día, mes, día de la semana) en la zona horaria del proyecto (TIME_ZONE)."""

    tipo: Literal["programado"]
    cron: str = Field(min_length=9, max_length=100)

    @field_validator("cron")
    @classmethod
    def _cron_valido(cls, valor: str) -> str:
        from croniter import croniter

        valor = " ".join(valor.split())
        if len(valor.split(" ")) != 5 or not croniter.is_valid(valor):
            raise ValueError("Cron inválido: lleva cinco campos, como «0 8 * * 1».")
        return valor


class DisparadorFecha(_Estricto):
    """Dispara cuando `campo + dias` (negativo: antes) llega, sobre los objetos de `modelo` que la cuenta ve.
    `filtro`, condiciones sobre `objeto.*`."""

    tipo: Literal["fecha"]
    modelo: str = Field(pattern=r"^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*$", max_length=120)
    campo: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", max_length=60)
    dias: int = Field(default=0, ge=-3650, le=3650)
    filtro: Grupo | None = None


class DisparadorWebhook(_Estricto):
    """Su URL y su secreto los genera la regla al crearse (o al rotarlos); aquí no se configura nada más."""

    tipo: Literal["webhook"]


class DisparadorMensaje(_Estricto):
    """Cada mensaje entrante: de la consola de un bot (`automatizaciones.mensaje_recibido`) o de un canal
    (`bandeja.mensaje_recibido`). `bot`, `bandeja` y `canal` acotan; sin ellos, cualquiera. `filtro`, condiciones sobre `evento.*` (`evento.salida.texto`, `evento.salida.estado`). La
    ejecución queda contaminada: el texto es del cliente final."""

    tipo: Literal["mensaje"]
    bot: int | None = None
    bandeja: int | None = None
    canal: str | None = None
    filtro: Grupo | None = None


def _tipo_disparador(valor) -> str:
    if isinstance(valor, dict):
        return valor.get("tipo", "evento")
    return getattr(valor, "tipo", "evento")


Disparador = Annotated[
    Annotated[DisparadorEvento, Tag("evento")]
    | Annotated[DisparadorProgramado, Tag("programado")]
    | Annotated[DisparadorFecha, Tag("fecha")]
    | Annotated[DisparadorWebhook, Tag("webhook")]
    | Annotated[DisparadorMensaje, Tag("mensaje")],
    Discriminator(_tipo_disparador),
]


class PasoAccion(_Estricto):
    tipo: Literal["accion"]
    accion: str = Field(min_length=1, max_length=80)
    datos: dict[str, Any] = Field(default_factory=dict)


class PasoCondicion(_Estricto):
    """Si no se cumple, la ejecución termina como hecha con `motivo`."""

    tipo: Literal["condicion"]
    todas: list[Condicion | Grupo] | None = Field(default=None, max_length=50)
    alguna: list[Condicion | Grupo] | None = Field(default=None, max_length=50)
    motivo: str = Field(default="", max_length=200)

    @model_validator(mode="after")
    def _una_sola(self):
        if (self.todas is None) == (self.alguna is None):
            raise ValueError("Una condición lleva `todas` o `alguna`, una sola.")
        return self

    def grupo(self) -> dict:
        return a_json(self, excluir={"tipo", "motivo"})


_MARCADOR = re.compile(r"\{\{")


class PasoWebhook(_Estricto):
    """POST JSON firmado a `url` (sin variables: el destino no puede salir de un dato). `cuerpo` sí lleva variables.
    Que la URL sea https y pública lo revisa `servicios._validar` y otra vez `salientes` al mandar."""

    tipo: Literal["webhook"]
    url: str = Field(min_length=8, max_length=500)
    cuerpo: dict[str, Any] = Field(default_factory=dict)

    @field_validator("url")
    @classmethod
    def _sin_variables(cls, valor: str) -> str:
        if _MARCADOR.search(valor):
            raise ValueError("La URL de un webhook no lleva variables.")
        return valor


class PasoNotificar(_Estricto):
    """Un aviso en el CRM (y un correo con `correo`) a `usuarios` (ids), a quienes tienen el rol `rol`, o a ambos.
    `titulo`, `texto` y `enlace` llevan variables; `enlace` es una ruta del CRM («/ventas/7/») o una URL https."""

    tipo: Literal["notificar"]
    usuarios: list[int] = Field(default_factory=list, max_length=200)
    rol: str | None = Field(default=None, min_length=1, max_length=60)
    titulo: str = Field(min_length=1, max_length=200)
    texto: str = Field(default="", max_length=4000)
    enlace: str = Field(default="", max_length=500)
    correo: bool = False

    @model_validator(mode="after")
    def _a_quien(self):
        if not self.usuarios and not self.rol:
            raise ValueError("Notificar lleva `usuarios`, `rol` o los dos.")
        if self.enlace and not enlace_valido(self.enlace):
            raise ValueError("El enlace es una ruta del CRM («/ventas/7/») o una URL https.")
        return self


def enlace_valido(enlace: str) -> bool:
    """Ruta propia («/x», no «//x» ni «/\\x», que el navegador lleva a otro host) o https. Se revisa al crear la regla,
    con el comienzo fijo, y otra vez ya sustituidas las variables."""
    if enlace.startswith("/"):
        return not enlace.startswith("//") and "\\" not in enlace
    return enlace[:8].lower() == "https://"


class Duracion(_Estricto):
    dias: int = Field(default=0, ge=0, le=3650)
    horas: int = Field(default=0, ge=0, le=24 * 3650)
    minutos: int = Field(default=0, ge=0, le=60 * 24 * 3650)

    def segundos(self) -> int:
        return ((self.dias * 24 + self.horas) * 60 + self.minutos) * 60


class PasoEsperar(_Estricto):
    """Detiene la ejecución una `duracion` o `hasta` una fecha (ISO, o una variable `{{objeto.vence}}`); un «hasta» que
    ya pasó sigue de inmediato. El tope AUTOMATIZACIONES_ESPERA_MAX_DIAS (365) lo revisan `servicios._validar` y el
    motor, ya sustituida la variable."""

    tipo: Literal["esperar"]
    duracion: Duracion | None = None
    hasta: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def _una_sola(self):
        if (self.duracion is None) == (self.hasta is None):
            raise ValueError("Esperar lleva `duracion` o `hasta`, uno solo.")
        if self.duracion is not None and self.duracion.segundos() == 0:
            raise ValueError("La duración de una espera no puede ser cero.")
        if self.hasta is not None and not _MARCADOR.search(self.hasta) and fecha_iso(self.hasta) is None:
            raise ValueError("`hasta` es una fecha ISO («2026-11-05» o «2026-11-05T10:00») o una variable.")
        return self


def fecha_iso(valor):
    """datetime aware de un texto ISO (una fecha sola es el inicio de ese día), en TIME_ZONE si no trae zona; None si
    no es fecha."""
    from datetime import datetime

    from django.utils import timezone

    if not isinstance(valor, str):
        return None
    try:
        momento = datetime.fromisoformat(valor.strip())
    except ValueError:
        return None
    return timezone.make_aware(momento) if timezone.is_naive(momento) else momento


class PasoAprobacion(_Estricto):
    """Se detiene hasta que una persona de `usuarios` (ids) o del rol `rol` apruebe o rechace (acciones
    `automatizaciones.aprobar` y `.rechazar`, nunca un agente). Cada aprobador recibe un Aviso. Pasadas `caduca_horas`
    aplica `al_caducar`: «rechazar» cancela la ejecución, «continuar» sigue con `{{aprobacion.decision}}` «caducada».
    `titulo` y `texto` llevan variables."""

    tipo: Literal["aprobacion"]
    usuarios: list[int] = Field(default_factory=list, max_length=200)
    rol: str | None = Field(default=None, min_length=1, max_length=60)
    titulo: str = Field(min_length=1, max_length=200)
    texto: str = Field(default="", max_length=4000)
    caduca_horas: int = Field(default=72, ge=1, le=24 * 3650)
    al_caducar: Literal["rechazar", "continuar"] = "rechazar"

    @model_validator(mode="after")
    def _a_quien(self):
        if not self.usuarios and not self.rol:
            raise ValueError("Una aprobación lleva `usuarios`, `rol` o los dos.")
        return self


_IDENTIFICADOR = r"^[a-z_][a-z0-9_]{0,39}$"


class PasoIA(_Estricto):
    """Clasificar, redactar o extraer con Claude (ia.py). `instrucciones` van en el sistema y no llevan variables: un
    dato no puede volverse instrucción. `entrada` sí las lleva y viaja como dato entre delimitadores. `modelo` es un
    alias, nunca un id de modelo: el id lo fija el proyecto. La salida queda en `{{ia.<variable>}}`."""

    tipo: Literal["ia"]
    tarea: Literal["clasificar", "redactar", "extraer"]
    instrucciones: str = Field(min_length=1, max_length=4000)
    entrada: str = Field(min_length=1, max_length=2000)
    opciones: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(
        default=None, min_length=2, max_length=50
    )
    campos: dict[Annotated[str, Field(pattern=_IDENTIFICADOR)], Literal["texto", "numero", "fecha"]] | None = Field(
        default=None, min_length=1, max_length=30
    )
    variable: str = Field(pattern=_IDENTIFICADOR)
    modelo: Literal["rapido", "potente"] = "rapido"
    max_tokens: int = Field(default=1024, ge=1, le=4096)

    @field_validator("instrucciones")
    @classmethod
    def _sin_variables(cls, valor: str) -> str:
        if _MARCADOR.search(valor):
            raise ValueError("Las instrucciones no llevan variables: los datos van en `entrada`.")
        return valor

    @model_validator(mode="after")
    def _segun_tarea(self):
        if (self.tarea == "clasificar") != (self.opciones is not None):
            raise ValueError("`opciones` va solo, y siempre, con la tarea «clasificar».")
        if self.opciones is not None and len({o.casefold() for o in self.opciones}) != len(self.opciones):
            raise ValueError("Las opciones no se repiten.")
        if (self.tarea == "extraer") != (self.campos is not None):
            raise ValueError("`campos` va solo, y siempre, con la tarea «extraer».")
        return self


Paso = Annotated[
    PasoAccion | PasoCondicion | PasoWebhook | PasoNotificar | PasoEsperar | PasoAprobacion | PasoIA,
    Field(discriminator="tipo"),
]
Pasos = Annotated[list[Paso], Field(min_length=1, max_length=PASOS_MAX)]


def a_json(modelo: BaseModel | None, excluir: set[str] | None = None):
    if modelo is None:
        return {}
    return modelo.model_dump(mode="json", exclude_none=True, exclude=excluir)
