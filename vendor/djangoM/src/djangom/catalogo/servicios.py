"""Toda escritura del catálogo: atómica y con su registro en djangom.auditoria.

Los cambios a un renglón de una lista se registran sobre el renglón (PrecioEnLista) con `datos={"lista", "producto"}`:
así el historial del producto y el de la lista los muestran a los dos, aunque el renglón ya se haya quitado
(`historial_de_producto`, `historial_de_lista`).
"""

import hashlib
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from djangom.auditoria import Evento, Registro, cambios_entre, foto, registrar
from djangom.auditoria.bitacora import nuevo_registro
from djangom.candados import bloquear

from .models import Categoria, ListaPrecios, PrecioEnLista, Producto, descendientes

CAMPOS_PRODUCTO = [
    "tipo", "codigo", "nombre", "descripcion", "categoria", "unidad", "unidad_texto", "clave_prod_serv", "precio",
    "moneda", "costo", "objeto_impuesto", "iva", "ieps_tasa", "retiene_iva", "retiene_isr", "inventariable", "activo",
]  # fmt: skip
CAMPOS_LISTA = ["nombre", "moneda", "desde", "hasta", "activa", "por_defecto", "notas"]
CAMPOS_RENGLON = ["precio", "descuento", "cantidad_minima"]
CAMPOS_CATEGORIA = ["nombre", "padre", "orden", "activo"]

REDONDEOS = {"centavos": Decimal("0.01"), "pesos": Decimal("1")}
PORCENTAJE_MINIMO = Decimal("-99.99")  # bajar 100 % o más dejaría precios en cero o negativos
PORCENTAJE_MAXIMO = Decimal("1000")


def _cambios_de_alta(objeto, campos) -> dict:
    """{campo: [None, valor]} de lo que trae un registro recién creado."""
    return cambios_entre(dict.fromkeys(campos), objeto, campos, modelo=type(objeto))


def _asignar(objeto, datos: dict, campos) -> None:
    for campo, valor in datos.items():
        if campo not in campos and campo != "extra":
            raise ValueError(f"{type(objeto).__name__}: no se escribe «{campo}» desde aquí.")
        setattr(objeto, campo, valor)


# --- Categorías -----------------------------------------------------------------------------------------------


def guardar_categoria(datos: dict, usuario=None, categoria: Categoria | None = None) -> Categoria:
    """Crea (`categoria=None`) o actualiza una categoría."""
    with transaction.atomic():
        nueva = categoria is None
        categoria = Categoria() if nueva else Categoria.objects.select_for_update().get(pk=categoria.pk)
        antes = None if nueva else foto(categoria, CAMPOS_CATEGORIA)
        _asignar(categoria, datos, CAMPOS_CATEGORIA)
        categoria.full_clean()
        categoria.save()
        if nueva:
            registrar(categoria, usuario, Evento.CREADO, _cambios_de_alta(categoria, CAMPOS_CATEGORIA))
        else:
            registrar(categoria, usuario, Evento.CAMPO, cambios_entre(antes, categoria, CAMPOS_CATEGORIA))
    return categoria


# --- Productos ------------------------------------------------------------------------------------------------


def crear_producto(datos: dict, usuario=None, *, origen: str = "") -> Producto:
    """Da de alta un producto. `datos` son campos del modelo (los de un ModelForm limpio). ValidationError si no pasa
    full_clean (clave SAT, código repetido sin importar mayúsculas, servicio inventariable)."""
    with transaction.atomic():
        producto = Producto()
        _asignar(producto, datos, CAMPOS_PRODUCTO)
        producto.full_clean()
        producto.save()
        registrar(producto, usuario, Evento.CREADO, _cambios_de_alta(producto, CAMPOS_PRODUCTO), origen=origen)
    return producto


def actualizar_producto(producto: Producto, datos: dict, usuario=None, *, nota: str = "", origen: str = "") -> Producto:
    """Cambia los campos de `datos` y registra lo que de veras cambió (precio incluido, con antes y después)."""
    with transaction.atomic():
        producto = Producto.objects.select_for_update().get(pk=producto.pk)
        antes = foto(producto, CAMPOS_PRODUCTO)
        _asignar(producto, datos, CAMPOS_PRODUCTO)
        producto.full_clean()
        producto.save()
        evento = Evento.ESTADO if "activo" in datos and antes["activo"] != producto.activo else Evento.CAMPO
        registrar(
            producto, usuario, evento, cambios_entre(antes, producto, CAMPOS_PRODUCTO, modelo=Producto),
            nota, estado="activo", origen=origen,
        )  # fmt: skip
    return producto


