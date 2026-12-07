"""Productos: listado con existencias y filtros, exportar, alta (con pieza especial), edición y detalle en pestañas.

El producto es `djangom_catalogo.Producto` con su `almacen.FichaProducto`; existencias de djangom.inventario. Los
costos (último costo, moneda) solo los ve quien tiene «costos.ver»; el precio de lista y el margen, `ver_precios`. El catálogo es de las tres razones sociales, pero
cada una tiene su almacén: con empresa activa, existencia y disponible son los de su almacén (y los filtros «con/sin
existencia» y las vistas guardadas cuentan con eso); con «Todas», el consolidado más el desglose por empresa, como en
Inventario.
"""

from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import DecimalField, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST
from djangom import permisos
from djangom.auditoria import historial
from djangom.catalogo.models import Producto
from djangom.contactos.forms import nombre_de_usuario
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.formato import fecha_corta
from djangom.inventario.models import Existencia
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.ui.pestanas import elegir
from djangom.web.vistas import errores_de, id_entero, paginar, responder

from almacen.models import Equivalencia, FichaProducto, Marca
from almacen.servicios import LLAVE_MINIMO, almacen_de, almacenes_por_empresa, bajo_minimo, razon_de
from comercial import ficha_tecnica
from nucleo.alcance import sin_campos
from nucleo.empresa import empresa_activa, filtrar_por_empresa
from nucleo.models import Familia
from nucleo.roles import bandera, puede_accion

from . import fichas, servicios
from .comun import (
    POR_PAGINA,
    consulta_sin_pagina,
    errores_a_form,
    exigir,
    llenar,
    sin_exportar_por_post,
    solo_elegidas,
    url_o_vacio,
    ver_costos,
    ver_precios,
)
from .forms import EquivalenciaForm, FichaProductoForm, ProductoForm


def _almacen_de_ubicaciones(request):
    """El almacén donde se crean el «Anaquel» y las ubicaciones nuevas: el de la empresa activa o, con «Todas», el de COEBSA."""
    from almacen.servicios import almacen_de
    from nucleo.empresa import empresa_por_defecto

    empresa = empresa_por_defecto(request)
    return almacen_de(empresa) if empresa is not None else None


ESTADOS = {"activos": "Activos", "inactivos": "Inactivos", "todos": "Todos"}
EXISTENCIAS = {"con": "Con existencia", "sin": "Sin existencia", "bajo": "Bajo el mínimo"}
CAMPOS_BUSQUEDA = ["codigo", "nombre", "ficha__descripcion_corta", "ficha__marca__nombre"]
CERO = Decimal("0")
_D = DecimalField(max_digits=14, decimal_places=4)
CAMPOS_DE_COSTO = {"costo", "costo_ultimo", "moneda_costo", "costo_ultimo_fecha"}
CAMPOS_DE_PRECIO = {"precio", "moneda", "margen_sugerido"}


def _suma(campo, almacen=None):
    """Suma de `campo` (nombre o expresión) de las existencias del producto, en `almacen` o en todos. Por subconsulta:
    un join a las existencias repetiría filas del listado."""
    sub = Existencia.objects.filter(producto=OuterRef("pk"))
    if almacen is not None:
        sub = sub.filter(almacen=almacen)
    sub = sub.values("producto").annotate(s=Sum(campo)).values("s")
    return Coalesce(Subquery(sub, output_field=_D), Value(CERO), output_field=_D)


def alcance(request):
    """(almacén, empresas) de la empresa activa: su almacén y nada que desglosar; con «Todas», None y las
    (razón, almacén) de cada empresa para el desglose."""
    empresa = empresa_activa(request)
    return (almacen_de(empresa), []) if empresa is not None else (None, almacenes_por_empresa())


def con_existencias(qs, almacen=None, empresas=()):
    """`existencia` y `apartado` en `almacen` (o en todos) y, por empresa de `empresas`, su disponible
    (`disponible_<pk>`)."""
    qs = qs.annotate(existencia=_suma("cantidad", almacen), apartado=_suma("reservado", almacen))
    for razon, suyo in empresas:
        qs = qs.annotate(**{f"disponible_{razon.pk}": _suma(F("cantidad") - F("reservado"), suyo)})
    return qs


def por_empresa(p, empresas) -> list[tuple[str, Decimal]]:
    return [(razon.nombre_corto, getattr(p, f"disponible_{razon.pk}")) for razon, _ in empresas]


