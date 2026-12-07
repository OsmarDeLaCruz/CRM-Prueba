"""Acciones de gastos: todo lo que hace el módulo, para una persona y para un agente (docs/acciones-por-modulo.md).

Escritura: crear, editar, comprobante_adjuntar, comprobante_quitar, enviar, aprobar, rechazar, corregir, reembolsar,
revertir_reembolso, cancelar, categoria_crear y categoria_editar. Lectura: listado, detalle, reporte, exportar, exportar_reporte, categorias y personas.

El XML y los comprobantes son texto de terceros: lo que los recibe o devuelve datos leídos de un CFDI marca el contexto como
contaminado. Los archivos viajan como `ArchivoIn` de djangom.adjuntos: base64 para un agente, el archivo subido para la web.

`gastos.reembolsar` y `gastos.revertir_reembolso` escriben en djangom.pagos: además de su permiso piden «pagos.administrar»,
como pagar una factura en compras. No declaran `monto` porque el importe sale del gasto: un tope de monto en el alcance de
agentes las rechaza en vez de dejarlas pasar sin revisar.
"""

import base64
import binascii
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.http import Http404
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from pydantic import Field, StringConstraints

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, SinPermiso, accion, paginar
from djangom.adjuntos.acciones import ArchivoIn
from djangom.auditoria import historial
from djangom.contactos.models import Contacto
from djangom.exportar import DependenciaFaltante, generar_excel
from djangom.periodo.entrada import periodo_a_json

from . import consultas, servicios
from .apps import MODULO
from .models import CategoriaGasto, Estado, FormaPagoGasto, Gasto

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
TOPE = 200

# Sacar dinero lo decide quien responde por la caja (como compras.pagar_factura), y sobre gastos que ya se ven por administrar.
PAGAR = "pagos.administrar"

SIN_ACCION: dict[str, str] = {
    "al_revertir_pagos": "receptor de la señal de pagos: lo dispara pagos.revertir o gastos.revertir_reembolso",
}


def _exigir_caja(usuario) -> None:
    if not permisos.puede(usuario, PAGAR):
        raise SinPermiso(f"Mover dinero pide el permiso {PAGAR}.")


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": consultas.nombre_de(usuario)}


def resumen_categoria(c: CategoriaGasto) -> dict:
    return {
        "id": c.pk, "nombre": c.nombre, "tope": c.tope, "exige_comprobante": c.exige_comprobante, "fiscal": c.fiscal,
        "activo": c.activo, "orden": c.orden, "organizacion": c.organizacion_id, "extra": c.extra,
    }  # fmt: skip


def resumen(g: Gasto) -> dict:
    """Lo que pinta la fila de la UI."""
    return {
        "id": g.pk, "folio": g.folio, "fecha": g.fecha, "concepto": g.concepto, "persona": _persona(g.hecho_por),
        "categoria": {"id": g.categoria_id, "nombre": g.categoria.nombre},
        "proveedor": {"id": g.proveedor_id, "nombre": g.proveedor.nombre} if g.proveedor_id else None,
        "estado": g.estado, "estado_texto": g.get_estado_display(), "forma_pago": g.forma_pago, "moneda": g.moneda,
        "tipo_cambio": g.tipo_cambio, "total": g.total, "total_mxn": g.total_mxn, "uuid": g.uuid,
    }  # fmt: skip


def _url_comprobante(gasto: Gasto, adjunto) -> str:
    try:
        return reverse("djangom_gastos:comprobante", args=[gasto.pk, adjunto.pk])
    except NoReverseMatch:
        return ""


def resumen_comprobante(gasto: Gasto, a) -> dict:
    return {"id": a.pk, "nombre": a.nombre, "mime": a.mime, "tamano": a.tamano, "descripcion": a.descripcion,
            "subido_en": a.subido_en, "url": _url_comprobante(gasto, a)}  # fmt: skip


def _invalido(campo: str, mensaje: str) -> ValidationError:
    return ValidationError({campo: mensaje})


def _categoria(usuario, pk: int) -> CategoriaGasto:
    categoria = consultas.categorias_de(usuario, activas=False).filter(pk=pk).first()
    if categoria is None:
        raise _invalido("categoria", "Elige una categoría de la lista.")
    return categoria


def _proveedor(usuario, pk: int) -> Contacto:
    proveedor = permisos.visibles(usuario, Contacto).filter(pk=pk).first()
    if proveedor is None:
        raise _invalido("proveedor", "Elige un proveedor de la lista.")
    return proveedor


