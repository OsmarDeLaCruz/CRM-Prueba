"""System check de djangom.sinconexion: lo que el service worker importa con `importScripts` sale del propio origen."""

from django.core import checks
from django.templatetags.static import static


def _ajena(url: str) -> bool:
    return not url.startswith("/") or url.startswith("//")


@checks.register(checks.Tags.security)
def revisar_importaciones(app_configs=None, **kwargs):
    """`SINCONEXION_PUSH` y `cola.js` (bajo STATIC_URL) entran al SW con importScripts: un script de otro origen
    correría con el alcance del sitio entero. Solo rutas del sitio (las absolutas no se pueden comparar con el origen
    al arrancar: el SW además las rechaza en el navegador)."""
    from . import ajustes

    errores = []
    push = ajustes.push()
    if push and _ajena(push):
        errores.append(checks.Error(
            f"SINCONEXION_PUSH apunta fuera del sitio ({push}): el service worker lo importaría con importScripts.",
            hint="Usa True (el de djangom.bandeja), un estático o una ruta que empiece con /.",
            id="djangom_sinconexion.E001",
        ))  # fmt: skip
    cola = static("djangom/sinconexion/cola.js")  # sin reverse(): el check corre aunque las URLs no estén montadas
    if _ajena(cola):
        errores.append(checks.Error(
            f"STATIC_URL es de otro origen ({cola}): el service worker importaría cola.js desde ahí.",
            hint="Sirve los estáticos desde el mismo sitio (STATIC_URL = \"/static/\") para usar djangom.sinconexion. "
            "Si confías en ese CDN con el alcance del sitio entero, silencia el check con "
            "SILENCED_SYSTEM_CHECKS = [\"djangom_sinconexion.E002\"].",
            id="djangom_sinconexion.E002",
        ))  # fmt: skip
    return errores
