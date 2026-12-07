"""Pantallas de listas de precios (con su tabla editable) y del ajuste masivo con vista previa.

Las escrituras van por `acciones.ejecutar("catalogo.…")`, como en `vistas`; la vista previa del ajuste es lectura y
sigue llamando a `servicios.previa_ajuste`.
"""

from urllib.parse import urlencode

from django.db.models import Count
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones
from djangom.texto import buscar
from djangom.web.vistas import MensajeDeError, errores_de, es_htmx, id_entero, paginar, quiere_json, responder

from . import servicios
from .forms import AjusteForm, CopiarListaForm, ListaForm, PrecioNuevoForm, RenglonForm
from .models import ListaPrecios
from .precios import aplicar_descuento
from .vistas import pasar_error, puede, requiere

POR_PAGINA_TABLA = 50  # cada renglón es un formulario: con 100 la página pesaba 170 KB


@require_safe
@requiere("ver")
def listas(request):
    listas = ListaPrecios.objects.annotate(n_precios=Count("precios")).order_by("-por_defecto", "-activa", "nombre")
    return render(request, "djangom/catalogo/listas.html", {"listas": listas, "puede": puede(request)})


def _form_lista(request, lista: ListaPrecios | None):
    plantilla = "djangom/catalogo/lista_form.html"
    contexto = {"lista": lista}
    form = ListaForm(request.POST or None, instance=ListaPrecios.objects.get(pk=lista.pk) if lista else None)
    if request.method == "POST":
        if form.is_valid():
            try:
                if lista is None:
                    guardada = acciones.ejecutar("catalogo.crear_lista", request.user, form.datos()).valor
                else:
                    datos = {"id": lista.pk, **form.datos()}
                    guardada = acciones.ejecutar("catalogo.editar_lista", request.user, datos).valor
            except acciones.ErrorDeAccion as error:
                pasar_error(form, error)
            else:
                url = reverse("djangom_catalogo:lista", args=[guardada.pk])
                return responder(request, url, "Lista guardada." if lista else f"Lista «{guardada.nombre}» creada.")
        defecto = reverse("djangom_catalogo:listas")
        return responder(
            request, defecto, errores_de(form), ok=False, form=form, plantilla=plantilla, contexto=contexto
        )
    return render(request, plantilla, {"form": form, **contexto})


@requiere("editar")
def lista_nueva(request):
    return _form_lista(request, None)


@requiere("editar")
def lista_editar(request, pk):
    return _form_lista(request, get_object_or_404(ListaPrecios, pk=pk))


# --- Detalle con la tabla editable ----------------------------------------------------------------------------


def renglones_de(lista: ListaPrecios, q: str = ""):
    """Los renglones de la tabla, por código de producto; `q` busca en código y nombre (también catalogo.lista)."""
    qs = lista.precios.select_related("producto").order_by("producto__codigo", "cantidad_minima")
    return buscar(qs, q, ["producto__busqueda"])


def _filas(lista: ListaPrecios, renglones, data=None) -> list:
    """Cada renglón con su formulario (prefijo = pk) y el precio que da hoy, para la tabla."""
    filas = []
    for r in renglones:
        r.form = RenglonForm.de(r, data)
        r.resultado = r.precio if r.es_fijo else aplicar_descuento(r.producto.precio, r.descuento)
        filas.append(r)
    return filas


def _pintar_lista(request, lista, *, pagina=None, filas=None, status=200):
    if pagina is None:
        pagina = paginar(request, renglones_de(lista, request.GET.get("q", "")), POR_PAGINA_TABLA)
        filas = _filas(lista, pagina)
    return render(request, "djangom/catalogo/lista.html", {
        "lista": lista, "pagina": pagina, "filas": filas, "puede": puede(request),
        "nuevo": PrecioNuevoForm(prefix="nuevo"),
        "copiar": CopiarListaForm(prefix="copiar", initial={"nombre": f"{lista.nombre} (copia)"}),
        "registros": servicios.historial_de_lista(lista)[:50], "q": request.GET.get("q", ""),
        "query": urlencode({"q": request.GET["q"]}) if request.GET.get("q") else "",
    }, status=status)  # fmt: skip


@require_safe
@requiere("ver")
def lista(request, pk):
    return _pintar_lista(request, get_object_or_404(ListaPrecios, pk=pk))


