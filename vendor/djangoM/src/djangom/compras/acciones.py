"""Acciones de compras: lo que una persona hace con órdenes de compra, recepciones y facturas de proveedor, para que
un agente lo haga igual (docs/plataforma.md, «Contratos → acciones»; convención en docs/acciones-por-modulo.md).

Escritura: crear y editar el borrador (con sus partidas), enviar, reabrir, cancelar, mandar por correo, recibir y
revertir una recepción; registrar, cancelar y pagar la factura del proveedor. Las vistas las llaman por
`acciones.ejecutar` y siguen usando sus formularios para pintar y validar; aquí se repiten las reglas del formulario que
un agente se saltaría (proveedor que el usuario ve, moneda y condición del catálogo, comprador fijo con «solo mis
compras», órdenes facturables que el usuario ve).

Lectura: ordenes y facturas (los filtros de sus listados), orden y factura (el detalle), calcular (el recálculo de la
captura sin guardar) y buscar_producto (el autocompletar con el costo). Devuelven dicts JSON con lo que muestra la UI y
un tope explícito por lista.

El XML del proveedor es texto de terceros: `compras.registrar_factura` y `compras.factura` marcan el contexto como
contaminado antes de leerlo. Los archivos viajan en base64 (el XML también como texto).
"""

import base64
import binascii
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db.models import Q
from django.http import Http404, QueryDict
from django.utils import timezone
from pydantic import Field, StringConstraints, model_validator

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, accion, paginar
from djangom.catalogo.models import Producto
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.documentos.models import Condicion
from djangom.exportar import DependenciaFaltante
from djangom.sat import FormaPago, Moneda

from . import documentos, inventario, servicios, vistas, vistas_facturas
from .models import Estado, EstadoFactura, EstadoRecepcion, FacturaProveedor, OrdenCompra, Recepcion
from .servicios import DatosPartida

VER = "compras.ver"
EDITAR = "compras.editar"
ADMINISTRAR = "compras.administrar"
# Pagar saca dinero: lo decide quien responde por la caja (la vista `pagar` pide lo mismo).
PAGAR = "pagos.administrar"
# Tope de cualquier lista que devuelve una lectura.
TOPE = 200
# Los archivos llegan en base64 y quedan en la entrada de la bitácora: el XML de un CFDI pesa decenas de KB (el tope real
# es COMPRAS_XML_MAX_KB, que revisa el lector); el PDF, lo que deje ADJUNTOS_MAX_MB (20 MB por defecto).
TOPE_XML = 4_000_000
TOPE_PDF = 30_000_000
CERO = Decimal("0")

SIN_ACCION = {
    "recalcular": "ninguna pantalla la dispara y no revisa el estado: en una orden enviada cambiaría montos congelados; "
    "compras.crear y compras.editar ya recalculan el borrador",
    "preparar": "bloque de guardar_borrador y vista_previa: lo usan compras.crear, compras.editar y compras.calcular",
    "calculo": "los montos: van en compras.orden y compras.calcular",
    "datos_de_proveedor": "va como `proveedor_datos` en compras.orden",
    "recibido_por_partida": "va como `recibido` en cada partida de compras.orden",
    "pendientes": "va como `pendiente` en cada partida de compras.orden",
    "valor_recibido": "va como `valor_recibido` en compras.orden; registrar_factura lo compara y avisa en `avisos`",
    "costo_en_pesos": "interno de recibir: el costo con que entra cada partida al inventario",
    "sincronizar_estado": "la llama la señal de cada fila nueva de Pago; pagar es compras.pagar_factura",
}


def _persona(usuario) -> dict | None:
    if usuario is None:
        return None
    return {"id": usuario.pk, "nombre": usuario.get_full_name() or usuario.get_username()}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def _invalido(campo: str, mensaje: str) -> ValidationError:
    return ValidationError({campo: mensaje})


def _consulta(parametros: dict) -> QueryDict:
    """Los filtros como el GET de la pantalla, para leerlos con la misma función que la vista."""
    return QueryDict(urlencode({k: v for k, v in parametros.items() if v not in (None, "")}))


def _periodo_json(periodo) -> dict | None:
    if periodo is None:
        return None
    return {"desde": periodo.desde.isoformat(), "hasta": periodo.hasta.isoformat(), "etiqueta": periodo.etiqueta}


