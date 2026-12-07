"""El marco de navegación: qué hay en el riel, en qué área vive cada pantalla, su permiso y su atajo.

Una sola declaración (MENU) da el riel de djangoM (`djangom/ui/_riel.html`), las migas de la barra superior, los
accesos de Inicio y las rutas de cada área. Mientras un área no
tenga su app, `urls_de_area` le da una página «en construcción» por entrada, con el nombre de URL definitivo
(`comercial:cotizaciones`…). Cuando llegue la app del área, `config/urls.py` incluye sus urls en vez de estas,
conservando `app_name` y los nombres: el menú no cambia.
"""

from dataclasses import dataclass

from django.urls import NoReverseMatch, path, reverse
from djangom import permisos
from djangom.ui import menu as dm_menu

from .roles import bandera, es_interno


@dataclass(frozen=True)
class Entrada:
    nombre: str
    url: str  # nombre de URL con su namespace
    modulo: str  # permiso «<modulo>.ver» para verla
    icono: str
    ruta: str = ""  # ruta dentro del área (solo para la página en construcción)
    descripcion: str = ""
    atajo: str = ""  # una letra: «g» y luego ésta (la paleta los atiende y `?` los lista). Sin choques: test_marco.
    bandera: str = ""  # además del módulo, una bandera de nucleo.roles (el forecast se quita por cuenta sin quitar el CRM)
    requiere: str = ""  # además, «<modulo>.ver» de otro módulo (el asistente vive dentro de Reportes)


@dataclass(frozen=True)
class Grupo:
    titulo: str  # la sección del riel, el área en las migas y el encabezado de los accesos de Inicio
    entradas: tuple[Entrada, ...]


# Áreas: namespace de URL y prefijo de ruta.
AREAS: dict[str, str] = {
    "comercial": "comercial/",
    "operacion": "operacion/",
    "almacen": "almacen/",
    "compras": "compras/",
    "catalogos": "catalogos/",
    "reportes": "reportes/",
    "finanzas": "finanzas/",
}

INICIO = Entrada("Inicio", "inicio", "", "home", atajo="i")
CONFIGURACION = Entrada("Configuración", "configuracion:inicio", "configuracion", "config",
                        descripcion="Razones sociales, parámetros, términos y usuarios.")

MENU: tuple[Grupo, ...] = (
    Grupo("Comercial", (
        Entrada("Cotizaciones", "comercial:cotizaciones", "cotizaciones", "documento", "cotizaciones/",
                "Cotizaciones a clientes.", "c"),
        Entrada("CRM", "comercial:crm", "crm", "embudo", "crm/", "Oportunidades por etapa.", "o"),
        Entrada("Forecast", "comercial:forecast", "crm", "analitica", "crm/forecast/", "Pronóstico de cierre.", "f",
                bandera="ver_forecast"),
        Entrada("Levantamientos", "comercial:levantamientos", "levantamientos", "tareas", "levantamientos/",
                "Visitas y levantamientos en sitio.", "v"),
        Entrada("Solicitudes del portal", "comercial:solicitudes_portal", "cotizaciones", "mail",
                "solicitudes-portal/", "Lo que piden los clientes desde el portal."),
    )),
    Grupo("Operación", (
        Entrada("Órdenes de trabajo", "operacion:ordenes_trabajo", "ordenes_trabajo", "list", "ordenes-trabajo/",
                "Ensamble y reparación en taller.", "t"),
        Entrada("Remisiones", "operacion:remisiones", "remisiones", "file", "remisiones/", "Entregas a clientes.", "e"),
        Entrada("Equipos", "operacion:equipos", "equipos", "target", "equipos/", "Equipos de los clientes.", "q"),
    )),
    Grupo("Almacén", (
        Entrada("Inventario", "almacen:inventario", "inventario", "archive", "inventario/", "Existencias por almacén.", "n"),
        Entrada("Movimientos", "almacen:movimientos", "movimientos", "refresh", "movimientos/",
                "Entradas, salidas y ajustes.", "m"),
        Entrada("Material no inventariado", "almacen:no_inventariado", "inventario", "archive", "no-inventariado/",
                "Piezas especiales y material sin inventario."),
    )),
    Grupo("Compras", (
        Entrada("Órdenes de compra", "compras:ordenes", "ordenes_compra", "table", "ordenes/",
                "Órdenes a proveedores.", "p"),
        Entrada("Solicitudes de compra", "compras:solicitudes", "ordenes_compra", "sheet", "solicitudes/",
                "Lo que se pide comprar.", "s"),
        Entrada("Facturas de proveedor", "compras:facturas", "ordenes_compra", "file", "facturas/",
                "Facturas recibidas, su vencimiento y su pago.", requiere="costos"),
    )),
    Grupo("Catálogos", (
        Entrada("Clientes", "catalogos:clientes", "clientes", "building", "clientes/", "Empresas y contactos.", "l"),
        Entrada("Proveedores", "catalogos:proveedores", "proveedores", "usuarios", "proveedores/",
                "Proveedores y sus datos fiscales.", "d"),
        Entrada("Productos", "catalogos:productos", "productos", "gift", "productos/", "Bombas, refacciones y servicios.", "u"),
    )),
    Grupo("Finanzas y reportes", (
        Entrada("Reportes", "reportes:inicio", "reportes", "reportes", "", "Ventas, compras y operación.", "r"),
        Entrada("Asistente", "djangom_asistente:inicio", "asistente", "activity", "",
                "Pregunta en lenguaje natural sobre ventas, forecast, inventario y cotizaciones.", "a",
                requiere="reportes"),
        Entrada("Costos", "finanzas:costos", "costos", "pie", "costos/", "Costeo de cotizaciones y órdenes."),
        Entrada("Comisiones", "finanzas:comisiones", "comisiones", "award", "comisiones/", "Comisiones de ventas."),
    )),
)

