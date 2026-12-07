"""Acciones del mostrador: todo lo que hace una persona en la caja, para que un agente lo haga igual.

Escritura: crear_caja, editar_caja, abrir_turno, registrar_movimiento, revertir_movimiento, vender, cancelar_venta,
devolver_venta, devolver_parcial, cerrar_turno y marcar_facturadas. Las vistas las llaman por `acciones.ejecutar`.
Lectura: cajas, turnos, turno (con su corte), buscar_producto, calcular, ventas (también las no facturadas), venta y
calcular_devolucion.
Montos en Decimal (texto o entero en JSON, nunca float). Lo ajeno no se encuentra: caja, turno y venta salen de
permisos.obtener, que ya acota por organización.

`abrir_turno` y `registrar_movimiento` declaran su `monto` para los topes del alcance de agentes. Las demás de dinero no:
la entrada de `vender` trae lo recibido, que con cambio en efectivo pasa de lo cobrado, y la de `revertir_movimiento`,
`cancelar_venta`, `devolver_venta`, `devolver_parcial` y `cerrar_turno` no trae el monto. Un tope de monto las rechaza en
vez de dejarlas pasar sin revisar; a esas se les limita con `operaciones_dia`.
"""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db.models import Count
from django.http import Http404
from django.utils import timezone
from pydantic import BeforeValidator, Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, Repetida, accion, paginar
from djangom.catalogo.models import ListaPrecios
from djangom.contactos.models import Contacto
from djangom.inventario.models import Almacen
from djangom.periodo import periodo_y_aviso
from djangom.ventas import notas
from djangom.ventas.acciones_notas import detalle_nota

from . import consultas, servicios, tickets
from .apps import MODULO
from .corte import Recibido
from .models import Caja, EstadoMostrador, MovimientoCaja, Turno, VentaMostrador

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
TOPE = 200

SIN_ACCION: dict[str, str] = {}


def _sin_float(valor):
    if isinstance(valor, float):
        raise ValueError("Un monto va como texto («1500.50») o entero, no como número flotante.")
    return valor


Cifra = Annotated[Decimal, BeforeValidator(_sin_float)]


def _dinero(valor) -> str:
    return f"{valor:.2f}"


def resumen_caja(caja: Caja) -> dict:
    abierto = consultas.turno_abierto_de(caja)
    return {
        "id": caja.pk,
        "organizacion": caja.organizacion_id,
        "nombre": caja.nombre,
        "almacen": {"id": caja.almacen_id, "nombre": caja.almacen.nombre},
        "lista": {"id": caja.lista_id, "nombre": caja.lista.nombre} if caja.lista_id else None,
        "cliente": {"id": caja.cliente_id, "nombre": caja.cliente.nombre} if caja.cliente_id else None,
        "moneda": caja.moneda,
        "activa": caja.activa,
        "turno_abierto": {"id": abierto.pk, "folio": abierto.folio} if abierto else None,
    }


def resumen_turno(turno: Turno) -> dict:
    return {
        "id": turno.pk,
        "organizacion": turno.organizacion_id,
        "folio": turno.folio,
        "caja": {"id": turno.caja_id, "nombre": turno.caja.nombre},
        "estado": turno.estado,
        "fondo": _dinero(turno.fondo),
        "moneda": turno.caja.moneda,
        "abierto_el": turno.abierto_el.isoformat(),
        "cerrado_el": turno.cerrado_el.isoformat() if turno.cerrado_el else None,
        "abrio": turno.abrio_id,
        "cerro": turno.cerro_id,
    }


def resumen_movimiento(m: MovimientoCaja) -> dict:
    return {
        "id": m.pk,
        "turno": m.turno_id,
        "tipo": m.tipo,
        "tipo_texto": m.get_tipo_display(),
        "monto": _dinero(m.monto),
        "motivo": m.motivo,
        "revierte": m.revierte_id,
        "usuario": m.usuario_id,
        "creado": m.creado.isoformat(),
    }


def _totales(qs) -> dict:
    return {moneda: {k: _dinero(v) for k, v in t.items()} for moneda, t in consultas.totales_de(qs).items()}


