"""Acciones del catálogo: lo que una persona hace en productos, categorías, listas de precios y el ajuste masivo, para
que un agente lo haga igual (docs/plataforma.md, «Contratos → acciones»).

Escritura: alta y edición de productos y categorías, cambio de precio, archivar y reactivar; alta, edición y copia de
listas, sus renglones (poner, quitar y la tabla editable) y el ajuste masivo con su vista previa. Las vistas las llaman
por `acciones.ejecutar`. Las reglas de los formularios que un agente se saltaría se revisan con los mismos formularios
de forms.py (CambiarPrecioForm, PrecioNuevoForm, RenglonForm, CopiarListaForm, AjusteForm), para que digan lo mismo;
lo demás lo revisa el `full_clean` del servicio.

Lectura: productos (los filtros del listado y las columnas del Excel), producto, buscar (el JSON que autocompleta
partidas), categorias, listas, lista, sus historiales y previa_ajuste.

El permiso sale de CATALOGO_MODULO, igual que `vistas.requiere`; la búsqueda, de CATALOGO_PERMISO_BUSCAR. Los dos se
leen al registrar las acciones (en `ready()`), no en cada llamada.
"""

from datetime import date
from decimal import Decimal
from typing import Literal

from django.core.exceptions import ValidationError
from django.db.models import Count
from pydantic import Field

from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar
from djangom.conf import ajuste

from . import servicios
from .forms import AjusteForm, CambiarPrecioForm, CopiarListaForm, FiltroProductos, PrecioNuevoForm, RenglonForm, rutas
from .models import Categoria, ListaPrecios, PrecioEnLista, Producto, Tipo
from .precios import aplicar_descuento
from .vistas import arbol, busqueda, productos_filtrados
from .vistas_listas import renglones_de

MODULO = ajuste("CATALOGO_MODULO", "catalogo")
VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
BUSCAR = ajuste("CATALOGO_PERMISO_BUSCAR", "") or VER
# Tope de cualquier lista que devuelve una lectura: un agente filtra o pide la página siguiente para ver lo demás.
TOPE = 200

SIN_ACCION = {
    "redondear": "cálculo interno de previa_ajuste y aplicar_ajuste; `redondeo` es su parámetro",
    "productos_de_categoria": "bloque de consulta del ajuste: catalogo.previa_ajuste devuelve los productos que toca",
    "firma_de": "la devuelve catalogo.previa_ajuste como `firma` y la recibe catalogo.aplicar_ajuste",
    "descendientes": "viene de models.py: lo usan el filtro `categoria` de catalogo.productos y `subcategorias` del ajuste",
}


def _post(valores: dict) -> dict:
    """Los valores como los manda un formulario HTML: una casilla apagada no viaja y lo vacío es ""."""
    return {k: "on" if v is True else str(v) for k, v in valores.items() if v is not None and v is not False}


def _formulario(clase, valores: dict):
    """El formulario de la pantalla, validado con los mismos datos: sus reglas y sus mensajes, no una copia."""
    form = clase(_post(valores))
    if not form.is_valid():
        raise ValidationError(form.errors.as_data())
    return form


def _categoria(pk: int | None, campo: str) -> Categoria | None:
    if pk is None:
        return None
    categoria = Categoria.objects.filter(pk=pk).first()
    if categoria is None:
        raise ValidationError({campo: "Esa categoría no existe."})
    return categoria


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": usuario.get_full_name() or usuario.get_username()}


def _producto_corto(producto: Producto) -> dict:
    return {"id": producto.pk, "codigo": producto.codigo, "nombre": producto.nombre}


