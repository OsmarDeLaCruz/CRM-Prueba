"""Rutas de djangom.bandeja: `path("bandeja/", include("djangom.bandeja.urls"))`. El webhook de una bandeja queda en
`bandeja/webhook/<clave>/`."""

from django.urls import path

from . import vistas, webhook

app_name = "djangom_bandeja"

urlpatterns = [
    path("", vistas.lista, name="lista"),
    path("cambios/", vistas.cambios, name="cambios"),
    path("eventos/", vistas.eventos, name="eventos"),
    path("webhook/<uuid:clave>/", webhook.webhook, name="webhook"),
    path("adjunto/<int:pk>/", vistas.adjunto, name="adjunto"),
    path("<int:pk>/", vistas.conversacion, name="conversacion"),
    path("<int:pk>/<slug:operacion>/", vistas.operar, name="operar"),
    path("mensaje/<int:pk>/reintentar/", vistas.reintentar, name="reintentar"),
]
