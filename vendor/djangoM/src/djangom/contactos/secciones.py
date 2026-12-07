"""Secciones que otros módulos cuelgan del detalle de un contacto (ventas, pagos, cotizaciones…), sin que contactos
sepa de ellos.

    # apps.py de djangom.ventas (o del proyecto), en ready():
    from djangom.contactos.secciones import registrar_seccion
    registrar_seccion("Ventas", "djangom/ventas/del_contacto.html", permiso="ventas.ver", orden=10,
                      contexto=lambda request, contacto: {"pedidos": Pedido.objects.filter(cliente=contacto)[:20]},
                      condicion=lambda request, contacto: contacto.es_cliente)

Cada sección es una pestaña del detalle (`?pestana=<clave>`, con su título) y solo se pinta la activa: `contexto` no
se llama mientras la sección no esté abierta. La pestaña aparece si el usuario tiene `permiso`
(djangom.permisos.puede) y si `condicion(request, contacto)` da verdadero. Que la plantilla no pinte nada ya no la
oculta (hasta 0.2 sí): lo que decida si aplica a este contacto va en `condicion`, que debe ser barata porque corre
en cada pestaña.

La plantilla recibe `contacto`, `request` y lo que devuelva `contexto(request, contacto)`; se pinta dentro de una
`dm-tarjeta` con su título.

`acciones` (opcional) es otra plantilla, con ese mismo contexto, que se pinta a la derecha del título y en su mismo
renglón, como «Agregar dirección» en Direcciones: el botón «Nuevo pendiente» va ahí y no pegado a la tabla dentro de
la plantilla (hatch-crm 2026-10-27). Si no pinta nada, el título queda solo.

    registrar_seccion("Pendientes", "crm/pendientes_del_cliente.html", acciones="crm/pendientes_acciones.html")

Un proyecto que prefiera hacerlo en plantilla extiende `djangom/contactos/detalle.html` y llena el bloque
`secciones_extra` (va al final de la pestaña «Datos»).
"""

from collections.abc import Callable
from dataclasses import dataclass

from django.template.loader import render_to_string
from django.utils.safestring import SafeString, mark_safe
from django.utils.text import slugify

from djangom import permisos


@dataclass(frozen=True)
class Seccion:
    clave: str
    titulo: str
    plantilla: str
    orden: int = 100
    permiso: str = ""
    contexto: Callable | None = None
    condicion: Callable | None = None
    acciones: str = ""

    def visible(self, request, objeto) -> bool:
        """¿Este usuario ve la sección para este objeto? Sin pintarla: permiso y `condicion`."""
        if self.permiso and not permisos.puede(request.user, self.permiso):
            return False
        return self.condicion is None or bool(self.condicion(request, objeto))


@dataclass(frozen=True)
class SeccionPintada:
    clave: str
    titulo: str
    html: SafeString
    acciones: SafeString = mark_safe("")  # noqa: S308 - vacío

    @property
    def ancla(self) -> str:
        return f"seccion-{self.clave}"


_registro: dict[str, Seccion] = {}

# Pestañas propias del detalle: una sección con esa clave chocaría con ellas en ?pestana=.
RESERVADAS = frozenset({"datos", "actividades", "documentos", "historial"})


def registrar_seccion(
    titulo: str,
    plantilla: str,
    *,
    clave: str = "",
    orden: int = 100,
    permiso: str = "",
    contexto: Callable | None = None,
    condicion: Callable | None = None,
    acciones: str = "",
) -> Seccion:
    """Declara una sección del detalle. Registrar otra vez la misma clave la reemplaza (como registrar_modulo).

    `acciones`: ruta de una plantilla que se pinta con el mismo contexto a la derecha del título (ver arriba)."""
    clave = clave or slugify(titulo)
    if not clave:
        raise ValueError("La sección necesita una clave o un título con letras.")
    if clave in RESERVADAS:
        raise ValueError(f"«{clave}» es una pestaña propia del detalle; dale otra clave a la sección.")
    seccion = Seccion(clave, titulo, plantilla, orden, permiso, contexto, condicion, acciones)
    _registro[clave] = seccion
    return seccion


def quitar_seccion(clave: str) -> None:
    _registro.pop(clave, None)


def secciones() -> list[Seccion]:
    """Las registradas, por `orden` y, a igual orden, en el orden en que se registraron."""
    return sorted(_registro.values(), key=lambda s: s.orden)


def visibles(request, contacto) -> list[Seccion]:
    """Las secciones que este usuario ve para este contacto, en orden y sin pintar."""
    return [s for s in secciones() if s.visible(request, contacto)]


def pintar(seccion: Seccion, request, contacto) -> SeccionPintada:
    """Una sección ya pintada para el contacto; aquí, y solo aquí, se llama su `contexto`."""
    extra = seccion.contexto(request, contacto) if seccion.contexto else {}
    datos = {"contacto": contacto, **(extra or {})}
    html = render_to_string(seccion.plantilla, datos, request=request)
    acciones = render_to_string(seccion.acciones, datos, request=request).strip() if seccion.acciones else ""
    return SeccionPintada(seccion.clave, seccion.titulo, mark_safe(html), mark_safe(acciones))  # noqa: S308 - lo pinta el motor
