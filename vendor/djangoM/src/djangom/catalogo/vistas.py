"""Pantallas de productos y categorías, la búsqueda JSON para los documentos y la importación desde Excel.

Las de listas de precios y el ajuste masivo están en `vistas_listas`. Toda escritura va por el ejecutor
(`acciones.ejecutar("catalogo.…")`, ver acciones.py), el mismo camino que usa un agente; un ErrorDeAccion se muestra
como antes se mostraba el ValidationError del servicio (`pasar_error`).
"""

from decimal import Decimal, InvalidOperation
from functools import wraps
from urllib.parse import urlencode

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db.models import Count, Model
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.conf import ajuste
from djangom.exportar import CHUNK_EXPORTE, Columna, Metadatos, Tabla, respuesta_excel
from djangom.importar.vistas import VistaImportar
from djangom.permisos.vistas import revisar
from djangom.texto import buscar
from djangom.web.vistas import errores_de, id_entero, paginar, responder

from . import servicios
from .forms import CambiarPrecioForm, CategoriaForm, FiltroProductos, ProductoForm, rutas
from .importacion import ImportarProductos
from .models import Categoria, ListaPrecios, Producto, descendientes
from .precios import aplicar_descuento, precios_para

CAMPOS_BUSQUEDA = ["busqueda"]  # Producto.busqueda: código y nombre ya sin acentos
LIMITE_BUSQUEDA = 20


def modulo() -> str:
    return ajuste("CATALOGO_MODULO", "catalogo")


def requiere(nivel: str):
    """`permisos.requiere` con el módulo que diga CATALOGO_MODULO, leído en cada petición (el decorador se aplica al
    importar, antes de que el proyecto pueda haber cambiado el ajuste en una prueba)."""

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            respuesta = revisar(request, f"{modulo()}.{nivel}")
            return respuesta if respuesta is not None else vista(request, *args, **kwargs)

        return envoltura

    return decorador


def puede(request) -> dict:
    """Lo que la plantilla necesita saber para pintar o esconder botones."""
    return {nivel: permisos.puede(request.user, modulo(), nivel) for nivel in ("editar", "administrar")}


def pasar_errores(form, error: ValidationError) -> None:
    """Los errores que da el servicio (full_clean) al formulario, en su campo si el formulario lo tiene."""
    if hasattr(error, "error_dict"):
        for campo, mensajes in error.message_dict.items():
            form.add_error(campo if campo in form.fields else None, mensajes)
    else:
        form.add_error(None, error.messages)


def pasar_error(form, error: acciones.ErrorDeAccion) -> None:
    """Un error del ejecutor al formulario: el ValidationError del servicio o del formulario, campo por campo."""
    if error.validacion is not None:
        pasar_errores(form, error.validacion)
    else:
        form.add_error(None, error.mensaje)


def con_ids(datos: dict) -> dict:
    """Los datos limpios de un ModelForm con cada objeto relacionado como su id: así los recibe la acción."""
    return {campo: valor.pk if isinstance(valor, Model) else valor for campo, valor in datos.items()}


# --- Listado y exportar ---------------------------------------------------------------------------------------


def productos_filtrados(filtro: FiltroProductos):
    qs = Producto.objects.select_related("categoria")
    datos = filtro.cleaned_data if filtro.is_valid() else {}
    estado = datos.get("estado") or "activos"
    if estado != "todos":
        qs = qs.filter(activo=estado == "activos")
    if datos.get("tipo"):
        qs = qs.filter(tipo=datos["tipo"])
    if datos.get("categoria") is not None:
        categoria = datos["categoria"]
        qs = qs.filter(categoria_id__in={categoria.pk} | descendientes(categoria.pk))
    return buscar(qs, datos.get("q", ""), CAMPOS_BUSQUEDA).order_by("codigo")