def resumen_orden(orden: OrdenCompra) -> dict:
    """Una orden como la pinta la fila del listado (y su JSON)."""
    return {
        "id": orden.pk,
        "organizacion": orden.organizacion_id,
        "folio": orden.folio,
        "fecha": orden.fecha.isoformat(),
        "proveedor": {"id": orden.proveedor_id, "nombre": orden.proveedor.nombre},
        "comprador": _persona(orden.comprador),
        "estado": orden.estado,
        "estado_texto": orden.get_estado_display(),
        "moneda": orden.moneda,
        "total": orden.total,
        "url": vistas.url_detalle(orden),
    }


def resumen_factura(factura: FacturaProveedor) -> dict:
    """Una factura como la pinta la fila de cuentas por pagar; `pagado` y `saldo` salen de djangom.pagos."""
    return {
        "id": factura.pk,
        "organizacion": factura.organizacion_id,
        "numero": factura.numero,
        "uuid": factura.uuid,
        "proveedor": {"id": factura.proveedor_id, "nombre": factura.proveedor.nombre},
        "fecha": factura.fecha.isoformat(),
        "vencimiento": factura.vencimiento.isoformat(),
        "estado": factura.estado,
        "estado_texto": factura.get_estado_display(),
        "moneda": factura.moneda,
        "total": factura.total,
        "pagado": getattr(factura, "pagado", None),
        "saldo": getattr(factura, "saldo", None),
        "url": vistas_facturas.url_factura(factura),
    }


class PartidaIn(Entrada):
    """Un renglón de la orden. Sin `costo_unitario`, el costo del catálogo (solo en pesos). `id` es el de una partida
    que ya está en el borrador: conserva su copia del producto."""

    id: int | None = None
    producto: int | None = Field(None, description="Id del catálogo; sin él, partida libre con `descripcion`.")
    descripcion: str = Field("", max_length=2000)
    cantidad: Decimal
    costo_unitario: Decimal | None = None
    descuento_porcentaje: Decimal = CERO


class _Encabezado(Entrada):
    comprador: int | None = Field(None, description="Id de usuario activo; null, sin comprador.")
    almacen_id: int | None = Field(None, description="Almacén de destino de djangom.inventario; null, el por defecto.")
    moneda: str = Field(Moneda.MXN, max_length=3)
    tipo_cambio: Decimal | None = None
    condicion: str = Field(Condicion.CONTADO, max_length=10)
    dias_credito: int | None = Field(None, ge=0, le=32767)
    fecha: date | None = None
    fecha_esperada: date | None = None
    notas: str = Field("", max_length=10000)
    notas_internas: str = Field("", max_length=10000)


ENCABEZADO = ("proveedor", *_Encabezado.model_fields)


def _proveedor(usuario, pk: int) -> Contacto:
    proveedor = permisos.visibles(usuario, Contacto).filter(pk=pk).first()
    if proveedor is None:
        raise _invalido("proveedor", "Elige un proveedor activo de la lista.")
    return proveedor


def _comprador(usuario, pk: int | None, orden: OrdenCompra | None):
    """El comprador como lo deja el formulario: con «solo mis compras», quien no administra no se la pasa a otro."""
    if ajuste("COMPRAS_ALCANCE_POR_COMPRADOR", False) and not permisos.puede(usuario, ADMINISTRAR):
        fijo = (orden.comprador if orden is not None else None) or usuario
        if pk != fijo.pk:
            raise _invalido("comprador", "Con «solo mis compras» la orden se queda con su comprador.")
        return fijo
    if pk is None:
        return None
    actual = orden.comprador_id if orden is not None else None
    elegido = get_user_model().objects.filter(Q(is_active=True) | Q(pk=actual or 0), pk=pk).first()
    if elegido is None:
        raise _invalido("comprador", "Ese comprador no existe o no está activo.")
    return elegido


