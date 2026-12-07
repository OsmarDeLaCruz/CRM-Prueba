"""Pantallas del inventario: existencias, kardex de un producto, movimientos manuales y su reverso, almacenes y la
carga inicial desde Excel. Las del conteo físico están en `vistas_conteo`.

Toda escritura va por el ejecutor (`acciones.ejecutar("inventario.…")`, ver acciones.py), el mismo camino que usa un
agente: el formulario pinta y valida, el ejecutor revisa permiso, alcance y reglas, y deja Ejecucion y Evento. Una
ReglaDeNegocio trae como causa el ValidationError del servicio, que se muestra igual que antes."""

from decimal import Decimal
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum, Value
from django.db.models.fields.json import KT
from django.db.models.functions import Cast, Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.catalogo.forms import rutas
from djangom.catalogo.models import Producto, descendientes
from djangom.catalogo.vistas import pasar_errores
from djangom.conf import ajuste
from djangom.exportar import CHUNK_EXPORTE, Columna, Metadatos, Tabla, respuesta_excel
from djangom.importar.vistas import VistaImportar
from djangom.periodo import periodo_de
from djangom.permisos.vistas import requiere, revisar
from djangom.texto import buscar
from djangom.web.vistas import errores_de, responder

from . import servicios
from .apps import MODULO
from .forms import TEXTOS_TIPO, AlmacenForm, FiltroExistencias, FiltroKardex, MovimientoForm, RevertirForm
from .importacion import ImportarExistencias
from .models import Almacen, Movimiento, Reserva, Tipo

CERO = Decimal("0")
DECIMAL = DecimalField(max_digits=28, decimal_places=8)


def puede(request) -> dict:
    """Lo que la plantilla necesita para pintar o esconder botones."""
    return {nivel: permisos.puede(request.user, MODULO, nivel) for nivel in ("editar", "administrar")}


def quien(request) -> str:
    return request.user.get_full_name() or request.user.get_username()


def rechazo(error: acciones.ReglaDeNegocio) -> ValidationError:
    """El ValidationError del servicio detrás de una ReglaDeNegocio, para pasarlo al formulario como antes."""
    return error.validacion if error.validacion is not None else ValidationError(error.mensaje)


def sin_pagina(request) -> dict:
    return {k: v for k, v in request.GET.items() if k not in ("pagina", "exportar")}


# Existencias


def llave_minimo() -> str:
    return ajuste("INVENTARIO_LLAVE_MINIMO", "inventario_minimo")


def existencias_filtradas(datos: dict):
    """Productos inventariables (activos, o archivados con existencia) con su existencia, apartado y valor en el
    almacén de `datos` o en todos, y su mínimo de `extra`."""
    almacen = datos.get("almacen")
    en = {"filter": Q(existencias__almacen=almacen)} if almacen else {}
    cero = Value(CERO, output_field=DECIMAL)
    valor = ExpressionWrapper(F("existencias__cantidad") * F("existencias__costo_promedio"), output_field=DECIMAL)
    qs = (
        Producto.objects.filter(inventariable=True)
        .annotate(
            existencia=Coalesce(Sum("existencias__cantidad", **en), cero, output_field=DECIMAL),
            apartado=Coalesce(Sum("existencias__reservado", **en), cero, output_field=DECIMAL),
            valor=Coalesce(Sum(valor, **en), cero, output_field=DECIMAL),
            minimo=Cast(KT(f"extra__{llave_minimo()}"), DecimalField(max_digits=14, decimal_places=4)),
        )
        .filter(Q(activo=True) | ~Q(existencia=0))
    )
    if datos.get("categoria") is not None:
        categoria = datos["categoria"]
        qs = qs.filter(categoria_id__in={categoria.pk} | descendientes(categoria.pk))
    estado = datos.get("estado")
    if estado == "con_existencia":
        qs = qs.exclude(existencia=0)
    elif estado == "bajo_minimo":
        qs = qs.filter(minimo__isnull=False, existencia__lt=F("minimo"))
    elif estado == "negativos":
        qs = qs.filter(existencia__lt=0)
    elif estado == "apartados":
        qs = qs.filter(apartado__gt=0)
    return buscar(qs, datos.get("q", ""), ["busqueda"]).order_by("codigo")


def resumen_existencias(qs) -> tuple[int, Decimal, int]:
    """(cuántos productos, valor total, cuántos bajo su mínimo) de los productos filtrados de existencias_filtradas,
    en un solo agregado sobre la agrupación (banco de carga 2026-10-31: el conteo del paginador, el valor y los bajo
    mínimo la rehacían cada uno). El valor es Σ cantidad × promedio de las existencias de la vista, ya filtrado por
    almacén en la agrupación."""
    datos = qs.order_by().aggregate(
        productos=Count("pk"),
        valor_total=Sum("valor"),
        bajo_minimo=Count("pk", filter=Q(minimo__isnull=False, existencia__lt=F("minimo"))),
    )
    return datos["productos"], (datos["valor_total"] or CERO).quantize(Decimal("0.01")), datos["bajo_minimo"]


