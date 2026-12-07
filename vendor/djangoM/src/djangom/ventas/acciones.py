"""Acciones de ventas: lo que una persona hace en el listado, la captura, el detalle y las entregas, para que un agente
lo haga igual (docs/plataforma.md, «Contratos → acciones»).

Escritura: crear y editar el borrador (encabezado y partidas), agregar, quitar y mover una partida, enviar, reabrir,
aceptar, registrar y revertir una entrega, cancelar, duplicar, nueva versión y mandar por correo. Las vistas las llaman por
`acciones.ejecutar` y siguen usando sus formularios para pintar y validar. El encabezado pasa aquí por el mismo
VentaForm de la captura (cliente activo que el usuario ve, vendedor fijo con «solo mis ventas», listas activas,
choices del SAT) y el correo por CorreoForm: un agente no se salta lo que la pantalla exige.

Lectura: listado (los filtros de la pantalla: búsqueda, estado, cliente, vendedor y periodo), detalle y vista_previa
(el recálculo de la captura sin guardar). Devuelven dicts JSON con lo que pinta la UI y un tope explícito por lista.

Clientes, direcciones, vendedores, listas, productos y almacenes viajan por id.
"""

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Literal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.http import Http404
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, accion, paginar
from djangom.catalogo.models import Producto
from djangom.documentos.forms import CorreoForm, nombre_de_usuario
from djangom.documentos.models import Condicion
from djangom.exportar import DependenciaFaltante
from djangom.sat import FormaPago, MetodoPago, Moneda, UsoCFDI

from . import acciones_notas, documentos, inventario, servicios
from .apps import MODULO
from .forms import VentaForm
from .models import Entrega, Estado, EstadoEntrega, PartidaVenta, TipoDescuento, Venta
from .servicios import CAMPOS_DOCUMENTO, CAMPOS_VENTA, DatosPartida, TransicionInvalida
from .vistas import FILTRO_ESTADO, consulta, disponibles, linea_de_tiempo, totales_del_filtro

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
# Tope de cualquier lista que devuelve una lectura: un agente pide otro periodo o el detalle para ver lo demás.
TOPE = 200
LLAVES_FK = {"cliente", "direccion_entrega", "vendedor", "lista"}

SIN_ACCION = {
    "preparar": "paso interno de ventas.crear, ventas.editar y ventas.vista_previa (partidas listas sin guardar)",
    "calculo": "única puerta de los montos: ventas.detalle y ventas.vista_previa ya devuelven totales e impuestos",
    "recalcular": "ninguna pantalla lo dispara: guardar_borrador recalcula al guardar y los montos no se escriben",
    "entregado_por_partida": "va como `entregado` en cada partida de ventas.detalle",
    "pendientes": "va como `pendiente` en cada partida de ventas.detalle",
}


__all__ = ["acciones_notas"]  # se importa para que registre sus acciones


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": nombre_de_usuario(usuario)}


def resumen(venta: Venta) -> dict:
    """Una venta como la pinta el renglón del listado (y su JSON)."""
    return {
        "id": venta.pk,
        "organizacion": venta.organizacion_id,
        "titulo": venta.titulo,
        "folio": venta.folio,
        "folio_pedido": venta.folio_pedido,
        "version": venta.version,
        "version_anterior": venta.padre_id,
        "fecha": venta.fecha,
        "cliente": {"id": venta.cliente_id, "nombre": venta.cliente.nombre},
        "vendedor": _persona(venta.vendedor),
        "estado": venta.estado,
        "estado_texto": venta.get_estado_display(),
        "vencida": venta.vencida,
        "moneda": venta.moneda,
        "total": venta.total,
    }


def _como_texto(valor) -> str:
    """El valor de un control del formulario, como lo mandaría el navegador."""
    if valor is None:
        return ""
    if isinstance(valor, Enum):
        return str(valor.value)
    if isinstance(valor, date):
        return valor.isoformat()
    return str(valor)