def filtrar(request, g=None):
    """(queryset, filtros) de la consulta `g` (request.GET si no se da): listado, exportar y contador de vistas."""
    g = request.GET if g is None else g
    f = {"q": (g.get("q") or "").strip()[:120], "marca": id_entero(g.get("marca") or ""),
         "familia": g.get("familia") if g.get("familia") in Familia.nombres() else "",
         "existencia": g.get("existencia") if g.get("existencia") in EXISTENCIAS else "",
         "estado": g.get("estado") if g.get("estado") in ESTADOS else "activos",
         "solicitud": "completar" if g.get("solicitud") == "completar" else ""}  # fmt: skip
    almacen, empresas = alcance(request)
    qs = con_existencias(Producto.objects.select_related("ficha", "ficha__marca"), almacen,
                         empresas)  # fmt: skip
    qs = qs.prefetch_related("ficha__ubicaciones__ubicacion__almacen")
    if f["estado"] != "todos":
        qs = qs.filter(activo=f["estado"] == "activos")
    if f["solicitud"]:
        # Solicitados desde una cotización, ya aprobados y a los que Almacén aún les falta clave o precio.
        qs = qs.filter(solicitud__estado="aprobada").filter(Q(codigo__startswith="SOL-") | Q(precio=0))
    if f["marca"]:
        qs = qs.filter(ficha__marca=f["marca"])
    if f["familia"]:
        qs = qs.filter(ficha__familia=f["familia"])
    if f["existencia"] == "con":
        qs = qs.filter(existencia__gt=0)
    elif f["existencia"] == "sin":
        qs = qs.filter(existencia__lte=0)
    elif f["existencia"] == "bajo":
        qs = qs.filter(pk__in=bajo_minimo(almacen).values("pk"))
    if f["q"]:
        por_texto = buscar(Producto.objects.all(), f["q"], CAMPOS_BUSQUEDA).values("pk")
        por_equivalencia = buscar(Equivalencia.objects.all(), f["q"], ["clave_alterna"]).values("producto")
        qs = qs.filter(pk__in=por_texto) | qs.filter(pk__in=por_equivalencia)
    return qs.order_by("codigo", "pk"), f


def _ficha(p):
    try:
        return p.ficha
    except FichaProducto.DoesNotExist:
        return None


def _minimo(p) -> Decimal:
    return Decimal(p.extra.get(LLAVE_MINIMO) or 0)


def contar(request, consulta) -> int:
    return filtrar(request, consulta)[0].count()


class FiltrosProductos(forms.Form):
    """Los filtros de request.GET con etiqueta legible, solo para los chips: quien filtra es filtrar()."""

    q = forms.CharField(label="Buscar", required=False)
    marca = forms.ModelChoiceField(label="Marca", queryset=Marca.objects.all(), required=False)
    familia = forms.ChoiceField(label="Familia", choices=lambda: list(Familia.nombres().items()), required=False)
    existencia = forms.ChoiceField(label="Existencia", choices=list(EXISTENCIAS.items()), required=False)
    estado = forms.ChoiceField(label="Estado", choices=list(ESTADOS.items()), required=False)
    solicitud = forms.ChoiceField(label="Solicitud", choices=[("completar", "Aprobados por completar")], required=False)


@require_http_methods(["GET", "HEAD", "POST"])
@requiere("productos.ver")
def listado(request):
    if (negado := sin_exportar_por_post(request)) is not None:
        return negado
    qs, filtros = filtrar(request)
    empresas = alcance(request)[1]
    if request.GET.get("exportar") == "1":
        return _exportar(request, solo_elegidas(request, qs), filtros)
    pagina = paginar(request, qs, POR_PAGINA)
    filas, nombres = [], Familia.nombres()
    for p in pagina.object_list:
        disponible = p.existencia - p.apartado
        p.minimo = _minimo(p)
        # Bajo el mínimo es lo que importa: gana a «sin existencia» cuando el producto tiene mínimo.
        tono = ("bajo" if p.minimo > 0 and p.existencia < p.minimo else "sin" if p.existencia <= 0 else "")
        f = _ficha(p)
        familia = nombres.get(f.familia, f.familia) if f and f.familia else ""
        p.por_empresa = por_empresa(p, empresas)
        filas.append((p, f, disponible, tono, familia))
    return render(request, "catalogos/productos/listado.html", {
        "pagina": pagina, "filas": filas, "filtros": filtros, "estados": ESTADOS, "existencias": EXISTENCIAS,
        "familias": Familia.opciones(conservar=filtros["familia"]), "marcas": Marca.objects.filter(activa=True),
        "consulta": consulta_sin_pagina(request),
        "hay_filtros": any(filtros[k] for k in ("q", "marca", "familia", "existencia", "solicitud")) or filtros["estado"] != "activos",
        "puede_crear": puede_accion(request.user, "productos", "crear"), "ver_costos": ver_costos(request.user),
        "ver_precios": ver_precios(request.user), "form_filtros": FiltrosProductos(request.GET),
    })  # fmt: skip