def _venta_hecha(m: VentaMostrador) -> dict:
    return consultas.resumen_venta(m, consultas.formas_de([m])[m.pk])


class LineaIn(Entrada):
    codigo: str = Field(min_length=1, max_length=40, description="Código del producto en el catálogo.")
    cantidad: Cifra = Decimal("1")


class RecibidoIn(Entrada):
    forma: str = Field(min_length=2, max_length=2, description="Clave c_FormaPago del SAT: «01» efectivo.")
    monto: Cifra = Field(description="Lo que entrega el cliente; en efectivo puede pasarse y se da cambio.")
    referencia: str = Field("", max_length=100)


def _lineas(lista: list[LineaIn]) -> list[consultas.Linea]:
    salida, errores = [], {}
    for i, linea in enumerate(lista):
        producto = consultas.producto_por_codigo(linea.codigo)
        if producto is None:
            errores[f"lineas-{i}-codigo"] = f"No hay un producto activo con el código «{linea.codigo}»."
        else:
            salida.append(consultas.Linea(producto, linea.cantidad))
    if errores:
        raise ValidationError(errores)
    return salida


def _cliente(usuario, pk: int | None):
    return None if pk is None else permisos.obtener(usuario, Contacto, pk=pk)


class CajaCampos(Entrada):
    almacen: int | None = None
    lista: int | None = None
    cliente: int | None = Field(None, description="El cliente de mostrador; sin él, el de POS_CLIENTE_MOSTRADOR.")
    moneda: Literal["MXN", "USD", "EUR"] = "MXN"
    activa: bool = True


class CajaNuevaIn(CajaCampos):
    nombre: str = Field(min_length=1, max_length=80)
    almacen: int


class CajaEditarIn(CajaCampos):
    id: int
    nombre: str | None = Field(None, min_length=1, max_length=80)


def _datos_caja(usuario, datos: CajaCampos) -> dict:
    """Solo lo que vino: el campo que no viene no cambia; `lista` y `cliente` en null se quitan."""
    salida = {}
    for campo in datos.model_fields_set - {"id"}:
        valor = getattr(datos, campo)
        if campo == "almacen":
            valor = Almacen.objects.filter(pk=valor, activo=True).first()
            if valor is None:
                raise ValidationError({"almacen": "Ese almacén no existe o está inactivo."})
        elif campo == "lista" and valor is not None:
            valor = ListaPrecios.objects.filter(pk=valor).first()
            if valor is None:
                raise ValidationError({"lista": "Esa lista de precios no existe."})
        elif campo == "cliente" and valor is not None:
            valor = permisos.obtener(usuario, Contacto, pk=valor)
        salida[campo] = valor
    return salida


@accion("pos.crear_caja", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CajaNuevaIn,
        evento="pos.caja_creada", servicio=servicios.guardar_caja)  # fmt: skip
def crear_caja(usuario, datos: CajaNuevaIn):
    """Da de alta una caja: nombre, almacén y, opcionales, lista de precios, cliente de mostrador y moneda."""
    return servicios.guardar_caja(usuario, _datos_caja(usuario, datos))


@accion("pos.editar_caja", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CajaEditarIn, modelo=Caja,
        evento="pos.caja_editada")  # fmt: skip
def editar_caja(usuario, caja: Caja, datos: CajaEditarIn):
    """Corrige una caja; lo que no venga no cambia. Con turno abierto no cambia de almacén ni de moneda."""
    return servicios.guardar_caja(usuario, _datos_caja(usuario, datos), caja)


class AbrirIn(Entrada):
    caja: int
    fondo: Cifra = Decimal("0")
    notas: str = ""


@accion("pos.abrir_turno", permiso=EDITAR, efecto=Efecto.DINERO, entrada=AbrirIn, modelo=Caja, pk="caja",
        evento="pos.turno_abierto", servicio=servicios.abrir_turno, monto=lambda d: d.fondo)  # fmt: skip
def abrir_turno(usuario, caja: Caja, datos: AbrirIn):
    """Abre un turno con su fondo. Una caja tiene a lo más uno abierto."""
    return resumen_turno(servicios.abrir_turno(caja, usuario, datos.fondo, notas=datos.notas))


