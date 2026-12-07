"""Acciones del inventario: lo que una persona hace en sus pantallas (movimientos manuales, reverso, conteo físico,
almacenes) y lo que ve (existencias, kardex, un movimiento, conteos), para que un agente lo haga igual
(docs/plataforma.md, «Contratos → acciones»).

Escritura: entrada, salida, traspaso y ajuste con el permiso de editar, como el alta manual; revertir, aplicar y
cancelar un conteo, guardar almacenes y recalcular con el de administrar, como sus pantallas. Las vistas las llaman por
`acciones.ejecutar` y siguen usando sus formularios para pintar y validar; aquí se repiten las reglas del formulario
que un agente se saltaría (producto inventariable, almacén activo, traspaso entre almacenes distintos, motivo del
ajuste) con los mismos mensajes.

Lectura: existencias (los filtros de la pantalla), existencia de un producto (lo que pinta la cabecera del kardex),
kardex con almacén y periodo, un movimiento, almacenes, conteos y un conteo con sus partidas. Toda lista lleva tope.

El producto viaja por id o por código (sin importar mayúsculas, como en el alta manual); los almacenes, por id.
"""

from decimal import Decimal
from typing import Literal

from django.core.exceptions import ValidationError
from django.http import Http404
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, accion, paginar
from djangom.acciones.entradas import resumen_de_pagina
from djangom.catalogo.forms import rutas
from djangom.catalogo.models import Categoria, Producto
from djangom.periodo import periodo_y_aviso

from . import servicios
from .apps import MODULO
from .models import Almacen, Conteo, Movimiento, Reserva
from .vistas import _almacenes, completar, describir, existencias_filtradas, totales_existencias
from .vistas_conteo import _conteos, _partidas

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
# Tope de cualquier lista que devuelve una lectura: un agente filtra o pide un periodo más corto para ver lo demás.
TOPE = 200

SIN_ACCION = {
    "permitir_negativo": "ajuste del CRM (INVENTARIO_PERMITIR_NEGATIVO), no una operación",
    "n": "formato de cantidades para los mensajes",
    "a_cantidad": "validación de número que corre dentro de cada acción de movimiento y de conteo",
    "a_costo": "validación de costo que corre dentro de inventario.entrada e inventario.ajuste",
    "registrar_documento": "configuración de código: el ready() de ventas o compras declara sus documentos",
    "almacen_por_defecto": "lo usan los movimientos con almacén vacío; inventario.almacenes marca `por_defecto`",
    "bloquear_existencias": "orden de candados dentro de la transacción de un documento (ventas, compras, conteo)",
    "reservar": (
        "lo aparta ventas al confirmar un pedido (ventas/inventario.py, sincronizar_reservas): la reserva sale de lo "
        "que falta entregar. Una reserva suelta de un agente quedaría sin documento que la libere y la siguiente "
        "sincronización de la venta la pisaría; el agente aparta por la acción de la venta"
    ),
    "liberar": (
        "lo libera ventas al cancelar o surtir su pedido; liberar a mano dejaría a la venta creyendo que tiene "
        "apartado lo que ya no. Ninguna pantalla lo hace"
    ),
    "disponible": "va como `disponible` (total y por almacén) en inventario.existencia",
    "valuar": (
        "lectura de reportes contables del CRM (valor al corte); inventario.existencias ya da cantidad y costo "
        "promedio vivos por almacén"
    ),
    "saldos_del_libro": "bloque de inventario.recalcular_existencias, que compara el libro con el saldo guardado",
    "kardex_del_periodo": "lo que lee inventario.kardex (y la pantalla, paginado); `kardex` es su forma de lista",
}


def _producto(usuario, valor: int | str, *, campo: str = "producto", lectura: bool = False) -> Producto:
    """El producto por id o código entre los que el usuario ve. En una escritura, con el mensaje del alta manual; en
    una lectura, «no encontrado» como el kardex (un producto que no es inventariable no tiene kardex)."""
    qs = permisos.visibles(usuario, Producto).select_related("categoria")
    if isinstance(valor, int):
        producto, texto = qs.filter(pk=valor).first(), f"el id {valor}"
    else:
        codigo = " ".join(valor.split())
        producto, texto = qs.filter(codigo__iexact=codigo).first(), f"el código «{codigo}»"
    if lectura and (producto is None or not producto.inventariable):
        raise Http404("Producto no encontrado")
    if producto is None:
        raise ValidationError({campo: f"No hay un producto con {texto}."})
    if not producto.inventariable:
        raise ValidationError({campo: f"«{producto}» no lleva inventario: en el catálogo no es inventariable."})
    return producto


