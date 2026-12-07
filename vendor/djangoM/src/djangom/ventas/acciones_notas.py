"""Acciones de las notas de crédito. Las carga `acciones`, que es el módulo que se descubre solo.

Emitir y cancelar mueven lo que el cliente debe y lo que hay que devolverle: efecto `dinero` y permiso de administrar, como
las devoluciones de djangom.pagos, para que un agente pida confirmación si el proyecto la exige (`confirmar`).
"""

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from django.core.exceptions import ValidationError
from django.utils import timezone
from pydantic import Field

from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, Repetida, accion, paginar
from djangom.periodo import periodo_y_aviso

from . import inventario, notas
from .apps import MODULO
from .models import NotaCredito, Venta

VER = f"{MODULO}.ver"
ADMINISTRAR = f"{MODULO}.administrar"
TOPE = 200

SIN_ACCION = {
    "acumular": "cálculo puro: lo usa ventas.calcular_nota",
    "calcular_nota": "cálculo puro: lo usa ventas.calcular_nota",
    "acreditado_por_partida": "va como `acreditado` y `disponible` en ventas.calcular_nota y en cada renglón de ventas.nota",
    "disponible_por_partida": "va como `disponible` en ventas.calcular_nota",
    "hecha": "paso interno de la idempotencia de ventas.emitir_nota y pos.devolver_parcial",
    "por_timbrar": "la entrada de un futuro `cfdi` en Python; un agente la lee con ventas.notas y estado_fiscal",
    "notas_de": "la consulta de ventas.notas",
    "exigible": "lo lee djangom.pagos por la fuente de ventas: el saldo ya sale en pagos.documento",
    "exigible_sql": "lo lee djangom.pagos por la fuente de ventas, en la base",
    "de_contacto": "lo lee djangom.pagos para el estado de cuenta",
}


def _monto(valor) -> str:
    return f"{valor:.2f}"


def resumen_nota(nota: NotaCredito) -> dict:
    """Una nota como la pinta su renglón."""
    return {
        "id": nota.pk,
        "organizacion": nota.organizacion_id,
        "folio": nota.folio,
        "venta": {"id": nota.venta_id, "titulo": nota.venta.titulo},
        "cliente": {"id": nota.venta.cliente_id, "nombre": nota.venta.cliente.nombre},
        "factura_origen": nota.factura_origen,
        "fecha": nota.fecha,
        "motivo": nota.motivo,
        "estado": nota.estado,
        "estado_fiscal": nota.estado_fiscal,
        "referencia_fiscal": nota.referencia_fiscal,
        "origen": nota.origen,
        "moneda": nota.moneda,
        "tipo_cambio": nota.tipo_cambio,
        "subtotal": _monto(nota.subtotal),
        "descuento": _monto(nota.descuento),
        "traslados": _monto(nota.traslados),
        "retenciones": _monto(nota.retenciones),
        "total": _monto(nota.total),
    }


def detalle_nota(nota: NotaCredito) -> dict:
    return {
        **resumen_nota(nota),
        "motivo_cancelacion": nota.motivo_cancelacion,
        "partidas": [
            {
                "partida": ln.partida_id, "descripcion": ln.partida.descripcion, "codigo": ln.partida.codigo,
                "clave_prod_serv": ln.partida.clave_prod_serv, "unidad": ln.partida.unidad,
                "cantidad": ln.cantidad, "regresa": ln.regresa, "almacen": ln.almacen_id, "importe": _monto(ln.importe),
                "descuento": _monto(ln.descuento), "traslados": _monto(ln.traslados),
                "retenciones": _monto(ln.retenciones), "total": _monto(ln.total), "impuestos": ln.impuestos,
            }
            for ln in nota.partidas.select_related("partida")
        ],
    }  # fmt: skip


class LineaNotaIn(Entrada):
    partida: int = Field(description="Id de la partida del pedido.")
    cantidad: Decimal = Field(description="Cuánto se acredita ahora; la suma de notas no pasa de lo vendido.")
    regresa: Decimal | None = Field(
        None, description="Lo que vuelve físicamente; sin él, solo lo acreditado que pase de lo que falta entregar."
    )


class CalcularNotaIn(Entrada):
    id: int
    partidas: list[LineaNotaIn] = Field(min_length=1, max_length=TOPE)


class EmitirNotaIn(CalcularNotaIn):
    motivo: str = Field(min_length=1, max_length=1000)
    clave: UUID = Field(description="La genera quien envía: el mismo envío no acredita dos veces.")
    fecha: date | None = Field(None, description="Sin ella, hoy. Ni futura ni anterior a la aceptación.")
    almacen: int | None = Field(None, description="Con inventario: a dónde entra; sin él, al de su última entrega.")
    factura_origen: str = Field("", max_length=80, description="La referencia de la factura de la venta, si la tiene.")


def _cantidades(lineas: list[LineaNotaIn]) -> dict:
    vistas = [ln.partida for ln in lineas]
    if len(vistas) != len(set(vistas)):
        raise ValidationError({"partidas": "Una partida va una sola vez en la nota."})
    return {ln.partida: ln.cantidad for ln in lineas}


