"""Lectura de variables de entorno para los settings de producción: booleanos, listas, enteros y obligatorias.

Toda función recibe el entorno como un Mapping (`os.environ` en el proyecto, un dict en las pruebas). Una variable
obligatoria que falta en producción levanta ImproperlyConfigured con su nombre: el contenedor no arranca y el log de
Coolify dice qué poner, en vez de arrancar con valores de desarrollo (cimejal y Creativo: una SQLite efímera dentro
del contenedor y un healthcheck sano mientras el dominio respondía 400).
"""

import ipaddress
from collections.abc import Mapping

from django.core.exceptions import ImproperlyConfigured

VERDADEROS = {"1", "true", "yes", "si", "sí", "on"}
FALSOS = {"0", "false", "no", "off"}


def booleano(env: Mapping[str, str], nombre: str, defecto: bool = False) -> bool:
    """`1/true/yes/si/sí/on` es verdadero y `0/false/no/off` falso. Vacía es el defecto: `SECURE_SSL_REDIRECT=` sin
    valor en Coolify no debe apagar HTTPS. Otra cosa es un error de escritura."""
    valor = env.get(nombre, "").strip().lower()
    if not valor:
        return defecto
    if valor in VERDADEROS:
        return True
    if valor in FALSOS:
        return False
    raise ImproperlyConfigured(f"{nombre}={env[nombre]!r} no es un sí o un no (usa 1 o 0).")


def lista(env: Mapping[str, str], nombre: str, defecto: str = "") -> list[str]:
    """Valores separados por comas, sin espacios ni vacíos."""
    return [parte.strip() for parte in env.get(nombre, defecto).split(",") if parte.strip()]


def entero(env: Mapping[str, str], nombre: str, defecto: int) -> int:
    valor = env.get(nombre, "").strip()
    if not valor:
        return defecto
    try:
        return int(valor)
    except ValueError:
        raise ImproperlyConfigured(f"{nombre}={valor!r} no es un número entero.") from None


def es_produccion(env: Mapping[str, str]) -> bool:
    """Producción es todo lo que no trae DEBUG=1: olvidar la variable nunca deja el sitio en modo de depuración."""
    return not booleano(env, "DEBUG", False)


def obligatoria(env: Mapping[str, str], nombre: str, que_es: str) -> str:
    valor = env.get(nombre, "").strip()
    if not valor:
        raise ImproperlyConfigured(f"Falta {nombre} en el entorno: {que_es} (o DEBUG=1 para desarrollo local).")
    return valor


def es_host_local(host: str) -> bool:
    """localhost, *.localhost, 0.0.0.0 o una IP de loopback: no es el dominio público del sistema."""
    host = host.strip().strip("[]").lower()
    if host in {"localhost", "0.0.0.0"} or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
