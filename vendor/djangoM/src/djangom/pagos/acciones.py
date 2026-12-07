"""Acciones de pagos: lo que una persona hace en Cobranza (cobrar, pagar a un proveedor, aplicar un anticipo, devolver,
revertir) y lo que ve (bandeja, antigüedad, estado de cuenta, recibos), para que un agente lo haga igual
(docs/plataforma.md, «Contratos → acciones»).

Escritura, todas de efecto `dinero` (revertir también mueve dinero): registrar_cobro, registrar_pago_a_proveedor,
registrar_pago_a_persona, aplicar_anticipo, registrar_devolucion, revertir y revertir_recibo. Las vistas de vistas_cobro.py las llaman por
`acciones.ejecutar`. Montos en Decimal (texto o entero en JSON, nunca float: 0.1 + 0.2 no es 0.3); el servicio revisa
que sean positivos, con dos decimales y bajo el tope, con el mismo mensaje que da la pantalla.

Alcance: el contacto sale de permisos.obtener (ajeno: «no encontrado») y cada documento de permisos.visibles de su
modelo, como en la pantalla. Un `Pago` se ve si es de una organización del usuario y se ve su contacto; el pago a una persona,
si además se responde por la caja, o si la persona es uno mismo (vistas.exigir_beneficiario).

Lectura: bandeja (con los filtros de la pantalla y periodo como mes, año o rango), antigüedad, estado de cuenta,
cuenta (la pestaña del contacto), del_documento (la sección «Cobros» de la venta), recibo, proveedores, caja,
clientes_con_saldo y repartir (la vista previa del cobro). Las exportaciones (Excel de la bandeja y de la antigüedad,
PDF y Excel del estado de cuenta, PDF del recibo) tienen los mismos datos que su lectura: el agente pide los datos, no
el archivo.

Los documentos viajan como «app.modelo:pk» (fuentes.ref_de), el `ref` que devuelven las lecturas.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils import timezone
from pydantic import BeforeValidator, Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, Repetida, accion, paginar
from djangom.contactos.models import Contacto
from djangom.organizacion.activa import de_organizacion, opciones_de, para_alta, varias_activas
from djangom.periodo import periodo_de, periodo_y_aviso

from . import saldos, servicios
from .apps import MODULO
from .fuentes import fuente_de_ref, fuente_del_pago, ref_de
from .models import CERO, Direccion, Pago, Tipo
from .recibos import total_de
from .saldos import TRAMOS
from .vistas import bandeja_de, exigir_beneficiario, nombre_de, resumen, visibles_de
from .vistas_cobro import CORTE_PARCIAL, clientes_con_saldo, corte_parcial, movimientos_de_caja, pagos_a_proveedores

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
# Tope de cualquier lista que devuelve una lectura: un agente acota con filtros o periodo para ver lo demás.
TOPE = 200
REF = r"^[a-z0-9_]+\.[a-z0-9_]+:\S+$"

SIN_ACCION = {
    "a_decimal": "lectura de un monto capturado como texto: las acciones reciben Decimal y el servicio lo revisa igual",
    "aplicacion_hecha": "reconoce el reenvío del formulario: pagos.aplicar_anticipo con el mismo `grupo` devuelve la "
    "aplicación ya hecha",
    "fuente_de": "registro interno de documentos cobrables: las lecturas devuelven el `ref` de cada documento",
    "anticipos_con_disponible": "`anticipos` de pagos.cuenta",
    "disponible_de": "`disponible` de cada anticipo en pagos.cuenta y pagos.recibo",
    "saldo_de": "`estado.saldo` de pagos.del_documento",
}


def _sin_float(valor):
    if isinstance(valor, float):
        raise ValueError("Un monto va como texto («1500.50») o entero, no como número flotante.")
    return valor


Cifra = Annotated[Decimal, BeforeValidator(_sin_float)]
Moneda = Literal["MXN", "USD", "EUR"]  # las de la pantalla (vistas.MONEDAS)
Lado = Literal["cobro", "pago"]


def _dinero(valor) -> str:
    return f"{valor:.2f}"


def _fecha(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def _contacto(contacto) -> dict | None:
    return None if contacto is None else {"id": contacto.pk, "nombre": contacto.nombre}


def _persona(persona) -> dict | None:
    return None if persona is None else {"id": persona.pk, "nombre": nombre_de(persona)}


def _documento(usuario, ref: str):
    """El documento de `ref` si el usuario lo ve; si no existe, es ajeno o no es de pagos, Http404 («no encontrado»)."""
    encontrado = fuente_de_ref(ref)
    if encontrado is None:
        raise Http404("Documento no encontrado")
    fuente, pk = encontrado
    try:
        return permisos.obtener(usuario, fuente.modelo, pk=pk)
    except (ValueError, ValidationError):
        raise Http404("Documento no encontrado") from None


def resumen_pago(pago: Pago) -> dict:
    """Una fila de Pago como la pinta el recibo o la lista de pagos."""
    documento = None
    if pago.tiene_documento:
        fuente = fuente_del_pago(pago)
        ref = f"{fuente.modelo._meta.label_lower}:{fuente.clave_de(pago)}" if fuente is not None else None
        documento = {"ref": ref, "texto": pago.documento_texto}
    return {
        "id": pago.pk,
        "organizacion": pago.organizacion_id,
        "folio": pago.folio,
        "grupo": str(pago.grupo),
        "fecha": pago.fecha.isoformat(),
        "direccion": pago.direccion,
        "tipo": pago.tipo,
        "tipo_texto": pago.get_tipo_display(),
        "contacto": _contacto(pago.contacto),
        "persona": _persona(pago.persona),
        "documento": documento,
        "monto": _dinero(pago.monto),
        "moneda": pago.moneda,
        "forma_pago": pago.forma_pago,
        "referencia": pago.referencia,
        "en_caja": pago.en_caja,
        "anticipo": pago.anticipo_id,
        "revierte": pago.revierte_id,
        "notas": pago.notas,
    }


def resumen_pendiente(p: saldos.Pendiente) -> dict:
    """Un documento con su saldo, como la fila de la bandeja."""
    return {
        "ref": ref_de(p.documento),
        "id": p.documento.pk,
        "organizacion": getattr(p.documento, "organizacion_id", None),
        "documento": p.titulo,
        "contacto": _contacto(p.contacto),
        "moneda": p.moneda,
        "total": _dinero(p.total),
        "pagado": _dinero(p.pagado),
        "saldo": _dinero(p.saldo),
        "fecha": _fecha(p.fecha),
        "vence": _fecha(p.vence),
        "dias_vencido": p.dias_vencido,
        "tramo": p.tramo,
        "tramo_texto": p.tramo_texto,
        "url": p.url,
    }


def _hecho(filas: list[Pago]) -> dict:
    """Lo que devuelve una escritura: el recibo que quedó (un folio, un grupo) con sus filas."""
    return {"folio": filas[0].folio, "grupo": filas[0].grupo, "filas": [resumen_pago(f) for f in filas]}


def _o_repetida(filas: list[Pago]):
    """El recibo; si el servicio dijo que ya estaba hecho (mismo grupo), una Repetida: sin evento que se cuente doble."""
    hecho = _hecho(filas)
    if isinstance(filas, servicios.Reenvio):
        return Repetida(hecho, motivo=f"El recibo {hecho['folio']} ya estaba registrado con ese grupo.")
    return hecho


def _periodo_json(periodo) -> dict | None:
    if periodo is None:
        return None
    return {"desde": periodo.desde.isoformat(), "hasta": periodo.hasta.isoformat(), "etiqueta": periodo.etiqueta}


def _lado_de(contacto, direccion: str | None) -> str:
    """Sin `direccion`, el lado de la pantalla: pago para quien solo es proveedor, cobro para los demás."""
    if direccion is not None:
        return direccion
    return Direccion.PAGO if contacto.es_proveedor and not contacto.es_cliente else Direccion.COBRO


class DocumentoIn(Entrada):
    documento: str = Field(pattern=REF, description="«app.modelo:pk», el `ref` de pagos.bandeja.")
    monto: Cifra | None = Field(None, description="Lo que se le aplica; sin él, lo que alcance de su saldo.")


class RegistroIn(Entrada):
    monto: Cifra
    documentos: list[DocumentoIn] | None = Field(
        None,
        max_length=TOPE,
        description="Sin la lista, a los documentos con saldo del contacto, del que vence primero al último; con [], "
        "a ninguno (todo anticipo).",
    )
    anticipo: bool = Field(False, description="Lo que sobre queda como anticipo; sin él, que sobre es un error.")
    forma_pago: str = Field(min_length=2, max_length=2, description="Clave c_FormaPago del SAT: «03» transferencia.")
    fecha: date | None = Field(None, description="Sin ella, hoy. No futura.")
    referencia: str = Field("", max_length=100)
    notas: str = ""
    moneda: Moneda = "MXN"
    tipo_cambio: Cifra | None = None
    grupo: UUID | None = Field(
        None, description="Llave del recibo: repetirla devuelve el mismo recibo sin cobrar otra vez."
    )


def _documentos(usuario, lista: list[DocumentoIn] | None, direccion: str, contacto, moneda: str) -> list:
    """El reparto pedido como [(documento, monto o None)]; sin lista, los documentos con saldo que el usuario ve (lo
    mismo que pone la pantalla con las cajas vacías)."""
    if lista is None:
        pendientes = saldos.pendientes(direccion, contacto=contacto, moneda=moneda, filtrar=visibles_de(usuario))
        return [(p.documento, None) for p in pendientes if p.saldo > 0]
    return [(_documento(usuario, d.documento), d.monto) for d in lista]


class CobroIn(RegistroIn):
    cliente: int


@accion("pagos.registrar_cobro", permiso=EDITAR, efecto=Efecto.DINERO, entrada=CobroIn, modelo=Contacto, pk="cliente",
        evento="pagos.cobro_registrado", servicio=servicios.registrar_cobro)  # fmt: skip
def registrar_cobro(usuario, cliente, datos: CobroIn):
    """Registra lo que pagó un cliente, repartido en sus documentos; ninguno recibe más que su saldo. Un recibo (un
    folio). Devuelve {"folio", "grupo", "filas"}."""
    return _o_repetida(servicios.registrar_cobro(
        cliente, datos.monto, documentos=_documentos(usuario, datos.documentos, Direccion.COBRO, cliente, datos.moneda),
        anticipo=datos.anticipo, forma_pago=datos.forma_pago, fecha=datos.fecha, referencia=datos.referencia,
        notas=datos.notas, usuario=usuario, moneda=datos.moneda, tipo_cambio=datos.tipo_cambio, grupo=datos.grupo,
    ))  # fmt: skip


class PagoProveedorIn(RegistroIn):
    proveedor: int


@accion("pagos.registrar_pago_a_proveedor", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=PagoProveedorIn,
        modelo=Contacto, pk="proveedor", evento="pagos.pago_registrado",
        servicio=servicios.registrar_pago_a_proveedor)  # fmt: skip
def registrar_pago_a_proveedor(usuario, proveedor, datos: PagoProveedorIn):
    """Lo que se le paga a un proveedor activo, repartido en sus documentos por pagar o como anticipo."""
    if not proveedor.activo:  # el formulario solo ofrece proveedores activos
        raise ValidationError({"proveedor": f"{proveedor.nombre} está inactivo."})
    return _o_repetida(servicios.registrar_pago_a_proveedor(
        proveedor, datos.monto,
        documentos=_documentos(usuario, datos.documentos, Direccion.PAGO, proveedor, datos.moneda),
        anticipo=datos.anticipo, forma_pago=datos.forma_pago, fecha=datos.fecha, referencia=datos.referencia,
        notas=datos.notas, usuario=usuario, moneda=datos.moneda, tipo_cambio=datos.tipo_cambio, grupo=datos.grupo,
    ))  # fmt: skip


class PagoPersonaIn(Entrada):
    persona: int = Field(description="Id del usuario activo que recibe el dinero.")
    monto: Cifra
    forma_pago: str = Field(min_length=2, max_length=2, description="Clave c_FormaPago del SAT: «03» transferencia.")
    fecha: date | None = Field(None, description="Sin ella, hoy. No futura.")
    referencia: str = Field("", max_length=100)
    notas: str = ""
    moneda: Moneda = "MXN"
    tipo_cambio: Cifra | None = None
    grupo: UUID | None = Field(None, description="Llave del recibo: repetirla devuelve el mismo sin pagar otra vez.")


@accion("pagos.registrar_pago_a_persona", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=PagoPersonaIn,
        evento="pagos.pago_a_persona_registrado", servicio=servicios.registrar_pago_a_persona)  # fmt: skip
def registrar_pago_a_persona(usuario, datos: PagoPersonaIn):
    """Dinero a una persona que no sale de un gasto ni de una comisión (esos van por gastos.reembolsar y
    comisiones.marcar_pagadas, que además los ligan). Va a la organización activa y la persona tiene que ser de ella."""
    persona = get_user_model()._default_manager.filter(pk=datos.persona, is_active=True).first()
    if persona is None:
        raise ValidationError({"persona": "Esa persona no existe o está inactiva."})
    organizacion = para_alta(usuario)
    if organizacion is not None and varias_activas() and organizacion.pk not in {o.pk for o in opciones_de(persona)}:
        raise ValidationError({"persona": f"{nombre_de(persona)} no es de {organizacion}."})
    return _o_repetida(servicios.registrar_pago_a_persona(
        persona, datos.monto, forma_pago=datos.forma_pago, fecha=datos.fecha, referencia=datos.referencia,
        notas=datos.notas, usuario=usuario, moneda=datos.moneda, tipo_cambio=datos.tipo_cambio, grupo=datos.grupo,
    ))  # fmt: skip


class AplicarIn(Entrada):
    id: int = Field(description="Id de la fila «anticipo» (pagos.cuenta, `anticipos`).")
    documento: str = Field(pattern=REF, description="El documento con saldo al que va, «app.modelo:pk».")
    monto: Cifra
    grupo: UUID | None = Field(None, description="Llave de la aplicación: repetirla no aplica dos veces.")


@accion("pagos.aplicar_anticipo", permiso=EDITAR, efecto=Efecto.DINERO, entrada=AplicarIn, modelo=Pago,
        evento="pagos.anticipo_aplicado", servicio=servicios.aplicar_anticipo)  # fmt: skip
def aplicar_anticipo(usuario, anticipo: Pago, datos: AplicarIn):
    """Pasa parte de un anticipo a un documento del mismo contacto: no más de lo que queda del anticipo ni más que el
    saldo del documento."""
    if anticipo.tipo != Tipo.ANTICIPO:  # como la pantalla: lo que no es anticipo no existe para aplicar
        raise Http404("Anticipo no encontrado")
    documento = _documento(usuario, datos.documento)
    return _o_repetida(servicios.aplicar_anticipo(anticipo, documento, datos.monto, usuario, grupo=datos.grupo))


class DevolucionIn(Entrada):
    contacto: int
    monto: Cifra
    documento: str | None = Field(
        None, pattern=REF, description="Documento pagado de más; sin él, sale del saldo a favor (sus anticipos)."
    )
    direccion: Lado | None = Field(None, description="Sin ella, «pago» si solo es proveedor; si no, «cobro».")
    forma_pago: str = Field(min_length=2, max_length=2, description="Clave c_FormaPago del SAT.")
    fecha: date | None = None
    referencia: str = Field("", max_length=100)
    notas: str = ""
    moneda: Moneda = "MXN"
    tipo_cambio: Cifra | None = Field(None, description="Sin él, el del documento o el de cada anticipo.")
    grupo: UUID | None = None


@accion("pagos.registrar_devolucion", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=DevolucionIn,
        modelo=Contacto, pk="contacto", evento="pagos.devolucion_registrada",
        servicio=servicios.registrar_devolucion, version=2)  # fmt: skip
def registrar_devolucion(usuario, contacto, datos: DevolucionIn):
    """Dinero que regresa al contacto: de un documento pagado de más o de su saldo a favor. No devuelve más de lo
    que hay."""
    documento = _documento(usuario, datos.documento) if datos.documento else None
    return _o_repetida(servicios.registrar_devolucion(
        contacto, datos.monto, direccion=_lado_de(contacto, datos.direccion), documento=documento,
        forma_pago=datos.forma_pago, fecha=datos.fecha, referencia=datos.referencia, notas=datos.notas,
        usuario=usuario, moneda=datos.moneda, tipo_cambio=datos.tipo_cambio, grupo=datos.grupo,
    ))  # fmt: skip


class RevertirIn(Entrada):
    id: int
    motivo: str = Field(max_length=500)


@accion("pagos.revertir", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=RevertirIn, modelo=Pago,
        evento="pagos.revertido", servicio=servicios.revertir)  # fmt: skip
def revertir(usuario, pago: Pago, datos: RevertirIn):
    """Anula una fila con otra de monto contrario (la aplicación de un anticipo, en pareja). Un reverso no se revierte
    y nada se revierte dos veces."""
    return _hecho(servicios.revertir(pago, datos.motivo, usuario))


class RevertirReciboIn(Entrada):
    grupo: UUID
    motivo: str = Field(max_length=500)


def _recibo_visible(usuario, grupo) -> list[Pago]:
    filas = servicios.recibo(grupo)
    if not filas:
        raise Http404("Ese recibo no existe.")
    exigir_beneficiario(usuario, filas[0])
    return filas


@accion("pagos.revertir_recibo", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=RevertirReciboIn,
        evento="pagos.recibo_revertido", servicio=servicios.revertir_recibo)  # fmt: skip
def revertir_recibo(usuario, datos: RevertirReciboIn):
    """Revierte todas las filas vivas de un recibo (un cheque devuelto) en un solo reverso: todo o nada."""
    _recibo_visible(usuario, datos.grupo)
    return _hecho(servicios.revertir_recibo(datos.grupo, datos.motivo, usuario))


class RepartirIn(Entrada):
    cliente: int
    monto: Cifra
    documentos: list[DocumentoIn] | None = Field(None, max_length=TOPE)
    anticipo: bool = False
    moneda: Moneda = "MXN"


@accion("pagos.repartir", permiso=EDITAR, efecto=Efecto.LEE, entrada=RepartirIn, modelo=Contacto, pk="cliente",
        servicio=servicios.repartir)  # fmt: skip
def repartir(usuario, cliente, datos: RepartirIn):
    """La vista previa del cobro: cómo quedaría repartido, sin guardar nada. El mismo cálculo que registrar_cobro."""
    reparto = servicios.repartir(
        cliente, datos.monto, anticipo=datos.anticipo, moneda=datos.moneda,
        documentos=_documentos(usuario, datos.documentos, Direccion.COBRO, cliente, datos.moneda),
    )  # fmt: skip
    return {
        "monto": _dinero(reparto.monto),
        "aplicado": _dinero(reparto.aplicado),
        "anticipo": _dinero(reparto.anticipo),
        "filas": [
            {"ref": ref_de(f.documento), "id": f.documento.pk, "documento": f.titulo, "saldo": _dinero(f.saldo),
             "monto": _dinero(f.monto), "queda": _dinero(f.queda)}
            for f in reparto.filas
        ],
    }  # fmt: skip


VENCIMIENTO = Literal["vencidos", "por_vencer", "1_30", "31_60", "61_90", "mas_90"]


class BandejaIn(PeriodoIn, PaginaIn):
    """Los filtros de la bandeja de cobranza; el periodo es sobre el día del pedido."""

    q: str = Field("", max_length=120, description="Folio, cliente o RFC.")
    cliente: int | None = None
    vendedor: Literal["yo"] | int | None = None
    vencimiento: VENCIMIENTO | None = None
    moneda: Moneda = "MXN"


@accion("pagos.bandeja", permiso=VER, efecto=Efecto.LEE, entrada=BandejaIn, servicio=servicios.pendientes, version=2)
def bandeja(usuario, datos: BandejaIn):
    """La bandeja de cobranza: documentos con saldo por cobrar, del que vence primero, con el resumen por antigüedad
    de todo lo filtrado (no solo de la página)."""
    periodo, aviso = periodo_y_aviso(datos.parametros(), timezone.localdate(), defecto=None)
    filtros = {"q": datos.q.strip(), "cliente": datos.cliente, "vendedor": datos.vendedor,
               "vencimiento": datos.vencimiento or "", "moneda": datos.moneda}  # fmt: skip
    lista = bandeja_de(usuario, filtros, periodo)
    suma = resumen(lista)
    filas, pagina = paginar(lista, datos)
    return {
        "filtros": filtros,
        "periodo": _periodo_json(periodo),
        "aviso": aviso,
        "saldo": _dinero(suma["total"]),
        "vencido": _dinero(suma["vencido"]),
        "tramos": {c: _dinero(t) for c, _, t in suma["tramos"]},
        "pendientes": [resumen_pendiente(p) for p in filas],
        **pagina,
    }


class AntiguedadIn(PaginaIn):
    corte: date | None = Field(None, description="Sin ella, hoy; una fecha futura se toma como hoy.")
    direccion: Lado = "cobro"
    moneda: Moneda = "MXN"
    limite: int = Field(TOPE, ge=1, le=TOPE, description="Contactos por página.")


@accion(
    "pagos.antiguedad", permiso=VER, efecto=Efecto.LEE, entrada=AntiguedadIn, servicio=servicios.antiguedad, version=2
)
def antiguedad(usuario, datos: AntiguedadIn):
    """Antigüedad de saldos a la fecha de corte: por vencer, 1-30, 31-60, 61-90 y más de 90 días, por contacto (del
    que más debe al que menos)."""
    hoy = timezone.localdate()
    corte = min(datos.corte or hoy, hoy)
    a = servicios.antiguedad(corte, datos.direccion, moneda=datos.moneda, filtrar=visibles_de(usuario))
    filas, pagina = paginar(a.filas, datos)
    total_contactos = pagina.pop("total")
    return {
        "corte": a.corte.isoformat(),
        "direccion": a.direccion,
        "moneda": a.moneda,
        "tramos": {c: _dinero(t) for c, _, t in a.tramos},
        "total": _dinero(a.total),
        "vencido": _dinero(a.vencido),
        "contactos": [
            {
                **_contacto(f.contacto),
                "total": _dinero(f.total),
                "tramos": {c: _dinero(f.por_tramo[c]) for c, _ in TRAMOS},
            }
            for f in filas
        ],
        "total_contactos": total_contactos,
        **pagina,
    }


class EstadoDeCuentaIn(PeriodoIn, PaginaIn):
    """Sin periodo, el mes en curso (como la pantalla)."""

    contacto: int
    direccion: Lado | None = Field(None, description="Sin ella, «pago» si solo es proveedor; si no, «cobro».")
    moneda: Moneda = "MXN"
    limite: int = Field(
        TOPE, ge=1, le=TOPE, description="Movimientos por página, con el saldo corrido del periodo completo."
    )


def _saldo_contacto(s: saldos.SaldoContacto) -> dict:
    return {"por_cobrar": _dinero(s.por_cobrar), "a_favor": _dinero(s.a_favor), "vencido": _dinero(s.vencido),
            "neto": _dinero(s.neto)}  # fmt: skip


@accion("pagos.estado_de_cuenta", permiso=VER, efecto=Efecto.LEE, entrada=EstadoDeCuentaIn, modelo=Contacto,
        pk="contacto", servicio=servicios.estado_de_cuenta, version=2)  # fmt: skip
def estado_de_cuenta(usuario, contacto, datos: EstadoDeCuentaIn):
    """Saldo inicial, movimientos del periodo con su saldo corrido y saldo final; `saldo_hoy` es la cuenta a hoy."""
    periodo = periodo_de(datos.parametros(), timezone.localdate(), defecto="este_mes")
    direccion = _lado_de(contacto, datos.direccion)
    e = servicios.estado_de_cuenta(contacto, periodo, direccion, datos.moneda, usuario=usuario)
    movimientos, pagina = paginar(e.movimientos, datos)
    return {
        "contacto": _contacto(contacto),
        "direccion": direccion,
        "moneda": e.moneda,
        "periodo": _periodo_json(periodo),
        "saldo_inicial": _dinero(e.saldo_inicial),
        "cargos": _dinero(e.cargos),
        "abonos": _dinero(e.abonos),
        "saldo_final": _dinero(e.saldo_final),
        "saldo_hoy": _saldo_contacto(saldos.saldo_de_contacto(contacto, direccion, e.moneda, usuario=usuario)),
        "movimientos": [
            {"fecha": m.fecha.isoformat(), "concepto": m.concepto, "documento": m.documento, "cargo": _dinero(m.cargo),
             "abono": _dinero(m.abono), "saldo": _dinero(m.saldo),
             "recibo": str(m.pago.grupo) if m.pago is not None else None}
            for m in movimientos
        ],
        **pagina,
    }  # fmt: skip


class ContactoIn(Entrada):
    contacto: int


@accion("pagos.cuenta", permiso=VER, efecto=Efecto.LEE, entrada=ContactoIn, modelo=Contacto, pk="contacto",
        servicio=servicios.saldo_de_contacto)  # fmt: skip
def cuenta(usuario, contacto, datos: ContactoIn):
    """La pestaña «Cuenta» del contacto: saldo por lado y moneda, anticipos con algo por aplicar, documentos pagados
    de más (lo que se puede devolver) y los últimos movimientos."""
    anticipos = [
        (a, d) for direccion in Direccion.values
        for a, d in servicios.anticipos_con_disponible(contacto, direccion, usuario=usuario)
    ]  # fmt: skip
    de_mas = [
        p for direccion in Direccion.values
        for p in saldos.pendientes(direccion, contacto=contacto, filtrar=visibles_de(usuario)) if p.saldo < 0
    ]  # fmt: skip
    ultimos = de_organizacion(permisos.visibles(usuario, Pago.objects.filter(contacto=contacto)))
    ultimos = ultimos.select_related("contacto")
    ultimos = ultimos.order_by("-fecha", "-pk")[:8]
    return {
        "contacto": _contacto(contacto),
        "cuentas": [
            {"direccion": c["direccion"], "titulo": c["titulo"], "moneda": c["moneda"], **_saldo_contacto(c["saldo"])}
            for c in saldos.cuentas_de(contacto, usuario=usuario)
        ],
        "anticipos": [{**resumen_pago(a), "disponible": _dinero(d)} for a, d in anticipos[:TOPE]],
        "pagado_de_mas": [resumen_pendiente(p) for p in de_mas[:TOPE]],
        "ultimos": [resumen_pago(p) for p in ultimos],
    }


class DocumentoRefIn(Entrada):
    documento: str = Field(pattern=REF, description="«app.modelo:pk».")


class DelDocumentoIn(DocumentoRefIn, PaginaIn):
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("pagos.del_documento", permiso=VER, efecto=Efecto.LEE, entrada=DelDocumentoIn, servicio=servicios.estado_de,
        version=2)  # fmt: skip
def del_documento(usuario, datos: DelDocumentoIn):
    """Lo cobrado de un documento, como la sección «Cobros» de la venta: total, pagado, saldo y sus pagos."""
    documento = _documento(usuario, datos.documento)
    fuente, _ = fuente_de_ref(datos.documento)
    estado = servicios.estado_de(documento)
    qs = Pago.objects.filter(fuente.filtro([documento.pk]), direccion=fuente.direccion).select_related("contacto")
    filas, pagina = paginar(qs.order_by("fecha", "pk"), datos)
    return {"estado": resumen_pendiente(estado), "pagos": [resumen_pago(p) for p in filas], **pagina}


class ReciboIn(Entrada):
    grupo: UUID


@accion("pagos.recibo", permiso=VER, efecto=Efecto.LEE, entrada=ReciboIn, servicio=servicios.recibo)
def recibo(usuario, datos: ReciboIn):
    """Un recibo (un folio): sus filas con lo revertido y lo que queda de cada anticipo, y los reversos que lo
    anulan."""
    filas = _recibo_visible(usuario, datos.grupo)
    reversos = list(Pago.objects.filter(revierte__in=filas).select_related("contacto").order_by("pk"))
    revertidas = {r.revierte_id for r in reversos}
    primera = filas[0]
    return {
        "folio": primera.folio,
        "grupo": str(primera.grupo),
        "fecha": primera.fecha.isoformat(),
        "direccion": primera.direccion,
        "contacto": _contacto(primera.contacto),
        "persona": _persona(primera.persona),
        "moneda": primera.moneda,
        "total": _dinero(total_de(filas)),
        "filas": [
            {**resumen_pago(f), "revertida": f.pk in revertidas,
             "disponible": _dinero(servicios.disponible_de(f)) if f.tipo == Tipo.ANTICIPO else None}
            for f in filas
        ],
        "reversos": [resumen_pago(r) for r in reversos],
    }  # fmt: skip


class ProveedoresIn(PeriodoIn, PaginaIn):
    proveedor: int | None = None


@accion("pagos.proveedores", permiso=VER, efecto=Efecto.LEE, entrada=ProveedoresIn, version=2)
def proveedores(usuario, datos: ProveedoresIn):
    """Los pagos a proveedores, del más nuevo al más viejo, con la suma por moneda de todo lo filtrado."""
    periodo, aviso = periodo_y_aviso(datos.parametros(), timezone.localdate(), defecto=None)
    qs = pagos_a_proveedores(usuario, datos.proveedor, periodo)
    sumas: dict[str, Decimal] = {}
    for moneda, monto in qs.order_by().values_list("moneda", "monto"):
        sumas[moneda] = sumas.get(moneda, CERO) + monto
    filas, pagina = paginar(qs, datos)
    return {
        "periodo": _periodo_json(periodo),
        "aviso": aviso,
        "sumas": {m: _dinero(t) for m, t in sorted(sumas.items())},
        "pagos": [resumen_pago(p) for p in filas],
        **pagina,
    }


class CajaIn(PeriodoIn, PaginaIn):
    """Sin periodo, el mes en curso (como la pantalla)."""

    persona: int | None = Field(None, description="Solo lo pagado a esta persona.")


@accion("pagos.caja", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=CajaIn)
def caja(usuario, datos: CajaIn):
    """Lo que entró y salió en el periodo: los movimientos y su corte por moneda y forma de pago, con cobros, pagos a
    proveedores, reembolsos, comisiones, devoluciones y reversos. `parcial` dice si el alcance de contactos dejó fuera
    movimientos del periodo: entonces el corte suma solo lo visible."""
    periodo = periodo_de(datos.parametros(), timezone.localdate(), defecto="este_mes")
    qs = movimientos_de_caja(usuario, periodo, datos.persona)
    filas, pagina = paginar(qs, datos)
    parcial = corte_parcial(usuario, periodo, datos.persona)
    return {
        "periodo": _periodo_json(periodo),
        "parcial": parcial,
        "aviso_parcial": CORTE_PARCIAL if parcial else "",
        "cortes": [
            {"moneda": c.moneda, "entradas": _dinero(c.entradas), "salidas": _dinero(c.salidas), "neto": _dinero(c.neto),
             "por_forma": {f: _dinero(s) for f, s in c.por_forma.items()}}
            for c in saldos.corte_de_caja(qs)
        ],
        "movimientos": [resumen_pago(p) for p in filas],
        **pagina,
    }  # fmt: skip


class ClientesIn(PaginaIn):
    pass


@accion("pagos.clientes_con_saldo", permiso=EDITAR, efecto=Efecto.LEE, entrada=ClientesIn, version=2)
def clientes_con_saldo_(usuario, datos: ClientesIn):
    """A quién se le puede cobrar (la pantalla «Registrar cobro» antes de elegir cliente): saldo y documentos por
    cliente y moneda, del que más debe al que menos."""
    filas, pagina = paginar(clientes_con_saldo(usuario), datos)
    return {
        "clientes": [
            {**_contacto(f["contacto"]), "moneda": f["moneda"], "saldo": _dinero(f["saldo"]), "documentos": f["n"]}
            for f in filas
        ],  # fmt: skip
        **pagina,
    }
