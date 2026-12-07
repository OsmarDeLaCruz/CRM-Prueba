"""Rutas del área «operacion». Cada módulo de pantallas agrega aquí sus patrones antes de los del marco.

Van primero las rutas reales y al final las páginas «en construcción» del marco (nucleo.marco.urls_de_area): una
ruta real con la misma ruta y nombre gana al resolver, y reverse() da la misma URL con cualquiera de las dos.
"""

from nucleo.marco import urls_de_area

from . import urls_base_instalada, urls_equipos, urls_ot, urls_remisiones

app_name = "operacion"

urlpatterns = [
    *urls_ot.urlpatterns,
    *urls_equipos.urlpatterns,
    *urls_remisiones.urlpatterns,
    *urls_base_instalada.urlpatterns,
    *urls_de_area("operacion")[0],
]
