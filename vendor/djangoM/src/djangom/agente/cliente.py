"""La llamada a la API de Anthropic del bucle de agente: llave, modelo, precio, reintentos y consumo.

Misma política que el paso «ia» de djangom.automatizaciones (`automatizaciones/ia.py`): la llave del cliente
(DJANGOM["ANTHROPIC_API_KEY"]) solo se le pasa al SDK y se limpia de todo mensaje de error; un timeout no se reintenta
porque la llamada pudo cobrarse; sin conexión, 429 y 5xx sí, dos veces. No se importa de allá para que `agente` no
dependa de que `automatizaciones` esté instalada.

shortcut: la política de reintentos está copiada de `automatizaciones/ia.py`; cuando esa tarea se toque, que su paso
«ia» llame a `llamar` de aquí y quede una sola.
"""

import time
from decimal import ROUND_HALF_UP, Decimal

from djangom.conf import ajuste

MODELOS = {"rapido": "claude-haiku-5-5", "potente": "claude-sonnet-5-5"}
# USD por millón de tokens, de la tabla pública (2026-10). La caché se cobra aparte: escribirla, 1.25 veces la entrada;
# leerla, 0.1 veces. El proyecto corrige o agrega modelos con AGENTE_PRECIOS; un modelo sin precio no corre, porque sin
# precio no hay tope de gasto. La factura real es la de Anthropic.
PRECIOS = {
    "claude-haiku-5-5": {"entrada": "0.10", "salida": "0.50"},
    "claude-sonnet-5-5": {"entrada": "2", "salida": "10"},
}
CACHE_ESCRITA = Decimal("1.25")
CACHE_LEIDA = Decimal("0.1")
ESFUERZOS = ("low", "medium", "high")
# Sonnet 5.5 con su pensamiento y varios miles de tokens de salida pasa de un minuto.
TIMEOUT = 120
ESPERAS = (1, 3)  # segundos antes del 2.º y 3.er intento ante límite de tasa, 5xx o red
_MILLON = Decimal(1_000_000)


class ErrorDeAgente(Exception):
    """El agente no pudo correr (falta la llave, la API falló, un ajuste es inválido). El mensaje nunca trae la
    llave."""


def llave() -> str:
    valor = ajuste("ANTHROPIC_API_KEY", "")
    if not valor:
        raise ErrorDeAgente('Falta la llave de Anthropic del CRM: ponla en DJANGOM["ANTHROPIC_API_KEY"].')
    return valor


def _precios() -> dict:
    return {**PRECIOS, **ajuste("AGENTE_PRECIOS", {})}


def modelo_de(alias: str) -> str:
    """«rapido» (defecto) o «potente», o el id de un modelo que tenga precio."""
    if alias == "rapido":
        modelo = ajuste("AGENTE_MODELO", MODELOS["rapido"])
    elif alias == "potente":
        modelo = ajuste("AGENTE_MODELO_POTENTE", MODELOS["potente"])
    else:
        modelo = alias
    if modelo not in _precios():
        raise ErrorDeAgente(f"El modelo {modelo!r} no tiene precio en AGENTE_PRECIOS: sin precio no hay tope de gasto.")
    return modelo


def costo(modelo: str, uso: dict) -> Decimal:
    # Por llave: un proyecto que solo corrige «entrada» de un modelo conserva la «salida» de fábrica.
    precios = {**PRECIOS.get(modelo, {}), **ajuste("AGENTE_PRECIOS", {}).get(modelo, {})}
    entrada, salida = Decimal(str(precios["entrada"])), Decimal(str(precios["salida"]))
    bruto = (
        entrada * uso["entrada"]
        + entrada * CACHE_ESCRITA * uso["cache_escritos"]
        + entrada * CACHE_LEIDA * uso["cache_leidos"]
        + salida * uso["salida"]
    )
    return (bruto / _MILLON).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def costo_maximo(modelo: str, caracteres: int, max_tokens: int) -> Decimal:
    """Cota alta de una llamada: ~3 caracteres por token en español, todo cobrado como escritura de caché, y la salida
    entera (pensamiento incluido) hasta `max_tokens`."""
    return costo(modelo, {"entrada": 0, "cache_escritos": caracteres // 3 + 300, "cache_leidos": 0,
                          "salida": max_tokens})  # fmt: skip


def uso_de(respuesta) -> dict:
    uso = getattr(respuesta, "usage", None)

    def campo(nombre: str) -> int:
        return int(getattr(uso, nombre, 0) or 0)

    return {
        "entrada": campo("input_tokens"),
        "cache_escritos": campo("cache_creation_input_tokens"),
        "cache_leidos": campo("cache_read_input_tokens"),
        "salida": campo("output_tokens"),
    }


def esfuerzo(valor: str | None) -> str:
    elegido = valor or ajuste("AGENTE_ESFUERZO", "low")
    if elegido not in ESFUERZOS:
        raise ErrorDeAgente(f"Esfuerzo {elegido!r} inválido: usa {', '.join(ESFUERZOS)}.")
    return elegido


def crear_cliente(clave: str, timeout: float):
    import anthropic

    # max_retries=0: los reintentos son los de aquí, cortos y contados.
    return anthropic.Anthropic(api_key=clave, timeout=timeout, max_retries=0)


def limpiar(texto: str, clave: str) -> str:
    return (texto.replace(clave, "***") if clave else texto)[:300]


def _describir(error, clave: str) -> str:
    estado = getattr(error, "status_code", None)
    nombre = type(error).__name__ + (f" {estado}" if estado else "")
    return limpiar(f"{nombre}: {getattr(error, 'message', '') or error}", clave)


def dormir(segundos: float) -> None:
    time.sleep(segundos)


def llamar(clave: str, argumentos: dict):
    try:
        import anthropic
    except ImportError:
        raise ErrorDeAgente("Falta el SDK de Anthropic: instala djangom con el extra «ia».") from None
    timeout = float(ajuste("AGENTE_TIMEOUT", TIMEOUT))
    cliente = crear_cliente(clave, timeout)
    intentos = len(ESPERAS) + 1
    for intento in range(intentos):
        try:
            return cliente.messages.create(**argumentos)
        except anthropic.APITimeoutError:
            # Anthropic pudo generar y cobrar la respuesta que no llegó: reintentar la cobraría otra vez sin que quede
            # en ConsumoAgente ni la vean los topes.
            raise ErrorDeAgente(
                f"La API de Anthropic no respondió en {timeout:g} s; no se reintenta porque la llamada pudo cobrarse."
            ) from None
        except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError) as error:
            # Sin conexión, 429 y 5xx (529 incluido) no generan respuesta: reintentar no cobra dos veces.
            if intento + 1 < intentos:
                dormir(ESPERAS[intento])
                continue
            raise ErrorDeAgente(
                f"La API de Anthropic no respondió tras {intentos} intentos: {_describir(error, clave)}"
            ) from None
        except anthropic.APIError as error:
            raise ErrorDeAgente(f"La API de Anthropic rechazó la llamada: {_describir(error, clave)}") from None
    raise AssertionError("inalcanzable")
