"""Rutas públicas del widget: `path("canal-web/", include("djangom.canal_web.urls"))`. `<clave>` es la de la bandeja."""

from django.urls import path

from . import api

app_name = "djangom_canal_web"

urlpatterns = [
    path("<uuid:clave>/abrir/", api.abrir, name="abrir"),
    path("<uuid:clave>/enviar/", api.enviar, name="enviar"),
    path("<uuid:clave>/mensajes/", api.mensajes, name="mensajes"),
    path("<uuid:clave>/archivo/", api.archivo, name="archivo"),
    path("<uuid:clave>/archivo/<int:pk>/", api.descarga, name="descarga"),
]
