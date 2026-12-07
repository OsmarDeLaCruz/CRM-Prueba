"""Rutas y hojas de las pruebas de djangom.hoja (tests/test_hoja.py y tests/test_hoja_js.py usan este ROOT_URLCONF).

`HojaCuentas` es lo que declararía un CRM: módulo de permisos, columnas de cada editor, filtros, búsqueda, periodo,
orden, una columna que solo cambia quien administra y una regla por fila. `HojaLibre` no usa djangom.permisos.
"""

from pathlib import Path

from django.http import Http404, HttpResponse
from django.urls import path

import djangom
from djangom.hoja import Columna, Filtro, Hoja
from tests.app_prueba.models import Cuenta, Estado


class HojaCuentas(Hoja):
    modelo = Cuenta
    titulo = "Cuentas"
    modulo = "cuentas"
    columnas = [
        Columna("nombre", ancho=20),
        Columna("telefono", solo_lectura=True),
        Columna("cantidad"),
        Columna("saldo", editor="dinero"),
        Columna("vence"),
        Columna("estado"),
        Columna("activa"),
        Columna("responsable", ordenar_por="responsable__nombre"),
        Columna("linea", permiso="cuentas.administrar", ordenar_por="linea__nombre"),
        Columna("alta"),
    ]
    filtros = [Filtro("estado"), Filtro("linea"), Filtro("activa")]
    busqueda = ("nombre",)
    busqueda_telefono = ("telefono",)
    periodo = "alta"
    titulo_periodo = "Alta"
    orden = "nombre"
    campo_estado = "estado"
    por_pagina = 20

    def puede_editar(self, usuario, objeto, campo):
        """Regla por fila del proyecto: el saldo de una cuenta cancelada ya no se toca."""
        if campo == "saldo" and objeto.estado == Estado.CANCELADA:
            return False
        return super().puede_editar(usuario, objeto, campo)


class HojaLibre(Hoja):
    """Sin módulo: basta la sesión, y las filas son las de `queryset`."""

    modelo = Cuenta
    titulo = "Libre"
    nombre = "hoja_libre"
    columnas = [Columna("nombre"), Columna("saldo", editor="dinero")]

    def url_detalle(self, cuenta):
        return f"/cuentas/{cuenta.pk}/ficha/"


def entrar(request):
    return HttpResponse("login")


# Para el servidor en vivo de las pruebas en navegador: los estáticos de djangom tal cual, sin collectstatic.
RAIZ = Path(djangom.__file__).parent


def estatico(request, modulo, archivo):
    ruta = (RAIZ / modulo / "static" / "djangom" / modulo / archivo).resolve()
    if RAIZ not in ruta.parents or not ruta.is_file():
        raise Http404(archivo)
    tipo = "text/javascript" if ruta.suffix == ".js" else "text/css"
    return HttpResponse(ruta.read_bytes(), content_type=f"{tipo}; charset=utf-8")


urlpatterns = [
    path("cuentas/", HojaCuentas.urls()),
    path("libre/", HojaLibre.urls()),
    path("entrar/", entrar, name="login"),
    path("estaticos/djangom/<str:modulo>/<str:archivo>", estatico),
]