class MovimientoIn(Entrada):
    turno: int
    tipo: Literal["entrada", "retiro"]
    monto: Cifra
    motivo: str = Field(min_length=1, max_length=200)
    clave: UUID | None = Field(None, description="Repetirla no mueve el efectivo otra vez.")


@accion("pos.registrar_movimiento", permiso=EDITAR, efecto=Efecto.DINERO, entrada=MovimientoIn, modelo=Turno,
        pk="turno", evento="pos.movimiento_registrado",
        servicio=servicios.registrar_movimiento, monto=lambda d: d.monto)  # fmt: skip
def registrar_movimiento(usuario, turno: Turno, datos: MovimientoIn):
    """Entrada o retiro de efectivo que no es un cobro, con su motivo, en un turno abierto."""
    hecho = servicios.registrar_movimiento(turno, usuario, datos.tipo, datos.monto, datos.motivo, clave=datos.clave)
    salida = resumen_movimiento(hecho)
    return (
        Repetida(salida, motivo="Ese movimiento ya estaba registrado.") if getattr(hecho, "repetido", False) else salida
    )


class RevertirMovimientoIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=200)


@accion("pos.revertir_movimiento", permiso=EDITAR, efecto=Efecto.DINERO, entrada=RevertirMovimientoIn,
        modelo=MovimientoCaja, evento="pos.movimiento_revertido",
        servicio=servicios.revertir_movimiento)  # fmt: skip
def revertir_movimiento(usuario, movimiento: MovimientoCaja, datos: RevertirMovimientoIn):
    """Deshace un movimiento con otro del tipo contrario, en su turno y mientras siga abierto."""
    return resumen_movimiento(servicios.revertir_movimiento(movimiento, usuario, datos.motivo))


class VenderIn(Entrada):
    turno: int
    clave: UUID = Field(description="La genera quien envía, una por venta: repetirla no cobra dos veces.")
    lineas: list[LineaIn] = Field(min_length=1, max_length=TOPE)
    cobros: list[RecibidoIn] = Field(default_factory=list, max_length=20)
    cliente: int | None = Field(None, description="Sin él, el cliente de mostrador de la caja.")
    tipo_cambio: Cifra | None = Field(None, description="Solo en una caja que no cobra en pesos.")
    notas: str = ""


@accion("pos.vender", permiso=EDITAR, efecto=Efecto.DINERO, entrada=VenderIn, modelo=Turno, pk="turno",
        evento="pos.venta_registrada", servicio=servicios.vender)  # fmt: skip
def vender(usuario, turno: Turno, datos: VenderIn):
    """La venta completa en una transacción: venta, entrega con salida del almacén de la caja y cobros, a los precios de
    la lista de la caja. Varias formas de pago; solo el efectivo da cambio. Devuelve la venta con su `cambio`."""
    recibidos = [Recibido(r.forma, r.monto, r.referencia) for r in datos.cobros]
    hecha = servicios.vender(
        turno, usuario, _lineas(datos.lineas), recibidos, clave=datos.clave,
        cliente=_cliente(usuario, datos.cliente), tipo_cambio=datos.tipo_cambio, notas=datos.notas,
    )  # fmt: skip
    salida = _venta_hecha(hecha)
    return Repetida(salida, motivo=f"La venta {hecha} ya estaba hecha con esa clave.") if hecha.repetida else salida


class MotivoIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=500)


@accion("pos.cancelar_venta", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=MotivoIn, modelo=VentaMostrador,
        evento="pos.venta_cancelada", servicio=servicios.cancelar_venta)  # fmt: skip
def cancelar_venta(usuario, hecha: VentaMostrador, datos: MotivoIn):
    """Deshace una venta en el turno abierto donde se hizo: mercancía de vuelta y cada recibo revertido."""
    return _venta_hecha(servicios.cancelar_venta(hecha, usuario, datos.motivo))


class DevolverIn(MotivoIn):
    forma_pago: str = Field("", max_length=2, description="Sin ella, el dinero sale en la forma en que entró.")


@accion("pos.devolver_venta", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=DevolverIn, modelo=VentaMostrador,
        evento="pos.venta_devuelta", servicio=servicios.devolver_venta)  # fmt: skip