def totales_existencias(qs, almacen=None) -> tuple[Decimal, int]:
    """(valor total, cuántos bajo su mínimo) de los productos filtrados; `almacen` ya va en `qs`."""
    return resumen_existencias(qs)[1:]


def paginar_contados(request, queryset, cuantos: int, por_pagina: int):
    """`web.vistas.paginar` con el total ya sabido: el paginador no vuelve a contar la consulta."""
    paginador = Paginator(queryset, por_pagina)
    paginador.count = cuantos  # cached_property: con esto no corre su count()
    return paginador.get_page(request.GET.get("pagina"))


def completar(producto) -> None:
    """Lo que la fila calcula de sus sumas: disponible, costo promedio del conjunto y si está bajo el mínimo."""
    producto.disponible = producto.existencia - producto.apartado
    producto.promedio = (
        (producto.valor / producto.existencia).quantize(Decimal("0.0001")) if producto.existencia > 0 else None
    )
    producto.valor = producto.valor.quantize(Decimal("0.01"))
    producto.bajo_minimo = producto.minimo is not None and producto.existencia < producto.minimo


def tabla_existencias(productos, nombres: dict, almacen) -> Tabla:
    filas = []
    for p in productos:
        completar(p)
        filas.append({
            "codigo": p.codigo, "nombre": p.nombre, "categoria": nombres.get(p.categoria_id, ""), "unidad": p.unidad_legible,
            "existencia": p.existencia, "apartado": p.apartado, "disponible": p.disponible, "minimo": p.minimo,
            "promedio": p.promedio, "valor": p.valor,
        })  # fmt: skip
    cantidad = {"tipo": "decimal", "decimales": 4}
    columnas = [
        Columna("codigo", "Código", ancho=14), Columna("nombre", "Producto", ancho=36), Columna("categoria", "Categoría", ancho=22),
        Columna("unidad", "Unidad"), Columna("existencia", "Existencia", **cantidad), Columna("apartado", "Apartado", **cantidad),
        Columna("disponible", "Disponible", **cantidad), Columna("minimo", "Mínimo", **cantidad),
        Columna("promedio", "Costo promedio", **cantidad), Columna("valor", "Valor", "dinero"),
    ]  # fmt: skip
    subtitulo = f"Almacén: {almacen}" if almacen else "Todos los almacenes"
    total = sum((f["valor"] for f in filas), Decimal("0"))
    return Tabla("Existencias", columnas, filas, subtitulo=subtitulo, totales={"codigo": "Total", "valor": total})


@require_safe
@requiere(f"{MODULO}.ver")
def existencias(request):
    filtro = FiltroExistencias(request.GET or None)
    datos = filtro.cleaned_data if filtro.is_valid() else {}
    qs = existencias_filtradas(datos)
    nombres = rutas()
    if request.GET.get("exportar") == "xlsx":
        usados = {k: str(v) for k, v in datos.items() if v}
        tabla = tabla_existencias(qs.iterator(chunk_size=CHUNK_EXPORTE), nombres, datos.get("almacen"))
        return respuesta_excel(tabla, "Existencias", metadatos=Metadatos(por=quien(request), filtros=usados))
    cuantos, valor_total, bajo_minimo = resumen_existencias(qs)
    pagina = paginar_contados(request, qs, cuantos, int(ajuste("INVENTARIO_POR_PAGINA", 50)))
    for p in pagina:
        completar(p)
        p.ruta_categoria = nombres.get(p.categoria_id, "")
    filtros = sin_pagina(request)
    return render(request, "djangom/inventario/existencias.html", {
        "filtro": filtro, "pagina": pagina, "query": urlencode(filtros), "puede": puede(request),
        "hay_filtros": any(filtros.values()), "valor_total": valor_total,
        "bajo_minimo": bajo_minimo, "almacenes": Almacen.objects.filter(activo=True).exists(),
    })  # fmt: skip


# Kardex