def _archivo(datos: ArchivoIn, campo: str):
    if datos.archivo is not None:
        return datos.archivo
    try:
        contenido = base64.b64decode(datos.contenido, validate=True)
    except (binascii.Error, ValueError):
        raise _invalido(campo, f"«{datos.nombre}»: el contenido no es base64 válido.") from None
    return SimpleUploadedFile(datos.nombre, contenido, content_type=datos.tipo_mime or "application/octet-stream")


class _Captura(Entrada):
    concepto: str | None = Field(None, max_length=200, description="Con XML y sin concepto, el nombre del emisor.")
    proveedor: int | None = Field(None, description="Id del contacto proveedor. Con XML y sin él, se busca por el RFC.")
    fecha: date | None = Field(None, description="No puede ser futura; sin ella, hoy.")
    moneda: str | None = Field(None, max_length=3)
    tipo_cambio: Decimal | None = Field(None, description="A pesos; obligatorio fuera de MXN.")
    importe: Decimal | None = Field(None, description="Lo capturado; obligatorio sin XML.")
    incluye_impuestos: bool | None = Field(None, description="Si el importe ya trae impuestos, como un ticket.")
    fiscal: dict | None = Field(None, description="Como en djangom.impuestos; sin él, el de la categoría.")
    forma_pago: Literal["empleado", "empresa"] | None = None
    uuid: Annotated[str, StringConstraints(strip_whitespace=True, max_length=36)] | None = None
    notas: str | None = Field(None, max_length=2000)
    extra: dict | None = None
    xml: ArchivoIn | None = Field(None, description="El XML del CFDI: manda sobre importes, fecha, moneda y UUID.")


CAPTURA_DIRECTA = ("concepto", "fecha", "moneda", "tipo_cambio", "importe", "incluye_impuestos", "fiscal", "forma_pago",
                   "uuid", "notas", "extra")  # fmt: skip


def _campos(usuario, datos: _Captura) -> dict:
    """Lo que vino: `null` solo significa algo en `proveedor`, que lo deja sin proveedor."""
    campos = {c: getattr(datos, c) for c in CAPTURA_DIRECTA if getattr(datos, c) is not None}
    if getattr(datos, "categoria", None) is not None:
        campos["categoria"] = _categoria(usuario, datos.categoria)
    if "proveedor" in datos.model_fields_set:
        campos["proveedor"] = None if datos.proveedor is None else _proveedor(usuario, datos.proveedor)
    return campos


class CrearIn(_Captura):
    categoria: int = Field(description="Id de gastos.categorias.")
    hecho_por: int | None = Field(None, description="Id de quien lo hizo, si no es quien captura; pide administrar.")
    comprobante: ArchivoIn | None = None