def resumen(producto: Producto, nombres: dict[int, str]) -> dict:
    """Un producto como lo pinta la fila del listado, con las columnas del Excel (las tasas como fracción: 0.08)."""
    return {
        "id": producto.pk,
        "codigo": producto.codigo,
        "nombre": producto.nombre,
        "tipo": producto.tipo,
        "tipo_texto": producto.get_tipo_display(),
        "categoria": None
        if producto.categoria_id is None
        else {"id": producto.categoria_id, "ruta": nombres.get(producto.categoria_id, "")},
        "unidad": producto.unidad,
        "unidad_texto": producto.unidad_legible,
        "clave_prod_serv": producto.clave_prod_serv,
        "precio": producto.precio,
        "sin_precio": producto.sin_precio,
        "moneda": producto.moneda,
        "costo": producto.costo,
        "objeto_impuesto": producto.objeto_impuesto,
        "iva": producto.iva,
        "ieps_tasa": producto.ieps_tasa,
        "retiene_iva": producto.retiene_iva,
        "retiene_isr": producto.retiene_isr,
        "inventariable": producto.inventariable,
        "activo": producto.activo,
    }


def _renglon(renglon: PrecioEnLista, *, con_lista: bool = False, con_producto: bool = False) -> dict:
    """Un renglón de lista con el precio que da hoy (`resultado`), como la tabla de la lista y la del producto."""
    fila = {
        "id": renglon.pk,
        "cantidad_minima": renglon.cantidad_minima,
        "precio": renglon.precio,
        "descuento": renglon.descuento,
        "resultado": renglon.precio
        if renglon.es_fijo
        else aplicar_descuento(renglon.producto.precio, renglon.descuento),
    }
    if con_lista:
        fila["lista"] = {"id": renglon.lista_id, "nombre": renglon.lista.nombre}
    if con_producto:
        fila["producto"] = _producto_corto(renglon.producto)
    return fila


def _lista(lista: ListaPrecios) -> dict:
    return {
        "id": lista.pk,
        "nombre": lista.nombre,
        "moneda": lista.moneda,
        "desde": lista.desde,
        "hasta": lista.hasta,
        "activa": lista.activa,
        "por_defecto": lista.por_defecto,
        "estado": lista.estado[0],
        "vigente": lista.vigente(),
        "notas": lista.notas,
    }


def _registro(registro) -> dict:
    tipo = registro.content_type
    return {
        "fecha": registro.fecha,
        "evento": registro.evento,
        "evento_texto": registro.get_evento_display(),
        "quien": registro.quien,
        "usuario": _persona(registro.usuario),
        "objeto": f"{tipo.app_label}.{tipo.model}:{registro.object_id}",
        "objeto_texto": registro.objeto_texto,
        "cambios": registro.cambios,
        "nota": registro.nota,
        "origen": registro.origen,
    }


# Categorías


class CrearCategoriaIn(Entrada):
    nombre: str = Field(min_length=1, max_length=120)
    padre: int | None = Field(None, description="Id de la categoría de la que cuelga; null, primer nivel.")
    orden: int = Field(0, ge=0, le=32767, description="Acomoda a las hermanas; luego va el nombre.")
    activo: bool = True


class EditarCategoriaIn(Entrada):
    """Solo cambian los campos que vienen; `padre: null` la sube al primer nivel."""

    id: int
    nombre: str = Field("", max_length=120)
    padre: int | None = None
    orden: int = Field(0, ge=0, le=32767)
    activo: bool = True


def _datos_categoria(datos, campos) -> dict:
    valores = {c: getattr(datos, c) for c in campos}
    if "padre" in valores:
        valores["padre"] = _categoria(valores["padre"], "padre")
    return valores


@accion("catalogo.crear_categoria", permiso=EDITAR, efecto=Efecto.CONFIGURACION, entrada=CrearCategoriaIn,
        evento="catalogo.categoria_creada", servicio=servicios.guardar_categoria)  # fmt: skip
def crear_categoria(usuario, datos: CrearCategoriaIn):
    """Una categoría nueva, suelta o dentro de otra. El nombre no se repite entre hermanas."""
    return servicios.guardar_categoria(_datos_categoria(datos, datos.model_fields_set), usuario)


@accion("catalogo.editar_categoria", permiso=EDITAR, efecto=Efecto.CONFIGURACION, entrada=EditarCategoriaIn,
        modelo=Categoria, evento="catalogo.categoria_editada", servicio=servicios.guardar_categoria)  # fmt: skip