def cambiar_precio(producto: Producto, precio, usuario=None, *, nota: str = "") -> Producto:
    """El precio base nuevo, con el antes y el después en la bitácora."""
    return actualizar_producto(producto, {"precio": Decimal(str(precio))}, usuario, nota=nota)


def archivar_producto(producto: Producto, usuario=None, *, nota: str = "") -> Producto:
    """Lo saca de las búsquedas y del listado de activos. No se borra: lo vendido lo sigue nombrando."""
    with transaction.atomic():
        producto = Producto.objects.select_for_update().get(pk=producto.pk)
        if not producto.activo:
            return producto
        producto.activo = False
        producto.save(update_fields=["activo", "actualizado"])
        registrar(producto, usuario, Evento.ARCHIVADO, {"activo": [True, False]}, nota, estado="activo")
    return producto


def reactivar_producto(producto: Producto, usuario=None) -> Producto:
    return actualizar_producto(producto, {"activo": True}, usuario)


# --- Listas de precios ----------------------------------------------------------------------------------------


def _quitar_otra_por_defecto(lista: ListaPrecios, usuario) -> None:
    """La lista por defecto es una: marcar otra le quita la marca a la anterior (antes de guardar, por la restricción)."""
    for otra in ListaPrecios.objects.select_for_update().filter(por_defecto=True).exclude(pk=lista.pk):
        otra.por_defecto = False
        otra.save(update_fields=["por_defecto"])
        registrar(
            otra, usuario, Evento.CAMPO, {"por_defecto": [True, False]}, f"Ahora la lista por defecto es «{lista}»."
        )


def guardar_lista(datos: dict, usuario=None, lista: ListaPrecios | None = None) -> ListaPrecios:
    """Crea (`lista=None`) o actualiza una lista de precios."""
    with transaction.atomic():
        nueva = lista is None
        lista = ListaPrecios() if nueva else ListaPrecios.objects.select_for_update().get(pk=lista.pk)
        antes = None if nueva else foto(lista, CAMPOS_LISTA)
        _asignar(lista, datos, CAMPOS_LISTA)
        lista.full_clean(validate_constraints=False)
        if lista.por_defecto:
            _quitar_otra_por_defecto(lista, usuario)
        lista.save()
        if nueva:
            registrar(lista, usuario, Evento.CREADO, _cambios_de_alta(lista, CAMPOS_LISTA))
        else:
            registrar(lista, usuario, Evento.CAMPO, cambios_entre(antes, lista, CAMPOS_LISTA))
    return lista


def _nota_renglon(renglon: PrecioEnLista) -> str:
    return f"{renglon.lista.nombre} · {renglon.producto.codigo}, desde {renglon.cantidad_minima.normalize():f}"


def _registrar_renglon(renglon, usuario, evento, cambios, nota: str = "") -> None:
    datos = {"lista": renglon.lista_id, "producto": renglon.producto_id}
    texto = _nota_renglon(renglon) + (f". {nota}" if nota else "")
    registrar(renglon, usuario, evento, cambios, texto, datos=datos, origen="precio_en_lista")


def poner_precio(lista: ListaPrecios, producto: Producto, usuario=None, *, precio=None, descuento=None,
                 cantidad_minima=Decimal("1")) -> PrecioEnLista:  # fmt: skip
    """El renglón (lista, producto, cantidad mínima): lo crea o le cambia el precio fijo o el descuento."""
    with transaction.atomic():
        renglon = (
            PrecioEnLista.objects.select_for_update()
            .filter(lista=lista, producto=producto, cantidad_minima=Decimal(str(cantidad_minima)))
            .first()
        )
        nuevo = renglon is None
        if nuevo:
            renglon = PrecioEnLista(lista=lista, producto=producto, cantidad_minima=Decimal(str(cantidad_minima)))
        antes = None if nuevo else foto(renglon, CAMPOS_RENGLON)
        renglon.precio = None if precio in (None, "") else Decimal(str(precio))
        renglon.descuento = None if descuento in (None, "") else Decimal(str(descuento))
        renglon.full_clean(validate_constraints=False)
        renglon.save()
        if nuevo:
            _registrar_renglon(renglon, usuario, Evento.CREADO, _cambios_de_alta(renglon, CAMPOS_RENGLON))
        else:
            _registrar_renglon(renglon, usuario, Evento.CAMPO, cambios_entre(antes, renglon, CAMPOS_RENGLON))
    return renglon