@accion("gastos.crear", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="gastos.creado", externa=True,
        servicio=servicios.crear)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Da de alta un borrador, capturado o desde el XML de su CFDI. Rechaza un XML con DOCTYPE, de otra empresa o ya registrado."""
    hecho_por = None
    if datos.hecho_por is not None:
        hecho_por = get_user_model()._default_manager.filter(pk=datos.hecho_por, is_active=True).first()
        if hecho_por is None:
            raise _invalido("hecho_por", "Esa persona no existe o está inactiva.")
    xml = None
    if datos.xml is not None or datos.comprobante is not None:
        contexto.contaminar()
    if datos.xml is not None:
        xml = _archivo(datos.xml, "xml")
    with transaction.atomic():
        gasto = servicios.crear(usuario, _campos(usuario, datos), hecho_por=hecho_por, xml=xml)
        if datos.comprobante is not None:
            servicios.adjuntar_comprobante(gasto, usuario, _archivo(datos.comprobante, "comprobante"))
    return gasto


class EditarIn(_Captura):
    id: int
    categoria: int | None = None


@accion("gastos.editar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EditarIn, modelo=Gasto, evento="gastos.editado",
        externa=True, servicio=servicios.editar)  # fmt: skip
def editar(usuario, gasto: Gasto, datos: EditarIn):
    """Cambia lo que venga, solo en borrador y solo quien lo hizo o capturó. Si salió de un CFDI, sus datos no cambian sin otro XML."""
    xml = None
    if datos.xml is not None:
        contexto.contaminar()
        xml = _archivo(datos.xml, "xml")
    return servicios.editar(gasto, usuario, _campos(usuario, datos), xml=xml)


class ComprobanteIn(Entrada):
    id: int
    archivo: ArchivoIn
    descripcion: str = Field("", max_length=255)


@accion("gastos.comprobante_adjuntar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ComprobanteIn, modelo=Gasto,
        evento="gastos.comprobante_adjuntado", externa=True, servicio=servicios.adjuntar_comprobante)  # fmt: skip
def comprobante_adjuntar(usuario, gasto: Gasto, datos: ComprobanteIn):
    """Agrega un archivo de comprobante a un borrador."""
    contexto.contaminar()
    return servicios.adjuntar_comprobante(gasto, usuario, _archivo(datos.archivo, "archivo"), datos.descripcion)


class QuitarComprobanteIn(Entrada):
    id: int
    comprobante: int = Field(description="Id de `comprobantes[].id` en gastos.detalle.")
    nota: str = Field("", max_length=500)


@accion("gastos.comprobante_quitar", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=QuitarComprobanteIn, modelo=Gasto,
        evento="gastos.comprobante_quitado", servicio=servicios.quitar_comprobante)  # fmt: skip
def comprobante_quitar(usuario, gasto: Gasto, datos: QuitarComprobanteIn):
    """Archiva un comprobante de un borrador, sin borrarlo."""
    adjunto = consultas.comprobantes_de(gasto).filter(pk=datos.comprobante).first()
    if adjunto is None:
        raise Http404("Comprobante no encontrado")
    return servicios.quitar_comprobante(gasto, usuario, adjunto, datos.nota)


class IdIn(Entrada):
    id: int


@accion("gastos.enviar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=Gasto, evento="gastos.enviado",
        servicio=servicios.enviar)  # fmt: skip
def enviar(usuario, gasto: Gasto, datos: IdIn):
    """Manda el borrador a aprobación. Rechaza lo que rebasa el tope de su categoría o le falta el comprobante."""
    return servicios.enviar(gasto, usuario)


class AprobarIn(Entrada):
    id: int
    nota: str = Field("", max_length=500)


@accion("gastos.aprobar", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=AprobarIn, modelo=Gasto,
        evento="gastos.aprobado", servicio=servicios.aprobar)  # fmt: skip
def aprobar(usuario, gasto: Gasto, datos: AprobarIn):
    """Aprueba un gasto enviado. Quien lo hizo o lo capturó no puede."""
    return servicios.aprobar(gasto, usuario, datos.nota)


class MotivoIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=500)


@accion("gastos.rechazar", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=MotivoIn, modelo=Gasto,
        evento="gastos.rechazado", servicio=servicios.rechazar)  # fmt: skip
def rechazar(usuario, gasto: Gasto, datos: MotivoIn):
    """Rechaza un gasto enviado, con motivo. Quien lo hizo o lo capturó no puede."""
    return servicios.rechazar(gasto, usuario, datos.motivo)


@accion("gastos.corregir", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=Gasto, evento="gastos.corregido",
        servicio=servicios.corregir)  # fmt: skip
def corregir(usuario, gasto: Gasto, datos: IdIn):
    """Regresa un gasto rechazado a borrador."""
    return servicios.corregir(gasto, usuario)


class ReembolsarIn(Entrada):
    id: int
    referencia: str = Field(min_length=1, max_length=100, description="La referencia bancaria del pago.")
    fecha: date | None = Field(None, description="Sin ella, hoy; no puede ser futura.")
    forma_pago: str = Field("", max_length=2, description="Forma de pago del SAT.")


@accion("gastos.reembolsar", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=ReembolsarIn, modelo=Gasto,
        evento="gastos.reembolsado", servicio=servicios.reembolsar)  # fmt: skip
def reembolsar(usuario, gasto: Gasto, datos: ReembolsarIn):
    """Reembolsa un gasto aprobado que pagó el empleado: su total queda como fila de djangom.pagos y aparece en la caja."""
    _exigir_caja(usuario)
    return servicios.reembolsar(gasto, usuario, datos.referencia, fecha=datos.fecha, forma_pago=datos.forma_pago)


@accion("gastos.revertir_reembolso", permiso=ADMINISTRAR, efecto=Efecto.DINERO, entrada=MotivoIn, modelo=Gasto,
        evento="gastos.reembolso_revertido", servicio=servicios.revertir_reembolso)  # fmt: skip
def revertir_reembolso(usuario, gasto: Gasto, datos: MotivoIn):
    """Revierte el pago de un reembolso, con motivo: el gasto vuelve a aprobado. Lo mismo pasa con pagos.revertir."""
    _exigir_caja(usuario)
    return servicios.revertir_reembolso(gasto, usuario, datos.motivo)


@accion("gastos.cancelar", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=MotivoIn, modelo=Gasto,
        evento="gastos.cancelado", servicio=servicios.cancelar)  # fmt: skip
def cancelar(usuario, gasto: Gasto, datos: MotivoIn):
    """Cancela un gasto no reembolsado, con motivo; su UUID queda libre."""
    return servicios.cancelar(gasto, usuario, datos.motivo)


class CategoriaCrearIn(Entrada):
    nombre: str = Field(min_length=1, max_length=120)
    tope: Decimal | None = Field(None, description="Por gasto y en pesos; sin él, no hay tope.")
    exige_comprobante: bool = True
    fiscal: dict = Field(default_factory=dict, description="Como en djangom.impuestos; vacío, el del proyecto.")
    activo: bool = True
    orden: int = Field(0, ge=0, le=32767)
    extra: dict = Field(default_factory=dict)


@accion("gastos.categoria_crear", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CategoriaCrearIn,
        evento="gastos.categoria_creada", servicio=servicios.crear_categoria)  # fmt: skip
def categoria_crear(usuario, datos: CategoriaCrearIn):
    """Da de alta una categoría en la organización activa; sin ella, para todas."""
    return servicios.crear_categoria(usuario, datos.model_dump())


class CategoriaEditarIn(Entrada):
    id: int
    nombre: str | None = Field(None, min_length=1, max_length=120)
    tope: Decimal | None = Field(None, description="`null` lo deja sin tope.")
    exige_comprobante: bool | None = None
    fiscal: dict | None = None
    activo: bool | None = None
    orden: int | None = Field(None, ge=0, le=32767)
    extra: dict | None = None


@accion("gastos.categoria_editar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CategoriaEditarIn,
        modelo=CategoriaGasto, evento="gastos.categoria_editada", servicio=servicios.editar_categoria)  # fmt: skip
def categoria_editar(usuario, categoria: CategoriaGasto, datos: CategoriaEditarIn):
    """Cambia lo que venga. Lo ya enviado no se revisa contra el tope nuevo. Con `activo: false` deja de ofrecerse."""
    campos = {c: getattr(datos, c) for c in servicios.CAMPOS_CATEGORIA if c in datos.model_fields_set}
    return servicios.editar_categoria(categoria, usuario, campos)


class FiltroIn(PeriodoIn):
    q: str = Field("", max_length=200, description="Folio, concepto o UUID.")
    estado: Literal[tuple(Estado.values)] | None = None
    categoria: int | None = None
    persona: int | None = None
    forma_pago: Literal[tuple(FormaPagoGasto.values)] | None = None

    def params(self) -> dict:
        return {
            **self.parametros(), "q": self.q, "estado": self.estado, "categoria": self.categoria,
            "persona": self.persona, "forma_pago": self.forma_pago,
        }  # fmt: skip


class ListadoIn(FiltroIn, PaginaIn):
    pass


@accion("gastos.listado", permiso=VER, efecto=Efecto.LEE, entrada=ListadoIn)
def listado(usuario, datos: ListadoIn):
    """Los gastos que el usuario ve: los suyos, o todos si administra. Sin periodo, de cualquier fecha."""
    qs, filtros, periodo = consultas.filtrar(usuario, datos.params())
    filas, pagina = paginar(qs, datos)
    if any(g.cfdi for g in filas):
        contexto.contaminar()
    return {"filas": [resumen(g) for g in filas], **pagina, "periodo": periodo_a_json(periodo), "aviso": filtros["aviso"]}


@accion("gastos.detalle", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Gasto)
def detalle(usuario, gasto: Gasto, datos: IdIn):
    """Un gasto con sus montos, comprobantes, revisión, reembolso, datos del CFDI y bitácora. Lo del CFDI lo escribió el emisor."""
    if gasto.cfdi:
        contexto.contaminar()
    return {
        **resumen(gasto), "importe": gasto.importe, "incluye_impuestos": gasto.incluye_impuestos, "fiscal": gasto.fiscal,
        "subtotal": gasto.subtotal, "descuento": gasto.descuento, "traslados": gasto.traslados,
        "retenciones": gasto.retenciones, "notas": gasto.notas, "extra": gasto.extra, "avisos": gasto.avisos,
        "cfdi": gasto.cfdi, "enviado_el": gasto.enviado_el, "revisado_por": _persona(gasto.revisado_por),
        "revisado_el": gasto.revisado_el, "motivo_rechazo": gasto.motivo_rechazo,
        "reembolso": {
            "referencia": gasto.reembolso_referencia, "fecha": gasto.reembolso_fecha,
            "forma_pago": gasto.reembolso_forma_pago, "por": _persona(gasto.reembolsado_por),
            "pago": {"id": gasto.pago_id, "folio": gasto.pago.folio, "grupo": str(gasto.pago.grupo)} if gasto.pago_id else None,
        },
        "motivo_cancelacion": gasto.motivo_cancelacion,
        "comprobantes": [resumen_comprobante(gasto, a) for a in consultas.comprobantes_de(gasto)[:TOPE]],
        "historial": [
            {"fecha": r.fecha, "quien": r.quien, "evento": r.evento, "cambios": r.cambios, "nota": r.nota}
            for r in historial(gasto)[:TOPE]
        ],
    }  # fmt: skip


class ReporteIn(FiltroIn):
    agrupar: Literal["categoria", "persona", "mes"] = "categoria"


@accion("gastos.reporte", permiso=VER, efecto=Efecto.LEE, entrada=ReporteIn)
def reporte(usuario, datos: ReporteIn):
    """Suma en pesos por categoría, persona o mes, de lo que el usuario ve. Sin periodo, este mes; sin estado, lo aprobado y
    lo reembolsado."""
    qs, filtros, periodo = consultas.del_reporte(usuario, datos.params())
    filas = consultas.por(qs, datos.agrupar)
    return {
        "filas": filas[:TOPE], "total": len(filas), "ocultas": max(len(filas) - TOPE, 0),
        "suma": sum((f["total"] for f in filas), consultas.CERO), "periodo": periodo_a_json(periodo),
        "aviso": filtros["aviso"],
    }  # fmt: skip


def _salida_excel(prefijo: str, tabla) -> dict:
    nombre = f"{prefijo}-{timezone.localdate().isoformat()}.xlsx"
    return {"nombre": nombre, "contenido": base64.b64encode(generar_excel(tabla)).decode()}


@accion("gastos.exportar", permiso=VER, efecto=Efecto.LEE, entrada=FiltroIn, errores=(DependenciaFaltante,))
def exportar(usuario, datos: FiltroIn):
    """El Excel del listado, en base64, con los mismos filtros."""
    qs, _, periodo = consultas.filtrar(usuario, datos.params())
    if qs.exclude(cfdi={}).exists():
        contexto.contaminar()
    return _salida_excel("gastos", consultas.tabla_gastos(qs, periodo))


@accion("gastos.exportar_reporte", permiso=VER, efecto=Efecto.LEE, entrada=ReporteIn, errores=(DependenciaFaltante,))
def exportar_reporte(usuario, datos: ReporteIn):
    """El Excel del reporte, en base64."""
    qs, _, periodo = consultas.del_reporte(usuario, datos.params())
    return _salida_excel("gastos-reporte", consultas.tabla_reporte(consultas.por(qs, datos.agrupar), datos.agrupar, periodo))


class CategoriasIn(Entrada):
    inactivas: bool = False


@accion("gastos.categorias", permiso=VER, efecto=Efecto.LEE, entrada=CategoriasIn)
def categorias(usuario, datos: CategoriasIn):
    """Las categorías de la organización activa, con su tope."""
    qs = consultas.categorias_de(usuario, activas=not datos.inactivas)
    return {"filas": [resumen_categoria(c) for c in qs[:TOPE]], "total": qs.count()}


class SinDatosIn(Entrada):
    pass


@accion("gastos.personas", permiso=VER, efecto=Efecto.LEE, entrada=SinDatosIn)
def personas(usuario, datos: SinDatosIn):
    """Quienes tienen gastos que el usuario ve: los ids que acepta el filtro `persona`."""
    filas = consultas.personas(usuario)
    return {"filas": filas[:TOPE], "total": len(filas), "ocultas": max(len(filas) - TOPE, 0)}