def editar_categoria(usuario, categoria: Categoria, datos: EditarCategoriaIn):
    """Cambia una categoría. No puede quedar dentro de sí misma ni de una de sus hijas."""
    campos = datos.model_fields_set - {"id"}
    return servicios.guardar_categoria(_datos_categoria(datos, campos), usuario, categoria)


# Productos


class _CamposProducto(Entrada):
    tipo: Literal["producto", "servicio"] = "producto"
    descripcion: str = ""
    categoria: int | None = Field(None, description="Id de catalogo.categorias; null, sin categoría.")
    unidad: str = Field("H87", description="c_ClaveUnidad del SAT: H87 pieza, E48 servicio, KGM kilogramo…")
    unidad_texto: str = Field("", description="Como se lee en los documentos: «pieza», «millar», «hora».")
    clave_prod_serv: str = Field("01010101", description="c_ClaveProdServ, 8 dígitos.")
    precio: Decimal = Field(Decimal("0"), description="Precio base sin impuestos; 0 es «sin precio».")
    moneda: str = "MXN"
    costo: Decimal | None = None
    objeto_impuesto: str = Field("02", description="c_ObjetoImp del SAT.")
    iva: Literal["16", "8", "0", "exento"] = "16"
    ieps_tasa: Decimal | None = Field(None, description="Fracción: 0.08 es 8 %.")
    retiene_iva: Decimal | None = Field(None, description="Fracción: 0.106667 son dos terceras partes del 16 %.")
    retiene_isr: Decimal | None = Field(None, description="Fracción: 0.0125 es 1.25 %.")
    inventariable: bool = Field(True, description="Un servicio nunca lo es: se apaga solo.")


class CrearProductoIn(_CamposProducto):
    codigo: str = Field(min_length=1, max_length=40)
    nombre: str = Field(min_length=1, max_length=200)


class EditarProductoIn(_CamposProducto):
    """Solo cambian los campos que vienen. Archivar y reactivar son sus propias acciones."""

    id: int
    codigo: str = Field("", max_length=40)
    nombre: str = Field("", max_length=200)


def _datos_producto(datos, campos, tipo_actual: str) -> dict:
    valores = {c: getattr(datos, c) for c in campos}
    if "categoria" in valores:
        valores["categoria"] = _categoria(valores["categoria"], "categoria")
    # Lo mismo que ProductoForm.clean: un servicio se queda sin existencias en vez de rechazarse.
    tipo = valores.get("tipo", tipo_actual)
    if tipo == Tipo.SERVICIO and ({"tipo", "inventariable"} & set(valores)):
        valores["inventariable"] = False
    return valores


@accion("catalogo.crear_producto", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearProductoIn,
        evento="catalogo.producto_creado", servicio=servicios.crear_producto)  # fmt: skip
def crear_producto(usuario, datos: CrearProductoIn):
    """Da de alta un producto o servicio. El código no se repite (sin importar mayúsculas)."""
    return servicios.crear_producto(_datos_producto(datos, datos.model_fields_set, Tipo.PRODUCTO), usuario)


@accion("catalogo.editar_producto", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EditarProductoIn, modelo=Producto,
        evento="catalogo.producto_editado", servicio=servicios.actualizar_producto)  # fmt: skip
def editar_producto(usuario, producto: Producto, datos: EditarProductoIn):
    """Cambia los datos de un producto; el historial guarda lo que de veras cambió."""
    campos = datos.model_fields_set - {"id"}
    return servicios.actualizar_producto(producto, _datos_producto(datos, campos, producto.tipo), usuario)


class CambiarPrecioIn(Entrada):
    id: int
    precio: Decimal = Field(description="Precio base nuevo, sin impuestos.")
    nota: str = Field("", max_length=200, description="Motivo; queda en el historial.")


@accion("catalogo.cambiar_precio", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CambiarPrecioIn, modelo=Producto,
        evento="catalogo.precio_cambiado", servicio=servicios.cambiar_precio)  # fmt: skip