def _encabezado(usuario, datos: Entrada, orden: OrdenCompra | None) -> dict:
    """Los campos que vinieron, ya como los recibe servicios.guardar_borrador."""
    campos = {c: getattr(datos, c) for c in datos.model_fields_set if c in ENCABEZADO}
    if "proveedor" in campos:
        campos["proveedor"] = _proveedor(usuario, campos["proveedor"])
    if "comprador" in campos or orden is None:
        campos["comprador"] = _comprador(usuario, campos.get("comprador", usuario.pk), orden)
    if "moneda" in campos and campos["moneda"] not in Moneda.values:
        raise _invalido("moneda", "Elige una moneda del catálogo.")
    if "condicion" in campos and campos["condicion"] not in Condicion.values:
        raise _invalido("condicion", "Elige una condición de pago.")
    if "dias_credito" in campos and campos["dias_credito"] is None:
        campos["dias_credito"] = 0
    if campos.get("tipo_cambio", 0) is None:
        del campos["tipo_cambio"]
    if "fecha" in campos and campos["fecha"] is None:
        raise _invalido("fecha", "Escribe la fecha de la orden.")
    return campos


def _partidas(partidas: list[PartidaIn]) -> list[DatosPartida]:
    ids = {p.producto for p in partidas if p.producto is not None}
    productos = Producto.objects.in_bulk(ids)
    errores = {f"partidas-{i}-producto": "No hay un producto con ese id." for i, p in enumerate(partidas)
               if p.producto is not None and p.producto not in productos}  # fmt: skip
    if errores:
        raise ValidationError(errores)
    return [
        DatosPartida(
            producto=productos.get(p.producto),
            descripcion=p.descripcion,
            cantidad=p.cantidad,
            costo_unitario=p.costo_unitario,
            descuento_porcentaje=p.descuento_porcentaje,
            id=p.id,
        )  # fmt: skip
        for p in partidas
    ]


class CrearIn(_Encabezado):
    proveedor: int = Field(description="Id del contacto proveedor activo.")
    partidas: list[PartidaIn] = Field(default_factory=list, max_length=1000)
    token: UUID | None = Field(None, description="El mismo token devuelve la orden ya creada en vez de repetirla.")