def _exportar(request, qs, filtros):
    costos = ver_costos(request.user)
    almacen, empresas = alcance(request)
    columnas = [
        Columna("clave", "Clave"), Columna("descripcion", "Descripción", ancho=40),
        Columna("corta", "Descripción corta", ancho=24), Columna("linea", "Línea"), Columna("marca", "Marca"),
        Columna("familia", "Familia"), Columna("unidad", "Unidad"), Columna("existencia", "Existencia", "decimal"),
        Columna("apartado", "Apartado", "decimal"), Columna("minimo", "Existencia mínima", "decimal"),
        Columna("ubicacion", "Ubicación"), Columna("precio", "Precio de lista", "dinero"),
        Columna("moneda", "Moneda del precio"), Columna("especial", "Pieza especial"), Columna("activo", "Activo"),
    ]  # fmt: skip
    columnas[9:9] = [Columna(f"disponible_{razon.pk}", f"Disponible {razon.nombre_corto}", "decimal")
                     for razon, _ in empresas]  # fmt: skip
    if not ver_precios(request.user):
        columnas = [c for c in columnas if c.clave not in ("precio", "moneda")]
    if costos:
        columnas += [Columna("costo", "Costo último", "dinero"), Columna("moneda_costo", "Moneda del costo"),
                     Columna("fecha_costo", "Fecha de costo", "fecha")]  # fmt: skip
    filas, nombres = [], Familia.nombres()
    for p in qs[:20000]:
        f = _ficha(p)
        fila = {
            "clave": p.codigo, "descripcion": p.nombre, "corta": f.descripcion_corta if f else "",
            "linea": f.linea if f else "", "marca": f.marca.nombre if f and f.marca else "",
            "familia": nombres.get(f.familia, f.familia) if f and f.familia else "",
            "unidad": p.unidad_texto, "existencia": p.existencia, "apartado": p.apartado, "minimo": _minimo(p),
            "ubicacion": f.ubicaciones_texto(almacen) if f else "", "precio": p.precio, "moneda": p.moneda,
            "especial": "No" if p.inventariable else "Sí", "activo": "Sí" if p.activo else "No",
        }  # fmt: skip
        fila.update({f"disponible_{razon.pk}": getattr(p, f"disponible_{razon.pk}") for razon, _ in empresas})
        if costos:
            fila.update(costo=f.costo_ultimo if f else None, moneda_costo=f.moneda_costo if f else "",
                        fecha_costo=f.costo_ultimo_fecha if f else None)  # fmt: skip
        filas.append(fila)
    elegidos = [("Empresa", str(empresa_activa(request) or "Todas")), ("Búsqueda", filtros["q"]),
                ("Existencia", EXISTENCIAS.get(filtros["existencia"], "")), ("Estatus", ESTADOS[filtros["estado"]])]
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Productos", columnas, filas), "Productos", metadatos=metadatos)


def _render_form(request, form, ficha_form, producto, status=200):
    titulo = f"Editar {producto.codigo}" if producto else "Nuevo producto"
    return render(request, "catalogos/productos/form.html",
                  {"form": form, "ficha_form": ficha_form, "producto": producto, "titulo": titulo,
                   "clave_fija": producto is not None and "codigo" not in form.fields}, status=status)  # fmt: skip