def cambiar_precio(usuario, producto: Producto, datos: CambiarPrecioIn):
    """El precio base nuevo, con el antes y el después en el historial. Lo ya vendido no cambia."""
    form = _formulario(CambiarPrecioForm, {"precio": datos.precio, "nota": datos.nota})
    return servicios.cambiar_precio(producto, form.cleaned_data["precio"], usuario, nota=form.cleaned_data["nota"])


class ProductoIdIn(Entrada):
    id: int


@accion("catalogo.archivar_producto", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=ProductoIdIn,
        modelo=Producto, evento="catalogo.producto_archivado", servicio=servicios.archivar_producto)  # fmt: skip
def archivar_producto(usuario, producto: Producto, datos: ProductoIdIn):
    """Lo saca de las búsquedas y del listado de activos. No se borra: lo vendido lo sigue nombrando."""
    return servicios.archivar_producto(producto, usuario)


@accion("catalogo.reactivar_producto", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ProductoIdIn, modelo=Producto,
        evento="catalogo.producto_reactivado", servicio=servicios.reactivar_producto)  # fmt: skip
def reactivar_producto(usuario, producto: Producto, datos: ProductoIdIn):
    """Un producto archivado vuelve a las búsquedas."""
    return servicios.reactivar_producto(producto, usuario)


# Listas de precios


class CrearListaIn(Entrada):
    nombre: str = Field(min_length=1, max_length=120)
    moneda: str = "MXN"
    desde: date | None = Field(None, description="Vigente desde (incluido); null, sin límite.")
    hasta: date | None = Field(None, description="Vigente hasta (incluido); null, sin límite.")
    activa: bool = True
    por_defecto: bool = Field(False, description="Marcarla le quita la marca a la que lo era.")
    notas: str = ""


class EditarListaIn(Entrada):
    """Solo cambian los campos que vienen; `desde: null` o `hasta: null` quitan ese límite."""

    id: int
    nombre: str = Field("", max_length=120)
    moneda: str = "MXN"
    desde: date | None = None
    hasta: date | None = None
    activa: bool = True
    por_defecto: bool = False
    notas: str = ""


@accion("catalogo.crear_lista", permiso=EDITAR, efecto=Efecto.CONFIGURACION, entrada=CrearListaIn,
        evento="catalogo.lista_creada", servicio=servicios.guardar_lista)  # fmt: skip
def crear_lista(usuario, datos: CrearListaIn):
    """Una lista de precios nueva, vacía. El nombre no se repite."""
    return servicios.guardar_lista({c: getattr(datos, c) for c in datos.model_fields_set}, usuario)


@accion("catalogo.editar_lista", permiso=EDITAR, efecto=Efecto.CONFIGURACION, entrada=EditarListaIn,
        modelo=ListaPrecios, evento="catalogo.lista_editada", servicio=servicios.guardar_lista)  # fmt: skip
def editar_lista(usuario, lista: ListaPrecios, datos: EditarListaIn):
    """Cambia los datos de una lista (no sus precios)."""
    campos = datos.model_fields_set - {"id"}
    return servicios.guardar_lista({c: getattr(datos, c) for c in campos}, usuario, lista)


class PonerPrecioIn(Entrada):
    """Un precio fijo o un descuento, uno de los dos. Si el renglón (producto, cantidad mínima) ya existe, cambia."""

    id: int = Field(description="Id de la lista.")
    codigo: str = Field(min_length=1, max_length=40, description="Código del producto, sin importar mayúsculas.")
    precio: Decimal | None = None
    descuento: Decimal | None = Field(None, description="En por ciento sobre el precio base: 10 es 10 % menos.")
    cantidad_minima: Decimal | None = Field(None, description="Desde qué cantidad aplica; sin ella, 1.")


@accion("catalogo.poner_precio", permiso=EDITAR, efecto=Efecto.CONFIGURACION, entrada=PonerPrecioIn,
        modelo=ListaPrecios, evento="catalogo.precio_puesto", servicio=servicios.poner_precio)  # fmt: skip