def devolver_venta(usuario, hecha: VentaMostrador, datos: DevolverIn):
    """El cliente regresa toda la venta: mercancía al almacén y el dinero sale en el turno abierto de la misma caja,
    aunque la venta sea de un turno cerrado, que no cambia."""
    return _venta_hecha(servicios.devolver_venta(hecha, usuario, datos.motivo, forma_pago=datos.forma_pago))


class LineaDevueltaIn(Entrada):
    partida: int = Field(description="Id de la partida de la venta (`partidas` de pos.venta).")
    cantidad: Cifra = Field(description="Cuánto regresa el cliente de esa partida.")
    regresa: Cifra | None = Field(None, description="Lo que vuelve al almacén, si no es todo (dañado).")


class CalcularDevolucionIn(Entrada):
    id: int
    lineas: list[LineaDevueltaIn] = Field(min_length=1, max_length=TOPE)
    forma_pago: str = Field("", max_length=2, description="Toda en esta forma; vacío: la forma en que entró.")


class DevolverParteIn(CalcularDevolucionIn):
    motivo: str = Field(min_length=1, max_length=500)
    clave: UUID = Field(description="La genera quien envía: el mismo envío no devuelve dos veces.")


def _cantidades(lineas: list[LineaDevueltaIn]) -> dict:
    partidas = [linea.partida for linea in lineas]
    if len(partidas) != len(set(partidas)):
        raise ValidationError({"lineas": "Una partida va una sola vez."})
    return {linea.partida: linea.cantidad for linea in lineas}


def _resumen_reembolso(nota) -> list[dict]:
    return [
        {"folio": p.folio, "forma": p.forma_pago, "forma_texto": consultas.nombre_forma(p.forma_pago),
         "monto": _dinero(-p.monto)}
        for p in consultas.reembolsos_de(nota)
    ]  # fmt: skip


@accion("pos.calcular_devolucion", permiso=VER, efecto=Efecto.LEE, entrada=CalcularDevolucionIn, modelo=VentaMostrador)
def calcular_devolucion(usuario, hecha: VentaMostrador, datos: CalcularDevolucionIn):
    """Lo que haría pos.devolver_parcial, sin guardar nada: el total de la nota, cuánto dinero sale y en qué forma."""
    previa = consultas.previa_devolucion(hecha, _cantidades(datos.lineas), datos.forma_pago)
    return {
        "total_nota": _dinero(previa["nota"].totales.total),
        "reembolso": _dinero(previa["reembolso"]),
        "formas": [{"forma": forma, "monto": _dinero(monto)} for forma, monto in previa["formas"]],
    }


@accion("pos.devolver_parcial", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=DevolverParteIn, modelo=VentaMostrador,
        evento="pos.devolucion_parcial", servicio=servicios.devolver_parcial)  # fmt: skip
def devolver_parcial(usuario, hecha: VentaMostrador, datos: DevolverParteIn):
    """El cliente regresa una parte: nota de crédito por líneas y cantidades, entrada al almacén de lo devuelto si se
    inventaría y el dinero sale en el turno abierto de la misma caja. Devuelve la nota y las filas del reembolso."""
    regresan = None
    if any(linea.regresa is not None for linea in datos.lineas):
        regresan = {ln.partida: ln.cantidad if ln.regresa is None else ln.regresa for ln in datos.lineas}
    nota = servicios.devolver_parcial(
        hecha, usuario, _cantidades(datos.lineas), datos.motivo, clave=datos.clave, forma_pago=datos.forma_pago,
        regresan=regresan,
    )  # fmt: skip
    salida = {**detalle_nota(nota), "reembolso": _resumen_reembolso(nota)}
    return Repetida(salida, motivo=f"La nota {nota} ya estaba hecha con esa clave.") if nota.repetida else salida


class CerrarIn(Entrada):
    id: int
    contado: dict[str, Cifra] = Field(description="{forma de pago: lo contado}. El efectivo siempre se cuenta.")
    notas: str = ""