def tabla_kardex(producto, almacen, periodo, inicial, renglones) -> Tabla:
    filas = [{"folio": "Saldo inicial", "saldo": inicial}]
    for m in renglones:
        filas.append({
            "fecha": m.fecha, "folio": m.folio, "tipo": m.get_tipo_display() + (" (reverso)" if m.es_reverso else ""),
            "almacen": m.lugar, "detalle": m.detalle, "entra": m.entra or None, "sale": m.sale or None, "saldo": m.saldo,
            "costo": m.costo_unitario, "importe": m.importe, "usuario": (m.usuario.get_full_name() or m.usuario.get_username()) if m.usuario else "",
        })  # fmt: skip
    cantidad = {"tipo": "decimal", "decimales": 4}
    columnas = [
        Columna("fecha", "Fecha", "fecha_hora"), Columna("folio", "Folio", ancho=14), Columna("tipo", "Tipo"),
        Columna("almacen", "Almacén", ancho=22), Columna("detalle", "Documento o motivo", ancho=34, envolver=True),
        Columna("entra", "Entra", **cantidad), Columna("sale", "Sale", **cantidad), Columna("saldo", "Saldo", **cantidad),
        Columna("costo", "Costo unitario", **cantidad), Columna("importe", "Importe", "dinero"), Columna("usuario", "Usuario"),
    ]  # fmt: skip
    subtitulo = f"{producto} · {almacen or 'Todos los almacenes'}"
    return Tabla("Kardex", columnas, filas, subtitulo=subtitulo, periodo=periodo, hoja="Kardex")


def describir(movimientos) -> None:
    """`lugar` (de dónde a dónde) y `detalle` (documento y motivo) de cada movimiento, para la tabla y el Excel."""
    for m in movimientos:
        if m.origen_id and m.destino_id:
            m.lugar = f"{m.origen} → {m.destino}"
        else:
            m.lugar = str(m.destino or m.origen)
        m.detalle = " · ".join(t for t in (m.referencia_texto, m.motivo) if t)


@require_safe
@requiere(f"{MODULO}.ver")
def kardex(request, pk):
    producto = permisos.obtener(
        request.user, Producto.objects.filter(inventariable=True).select_related("categoria"), pk=pk
    )
    filtro = FiltroKardex(request.GET or None)
    almacen = filtro.cleaned_data.get("almacen") if filtro.is_valid() else None
    periodo = periodo_de(request.GET)  # sin parámetros, el mes en curso: el kardex nunca lee la historia entera
    k = servicios.kardex_del_periodo(producto, almacen, periodo.desde, periodo.hasta)
    if request.GET.get("exportar") == "xlsx":
        renglones = list(k.movimientos)
        describir(renglones)
        tabla = tabla_kardex(producto, almacen, periodo, k.inicial, renglones)
        return respuesta_excel(tabla, f"Kardex {producto.codigo}", metadatos=Metadatos(por=quien(request)))
    pagina = paginar_contados(request, k.movimientos, k.cantidad, int(ajuste("INVENTARIO_POR_PAGINA", 50)))
    describir(pagina)
    # En una página que no es la primera, la fila de arriba es el saldo con que llega: el del renglón anterior.
    primero = pagina[0] if pagina.object_list else None
    arrastre = primero.saldo - primero.entra + primero.sale if primero and pagina.number > 1 else k.inicial
    existencias = list(producto.existencias.select_related("almacen").order_by("almacen__nombre"))
    reservas = Reserva.objects.filter(producto=producto, activa=True).select_related("almacen")
    filtros = sin_pagina(request)
    return render(request, "djangom/inventario/kardex.html", {
        "producto": producto, "filtro": filtro, "periodo": periodo, "almacen": almacen, "inicial": arrastre,
        "renglones": pagina, "pagina": pagina, "final": k.final, "existencias": existencias,
        "reservas": list(reservas), "puede": puede(request), "query": urlencode(filtros),
        "total": {
            "existencia": sum((e.cantidad for e in existencias), CERO),
            "apartado": sum((e.reservado for e in existencias), CERO),
            "disponible": sum((e.disponible for e in existencias), CERO),
            "valor": sum((e.valor for e in existencias), CERO),
        },
    })  # fmt: skip


# Movimientos


@requiere(f"{MODULO}.editar")
def movimiento_nuevo(request, tipo):
    if tipo not in Tipo.values:
        raise Http404("Tipo de movimiento desconocido")
    plantilla = "djangom/inventario/movimiento_form.html"
    titulo, ayuda = TEXTOS_TIPO[tipo]
    contexto = {"tipo": tipo, "titulo": titulo, "ayuda": ayuda, "tipos": Tipo.choices}
    if request.method != "POST":
        form = MovimientoForm(tipo, initial={"producto": request.GET.get("producto", "")[:40]})
        return render(request, plantilla, {"form": form, **contexto})
    form = MovimientoForm(tipo, request.POST)
    if form.is_valid():
        nombre, datos = form.accion()
        try:
            movimiento = acciones.ejecutar(nombre, request.user, datos).valor
        except acciones.ReglaDeNegocio as error:
            pasar_errores(form, rechazo(error))
        else:
            url = reverse("djangom_inventario:kardex", args=[movimiento.producto_id])
            return responder(request, url, f"{movimiento.get_tipo_display()} {movimiento.folio} registrada.")
    defecto = reverse("djangom_inventario:existencias")
    return responder(request, defecto, errores_de(form), ok=False, form=form, plantilla=plantilla, contexto=contexto)