def poner_precio(usuario, lista: ListaPrecios, datos: PonerPrecioIn):
    """El precio de un producto en la lista a partir de una cantidad."""
    form = _formulario(PrecioNuevoForm, datos.model_dump(exclude={"id"}))
    limpio = form.cleaned_data
    return servicios.poner_precio(
        lista, form.producto, usuario, precio=limpio["precio"], descuento=limpio["descuento"],
        cantidad_minima=limpio["cantidad_minima"],
    )  # fmt: skip


class RenglonIdIn(Entrada):
    id: int = Field(description="Id del renglón (catalogo.lista → renglones[].id).")


@accion("catalogo.quitar_precio", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=RenglonIdIn,
        modelo=PrecioEnLista, evento="catalogo.precio_quitado", servicio=servicios.quitar_precio)  # fmt: skip
def quitar_precio(usuario, renglon: PrecioEnLista, datos: RenglonIdIn):
    """Quita un renglón de la lista: el producto vuelve al precio base o al de otro escalón. Queda en el historial."""
    quitado = {"lista": renglon.lista_id, "producto": renglon.producto_id, "cantidad_minima": renglon.cantidad_minima}
    servicios.quitar_precio(renglon, usuario)
    return quitado


class FilaIn(Entrada):
    renglon: int = Field(description="Id del renglón; uno que ya no está en la lista se ignora.")
    precio: Decimal | None = None
    descuento: Decimal | None = None
    cantidad_minima: Decimal | None = None
    quitar: bool = False


class GuardarTablaIn(Entrada):
    id: int = Field(description="Id de la lista.")
    filas: list[FilaIn] = Field(min_length=1, max_length=TOPE)


@accion("catalogo.guardar_tabla", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=GuardarTablaIn,
        modelo=ListaPrecios, evento="catalogo.tabla_guardada", servicio=servicios.guardar_tabla)  # fmt: skip
def guardar_tabla(usuario, lista: ListaPrecios, datos: GuardarTablaIn):
    """La tabla editable de la lista en un solo envío, todo o nada; una fila con `quitar` borra su renglón (por eso
    es destructiva). Devuelve {"cambiados", "quitados"}; con errores, uno por renglón (`campo` es su id)."""
    errores, filas = {}, []
    for fila in datos.filas:
        form = RenglonForm(_post(fila.model_dump(exclude={"renglon"})))
        if form.is_valid():
            filas.append({"renglon": fila.renglon, **form.cleaned_data})
        else:
            errores[str(fila.renglon)] = [m for mensajes in form.errors.values() for m in mensajes]
    if errores:
        raise ValidationError(errores)
    return servicios.guardar_tabla(lista, filas, usuario)


class CopiarListaIn(Entrada):
    id: int
    nombre: str = Field(min_length=1, max_length=120, description="Nombre de la copia; no se repite.")


@accion("catalogo.copiar_lista", permiso=EDITAR, efecto=Efecto.CONFIGURACION, entrada=CopiarListaIn,
        modelo=ListaPrecios, evento="catalogo.lista_copiada", servicio=servicios.copiar_lista)  # fmt: skip
def copiar_lista(usuario, lista: ListaPrecios, datos: CopiarListaIn):
    """Una lista nueva con los mismos precios, sin vigencia, activa y no por defecto."""
    form = _formulario(CopiarListaForm, {"nombre": datos.nombre})
    return servicios.copiar_lista(lista, form.cleaned_data["nombre"], usuario)


# Ajuste masivo


class AjusteIn(Entrada):
    categoria: int | None = Field(None, description="Id de la categoría; null, todo el catálogo.")
    subcategorias: bool = True
    porcentaje: Decimal = Field(description="5 sube 5 %; -3 baja 3 %. Entre -99.99 y 1000, nunca 0.")
    redondeo: Literal["centavos", "pesos"] = "centavos"
    limite: int = Field(TOPE, ge=1, le=TOPE, description="Cuántos productos devolver; `total` dice cuántos son.")


class AplicarAjusteIn(AjusteIn):
    firma: str = Field("", max_length=64, description="La de catalogo.previa_ajuste: si los precios cambiaron, falla.")


def _ajuste(datos: AjusteIn) -> dict:
    valores = datos.model_dump(include={"categoria", "subcategorias", "porcentaje", "redondeo"})
    return _formulario(AjusteForm, valores).cleaned_data


