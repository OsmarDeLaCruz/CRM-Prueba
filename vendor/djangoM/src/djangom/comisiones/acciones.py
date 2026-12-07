"""Acciones de comisiones: todo lo que hace el módulo, para que un agente lo maneje entero.

Escritura: calcular, cerrar_periodo, reabrir_periodo, ajustar, revertir_ajuste, marcar_pagadas, revertir_pago, desmarcar_pagadas,
regla_crear, regla_editar, regla_eliminar. Lectura: listado, detalle, reporte, exportar, periodos, reglas, regla_detalle,
fuentes y personas.

`marcar_pagadas` y `revertir_pago` escriben en djangom.pagos: además de su permiso piden «pagos.administrar», como pagar una
factura en compras. No declaran `monto` porque la entrada son ids, así que un tope de monto en el alcance de agentes la rechaza en vez de dejarla pasar sin revisar.
"""

import base64
from datetime import date
from decimal import Decimal
from typing import Literal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils import timezone
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, SinPermiso, accion, paginar
from djangom.auditoria import historial
from djangom.exportar import DependenciaFaltante, generar_excel
from djangom.periodo.entrada import periodo_a_json

from . import consultas, fuentes, servicios
from .apps import MODULO
from .models import Comision, PeriodoComision, ReglaComision

VER = f"{MODULO}.ver"
ADMINISTRAR = f"{MODULO}.administrar"
MES = r"^\d{4}-(0[1-9]|1[0-2])$"
HISTORIAL_MAX = 100
# Sacar dinero lo decide quien responde por la caja (como compras.pagar_factura).
PAGAR = "pagos.administrar"
SIN_ACCION: dict[str, str] = {
    "al_revertir_pagos": "receptor de la señal de pagos: lo dispara pagos.revertir o comisiones.revertir_pago",
}


def _exigir_caja(usuario) -> None:
    if not permisos.puede(usuario, PAGAR):
        raise SinPermiso(f"Mover dinero pide el permiso {PAGAR}.")


def mes_de(texto: str) -> date:
    return date(int(texto[:4]), int(texto[5:7]), 1)


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": consultas.nombre_de(usuario)}


def _usuario(pk: int, campo: str = "comisionista"):
    elegido = get_user_model()._default_manager.filter(pk=pk, is_active=True).first()
    if elegido is None:
        raise ValidationError({campo: "Esa persona no existe o está inactiva."})
    return elegido


def _visibles(usuario, ids: list[int]) -> list[int]:
    """Los ids si todos se ven; uno ajeno da 404 a toda la llamada, sin decir cuál."""
    if permisos.visibles(usuario, Comision).filter(pk__in=ids).count() != len(set(ids)):
        raise Http404
    return ids


def resumen(c: Comision) -> dict:
    """Una comisión como la pinta la fila de la lista."""
    return {
        "id": c.pk, "tipo": c.tipo, "mes": f"{c.periodo:%Y-%m}", "fecha": c.fecha, "comisionista": _persona(c.comisionista),
        "fuente": c.fuente, "clave": c.clave, "categoria": c.categoria, "referencia": c.referencia, "base": c.base,
        "porcentaje": c.porcentaje, "regla": c.regla_id, "monto": c.monto, "motivo": c.motivo,
        "revierte": c.revierte_id, "revertida": c.revertida, "pagada_el": c.pagada_el,
        "referencia_pago": c.referencia_pago, "pago": c.pago_id,
    }  # fmt: skip


def _periodo_json(p: PeriodoComision) -> dict:
    return {
        "id": p.pk, "mes": f"{p.mes:%Y-%m}", "organizacion": p.organizacion_id, "estado": p.estado,
        "cerrado_el": p.cerrado_el, "cerrado_por": _persona(p.cerrado_por), "comisiones": p.comisiones, "total": p.total,
    }  # fmt: skip


def _regla_json(r: ReglaComision) -> dict:
    return {
        "id": r.pk, "nombre": r.nombre, "comisionista": _persona(r.comisionista), "fuente": r.fuente,
        "categoria": r.categoria, "modo": r.modo, "porcentaje": r.porcentaje, "monto": r.monto,
        "vigente_desde": r.vigente_desde, "vigente_hasta": r.vigente_hasta, "nota": r.nota,
        "organizacion": r.organizacion_id,
    }  # fmt: skip