@accion("pos.cerrar_turno", permiso=EDITAR, efecto=Efecto.DINERO, entrada=CerrarIn, modelo=Turno,
        evento="pos.turno_cerrado", servicio=servicios.cerrar_turno)  # fmt: skip
def cerrar_turno(usuario, turno: Turno, datos: CerrarIn):
    """Cierra con el arqueo: esperado contra contado por forma de pago. Después el turno ya no cambia."""
    cerrado = servicios.cerrar_turno(turno, usuario, datos.contado, notas=datos.notas)
    return {**resumen_turno(cerrado), "corte": consultas.resumen_corte(consultas.corte_de(cerrado))}


class FacturadasIn(Entrada):
    ventas: list[int] = Field(min_length=1, max_length=TOPE, description="Ids de pos.ventas.")
    factura: str = Field(min_length=1, max_length=80, description="La referencia que dio quien timbró.")


@accion("pos.marcar_facturadas", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=FacturadasIn,
        evento="pos.ventas_facturadas", servicio=servicios.marcar_facturadas)  # fmt: skip
def marcar_facturadas(usuario, datos: FacturadasIn):
    """Anota la referencia de la factura en ventas vigentes sin factura. No genera ningún CFDI."""
    visibles = permisos.visibles(usuario, VentaMostrador.objects.filter(pk__in=datos.ventas))
    mostradores = list(visibles)
    if len(mostradores) != len(set(datos.ventas)):
        raise Http404("Venta no encontrada")
    return {"marcadas": servicios.marcar_facturadas(mostradores, usuario, datos.factura), "factura": datos.factura}


class CajasIn(PaginaIn):
    solo_activas: bool = False


@accion("pos.cajas", permiso=VER, efecto=Efecto.LEE, entrada=CajasIn)
def cajas(usuario, datos: CajasIn):
    """Las cajas con su almacén, lista, cliente de mostrador y turno abierto."""
    filas, pagina = paginar(consultas.cajas_de(usuario, solo_activas=datos.solo_activas), datos)
    return {"cajas": [resumen_caja(c) for c in filas], **pagina}


class TurnosIn(PeriodoIn, PaginaIn):
    caja: int | None = None
    estado: Literal["abierto", "cerrado"] | None = None


@accion("pos.turnos", permiso=VER, efecto=Efecto.LEE, entrada=TurnosIn)
def turnos(usuario, datos: TurnosIn):
    """Los turnos por caja, estado y periodo de apertura (mes o rango)."""
    periodo, aviso = periodo_y_aviso(datos.parametros(), timezone.localdate(), defecto=None)
    qs = consultas.turnos_de(usuario, caja=datos.caja, estado=datos.estado or "", periodo=periodo)
    filas, pagina = paginar(qs, datos)
    return {"turnos": [resumen_turno(t) for t in filas], "aviso_periodo": aviso, **pagina}


class IdIn(Entrada):
    id: int


@accion("pos.turno", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Turno)
def turno(usuario, turno: Turno, datos: IdIn):
    """Un turno con su corte (esperado contra contado por forma), movimientos, totales de venta por moneda y los reversos de
    `pagos` que llegaron ya cerrado (ajustes fuera de turno: no están en su corte)."""
    return {
        **resumen_turno(turno),
        "corte": consultas.resumen_corte(consultas.corte_de(turno)),
        "movimientos": [resumen_movimiento(m) for m in turno.movimientos.all()],
        "ajustes_fuera_de_turno": [consultas.resumen_ajuste(p) for p in consultas.ajustes_fuera_de_turno(turno)],
        "ventas": consultas.ventas_de(usuario, turno=turno).aggregate(n=Count("pk"))["n"],
        "totales": _totales(consultas.ventas_de(usuario, turno=turno)),
    }


class BuscarIn(Entrada):
    caja: int
    texto: str = Field(min_length=1, max_length=120, description="El código exacto, o parte del código o del nombre.")


@accion("pos.buscar_producto", permiso=VER, efecto=Efecto.LEE, entrada=BuscarIn, modelo=Caja, pk="caja")
def buscar_producto(usuario, caja: Caja, datos: BuscarIn):
    """Por código exacto (lo que manda un lector) o, si no hay, por código o nombre; con el precio de la lista de la caja
    y lo disponible en su almacén."""
    exacto = consultas.producto_por_codigo(datos.texto)
    productos = [exacto] if exacto else list(consultas.coincidencias(datos.texto))
    return {"exacto": exacto is not None, "productos": [consultas.ficha(p, caja) for p in productos]}