@accion("compras.crear", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="compras.creada",
        servicio=servicios.guardar_borrador)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Da de alta una orden de compra en borrador, con sus partidas; toma el folio y calcula con djangom.impuestos.
    `comprador` por defecto es quien la crea."""
    return servicios.guardar_borrador(
        None, usuario, _encabezado(usuario, datos, None), _partidas(datos.partidas), token=datos.token
    )


class EditarIn(_Encabezado):
    """Solo cambian los campos que vienen. `partidas`, si viene, reemplaza todas (las que no estén se quitan)."""

    id: int
    proveedor: int | None = None
    partidas: list[PartidaIn] | None = Field(None, max_length=1000)


@accion("compras.editar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EditarIn, modelo=OrdenCompra,
        evento="compras.editada", servicio=servicios.guardar_borrador)  # fmt: skip
def editar(usuario, orden: OrdenCompra, datos: EditarIn):
    """Corrige un borrador: encabezado y, si se pasan, todas sus partidas. Solo un borrador se edita."""
    if "proveedor" in datos.model_fields_set and datos.proveedor is None:
        raise _invalido("proveedor", "Elige el proveedor.")
    partidas = None if datos.partidas is None else _partidas(datos.partidas)
    return servicios.guardar_borrador(orden, usuario, _encabezado(usuario, datos, orden), partidas)


class CalcularIn(Entrada):
    """El recálculo de la captura: con `id`, sobre ese borrador; sin él, una orden nueva en `moneda`."""

    id: int | None = None
    moneda: str | None = Field(None, max_length=3)
    partidas: list[PartidaIn] = Field(max_length=1000)


@accion("compras.calcular", permiso=EDITAR, efecto=Efecto.LEE, entrada=CalcularIn, servicio=servicios.vista_previa)
def calcular(usuario, datos: CalcularIn):
    """Los importes de cada partida y los totales de la orden, sin guardar nada (lo que pinta la captura)."""
    orden = OrdenCompra()
    if datos.id is not None:
        orden = permisos.obtener(usuario, OrdenCompra, pk=datos.id)
        if not orden.editable:
            raise ValidationError("Esta orden ya no es un borrador: recarga la página.")
    if datos.moneda is not None:
        if datos.moneda not in Moneda.values:
            raise _invalido("moneda", "Elige una moneda del catálogo.")
        orden.moneda = datos.moneda
    preparadas, _ = servicios.vista_previa(orden, _partidas(datos.partidas))
    montos = ("subtotal", "descuento", "traslados", "retenciones", "total")
    return {
        "moneda": orden.moneda,
        "partidas": [
            {
                "descripcion": p.descripcion,
                "unidad": p.unidad_texto,
                "cantidad": p.cantidad,
                "costo_unitario": p.costo_unitario,
                "descuento_porcentaje": p.descuento_porcentaje,
                "importe": p.importe,
                **{m: getattr(p, m) for m in montos if m != "subtotal"},
            }
            for p in preparadas
        ],  # fmt: skip
        **{m: getattr(orden, m) for m in montos},
    }


class NotaIn(Entrada):
    id: int
    nota: str = Field("", max_length=1000)


@accion("compras.enviar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=NotaIn, modelo=OrdenCompra,
        evento="compras.enviada", servicio=servicios.enviar)  # fmt: skip
def enviar(usuario, orden: OrdenCompra, datos: NotaIn):
    """Borrador → enviada: la orden queda congelada con los datos del proveedor de hoy."""
    return servicios.enviar(orden, usuario, datos.nota)


@accion("compras.reabrir", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=NotaIn, modelo=OrdenCompra,
        evento="compras.reabierta", servicio=servicios.reabrir)  # fmt: skip
def reabrir(usuario, orden: OrdenCompra, datos: NotaIn):
    """Enviada → borrador, para corregirla. No si ya tuvo recepciones."""
    return servicios.reabrir(orden, usuario, datos.nota)


class MotivoIn(Entrada):
    id: int
    motivo: str = Field(max_length=1000)


@accion("compras.cancelar", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=MotivoIn, modelo=OrdenCompra,
        evento="compras.cancelada", servicio=servicios.cancelar)  # fmt: skip
def cancelar(usuario, orden: OrdenCompra, datos: MotivoIn):
    """Cancela la orden con motivo. Con recepciones vigentes no se puede: primero se revierten."""
    return servicios.cancelar(orden, usuario, datos.motivo)


class CorreoIn(Entrada):
    id: int
    para: str = Field(min_length=1, max_length=500, description="Varios, separados por coma.")
    copia: str = Field("", max_length=500)
    asunto: str = Field(min_length=1, max_length=200)
    mensaje: str = Field("", max_length=5000)


@accion("compras.enviar_correo", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CorreoIn, modelo=OrdenCompra,
        evento="compras.correo_enviado", externa=True, errores=(DependenciaFaltante,),
        servicio=documentos.enviar_por_correo)  # fmt: skip
def enviar_correo(usuario, orden: OrdenCompra, datos: CorreoIn):
    """Manda el PDF de la orden al proveedor; un borrador pasa a enviada en la misma operación. Devuelve
    {"orden", "enviados"}; si el borrador cambió mientras se mandaba, sigue en borrador y agrega
    {"congelada": False, "aviso": "..."}."""
    borrador = orden.estado == Estado.BORRADOR
    enviados = documentos.enviar_por_correo(orden, usuario, datos.para, datos.asunto, datos.mensaje, copia=datos.copia)
    orden.refresh_from_db()
    # Consejo 2026-10-31: si cambió durante el SMTP, enviar_por_correo ya no lanza (el rollback de esta transacción
    # borraba la nota del correo que sí salió); la salida avisa que no se congeló como enviada.
    if borrador and orden.estado == Estado.BORRADOR:
        return {"orden": orden, "enviados": enviados, "congelada": False, "aviso": documentos.AVISO_CAMBIO}
    return {"orden": orden, "enviados": enviados}


class LlegadaIn(Entrada):
    partida: int = Field(description="Id de la partida de la orden.")
    cantidad: Decimal
    costo: Decimal | None = Field(
        None, ge=0,
        description="Costo unitario real de la factura, en la moneda de la orden, sin impuestos y con descuento; "
        "sin él, el pactado en la orden.",
    )  # fmt: skip


class RecibirIn(Entrada):
    id: int
    partidas: list[LlegadaIn] = Field(max_length=1000)
    fecha: date | None = Field(None, description="Sin ella, hoy.")
    notas: str = Field("", max_length=1000)
    almacen: int | None = Field(None, description="Almacén de djangom.inventario; sin él, el de la orden.")


@accion("compras.recibir", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=RecibirIn, modelo=OrdenCompra,
        evento="compras.recibida", servicio=servicios.recibir, version=2)  # fmt: skip
def recibir(usuario, orden: OrdenCompra, datos: RecibirIn):
    """Registra lo que llegó de una orden enviada. No se recibe más de lo que falta de cada partida; con inventario,
    lo inventariable entra al almacén al costo pactado o, si la partida trae `costo`, al de la factura."""
    propias = set(orden.partidas.values_list("pk", flat=True))
    ajenas = sorted({p.partida for p in datos.partidas} - propias)
    if ajenas:
        raise _invalido("partidas", f"La partida {ajenas[0]} no es de esta orden.")
    cantidades = {p.partida: p.cantidad for p in datos.partidas}
    costos = {p.partida: p.costo for p in datos.partidas if p.costo is not None}
    return servicios.recibir(
        orden, usuario, cantidades, fecha=datos.fecha, notas=datos.notas, almacen_id=datos.almacen, costos=costos
    )


def recepcion_visible(usuario, pk) -> Recepcion:
    """La recepción de una orden que el usuario ve («solo mis compras» también cuenta); si no, Http404."""
    visibles = permisos.visibles(usuario, OrdenCompra)
    hecha = Recepcion.objects.select_related("orden").filter(orden__in=visibles, pk=pk).first()
    if hecha is None:
        raise Http404("Recepción no encontrada")
    return hecha


class RevertirIn(Entrada):
    id: int = Field(description="Id de la recepción.")
    motivo: str = Field(max_length=1000)


@accion("compras.revertir_recepcion", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=RevertirIn,
        evento="compras.recepcion_revertida", servicio=servicios.revertir_recepcion)  # fmt: skip
def revertir_recepcion(usuario, datos: RevertirIn):
    """Deshace una recepción equivocada: sus entradas de inventario se revierten y la orden vuelve al estado que
    dicen las que quedan."""
    return servicios.revertir_recepcion(recepcion_visible(usuario, datos.id), usuario, datos.motivo)


def _decodificar(campo: str, valor: str) -> bytes:
    try:
        return base64.b64decode(valor, validate=True)
    except (binascii.Error, ValueError):
        raise _invalido(campo, "No es base64 válido.") from None


class RegistrarFacturaIn(Entrada):
    """Con el XML (`xml` en texto o `xml_base64`) basta: el CFDI manda sobre lo capturado y el proveedor sale del RFC
    del emisor. Sin XML se capturan fecha y montos."""

    proveedor: int | None = None
    ordenes: list[int] = Field(default_factory=list, max_length=200, description="Órdenes enviadas o recibidas.")
    xml: str | None = Field(None, max_length=TOPE_XML, description="El XML del CFDI como texto.")
    xml_base64: str | None = Field(None, max_length=TOPE_XML)
    xml_nombre: str = Field("", max_length=255, description="Nombre del adjunto; sin él, «<uuid>.xml».")
    pdf_base64: str | None = Field(None, max_length=TOPE_PDF)
    pdf_nombre: str = Field("factura.pdf", max_length=255)
    serie: str = Field("", max_length=25)
    folio: str = Field("", max_length=40)
    uuid: Annotated[str, StringConstraints(strip_whitespace=True, max_length=36)] = ""
    fecha: date | None = None
    vencimiento: date | None = Field(None, description="Sin él, la fecha más los días de crédito de la orden.")
    subtotal: Decimal | None = None
    descuento: Decimal | None = None
    traslados: Decimal | None = None
    retenciones: Decimal | None = None
    total: Decimal | None = None
    moneda: str = Field("", max_length=3)
    tipo_cambio: Decimal | None = None
    metodo_pago: str = Field("", max_length=3)
    forma_pago: str = Field("", max_length=2)
    notas: str = Field("", max_length=2000)

    @model_validator(mode="after")
    def _un_xml(self):
        if self.xml is not None and self.xml_base64 is not None:
            raise ValueError("Manda el XML una sola vez: `xml` o `xml_base64`.")
        return self


CAMPOS_FACTURA = ("serie", "folio", "uuid", "fecha", "vencimiento", "subtotal", "descuento", "traslados",
                  "retenciones", "total", "moneda", "tipo_cambio", "metodo_pago", "forma_pago", "notas")  # fmt: skip


@accion("compras.registrar_factura", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=RegistrarFacturaIn,
        evento="compras.factura_registrada", externa=True, servicio=servicios.registrar_factura)  # fmt: skip
def registrar_factura(usuario, datos: RegistrarFacturaIn):
    """Da de alta la factura de un proveedor, con su XML CFDI o capturada. Rechaza un CFDI ajeno a la empresa, de otro
    RFC que el del proveedor o ya registrado; lo que no cuadra contra lo recibido queda en `avisos`. El XML y el PDF
    quedan como adjuntos."""
    xml = None
    if datos.xml is not None or datos.xml_base64 is not None:
        # El XML lo escribió el proveedor: lo que se haga después con lo leído pudo venir de una inyección.
        contexto.contaminar()
        contenido = datos.xml.encode("utf-8") if datos.xml is not None else _decodificar("xml", datos.xml_base64)
        xml = ContentFile(contenido, name=datos.xml_nombre) if datos.xml_nombre else contenido
    pdf = None
    if datos.pdf_base64 is not None:
        pdf = ContentFile(_decodificar("pdf", datos.pdf_base64), name=datos.pdf_nombre)
    campos = {c: getattr(datos, c) for c in CAMPOS_FACTURA if getattr(datos, c) not in (None, "")}
    if datos.proveedor is not None:
        campos["proveedor"] = _proveedor(usuario, datos.proveedor)
    # En el orden dado: sin vencimiento, la factura toma los días de crédito de la primera.
    por_pk = permisos.visibles(usuario, OrdenCompra).in_bulk(datos.ordenes)
    if set(datos.ordenes) - set(por_pk):
        raise Http404("Orden de compra no encontrada")
    ordenes = [por_pk[pk] for pk in dict.fromkeys(datos.ordenes)]
    return servicios.registrar_factura(usuario, campos, ordenes=ordenes, xml=xml, pdf=pdf)


@accion("compras.cancelar_factura", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=MotivoIn,
        modelo=FacturaProveedor, evento="compras.factura_cancelada", servicio=servicios.cancelar_factura)  # fmt: skip
def cancelar_factura(usuario, factura: FacturaProveedor, datos: MotivoIn):
    """La factura deja de deberse (el proveedor la canceló o se registró por error). Con pagos vivos no se puede."""
    return servicios.cancelar_factura(factura, usuario, datos.motivo)


class PagarIn(Entrada):
    id: int
    monto: Decimal = Field(ge=0)
    fecha: date
    forma_pago: Literal[tuple(FormaPago.values)] | Literal[""] = ""  # type: ignore[valid-type]
    referencia: str = Field("", max_length=100)
    notas: str = Field("", max_length=1000)
    grupo: UUID | None = Field(None, description="Agrupa las filas del recibo; el mismo grupo no paga dos veces.")


@accion("compras.pagar_factura", permiso=PAGAR, efecto=Efecto.DINERO, entrada=PagarIn, modelo=FacturaProveedor,
        evento="compras.factura_pagada", servicio=servicios.pagar_factura)  # fmt: skip
def pagar_factura(usuario, factura: FacturaProveedor, datos: PagarIn):
    """Registra un pago al proveedor por esta factura con djangom.pagos. No paga más que el saldo ni una cancelada.
    Devuelve las filas del recibo."""
    return servicios.pagar_factura(
        factura, usuario, datos.monto, fecha=datos.fecha, forma_pago=datos.forma_pago, referencia=datos.referencia,
        notas=datos.notas, grupo=datos.grupo,
    )  # fmt: skip


class OrdenesIn(PeriodoIn, PaginaIn):
    q: str = Field("", max_length=120, description="Folio, proveedor o RFC.")
    estado: Literal[tuple(vistas.FILTRO_ESTADO)] | Literal[""] = ""  # type: ignore[valid-type]
    proveedor: int | None = None
    comprador: Literal["yo"] | int | None = None


@accion("compras.ordenes", permiso=VER, efecto=Efecto.LEE, entrada=OrdenesIn, version=2)
def listar_ordenes(usuario, datos: OrdenesIn):
    """El listado de órdenes de compra con sus filtros, de la más nueva a la más vieja, y la suma por moneda (sin las
    canceladas salvo que se pidan)."""
    g = _consulta({"q": datos.q, "estado": datos.estado, "proveedor": datos.proveedor, "comprador": datos.comprador,
                   **datos.parametros()})  # fmt: skip
    qs, filtros, periodo, aviso = vistas.filtrar_ordenes(usuario, g)
    filas, pagina = paginar(qs, datos)
    return {
        "filtros": filtros,
        "periodo": _periodo_json(periodo),
        "aviso": aviso,
        **pagina,
        "sumas": [
            {"moneda": t["moneda"], "total": t["total"], "ordenes": t["n"]}
            for t in vistas.totales_del_filtro(qs, filtros["estado"])
        ],  # fmt: skip
        "ordenes": [resumen_orden(o) for o in filas],
    }


class IdIn(Entrada):
    id: int


@accion("compras.orden", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=OrdenCompra)
def detalle_orden(usuario, orden: OrdenCompra, datos: IdIn):
    """Una orden con sus partidas (lo recibido y lo pendiente de cada una), recepciones, facturas con su saldo, lo que
    ya se puede hacer con ella y lo recibido valorizado. El historial de cambios es de djangom.auditoria."""
    partidas = list(orden.partidas.select_related("producto"))
    recibido = servicios.recibido_por_partida(orden)
    documento = servicios.valor_recibido(orden)
    lista_facturas = vistas.facturas_con_saldo(orden.facturas.select_related("proveedor").order_by("fecha", "pk"))
    recepciones = orden.recepciones.prefetch_related("partidas").order_by("numero")
    return {
        **resumen_orden(orden),
        "condicion": orden.condicion,
        "dias_credito": orden.dias_credito,
        "tipo_cambio": orden.tipo_cambio,
        "fecha_esperada": _momento(orden.fecha_esperada),
        "notas": orden.notas,
        "notas_internas": orden.notas_internas,
        "almacen": {"id": orden.almacen_id, "nombre": inventario.nombre_almacen(orden.almacen_id)},
        "proveedor_datos": documentos.datos_del_proveedor(orden),
        "subtotal": orden.subtotal,
        "descuento": orden.descuento,
        "traslados": orden.traslados,
        "retenciones": orden.retenciones,
        "enviada_el": _momento(orden.enviada_el),
        "recibida_el": _momento(orden.recibida_el),
        "cancelada_el": _momento(orden.cancelada_el),
        "motivo_cancelacion": orden.motivo_cancelacion,
        "partidas": [
            {
                "id": p.pk,
                "producto": p.producto_id,
                "codigo": p.codigo,
                "descripcion": p.descripcion,
                "unidad": p.unidad_texto,
                "cantidad": p.cantidad,
                "costo_unitario": p.costo_unitario,
                "descuento_porcentaje": p.descuento_porcentaje,
                "importe": p.importe,
                "total": p.total,
                "recibido": recibido.get(p.pk, CERO),
                "pendiente": p.cantidad - recibido.get(p.pk, CERO),
            }
            for p in partidas
        ],  # fmt: skip
        "valor_recibido": documento.total if documento is not None else None,
        "recepciones": [
            {
                "id": r.pk,
                "numero": r.numero,
                "fecha": r.fecha.isoformat(),
                "estado": r.estado,
                "vigente": r.estado == EstadoRecepcion.REGISTRADA,
                "notas": r.notas,
                "motivo_reversion": r.motivo_reversion,
                "partidas": [{"partida": pr.partida_id, "cantidad": pr.cantidad} for pr in r.partidas.all()],
            }
            for r in recepciones
        ],  # fmt: skip
        "facturas": [resumen_factura(f) for f in lista_facturas],
        "acciones": vistas.acciones_de(usuario, orden, bool(partidas)),
    }


class FacturasIn(PeriodoIn, PaginaIn):
    q: str = Field("", max_length=120, description="Serie, folio, UUID, proveedor o RFC.")
    estado: Literal[tuple(vistas_facturas.FILTRO_ESTADO)] | Literal["todas"] = "pendientes"  # type: ignore[valid-type]
    proveedor: int | None = None


@accion("compras.facturas", permiso=VER, efecto=Efecto.LEE, entrada=FacturasIn, version=2)
def listar_facturas(usuario, datos: FacturasIn):
    """Cuentas por pagar: las facturas de proveedor por vencimiento, con lo pagado, el saldo, los días vencida y la
    suma por moneda. Por defecto, las pendientes de pago."""
    g = _consulta({"q": datos.q, "estado": datos.estado, "proveedor": datos.proveedor, **datos.parametros()})
    qs, filtros, periodo, aviso = vistas_facturas.filtrar_facturas(usuario, g)
    pagina_qs, pagina = paginar(qs, datos)
    filas = vistas_facturas._con_vencimiento(vistas.facturas_con_saldo(pagina_qs))
    return {
        "filtros": filtros,
        "periodo": _periodo_json(periodo),
        "aviso": aviso,
        **pagina,
        "sumas": [
            {"moneda": s["moneda"], "total": s["total"], "saldo": s["saldo"], "facturas": s["n"]}
            for s in vistas_facturas._sumas(qs)
        ],  # fmt: skip
        "facturas": [{**resumen_factura(f), "dias_vencida": f.dias_vencida} for f in filas],
    }


@accion("compras.factura", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=FacturaProveedor)
def detalle_factura(usuario, factura: FacturaProveedor, datos: IdIn):
    """Una factura de proveedor con lo pagado, el saldo, sus órdenes, sus pagos, los conceptos de su CFDI y los avisos
    del alta. Los conceptos los escribió el proveedor."""
    from djangom.pagos.servicios import estado_de

    if factura.cfdi:
        contexto.contaminar()
    estado = estado_de(factura)
    saldo = CERO if factura.estado == EstadoFactura.CANCELADA else estado.saldo
    factura.pagado, factura.saldo = estado.pagado, saldo
    return {
        **resumen_factura(factura),
        "serie": factura.serie,
        "folio": factura.folio,
        "rfc_emisor": factura.rfc_emisor,
        "nombre_emisor": factura.nombre_emisor,
        "subtotal": factura.subtotal,
        "descuento": factura.descuento,
        "traslados": factura.traslados,
        "retenciones": factura.retenciones,
        "tipo_cambio": factura.tipo_cambio,
        "metodo_pago": factura.metodo_pago,
        "forma_pago": factura.forma_pago,
        "notas": factura.notas,
        "avisos": factura.avisos,
        "vencida": saldo > 0 and factura.vencimiento < timezone.localdate(),
        "cancelada_el": _momento(factura.cancelada_el),
        "motivo_cancelacion": factura.motivo_cancelacion,
        "ordenes": [
            resumen_orden(o)
            for o in permisos.visibles(usuario, factura.ordenes.select_related("proveedor", "comprador"))
        ],  # fmt: skip
        "pagos": [
            {
                "id": p.pk,
                "folio": p.folio,
                "fecha": p.fecha.isoformat(),
                "monto": p.monto,
                "moneda": p.moneda,
                "forma_pago": p.forma_pago,
                "referencia": p.referencia,
                "revierte": p.revierte_id,
            }
            for p in vistas.pagos_de([factura])
        ],  # fmt: skip
        "cfdi": factura.cfdi,
        "puede_pagar": permisos.puede(usuario, PAGAR) and factura.vigente and saldo > 0,
        "puede_cancelar": permisos.puede(usuario, EDITAR) and factura.vigente and not estado.pagado,
    }


class BuscarProductoIn(Entrada):
    q: str = Field(min_length=1, max_length=120, description="Código o nombre.")


@accion("compras.buscar_producto", permiso=EDITAR, efecto=Efecto.LEE, entrada=BuscarProductoIn)
def buscar_producto(usuario, datos: BuscarProductoIn):
    """Productos activos del catálogo con su costo de referencia (lo que propone la captura); el código exacto va
    primero. `mas` dice si hay más de los que caben."""
    resultados, mas = vistas.productos_con_costo(datos.q.strip())
    return {"resultados": resultados, "mas": mas}
