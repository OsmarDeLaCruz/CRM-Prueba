"""ROOT_URLCONF del catálogo de componentes (tests/componentes/): la muestra de siempre (tests/ui_muestra_urls.py), el
índice `/muestra/c/` y `/muestra/c/<nombre>/` de cada módulo descubierto, más su `RAIZ` si la trae.

Sin espacio de nombres: lo que un componente incluya de otro urlconf (con sus propios `app_name`) se resuelve igual que
en su urlconf de origen. Por eso las rutas propias de cada componente se nombran `<nombre>` y `<nombre>_<algo>`."""

from django.shortcuts import render
from django.urls import include, path

from tests import componentes, ui_muestra_urls


def indice(request):
    lista = [
        {"nombre": nombre, "titulo": m.TITULO, "resumen": m.RESUMEN, "ruta": componentes.ruta(nombre)}
        for nombre, m in componentes.modulos().items()
    ]
    return render(request, "componentes/_indice.html", {"componentes": lista})


urlpatterns = [*ui_muestra_urls.urlpatterns, path("muestra/c/", indice, name="componentes")]
for _nombre, _modulo in componentes.modulos().items():
    urlpatterns.append(path(f"muestra/c/{_nombre}/", include(_modulo.urlpatterns)))
    urlpatterns += getattr(_modulo, "RAIZ", [])