def quitar_precio(renglon: PrecioEnLista, usuario=None) -> None:
    """Quita un renglón de la lista. Lo que tenía queda en la bitácora (el producto vuelve al precio base o al de otro
    escalón)."""
    with transaction.atomic():
        renglon = bloquear(PrecioEnLista.objects.all()).select_related("lista", "producto").get(pk=renglon.pk)
        cambios = cambios_entre(renglon, dict.fromkeys(CAMPOS_RENGLON), CAMPOS_RENGLON, modelo=PrecioEnLista)
        _registrar_renglon(renglon, usuario, Evento.BORRADO, cambios)
        renglon.delete()


def guardar_tabla(lista: ListaPrecios, filas: list[dict], usuario=None) -> dict:
    """La tabla editable de una lista en un solo envío: cada fila {"renglon": pk, "precio", "descuento",
    "cantidad_minima", "quitar"}. Todo o nada: un error en una fila no deja aplicadas las anteriores.

    Devuelve {"cambiados": n, "quitados": n}. ValidationError con {"<pk>": [mensajes]} si alguna fila no sirve.
    """
    errores: dict = {}
    conteo = {"cambiados": 0, "quitados": 0}
    with transaction.atomic():
        actuales = {
            r.pk: r
            for r in bloquear(PrecioEnLista.objects.all()).filter(lista=lista).select_related("producto", "lista")
        }
        for fila in filas:
            renglon = actuales.get(fila["renglon"])
            if renglon is None:
                continue  # lo quitó alguien más entre tanto: no hay nada que cambiar
            if fila.get("quitar"):
                quitar_precio(renglon, usuario)
                conteo["quitados"] += 1
                continue
            antes = foto(renglon, CAMPOS_RENGLON)
            renglon.precio = fila.get("precio")
            renglon.descuento = fila.get("descuento")
            renglon.cantidad_minima = fila.get("cantidad_minima") or Decimal("1")
            try:
                renglon.full_clean(validate_constraints=False)
                duplicado = PrecioEnLista.objects.filter(
                    lista=lista, producto=renglon.producto, cantidad_minima=renglon.cantidad_minima
                ).exclude(pk=renglon.pk)
                if duplicado.exists():
                    raise ValidationError({"cantidad_minima": "Ese producto ya tiene precio desde esa cantidad."})
            except ValidationError as error:
                errores[str(renglon.pk)] = error.messages
                continue
            cambios = cambios_entre(antes, renglon, CAMPOS_RENGLON)
            if cambios:
                renglon.save()
                _registrar_renglon(renglon, usuario, Evento.CAMPO, cambios)
                conteo["cambiados"] += 1
        if errores:
            raise ValidationError(errores)  # dentro del atomic: deshace también las filas que sí pasaron
    return conteo


def copiar_lista(lista: ListaPrecios, nombre: str, usuario=None) -> ListaPrecios:
    """Una lista nueva con los mismos renglones, sin vigencia, activa y no por defecto: para la temporada siguiente."""
    with transaction.atomic():
        copia = ListaPrecios(nombre=" ".join((nombre or "").split()), moneda=lista.moneda, notas=lista.notas)
        copia.full_clean(validate_constraints=False)
        copia.save()
        renglones = [
            PrecioEnLista(
                lista=copia,
                producto_id=r.producto_id,
                precio=r.precio,
                descuento=r.descuento,
                cantidad_minima=r.cantidad_minima,
            )  # fmt: skip
            for r in lista.precios.all()
        ]
        PrecioEnLista.objects.bulk_create(renglones)
        registrar(
            copia, usuario, Evento.CREADO, _cambios_de_alta(copia, CAMPOS_LISTA),
            f"Copia de «{lista.nombre}» con {len(renglones)} precios.", datos={"copia_de": lista.pk},
        )  # fmt: skip
    return copia


# --- Ajuste masivo --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Ajuste:
    producto: Producto
    antes: Decimal
    despues: Decimal

    @property
    def diferencia(self) -> Decimal:
        return self.despues - self.antes


def redondear(valor: Decimal, redondeo: str) -> Decimal:
    """A centavos o a pesos, medio hacia arriba (2.5 → 3): lo que espera quien pidió «redondear a pesos»."""
    if redondeo not in REDONDEOS:
        raise ValueError(f"Redondeo desconocido: {redondeo!r} (válidos: {', '.join(REDONDEOS)}).")
    return valor.quantize(REDONDEOS[redondeo], rounding=ROUND_HALF_UP)


def productos_de_categoria(categoria: Categoria | None, subcategorias: bool = True):
    """Productos activos de la categoría (y de sus subcategorías); sin categoría, todos los activos."""
    qs = Producto.objects.filter(activo=True)
    if categoria is not None:
        ids = {categoria.pk} | (descendientes(categoria.pk) if subcategorias else set())
        qs = qs.filter(categoria_id__in=ids)
    return qs.order_by("codigo")