PORTAL = Entrada("Portal", "portal:inicio", "portal", "home")


def entradas() -> list[tuple[str, Entrada]]:
    """(área, entrada) de cada pantalla con ruta de área, en el orden del menú."""
    return [(e.url.split(":")[0], e) for g in MENU for e in g.entradas if e.url.split(":")[0] in AREAS]


def urls_de_area(area: str):
    """(urlpatterns, app_name) para `include()`: una página en construcción por cada entrada del área."""
    from .vistas import en_construccion

    patrones = [
        path(e.ruta, en_construccion, {"entrada": e, "area": area}, name=e.url.split(":")[1])
        for a, e in entradas()
        if a == area
    ]
    return patrones, area


NOMBRE_AREA = {"comercial": "Comercial", "operacion": "Operación", "almacen": "Almacén", "compras": "Compras",
               "catalogos": "Catálogos", "reportes": "Reportes", "finanzas": "Finanzas"}


@dataclass(frozen=True)
class EntradaVisible:
    nombre: str
    href: str
    icono: str
    activo: bool
    descripcion: str
    grupo: str
    atajo: str = ""


def _href(entrada: Entrada) -> str:
    try:
        return reverse(entrada.url)
    except NoReverseMatch:
        return ""


def puede_ver(usuario, entrada: Entrada) -> bool:
    if entrada is INICIO:
        return es_interno(usuario)
    if entrada is CONFIGURACION:
        return permisos.puede(usuario, "configuracion.ver") or permisos.puede(usuario, "usuarios.ver")
    if entrada is PORTAL:
        return not es_interno(usuario) and permisos.puede(usuario, "portal.ver")
    if entrada.bandera and not bandera(usuario, entrada.bandera):
        return False
    if entrada.requiere and not permisos.puede(usuario, entrada.requiere, "ver"):
        return False
    return permisos.puede(usuario, entrada.modulo, "ver")


def menu(usuario, ruta: str) -> dict:
    """El menú de `usuario` filtrado por permisos, con la sección de `ruta` marcada:

    - "riel": para `_riel.html`, Inicio o Portal suelto y luego una djangom.ui.menu.Seccion por grupo con lo visible.
    - "pie": [Entrada] de Configuración, abajo del riel y fuera de su desplazamiento (vacía sin permiso).
    - "grupos": [(titulo, [EntradaVisible], abierto)] para los accesos de Inicio.
    - "inicio", "configuracion", "portal": su EntradaVisible o None. "activa": la EntradaVisible marcada o None.

    Gana la entrada de ruta más larga (`marcar_activa`): «CRM» (/comercial/crm/) no se marca en Forecast
    (/comercial/crm/forecast/); Inicio ("/") solo en "/"."""
    sueltas = [(g.titulo, e) for g in MENU for e in g.entradas if puede_ver(usuario, e)]
    cabeza = [("", e) for e in (INICIO, PORTAL) if puede_ver(usuario, e)]
    pie = [("", CONFIGURACION)] if puede_ver(usuario, CONFIGURACION) else []
    todas = [(grupo, e, _href(e)) for grupo, e in cabeza + sueltas + pie]
    todas = [(grupo, e, href) for grupo, e, href in todas if href]
    # Se marca la lista plana de una vez: gana la ruta más larga entre todas, también la del pie.
    planas = dm_menu.marcar_activa([dm_menu.Entrada(e.nombre, href, e.icono, atajo=e.atajo or None)
                                    for _, e, href in todas], ruta)  # fmt: skip
    del_riel = {e: r for (_, e, _), r in zip(todas, planas, strict=True)}
    visibles = {e: EntradaVisible(e.nombre, href, e.icono, del_riel[e].activa, e.descripcion, grupo, e.atajo)
                for grupo, e, href in todas}  # fmt: skip
    riel = [del_riel[e] for _, e in cabeza if e in del_riel]
    grupos = []
    for g in MENU:
        lista = [visibles[e] for e in g.entradas if e in visibles]
        if lista:
            grupos.append((g.titulo, lista, any(v.activo for v in lista)))
            riel.append(dm_menu.Seccion(g.titulo, [del_riel[e] for e in g.entradas if e in del_riel]))
    return {
        "riel": riel,
        "pie": [del_riel[e] for _, e in pie if e in del_riel],
        "grupos": grupos,
        "inicio": visibles.get(INICIO),
        "configuracion": visibles.get(CONFIGURACION),
        "portal": visibles.get(PORTAL),
        "activa": next((v for v in visibles.values() if v.activo), None),
    }


def migas(menu_usuario: dict, final=None) -> list[tuple[str, str | None]]:
    """[(texto, url|None)] para `{% barra_superior %}`: área › pantalla, derivadas de la entrada activa del menú.

    `final` (texto, o lista de (texto, url|None)) se agrega después: la ficha pasa su folio como `miga` en el contexto.
    Con `final`, la pantalla queda como enlace a su lista; sin él, es la página actual."""
    activa = menu_usuario.get("activa")
    lista: list[tuple[str, str | None]] = []
    if activa:
        if activa.grupo:
            lista.append((activa.grupo, None))
        lista.append((activa.nombre, activa.href))
    if final:
        lista += [(final, None)] if isinstance(final, str) else [tuple(m) for m in final]
    return lista