def _movimiento(pk) -> Movimiento:
    consulta = Movimiento.objects.select_related("producto", "origen", "destino", "usuario", "revierte")
    return get_object_or_404(consulta, pk=pk)


@require_safe
@requiere(f"{MODULO}.ver")
def movimiento(request, pk):
    mov = _movimiento(pk)
    describir([mov])
    reverso = Movimiento.objects.filter(revierte=mov).first()
    return render(request, "djangom/inventario/movimiento.html", {
        "mov": mov, "reverso": reverso, "form": RevertirForm(), "puede": puede(request),
        "de_documento": servicios.documento_que_revierte(mov),
        "registros": historial(mov).select_related("usuario", "content_type"),
    })  # fmt: skip


@require_POST
@requiere(f"{MODULO}.administrar")
def movimiento_revertir(request, pk):
    mov = _movimiento(pk)
    url = reverse("djangom_inventario:movimiento", args=[mov.pk])
    form = RevertirForm(request.POST)
    if not form.is_valid():
        return responder(request, url, errores_de(form), ok=False, form=form)
    try:
        datos = {"id": mov.pk, "motivo": form.cleaned_data["motivo"]}
        reverso = acciones.ejecutar("inventario.revertir", request.user, datos).valor
    except acciones.ReglaDeNegocio as error:
        return responder(request, url, " ".join(rechazo(error).messages), ok=False)
    destino = reverse("djangom_inventario:kardex", args=[mov.producto_id])
    return responder(request, destino, f"{mov.folio} revertido con {reverso.folio}.")


# Almacenes


def _almacenes():
    return Almacen.objects.annotate(
        con_existencia=Count("existencias", filter=~Q(existencias__cantidad=0)),
        valor=Coalesce(
            Sum(ExpressionWrapper(F("existencias__cantidad") * F("existencias__costo_promedio"), output_field=DECIMAL)),
            Value(CERO, output_field=DECIMAL), output_field=DECIMAL,
        ),
    ).order_by("-activo", "-por_defecto", "nombre")  # fmt: skip


def _guardar_almacen(request, form, almacen, plantilla, contexto):
    url = reverse("djangom_inventario:almacenes")
    if form.is_valid():
        try:
            datos = {"id": almacen.pk if almacen else None, **form.datos()}
            guardado = acciones.ejecutar("inventario.guardar_almacen", request.user, datos).valor
        except acciones.ReglaDeNegocio as error:
            pasar_errores(form, rechazo(error))
        else:
            return responder(request, url, f"Almacén «{guardado.nombre}» guardado.")
    return responder(request, url, errores_de(form), ok=False, form=form, plantilla=plantilla, contexto=contexto)


@requiere(f"{MODULO}.ver")
def almacenes(request):
    plantilla = "djangom/inventario/almacenes.html"
    contexto = {"almacenes": _almacenes(), "puede": puede(request)}
    if request.method == "POST":
        if (respuesta := revisar(request, f"{MODULO}.administrar")) is not None:
            return respuesta
        return _guardar_almacen(request, AlmacenForm(request.POST), None, plantilla, contexto)
    return render(request, plantilla, {"form": AlmacenForm(initial={"activo": True}), **contexto})


@requiere(f"{MODULO}.administrar")
def almacen_editar(request, pk):
    almacen = get_object_or_404(Almacen, pk=pk)
    plantilla = "djangom/inventario/almacen_form.html"
    # Una copia para el form: su _post_clean escribe en la instancia, y el servicio parte de la que está en la base.
    form = AlmacenForm(request.POST or None, instance=Almacen.objects.get(pk=almacen.pk))
    if request.method == "POST":
        return _guardar_almacen(request, form, almacen, plantilla, {"almacen": almacen})
    return render(request, plantilla, {"form": form, "almacen": almacen, "registros": historial(almacen)})


# Importar


class ImportarExistenciasVista(VistaImportar):
    importacion = ImportarExistencias
    titulo = "Importar existencias iniciales"

    def dispatch(self, request, *args, **kwargs):
        if (respuesta := revisar(request, f"{MODULO}.editar")) is not None:
            return respuesta
        self.url_exito = reverse("djangom_inventario:existencias")
        return super().dispatch(request, *args, **kwargs)

    def crear_importacion(self):
        return ImportarExistencias(usuario=self.request.user)