def tabla_de(productos, nombres: dict[int, str]) -> Tabla:
    """La tabla del Excel: las mismas columnas que lee la importación, para editar y volver a subir."""
    filas = [
        {
            "codigo": p.codigo, "nombre": p.nombre, "tipo": p.get_tipo_display(),
            "categoria": nombres.get(p.categoria_id, ""), "unidad": p.unidad, "unidad_texto": p.unidad_texto,
            "clave_prod_serv": p.clave_prod_serv, "precio": p.precio, "moneda": p.moneda, "costo": p.costo,
            "objeto_impuesto": p.objeto_impuesto, "iva": p.iva,
            "ieps": None if p.ieps_tasa is None else p.ieps_tasa * 100,
            "ret_iva": None if p.retiene_iva is None else p.retiene_iva * 100,
            "ret_isr": None if p.retiene_isr is None else p.retiene_isr * 100,
            "inventariable": p.inventariable, "activo": p.activo, "descripcion": p.descripcion,
        }
        for p in productos
    ]  # fmt: skip
    columnas = [
        Columna("codigo", "Código", ancho=14), Columna("nombre", "Nombre", ancho=36), Columna("tipo", "Tipo"),
        Columna("categoria", "Categoría", ancho=24), Columna("unidad", "Clave de unidad SAT"),
        Columna("unidad_texto", "Unidad"), Columna("clave_prod_serv", "Clave SAT"),
        Columna("precio", "Precio", "decimal", decimales=4), Columna("moneda", "Moneda"),
        Columna("costo", "Costo", "decimal", decimales=4), Columna("objeto_impuesto", "Objeto de impuesto"),
        Columna("iva", "IVA"), Columna("ieps", "IEPS %", "decimal", decimales=4),
        Columna("ret_iva", "Retención de IVA %", "decimal", decimales=4),
        Columna("ret_isr", "Retención de ISR %", "decimal", decimales=4),
        Columna("inventariable", "Inventariable"), Columna("activo", "Activo"),
        Columna("descripcion", "Descripción", ancho=40, envolver=True),
    ]  # fmt: skip
    return Tabla("Catálogo", columnas, filas, hoja="Catálogo")


@require_safe
@requiere("ver")
def productos(request):
    filtro = FiltroProductos(request.GET or None)
    qs = productos_filtrados(filtro)
    nombres = rutas()
    if request.GET.get("exportar") == "xlsx":
        usados = {k: str(v) for k, v in (filtro.cleaned_data if filtro.is_valid() else {}).items() if v}
        quien = request.user.get_full_name() or request.user.get_username()
        return respuesta_excel(
            tabla_de(qs.iterator(chunk_size=CHUNK_EXPORTE), nombres),
            "Catálogo",
            metadatos=Metadatos(por=quien, filtros=usados),
        )
    pagina = paginar(request, qs, int(ajuste("CATALOGO_POR_PAGINA", 50)))
    for p in pagina:
        p.ruta_categoria = nombres.get(p.categoria_id, "")
    sin_pagina = {k: v for k, v in request.GET.items() if k not in ("pagina", "exportar")}
    return render(request, "djangom/catalogo/productos.html", {
        "filtro": filtro, "pagina": pagina, "query": urlencode(sin_pagina), "puede": puede(request),
        "hay_filtros": any(v for k, v in sin_pagina.items() if k != "estado" or v != "activos"),
    })  # fmt: skip


# --- Detalle --------------------------------------------------------------------------------------------------


def adjuntos_activos() -> bool:
    """El panel de adjuntos solo si la app está y el proyecto dejó adjuntar a productos (ADJUNTOS_MODELOS)."""
    permitidos = {m.lower() for m in ajuste("ADJUNTOS_MODELOS", ())}
    return apps.is_installed("djangom.adjuntos") and "djangom_catalogo.producto" in permitidos


@require_safe
@requiere("ver")
def producto(request, pk):
    producto = permisos.obtener(request.user, Producto.objects.select_related("categoria"), pk=pk)
    renglones = list(producto.precios_en_lista.select_related("lista").order_by("lista__nombre", "cantidad_minima"))
    for r in renglones:
        r.resultado = r.precio if r.es_fijo else aplicar_descuento(producto.precio, r.descuento)
    return render(request, "djangom/catalogo/producto.html", {
        "producto": producto, "renglones": renglones, "registros": servicios.historial_de_producto(producto),
        "puede": puede(request), "adjuntos": adjuntos_activos(),
        "precio_form": CambiarPrecioForm(initial={"precio": f"{producto.precio.normalize():f}"}),
    })  # fmt: skip


@require_POST
@requiere("editar")
def producto_precio(request, pk):
    producto = permisos.obtener(request.user, Producto, pk=pk)
    url = reverse("djangom_catalogo:producto", args=[producto.pk])
    form = CambiarPrecioForm(request.POST)
    if not form.is_valid():
        return responder(request, url, errores_de(form), ok=False, form=form)
    try:
        acciones.ejecutar("catalogo.cambiar_precio", request.user, {"id": producto.pk, **form.cleaned_data})
    except acciones.ErrorDeAccion as error:
        pasar_error(form, error)
        return responder(request, url, errores_de(form), ok=False, form=form)
    return responder(request, url, "Precio actualizado.")


