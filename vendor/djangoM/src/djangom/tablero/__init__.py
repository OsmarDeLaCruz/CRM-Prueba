"""Tablero kanban genérico: columnas = estados, tarjetas = registros, con arrastrar y soltar y «Mover a…» por teclado.

Estado: en incubación (docs/dominio.md). Junta los dos tableros probados en uso real: Creativo (producción de
pedidos, SortableJS con el dedo, menú «Mover a otra etapa», 409 si otra persona ya lo movió) y cimejal (prospectos
por etapa, «Mover a» en el menú de la tarjeta, la tarjeta vuelve a su lugar si el servidor no lo guarda). Aquí no hay
modelos: el proyecto declara su tablero y el cambio de estado lo hace su propia función de servicio.

App de Django (`djangom.tablero`, label `djangom_tablero`; necesita `djangom.ui` y `djangom.permisos`):

    INSTALLED_APPS = [..., "djangom.permisos", "djangom.ui", "djangom.tablero"]

    from djangom.tablero import Columna, MovimientoNegado, Tablero

    class TableroPedidos(Tablero):
        titulo = "Producción"
        queryset = Pedido.objects.select_related("cliente")
        campo = "estatus"                           # o columna_de(objeto) para columnas calculadas
        columnas = [Columna("pendiente", "Pendiente"), Columna("proceso", "En proceso", "activo"),
                    Columna("terminado", "Terminado", "bien")]
        plantilla_tarjeta = "crm/pedidos/_tarjeta.html"   # recibe `objeto`
        orden = ("fecha", "pk")                     # dentro de cada columna
        limite = 60                                 # tarjetas por columna; las demás, en «ver más»
        permiso_ver = "pedidos.ver"
        permiso_mover = "pedidos.editar"

        def mover(self, objeto, destino, usuario):
            # valida, guarda y audita; MovimientoNegado("texto") para negarse
            return servicios.cambiar_estatus(objeto, destino, usuario=usuario)

        def url_mas(self, request, columna):
            return f"{reverse('pedidos')}?estatus={columna.valor}"

    urlpatterns = [path("produccion/", include(TableroPedidos.rutas("produccion"))), ...]

Columnas que salen de la base, filtros arriba y una columna que pide datos antes de recibir la tarjeta:

    class TableroVentas(Tablero):
        filtros = FiltrosVentas                     # forms.Form con el GET; filtrar(qs, datos, request) lo aplica

        def columnas_para(self, request):           # en cada petición; rutas() no las pide al cargar las URL
            return [Columna(str(e.pk), e.nombre, pide=MotivoForm if e.perdida else None) for e in Etapa.activas()]

        def mover(self, objeto, destino, usuario, datos=None):   # datos: el cleaned_data de MotivoForm
            ...

Soltar en una columna con `pide` abre un <dialog> con ese form; solo al enviarlo se mueve, y cancelar devuelve la
tarjeta. `plantilla` (por defecto djangom/tablero/tablero.html, con el bloque `barra`) deja sumar pestañas o botones.

`rutas(nombre)` da la página del tablero (GET, nombre `nombre`) y el endpoint de mover (POST `mover/`, nombre
`<nombre>_mover`). Mover responde con `djangom.web.vistas.responder`: JSON a fetch (lo que usa tablero.js), 204 +
HX-Redirect a htmx y aviso + redirect a un formulario normal. El detalle de la API está en `nucleo.Tablero`.

La página extiende `DJANGOM["PLANTILLA_BASE"]` (o `djangom/base.html`) y carga `djangom/tablero/tablero.css`,
`vendor/Sortable.min.js` (SortableJS 1.15.6, MIT, THIRD_PARTY_NOTICES.md) y `tablero.js`, que usa window.djangomUi.
"""

# Lo que toca vistas y modelos se importa al usarse: Django importa este paquete antes de tener listas las apps.
_PEREZOSOS = {"Columna": "nucleo", "MovimientoNegado": "nucleo", "Tablero": "nucleo", "Tarjeta": "nucleo"}

__all__ = list(_PEREZOSOS)


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