def _almacen(pk: int | None, campo: str = "almacen", *, activo: bool = True) -> Almacen | None:
    """None se queda en None (el servicio usa el almacén por defecto). En un movimiento solo los activos, como el
    selector del formulario."""
    if pk is None:
        return None
    qs = Almacen.objects.filter(activo=True) if activo else Almacen.objects.all()
    almacen = qs.filter(pk=pk).first()
    if almacen is None:
        raise ValidationError({campo: "Ese almacén no existe o está inactivo." if activo else "Ese almacén no existe."})
    return almacen


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": usuario.get_full_name() or usuario.get_username()}


def _ref_almacen(almacen) -> dict | None:
    return None if almacen is None else {"id": almacen.pk, "clave": almacen.clave, "nombre": almacen.nombre}


def _ref_producto(producto) -> dict:
    return {"id": producto.pk, "codigo": producto.codigo, "nombre": producto.nombre}


def _tope(total: int, limite: int) -> dict:
    return {"total": total, "ocultas": max(total - limite, 0)}


ProductoRef = int | str
DESCRIPCION_PRODUCTO = "Id del producto o su código (sin importar mayúsculas)."
DESCRIPCION_ALMACEN = "Id de un almacén activo; sin él, el almacén por defecto."


class EntradaIn(Entrada):
    producto: ProductoRef = Field(description=DESCRIPCION_PRODUCTO)
    almacen: int | None = Field(None, description=DESCRIPCION_ALMACEN)
    cantidad: Decimal = Field(description="Mayor que cero, hasta 4 decimales.")
    costo: Decimal = Field(description="Costo unitario sin impuestos; 0 si no costó.")
    motivo: str = Field("", max_length=200)


@accion("inventario.entrada", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EntradaIn,
        evento="inventario.entrada_registrada", servicio=servicios.entrada)  # fmt: skip
def entrada(usuario, datos: EntradaIn):
    """Entran piezas a un almacén a su costo unitario; el costo promedio del almacén se recalcula."""
    producto = _producto(usuario, datos.producto)
    return servicios.entrada(
        producto, _almacen(datos.almacen), datos.cantidad, datos.costo, usuario=usuario, motivo=datos.motivo
    )


class SalidaIn(Entrada):
    producto: ProductoRef = Field(description=DESCRIPCION_PRODUCTO)
    almacen: int | None = Field(None, description=DESCRIPCION_ALMACEN)
    cantidad: Decimal = Field(description="Mayor que cero, hasta 4 decimales.")
    motivo: str = Field("", max_length=200)


@accion("inventario.salida", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=SalidaIn,
        evento="inventario.salida_registrada", servicio=servicios.salida)  # fmt: skip
def salida(usuario, datos: SalidaIn):
    """Salen piezas de un almacén a su costo promedio. No toma lo apartado para pedidos."""
    producto = _producto(usuario, datos.producto)
    return servicios.salida(producto, _almacen(datos.almacen), datos.cantidad, usuario=usuario, motivo=datos.motivo)


class TraspasoIn(Entrada):
    producto: ProductoRef = Field(description=DESCRIPCION_PRODUCTO)
    origen: int = Field(description="Id del almacén de donde salen.")
    destino: int = Field(description="Id del almacén al que entran, distinto del origen.")
    cantidad: Decimal = Field(description="Mayor que cero, hasta 4 decimales.")
    motivo: str = Field("", max_length=200)


@accion("inventario.traspaso", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=TraspasoIn,
        evento="inventario.traspaso_registrado", servicio=servicios.traspaso)  # fmt: skip
def traspaso(usuario, datos: TraspasoIn):
    """Pasan piezas de un almacén a otro con su costo promedio de origen."""
    producto = _producto(usuario, datos.producto)
    origen, destino = _almacen(datos.origen, "origen"), _almacen(datos.destino, "destino")
    if origen == destino:
        raise ValidationError({"destino": "Elige un almacén distinto del de salida."})
    return servicios.traspaso(producto, origen, destino, datos.cantidad, usuario=usuario, motivo=datos.motivo)


