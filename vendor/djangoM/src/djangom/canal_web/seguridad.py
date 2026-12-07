"""Las tres revisiones de la superficie pública: origen, ficha y tope de tasa."""

import hashlib
import ipaddress
import time
import uuid
from urllib.parse import urlsplit

from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ValidationError

from djangom.conf import ajuste

SAL_FICHA = "djangom.canal_web.ficha.v1"
FICHA_MAX_CARACTERES = 512
VENTANA_SEGUNDOS = 60
TOPES = {
    "abrir": {"ip": 30},
    "enviar": {"ip": 60, "ficha": 20},
    "leer": {"ip": 600, "ficha": 60},
    "archivo": {"ip": 20, "ficha": 5},
    "descarga": {"ip": 120, "ficha": 30},
}


class FichaInvalida(Exception):
    """Alterada, vencida, de otra bandeja o revocada. Al visitante no se le dice cuál."""


class TasaNoDisponible(Exception):
    """La caché de los topes no responde: sin topes, esta superficie no se abre."""


def _es_local(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalizar_origen(texto) -> str:
    """El origen en la forma exacta en que lo manda un navegador; ValidationError si no es un origen. Nada de comodines,
    rutas ni credenciales. http solo en local: sobre http cualquiera en la red puede inyectar en esa página."""
    error = ValidationError(f"«{str(texto)[:100]}» no es un origen (https://www.ejemplo.com).", code="origen")
    if not isinstance(texto, str) or not texto.isascii() or any(c.isspace() or c in "*\\" for c in texto):
        raise error
    try:
        partes = urlsplit(texto)
        host, puerto = partes.hostname, partes.port
    except ValueError:
        raise error from None
    if partes.scheme not in ("http", "https") or not host or partes.username or partes.password:
        raise error
    if partes.path or partes.query or partes.fragment or texto.endswith(("#", "?")):
        raise error
    if partes.scheme == "http" and not _es_local(host):
        raise ValidationError(f"«{texto[:100]}»: fuera de local, el origen tiene que ser https.", code="origen")
    nombre = f"[{host}]" if ":" in host else host
    por_defecto = 80 if partes.scheme == "http" else 443
    return f"{partes.scheme}://{nombre}" + (f":{puerto}" if puerto not in (None, por_defecto) else "")


def origenes_de(bandeja) -> set[str]:
    """Los orígenes válidos de la bandeja. `config` también se escribe por `bandeja.editar_bandeja`, sin esta revisión: lo
    que no sea un origen se ignora, así que un error de captura cierra el paso en vez de abrirlo."""
    origenes = (bandeja.config or {}).get("origenes")
    validos = set()
    for origen in origenes if isinstance(origenes, list) else ():
        try:
            validos.add(normalizar_origen(origen))
        except ValidationError:
            continue
    return validos


def emitir_ficha(bandeja) -> str:
    """Una ficha para un visitante nuevo, con id aleatorio."""
    return signing.dumps({"b": bandeja.clave.hex, "v": uuid.uuid4().hex}, salt=SAL_FICHA)


def leer_ficha(bandeja, ficha: str) -> str:
    """El id del visitante si la ficha es buena y de esta bandeja; si no, FichaInvalida."""
    if not ficha or len(ficha) > FICHA_MAX_CARACTERES:
        raise FichaInvalida
    try:
        datos = signing.loads(ficha, salt=SAL_FICHA, max_age=int(ajuste("CANAL_WEB_TOKEN_HORAS", 168)) * 3600)
    except signing.BadSignature:
        raise FichaInvalida from None
    if not isinstance(datos, dict) or datos.get("b") != bandeja.clave.hex or not datos.get("v"):
        raise FichaInvalida
    return datos["v"]


def _ahora() -> float:
    return time.time()


def _tope(alcance: str, medida: str) -> int | None:
    propio = ajuste("CANAL_WEB_TOPES", {}).get(alcance, {})
    return propio.get(medida, TOPES[alcance].get(medida))


def espera_de_tasa(alcance: str, medida: str, valor: str) -> int | None:
    """Cuenta una petición. Los segundos por esperar si ya pasó de su tope; None si sigue. Ventana fija por minuto: un
    pico de hasta el doble en la frontera es aceptable, porque el tope frena el abuso sostenido."""
    tope = _tope(alcance, medida)
    if tope is None:
        return None
    ahora = _ahora()
    huella = hashlib.sha256(valor.encode()).hexdigest()[:32]
    llave = f"djangom_canal_web:{alcance}:{medida}:{huella}:{int(ahora // VENTANA_SEGUNDOS)}"
    try:
        cache.add(llave, 0, timeout=VENTANA_SEGUNDOS * 2)
        try:
            cuenta = cache.incr(llave)
        except ValueError:  # la llave salió de la caché entre add e incr
            cache.set(llave, 1, timeout=VENTANA_SEGUNDOS * 2)
            cuenta = 1
    except Exception as error:
        raise TasaNoDisponible from error
    if cuenta <= tope:
        return None
    return int(VENTANA_SEGUNDOS - ahora % VENTANA_SEGUNDOS) + 1