class Encabezado(Entrada):
    """El encabezado de la venta. En una edición solo cambian los campos que vienen; `null` deja el campo vacío
    (sin dirección, sin lista, método de pago «según la condición», uso del CFDI «el del cliente»)."""

    cliente: int | None = Field(None, description="Id de un contacto activo marcado como cliente.")
    direccion_entrega: int | None = Field(None, description="Id de una dirección del cliente.")
    vendedor: int | None = Field(None, description="Id del usuario; en el alta, quien la captura.")
    lista: int | None = Field(None, description="Id de una lista de precios activa; sin ella, el precio base.")
    moneda: Moneda | None = None
    tipo_cambio: Decimal | None = Field(None, description="A pesos; obligatorio si la moneda no es MXN.")
    condicion: Condicion | None = None
    dias_credito: int | None = Field(None, ge=0)
    metodo_pago: MetodoPago | None = None
    forma_pago: FormaPago | None = None
    uso_cfdi: UsoCFDI | None = None
    fecha: date | None = Field(None, description="En el alta, hoy si no viene.")
    vigencia: date | None = None
    notas: str | None = Field(None, description="Salen en el PDF.")
    notas_internas: str | None = None
    descuento_documento_tipo: TipoDescuento | None = Field(
        None, description="«porcentaje» (por defecto) o «monto» en la moneda de la venta."
    )
    descuento_documento: Decimal | None = Field(
        None, ge=0, description="Descuento de todo el documento, repartido por partida sobre su propio descuento."
    )
    fiscal_documento: dict | None = Field(
        None,
        description="Configuración fiscal que pisa la de todas las partidas (llaves objeto_impuesto, iva, ieps_tasa, "
        "retiene_iva, retiene_isr); null regresa a la de cada partida.",
    )  # fmt: skip


class PartidaIn(Entrada):
    id: int | None = Field(None, description="Id de una partida que ya está en el borrador: conserva su copia.")
    producto: int | None = Field(None, description="Id del producto del catálogo; sin él, partida libre.")
    descripcion: str = Field("", max_length=1000, description="Obligatoria en una partida libre.")
    cantidad: Decimal = Decimal("1")
    precio_unitario: Decimal | None = Field(None, description="Sin él, el de catálogo con la lista de la venta.")
    descuento_porcentaje: Decimal = Decimal("0")


def _encabezado(usuario, venta: Venta, datos: Encabezado) -> dict:
    """Lo que viene sobre lo que la venta ya tiene, pasado por VentaForm, el formulario de la captura: mismas reglas
    y mismos mensajes por campo. Devuelve los datos para guardar_borrador."""
    actual = {c: getattr(venta, f"{c}_id" if c in LLAVES_FK else c) for c in CAMPOS_VENTA}
    if venta.pk is None:
        actual["vendedor"] = usuario.pk  # como la captura, que propone a quien la da de alta
    for campo in datos.model_fields_set & set(CAMPOS_VENTA):
        actual[campo] = getattr(datos, campo)
    form = VentaForm({c: _como_texto(v) for c, v in actual.items()}, instance=venta, usuario=usuario)
    if not form.is_valid():
        raise ValidationError(form.errors.as_data())
    salida = form.datos()
    for campo in datos.model_fields_set & set(CAMPOS_DOCUMENTO):
        valor = getattr(datos, campo)
        if valor is None and campo != "fiscal_documento":
            valor = Venta._meta.get_field(campo).default
        salida[campo] = valor
        setattr(venta, campo, valor)  # la vista previa calcula con lo que viene, sin guardar
    return salida


def _partidas(lista: list[PartidaIn] | None) -> list[DatosPartida] | None:
    if lista is None:
        return None
    productos = Producto.objects.in_bulk({p.producto for p in lista if p.producto is not None})
    errores, salida = {}, []
    for i, p in enumerate(lista):
        producto = None
        if p.producto is not None:
            producto = productos.get(p.producto)
            if producto is None:
                errores[f"partidas-{i}-producto"] = [f"No hay un producto con id {p.producto}."]
        salida.append(DatosPartida(
            producto=producto, descripcion=p.descripcion, cantidad=p.cantidad, precio_unitario=p.precio_unitario,
            descuento_porcentaje=p.descuento_porcentaje, id=p.id,
        ))  # fmt: skip
    if errores:
        raise ValidationError(errores)
    return salida


def _borrador(venta: Venta) -> None:
    if not venta.editable:
        raise TransicionInvalida(f"Solo se edita un borrador; está {venta.get_estado_display().lower()}.")


class CrearIn(Encabezado):
    cliente: int = Field(description="Id de un contacto activo marcado como cliente.")
    partidas: list[PartidaIn] = Field(default_factory=list, description="En orden.")
    token: UUID | None = Field(None, description="El mismo token devuelve la venta ya creada (doble envío).")


