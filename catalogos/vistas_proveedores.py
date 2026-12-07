"""Proveedores: listado con filtros y exportar, alta rápida y completa, edición y detalle en pestañas.

Un proveedor es un `djangom_contactos.Contacto` (es_proveedor) con su `abasto.FichaProveedor`. Edita quien tenga
«proveedores.editar». Órdenes de compra: las de `djangom_compras.OrdenCompra` del proveedor, por empresa activa.
"""

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST
from djangom import permisos
from djangom.auditoria import historial
from djangom.contactos import servicios as contactos
from djangom.contactos.forms import ContactoForm, nombre_de_usuario
from djangom.contactos.models import Contacto, Etiqueta, PersonaDeContacto
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.formato import dinero, fecha_corta
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.ui.pestanas import elegir
from djangom.web.vistas import errores_de, id_entero, paginar, responder

from abasto.models import FichaProveedor
from almacen.models import Marca
from nucleo.empresa import filtrar_por_empresa
from nucleo.roles import puede_accion

from . import fichas, servicios
from .comun import (
    POR_PAGINA,
    ciudades,
    con_ciudad,
    consulta_sin_pagina,
    errores_a_form,
    exigir,
    filtro_ciudad,
    sin_exportar_por_post,
    solo_elegidas,
    url_o_vacio,
)
from .forms import FichaProveedorForm, ProveedorRapidoForm
from .vistas_contactos import contexto_direcciones, contexto_personas, url_detalle

ESTADOS = {"activos": "Activos", "inactivos": "Inactivos", "todos": "Todos"}
CAMPOS_BUSQUEDA = ["nombre", "nombre_comercial", "razon_social", "rfc", "personas__nombre"]


def filtrar(request, g=None):
    """(queryset, filtros) de la consulta `g` (request.GET si no se da): listado, exportar y contador de vistas."""
    g = request.GET if g is None else g
    f = {"q": (g.get("q") or "").strip()[:120], "marca": id_entero(g.get("marca") or ""),
         "estado": g.get("estado") if g.get("estado") in ESTADOS else "activos", "ciudad": filtro_ciudad(g)}  # fmt: skip
    principales = PersonaDeContacto.objects.order_by("-principal", "nombre")
    qs = con_ciudad(Contacto.objects.filter(es_proveedor=True).select_related("ficha_proveedor"))
    qs = qs.prefetch_related("ficha_proveedor__marcas", Prefetch("personas", queryset=principales))
    if f["ciudad"]:
        qs = qs.filter(ciudad__iexact=f["ciudad"])
    if f["estado"] != "todos":
        qs = qs.filter(activo=f["estado"] == "activos")
    if f["marca"]:
        qs = qs.filter(ficha_proveedor__marcas=f["marca"])
    if f["q"]:
        qs = qs.filter(pk__in=buscar(Contacto.objects.all(), f["q"], CAMPOS_BUSQUEDA).values("pk"))
    return qs.order_by("nombre", "pk"), f


def _ficha(c):
    try:
        return c.ficha_proveedor
    except FichaProveedor.DoesNotExist:
        return None


def contar(request, consulta) -> int:
    return filtrar(request, consulta)[0].count()


class FiltrosProveedores(forms.Form):
    """Los filtros de request.GET con etiqueta legible, solo para los chips: quien filtra es filtrar()."""

    q = forms.CharField(label="Buscar", required=False)
    ciudad = forms.CharField(label="Ciudad", required=False)
    marca = forms.ModelChoiceField(label="Marca", queryset=Marca.objects.all(), required=False)
    estado = forms.ChoiceField(label="Estatus", choices=list(ESTADOS.items()), required=False)


@require_http_methods(["GET", "HEAD", "POST"])
@requiere("proveedores.ver")
def listado(request):
    if (negado := sin_exportar_por_post(request)) is not None:
        return negado
    qs, filtros = filtrar(request)
    if request.GET.get("exportar") == "1":
        return _exportar(request, solo_elegidas(request, qs), filtros)
    pagina = paginar(request, qs, POR_PAGINA)
    puede_crear = puede_accion(request.user, "proveedores", "crear")
    filas = [(c, _ficha(c), next(iter(c.personas.all()), None)) for c in pagina.object_list]
    return render(request, "catalogos/proveedores/listado.html", {
        "pagina": pagina, "filas": filas, "filtros": filtros, "estados": ESTADOS, "marcas": Marca.objects.all(),
        "consulta": consulta_sin_pagina(request), "puede_crear": puede_crear,
        "ciudades": ciudades(Contacto.objects.filter(es_proveedor=True)),
        "hay_filtros": bool(filtros["q"] or filtros["marca"] or filtros["ciudad"] or filtros["estado"] != "activos"),
        "form_rapido": ProveedorRapidoForm() if puede_crear else None, "form_filtros": FiltrosProveedores(request.GET),
    })  # fmt: skip