@requiere("productos.editar")
def nuevo(request):
    exigir(puede_accion(request.user, "productos", "crear"))
    costos = ver_costos(request.user)
    if request.method == "POST":
        form = ProductoForm(request.POST)
        ficha_form = FichaProductoForm(request.POST, request.FILES, ver_costos=costos, almacen=_almacen_de_ubicaciones(request))
        if form.is_valid() and ficha_form.is_valid():
            try:
                producto = servicios.crear_producto(request.user, form.datos(), ficha_form.datos(),
                                                    especial=form.cleaned_data["especial"],
                                                    minimo=ficha_form.cleaned_data.get("minimo"))  # fmt: skip
            except ValidationError as error:
                errores_a_form(form, error)
            else:
                url = reverse("catalogos:producto_detalle", args=[producto.pk])
                return responder(request, url, f"Se dio de alta {producto.codigo}.")
        return _render_form(request, form, ficha_form, None, 422)
    especial = request.GET.get("especial") == "1"
    return _render_form(request, ProductoForm(initial={"especial": especial}), FichaProductoForm(ver_costos=costos, almacen=_almacen_de_ubicaciones(request)),
                        None)


@requiere("productos.editar")
def editar(request, pk):
    producto = get_object_or_404(Producto, pk=pk)
    exigir(puede_accion(request.user, "productos", "editar"))
    ficha = _ficha(producto) or FichaProducto(producto=producto)
    costos = ver_costos(request.user)
    cambiar_clave = bandera(request.user, "clave_producto")
    if request.method == "POST":
        form = ProductoForm(request.POST, alta=False, cambiar_clave=cambiar_clave)
        ficha_form = FichaProductoForm(request.POST, request.FILES, instance=ficha, ver_costos=costos,
                                    almacen=_almacen_de_ubicaciones(request))
        if form.is_valid() and ficha_form.is_valid():
            try:
                servicios.actualizar_producto(producto, request.user, form.datos(), ficha_form.datos(),
                                              ficha_form.cleaned_data.get("minimo"))  # fmt: skip
            except ValidationError as error:
                errores_a_form(form, error)
            else:
                url = reverse("catalogos:producto_detalle", args=[producto.pk])
                return responder(request, url, "Se guardaron los cambios.")
        return _render_form(request, form, ficha_form, producto, 422)
    inicial = {"nombre": producto.nombre, "descripcion": producto.descripcion, "unidad_texto": producto.unidad_texto or "PZA",
               "precio": producto.precio, "moneda": producto.moneda, "activo": producto.activo,
               "especial": not producto.inventariable, "codigo": producto.codigo}  # fmt: skip
    ficha_form = FichaProductoForm(instance=ficha, ver_costos=costos, almacen=_almacen_de_ubicaciones(request),
                                initial={"minimo": _minimo(producto) or None})
    return _render_form(request, ProductoForm(initial=inicial, alta=False, cambiar_clave=cambiar_clave), ficha_form,
                        producto)  # fmt: skip


@require_POST
@requiere("productos.editar")
def equivalencia_nueva(request, pk):
    producto = get_object_or_404(Producto, pk=pk)
    form = EquivalenciaForm(request.POST)
    url = reverse("catalogos:producto_detalle", args=[pk]) + "?pestana=equivalencias"
    if form.is_valid():
        d = form.cleaned_data
        try:
            servicios.agregar_equivalencia(producto, request.user, d["clave_alterna"], d["fuente"], d["notas"])
        except ValidationError as error:
            errores_a_form(form, error)
        else:
            return responder(request, url, "Se agregó la equivalencia.")
    return responder(request, url, errores_de(form), ok=False, form=form)


@require_POST
@requiere("productos.editar")
def equivalencia_quitar(request, pk):
    equivalencia = get_object_or_404(Equivalencia, pk=pk)
    url = reverse("catalogos:producto_detalle", args=[equivalencia.producto_id]) + "?pestana=equivalencias"
    servicios.quitar_equivalencia(equivalencia, request.user)
    return responder(request, url, "Se quitó la equivalencia.")


def _cotizaciones_qs(request, producto):
    from comercial.models import Cotizacion, sin_autoguardadas_ajenas

    from .vistas_clientes import _solo_propias

    qs = filtrar_por_empresa(Cotizacion.objects.filter(venta__partidas__producto=producto), request).distinct()
    qs = sin_autoguardadas_ajenas(qs, request.user)
    if _solo_propias(request.user, "cotizaciones"):
        qs = qs.filter(venta__vendedor=request.user)
    return qs.select_related("venta", "venta__cliente", "razon_social")


def _cotizaciones(request, producto):
    return [(c, url_o_vacio("comercial:cotizacion_detalle", c.pk)) for c in _cotizaciones_qs(request, producto)[:50]]