def _ajustes(ajustes, limite: int) -> dict:
    return {
        "total": len(ajustes),
        "cambiados": sum(1 for a in ajustes if a.diferencia),
        "ocultas": max(len(ajustes) - limite, 0),
        "ajustes": [
            {**_producto_corto(a.producto), "antes": a.antes, "despues": a.despues, "diferencia": a.diferencia}
            for a in ajustes[:limite]
        ],
    }


@accion("catalogo.previa_ajuste", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=AjusteIn,
        servicio=servicios.previa_ajuste)  # fmt: skip
def previa_ajuste(usuario, datos: AjusteIn):
    """Lo que haría el ajuste masivo, sin escribir: cada producto con su precio antes y después (los de precio cero no
    se tocan). `firma` va a catalogo.aplicar_ajuste para no aplicar sobre precios que ya cambiaron."""
    limpio = _ajuste(datos)
    ajustes = servicios.previa_ajuste(
        limpio["categoria"], limpio["porcentaje"], limpio["redondeo"], subcategorias=limpio["subcategorias"]
    )
    return {"firma": servicios.firma_de(ajustes), **_ajustes(ajustes, datos.limite)}


@accion("catalogo.aplicar_ajuste", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=AplicarAjusteIn,
        evento="catalogo.ajuste_aplicado", errores=(servicios.PreciosCambiaron,),
        servicio=servicios.aplicar_ajuste)  # fmt: skip
def aplicar_ajuste(usuario, datos: AplicarAjusteIn):
    """Sube o baja en un porcentaje el precio base de una categoría o de todo el catálogo, en una transacción. Con
    `firma`, si los precios ya no son los de la vista previa no toca nada. `simular` también da la vista previa."""
    limpio = _ajuste(datos)
    ajustes = servicios.aplicar_ajuste(
        limpio["categoria"], limpio["porcentaje"], limpio["redondeo"], usuario,
        subcategorias=limpio["subcategorias"], firma=datos.firma,
    )  # fmt: skip
    return _ajustes(ajustes, datos.limite)


# Lecturas


class ProductosIn(PaginaIn):
    """Los filtros del listado (y del Excel que exporta)."""

    q: str = Field("", max_length=120, description="Busca en código y nombre.")
    categoria: int | None = Field(None, description="Id; incluye sus subcategorías.")
    tipo: Literal["", "producto", "servicio"] = ""
    estado: Literal["activos", "archivados", "todos"] = "activos"


@accion("catalogo.productos", permiso=VER, efecto=Efecto.LEE, entrada=ProductosIn, version=2)
def productos(usuario, datos: ProductosIn):
    """El listado del catálogo, por código, con los filtros de la pantalla y las columnas del Excel."""
    filtro = _formulario(FiltroProductos, datos.model_dump(include={"q", "categoria", "tipo", "estado"}))
    filas, pagina = paginar(productos_filtrados(filtro), datos)
    nombres = rutas()
    return {
        "productos": [resumen(p, nombres) for p in filas],
        **pagina,
    }


@accion("catalogo.producto", permiso=VER, efecto=Efecto.LEE, entrada=ProductoIdIn, modelo=Producto)
def producto(usuario, producto: Producto, datos: ProductoIdIn):
    """Un producto con su descripción y sus precios en cada lista. El historial es catalogo.historial_producto."""
    renglones = producto.precios_en_lista.select_related("lista", "producto").order_by(
        "lista__nombre", "cantidad_minima"
    )
    return {
        **resumen(producto, rutas()),
        "descripcion": producto.descripcion,
        "creado": producto.creado,
        "actualizado": producto.actualizado,
        "renglones": [_renglon(r, con_lista=True) for r in renglones[:TOPE]],
    }


class BuscarIn(Entrada):
    q: str = Field(min_length=1, max_length=120, description="Código o nombre; el código exacto va primero.")
    lista: int | None = Field(None, description="Id de la lista de precios; sin ella, la lista por defecto.")
    cantidad: Decimal = Field(Decimal("1"), gt=0, description="Elige el escalón de precio.")