def _bitacora(objeto) -> list[dict]:
    return [
        {"fecha": r.fecha, "evento": r.evento, "usuario": _persona(r.usuario), "nota": r.nota, "cambios": r.cambios}
        for r in historial(objeto).select_related("usuario")[:HISTORIAL_MAX]
    ]


class MesIn(Entrada):
    mes: str = Field(pattern=MES, description="AAAA-MM.")


class CalcularIn(MesIn):
    fuente: str = Field("", description="Una de comisiones.fuentes; sin ella, todas.")


@accion("comisiones.calcular", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=CalcularIn,
        evento="comisiones.calculadas", servicio=servicios.calcular)  # fmt: skip
def calcular(usuario, datos: CalcularIn):
    """Calcula un mes abierto de la organización activa. Correrlo otra vez sin cambios no escribe nada. `pendientes` trae
    claves de base sin regla vigente. `sin_organizacion`, solo si las hay: por fuente, cuántas bases (cobros en la fuente
    de referencia) y qué monto sin impuestos no comisionaron por no tener organización, hasta correr
    organizacion.asignar_huerfanos y recalcular."""
    return servicios.calcular(mes_de(datos.mes), usuario, fuente=datos.fuente)


@accion("comisiones.cerrar_periodo", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=MesIn,
        evento="comisiones.periodo_cerrado", servicio=servicios.cerrar_periodo)  # fmt: skip
def cerrar_periodo(usuario, datos: MesIn):
    """Cierra un mes ya terminado de la organización activa. No recalcula: corre comisiones.calcular antes."""
    return _periodo_json(servicios.cerrar_periodo(mes_de(datos.mes), usuario))


class ReabrirIn(MesIn):
    motivo: str = Field(min_length=1, max_length=500)


@accion("comisiones.reabrir_periodo", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=ReabrirIn,
        evento="comisiones.periodo_reabierto", servicio=servicios.reabrir_periodo)  # fmt: skip
def reabrir_periodo(usuario, datos: ReabrirIn):
    """Reabre un mes con motivo. Sus filas no cambian; lo que corrija un recálculo entra como filas nuevas."""
    return _periodo_json(servicios.reabrir_periodo(mes_de(datos.mes), datos.motivo, usuario))


class AjustarIn(MesIn):
    comisionista: int = Field(description="Id de comisiones.personas.")
    monto: Decimal = Field(description="Con signo: positivo suma y negativo resta.")
    motivo: str = Field(min_length=1, max_length=500)
    referencia: str = Field("", max_length=200)


@accion("comisiones.ajustar", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=AjustarIn,
        evento="comisiones.ajustada", servicio=servicios.ajustar, monto=lambda d: d.monto)  # fmt: skip
def ajustar(usuario, datos: AjustarIn):
    """Suma o resta a mano en un mes abierto, con motivo y bitácora."""
    fila = servicios.ajustar(
        _usuario(datos.comisionista), mes_de(datos.mes), datos.monto, datos.motivo, usuario, referencia=datos.referencia
    )
    return resumen(fila)


class MotivoIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=500)


@accion("comisiones.revertir_ajuste", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=MotivoIn, modelo=Comision,
        evento="comisiones.ajuste_revertido", servicio=servicios.revertir_ajuste)  # fmt: skip
def revertir_ajuste(usuario, ajuste: Comision, datos: MotivoIn):
    """Revierte un ajuste con otra fila: en su mes si sigue abierto; si no, en el mes en curso."""
    return resumen(servicios.revertir_ajuste(ajuste, datos.motivo, usuario))


class MarcarIn(Entrada):
    ids: list[int] = Field(min_length=1, max_length=500)
    referencia: str = Field(min_length=1, max_length=100, description="Referencia bancaria del pago.")
    fecha: date | None = Field(None, description="Sin ella, hoy.")
    forma_pago: str = Field("", max_length=2, description="Forma de pago del SAT.")


@accion("comisiones.marcar_pagadas", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=MarcarIn, version=2,
        evento="comisiones.pagadas", servicio=servicios.marcar_pagadas)  # fmt: skip
def marcar_pagadas(usuario, datos: MarcarIn):
    """Paga filas de meses cerrados: una fila de djangom.pagos por el neto de cada persona, ligada y visible en la caja.
    Repetir con la misma referencia no paga otra vez; con otra, se rechaza."""
    _exigir_caja(usuario)
    return servicios.marcar_pagadas(
        _visibles(usuario, datos.ids), datos.referencia, usuario, fecha=datos.fecha, forma_pago=datos.forma_pago
    )