def previa_ajuste(categoria: Categoria | None, porcentaje, redondeo: str = "centavos", subcategorias: bool = True,
                  productos=None) -> list[Ajuste]:  # fmt: skip
    """Lo que haría el ajuste, sin escribir: cada producto con su precio antes y después.

    Los que no tienen precio (cero) no se tocan: subirlos un 5 % no les da precio (Creativo H18).
    """
    porcentaje = Decimal(str(porcentaje))
    if not PORCENTAJE_MINIMO <= porcentaje <= PORCENTAJE_MAXIMO:
        raise ValidationError({"porcentaje": f"El porcentaje va de {PORCENTAJE_MINIMO} a {PORCENTAJE_MAXIMO}."})
    if porcentaje == 0:
        raise ValidationError({"porcentaje": "Un ajuste de 0 % no cambia nada."})
    productos = productos if productos is not None else productos_de_categoria(categoria, subcategorias)
    factor = (Decimal("100") + porcentaje) / Decimal("100")
    ajustes = []
    for producto in productos:
        if not producto.precio:
            continue
        nuevo = redondear(producto.precio * factor, redondeo)
        ajustes.append(Ajuste(producto, producto.precio, nuevo))
    return ajustes


def firma_de(ajustes: list[Ajuste]) -> str:
    """Huella de los precios que vio la vista previa: si cambian antes de aplicar, se vuelve a mostrar."""
    texto = "|".join(f"{a.producto.pk}:{a.antes}" for a in ajustes)
    return hashlib.sha256(texto.encode()).hexdigest()[:32]


class PreciosCambiaron(Exception):
    """Algún precio cambió entre la vista previa y el aplicar: la vista previa ya no dice la verdad."""


def aplicar_ajuste(categoria: Categoria | None, porcentaje, redondeo: str = "centavos", usuario=None, *,
                   subcategorias: bool = True, firma: str = "") -> list[Ajuste]:  # fmt: skip
    """Aplica el ajuste en una transacción, un registro de bitácora por producto con el antes y el después. Los
    precios y la bitácora se escriben en lote (banco de carga 2026-10-31: un ajuste de todo el catálogo hacía dos
    escrituras por producto).

    Con `firma` (la de la vista previa), si los precios ya no son los que se vieron lanza PreciosCambiaron y no toca
    nada.
    """
    porcentaje = Decimal(str(porcentaje))
    with transaction.atomic():
        productos = list(productos_de_categoria(categoria, subcategorias).select_for_update())
        ajustes = previa_ajuste(categoria, porcentaje, redondeo, subcategorias, productos=productos)
        if firma and firma != firma_de(ajustes):
            raise PreciosCambiaron("Los precios cambiaron desde la vista previa: revísala otra vez.")
        signo = "+" if porcentaje > 0 else ""
        nota = f"Ajuste masivo {signo}{porcentaje.normalize():f} %, redondeo a {redondeo}" + (
            f", categoría «{categoria}»" if categoria is not None else ", todo el catálogo"
        )
        ahora = timezone.now()
        cambiados, registros = [], []
        for ajuste in ajustes:
            if ajuste.despues == ajuste.antes:
                continue
            producto = ajuste.producto
            producto.precio, producto.actualizado = ajuste.despues, ahora  # bulk_update no aplica auto_now
            cambiados.append(producto)
            registros.append(nuevo_registro(
                producto, usuario, Evento.CAMPO, {"precio": [str(ajuste.antes), str(ajuste.despues)]}, nota.strip(),
                origen="ajuste_masivo",
            ))  # fmt: skip
        Producto.objects.bulk_update(cambiados, ["precio", "actualizado"])
        Registro.objects.bulk_create(registros)
    return ajustes


# --- Historial ------------------------------------------------------------------------------------------------


def _registros(objeto, llave: str):
    ct_objeto = ContentType.objects.get_for_model(type(objeto))
    ct_renglon = ContentType.objects.get_for_model(PrecioEnLista)
    return Registro.objects.filter(
        Q(content_type=ct_objeto, object_id=str(objeto.pk))
        | Q(content_type=ct_renglon, **{f"datos__{llave}": objeto.pk})
    ).select_related("content_type", "usuario")


def historial_de_producto(producto: Producto):
    """Lo del producto y lo de sus precios en cada lista, del más reciente al más viejo."""
    return _registros(producto, "producto")


def historial_de_lista(lista: ListaPrecios):
    return _registros(lista, "lista")
