"""Piezas comunes de las pantallas de finanzas y reportes: alcance «solo lo propio» y periodo opcional."""

from djangom import periodo as dm_periodo
from djangom import permisos

from nucleo.roles import bandera, solo_lo_propio


def solo_propias(usuario, modulo: str) -> bool:
    """¿El rol del usuario solo ve sus filas en `modulo` («P» de la matriz)? El superusuario ve todo."""
    if usuario.is_superuser:
        return False
    rol = permisos.rol_de(usuario)
    return bool(rol) and any(solo_lo_propio(r.clave, modulo) for r in rol.partes)


def administra(usuario) -> bool:
    """Dirección o Administración: las únicas que ven las ventas por costear y todas las comisiones."""
    return bandera(usuario, "es_direccion") or bandera(usuario, "es_admin")


def periodo_opcional(request, g=None):
    """El periodo pedido por GET (o en `g`) o None si no se pidió ninguno (lista sin filtro de fecha)."""
    g = request.GET if g is None else g
    if not any(g.get(c) for c in dm_periodo.CLAVES_PERIODO):
        return None
    return dm_periodo.periodo_de(g, defecto=None)


def moneda_por_separado(filas) -> list[tuple[str, object]]:
    """[(moneda, total)] ordenado con MXN primero, de filas {"moneda", "total"} de un values().annotate()."""
    return sorted(((f["moneda"], f["total"]) for f in filas), key=lambda par: (par[0] != "MXN", par[0]))


def consulta_sin_pagina(request) -> str:
    """Los filtros GET de la página, sin `pagina` ni `formato`, para los enlaces de paginación y descarga."""
    datos = request.GET.copy()
    for clave in ("pagina", "formato"):
        datos.pop(clave, None)
    return datos.urlencode()