class AjusteIn(Entrada):
    producto: ProductoRef = Field(description=DESCRIPCION_PRODUCTO)
    almacen: int | None = Field(None, description=DESCRIPCION_ALMACEN)
    cantidad: Decimal = Field(description="Con signo: positiva suma, negativa resta; nunca cero.")
    costo: Decimal | None = Field(None, description="Solo si suma; sin él, al costo promedio.")
    motivo: str = Field(min_length=1, max_length=200)


@accion("inventario.ajuste", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AjusteIn,
        evento="inventario.ajuste_registrado", servicio=servicios.ajuste)  # fmt: skip
def ajuste(usuario, datos: AjusteIn):
    """Corrige la existencia de un almacén; el motivo es obligatorio, como en el formulario."""
    if not datos.motivo.strip():
        raise ValidationError({"motivo": "Escribe el motivo del ajuste."})
    producto = _producto(usuario, datos.producto)
    return servicios.ajuste(
        producto, _almacen(datos.almacen), datos.cantidad, costo=datos.costo, usuario=usuario, motivo=datos.motivo
    )


class RevertirIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=200, description="Por qué se revierte.")


@accion("inventario.revertir", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=RevertirIn, modelo=Movimiento,
        evento="inventario.movimiento_revertido", servicio=servicios.revertir)  # fmt: skip
def revertir(usuario, movimiento: Movimiento, datos: RevertirIn):
    """Agrega el movimiento contrario. Una vez por movimiento; un reverso no se revierte, y lo de una recepción o una
    entrega se revierte desde su documento."""
    return servicios.revertir(movimiento, usuario, datos.motivo)


class CrearConteoIn(Entrada):
    almacen: int = Field(description="Id de un almacén activo.")
    categoria: int | None = Field(None, description="Id de una categoría: solo sus productos y los de sus hijas.")
    notas: str = ""


@accion("inventario.crear_conteo", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearConteoIn,
        evento="inventario.conteo_creado", servicio=servicios.crear_conteo)  # fmt: skip
def crear_conteo(usuario, datos: CrearConteoIn):
    """Abre un conteo físico con la existencia de este momento como «sistema» de cada producto."""
    categoria = None
    if datos.categoria is not None:
        categoria = Categoria.objects.filter(pk=datos.categoria).first()
        if categoria is None:
            raise ValidationError({"categoria": "Esa categoría no existe."})
    return servicios.crear_conteo(_almacen(datos.almacen), usuario=usuario, categoria=categoria, notas=datos.notas)


class CapturarConteoIn(Entrada):
    id: int
    contados: dict[int, Decimal | str | None] = Field(
        description='{id de partida: lo contado}; null o "" la deja sin contar. Ids en inventario.conteo.'
    )


@accion("inventario.capturar_conteo", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CapturarConteoIn, modelo=Conteo,
        evento="inventario.conteo_capturado", servicio=servicios.capturar_conteo)  # fmt: skip
def capturar_conteo(usuario, conteo: Conteo, datos: CapturarConteoIn):
    """Guarda lo contado en partidas de un conteo abierto. Devuelve {"conteo", "cambiaron"}."""
    return {"conteo": conteo, "cambiaron": servicios.capturar_conteo(conteo, dict(datos.contados), usuario)}


class ConteoIdIn(Entrada):
    id: int


@accion("inventario.aplicar_conteo", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=ConteoIdIn, modelo=Conteo,
        evento="inventario.conteo_aplicado", servicio=servicios.aplicar_conteo)  # fmt: skip
def aplicar_conteo(usuario, conteo: Conteo, datos: ConteoIdIn):
    """Un ajuste por cada partida contada con diferencia, todos o ninguno, y cierra el conteo."""
    return {"conteo": conteo, "ajustes": servicios.aplicar_conteo(conteo, usuario)}


class CancelarConteoIn(Entrada):
    id: int
    motivo: str = Field("", max_length=200)


@accion("inventario.cancelar_conteo", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=CancelarConteoIn,
        modelo=Conteo, evento="inventario.conteo_cancelado", servicio=servicios.cancelar_conteo)  # fmt: skip
def cancelar_conteo(usuario, conteo: Conteo, datos: CancelarConteoIn):
    """Cierra un conteo abierto sin tocar las existencias."""
    return servicios.cancelar_conteo(conteo, usuario, datos.motivo)


class GuardarAlmacenIn(Entrada):
    """Sin `id` crea uno (nombre y clave obligatorios); con `id`, solo cambian los campos que vienen."""

    id: int | None = None
    nombre: str = Field("", max_length=120)
    clave: str = Field("", max_length=20)
    activo: bool = True
    por_defecto: bool = False
    notas: str = ""


