"""System check de djangom.firmas: el tope por IP de la verificación pública vive en la caché por defecto.

- djangom_firmas.W001: con DEBUG=False y una caché por proceso (LocMemCache cuenta en cada worker, así que con N workers
  el tope es N veces el fijado; DummyCache no guarda nada y no hay tope), FIRMAS_VERIFICAR_POR_MINUTO no se cumple.
  Hace falta una caché compartida: Redis, Memcached o la de base de datos.
- djangom_firmas.E001: FIRMAS_CONTENIDO o FIRMAS_PUEDE_FIRMAR no es función ni ruta punteada que se importe a una función.
  Mal escrita, firmar daría un 500 en cada intento; así falla antes, en `check` y `migrate` del despliegue (gunicorn
  por sí solo no corre los checks).

Lo que este check no puede ver: detrás de un proxy, la IP del tope sale de djangom.web.seguridad.ip_cliente, que pide
WEB_PROXIES_DE_CONFIANZA (o TRUST_X_FORWARDED_FOR) bien puesto. Mal puesto, todos los visitantes llegan con la IP del
proxy y uno solo agota el tope para todos.
"""

from django.conf import settings
from django.core import checks
from django.utils.module_loading import import_string

from djangom.conf import ajuste
from djangom.web.checks import CACHES_LOCALES


def revisar_cache(app_configs=None, **kwargs):
    if settings.DEBUG:
        return []
    backend = getattr(settings, "CACHES", {}).get("default", {}).get("BACKEND", "")
    if backend not in CACHES_LOCALES:
        return []
    return [
        checks.Warning(
            f"La verificación pública de firmas limita las consultas por IP en la caché, y "
            f"{backend.rpartition('.')[2]} no la comparte entre procesos (DummyCache ni la guarda): el tope "
            "FIRMAS_VERIFICAR_POR_MINUTO no se cumple con varios workers.",
            hint="Usa en CACHES['default'] una caché compartida: Redis, Memcached o DatabaseCache. Detrás de un proxy, "
            "fija también WEB_PROXIES_DE_CONFIANZA.",
            id="djangom_firmas.W001",
        )
    ]


def revisar_ganchos(app_configs=None, **kwargs):
    errores = []
    for llave in ("FIRMAS_CONTENIDO", "FIRMAS_PUEDE_FIRMAR"):
        valor = ajuste(llave, None)
        if valor is None:
            continue
        try:
            funcion = import_string(valor) if isinstance(valor, str) else valor
        except ImportError as error:
            funcion, motivo = None, f"no se importa ({error})"
        else:
            motivo = f"{funcion!r} no es una función"
        if not callable(funcion):
            errores.append(
                checks.Error(
                    f"DJANGOM[{llave!r}]: {motivo}.",
                    hint="Pon una función o la ruta punteada a una, p. ej. «crm.firmas.puede_firmar».",
                    id="djangom_firmas.E001",
                )
            )
    return errores