def _regresan(lineas: list[LineaNotaIn]) -> dict | None:
    """Sin ningún `regresa`, None: que la nota decida. Con alguno, la línea que no lo trae también toma el defecto."""
    if all(ln.regresa is None for ln in lineas):
        return None
    return {ln.partida: ln.regresa for ln in lineas}


@accion("ventas.calcular_nota", permiso=VER, efecto=Efecto.LEE, entrada=CalcularNotaIn, modelo=Venta,
        servicio=notas.previa)  # fmt: skip
def calcular_nota(usuario, venta: Venta, datos: CalcularNotaIn):
    """Lo que acreditaría una nota, sin guardar nada: montos por partida con sus impuestos y lo que queda disponible."""
    calculada = notas.previa(venta, _cantidades(datos.partidas))
    t = calculada.totales
    return {
        "moneda": venta.moneda,
        "subtotal": _monto(t.subtotal),
        "descuento": _monto(t.descuento),
        "traslados": _monto(t.traslados),
        "retenciones": _monto(t.retenciones),
        "total": _monto(t.total),
        "partidas": [
            {"partida": pk, "cantidad": r.cantidad, "importe": _monto(r.importe), "descuento": _monto(r.descuento),
             "traslados": _monto(r.traslados), "retenciones": _monto(r.retenciones), "total": _monto(r.total)}
            for pk, r in calculada.renglones.items()
        ],
        "disponible": {str(pk): c for pk, c in notas.disponible_por_partida(venta).items()},
    }  # fmt: skip


@accion("ventas.emitir_nota", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=EmitirNotaIn, modelo=Venta,
        evento="ventas.nota_emitida", servicio=notas.emitir)  # fmt: skip
def emitir_nota(usuario, venta: Venta, datos: EmitirNotaIn):
    """Acredita líneas y cantidades de un pedido: baja su saldo y regresa al almacén lo devuelto. No mueve dinero: lo pagado
    de más se devuelve con pagos.registrar_devolucion. En mostrador se usa pos.devolver_parcial."""
    if datos.almacen is not None and inventario.almacen(datos.almacen) is None:
        raise ValidationError({"almacen": "Ese almacén no existe."})
    nota = notas.emitir(
        venta, usuario, _cantidades(datos.partidas), datos.motivo, clave=datos.clave, fecha=datos.fecha,
        regresan=_regresan(datos.partidas), almacen_id=datos.almacen, factura_origen=datos.factura_origen,
    )  # fmt: skip
    salida = detalle_nota(nota)
    return Repetida(salida, motivo=f"La nota {nota} ya estaba hecha con esa clave.") if nota.repetida else salida


class CancelarNotaIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=1000)


@accion("ventas.cancelar_nota", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=CancelarNotaIn, modelo=NotaCredito,
        evento="ventas.nota_cancelada", servicio=notas.cancelar)  # fmt: skip
def cancelar_nota(usuario, nota: NotaCredito, datos: CancelarNotaIn):
    """Deshace una nota capturada por error: lo que regresó vuelve a salir y el saldo sube. No aplica a una nota timbrada
    ni a una de otro módulo (mostrador). Lo ya devuelto se revierte aparte, en pagos."""
    return resumen_nota(notas.cancelar(nota, usuario, datos.motivo))


class TimbradaIn(Entrada):
    id: int
    referencia: str = Field(min_length=1, max_length=80, description="La que dio quien timbró el egreso.")


@accion("ventas.marcar_nota_timbrada", permiso=ADMINISTRAR, efecto=Efecto.FISCAL, entrada=TimbradaIn, modelo=NotaCredito,
        evento="ventas.nota_timbrada", servicio=notas.marcar_timbrada)  # fmt: skip
def marcar_nota_timbrada(usuario, nota: NotaCredito, datos: TimbradaIn):
    """Anota la referencia del egreso. No genera ningún CFDI: lo llama quien timbre con su PAC."""
    return resumen_nota(notas.marcar_timbrada(nota, usuario, datos.referencia))


class NotasIn(PeriodoIn, PaginaIn):
    venta: int | None = None
    estado: Literal["vigente", "cancelada"] | None = None
    estado_fiscal: Literal["por_timbrar", "timbrada"] | None = None


@accion("ventas.notas", permiso=VER, efecto=Efecto.LEE, entrada=NotasIn)
def lista_notas(usuario, datos: NotasIn):
    """Las notas de crédito por venta, estado, estado fiscal y mes o rango."""
    periodo, aviso = periodo_y_aviso(datos.parametros(), timezone.localdate(), defecto=None)
    qs = notas.notas_de(
        usuario, venta=datos.venta, estado=datos.estado or "", estado_fiscal=datos.estado_fiscal or "", periodo=periodo
    )
    filas, pagina = paginar(qs, datos)
    return {"notas": [resumen_nota(n) for n in filas], "aviso_periodo": aviso, **pagina}


class NotaIdIn(Entrada):
    id: int


@accion("ventas.nota", permiso=VER, efecto=Efecto.LEE, entrada=NotaIdIn, modelo=NotaCredito)
def nota(usuario, nota: NotaCredito, datos: NotaIdIn):
    """Una nota con sus partidas, cada una con sus impuestos: lo que pide un egreso."""
    return detalle_nota(nota)