@accion("ventas.crear", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="ventas.creada",
        servicio=servicios.guardar_borrador, version=2)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Da de alta una cotización en borrador con su folio, su encabezado y sus partidas, y la calcula."""
    encabezado = _encabezado(usuario, Venta(), datos)
    return servicios.guardar_borrador(None, usuario, encabezado, _partidas(datos.partidas), token=datos.token)


class EditarIn(Encabezado):
    id: int
    partidas: list[PartidaIn] | None = Field(
        None, description="Todas las partidas en orden: las que no vengan se quitan. Sin la llave, no cambian."
    )


@accion("ventas.editar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EditarIn, modelo=Venta,
        evento="ventas.editada", servicio=servicios.guardar_borrador, version=2)  # fmt: skip
def editar(usuario, venta: Venta, datos: EditarIn):
    """Corrige un borrador: los campos del encabezado que vienen y, si vienen, todas sus partidas."""
    _borrador(venta)
    encabezado = _encabezado(usuario, venta, datos)
    return servicios.guardar_borrador(venta, usuario, encabezado, _partidas(datos.partidas))


class AgregarPartidaIn(PartidaIn):
    """La partida nueva va al final; `id` es el de la venta."""

    id: int


@accion("ventas.agregar_partida", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AgregarPartidaIn, modelo=Venta,
        evento="ventas.partida_agregada", servicio=servicios.agregar_partida)  # fmt: skip
def agregar_partida(usuario, venta: Venta, datos: AgregarPartidaIn):
    """Agrega una partida al final del borrador y lo recalcula. Devuelve la partida."""
    _borrador(venta)
    (partida,) = _partidas([PartidaIn(**datos.model_dump(exclude={"id"}))])
    return servicios.agregar_partida(venta, usuario, partida)


def _partida_visible(usuario, pk: int) -> PartidaVenta:
    partida = (
        PartidaVenta.objects.select_related("venta").filter(venta__in=permisos.visibles(usuario, Venta), pk=pk).first()
    )
    if partida is None:
        raise Http404("Partida no encontrada")
    return partida


class QuitarPartidaIn(Entrada):
    partida: int = Field(description="Id de la partida.")


@accion("ventas.quitar_partida", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=QuitarPartidaIn,
        evento="ventas.partida_quitada", servicio=servicios.quitar_partida)  # fmt: skip
def quitar_partida(usuario, datos: QuitarPartidaIn):
    """Quita una partida de un borrador y lo recalcula. Devuelve la venta."""
    partida = _partida_visible(usuario, datos.partida)
    _borrador(partida.venta)
    return servicios.quitar_partida(partida, usuario)


class MoverPartidaIn(Entrada):
    partida: int = Field(description="Id de la partida.")
    posicion: int = Field(ge=1, description="Desde 1; una mayor que el número de partidas la deja al final.")


@accion("ventas.mover_partida", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=MoverPartidaIn,
        evento="ventas.partida_movida", servicio=servicios.mover_partida)  # fmt: skip
def mover_partida(usuario, datos: MoverPartidaIn):
    """Lleva una partida del borrador a otra posición y recorre las demás. Devuelve la venta."""
    partida = _partida_visible(usuario, datos.partida)
    _borrador(partida.venta)
    return servicios.mover_partida(partida, usuario, datos.posicion)


class NotaIn(Entrada):
    id: int
    nota: str = Field("", max_length=1000, description="Queda en el historial con el cambio de estado.")


@accion("ventas.enviar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=NotaIn, modelo=Venta,
        evento="ventas.enviada", servicio=servicios.enviar)  # fmt: skip
def enviar(usuario, venta: Venta, datos: NotaIn):
    """Borrador → enviada: la cotización queda congelada con los datos del cliente de hoy. No manda correo."""
    return servicios.enviar(venta, usuario, datos.nota)


@accion("ventas.reabrir", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=NotaIn, modelo=Venta,
        evento="ventas.reabierta", servicio=servicios.reabrir)  # fmt: skip
def reabrir(usuario, venta: Venta, datos: NotaIn):
    """Enviada → borrador, para corregirla."""
    return servicios.reabrir(venta, usuario, datos.nota)


@accion("ventas.aceptar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=NotaIn, modelo=Venta,
        evento="ventas.aceptada", servicio=servicios.aceptar)  # fmt: skip
def aceptar(usuario, venta: Venta, datos: NotaIn):
    """Borrador o enviada → pedido: toma el folio de pedido y, con inventario, reserva lo que falta entregar."""
    return servicios.aceptar(venta, usuario, datos.nota)


class CantidadIn(Entrada):
    partida: int = Field(description="Id de la partida del pedido.")
    cantidad: Decimal


class EntregaIn(Entrada):
    id: int
    partidas: list[CantidadIn] = Field(description="Lo que sale ahora de cada partida; ceros se ignoran.")
    fecha: date | None = Field(None, description="Sin ella, hoy. Ni futura ni anterior a la aceptación.")
    notas: str = Field("", max_length=1000)
    almacen: int | None = Field(None, description="Con inventario: de dónde sale; sin él, el almacén por defecto.")


@accion("ventas.registrar_entrega", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EntregaIn, modelo=Venta,
        evento="ventas.entrega_registrada", servicio=servicios.registrar_entrega)  # fmt: skip
def registrar_entrega(usuario, venta: Venta, datos: EntregaIn):
    """Registra lo que sale de un pedido, sin pasar de lo que falta de cada partida. Con inventario, cada partida
    inventariable lleva su salida. Devuelve la entrega."""
    almacen = datos.almacen
    opciones = inventario.almacenes()
    # Lo que exige EntregaForm: con inventario, un almacén activo (el por defecto si no se dice); sin él, ninguno.
    if opciones:
        if almacen is None:
            almacen = next((a.pk for a in opciones if a.por_defecto), None)
            if almacen is None:
                raise ValidationError({"almacen": "Elige el almacén."})
        elif almacen not in {a.pk for a in opciones}:
            raise ValidationError({"almacen": "Ese almacén no existe o no está activo."})
    elif almacen is not None:
        raise ValidationError({"almacen": "Este CRM no lleva inventario: la entrega no lleva almacén."})
    cantidades = {c.partida: c.cantidad for c in datos.partidas}
    return servicios.registrar_entrega(
        venta, usuario, cantidades, fecha=datos.fecha, notas=datos.notas, almacen_id=almacen
    )


class RevertirEntregaIn(Entrada):
    id: int = Field(description="Id de la entrega.")
    motivo: str = Field("", max_length=1000, description="Obligatorio.")


@accion("ventas.revertir_entrega", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=RevertirEntregaIn,
        evento="ventas.entrega_revertida", servicio=servicios.revertir_entrega)  # fmt: skip
def revertir_entrega(usuario, datos: RevertirEntregaIn):
    """Deshace una entrega equivocada: queda revertida con su motivo, sus salidas de inventario se revierten y la
    venta vuelve al estado que dicen las entregas que quedan."""
    entrega = Entrega.objects.filter(venta__in=permisos.visibles(usuario, Venta), pk=datos.id).first()
    if entrega is None:
        raise Http404("Entrega no encontrada")
    return servicios.revertir_entrega(entrega, usuario, datos.motivo)


class MotivoIn(Entrada):
    id: int
    motivo: str = Field("", max_length=1000, description="Obligatorio.")


@accion("ventas.cancelar", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=MotivoIn, modelo=Venta,
        evento="ventas.cancelada", servicio=servicios.cancelar)  # fmt: skip
def cancelar(usuario, venta: Venta, datos: MotivoIn):
    """Cancela con motivo y libera las reservas. Con entregas vigentes no se puede: primero se revierten."""
    return servicios.cancelar(venta, usuario, datos.motivo)


class IdIn(Entrada):
    id: int


@accion("ventas.duplicar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=Venta,
        evento="ventas.duplicada", servicio=servicios.duplicar)  # fmt: skip
def duplicar(usuario, venta: Venta, datos: IdIn):
    """Un borrador nuevo con el mismo cliente, condiciones y partidas, con los precios de hoy. Devuelve la copia."""
    return servicios.duplicar(venta, usuario)


class NuevaVersionIn(Entrada):
    id: int
    nota: str = Field("", max_length=500, description="Por qué se rehace; sin ella, «Reemplazada por <folio>».")


@accion("ventas.nueva_version", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=NuevaVersionIn, modelo=Venta,
        evento="ventas.version_nueva", servicio=servicios.nueva_version)  # fmt: skip
def nueva_version(usuario, venta: Venta, datos: NuevaVersionIn):
    """De una cotización enviada, un borrador con su folio y «-V<n>», las mismas partidas a los mismos precios; la
    enviada queda reemplazada y la oportunidad del embudo pasa a la nueva. Devuelve la versión nueva."""
    return servicios.nueva_version(venta, usuario, datos.nota)


class CorreoIn(Entrada):
    """Sin `para`, `asunto` o `mensaje`, los que propone la pantalla (el correo del cliente, el título, la plantilla)."""

    id: int
    para: str | None = Field(None, max_length=500, description="Varios, separados por coma.")
    copia: str = Field("", max_length=500)
    asunto: str | None = Field(None, max_length=200)
    mensaje: str | None = Field(None, max_length=5000)


@accion("ventas.enviar_correo", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CorreoIn, modelo=Venta,
        evento="ventas.correo_enviado", externa=True, errores=(DependenciaFaltante,))  # fmt: skip
def enviar_correo(usuario, venta: Venta, datos: CorreoIn):
    """Manda el PDF por correo; un borrador pasa a enviada en la misma operación. Devuelve {"enviados": [...]}; si el
    borrador cambió mientras se mandaba, sigue en borrador y agrega {"congelada": False, "aviso": "..."}."""
    valores = {
        "para": documentos.datos_del_cliente(venta).get("correo", "") if datos.para is None else datos.para,
        "copia": datos.copia,
        "asunto": documentos.asunto_por_defecto(venta) if datos.asunto is None else datos.asunto,
        "mensaje": documentos.mensaje_por_defecto(venta) if datos.mensaje is None else datos.mensaje,
    }
    form = CorreoForm(valores)
    if not form.is_valid():
        raise ValidationError(form.errors.as_data())
    d = form.cleaned_data
    borrador = venta.estado == Estado.BORRADOR
    enviados = documentos.enviar_por_correo(venta, usuario, d["para"], d["asunto"], d["mensaje"], copia=d["copia"])
    # Consejo 2026-10-31: si cambió durante el SMTP, enviar_por_correo ya no lanza (el rollback de esta transacción
    # borraba la nota del correo que sí salió); la salida avisa que no se congeló como enviada.
    if borrador and Venta.objects.filter(pk=venta.pk, estado=Estado.BORRADOR).exists():
        return {"enviados": enviados, "congelada": False, "aviso": documentos.AVISO_CAMBIO}
    return {"enviados": enviados}


class ListadoIn(PeriodoIn, PaginaIn):
    q: str = Field("", max_length=120, description="Folio, folio de pedido, nombre o RFC del cliente.")
    estado: str = Field("", description="abiertas, cotizaciones, pedidos o un estado (borrador, enviada…).")
    cliente: int | None = None
    vendedor: Literal["yo"] | int | None = None


@accion("ventas.listado", permiso=VER, efecto=Efecto.LEE, entrada=ListadoIn, version=2)
def listado(usuario, datos: ListadoIn):
    """Las ventas con los filtros del listado, de la más reciente a la más antigua, con la suma por moneda (sin las
    canceladas, salvo que el filtro sea «cancelada»). Trae la página (`total`, `siguiente`, `ocultas`)."""
    if datos.estado and datos.estado not in FILTRO_ESTADO:
        raise ValidationError({"estado": f"Estado desconocido: {datos.estado!r}."})
    parametros = {**datos.parametros(), "q": datos.q, "estado": datos.estado}
    if datos.cliente is not None:
        parametros["cliente"] = str(datos.cliente)
    if datos.vendedor is not None:
        parametros["vendedor"] = str(datos.vendedor)
    qs, filtros, periodo, aviso = consulta(usuario, parametros)
    filas, pagina = paginar(qs, datos)
    return {
        "filtros": {k: filtros[k] for k in ("q", "estado", "cliente", "vendedor")},
        "periodo": None
        if periodo is None
        else {"desde": periodo.desde, "hasta": periodo.hasta, "etiqueta": periodo.etiqueta},
        "aviso": aviso,
        **pagina,
        "sumas": [
            {"moneda": t["moneda"], "total": t["total"], "ventas": t["n"]}
            for t in totales_del_filtro(qs, filtros["estado"])
        ],
        "ventas": [resumen(v) for v in filas],
    }


def _partida(p: PartidaVenta, entregado: dict, faltan: dict | None = None) -> dict:
    hecho = entregado.get(p.pk, Decimal("0"))
    pendiente = p.cantidad - hecho if faltan is None else faltan.get(p.pk, Decimal("0"))
    return {
        "id": p.pk, "orden": p.orden, "producto": p.producto_id, "codigo": p.codigo, "descripcion": p.descripcion,
        "unidad": p.unidad_texto, "cantidad": p.cantidad, "precio_unitario": p.precio_unitario,
        "origen_precio": p.origen_precio, "descuento_porcentaje": p.descuento_porcentaje, "importe": p.importe,
        "descuento": p.descuento, "traslados": p.traslados, "retenciones": p.retenciones, "total": p.total,
        "entregado": hecho, "pendiente": pendiente,
    }  # fmt: skip


def _montos(venta: Venta, documento) -> dict:
    return {
        "subtotal": venta.subtotal,
        "descuento": venta.descuento,
        "traslados": venta.traslados,
        "retenciones": venta.retenciones,
        "total": venta.total,
        "impuestos": [{"texto": t, "importe": i, "resta": r} for t, i, r in documentos.desglose(documento)],
    }


@accion("ventas.detalle", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Venta)
def detalle(usuario, venta: Venta, datos: IdIn):
    """Una venta con su encabezado, partidas (con lo entregado y lo pendiente), montos, entregas, pasos y las
    acciones que hoy le aplican a este usuario. El historial de cambios es de djangom.auditoria."""
    partidas = list(venta.partidas.select_related("producto"))
    entregado = servicios.entregado_por_partida(venta)
    faltan = servicios.pendientes(venta)
    entregas = venta.entregas.prefetch_related("partidas")[:TOPE]
    return {
        **resumen(venta),
        "direccion_entrega": venta.direccion_entrega_id,
        "entrega_en": documentos.entrega_de(venta),
        "datos_cliente": documentos.datos_del_cliente(venta),
        "lista": None if venta.lista_id is None else {"id": venta.lista_id, "nombre": str(venta.lista)},
        "tipo_cambio": venta.tipo_cambio,
        "condicion": venta.condicion,
        "dias_credito": venta.dias_credito,
        "metodo_pago": venta.metodo_pago,
        "forma_pago": venta.forma_pago,
        "uso_cfdi": venta.uso_cfdi,
        "vigencia": venta.vigencia,
        "notas": venta.notas,
        "notas_internas": venta.notas_internas,
        "motivo_cancelacion": venta.motivo_cancelacion,
        "descuento_documento_tipo": venta.descuento_documento_tipo,
        "descuento_documento": venta.descuento_documento,
        "fiscal_documento": venta.fiscal_documento,
        **_montos(venta, servicios.calculo(partidas, venta.moneda, venta=venta)),
        "acreditado": venta.acreditado,
        "notas_credito": [
            acciones_notas.resumen_nota(n) for n in venta.notas_credito.select_related("venta__cliente")[:TOPE]
        ],
        "partidas": [_partida(p, entregado, faltan) for p in partidas],
        "entregas": [
            {
                "id": e.pk,
                "numero": e.numero,
                "fecha": e.fecha,
                "estado": e.estado,
                "vigente": e.estado == EstadoEntrega.REGISTRADA,
                "notas": e.notas,
                "motivo_reversion": e.motivo_reversion,
                "partidas": [{"partida": pe.partida_id, "cantidad": pe.cantidad} for pe in e.partidas.all()],
            }
            for e in entregas
        ],  # fmt: skip
        "pasos": linea_de_tiempo(venta),
        "acciones": disponibles(venta, permisos.puede(usuario, EDITAR), bool(partidas)),
    }


class VistaPreviaIn(Encabezado):
    id: int | None = Field(None, description="Id del borrador que se corrige; sin él, una venta nueva.")
    partidas: list[PartidaIn] = Field(default_factory=list)


@accion("ventas.vista_previa", permiso=EDITAR, efecto=Efecto.LEE, entrada=VistaPreviaIn,
        servicio=servicios.vista_previa, version=2)  # fmt: skip
def vista_previa(usuario, datos: VistaPreviaIn):
    """El recálculo de la captura sin guardar nada: precio sugerido, importes por partida, montos e impuestos."""
    venta = Venta() if datos.id is None else permisos.obtener(usuario, Venta, pk=datos.id)
    if venta.pk and venta.estado != Estado.BORRADOR:
        raise TransicionInvalida("Esta venta ya no es un borrador.")
    _encabezado(usuario, venta, datos)  # deja en `venta` el encabezado validado, como el formulario de la captura
    preparadas, documento = servicios.vista_previa(venta, _partidas(datos.partidas))
    return {
        "moneda": venta.moneda,
        **_montos(venta, documento),
        "partidas": [_partida(p, {}) for p in preparadas],
    }