@accion("catalogo.buscar", permiso=BUSCAR, efecto=Efecto.LEE, entrada=BuscarIn)
def buscar(usuario, datos: BuscarIn):
    """Lo que autocompleta una partida de venta o compra: productos activos con el precio que da la lista para esa
    cantidad. Sin precio, `precio` es null y `sin_precio` true. Hasta 20; `mas` dice si hay más."""
    lista = None
    if datos.lista is not None:
        lista = ListaPrecios.objects.filter(pk=datos.lista).first()
        if lista is None:
            raise ValidationError({"lista": "Esa lista de precios no existe."})
    resultados, mas = busqueda(datos.q.strip(), lista, datos.cantidad)
    return {"resultados": resultados, "mas": mas}


class CategoriasIn(PaginaIn):
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("catalogo.categorias", permiso=VER, efecto=Efecto.LEE, entrada=CategoriasIn, version=2)
def categorias(usuario, datos: CategoriasIn):
    """El árbol de categorías en orden de lectura (cada una seguida de sus hijas), con sus productos activos."""
    nombres = rutas()
    filas = [
        {
            "id": c.pk,
            "nombre": c.nombre,
            "ruta": nombres.get(c.pk, c.nombre),
            "padre": c.padre_id,
            "nivel": nivel,
            "orden": c.orden,
            "activo": c.activo,
            "productos": n,
        }
        for c, nivel, n in arbol()
    ]
    pagina_filas, pagina = paginar(filas, datos)
    return {"categorias": pagina_filas, **pagina}


class ListasIn(PaginaIn):
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("catalogo.listas", permiso=VER, efecto=Efecto.LEE, entrada=ListasIn, version=2)
def listas(usuario, datos: ListasIn):
    """Las listas de precios: la de por defecto primero, luego las activas; con cuántos precios tiene cada una."""
    qs = ListaPrecios.objects.annotate(n=Count("precios")).order_by("-por_defecto", "-activa", "nombre")
    filas, pagina = paginar(qs, datos)
    return {"listas": [{**_lista(x), "precios": x.n} for x in filas], **pagina}


class ListaIn(PaginaIn):
    id: int
    q: str = Field("", max_length=120, description="Busca en código y nombre del producto.")
    limite: int = Field(100, ge=1, le=TOPE)


@accion("catalogo.lista", permiso=VER, efecto=Efecto.LEE, entrada=ListaIn, modelo=ListaPrecios, version=2)
def lista(usuario, lista: ListaPrecios, datos: ListaIn):
    """Una lista con sus renglones por código de producto y el precio que da cada uno hoy."""
    filas, pagina = paginar(renglones_de(lista, datos.q), datos)
    return {
        **_lista(lista),
        "renglones": [_renglon(r, con_producto=True) for r in filas],
        **pagina,
    }


class HistorialIn(PaginaIn):
    id: int
    limite: int = Field(50, ge=1, le=TOPE)


def _historial(qs, datos: HistorialIn) -> dict:
    filas, pagina = paginar(qs, datos)
    return {"registros": [_registro(r) for r in filas], **pagina}


@accion("catalogo.historial_producto", permiso=VER, efecto=Efecto.LEE, entrada=HistorialIn, modelo=Producto,
        servicio=servicios.historial_de_producto, version=2)  # fmt: skip
def historial_producto(usuario, producto: Producto, datos: HistorialIn):
    """Lo del producto y lo de sus precios en cada lista, del más reciente al más viejo."""
    return _historial(servicios.historial_de_producto(producto), datos)


@accion("catalogo.historial_lista", permiso=VER, efecto=Efecto.LEE, entrada=HistorialIn, modelo=ListaPrecios,
        servicio=servicios.historial_de_lista, version=2)  # fmt: skip
def historial_lista(usuario, lista: ListaPrecios, datos: HistorialIn):
    """Lo de la lista y lo de cada uno de sus renglones, del más reciente al más viejo."""
    return _historial(servicios.historial_de_lista(lista), datos)
