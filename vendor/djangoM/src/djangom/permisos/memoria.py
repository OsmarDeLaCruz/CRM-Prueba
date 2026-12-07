"""Rol y permisos de cada usuario guardados entre peticiones en la caché compartida del proyecto.

Sin esto, cada página de cada módulo pagaba una consulta UNION a grupos y permisos (banco de carga, 2026-10-31: ~4 ms por
petición con un núcleo). Viene de cimejal (crm/cache.py), con versión global en vez de una por usuario.

Seguridad: cualquier cambio de grupos o permisos sube la versión y lo guardado deja de valer para todos los procesos al
instante, y otra vez al confirmarse la transacción: una petición que leyó la base antes del commit guarda bajo la versión
que vio al empezar, que para entonces ya no vale (consejo del 2026-10-31: sin eso, un rol revocado podía seguir
valiendo hasta el vencimiento). La llave lleva una huella del SECRET_KEY: dos proyectos en el mismo Redis no se leen. Por eso solo se enciende con una caché que comparten los workers (archivo, Redis, base); con la LocMem de
fábrica cada worker tiene la suya y una revocación hecha en uno no la vería otro. Lo que cambie por SQL directo, sin
señales, se corrige solo al vencer (PERMISOS_CACHE_SEGUNDOS, 300 por defecto).

Ajustes: PERMISOS_CACHE (None: según el backend; True o False lo fuerzan), PERMISOS_CACHE_SEGUNDOS.
"""

import logging
from contextlib import suppress
from functools import cache as _una_vez
from hashlib import sha256
from secrets import token_hex

from django.core.cache import caches
from django.core.cache.backends.db import BaseDatabaseCache
from django.db import DatabaseError, router, transaction

from ..conf import ajuste

VERSION = "djangom:permisos:version"
_LOCALES = ("django.core.cache.backends.locmem.LocMemCache", "django.core.cache.backends.dummy.DummyCache")
log = logging.getLogger(__name__)


def encendida() -> bool:
    forzada = ajuste("PERMISOS_CACHE", None)
    if forzada is not None:
        return bool(forzada)
    from django.conf import settings

    return settings.CACHES.get("default", {}).get("BACKEND", _LOCALES[0]) not in _LOCALES


def _version(cache) -> str:
    """La versión vigente. Aleatoria y no un contador: si la caché la expulsa, la nueva nunca coincide con una vieja,
    así que lo guardado antes de una revocación no puede volver a valer."""
    version = cache.get(VERSION)
    if version is None:
        cache.add(VERSION, token_hex(8), None)
        version = cache.get(VERSION)
    return version


@_una_vez
def _proyecto() -> str:
    from django.conf import settings

    return sha256(f"djangom.permisos:{settings.SECRET_KEY}".encode()).hexdigest()[:12]


def _llave(version, usuario_pk) -> str:
    return f"djangom:permisos:{_proyecto()}:{version}:{usuario_pk}"


def leer(usuario_pk) -> tuple[str | None, object]:
    """(versión, (nombres de grupo, códigos) guardados o None). La versión se lee antes que la base y se pasa tal cual a
    `guardar`: así lo leído antes de un commit nunca queda bajo una versión posterior. Apagada: (None, None)."""
    if not encendida():
        return None, None
    cache = caches["default"]
    version = _version(cache)
    return version, cache.get(_llave(version, usuario_pk))


def guardar(usuario_pk, version, valor) -> None:
    if version is not None and encendida():
        caches["default"].set(_llave(version, usuario_pk), valor, ajuste("PERMISOS_CACHE_SEGUNDOS", 300))


def _subir() -> None:
    """Consejo 2026-10-31: en el primer migrate, con PERMISOS_CACHE encendida y una DatabaseCache cuya tabla aún no
    existe, permisos.sincronizar asigna permisos a grupos (post_migrate → m2m_changed → invalidar) y `cache.set`
    lanzaba DatabaseError y tumbaba el migrate. Sin tabla no hay nada guardado que invalidar: se avisa y sigue. Solo
    DatabaseError: un Redis caído debe seguir fallando fuerte, porque entonces sí puede quedar un rol revocado vigente.
    El set va en su propio savepoint: en Postgres, su SELECT COUNT fallido dejaría abortada la transacción de fuera."""
    cache = caches["default"]
    if not isinstance(cache, BaseDatabaseCache):
        cache.set(VERSION, token_hex(8), None)
        return
    try:
        with transaction.atomic(using=router.db_for_write(cache.cache_model_class)):
            cache.set(VERSION, token_hex(8), None)
    except DatabaseError as error:
        log.warning("djangom.permisos: no se pudo invalidar la caché de permisos (%s).", error)


def invalidar(**kwargs) -> None:
    """Receptor de señales: todo lo guardado deja de valer para todos los procesos, ya y al confirmarse la transacción.
    Cambia la versión aunque la caché esté apagada ahora, por si se enciende a media marcha (pruebas con
    override_settings)."""
    if not encendida():
        # Apagada (LocMem, o una DatabaseCache cuya tabla aún no existe durante el primer migrate): nada que invalidar
        # que importe, y un fallo de la caché no debe tumbar la asignación de un rol (consejo 2026-10-31).
        with suppress(Exception):
            _subir()
        return
    _subir()
    transaction.on_commit(_subir, using=kwargs.get("using"))
