"""Piezas que comparten las pantallas de clientes, proveedores y productos."""

import json
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponseNotAllowed
from django.urls import NoReverseMatch, reverse
from djangom import permisos

from nucleo.roles import bandera, puede_accion

POR_PAGINA = 25


def url_o_vacio(nombre: str, *args) -> str:
    """La URL de otra área si ya existe en esta versión; vacío si no (su agente aún no la construye)."""
    try:
        return reverse(nombre, args=args)
    except NoReverseMatch:
        return ""


def consulta_sin_pagina(request) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k not in ("pagina", "exportar") and v])


def solo_elegidas(request, qs):
    """Por POST (barra de selección), solo las filas elegidas («ids») dentro de `qs`, que ya trae alcance y filtros:
    un id ajeno no sale."""
    if request.method != "POST":
        return qs
    return qs.filter(pk__in=[i for i in request.POST.getlist("ids") if i.isdigit()])


def sin_exportar_por_post(request) -> HttpResponseNotAllowed | None:
    """La lista acepta POST solo para exportar las elegidas."""
    if request.method == "POST" and request.GET.get("exportar") != "1":
        return HttpResponseNotAllowed(["GET", "HEAD"])
    return None


def errores_a_form(form, error: ValidationError) -> None:
    """Un ValidationError de un servicio en el formulario: por campo si el form lo tiene, si no, general."""
    if hasattr(error, "error_dict"):
        for campo, errores in error.message_dict.items():
            form.add_error(campo if campo in form.fields else None, errores)
    else:
        form.add_error(None, error)


def llenar(action: str, titulo: str, prefijo: str = "", valores: dict | None = None) -> str:
    """data-dm-llenar del botón que abre un diálogo (djangom.ui dialogos.js): destino, título y valores."""
    datos = {"action": action, "titulo": titulo}
    for campo, valor in (valores or {}).items():
        datos[f"{prefijo}-{campo}"] = "" if valor is None else valor
    return json.dumps(datos, ensure_ascii=False)


def puede_editar_cliente(usuario, contacto) -> bool:
    """Edita Administración y Dirección, o quien tenga clientes.editar si el cliente es suyo o no tiene vendedor
    (especificación 4.3; en el original solo lo cuidaba la pantalla, defecto 19)."""
    if bandera(usuario, "es_admin"):
        return True
    return puede_accion(usuario, "clientes", "editar") and contacto.responsable_id in (None, usuario.pk)


def puede_editar_contacto(usuario, contacto) -> bool:
    if contacto.es_cliente and puede_editar_cliente(usuario, contacto):
        return True
    return contacto.es_proveedor and puede_accion(usuario, "proveedores", "editar")


def ve_contacto(usuario, contacto) -> bool:
    return (contacto.es_cliente and permisos.puede(usuario, "clientes.ver")) or (
        contacto.es_proveedor and permisos.puede(usuario, "proveedores.ver")
    )


def exigir(condicion: bool) -> None:
    if not condicion:
        raise Http404


def ver_costos(usuario) -> bool:
    return permisos.puede(usuario, "costos.ver")


def ver_precios(usuario) -> bool:
    """Precio de lista y margen sugerido: para quien cotiza o costea. Taller trabaja con el producto, no con su valor."""
    return permisos.puede(usuario, "cotizaciones.ver") or ver_costos(usuario)


def con_ciudad(qs):
    """`qs` de contactos con `ciudad`: el municipio de su dirección principal (o de la primera), que es la «Ciudad»
    del listado; vacío si no tiene direcciones. Por subconsulta: un join repetiría al contacto con varias."""
    from django.db.models import OuterRef, Subquery, Value
    from django.db.models.functions import Coalesce
    from djangom.contactos.models import Direccion

    principal = Direccion.objects.filter(contacto=OuterRef("pk")).order_by("-principal", "tipo", "pk")
    return qs.annotate(ciudad=Coalesce(Subquery(principal.values("municipio")[:1]), Value("")))


def ciudades(qs) -> list[str]:
    """Las ciudades distintas de `qs` (contactos), para el filtro."""
    return sorted(set(con_ciudad(qs).exclude(ciudad="").values_list("ciudad", flat=True)), key=str.casefold)


def filtro_ciudad(g) -> str:
    return (g.get("ciudad") or "").strip()[:120]