def _relacionado_cotizaciones(qs, ver_todas):
    from comercial.vistas_cotizaciones import TONOS

    return fichas.relacionado(
        "Cotizaciones donde aparece", qs.order_by("-venta__fecha", "-pk"),
        lambda c: (c.folio, url_o_vacio("comercial:cotizacion_detalle", c.pk),
                   fichas.tono_registro(TONOS.get(c.estado)), c.get_estado_display(), f"{c.venta.cliente.nombre} · {fecha_corta(c.venta.fecha)}"),
        ver_todas=ver_todas, vacio="No aparece en ninguna cotización.")  # fmt: skip


@requiere("productos.ver")
def detalle(request, pk):
    almacen, empresas = alcance(request)
    producto = get_object_or_404(con_existencias(Producto.objects.all(), almacen), pk=pk)
    ficha = (FichaProducto.objects.filter(producto=producto).select_related("marca")
             .prefetch_related("ubicaciones__ubicacion__almacen").first())  # fmt: skip
    opciones = [("datos", "Datos"), ("equivalencias", "Equivalencias"), ("existencias", "Existencias")]
    if permisos.puede(request.user, "cotizaciones.ver"):
        opciones.append(("cotizaciones", "Cotizaciones"))
    from abasto.vistas_facturas import compras_de_producto

    compras = compras_de_producto(request.user, producto)  # None: la cuenta no ve costos de compra
    if compras is not None:
        opciones.append(("compras", "Compras"))
    opciones.append(("historial", "Historial"))
    actual, pestanas = elegir(request, opciones)
    puede = puede_accion(request.user, "productos", "editar")
    contexto = {
        "producto": producto, "ficha": ficha, "pestanas": pestanas, "pestana": actual, "puede_editar": puede,
        "disponible": producto.existencia - producto.apartado, "minimo": _minimo(producto),
        "faltan": max(_minimo(producto) - producto.existencia, CERO) if producto.inventariable else CERO,
        "familia": Familia.nombres().get(ficha.familia, ficha.familia) if ficha and ficha.familia else "",
        "especificaciones": ficha_tecnica.etiquetados(ficha.datos_tecnicos if ficha else None,
                                                      ficha.familia if ficha else ""),
        "ver_costos": ver_costos(request.user), "ver_precios": ver_precios(request.user), "url_kardex": url_o_vacio("almacen:producto_kardex", producto.pk),
        "compras": compras if actual == "compras" else None,
        "url_no_inventariado": url_o_vacio("almacen:no_inventariado_detalle", producto.pk)
        if not producto.inventariable and permisos.puede(request.user, "inventario.ver") else "",
    }  # fmt: skip
    contexto["miga"] = producto.codigo
    contexto["cab"] = fichas.cabecera_producto(producto, ficha, disponible=contexto["disponible"],
                                               minimo=contexto["minimo"], familia=contexto["familia"],
                                               ver_precios=contexto["ver_precios"])  # fmt: skip
    ver_todas = fichas.url_pestana(pestanas, "cotizaciones")
    if actual == "datos" and ver_todas:
        contexto["relacionados"] = [_relacionado_cotizaciones(_cotizaciones_qs(request, producto), ver_todas)]
    if actual == "equivalencias":
        contexto["equivalencias"] = producto.equivalencias.all()
        contexto["form_equivalencia"] = EquivalenciaForm() if puede else None
        contexto["llenar_equivalencia"] = llenar(reverse("catalogos:equivalencia_nueva", args=[producto.pk]),
                                                 "Nueva equivalencia")
    elif actual == "existencias":
        # Con empresa activa, solo su almacén; con «Todas», cada almacén con la empresa dueña.
        existencias = producto.existencias.select_related("almacen__razon_social").order_by("almacen__nombre")
        if almacen is not None:
            existencias = existencias.filter(almacen=almacen)
        contexto["existencias_almacen"] = existencias
        contexto["por_empresa"] = bool(empresas)
        for e in existencias:
            e.empresa = getattr(razon_de(e.almacen), "nombre_corto", "")
    elif actual == "cotizaciones":
        contexto["cotizaciones"] = _cotizaciones(request, producto)
    elif actual == "historial":
        ocultos = (set() if contexto["ver_costos"] else CAMPOS_DE_COSTO) | (set() if contexto["ver_precios"] else CAMPOS_DE_PRECIO)
        contexto["registros"] = sin_campos(historial(producto)[:100], ocultos)
    return render(request, "catalogos/productos/detalle.html", contexto)
