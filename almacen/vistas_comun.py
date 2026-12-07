"""Piezas comunes de las pantallas de almacén: permisos de la plantilla, enlaces a otras áreas y cómo se nombra un
movimiento del libro de djangom.inventario (tipo COEBSA y documento de origen enlazado)."""

from django.core.exceptions import ValidationError
from django.db.models import Q, Sum
from django.urls import NoReverseMatch, reverse
from djangom.inventario.models import Movimiento, Tipo

from nucleo.empresa import empresa_activa
from nucleo.roles import puede_accion

from .servicios import almacen_de

# Días que un apartado activo puede llevar antes de pintarse en rojo. El original lo leía de
# configuracion.dias_maximos_prestamo (15 por defecto); nucleo.Parametros aún no lo tiene.
DIAS_MAXIMOS_PRESTAMO = 15


def url(nombre: str, *args) -> str:
    """reverse() o "" si esa pantalla (de otra área) todavía no existe."""
    try:
        return reverse(nombre, args=args)
    except NoReverseMatch:
        return ""


def permisos_de(request) -> dict:
    u = request.user
    return {
        "editar": puede_accion(u, "inventario", "editar") or puede_accion(u, "inventario", "crear"),
        "costos": puede_accion(u, "costos", "ver"),
        "movimientos": puede_accion(u, "movimientos", "ver"),
    }


def almacen_activo(request):
    """El almacén de la empresa activa; None con «Todas» (lectura consolidada de todas las empresas)."""
    empresa = empresa_activa(request)
    return almacen_de(empresa) if empresa is not None else None


def quien(request) -> str:
    return request.user.get_full_name() or request.user.get_username()


def nombre_usuario(usuario) -> str:
    return (usuario.get_full_name() or usuario.get_username()) if usuario else ""


def sin_pagina(request) -> dict:
    return {k: v for k, v in request.GET.items() if k not in ("pagina", "exportar")}


def mensaje_de(error: ValidationError) -> str:
    return " ".join(error.messages)


# Movimientos


def _documento_de_origen(objeto) -> tuple[str, str, str]:
    """(etiqueta del tipo, texto del documento, url) según el documento que originó el movimiento."""
    etiqueta = objeto._meta.label_lower
    if etiqueta == "almacen.apartado":
        if objeto.origen == "cotizacion_aceptada" and objeto.cotizacion_id:
            return "venta", str(objeto.cotizacion), url("comercial:cotizacion_detalle", objeto.cotizacion_id)
        if objeto.origen == "remision" and objeto.remision_id:
            return "remision", str(objeto.remision), url("operacion:remision_detalle", objeto.remision_id)
        if objeto.orden_trabajo_id:
            return "ot", str(objeto.orden_trabajo), url("operacion:ot_detalle", objeto.orden_trabajo_id)
    if etiqueta == "operacion.ordentrabajo":
        return "ot", str(objeto), url("operacion:ot_detalle", objeto.pk)
    if etiqueta == "operacion.remision":
        return "remision", str(objeto), url("operacion:remision_detalle", objeto.pk)
    if etiqueta == "comercial.cotizacion":
        return "venta", str(objeto), url("comercial:cotizacion_detalle", objeto.pk)
    if etiqueta == "djangom_compras.recepcion":
        return "compra", str(objeto.orden), url("compras:orden_detalle", objeto.orden_id)
    if etiqueta == "djangom_compras.ordencompra":
        return "compra", str(objeto), url("compras:orden_detalle", objeto.pk)
    if etiqueta == "djangom_inventario.conteo":
        return "conteo", objeto.folio, url("almacen:conteo", objeto.pk)
    return "", str(objeto), ""


ETIQUETAS = {
    ("entrada", "compra"): "Entrada por compra",
    ("entrada", "remision"): "Entrada por devolución",
    ("salida", "venta"): "Salida por venta",
    ("salida", "remision"): "Salida por remisión",
    ("salida", "ot"): "Salida a orden de trabajo",
    ("ajuste+", "conteo"): "Entrada por inventario físico",
    ("ajuste-", "conteo"): "Salida por inventario físico",
    ("ajuste+", ""): "Entrada por ajuste",
    ("ajuste-", ""): "Salida por ajuste",
}


def describir(movimientos) -> None:
    """Anota en cada movimiento `etiqueta`, `neto` (con signo; 0 en un traspaso), `doc_texto`, `doc_url` y `empresa`
    (la razón social dueña del almacén). Los movimientos deben venir con prefetch_related("referencia")."""
    for m in movimientos:
        almacen = m.origen if m.origen_id else m.destino
        m.empresa = getattr(almacen, "razon_social", None)
        clase, texto, enlace = "", m.referencia_texto, ""
        objeto = m.referencia if m.referencia_tipo_id else None
        if objeto is not None:
            clase, texto, enlace = _documento_de_origen(objeto)
        m.neto = m.signo_en(None)
        tipo = m.tipo
        if tipo == Tipo.AJUSTE:
            tipo = "ajuste+" if m.destino_id else "ajuste-"
        if m.tipo == Tipo.TRASPASO:
            m.etiqueta = f"Traspaso {m.origen.clave} → {m.destino.clave}"
        else:
            base = ETIQUETAS.get((tipo, clase)) or ETIQUETAS.get((tipo, "")) or m.get_tipo_display()
            m.etiqueta = f"Reverso de {base.lower()}" if m.es_reverso else base
        if not texto and m.tipo == Tipo.AJUSTE:
            texto = "Ajuste manual"
        m.doc_texto, m.doc_url = texto, enlace
        m.es_entrada = m.neto > 0


def anotar_existencia_resultante(movimientos, almacen=None) -> None:
    """`resultante`: la existencia del producto (en `almacen` o en todos) justo después de cada movimiento (una
    consulta por renglón; shortcut: va bien con páginas de 25, con libros de cientos de miles convendría una ventana
    SQL)."""
    entra = Q(destino=almacen) if almacen is not None else Q(destino__isnull=False)
    sale = Q(origen=almacen) if almacen is not None else Q(origen__isnull=False)
    for m in movimientos:
        hasta = Movimiento.objects.filter(producto_id=m.producto_id, pk__lte=m.pk)
        sumas = hasta.aggregate(mas=Sum("cantidad", filter=entra), menos=Sum("cantidad", filter=sale))
        m.resultante = (sumas["mas"] or 0) - (sumas["menos"] or 0)
