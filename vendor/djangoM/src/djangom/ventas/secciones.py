"""Lo que otros módulos cuelgan de ventas sin que ventas sepa de ellos: secciones del detalle y filtros del listado.

    # ready() de djangom.pagos (o del proyecto):
    from djangom.ventas.secciones import registrar_filtro, registrar_seccion
    registrar_seccion("Cobros", "djangom/pagos/de_la_venta.html", permiso="pagos.ver", orden=10,
                      contexto=lambda request, venta: {"saldo": saldo_de(venta)})
    registrar_filtro("con_saldo", "Con saldo", lambda request, qs: qs.filter(...), permiso="pagos.ver")

Secciones: el mismo contrato que djangom.contactos.secciones (la plantilla recibe `venta`, `request` y lo que devuelva
`contexto`; se pinta en una `dm-tarjeta` con su título después de las entregas; si no pinta nada, no aparece).
Filtros: el listado los ofrece en «Mostrar» (`?extra=<clave>`) y aplica `aplicar(request, qs)` al queryset ya filtrado.
"""

from collections.abc import Callable
from dataclasses import dataclass

from django.template.loader import render_to_string
from django.utils.safestring import mark_safe
from django.utils.text import slugify

from djangom import permisos
from djangom.contactos.secciones import Seccion, SeccionPintada


@dataclass(frozen=True)
class Filtro:
    clave: str
    texto: str
    aplicar: Callable
    permiso: str = ""


_secciones: dict[str, Seccion] = {}
_filtros: dict[str, Filtro] = {}


def registrar_seccion(
    titulo: str, plantilla: str, *, clave: str = "", orden: int = 100, permiso: str = "", contexto=None
) -> Seccion:
    """Declara una sección del detalle de la venta. Registrar otra vez la misma clave la reemplaza."""
    clave = clave or slugify(titulo)
    if not clave:
        raise ValueError("La sección necesita una clave o un título con letras.")
    seccion = Seccion(clave, titulo, plantilla, orden, permiso, contexto)
    _secciones[clave] = seccion
    return seccion


def quitar_seccion(clave: str) -> None:
    _secciones.pop(clave, None)


def pintar_secciones(request, venta) -> list[SeccionPintada]:
    pintadas = []
    for seccion in sorted(_secciones.values(), key=lambda s: s.orden):
        if seccion.permiso and not permisos.puede(request.user, seccion.permiso):
            continue
        extra = seccion.contexto(request, venta) if seccion.contexto else {}
        html = render_to_string(seccion.plantilla, {"venta": venta, **(extra or {})}, request=request)
        if html.strip():
            pintadas.append(SeccionPintada(seccion.clave, seccion.titulo, mark_safe(html)))  # noqa: S308 - lo pinta el motor
    return pintadas


def registrar_filtro(clave: str, texto: str, aplicar: Callable, *, permiso: str = "") -> Filtro:
    """Declara un filtro del listado («Con saldo»). Registrar otra vez la misma clave lo reemplaza."""
    filtro = Filtro(clave, texto, aplicar, permiso)
    _filtros[clave] = filtro
    return filtro


def quitar_filtro(clave: str) -> None:
    _filtros.pop(clave, None)


def filtros_de(request) -> dict[str, Filtro]:
    """Los filtros que este usuario puede usar, por clave."""
    return {f.clave: f for f in _filtros.values() if not f.permiso or permisos.puede(request.user, f.permiso)}
