"""Inventario: existencias con cifras y filtros, la bandeja de material que piden las OT, ajuste manual y traspaso.

Existencias, apartado y costo promedio son de djangom.inventario (la ficha COEBSA pone marca y ubicación). Cada
razón social tiene su almacén: con empresa activa se ve y se registra solo en el suyo; con «Todas» se lee la suma con
una columna por empresa, y el ajuste pide elegir la empresa. La bandeja va por la empresa de la OT.
"""

from decimal import Decimal
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from djangom.catalogo.models import Producto
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen
from djangom.inventario.vistas import completar, existencias_filtradas
from djangom.permisos import requiere
from djangom.ui.pestanas import elegir
from djangom.web.vistas import errores_de, paginar, responder

from nucleo.empresa import empresa_activa, filtrar_por_empresa
from operacion.models import OT_BLOQUEADAS, EstadoMaterial, MaterialOT
from operacion.vistas_ot import ve_cliente

from . import servicios
from .forms_inventario import AjusteForm, FiltroInventario, TraspasoForm
from .models import UbicacionProducto
from .vistas_comun import almacen_activo, mensaje_de, permisos_de, quien, sin_pagina

CERO = Decimal("0")
DECIMAL = DecimalField(max_digits=28, decimal_places=8)
UBICACIONES = "ficha__ubicaciones__ubicacion__almacen"
MODO_DJANGOM = {"con": "con_existencia", "bajo_minimo": "bajo_minimo", "apartados": "apartados"}


def claves_datalist():
    return Producto.objects.filter(inventariable=True, activo=True).order_by("codigo").values_list("codigo", "nombre")


def existencias(datos: dict, almacen=None, empresas=()):
    """Productos con sus cifras en `almacen` (o en todos). `empresas`: [(razón, almacén)] para anotar el físico de
    cada una (`fisico_<pk>`) en la lectura consolidada."""
    qs = existencias_filtradas({"q": datos.get("q", ""), "estado": MODO_DJANGOM.get(datos.get("modo") or ""),
                                "almacen": almacen})  # fmt: skip
    if datos.get("modo") == "bajo_minimo":
        qs = qs.filter(minimo__gt=0)
    if datos.get("marca"):
        qs = qs.filter(ficha__marca=datos["marca"])
    if datos.get("ubicacion"):
        # Por subconsulta: un join a las ubicaciones (varias por producto) repetiría las sumas de existencias.
        qs = qs.filter(pk__in=UbicacionProducto.objects.filter(ubicacion=datos["ubicacion"]).values("ficha_id"))
    for razon, suyo in empresas:
        qs = qs.annotate(**{f"fisico_{razon.pk}": Coalesce(
            Sum("existencias__cantidad", filter=Q(existencias__almacen=suyo)), Value(CERO), output_field=DECIMAL)})
    return qs.select_related("ficha__marca").prefetch_related(UBICACIONES)


def cifras(almacen=None) -> dict:
    todas = existencias_filtradas({"almacen": almacen})
    return {
        "con_existencia": todas.filter(existencia__gt=0).count(),
        "valor": sum((v.costo_total for v in servicios.valuar(almacen=almacen).values()), CERO),
        "bajo_minimo": servicios.bajo_minimo(almacen).count(),
        "con_apartado": todas.filter(apartado__gt=0).count(),
    }


def _completar(productos, almacen) -> None:
    """Las cifras de cada fila; costo y valor salen de servicios.valuar, no de las sumas de djangom.inventario."""
    valores = servicios.valuar(productos=[p.pk for p in productos], almacen=almacen)
    for p in productos:
        completar(p)
        v = valores.get(p.pk)
        p.promedio, p.valor = (v.costo_unitario, v.costo_total) if v else (None, CERO)


def _fila(p, empresas=(), almacen=None) -> dict:
    ficha = getattr(p, "ficha", None)
    return {
        "por_empresa": [(razon.nombre_corto, getattr(p, f"fisico_{razon.pk}")) for razon, _ in empresas],
        **{f"fisico_{razon.pk}": getattr(p, f"fisico_{razon.pk}") for razon, _ in empresas},
        "clave": p.codigo, "descripcion": (ficha.descripcion_corta if ficha else "") or p.nombre,
        "marca": str(ficha.marca) if ficha and ficha.marca else "", "unidad": p.unidad_legible,
        "fisico": p.existencia, "apartado": p.apartado, "disponible": p.disponible, "minimo": p.minimo,
        "ubicacion": ficha.ubicaciones_texto(almacen) if ficha else "", "costo": p.promedio, "valor": p.valor,
    }  # fmt: skip