def _exportar(request, qs, filtros):
    columnas = [
        Columna("nombre", "Razón social", ancho=36), Columna("rfc", "RFC"), Columna("ciudad", "Ciudad", ancho=20),
        Columna("telefono", "Teléfono"),
        Columna("correo", "Correo", ancho=28), Columna("contacto", "Contacto", ancho=24), Columna("moneda", "Moneda"),
        Columna("dias", "Días de crédito", "entero"), Columna("entrega", "Tiempo de entrega (días)", "entero"),
        Columna("descuento", "Descuento fijo %", "decimal"), Columna("marcas", "Marcas", ancho=28),
        Columna("activo", "Activo"),
    ]  # fmt: skip
    filas = []
    for c in qs[:5000]:
        f, p = _ficha(c), next(iter(c.personas.all()), None)
        filas.append({
            "nombre": c.nombre, "rfc": c.rfc, "ciudad": c.ciudad, "telefono": c.telefono_legible, "correo": c.correo,
            "contacto": p.nombre if p else "", "moneda": f.moneda if f else "MXN", "dias": f.dias_credito if f else 0,
            "entrega": f.tiempo_entrega_dias if f else None, "descuento": f.descuento_fijo if f else None,
            "marcas": ", ".join(m.nombre for m in f.marcas.all()) if f else "", "activo": "Sí" if c.activo else "No",
        })  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Ciudad", filtros["ciudad"]), ("Estatus", ESTADOS[filtros["estado"]])]
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Proveedores", columnas, filas), "Proveedores", metadatos=metadatos)


@require_POST
@requiere("proveedores.editar")
def rapida(request):
    exigir(puede_accion(request.user, "proveedores", "crear"))
    form = ProveedorRapidoForm(request.POST)
    if form.is_valid():
        marcas = [servicios.marca_por_nombre(n) for n in form.lista_marcas()]
        try:
            proveedor = servicios.crear_proveedor(request.user, form.datos_contacto(), {}, marcas, form.datos_persona())
        except ValidationError as error:
            errores_a_form(form, error)
        else:
            url = url_detalle(proveedor)
            return responder(request, url, f"Se dio de alta «{proveedor}».", datos={"id": proveedor.pk, "url": url})
    return responder(request, reverse("catalogos:proveedores"), errores_de(form), ok=False, form=form)


def _guardar(request, form, ficha_form, proveedor=None):
    if form.is_valid() and ficha_form.is_valid():
        datos = {**form.datos(), "es_proveedor": True}
        etiquetas = [e.nombre if isinstance(e, Etiqueta) else e for e in form.etiquetas_elegidas()]
        try:
            if proveedor is None:
                proveedor = servicios.crear_proveedor(request.user, datos, ficha_form.datos(),
                                                      ficha_form.lista_marcas())
                mensaje = f"Se dio de alta «{proveedor}»."
            else:
                proveedor = contactos.actualizar(proveedor, request.user, datos, etiquetas)
                servicios.guardar_ficha_proveedor(proveedor, request.user, ficha_form.datos(),
                                                  ficha_form.lista_marcas())
                mensaje = "Se guardaron los cambios."
        except ValidationError as error:
            errores_a_form(form, error)
        else:
            return responder(request, url_detalle(proveedor), mensaje)
    contexto = {"form": form, "ficha_form": ficha_form, "proveedor": proveedor,
                "titulo": f"Editar {proveedor}" if proveedor else "Nuevo proveedor"}  # fmt: skip
    return render(request, "catalogos/proveedores/form.html", contexto,
                  status=422 if request.method == "POST" else 200)  # fmt: skip


@requiere("proveedores.editar")
def nuevo(request):
    exigir(puede_accion(request.user, "proveedores", "crear"))
    if request.method == "POST":
        return _guardar(request, ContactoForm(request.POST, usuario=request.user), FichaProveedorForm(request.POST))
    form = ContactoForm(initial={"es_cliente": False, "es_proveedor": True, "responsable": request.user.pk,
                                 "nombre": (request.GET.get("nombre") or "")[:200]}, usuario=request.user)
    return _guardar(request, form, FichaProveedorForm())


