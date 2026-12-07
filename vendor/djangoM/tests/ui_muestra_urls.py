"""Vista de prueba para djangom.ui (tests/test_ui.py usa ROOT_URLCONF = "tests.ui_muestra_urls"): sirve la muestra de componentes.

`/muestra/riel/` es la misma muestra con el menú de todo CRM (riel y barra superior): 21 entradas en 6 secciones con
pie y logo, como coebsa; `?plano=1` da el riel de siempre (siete entradas sueltas y monograma). Pasa fechas_muestra (de hace 40 días
a dentro de 21) para el filtro |cuando. Con `?avisos=1` deja un mensaje de cada nivel, para ver cómo pinta la base los de
messages.
"""

from datetime import timedelta
from types import SimpleNamespace

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from djangom.ui.menu import Entrada, Marca, Seccion, marcar_activa

ENTRADAS = [
    Entrada("Inicio", "/", "home", atajo="i"),
    Entrada("Clientes", "/muestra/", "building", atajo="c"),
    Entrada("Contactos", "/muestra/riel/", "usuarios"),
    Entrada("Documentos", "/documentos/", "documento"),
    Entrada("Tareas", "/tareas/", "tareas"),
    Entrada("Reportes", "/reportes/", "reportes"),
    Entrada("Ajustes", "/ajustes/", "config"),
]

SECCIONES = [
    Entrada("Inicio", "/", "home", atajo="i"),
    Entrada("Tareas", "/tareas/", "tareas"),
    Seccion(
        "Comercial",
        [
            Entrada("Clientes", "/muestra/", "building", atajo="c"),
            Entrada("Contactos", "/muestra/riel/", "usuarios"),
            Entrada("Oportunidades", "/oportunidades/", "embudo"),
            Entrada("Cotizaciones", "/cotizaciones/", "documento"),
        ],
    ),
    Seccion(
        "Operación",
        [
            Entrada("Pedidos", "/pedidos/", "list"),
            Entrada("Agenda", "/agenda/", "calendar-grid"),
            Entrada("Visitas", "/visitas/", "visita"),
            Entrada("Incidencias", "/incidencias/", "alert"),
        ],
    ),
    Seccion(
        "Almacén",
        [
            Entrada("Existencias", "/existencias/", "archive"),
            Entrada("Movimientos", "/movimientos/", "refresh"),
            Entrada("Inventario físico", "/inventario/", "table"),
        ],
    ),
    Seccion(
        "Compras",
        [
            Entrada("Proveedores", "/proveedores/", "user"),
            Entrada("Órdenes de compra", "/ordenes/", "file"),
            Entrada("Recepciones", "/recepciones/", "download"),
        ],
    ),
    Seccion(
        "Catálogos",
        [
            Entrada("Productos", "/productos/", "board"),
            Entrada("Listas de precios", "/precios/", "sheet"),
        ],
    ),
    Seccion(
        "Análisis",
        [Entrada("Reportes", "/reportes/", "reportes"), Entrada("Indicadores", "/indicadores/", "analitica")],
    ),
]
PIE = [Entrada("Configuración", "/ajustes/", "config")]
# Logo genérico sin marca de cliente, en línea para no depender de un estático de prueba.
LOGO = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 40 40'%3E%3Crect width='40' height='40' "
    "rx='10' fill='%23e8edf3'/%3E%3Cpath d='M11 27 20 11l9 16z' fill='%231e232b'/%3E%3Ccircle cx='20' cy='23' r='3' "
    "fill='%23e8edf3'/%3E%3C/svg%3E"
)


def muestra(request):
    if request.GET.get("avisos"):
        messages.success(request, "Se guardó el registro.")
        messages.warning(request, "Faltan datos de contacto.")
        messages.error(request, "No se pudo enviar el correo.")
        messages.info(request, "Hay una versión nueva.")
    return render(request, "djangom/ui/muestra.html", {"fechas_muestra": _fechas()})


def _fechas():
    hoy = timezone.localdate()
    return [hoy + timedelta(days=dias) for dias in (-40, -2, 0, 1, 5, 21)]


def muestra_riel(request):
    """La muestra con riel y barra superior. Con `?anonimo=1` sin usuario; si no, con uno de relleno (sin base)."""
    if not request.GET.get("anonimo"):
        request.user = SimpleNamespace(
            pk=1, is_authenticated=True, get_full_name=lambda: "Ana Ruiz Salgado", get_username=lambda: "ana"
        )
    plano = bool(request.GET.get("plano"))
    return render(
        request,
        "djangom/ui/muestra_riel.html",
        {
            "menu": marcar_activa(ENTRADAS if plano else SECCIONES, request.path),
            "pie": None if plano else marcar_activa(PIE, request.path),
            "marca": Marca("AC", "Acme Comercial", "y Asociados", imagen=None if plano else LOGO),
            "migas": [("Clientes", "/muestra/"), ("Contactos", None), ("Ana Ruiz Salgado", None)],
            "rol": "Dirección",
            "fechas_muestra": _fechas(),
        },
    )


def salir(request):
    return HttpResponse("salió")


urlpatterns = [
    path("muestra/", muestra, name="muestra"),
    path("muestra/riel/", muestra_riel, name="muestra_riel"),
    path("salir/", salir, name="logout"),
]
