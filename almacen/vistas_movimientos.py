"""Kardex de un producto y libro de movimientos (todas las entradas, salidas, ajustes y traspasos), con periodo de
mes o rango y exportación a Excel. El libro es de djangom.inventario; con empresa activa se ve solo lo de su almacén,
con «Todas» todo, con la empresa de cada renglón."""

from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.db.models import Q, prefetch_related_objects
from django.shortcuts import get_object_or_404, render
from djangom.catalogo.models import Producto
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Movimiento, Tipo
from djangom.periodo import periodo_de
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import paginar

from nucleo.empresa import empresa_activa, filtrar_por_empresa

from .forms_inventario import FiltroMovimientos
from .models import Apartado, EstadoApartado
from .vistas_comun import (
    almacen_activo,
    anotar_existencia_resultante,
    describir,
    nombre_usuario,
    permisos_de,
    quien,
    sin_pagina,
)

CANTIDAD = {"tipo": "decimal", "decimales": 4}


@requiere("inventario.ver")
def producto_kardex(request, producto_pk):
    producto = get_object_or_404(Producto.objects.filter(inventariable=True).select_related("ficha__marca")
                                 .prefetch_related("ficha__ubicaciones__ubicacion__almacen"), pk=producto_pk)  # fmt: skip
    periodo = periodo_de(request.GET)
    almacen = almacen_activo(request)
    inicial, renglones = inventario.kardex(producto, almacen, periodo.desde, periodo.hasta)
    prefetch_related_objects(renglones, "referencia")
    describir(renglones)
    puede = permisos_de(request)
    if request.GET.get("exportar") == "xlsx":
        filas = [{"concepto": "Saldo inicial", "saldo": inicial}]
        filas += [{"fecha": m.fecha, "folio": m.folio, "concepto": m.etiqueta, "documento": m.doc_texto,
                   "motivo": m.motivo, "entra": m.entra or None, "sale": m.sale or None, "saldo": m.saldo,
                   "usuario": nombre_usuario(m.usuario)} for m in renglones]  # fmt: skip
        columnas = [Columna("fecha", "Fecha", "fecha_hora"), Columna("folio", "Folio"), Columna("concepto", "Tipo"),
                    Columna("documento", "Documento"), Columna("motivo", "Motivo", ancho=30),
                    Columna("entra", "Entra", **CANTIDAD), Columna("sale", "Sale", **CANTIDAD),
                    Columna("saldo", "Saldo", **CANTIDAD), Columna("usuario", "Usuario")]  # fmt: skip
        tabla = Tabla("Kardex", columnas, filas, subtitulo=str(producto), periodo=periodo, hoja="Kardex")
        return respuesta_excel(tabla, f"Kardex {producto.codigo}", metadatos=Metadatos(por=quien(request)))
    existencias = producto.existencias.select_related("almacen__razon_social")
    existencias = list(existencias.filter(almacen=almacen) if almacen is not None else existencias)
    apartados = filtrar_por_empresa(
        Apartado.objects.filter(producto=producto, estado=EstadoApartado.ACTIVO).select_related("cliente"), request
    )
    return render(request, "almacen/inventario/kardex.html", {
        "producto": producto, "ficha": getattr(producto, "ficha", None), "periodo": periodo, "inicial": inicial,
        "renglones": renglones, "final": renglones[-1].saldo if renglones else inicial, "existencias": existencias,
        "ubicacion": ficha.ubicaciones_texto(almacen) if (ficha := getattr(producto, "ficha", None)) else "",
        "apartados": apartados, "puede": puede, "query": urlencode(sin_pagina(request)), "consolidado": almacen is None,
        "total": sum((e.cantidad for e in existencias), 0), "disponible": sum((e.disponible for e in existencias), 0),
    })  # fmt: skip


TIPOS = [("", "Todos los tipos"), ("entradas", "Entradas"), ("salidas", "Salidas"), *Tipo.choices]


