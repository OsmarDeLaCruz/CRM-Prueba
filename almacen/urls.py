"""Rutas del área «almacen». Cada módulo de pantallas agrega aquí sus patrones antes de los del marco.

Van primero las rutas reales y al final las páginas «en construcción» del marco (nucleo.marco.urls_de_area): una
ruta real con la misma ruta y nombre gana al resolver, y reverse() da la misma URL con cualquiera de las dos.
"""

from nucleo.marco import urls_de_area

from . import urls_inventario

app_name = "almacen"

urlpatterns = [
    *urls_inventario.urlpatterns,
    *urls_de_area("almacen")[0],
]