@require_POST
@requiere("editar")
def lista_tabla(request, pk):
    """Guarda la página visible de la tabla: los renglones cuyos pk vienen en `renglon` (los de otra página no)."""
    lista = get_object_or_404(ListaPrecios, pk=pk)
    url = reverse("djangom_catalogo:lista", args=[lista.pk])
    pks = [p for p in (id_entero(v) for v in request.POST.getlist("renglon")) if p is not None]
    renglones = list(
        lista.precios.select_related("producto").filter(pk__in=pks).order_by("producto__codigo", "cantidad_minima")
    )
    filas = _filas(lista, renglones, request.POST)
    invalidas = [f for f in filas if not f.form.is_valid()]
    if not invalidas:
        cambios = [{"renglon": f.pk, **f.form.cleaned_data} for f in filas]
        try:
            conteo = acciones.ejecutar("catalogo.guardar_tabla", request.user, {"id": lista.pk, "filas": cambios}).valor
        except acciones.ErrorDeAccion as error:
            causa = error.validacion
            por_renglon = causa.message_dict if causa is not None and hasattr(causa, "error_dict") else {}
            for f in filas:
                for mensaje in por_renglon.get(str(f.pk), []):
                    f.form.add_error(None, mensaje)
            invalidas = [f for f in filas if f.form.errors]
        else:
            partes = [f"{conteo['cambiados']} precios cambiados"] + (
                [f"{conteo['quitados']} quitados"] if conteo["quitados"] else []
            )
            return responder(request, url, ", ".join(partes) + ".")
    mensaje = f"{len(invalidas)} {'fila tiene' if len(invalidas) == 1 else 'filas tienen'} errores: no se guardó nada."
    errores = {f.form.add_prefix(c): e for f in invalidas for c, e in f.form.errors.items() if c != "__all__"}
    generales = [f"{f.producto.codigo}: {m}" for f in invalidas for m in f.form.non_field_errors()]
    if generales:
        errores["__all__"] = generales
        mensaje = generales[0] if len(invalidas) == 1 else mensaje
    if es_htmx(request) or quiere_json(request):
        texto = MensajeDeError(mensaje)
        texto.errores = errores
        return responder(request, url, texto, ok=False)
    pagina = paginar(request, renglones, POR_PAGINA_TABLA)
    return _pintar_lista(request, lista, pagina=pagina, filas=filas, status=422)


@require_POST
@requiere("editar")
def lista_agregar(request, pk):
    lista = get_object_or_404(ListaPrecios, pk=pk)
    url = reverse("djangom_catalogo:lista", args=[lista.pk])
    form = PrecioNuevoForm(request.POST, prefix="nuevo")
    if form.is_valid():
        try:
            acciones.ejecutar("catalogo.poner_precio", request.user, {"id": lista.pk, **form.cleaned_data})
        except acciones.ErrorDeAccion as error:
            pasar_error(form, error)
        else:
            return responder(request, url, f"Precio de «{form.producto.codigo}» guardado en la lista.")
    return responder(request, url, errores_de(form), ok=False, form=form)


@require_POST
@requiere("editar")
def lista_copiar(request, pk):
    lista = get_object_or_404(ListaPrecios, pk=pk)
    form = CopiarListaForm(request.POST, prefix="copiar")
    if form.is_valid():
        try:
            datos = {"id": lista.pk, "nombre": form.cleaned_data["nombre"]}
            copia = acciones.ejecutar("catalogo.copiar_lista", request.user, datos).valor
        except acciones.ErrorDeAccion as error:
            pasar_error(form, error)
        else:
            url = reverse("djangom_catalogo:lista", args=[copia.pk])
            return responder(request, url, f"Lista «{copia.nombre}» creada.")
    return responder(request, reverse("djangom_catalogo:lista", args=[lista.pk]), errores_de(form), ok=False, form=form)


# --- Ajuste masivo --------------------------------------------------------------------------------------------


@requiere("administrar")
def ajuste(request):
    """GET: el formulario. POST «previa»: la tabla de lo que cambiaría, sin escribir. POST «aplicar»: aplica si los
    precios siguen siendo los de la vista previa (firma); si no, vuelve a la vista previa con un aviso."""
    plantilla = "djangom/catalogo/ajuste.html"
    form = AjusteForm(request.POST or None)
    if request.method != "POST":
        return render(request, plantilla, {"form": form})
    if not form.is_valid():
        return render(request, plantilla, {"form": form}, status=422)
    datos = form.cleaned_data
    argumentos = (datos["categoria"], datos["porcentaje"], datos["redondeo"])
    if request.POST.get("accion") == "aplicar":
        entrada = {
            "categoria": datos["categoria"].pk if datos["categoria"] else None, "porcentaje": datos["porcentaje"],
            "redondeo": datos["redondeo"], "subcategorias": datos["subcategorias"],
            "firma": request.POST.get("firma", "")[:64],
        }  # fmt: skip
        try:
            hecho = acciones.ejecutar("catalogo.aplicar_ajuste", request.user, entrada)
        except acciones.ErrorDeAccion as error:
            if not isinstance(error.original, servicios.PreciosCambiaron):
                pasar_error(form, error)
                return render(request, plantilla, {"form": form}, status=422)
            ajustes = servicios.previa_ajuste(*argumentos, subcategorias=datos["subcategorias"])
            contexto = {
                "form": form,
                "previa": True,
                "ajustes": ajustes,
                "firma": servicios.firma_de(ajustes),
                "aviso": error.mensaje,
            }
            return render(request, plantilla, contexto, status=409)
        cambiados = hecho.valor["cambiados"]
        return responder(request, reverse("djangom_catalogo:productos"), f"Precios ajustados: {cambiados} productos.")
    ajustes = servicios.previa_ajuste(*argumentos, subcategorias=datos["subcategorias"])
    return render(
        request, plantilla, {"form": form, "previa": True, "ajustes": ajustes, "firma": servicios.firma_de(ajustes)}
    )