def _movimientos(request, periodo, g=None):
    g = request.GET if g is None else g
    qs = Movimiento.objects.select_related("producto", "usuario", "origen__razon_social", "destino__razon_social")
    qs = qs.prefetch_related("referencia")
    if (almacen := almacen_activo(request)) is not None:
        qs = qs.filter(Q(origen=almacen) | Q(destino=almacen))
    qs = qs.filter(fecha__date__gte=periodo.desde) if periodo.desde else qs
    qs = qs.filter(fecha__date__lte=periodo.hasta) if periodo.hasta else qs
    tipo = g.get("tipo", "")
    if tipo == "entradas":
        qs = qs.filter(destino__isnull=False, origen__isnull=True)
    elif tipo == "salidas":
        qs = qs.filter(origen__isnull=False, destino__isnull=True)
    elif tipo in Tipo.values:
        qs = qs.filter(tipo=tipo)
    if (usuario := g.get("usuario", "")).isdigit():
        qs = qs.filter(usuario_id=usuario)
    if (producto := g.get("producto", "")).isdigit():
        qs = qs.filter(producto_id=producto)
    qs = buscar(qs, g.get("q", ""), ["producto__codigo", "producto__nombre", "folio", "motivo",
                                                "referencia_texto"])  # fmt: skip
    return qs.order_by("-fecha", "-pk")


def contar(request, consulta) -> int:
    """Número de una pestaña de vistas: mismo periodo (este mes si no trae otro) y filtros que la lista."""
    return _movimientos(request, periodo_de(consulta), consulta).count()


def _otro_periodo(periodo) -> bool:
    """El periodo siempre va (por defecto, este mes): solo cuenta como filtro si es otro."""
    defecto = periodo_de({})
    return (periodo.desde, periodo.hasta) != (defecto.desde, defecto.hasta)


@requiere("movimientos.ver")
def movimientos(request):
    periodo = periodo_de(request.GET)
    qs = _movimientos(request, periodo)
    almacen = almacen_activo(request)
    consolidado = empresa_activa(request) is None
    if request.GET.get("exportar") == "xlsx":
        filas = list(qs[:20000])
        describir(filas)
        anotar_existencia_resultante(filas, almacen) if len(filas) <= 500 else None
        datos = [{"fecha": m.fecha, "folio": m.folio, "tipo": m.etiqueta, "clave": m.producto.codigo,
                  "empresa": str(m.empresa or ""),
                  "descripcion": m.producto.nombre, "cantidad": m.neto if m.neto else m.cantidad,
                  "existencia": getattr(m, "resultante", None), "documento": m.doc_texto,
                  "usuario": nombre_usuario(m.usuario), "motivo": m.motivo} for m in filas]  # fmt: skip
        columnas = [Columna("fecha", "Fecha", "fecha_hora"), Columna("folio", "Folio"), Columna("tipo", "Tipo"),
                    Columna("clave", "Clave"), Columna("descripcion", "Descripción", ancho=36),
                    Columna("cantidad", "Cantidad", **CANTIDAD), Columna("existencia", "Existencia", **CANTIDAD),
                    Columna("documento", "Documento"), Columna("usuario", "Usuario"),
                    Columna("motivo", "Motivo", ancho=30)]  # fmt: skip
        if consolidado:
            columnas.insert(1, Columna("empresa", "Empresa"))
        tabla = Tabla("Movimientos", columnas, datos, periodo=periodo, hoja="Movimientos")
        return respuesta_excel(tabla, "Movimientos", metadatos=Metadatos(por=quien(request)))
    pagina = paginar(request, qs, 25)
    describir(pagina)
    anotar_existencia_resultante(pagina, almacen)
    producto = request.GET.get("producto", "")
    usuarios = get_user_model().objects.filter(pk__in=Movimiento.objects.values("usuario")).order_by("first_name")
    return render(request, "almacen/movimientos/lista.html", {
        "pagina": pagina, "periodo": periodo, "tipos": TIPOS, "usuarios": usuarios,
        "producto_filtro": Producto.objects.filter(pk=producto).first() if producto.isdigit() else None,
        "query": urlencode(sin_pagina(request)), "puede": permisos_de(request),
        "hay_filtros": any(request.GET.get(k) for k in ("q", "tipo", "usuario")) or _otro_periodo(periodo),
        "form_chips": FiltroMovimientos(request.GET), "consolidado": consolidado,
    })  # fmt: skip
