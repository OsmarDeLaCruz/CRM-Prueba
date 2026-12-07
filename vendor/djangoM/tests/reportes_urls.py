"""Rutas de las pruebas y capturas de djangom.reportes: `ROOT_URLCONF = "tests.reportes_urls"`."""

from django.urls import include, path

from tests.embudo_urls import entrar, marco

urlpatterns = [
    path("reportes/", include("djangom.reportes.urls")),
    path("entrar/<int:pk>/", entrar),
    path("marco/", marco),
]
