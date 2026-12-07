"""Las herramientas del agente: una por acción del catálogo que el usuario puede correr, más las extra de quien llama.

Nombres: la API solo admite `^[a-zA-Z0-9_-]{1,64}$`, y las acciones llevan punto. El único mapeo es `nombre_api`
(`ventas.enviar` → `ventas__enviar`); la vuelta sale de un diccionario armado sobre el catálogo entero, nunca de
reemplazar texto, y un choque de nombres es error de configuración.

Cada llamada pasa por `acciones.ejecutar`: permiso, alcance, esquema, «no encontrado» y bitácora son del ejecutor. Un
nombre que el agente inventa pero que es una acción real también va al ejecutor, que la niega y la anota. Lo que
vuelve al modelo es dato: el error trae solo el mensaje del ejecutor (que no confirma lo ajeno), y una falla inesperada
solo dice que quedó en la bitácora.
"""

import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatchcase

from django.core.exceptions import ImproperlyConfigured

from djangom import acciones
from djangom.acciones import registro
from djangom.acciones.salida import a_json
from djangom.conf import ajuste

NOMBRE_API = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
DESCRIPCION_MAX = 1000
log = logging.getLogger("djangom.agente")


def nombre_api(accion: str) -> str:
    """`ventas.enviar` → `ventas__enviar`. Un nombre que no cabe en el formato de la API es error de configuración."""
    nombre = accion.replace(".", "__")
    if not NOMBRE_API.match(nombre):
        raise ImproperlyConfigured(f"La acción {accion!r} no cabe como herramienta ({nombre!r}: hasta 64 caracteres).")
    return nombre


def _inverso() -> dict[str, str]:
    vuelta: dict[str, str] = {}
    for nombre in registro.todas_por_nombre():
        api = nombre_api(nombre)
        if api in vuelta:
            raise ImproperlyConfigured(f"{nombre!r} y {vuelta[api]!r} dan la misma herramienta {api!r}.")
        vuelta[api] = nombre
    return vuelta


def accion_de(nombre: str) -> str | None:
    """La acción detrás de una herramienta, o None si no es ninguna."""
    return _inverso().get(nombre)


@dataclass(frozen=True)
class Herramienta:
    """Una herramienta que no es acción del catálogo: «pasar a humano» del chatbot, buscar en el conocimiento.

    `funcion(entrada: dict)` devuelve un dato JSON; un ErrorDeAccion vuelve como error con su mensaje. Si escribe en
    el CRM, que lo haga con `acciones.ejecutar`: aquí no hay permiso ni bitácora. `contamina`: lo que devuelve es
    texto de terceros. `termina`: tras correrla, el bucle se detiene (el bot se calla)."""

    nombre: str
    descripcion: str
    esquema: dict
    funcion: Callable[[dict], object]
    contamina: bool = False
    termina: bool = False


@dataclass
class Paso:
    """Una llamada a herramienta y lo que resultó, en JSON: va al historial de la conversación y a la pantalla.

    `estado`: ok, error, confirmacion (una persona debe aprobarla) u omitido (no se corrió: tope de pasos)."""

    herramienta: str
    accion: str
    entrada: dict
    estado: str
    salida: object = None
    confirmacion: int | None = None
    ejecucion: int | None = None
    contaminado: bool = False
    termina: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.estado == "ok"

    def a_dict(self) -> dict:
        return asdict(self)


def _esquema_estricto(esquema: dict) -> tuple[dict, bool]:
    """El esquema en la forma que admite `strict` (sin topes numéricos ni de longitud, que pasan a la descripción; el
    ejecutor los valida igual). Si no se puede convertir, va sin `strict`."""
    if not ajuste_estricto():
        return esquema, False
    try:
        import anthropic
    except ImportError:
        from .cliente import ErrorDeAgente

        raise ErrorDeAgente("Falta el SDK de Anthropic: instala djangom con el extra «ia».") from None
    try:
        return anthropic.transform_schema(esquema), True
    except (ValueError, TypeError):
        return esquema, False


def ajuste_estricto() -> bool:
    return bool(ajuste("AGENTE_HERRAMIENTAS_ESTRICTAS", True))


def _descripcion(definicion: registro.Accion) -> str:
    base = f"Acción «{definicion.nombre}» del CRM (efecto: {definicion.efecto.value})."
    texto = f"{base} {definicion.descripcion}".strip() if definicion.descripcion else base
    return texto[:DESCRIPCION_MAX]


def disponibles(usuario, excluir: tuple[str, ...] = ()) -> list[registro.Accion]:
    """Las acciones del catálogo que el usuario puede correr por la vía en curso, sin las de `excluir` (patrones).
    Va dentro de `contexto.usar`: el catálogo filtra por el alcance de esa vía."""
    return [a for a in acciones.catalogo(usuario) if not any(fnmatchcase(a.nombre, p) for p in excluir)]


