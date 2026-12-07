from django.contrib.auth import views as auth_views
from django.urls import include, path

# Mismos prefijos que las pruebas de cada módulo (tests/*_urls.py). Lo que un CRM declara (hojas, tableros,
# importadores propios) va en carga/declaraciones.py, que agrega sus rutas a `extra`.
from carga.declaraciones import extra

urlpatterns = [
    path("", include("djangom.web.urls")),
    path("entrar/", auth_views.LoginView.as_view(template_name="carga/entrar.html"), name="login"),
    path("contactos/", include("djangom.contactos.urls")),
    path("catalogo/", include("djangom.catalogo.urls")),
    path("inventario/", include("djangom.inventario.urls")),
    path("ventas/", include("djangom.ventas.urls")),
    path("pagos/", include("djangom.pagos.urls")),
    path("compras/", include("djangom.compras.urls")),
    path("oportunidades/", include("djangom.embudo.urls")),
    path("actividades/", include("djangom.actividades.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("automatizaciones/", include("djangom.automatizaciones.urls")),
    *extra,
]
