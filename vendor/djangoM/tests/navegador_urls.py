"""URLconf de las pruebas en navegador (tests/test_navegador_*.py): las apps de djangoM con pantallas, montadas como en un
CRM, más el tablero y la hoja de prueba y la página de la regresión de Creativo (tests/test_navegador_tablero.py)."""

from django.http import HttpResponse
from django.templatetags.static import static
from django.urls import include, path, resolve

from djangom.tablero import vistas as vistas_tablero
from tests.hoja_urls import HojaCuentas
from tests.tablero_urls import TableroEncargos


def pantalla_de_entrada(request):
    return HttpResponse("login")


def tablero_con_vecinos(request):
    """El tablero de encargos con vecinos que confunden a un script mal acotado: un bloque que no es formulario con los
    data-* de cobro.js y captura.js (Creativo: una tarjeta con `data-pedido` tumbó el JS de pedidos y, con él, el
    tablero), esos dos scripts cargados, y un segundo tablero (`#dm-tablero-roto`) cuyo arranque truena a propósito."""
    request.resolver_match = resolve("/encargos/tablero/")  # la vista arma la URL de mover con el nombre de la ruta
    respuesta = vistas_tablero.tablero(request, tablero=TableroEncargos)
    vecinos = (
        '<section class="dm-tarjeta" data-pedido="7" data-previa="/pagos/cobrar/previa/" data-calcular="/x/" '
        'data-buscar="/x/"><p>Pedido 7</p></section>'
        '<div data-dm-tablero id="dm-tablero-roto" data-dm-mover-url="/no/"><div data-dm-columnas>'
        "<div data-dm-lista></div></div></div>"
        f'<script src="{static("djangom/pagos/cobro.js")}" defer></script>'
        f'<script src="{static("djangom/documentos/captura.js")}" defer></script>'
    )
    respuesta.content = respuesta.content.replace(b"</main>", vecinos.encode() + b"</main>", 1)
    return respuesta


urlpatterns = [
    path("actividades/", include("djangom.actividades.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("asistente/", include("djangom.asistente.urls")),
    path("agentes/", include("djangom.acciones.urls_crm")),
    path("automatizaciones/", include("djangom.automatizaciones.urls")),
    path("bandeja/", include("djangom.bandeja.urls")),
    path("catalogo/", include("djangom.catalogo.urls")),
    path("comisiones/", include("djangom.comisiones.urls")),
    path("compras/", include("djangom.compras.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("oportunidades/", include("djangom.embudo.urls")),
    path("gastos/", include("djangom.gastos.urls")),
    path("inventario/", include("djangom.inventario.urls")),
    path("organizaciones/", include("djangom.organizacion.urls")),
    path("pagos/", include("djangom.pagos.urls")),
    path("paleta/", include("djangom.paleta.urls")),
    path("crm/portal/", include("djangom.portal.urls_crm")),
    path("pos/", include("djangom.pos.urls")),
    path("produccion/", include("djangom.produccion.urls")),
    path("proyectos/", include("djangom.proyectos.urls")),
    path("reportes/", include("djangom.reportes.urls")),
    path("servicio/", include("djangom.servicio.urls")),
    path("ventas/", include("djangom.ventas.urls")),
    path("vistas/", include("djangom.vistas.urls")),
    path("encargos/tablero/", include(TableroEncargos.rutas("encargos_tablero"))),
    path("cuentas/", HojaCuentas.urls()),
    path("pruebas/tablero-con-vecinos/", tablero_con_vecinos, name="tablero_con_vecinos"),
    path("entrar/", pantalla_de_entrada, name="login"),
]