def definiciones(lista: list[registro.Accion], extras: tuple[Herramienta, ...]) -> list[dict]:
    """La lista `tools` de la API, en orden estable (catálogo por nombre, después las extra) para la caché."""
    tools = []
    for definicion in lista:
        esquema, estricto = _esquema_estricto(definicion.esquema())
        tool = {"name": nombre_api(definicion.nombre), "description": _descripcion(definicion), "input_schema": esquema}
        if estricto:
            tool["strict"] = True
        tools.append(tool)
    nombres = {t["name"] for t in tools}
    for extra in extras:
        if not NOMBRE_API.match(extra.nombre) or "__" in extra.nombre or extra.nombre in nombres:
            raise ImproperlyConfigured(
                f"Herramienta extra {extra.nombre!r}: letras, números, - y _ (sin «__», que es de las acciones)."
            )
        esquema, estricto = _esquema_estricto(extra.esquema)
        tool = {"name": extra.nombre, "description": extra.descripcion[:DESCRIPCION_MAX], "input_schema": esquema}
        if estricto:
            tool["strict"] = True
        tools.append(tool)
        nombres.add(extra.nombre)
    return tools


def _error(mensaje: str, tipo: str, **mas) -> dict:
    return {"error": tipo, "mensaje": mensaje, **mas}


def ejecutar_accion(
    nombre: str, usuario, entrada, *, confirmacion: int | None = None, contaminantes: tuple[str, ...] = (),
    aviso_confirmacion: str = "",
) -> Paso:  # fmt: skip
    """Corre la acción con el ejecutor, dentro del contexto en curso, y devuelve el Paso. No lanza."""
    herramienta = nombre_api(nombre)
    if not isinstance(entrada, dict):
        return Paso(herramienta, nombre, {}, "error", _error("La entrada debe ser un objeto JSON.", "EntradaInvalida"))
    try:
        hecho = acciones.ejecutar(nombre, usuario, entrada, confirmacion=confirmacion)
    except acciones.RequiereConfirmacion as error:
        mensaje = (aviso_confirmacion or AVISO_CONFIRMACION).format(id=error.confirmacion, accion=nombre)
        return Paso(herramienta, nombre, entrada, "confirmacion",
                    _error(mensaje, "RequiereConfirmacion", confirmacion=error.confirmacion),
                    confirmacion=error.confirmacion)  # fmt: skip
    except acciones.ErrorDeAccion as error:
        mas = {"errores": error.errores} if error.errores else {}
        return Paso(herramienta, nombre, entrada, "error", _error(error.mensaje, type(error).__name__, **mas))
    except Exception:
        log.exception("La acción %s falló dentro del agente", nombre)
        return Paso(herramienta, nombre, entrada, "error",
                    _error("La acción falló por un error interno; quedó en la bitácora.", "ErrorInterno"))  # fmt: skip
    contaminado = any(fnmatchcase(nombre, p) for p in contaminantes) or _ejecucion_contaminada(hecho.ejecucion)
    return Paso(herramienta, nombre, entrada, "ok", hecho.salida, ejecucion=hecho.ejecucion, contaminado=contaminado)


AVISO_CONFIRMACION = (
    "No se ejecutó: el CRM pide que una persona apruebe esta llamada (confirmación {id}). No la repitas: avisa que "
    "queda pendiente de aprobación."
)


def _ejecucion_contaminada(ejecucion: int | None) -> bool:
    """La acción leyó texto de terceros si su Ejecucion quedó marcada: `contexto.contaminar()` dentro de la acción no
    sale del `usar` del ejecutor, pero la bitácora sí lo anota."""
    if ejecucion is None:
        return False
    from djangom.acciones.models import Ejecucion

    return bool(Ejecucion.objects.filter(pk=ejecucion).values_list("contaminado", flat=True).first())


def ejecutar_extra(extra: Herramienta, entrada) -> Paso:
    if not isinstance(entrada, dict):
        entrada = {}
    try:
        valor = a_json(extra.funcion(entrada))
    except acciones.ErrorDeAccion as error:
        return Paso(extra.nombre, extra.nombre, entrada, "error", _error(error.mensaje, type(error).__name__))
    except Exception:
        log.exception("La herramienta %s falló dentro del agente", extra.nombre)
        return Paso(extra.nombre, extra.nombre, entrada, "error",
                    _error("La herramienta falló por un error interno.", "ErrorInterno"))  # fmt: skip
    return Paso(extra.nombre, extra.nombre, entrada, "ok", valor, contaminado=extra.contamina, termina=extra.termina)


def correr(nombre: str, entrada, usuario, *, extras: dict[str, Herramienta], **opciones) -> Paso:
    """La herramienta `nombre` que pidió el modelo: extra, acción (aunque no se le haya ofrecido) o desconocida."""
    if nombre in extras:
        return ejecutar_extra(extras[nombre], entrada)
    accion = accion_de(nombre)
    if accion is None:
        datos = entrada if isinstance(entrada, dict) else {}
        return Paso(nombre, "", datos, "error", _error(f"No existe la herramienta {nombre!r}.", "AccionDesconocida"))
    return ejecutar_accion(accion, usuario, entrada, **opciones)


def como_texto(valor, limite: int) -> str:
    texto = json.dumps(valor, ensure_ascii=False, default=str)
    if len(texto) > limite:
        texto = texto[:limite] + f" …[recortado: {len(texto) - limite} caracteres más; pide menos filas o un detalle]"
    return texto