@accion("inventario.guardar_almacen", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=GuardarAlmacenIn,
        evento="inventario.almacen_guardado", servicio=servicios.guardar_almacen)  # fmt: skip
def guardar_almacen(usuario, datos: GuardarAlmacenIn):
    """Crea o cambia un almacén. Marcarlo por defecto le quita la marca al anterior; no se desactiva el de por defecto
    ni uno con existencias."""
    almacen = None if datos.id is None else permisos.obtener(usuario, Almacen, pk=datos.id)
    campos = {nombre: getattr(datos, nombre) for nombre in datos.model_fields_set - {"id"}}
    return servicios.guardar_almacen(campos, usuario, almacen)


class RecalcularIn(Entrada):
    corregir: bool = Field(False, description="Deja el saldo como dice el libro; sin él solo compara.")
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("inventario.recalcular_existencias", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=RecalcularIn,
        evento="inventario.existencias_recalculadas", servicio=servicios.recalcular_existencias)  # fmt: skip
def recalcular_existencias(usuario, datos: RecalcularIn):
    """Lo que hace `manage.py recalcular_existencias [--corregir]`: rehace el saldo desde el libro de movimientos y
    dice en qué difiere el guardado. Sin diferencias, el saldo dice la verdad."""
    diferencias = servicios.recalcular_existencias(corregir=datos.corregir, usuario=usuario)
    vistas = diferencias[: datos.limite]
    codigos = dict(Producto.objects.filter(pk__in={d.producto_id for d in vistas}).values_list("pk", "codigo"))
    claves = dict(Almacen.objects.filter(pk__in={d.almacen_id for d in vistas}).values_list("pk", "clave"))
    return {
        "corregidas": datos.corregir and bool(diferencias),
        "diferencias": [
            {
                "producto": {"id": d.producto_id, "codigo": codigos.get(d.producto_id)},
                "almacen": {"id": d.almacen_id, "clave": claves.get(d.almacen_id)},
                "campo": d.campo,
                "guardado": d.guardado,
                "esperado": d.esperado,
            }
            for d in vistas
        ],
        **_tope(len(diferencias), datos.limite),
    }


class ExistenciasIn(PaginaIn):
    """Los filtros de la pantalla de existencias."""

    q: str = Field("", max_length=120, description="Código o nombre.")
    almacen: int | None = Field(None, description="Id del almacén; sin él, todos.")
    categoria: int | None = Field(None, description="Id de una categoría; incluye sus hijas.")
    estado: Literal["", "con_existencia", "bajo_minimo", "negativos", "apartados"] = ""


def fila_existencia(producto, nombres: dict) -> dict:
    """Un producto como lo pinta la fila de existencias (ya pasado por vistas.completar)."""
    return {
        **_ref_producto(producto),
        "categoria": nombres.get(producto.categoria_id, ""),
        "unidad": producto.unidad_legible,
        "existencia": producto.existencia,
        "apartado": producto.apartado,
        "disponible": producto.disponible,
        "minimo": producto.minimo,
        "promedio": producto.promedio,
        "valor": producto.valor,
        "bajo_minimo": producto.bajo_minimo,
    }


@accion("inventario.existencias", permiso=VER, efecto=Efecto.LEE, entrada=ExistenciasIn, version=2)
def existencias(usuario, datos: ExistenciasIn):
    """La pantalla de existencias: productos inventariables con existencia, apartado, disponible, mínimo, costo
    promedio y valor, en un almacén o en todos, con el valor total y cuántos están bajo su mínimo."""
    almacen = _almacen(datos.almacen, activo=False)
    categoria = None
    if datos.categoria is not None:
        categoria = Categoria.objects.filter(pk=datos.categoria).first()
        if categoria is None:
            raise ValidationError({"categoria": "Esa categoría no existe."})
    filtros = {"q": datos.q, "almacen": almacen, "categoria": categoria, "estado": datos.estado}
    qs = existencias_filtradas(filtros)
    nombres = rutas()
    productos, pagina = paginar(qs, datos)
    for p in productos:
        completar(p)
    valor_total, bajo_minimo = totales_existencias(qs, almacen)
    return {
        "almacen": _ref_almacen(almacen),
        "valor_total": valor_total,
        "bajo_minimo": bajo_minimo,
        "productos": [fila_existencia(p, nombres) for p in productos],
        **pagina,
    }


