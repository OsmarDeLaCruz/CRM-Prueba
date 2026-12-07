"""La interfaz `Canal` y su registro. Lo único que el núcleo sabe de un canal es lo que está aquí: nunca un plazo ni un
tipo fijos; la UI y las acciones preguntan a `capacidades` y a `ventana`."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.utils import timezone

from djangom.conf import ajuste


class CanalDesconocido(Exception):
    """La bandeja apunta a un canal que este CRM no tiene instalado."""


class CapacidadAusente(ValidationError):
    """El canal no puede hacer eso. Es regla de negocio: la acción responde «rechazada», no un error."""


@dataclass(frozen=True)
class Capacidades:
    """`tipos`: lo que se puede mandar, con su límite (caracteres en «texto», bytes en lo demás; None, sin límite).
    `ventana_horas`: horas para responder tras el último entrante (None, sin plazo)."""

    tipos: Mapping[str, int | None] = field(default_factory=lambda: {"texto": None})
    adjuntos_por_mensaje: int = 1
    plantillas: bool = False
    ventana_horas: int | None = None
    iniciar_conversacion: bool = False
    acuses_entrega: bool = False
    acuses_lectura: bool = False
    hilos: bool = False
    responder_a: bool = False

    def admite(self, tipo: str) -> bool:
        return tipo in self.tipos

    def limite_de(self, tipo: str) -> int | None:
        return self.tipos.get(tipo)

    def a_dict(self) -> dict:
        return {**asdict(self), "tipos": dict(self.tipos)}


@dataclass(frozen=True)
class AdjuntoEntrante:
    id_externo: str = ""
    url: str = ""
    nombre: str = ""
    mime: str = ""


@dataclass(frozen=True)
class EntranteNormalizado:
    """`id_identidad` es lo único obligatorio de la persona: `telefono` y `correo` son opcionales y solo sirven para
    empatar con un contacto. `hilo`, en canales con hilos."""

    id_externo: str
    id_identidad: str
    nombre: str = ""
    telefono: str = ""
    correo: str = ""
    tipo: str = "texto"
    cuerpo: str = ""
    adjuntos: tuple[AdjuntoEntrante, ...] = ()
    momento: datetime | None = None
    id_respuesta_a: str = ""
    hilo: str = ""


@dataclass(frozen=True)
class EstadoNormalizado:
    """`estado`: un valor de `EstadoEntrega` («enviado», «entregado», «leido», «fallido»)."""

    id_externo: str
    estado: str
    error: str = ""


@dataclass(frozen=True)
class ResultadoEnvio:
    ok: bool
    id_externo: str = ""
    error: str = ""
    reintentable: bool = False
    espera_segundos: int = 0

    @classmethod
    def enviado(cls, id_externo: str = "") -> "ResultadoEnvio":
        return cls(True, id_externo=id_externo)

    @classmethod
    def reintentar(cls, error: str, espera_segundos: int = 0) -> "ResultadoEnvio":
        return cls(False, error=error, reintentable=True, espera_segundos=espera_segundos)

    @classmethod
    def definitivo(cls, error: str) -> "ResultadoEnvio":
        return cls(False, error=error)


@dataclass(frozen=True)
class Ventana:
    abierta: bool = True
    cierra_en: datetime | None = None
    requiere_plantilla: bool = False


@dataclass(frozen=True)
class Salud:
    ok: bool
    detalle: str = ""


class Canal:
    """Una clase por canal, sin estado: una instancia por proceso. Lo que varía por cuenta vive en `bandeja.config` y en
    `credenciales_de(bandeja)`."""

    slug = ""
    nombre = ""
    capacidades = Capacidades()

    def verificar_webhook(self, request, bandeja) -> bool:
        """¿La petición es de verdad del canal? Lee `request.body`. Sin implementar, ningún webhook entra."""
        return False

    def id_evento(self, request, cuerpo: bytes) -> str:
        """Lo que hace único a un evento. Por defecto, el contenido: el mismo reenvío trae los mismos bytes."""
        return hashlib.sha256(cuerpo).hexdigest()

    def decodificar(self, cuerpo: bytes):
        """Del crudo guardado a lo que recibe `normalizar`."""
        return json.loads(cuerpo)

    def normalizar(self, payload, bandeja) -> list:
        raise NotImplementedError

    def normalizar_identidad(self, id_externo: str, bandeja) -> str:
        """El `id_externo` de quien se escribe primero, en la misma forma que le da `normalizar` a lo que esa persona
        manda: si no, su respuesta caería en otra identidad. Puede lanzar `ValidationError({"id_externo": …})`."""
        return id_externo.strip()

    def enviar(self, mensaje) -> ResultadoEnvio:
        """Una excepción cuenta como falla reintentable. `mensaje.clave_envio` es la llave de idempotencia."""
        raise NotImplementedError

    def descargar_adjunto(self, adjunto) -> bytes:
        raise NotImplementedError

    def ventana(self, conversacion) -> Ventana:
        """Sale de `capacidades.ventana_horas`; un canal con reglas propias lo reemplaza."""
        horas = self.capacidades.ventana_horas
        if horas is None:
            return Ventana()
        if conversacion.ultimo_entrante_en is None:
            return Ventana(abierta=False, requiere_plantilla=self.capacidades.plantillas)
        cierra = conversacion.ultimo_entrante_en + timedelta(hours=horas)
        if cierra <= timezone.now():
            return Ventana(abierta=False, cierra_en=cierra, requiere_plantilla=self.capacidades.plantillas)
        return Ventana(cierra_en=cierra)

    def sin_verificar(self, identidad) -> str:
        """Por qué no está probado que esta identidad sea quien dice, o «». Una así no empata ni se liga a un contacto, y lo
        que manda no publica `bandeja.mensaje_recibido`: ninguna regla reacciona a un remitente que pudo falsificarse."""
        return ""

    def solo_personas(self, conversacion) -> str:
        """Por qué aquí solo contesta una persona en su pantalla, o «». Sin bot, y ninguna vía de agente puede responder."""
        return self.sin_verificar(conversacion.identidad)

    def ping(self, bandeja) -> Salud:
        raise NotImplementedError

    def plantillas(self, bandeja) -> list[dict]:
        """Las plantillas que puede usar la bandeja, si el canal tiene."""
        return []


_registro: dict[str, Canal] = {}


def registrar(clase: type[Canal]) -> type[Canal]:
    """Registra el canal; se llama en el `ready()` de su app. Sirve como decorador."""
    if not clase.slug:
        raise ImproperlyConfigured(f"{clase.__name__}: un canal necesita `slug`.")
    actual = _registro.get(clase.slug)
    if actual is not None and type(actual) is not clase:
        raise ImproperlyConfigured(f"El canal {clase.slug!r} ya lo registró {type(actual).__name__}.")
    _registro[clase.slug] = clase()
    return clase


def quitar(slug: str) -> None:
    """Para las pruebas."""
    _registro.pop(slug, None)


def obtener(slug: str) -> Canal:
    try:
        return _registro[slug]
    except KeyError:
        raise CanalDesconocido(f"El canal {slug!r} no está instalado en este CRM.") from None


def de_bandeja(bandeja) -> Canal:
    return obtener(bandeja.canal)


def disponibles() -> dict[str, Canal]:
    return dict(_registro)


def credenciales_de(bandeja) -> dict:
    """Los secretos de la cuenta. Viven fuera de la base y de las acciones: en DJANGOM["BANDEJA_CREDENCIALES"], un dict
    por nombre de credencial o una función(bandeja) → dict."""
    fuente = ajuste("BANDEJA_CREDENCIALES", {})
    if callable(fuente):
        return fuente(bandeja) or {}
    return fuente.get(bandeja.credencial, {}) if bandeja.credencial else {}