class CalcularIn(Entrada):
    caja: int
    lineas: list[LineaIn] = Field(min_length=1, max_length=TOPE)
    cliente: int | None = None
    tipo_cambio: Cifra | None = None


@accion("pos.calcular", permiso=VER, efecto=Efecto.LEE, entrada=CalcularIn, modelo=Caja, pk="caja")
def calcular(usuario, caja: Caja, datos: CalcularIn):
    """Lo que se va a cobrar, sin guardar nada: partidas y totales con la misma cuenta que usa pos.vender."""
    venta, partidas, _ = consultas.previa(
        caja, _lineas(datos.lineas), _cliente(usuario, datos.cliente), datos.tipo_cambio
    )
    return {
        "moneda": venta.moneda,
        "partidas": [
            {"codigo": p.codigo, "descripcion": p.descripcion, "cantidad": str(p.cantidad),
             "precio_unitario": f"{p.precio_unitario:.4f}", "total": _dinero(p.total)}
            for p in partidas
        ],
        "subtotal": _dinero(venta.subtotal),
        "descuento": _dinero(venta.descuento),
        "traslados": _dinero(venta.traslados),
        "retenciones": _dinero(venta.retenciones),
        "total": _dinero(venta.total),
    }  # fmt: skip


class VentasIn(PeriodoIn, PaginaIn):
    caja: int | None = None
    turno: int | None = None
    estado: Literal["vigente", "cancelada", "devuelta"] | None = None
    no_facturadas: bool = Field(False, description="Las vigentes sin factura: el insumo de una factura global.")


@accion("pos.ventas", permiso=VER, efecto=Efecto.LEE, entrada=VentasIn)
def ventas(usuario, datos: VentasIn):
    """Ventas por turno, caja y mes o rango, con sus montos fiscales y formas de pago; los totales, {moneda: montos}, no suman
    canceladas."""
    periodo, aviso = periodo_y_aviso(datos.parametros(), timezone.localdate(), defecto=None)
    qs = consultas.ventas_de(
        usuario, caja=datos.caja, turno=datos.turno, periodo=periodo, estado=datos.estado or "",
        no_facturadas=datos.no_facturadas,
    )  # fmt: skip
    filas, pagina = paginar(qs, datos)
    formas_por_venta = consultas.formas_de(filas)
    return {
        "ventas": [consultas.resumen_venta(m, formas_por_venta[m.pk]) for m in filas],
        "totales": _totales(qs),
        "aviso_periodo": aviso,
        **pagina,
    }


@accion("pos.venta", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=VentaMostrador)
def venta(usuario, hecha: VentaMostrador, datos: IdIn):
    """Una venta con lo que pinta su ticket: partidas, cobros, cambio y motivo si se deshizo."""
    ticket = tickets.contexto(hecha)
    return {
        **_venta_hecha(hecha),
        "motivo": hecha.motivo,
        "con_letra": ticket["con_letra"],
        "partidas": [
            {"codigo": p.codigo, "descripcion": p.descripcion, "cantidad": str(p.cantidad),
             "precio_unitario": f"{p.precio_unitario:.4f}", "total": _dinero(p.total)}
            for p in ticket["partidas"]
        ],
        "cobros": [{**c, "monto": _dinero(c["monto"])} for c in ticket["cobros"]],
        "vigente": hecha.estado == EstadoMostrador.VIGENTE,
        "lineas_devolvibles": [
            {**ln, "cantidad": str(ln["cantidad"]), "devuelto": str(ln["devuelto"]), "disponible": str(ln["disponible"])}
            for ln in consultas.lineas_devolvibles(hecha)
        ],
        "notas_credito": [
            {**detalle_nota(n), "reembolso": _resumen_reembolso(n)} for n in notas.notas_de(usuario, venta=hecha.venta_id)
        ],
    }  # fmt: skip