@require_POST
@requiere("editar")
def producto_archivar(request, pk):
    producto = permisos.obtener(request.user, Producto, pk=pk)
    url = reverse("djangom_catalogo:producto", args=[producto.pk])
    archivar = producto.activo
    try:
        acciones.ejecutar(
            "catalogo.archivar_producto" if archivar else "catalogo.reactivar_producto",
            request.user,
            {"id": producto.pk},
        )
    except acciones.ErrorDeAccion as error:
        return responder(request, url, error.mensaje, ok=False)
    if archivar:
        return responder(request, url, f"«{producto.nombre}» quedó archivado: ya no sale en las búsquedas.")
    return responder(request, url, f"«{producto.nombre}» está activo otra vez.")


# --- Alta y edición -------------------------------------------------------------------------------------------


def _form_producto(request, producto: Producto | None):
    plantilla = "djangom/catalogo/producto_form.html"
    contexto = {"producto": producto, "puede": puede(request)}
    if request.method != "POST":
        form = ProductoForm(instance=producto)
        return render(request, plantilla, {"form": form, **contexto})
    # Una copia para el form: su _post_clean escribe en la instancia, y el servicio parte de la que está en la base.
    form = ProductoForm(request.POST, instance=Producto.objects.get(pk=producto.pk) if producto else None)
    if form.is_valid():
        try:
            if producto is None:
                producto = acciones.ejecutar("catalogo.crear_producto", request.user, con_ids(form.datos())).valor
                mensaje = f"«{producto.nombre}» quedó en el catálogo."
            else:
                datos = {"id": producto.pk, **con_ids(form.datos())}
                producto = acciones.ejecutar("catalogo.editar_producto", request.user, datos).valor
                mensaje = "Cambios guardados."
        except acciones.ErrorDeAccion as error:
            pasar_error(form, error)
        else:
            return responder(request, reverse("djangom_catalogo:producto", args=[producto.pk]), mensaje)
    defecto = reverse("djangom_catalogo:productos")
    return responder(request, defecto, errores_de(form), ok=False, form=form, plantilla=plantilla, contexto=contexto)


@requiere("editar")
def producto_nuevo(request):
    return _form_producto(request, None)


@requiere("editar")
def producto_editar(request, pk):
    return _form_producto(request, permisos.obtener(request.user, Producto, pk=pk))


# --- Categorías -----------------------------------------------------------------------------------------------


def arbol() -> list[tuple[Categoria, int, int]]:
    """(categoría, profundidad, productos activos) en el orden del árbol: cada una seguida de sus hijas."""
    todas = list(Categoria.objects.all())
    conteo = dict(
        Producto.objects.filter(activo=True, categoria__isnull=False)
        .values_list("categoria_id")
        .annotate(n=Count("pk"))
    )
    hijas: dict = {}
    for c in todas:
        hijas.setdefault(c.padre_id, []).append(c)
    salida, vistos = [], set()

    def bajar(padre, nivel):
        for c in hijas.get(padre, []):
            if c.pk not in vistos:
                vistos.add(c.pk)
                salida.append((c, nivel, conteo.get(c.pk, 0)))
                bajar(c.pk, nivel + 1)

    bajar(None, 0)
    return salida


@requiere("ver")
def categorias(request):
    plantilla = "djangom/catalogo/categorias.html"
    url = reverse("djangom_catalogo:categorias")
    form = CategoriaForm(request.POST or None)
    if request.method == "POST":
        if (respuesta := revisar(request, f"{modulo()}.editar")) is not None:
            return respuesta
        if form.is_valid():
            try:
                categoria = acciones.ejecutar("catalogo.crear_categoria", request.user, con_ids(form.datos())).valor
            except acciones.ErrorDeAccion as error:
                pasar_error(form, error)
            else:
                return responder(request, url, f"Categoría «{categoria.nombre}» creada.")
        contexto = {"arbol": arbol(), "puede": puede(request)}
        return responder(request, url, errores_de(form), ok=False, form=form, plantilla=plantilla, contexto=contexto)
    return render(request, plantilla, {"form": form, "arbol": arbol(), "puede": puede(request)})