@requiere("proveedores.editar")
def editar(request, pk):
    proveedor = get_object_or_404(Contacto, pk=pk, es_proveedor=True)
    ficha = FichaProveedor.objects.filter(contacto=proveedor).first() or FichaProveedor(contacto=proveedor)
    if request.method == "POST":
        return _guardar(request, ContactoForm(request.POST, instance=proveedor, usuario=request.user),
                        FichaProveedorForm(request.POST, instance=ficha), proveedor)  # fmt: skip
    form = ContactoForm(instance=proveedor, usuario=request.user, initial={"etiquetas": proveedor.etiquetas.all()})
    return _guardar(request, form, FichaProveedorForm(instance=ficha), proveedor)


@require_POST
@requiere("proveedores.editar")
def activo(request, pk):
    proveedor = get_object_or_404(Contacto, pk=pk, es_proveedor=True)
    if request.POST.get("activo") == "1":
        contactos.reactivar(proveedor, request.user)
        return responder(request, url_detalle(proveedor), f"«{proveedor}» está activo otra vez.")
    contactos.archivar(proveedor, request.user, (request.POST.get("nota") or "")[:500])
    return responder(request, url_detalle(proveedor), f"Se desactivó «{proveedor}».")


def _ordenes_qs(request, proveedor):
    from djangom.compras.models import OrdenCompra

    from nucleo.alcance import ordenes_visibles

    qs = ordenes_visibles(request.user, OrdenCompra.objects.filter(proveedor=proveedor)).select_related("coebsa__razon_social")
    return filtrar_por_empresa(qs, request, "coebsa__razon_social").order_by("-fecha", "-pk")


def _ordenes(request, proveedor):
    return [(o, url_o_vacio("compras:orden_detalle", o.pk)) for o in _ordenes_qs(request, proveedor)[:50]]


def _relacionado_ordenes(ordenes, ver_todas):
    from djangom.compras.models import TONOS

    def fila(o):
        empresa = o.coebsa.razon_social.nombre_corto if hasattr(o, "coebsa") and o.coebsa.razon_social_id else "—"
        return (o.folio, url_o_vacio("compras:orden_detalle", o.pk), fichas.tono_registro(TONOS.get(o.estado)),
                o.get_estado_display(),
                f"{empresa} · {fecha_corta(o.fecha)} · {dinero(o.total, o.moneda)}")  # fmt: skip

    return fichas.relacionado("Órdenes de compra", ordenes, fila, ver_todas=ver_todas, vacio="Sin órdenes de compra.")


@requiere("proveedores.ver")
def detalle(request, pk):
    proveedor = get_object_or_404(Contacto, pk=pk, es_proveedor=True)
    ficha = FichaProveedor.objects.filter(contacto=proveedor).prefetch_related("marcas").first()
    opciones = [("datos", "Datos"), ("contactos", "Contactos"), ("direcciones", "Direcciones"),
                ("documentos", "Documentos")]  # fmt: skip
    if permisos.puede(request.user, "ordenes_compra.ver"):
        opciones.append(("ordenes", "Órdenes de compra"))
    opciones.append(("historial", "Historial"))
    actual, pestanas = elegir(request, opciones)
    puede = puede_accion(request.user, "proveedores", "editar")
    ordenes = _ordenes_qs(request, proveedor) if permisos.puede(request.user, "ordenes_compra.ver") else None
    contexto = {"proveedor": proveedor, "ficha": ficha, "pestanas": pestanas, "pestana": actual,
                "puede_editar": puede, "miga": proveedor.nombre,
                "cab": fichas.cabecera_proveedor(proveedor, ficha, ordenes)}  # fmt: skip
    if actual == "datos":
        ver_todas = fichas.url_pestana(pestanas, "ordenes")
        contexto["relacionados"] = [_relacionado_ordenes(ordenes, ver_todas)] if ordenes is not None else []
    if actual == "contactos":
        contexto.update(contexto_personas(proveedor, puede))
    elif actual == "direcciones":
        contexto.update(contexto_direcciones(proveedor, puede))
    elif actual == "ordenes":
        contexto["ordenes"] = _ordenes(request, proveedor)
    elif actual == "historial":
        contexto["registros"] = historial(proveedor)[:100]
    return render(request, "catalogos/proveedores/detalle.html", contexto)
