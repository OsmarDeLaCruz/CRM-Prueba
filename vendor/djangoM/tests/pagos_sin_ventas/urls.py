from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("pagos/", include("djangom.pagos.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("entrar/", lambda request: HttpResponse("login"), name="login"),
]
