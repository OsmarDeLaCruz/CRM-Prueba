"""La pantalla de cobro de referencia: sin JS, con teclado y con lector de código.

Un lector teclea el código y Enter: es el envío del formulario de agregar, cuyo primer botón es «Agregar». El foco vuelve
solo al campo de código, listo para la siguiente pieza. Tab lleva a los montos; Enter en un monto envía el formulario de
cobro. Las líneas viajan en campos ocultos y la cuenta la hace siempre el servidor (`consultas.previa`). La `clave` nace
con la pantalla y viaja hasta el cobro: un doble envío o un reintento recibe la misma venta.
"""

from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse

from djangom import permisos
from djangom.documentos.pdf import desglose
from djangom.permisos import requiere

from . import consultas
from .corte import formas
from .models import Turno
from .vistas import EDITAR, ejecutar, textos_de


def _clave(texto) -> str:
    try:
        return str(UUID(str(texto)))
    except ValueError:
        return str(uuid4())


def _cantidad(texto) -> Decimal:
    try:
        cantidad = Decimal(str(texto or "1").strip().replace(",", ""))
    except InvalidOperation:
        raise ValidationError({"cantidad": f"«{texto}» no es una cantidad."}) from None
    if not cantidad.is_finite() or cantidad <= 0:
        raise ValidationError({"cantidad": "La cantidad debe ser mayor que cero."})
    return cantidad


def _lineas_de(post) -> list[dict]:
    return [
        {"codigo": codigo, "cantidad": cantidad}
        for codigo, cantidad in zip(post.getlist("codigo"), post.getlist("cantidad"), strict=False)
    ]


def _agregar(lineas: list[dict], producto, cantidad: Decimal) -> None:
    """Otra pasada del mismo código suma a su línea: así el ticket no sale con el mismo producto diez veces."""
    for linea in lineas:
        if linea["codigo"].casefold() == producto.codigo.casefold():
            linea["cantidad"] = f"{_cantidad(linea['cantidad']) + cantidad:f}"
            return
    lineas.append({"codigo": producto.codigo, "cantidad": f"{cantidad:f}"})


def _a_lineas(lineas: list[dict]) -> list[consultas.Linea]:
    salida = []
    for linea in lineas:
        producto = consultas.producto_por_codigo(linea["codigo"])
        if producto is None:
            raise ValidationError({"codigo": f"El producto «{linea['codigo']}» ya no está activo: quítalo."})
        salida.append(consultas.Linea(producto, _cantidad(linea["cantidad"])))
    return salida


def _cobros_de(post) -> list[dict]:
    salida = []
    for forma in formas():
        monto = (post.get(f"pago_{forma}") or "").strip()
        if monto:
            salida.append({"forma": forma, "monto": monto, "referencia": post.get(f"referencia_{forma}") or ""})
    return salida


@requiere(EDITAR)
def cobrar(request, pk):
    turno = permisos.obtener(request.user, Turno.objects.select_related("caja__almacen", "caja__lista"), pk=pk)
    if not turno.abierto:
        messages.error(request, f"El turno {turno} ya está cerrado.")
        return redirect("djangom_pos:turno", pk=pk)
    post = request.POST if request.method == "POST" else {}
    clave = _clave(post.get("clave")) if post else str(uuid4())
    lineas = _lineas_de(post) if post else []
    errores: list[str] = []
    sugeridos = []
    if post and post.get("quitar") not in (None, ""):
        indice = int(post["quitar"]) if post["quitar"].isdigit() else -1
        if 0 <= indice < len(lineas):
            lineas.pop(indice)
    elif post.get("accion") == "cobrar":
        try:
            hecha = ejecutar(request, "pos.vender", {
                "turno": turno.pk, "clave": clave, "lineas": lineas, "cobros": _cobros_de(post),
            })  # fmt: skip
            return redirect(reverse("djangom_pos:venta", args=[hecha["id"]]) + "?nueva=1")
        except ValidationError as error:
            errores += textos_de(error)
    elif post:
        texto = (post.get("buscar") or "").strip()
        if texto:
            producto = consultas.producto_por_codigo(texto)
            if producto is None:
                sugeridos = list(consultas.coincidencias(texto))
                errores.append(f"No hay un producto con el código «{texto}».")
            else:
                try:
                    _agregar(lineas, producto, _cantidad(post.get("piezas")))
                except ValidationError as error:
                    errores += textos_de(error)
    venta, partidas, documento = None, [], None
    if lineas:
        try:
            venta, partidas, documento = consultas.previa(turno.caja, _a_lineas(lineas))
        except ValidationError as error:
            errores += textos_de(error)
    filas = [{"linea": linea, "partida": partida} for linea, partida in zip(lineas, partidas, strict=False)]
    pagos = [
        {"forma": f, "nombre": consultas.nombre_forma(f), "monto": post.get(f"pago_{f}", "") if post else "",
         "referencia": post.get(f"referencia_{f}", "") if post else ""}
        for f in formas()
    ]  # fmt: skip
    return render(request, "djangom/pos/cobrar.html", {
        "turno": turno,
        "clave": clave,
        "lineas": lineas,
        "filas": filas,
        "venta": venta,
        "desglose": desglose(documento),
        "pagos": pagos,
        "errores": errores,
        "sugeridos": sugeridos,
    }, status=422 if errores else 200)  # fmt: skip
