"""Rutas de $paquete.

Una hoja de djangom.hoja se monta con `path("cuentas/", HojaCuentas.urls())`; el filtro de periodo
(`djangom.periodo.periodo_de`), los permisos (`permisos.requiere`) y los folios (`djangom.folios.servicios.siguiente`)
se usan desde las vistas.
"""

from django.urls import include, path
from django.views.generic import RedirectView

from djangom.adjuntos.media import servir_media

# Lo subido se sirve con sesión y una regla por carpeta, {"logos/": callable(usuario, ruta) -> bool}; sin regla,
# solo el administrador. Nunca se publica MEDIA_URL directo (djangom.adjuntos.media).
REGLAS_MEDIA = {}

urlpatterns = [
    path("", include("djangom.web.urls")),
    path("", include("django.contrib.auth.urls")),
    path("cuenta/", include("djangom.web.urls_cuenta")),
    path("media/<path:ruta>", servir_media(REGLAS_MEDIA), name="media"),
    path("", RedirectView.as_view(pattern_name="mi_cuenta"), name="inicio"),
]