@accion("comisiones.revertir_pago", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=MotivoIn, modelo=Comision,
        evento="comisiones.pago_revertido", servicio=servicios.revertir_pago)  # fmt: skip
def revertir_pago(usuario, comision: Comision, datos: MotivoIn):
    """Revierte el pago de esta comisión, con motivo: todas las filas de ese pago vuelven a sin pagar. Lo mismo pasa con
    pagos.revertir."""
    _exigir_caja(usuario)
    return servicios.revertir_pago(comision, datos.motivo, usuario)


class DesmarcarIn(Entrada):
    ids: list[int] = Field(min_length=1, max_length=500)
    motivo: str = Field(min_length=1, max_length=500)


@accion("comisiones.desmarcar_pagadas", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=DesmarcarIn,
        evento="comisiones.pago_desmarcado", servicio=servicios.desmarcar_pagadas)  # fmt: skip
def desmarcar_pagadas(usuario, datos: DesmarcarIn):
    """Deshace una marca sin dinero detrás, con motivo. Lo que salió en un pago se corrige con comisiones.revertir_pago."""
    return servicios.desmarcar_pagadas(_visibles(usuario, datos.ids), datos.motivo, usuario)


class ReglaIn(Entrada):
    nombre: str = Field(min_length=1, max_length=120)
    comisionista: int | None = Field(None, description="Id de comisiones.personas; sin él, regla general.")
    fuente: str = Field("", max_length=60, description="Una de comisiones.fuentes; vacío, todas.")
    categoria: str = Field("", max_length=60)
    modo: Literal["porcentaje", "monto"] = "porcentaje"
    porcentaje: Decimal | None = Field(None, description="Por ciento: 12.5 es 12.5 %.")
    monto: Decimal | None = Field(None, description="Fijo por cada base positiva.")
    vigente_desde: date
    vigente_hasta: date | None = None
    nota: str = Field("", max_length=200)


class ReglaEditarIn(ReglaIn):
    id: int
    nombre: str | None = Field(None, min_length=1, max_length=120)
    vigente_desde: date | None = None


def _datos_regla(datos, campos: set[str]) -> dict:
    valores = {c: getattr(datos, c) for c in campos if c != "id"}
    if "comisionista" in valores:
        pk = valores["comisionista"]
        valores["comisionista"] = None if pk is None else _usuario(pk)
    return valores


@accion("comisiones.regla_crear", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=ReglaIn,
        evento="comisiones.regla_creada", servicio=servicios.crear_regla)  # fmt: skip
def regla_crear(usuario, datos: ReglaIn):
    """Da de alta una regla en la organización activa. Dos del mismo alcance no pueden regir el mismo día."""
    return _regla_json(servicios.crear_regla(_datos_regla(datos, set(ReglaIn.model_fields)), usuario))


@accion("comisiones.regla_editar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=ReglaEditarIn,
        modelo=ReglaComision, evento="comisiones.regla_editada", servicio=servicios.editar_regla)  # fmt: skip
def regla_editar(usuario, regla: ReglaComision, datos: ReglaEditarIn):
    """Cambia lo que venga. Lo de un mes cerrado no cambia; lo de uno abierto, al siguiente comisiones.calcular."""
    return _regla_json(servicios.editar_regla(regla, _datos_regla(datos, datos.model_fields_set), usuario))


class IdIn(Entrada):
    id: int


@accion("comisiones.regla_eliminar", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=IdIn, modelo=ReglaComision,
        evento="comisiones.regla_eliminada", servicio=servicios.eliminar_regla)  # fmt: skip
def regla_eliminar(usuario, regla: ReglaComision, datos: IdIn):
    """Borra una regla que no ha servido para calcular; una usada se cierra con su vigente_hasta."""
    salida = {"id": regla.pk, "nombre": regla.nombre}
    servicios.eliminar_regla(regla, usuario)
    return salida