class ProductoIn(Entrada):
    producto: ProductoRef = Field(description=DESCRIPCION_PRODUCTO)
    almacen: int | None = Field(None, description="Id del almacén; sin él, todos.")


@accion("inventario.existencia", permiso=VER, efecto=Efecto.LEE, entrada=ProductoIn, servicio=servicios.existencia)
def existencia(usuario, datos: ProductoIn):
    """Cuánto hay de un producto y cuánto está libre, en un almacén o en todos, con su desglose por almacén y lo
    apartado para documentos (la cabecera del kardex)."""
    producto = _producto(usuario, datos.producto, lectura=True)
    almacen = _almacen(datos.almacen, activo=False)
    por_almacen = producto.existencias.select_related("almacen").order_by("almacen__nombre")
    reservas = Reserva.objects.filter(producto=producto, activa=True).select_related("almacen").order_by("pk")
    if almacen is not None:
        por_almacen, reservas = por_almacen.filter(almacen=almacen), reservas.filter(almacen=almacen)
    return {
        "producto": _ref_producto(producto),
        "almacen": _ref_almacen(almacen),
        "existencia": servicios.existencia(producto, almacen),
        "disponible": servicios.disponible(producto, almacen),
        "por_almacen": [
            {
                "almacen": _ref_almacen(e.almacen),
                "existencia": e.cantidad,
                "apartado": e.reservado,
                "disponible": e.disponible,
                "costo_promedio": e.costo_promedio,
                "valor": e.valor,
            }
            for e in por_almacen
        ],
        "reservas": [
            {"almacen": _ref_almacen(r.almacen), "cantidad": r.cantidad, "documento": r.referencia_texto}
            for r in reservas[:TOPE]
        ],
    }


class KardexIn(PeriodoIn, PaginaIn):
    producto: ProductoRef = Field(description=DESCRIPCION_PRODUCTO)
    almacen: int | None = Field(None, description="Id del almacén; sin él, todos.")
    limite: int = Field(TOPE, ge=1, le=TOPE, description="Renglones por página, en el orden del libro.")


def renglon(m: Movimiento) -> dict:
    """Un renglón del kardex (ya pasado por servicios.kardex y vistas.describir)."""
    return {
        "id": m.pk,
        "fecha": m.fecha,
        "folio": m.folio,
        "tipo": m.tipo,
        "tipo_texto": m.get_tipo_display(),
        "reverso": m.es_reverso,
        "revertido": m.revertido,
        "almacen": m.lugar,
        "detalle": m.detalle,
        "entra": m.entra,
        "sale": m.sale,
        "saldo": m.saldo,
        "costo_unitario": m.costo_unitario,
        "importe": m.importe,
        "usuario": _persona(m.usuario),
    }


@accion("inventario.kardex", permiso=VER, efecto=Efecto.LEE, entrada=KardexIn, servicio=servicios.kardex, version=2)
def kardex(usuario, datos: KardexIn):
    """El libro de un producto en un almacén (o en todos) y un periodo: saldo inicial, cada movimiento con lo que
    entra, sale y el saldo corrido, y el saldo final del periodo completo aunque la página corte los renglones; el saldo de cada renglón es el del libro, así que la página 2 continúa el
    saldo de la 1."""
    producto = _producto(usuario, datos.producto, lectura=True)
    almacen = _almacen(datos.almacen, activo=False)
    periodo, aviso = periodo_y_aviso(datos.parametros())
    k = servicios.kardex_del_periodo(producto, almacen, periodo.desde, periodo.hasta)
    inicio = (datos.pagina - 1) * datos.limite
    vistos = list(k.movimientos[inicio : inicio + datos.limite])
    describir(vistos)
    return {
        "producto": _ref_producto(producto),
        "almacen": _ref_almacen(almacen),
        "periodo": {"desde": periodo.desde, "hasta": periodo.hasta, "etiqueta": periodo.etiqueta},
        "aviso": aviso,
        "inicial": k.inicial,
        "final": k.final,
        "renglones": [renglon(m) for m in vistos],
        **resumen_de_pagina(k.cantidad, len(vistos), datos),
    }


class IdIn(Entrada):
    id: int


@accion("inventario.movimiento", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Movimiento,
        servicio=servicios.documento_que_revierte)  # fmt: skip
