"""Rutas del área «finanzas». Cada módulo de pantallas agrega aquí sus patrones antes de los del marco.

Van primero las rutas reales y al final las páginas «en construcción» del marco (nucleo.marco.urls_de_area): una
ruta real con la misma ruta y nombre gana al resolver, y reverse() da la misma URL con cualquiera de las dos.
"""

from nucleo.marco import urls_de_area

from . import urls_comisiones, urls_costos

app_name = "finanzas"

urlpatterns = [
    *urls_costos.urlpatterns,
    *urls_comisiones.urlpatterns,
    *urls_de_area("finanzas")[0],
]