class FiltrosIn(PeriodoIn):
    q: str = ""
    comisionista: int | None = None
    tipo: Literal["calculada", "ajuste", "reversa"] | None = None
    fuente: str = ""
    pagada: Literal["si", "no"] | None = None

    def params(self) -> dict:
        return {
            **self.parametros(), "q": self.q, "comisionista": self.comisionista, "tipo": self.tipo, "fuente": self.fuente,
            "pagada": self.pagada,
        }  # fmt: skip


class ListadoIn(FiltrosIn, PaginaIn):
    pass


@accion("comisiones.listado", permiso=VER, efecto=Efecto.LEE, entrada=ListadoIn)
def listado(usuario, datos: ListadoIn):
    """Las comisiones que el usuario ve (las suyas si no administra) con los filtros de la pantalla y sus totales. Sin
    periodo, este mes."""
    qs, filtros, periodo = consultas.filtrar(usuario, datos.params())
    filas, pagina = paginar(qs, datos)
    return {
        "comisiones": [resumen(c) for c in filas], "totales": consultas.totales(qs), "periodo": periodo_a_json(periodo),
        "aviso": filtros["aviso"], **pagina,
    }  # fmt: skip


@accion("comisiones.detalle", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Comision)
def detalle(usuario, comision: Comision, datos: IdIn):
    """Una comisión con su reversa, si tiene, y su bitácora."""
    reverso = comision.reverso.pk if comision.revertida else None
    return {
        **resumen(comision), "reverso": reverso, "pagada_por": _persona(comision.pagada_por),
        "bitacora": _bitacora(comision),
    }  # fmt: skip


class ReporteIn(FiltrosIn):
    agrupar: Literal["comisionista", "mes"] = "comisionista"


@accion("comisiones.reporte", permiso=VER, efecto=Efecto.LEE, entrada=ReporteIn)
def reporte(usuario, datos: ReporteIn):
    """Totales y suma por comisionista o por mes, con los filtros del listado."""
    qs, filtros, periodo = consultas.filtrar(usuario, datos.params())
    return {
        "totales": consultas.totales(qs), "grupos": consultas.agrupados(qs, datos.agrupar),
        "periodo": periodo_a_json(periodo), "aviso": filtros["aviso"],
    }  # fmt: skip


@accion("comisiones.exportar", permiso=VER, efecto=Efecto.LEE, entrada=FiltrosIn, errores=(DependenciaFaltante,))
def exportar(usuario, datos: FiltrosIn):
    """El Excel del listado, en base64."""
    qs, _, periodo = consultas.filtrar(usuario, datos.params())
    contenido = generar_excel(consultas.tabla(qs, periodo))
    return {
        "nombre": f"comisiones-{timezone.localdate().isoformat()}.xlsx",
        "contenido": base64.b64encode(contenido).decode(),
    }


@accion("comisiones.periodos", permiso=VER, efecto=Efecto.LEE, entrada=PaginaIn)
def periodos(usuario, datos: PaginaIn):
    """Los meses con cálculo o cierre, del más nuevo al más viejo. Un mes sin fila está abierto."""
    qs = permisos.visibles(usuario, PeriodoComision).select_related("cerrado_por")
    filas, pagina = paginar(qs, datos)
    return {"periodos": [_periodo_json(p) for p in filas], **pagina}


@accion("comisiones.reglas", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=PaginaIn)
def reglas(usuario, datos: PaginaIn):
    """Las reglas que el usuario ve."""
    filas, pagina = paginar(permisos.visibles(usuario, ReglaComision).select_related("comisionista"), datos)
    return {"reglas": [_regla_json(r) for r in filas], **pagina}


@accion("comisiones.regla_detalle", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=IdIn, modelo=ReglaComision)
def regla_detalle(usuario, regla: ReglaComision, datos: IdIn):
    """Una regla con su bitácora."""
    return {**_regla_json(regla), "bitacora": _bitacora(regla)}


@accion("comisiones.fuentes", permiso=ADMINISTRAR, efecto=Efecto.LEE)
def lista_fuentes(usuario, datos):
    """Las fuentes registradas: lo que una regla y comisiones.calcular pueden nombrar."""
    return {"fuentes": [{"nombre": f.nombre, "etiqueta": f.etiqueta} for f in fuentes.todas()]}


@accion("comisiones.personas", permiso=ADMINISTRAR, efecto=Efecto.LEE)
def personas(usuario, datos):
    """A quiénes se les puede poner una regla o un ajuste."""
    return {"personas": [_persona(u) for u in consultas.personas()]}