def _excel(request, qs, costos: bool, filtros: dict, empresas=(), almacen=None):
    productos = list(qs)
    _completar(productos, almacen)
    filas = [_fila(p, empresas, almacen) for p in productos]
    cantidad = {"tipo": "decimal", "decimales": 4}
    columnas = [
        Columna("clave", "Clave", ancho=16), Columna("descripcion", "Descripción", ancho=40), Columna("marca", "Marca"),
        Columna("unidad", "Unidad"), Columna("fisico", "Físico", **cantidad), Columna("apartado", "Apartado", **cantidad),
        Columna("disponible", "Disponible", **cantidad), Columna("minimo", "Mínimo", **cantidad),
        Columna("ubicacion", "Ubicación"),
    ]  # fmt: skip
    columnas[5:5] = [Columna(f"fisico_{razon.pk}", f"Físico {razon.nombre_corto}", **cantidad) for razon, _ in empresas]
    totales = None
    if costos:
        columnas += [Columna("costo", "Costo promedio", **cantidad), Columna("valor", "Valor total", "dinero")]
        totales = {"clave": "Total", "valor": sum((f["valor"] for f in filas), CERO)}
    tabla = Tabla("Existencias", columnas, filas, totales=totales, hoja="Existencias")
    return respuesta_excel(tabla, "Existencias", metadatos=Metadatos(por=quien(request), filtros=filtros))


def material_solicitado(request):
    qs = (
        MaterialOT.objects.filter(solicitado_almacen_en__isnull=False, producto__isnull=False)
        .exclude(estado__in=[EstadoMaterial.SURTIDO, EstadoMaterial.CANCELADO])
        .exclude(orden_trabajo__estado__in=OT_BLOQUEADAS)
        .select_related("orden_trabajo__cliente", "orden_trabajo__razon_social__almacen", "producto",
                        "solicitado_almacen_por")
        .prefetch_related("partidas_solicitud", "producto__ficha__ubicaciones__ubicacion")
        .order_by("-solicitado_almacen_en")
    )
    return filtrar_por_empresa(qs, request, "orden_trabajo__razon_social")


def _anotar_material(materiales) -> None:
    for m in materiales:
        m.disponible = servicios.disponible(m.producto, m.orden_trabajo.razon_social)
        # Dónde ir por él: las ubicaciones del almacén de la empresa de la OT.
        ficha = getattr(m.producto, "ficha", None)
        m.ubicacion = ficha.ubicaciones_texto(servicios.almacen_de(m.orden_trabajo.razon_social)) if ficha else ""
        m.con_apartado = m.estado == EstadoMaterial.APARTADO
        m.compra_solicitada = bool(m.partidas_solicitud.all())
        m.alcanza = m.con_apartado or m.disponible >= m.cantidad
        m.estado_texto = "Compra solicitada" if m.compra_solicitada and not m.con_apartado else m.get_estado_display()


def _filtrar(consulta, almacen=None):
    filtro = FiltroInventario(consulta or None, almacen=almacen)
    return filtro, (filtro.cleaned_data if filtro.is_valid() else {})


def contar(request, consulta) -> int:
    """Número de una pestaña de vistas: el de la pestaña Existencias con esa consulta."""
    almacen = almacen_activo(request)
    return existencias(_filtrar(consulta, almacen)[1], almacen).count()


def _varios_almacenes(almacen) -> bool:
    """Si hay a dónde traspasar: dos almacenes activos de la misma empresa (entre empresas no se traspasa)."""
    duenos = list(Almacen.objects.filter(activo=True).values_list("razon_social", flat=True))
    if almacen is not None:
        duenos = [d for d in duenos if d == servicios.razon_de(almacen).pk]
    return len(duenos) != len(set(duenos))


@requiere("inventario.ver")
def inventario_lista(request):
    almacen = almacen_activo(request)
    empresas = servicios.almacenes_por_empresa() if almacen is None else []
    filtro, datos = _filtrar(request.GET, almacen)
    puede = permisos_de(request)
    if request.GET.get("exportar") == "xlsx":
        usados = {k: str(v) for k, v in datos.items() if v}
        usados["empresa"] = str(empresa_activa(request) or "Todas")
        qs = existencias(datos, almacen, empresas)
        if request.method == "POST":
            # «Exportar las elegidas»: las casillas de la lista, dentro de los mismos filtros.
            qs = qs.filter(pk__in=[i for i in request.POST.getlist("ids") if i.isdigit()])
        return _excel(request, qs, puede["costos"], usados, empresas, almacen)
    bandeja = material_solicitado(request)
    n_bandeja = bandeja.count()
    pestana, pestanas = elegir(request, [("existencias", "Existencias"),
                                         ("material", f"Material solicitado ({n_bandeja})")])  # fmt: skip
    contexto = {"filtro": filtro, "puede": puede, "cifras": cifras(almacen), "pestana": pestana,
                "pestanas": pestanas, "query": urlencode(sin_pagina(request)), "hay_filtros": any(datos.values()),
                "varios_almacenes": _varios_almacenes(almacen), "empresas": empresas}  # fmt: skip
    if pestana == "material":
        materiales = list(bandeja[:500])
        _anotar_material(materiales)
        contexto["materiales"], contexto["ve_cliente"] = materiales, ve_cliente(request.user)
    else:
        pagina = paginar(request, existencias(datos, almacen, empresas), 25)
        _completar(list(pagina), almacen)
        for p in pagina:
            p.fila = _fila(p, empresas, almacen)
        contexto["pagina"] = pagina
    return render(request, "almacen/inventario/lista.html", contexto)


