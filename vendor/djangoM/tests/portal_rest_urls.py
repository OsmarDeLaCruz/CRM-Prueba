"""Las rutas de las pruebas del portal más la API REST de acciones: el agente escribe por una y el cliente lee por otra."""

from django.urls import include, path

from tests.portal_urls import urlpatterns as del_portal

urlpatterns = [*del_portal, path("api/acciones/", include("djangom.acciones.urls"))]