def movimiento(usuario, mov: Movimiento, datos: IdIn):
    """Un movimiento con su documento, su motivo y su reverso. `de_documento` dice si se revierte desde el módulo de
    su documento (una recepción, una entrega) y no con inventario.revertir."""
    describir([mov])
    reverso = Movimiento.objects.filter(revierte=mov).first()
    de_documento = servicios.documento_que_revierte(mov)
    return {
        "id": mov.pk,
        "folio": mov.folio,
        "tipo": mov.tipo,
        "tipo_texto": mov.get_tipo_display(),
        "fecha": mov.fecha,
        "producto": _ref_producto(mov.producto),
        "origen": _ref_almacen(mov.origen),
        "destino": _ref_almacen(mov.destino),
        "cantidad": mov.cantidad,
        "costo_unitario": mov.costo_unitario,
        "importe": mov.importe,
        "documento": mov.referencia_texto,
        "motivo": mov.motivo,
        "usuario": _persona(mov.usuario),
        "revierte": {"id": mov.revierte_id, "folio": mov.revierte.folio} if mov.revierte_id else None,
        "reverso": {"id": reverso.pk, "folio": reverso.folio} if reverso else None,
        "de_documento": de_documento,
        "revertible": reverso is None and not mov.es_reverso and not de_documento,
    }


class ListaIn(PaginaIn):
    limite: int = Field(TOPE, ge=1, le=TOPE)


def _almacen_fila(a: Almacen) -> dict:
    return {
        **_ref_almacen(a),
        "activo": a.activo,
        "por_defecto": a.por_defecto,
        "notas": a.notas,
        "con_existencia": a.con_existencia,
        "valor": a.valor,
    }


@accion("inventario.almacenes", permiso=VER, efecto=Efecto.LEE, entrada=ListaIn, version=2)
def almacenes(usuario, datos: ListaIn):
    """Los almacenes: activos primero y el de por defecto arriba, con cuántos productos tienen existencia y su valor."""
    qs = permisos.visibles(usuario, _almacenes())
    filas, pagina = paginar(qs, datos)
    return {"almacenes": [_almacen_fila(a) for a in filas], **pagina}


def _conteo_fila(c: Conteo) -> dict:
    return {
        "id": c.pk,
        "folio": c.folio,
        "almacen": _ref_almacen(c.almacen),
        "estado": c.estado,
        "estado_texto": c.get_estado_display(),
        "creado": c.creado,
        "notas": c.notas,
        "n_partidas": c.n_partidas,
        "n_contadas": c.n_contadas,
        "n_diferencias": c.n_diferencias,
    }


@accion("inventario.conteos", permiso=VER, efecto=Efecto.LEE, entrada=ListaIn, version=2)
def conteos(usuario, datos: ListaIn):
    """Los conteos físicos, del más reciente al más viejo, con cuántas partidas llevan contadas y con diferencia."""
    qs = permisos.visibles(usuario, _conteos()).order_by("-creado", "-pk")
    filas, pagina = paginar(qs, datos)
    return {"conteos": [_conteo_fila(c) for c in filas], **pagina}


class ConteoIn(PaginaIn):
    id: int
    ver: Literal["", "sin_contar", "contadas", "diferencias"] = Field("", description="Qué partidas, como la hoja.")
    q: str = Field("", max_length=120, description="Código o nombre del producto.")
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("inventario.conteo", permiso=VER, efecto=Efecto.LEE, entrada=ConteoIn, modelo=Conteo,
        servicio=servicios.movidos_desde, version=2)  # fmt: skip
def conteo(usuario, conteo: Conteo, datos: ConteoIn):
    """Un conteo con sus partidas: lo que dice el sistema, lo contado y la diferencia. `movido` marca los productos
    que tuvieron movimientos después de abrirlo (su «sistema» ya no es la existencia de hoy)."""
    resumen = _conteos().get(pk=conteo.pk)
    qs = _partidas(conteo, datos.ver, datos.q.strip())
    partidas, pagina = paginar(qs, datos)
    movidos = servicios.movidos_desde(conteo) if conteo.abierto else set()
    return {
        **_conteo_fila(resumen),
        "cerrado": conteo.cerrado,
        "creado_por": _persona(conteo.creado_por),
        "cerrado_por": _persona(conteo.cerrado_por),
        "hay_movidos": bool(movidos),
        "partidas": [
            {
                "id": p.pk,
                "producto": _ref_producto(p.producto),
                "sistema": p.sistema,
                "contado": p.contado,
                "diferencia": p.diferencia,
                "movido": p.producto_id in movidos,
            }
            for p in partidas
        ],
        **pagina,
    }