def _material(request, pk) -> MaterialOT:
    return get_object_or_404(material_solicitado(request), pk=pk)


@require_POST
@requiere("inventario.editar")
def material_surtir(request, pk):
    from operacion import servicios as operacion

    material = _material(request, pk)
    destino = reverse("almacen:inventario") + "?pestana=material"
    try:
        operacion.surtir_material(material, request.user)
    except ValidationError as error:
        return responder(request, destino, mensaje_de(error), ok=False)
    return responder(request, destino, f"Se surtió {material.descripcion} a {material.orden_trabajo.folio}.")


@require_POST
@requiere("inventario.editar")
def material_solicitar_compra(request, pk):
    from operacion import servicios as operacion

    material = _material(request, pk)
    destino = reverse("almacen:inventario") + "?pestana=material"
    try:
        operacion.solicitar_compra_ot(material.orden_trabajo, request.user, materiales=[material])
    except ValidationError as error:
        return responder(request, destino, mensaje_de(error), ok=False)
    return responder(request, destino, f"Se pidió a compras lo que falta de {material.descripcion}.")


# Ajuste manual y traspaso


def _producto_fijo(request):
    pk = request.GET.get("producto") or ""
    return Producto.objects.filter(pk=pk, inventariable=True).first() if pk.isdigit() else None


@requiere("inventario.editar")
def ajuste(request):
    plantilla = "almacen/inventario/ajuste.html"
    fijo = _producto_fijo(request)
    empresa = empresa_activa(request)
    inicial = {"producto": fijo.codigo} if fijo else {}
    form = AjusteForm(request.POST or None, initial=inicial, empresa=empresa)
    almacen = almacen_activo(request)
    contexto = {"fijo": fijo, "claves": claves_datalist(), "empresa": empresa,
                "existencia": inventario.existencia(fijo, almacen) if fijo else None}  # fmt: skip
    if request.method != "POST":
        return render(request, plantilla, {"form": form, **contexto})
    if form.is_valid():
        d = form.cleaned_data
        try:
            # El ajuste es de una empresa: la activa o, con «Todas», la que se eligió (el form la exige).
            almacen = servicios.almacen_de(d["empresa"])
            actual = inventario.existencia(d["producto"], almacen)
            delta = d["cantidad"] - actual if d["modo"] == "nueva" else d["cantidad"]
            if delta == 0:
                raise ValidationError("El ajuste no cambia la existencia.")
            servicios.ajustar(d["producto"], almacen, delta, usuario=request.user, motivo=d["motivo"])
        except ValidationError as error:
            form.add_error(None, " ".join(error.messages))
        else:
            destino = reverse("almacen:producto_kardex", args=[d["producto"].pk])
            return responder(request, destino, f"Ajuste registrado: {d['producto'].codigo} quedó en "
                                               f"{inventario.existencia(d['producto'], almacen).normalize():f}.")
    return responder(request, reverse("almacen:inventario"), errores_de(form), ok=False, form=form,
                     plantilla=plantilla, contexto=contexto)  # fmt: skip


@requiere("inventario.editar")
def traspaso(request):
    plantilla = "almacen/inventario/traspaso.html"
    fijo = _producto_fijo(request)
    form = TraspasoForm(request.POST or None, initial={"producto": fijo.codigo} if fijo else {},
                        almacen=almacen_activo(request))
    contexto = {"claves": claves_datalist()}
    if request.method != "POST":
        return render(request, plantilla, {"form": form, **contexto})
    if form.is_valid():
        d = form.cleaned_data
        try:
            mov = servicios.traspasar(d["producto"], d["origen"], d["destino"], d["cantidad"], usuario=request.user,
                                      motivo=d["motivo"] or "Traspaso entre almacenes")  # fmt: skip
        except ValidationError as error:
            form.add_error(None, error)
        else:
            destino = reverse("almacen:producto_kardex", args=[d["producto"].pk])
            return responder(request, destino, f"Traspaso {mov.folio} registrado.")
    return responder(request, reverse("almacen:inventario"), errores_de(form), ok=False, form=form,
                     plantilla=plantilla, contexto=contexto)  # fmt: skip