@requiere("editar")
def categoria_editar(request, pk):
    categoria = get_object_or_404(Categoria, pk=pk)
    plantilla = "djangom/catalogo/categoria_form.html"
    url = reverse("djangom_catalogo:categorias")
    form = CategoriaForm(request.POST or None, instance=Categoria.objects.get(pk=categoria.pk))
    if request.method == "POST":
        if form.is_valid():
            try:
                datos = {"id": categoria.pk, **con_ids(form.datos())}
                acciones.ejecutar("catalogo.editar_categoria", request.user, datos)
            except acciones.ErrorDeAccion as error:
                pasar_error(form, error)
            else:
                return responder(request, url, "Categoría guardada.")
        contexto = {"categoria": categoria}
        return responder(request, url, errores_de(form), ok=False, form=form, plantilla=plantilla, contexto=contexto)
    return render(request, plantilla, {"form": form, "categoria": categoria})


# --- Búsqueda JSON para los documentos ------------------------------------------------------------------------


def _decimal(valor, defecto: Decimal) -> Decimal:
    try:
        numero = Decimal(str(valor).strip())
    except (InvalidOperation, ValueError):
        return defecto
    return numero if numero.is_finite() and numero > 0 else defecto


def _texto(valor) -> str | None:
    return None if valor is None else f"{valor}"


@require_safe
def buscar_json(request):
    """`?q=` → {"resultados": [{id, codigo, nombre, unidad, unidad_texto, precio, moneda, …}]}, para autocompletar
    partidas en ventas y compras. `lista` (id) y `cantidad` eligen el precio con `precio_de`; sin precio (cero),
    `precio` es null y `sin_precio` true: el documento lo pide a mano (Creativo H18). Solo productos activos; el
    código exacto va primero. Los montos van como texto: un float pierde centavos.
    """
    permiso = ajuste("CATALOGO_PERMISO_BUSCAR", "") or f"{modulo()}.ver"
    if (respuesta := revisar(request, permiso)) is not None:
        return respuesta
    consulta = (request.GET.get("q") or "").strip()
    if not consulta:
        return JsonResponse({"resultados": []})
    lista_id = id_entero(request.GET.get("lista") or "")
    lista = ListaPrecios.objects.filter(pk=lista_id).first() if lista_id else None
    cantidad = _decimal(request.GET.get("cantidad", "1"), Decimal("1"))
    resultados, mas = busqueda(consulta, lista, cantidad)
    return JsonResponse({"resultados": resultados, "mas": mas})


def busqueda(consulta: str, lista: ListaPrecios | None, cantidad: Decimal) -> tuple[list[dict], bool]:
    """(resultados, hay más) de `buscar_json`; también los devuelve la acción catalogo.buscar."""
    qs = buscar(Producto.objects.filter(activo=True), consulta, CAMPOS_BUSQUEDA).order_by("codigo")
    encontrados = list(qs[: LIMITE_BUSQUEDA + 1])
    exacto = Producto.objects.filter(activo=True, codigo__iexact=consulta).first()
    if exacto is not None:
        encontrados = [exacto, *(p for p in encontrados if p.pk != exacto.pk)]
    mas = len(encontrados) > LIMITE_BUSQUEDA
    encontrados = encontrados[:LIMITE_BUSQUEDA]
    precios = precios_para(encontrados, lista, cantidad)
    resultados = []
    for p in encontrados:
        precio = precios[p.pk]
        impuestos = {k: _texto(v) for k, v in p.config_impuestos().items()}
        resultados.append({
            "id": p.pk, "codigo": p.codigo, "nombre": p.nombre, "tipo": p.tipo, "unidad": p.unidad,
            "unidad_texto": p.unidad_legible, "clave_prod_serv": p.clave_prod_serv,
            "precio": _texto(precio.monto) if precio.monto else None, "sin_precio": not precio.monto,
            "moneda": precio.moneda, "origen": precio.origen, "lista": precio.lista.pk if precio.lista else None,
            "costo": _texto(p.costo), "inventariable": p.inventariable, "impuestos": impuestos,
        })  # fmt: skip
    return resultados, mas


# --- Importar -------------------------------------------------------------------------------------------------


class ImportarCatalogo(VistaImportar):
    importacion = ImportarProductos
    titulo = "Importar catálogo desde Excel"

    def dispatch(self, request, *args, **kwargs):
        if (respuesta := revisar(request, f"{modulo()}.editar")) is not None:
            return respuesta
        self.url_exito = reverse("djangom_catalogo:productos")
        return super().dispatch(request, *args, **kwargs)

    def crear_importacion(self):
        return ImportarProductos(usuario=self.request.user)
