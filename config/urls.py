from django.contrib import admin
from django.contrib.auth.decorators import login_not_required
from django.templatetags.static import static as estatico
from django.urls import include, path
from django.views.generic.base import RedirectView
from djangom.web.vistas import Entrar, Salir, admin_entrar

from comercial.vistas_levantamientos import publico as levantamiento_publico
from nucleo.media import media

urlpatterns = [
    path("entrar/", Entrar.as_view(), name="login"),
    path("salir/", Salir.as_view(), name="logout"),
    path("admin/login/", admin_entrar),
    path("admin/", admin.site.urls),
    path("favicon.ico", login_not_required(RedirectView.as_view(url=estatico("nucleo/favicon.svg"), permanent=True))),
    path("", include("djangom.web.urls")),
    path("", include("nucleo.urls")),
    # Formulario público del levantamiento: sin cuenta, por token.
    path("levantamiento/<str:token>/", levantamiento_publico, name="levantamiento_publico"),
    path("adjuntos/", include("nucleo.urls_adjuntos")),
    path("media/<path:ruta>", media, name="media"),
    path("paleta/", include("djangom.paleta.urls")),
    path("vistas/", include("djangom.vistas.urls")),
    # Cada área en su app; las pantallas que aún no existen responden «en construcción» (ver <app>/urls.py).
    path("comercial/", include("comercial.urls")),
    path("operacion/", include("operacion.urls")),
    path("almacen/", include("almacen.urls")),
    path("compras/", include("abasto.urls")),
    path("catalogos/", include("catalogos.urls")),
    # Antes que reportes/: su ruta «<clave>/» atraparía «asistente/».
    path("reportes/asistente/", include("reportes.urls_asistente")),
    path("reportes/", include("reportes.urls")),
    path("finanzas/", include("finanzas.urls")),
]
