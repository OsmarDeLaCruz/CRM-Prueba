from django.urls import include, path

urlpatterns = [path("automatizaciones/", include("djangom.automatizaciones.urls"))]
