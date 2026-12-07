"""La factura del proveedor: alta (con su XML CFDI o capturada a mano), cancelación, pago y el reflejo de su saldo.

Lo que se le debe al proveedor es el `total` de la factura; lo pagado y el saldo salen solo de djangom.pagos (regla de
Chamba «pagos en una sola tabla»): la factura es un documento genérico de pagos (`documento_tipo`/`documento_id`), con
su fuente registrada en ready() (`fuente`). Pagarla es `pagos.registrar_pago_a_proveedor`; un reverso hecho desde
pagos también la mueve, porque `sincronizar_estado` corre con cada fila nueva de Pago que la toca (señal en apps).

Alta con XML: el CFDI manda sobre lo capturado (montos, UUID, fechas, moneda). Se rechaza si no es para la empresa
(DJANGOM["COMPRAS_RFC_EMPRESA"], o el RFC de VENTAS_EMISOR), si lo emitió otro RFC que el del proveedor, o si su UUID
ya está registrado en otra factura no cancelada, o vivo en otro módulo de la misma organización (`djangom.uuid_fiscal`). Lo que no cuadra sin ser imposible (el total contra lo recibido por facturar de las órdenes, con
tolerancia DJANGOM["COMPRAS_TOLERANCIA"], $1.00) queda en `avisos` y no detiene el alta: la mercancía puede llegar
después de la factura.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.apps import apps
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, router, transaction
from django.db.models import Case, F, When
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from djangom import uuid_fiscal
from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.documentos.pdf import emisor
from djangom.documentos.servicios import TOPE, decimal_de
from djangom.organizacion.activa import de_organizacion, organizacion_comun, para_alta
from djangom.sat import FormaPago, MetodoPago, Moneda, normalizar_rfc, rfc_valido
from djangom.texto import minuscula_inicial, oracion

from . import cfdi_recibido
from .models import Estado as EstadoOrden
from .models import EstadoFactura, FacturaProveedor, OrdenCompra

CERO = Decimal("0")
CENTAVO = Decimal("0.01")
CAMPOS_FACTURA = (
    "proveedor", "uuid", "serie", "folio", "fecha", "vencimiento", "subtotal", "descuento", "traslados", "retenciones",
    "total", "moneda", "tipo_cambio", "metodo_pago", "forma_pago", "notas",
)  # fmt: skip
MONTOS = ("subtotal", "descuento", "traslados", "retenciones", "total")


def _db() -> str:
    """La base de escritura del router: las transacciones y los candados de compras van ahí (como ventas y pagos)."""
    return router.db_for_write(OrdenCompra)


def rfc_empresa(organizacion=None) -> str:
    """El RFC de la empresa que recibe las facturas: el de su organización o, sin él, COMPRAS_RFC_EMPRESA o el del emisor
    de documentos."""
    return normalizar_rfc(getattr(organizacion, "rfc", "") or ajuste("COMPRAS_RFC_EMPRESA", "") or emisor()["rfc"])


def tolerancia() -> Decimal:
    return Decimal(str(ajuste("COMPRAS_TOLERANCIA", "1.00")))


def _monto(valor, campo: str) -> Decimal:
    try:
        numero = decimal_de(valor if valor not in (None, "") else "0", 2, "La cantidad", maximo=TOPE, miles=True)
    except ValidationError as error:
        raise ValidationError({campo: error.messages}) from None
    if numero < 0:
        raise ValidationError({campo: "Escribe una cantidad que no sea negativa."})
    return numero


def _de_cfdi(cfdi, datos: dict) -> dict:
    """Los datos de la factura con lo que dice el CFDI encima de lo capturado."""
    return {
        **datos, "uuid": cfdi.uuid, "serie": cfdi.serie[:25], "folio": cfdi.folio[:40], "fecha": cfdi.fecha,
        "subtotal": cfdi.subtotal, "descuento": cfdi.descuento, "traslados": cfdi.total_traslados,
        "retenciones": cfdi.total_retenciones, "total": cfdi.total, "moneda": cfdi.moneda,
        "tipo_cambio": cfdi.tipo_cambio, "metodo_pago": cfdi.metodo_pago, "forma_pago": cfdi.forma_pago,
    }  # fmt: skip


def _proveedor_del_cfdi(cfdi, proveedor, avisos: list[str], organizacion=None):
    """El proveedor elegido (revisado contra el emisor) o, sin elegir, el contacto proveedor activo con ese RFC."""
    if not rfc_valido(cfdi.emisor_rfc):
        raise ValidationError({"xml": f"El RFC del emisor ({cfdi.emisor_rfc}) no tiene la forma del SAT."})
    receptor = rfc_empresa(organizacion)
    if receptor and cfdi.receptor_rfc != receptor:
        raise ValidationError(
            {"xml": f"El CFDI se emitió a {cfdi.receptor_rfc}, no al RFC de la empresa ({receptor})."}
        )
    if not receptor:
        avisos.append("No está configurado el RFC de la empresa (COMPRAS_RFC_EMPRESA): no se revisó el receptor.")
    if proveedor is None:
        # El RFC es único en contactos salvo los genéricos (XAXX/XEXX): con más de uno no se adivina cuál.
        candidatos = list(
            Contacto.objects.filter(es_proveedor=True, activo=True, rfc__iexact=cfdi.emisor_rfc).order_by("pk")[:2]
        )
        if len(candidatos) > 1:
            raise ValidationError(
                {"proveedor": f"Hay más de un proveedor activo con RFC {cfdi.emisor_rfc}: elige de quién es."}
            )
        proveedor = candidatos[0] if candidatos else None
        if proveedor is None:
            nombre = f" ({cfdi.emisor_nombre})" if cfdi.emisor_nombre else ""
            raise ValidationError(
                {"proveedor": f"No hay un proveedor activo con RFC {cfdi.emisor_rfc}{nombre}: dalo de alta o elígelo."}
            )
        return proveedor
    propio = normalizar_rfc(proveedor.rfc)
    if not propio:
        avisos.append(f"{proveedor.nombre} no tiene RFC en su ficha: el CFDI lo emitió {cfdi.emisor_rfc}.")
    elif propio != cfdi.emisor_rfc:
        raise ValidationError({"xml": f"El CFDI lo emitió {cfdi.emisor_rfc} y {proveedor.nombre} tiene RFC {propio}."})
    return proveedor


def _revisar(datos: dict, ordenes: list, *, con_xml: bool) -> dict:
    """Valida y completa los datos de la factura (ValidationError por campo)."""
    errores = {}
    proveedor = datos.get("proveedor")
    if proveedor is None:
        errores["proveedor"] = "Elige el proveedor."
    elif not (proveedor.activo and proveedor.es_proveedor):
        errores["proveedor"] = f"«{proveedor}» no está activo como proveedor."
    for campo in MONTOS:
        try:
            datos[campo] = _monto(datos.get(campo), campo)
        except ValidationError as error:
            errores.update(error.message_dict)
    if not errores.get("total") and datos["total"] <= 0:
        errores["total"] = "El total tiene que ser mayor que cero."
    if not con_xml and not any(c in errores for c in MONTOS):
        if not datos["subtotal"]:
            datos["subtotal"] = datos["total"] - datos["traslados"] + datos["retenciones"] + datos["descuento"]
        esperado = datos["subtotal"] - datos["descuento"] + datos["traslados"] - datos["retenciones"]
        if abs(esperado - datos["total"]) > CENTAVO:
            errores["total"] = f"Subtotal menos descuento más impuestos da ${esperado:,.2f}, no ${datos['total']:,.2f}."
    datos["uuid"] = (datos.get("uuid") or "").strip().upper()
    if datos["uuid"] and not cfdi_recibido.UUID.fullmatch(datos["uuid"]):
        errores["uuid"] = "El UUID tiene la forma 8-4-4-4-12 (letras A-F y números)."
    if datos.get("moneda") not in Moneda.values:
        errores["moneda"] = "Elige una moneda del catálogo."
    elif datos["moneda"] == Moneda.MXN:
        datos["tipo_cambio"] = Decimal("1")
    elif not datos.get("tipo_cambio"):
        errores["tipo_cambio"] = f"Escribe el tipo de cambio de {datos['moneda']} a pesos."
    else:
        try:
            datos["tipo_cambio"] = decimal_de(
                datos["tipo_cambio"], 6, "El tipo de cambio", maximo=cfdi_recibido.TOPE_TIPO_CAMBIO
            )
        except ValidationError as error:
            errores["tipo_cambio"] = error.messages
        else:
            if datos["tipo_cambio"] <= 0:
                errores["tipo_cambio"] = f"Escribe el tipo de cambio de {datos['moneda']} a pesos."
    if datos.get("metodo_pago") and datos["metodo_pago"] not in MetodoPago.values:
        errores["metodo_pago"] = "Elige un método de pago del catálogo del SAT."
    if datos.get("forma_pago") and datos["forma_pago"] not in FormaPago.values:
        errores["forma_pago"] = "Elige una forma de pago del catálogo del SAT."
    fecha = datos.get("fecha")
    if not isinstance(fecha, date):
        errores["fecha"] = "Escribe la fecha de la factura."
    elif fecha > timezone.localdate():
        errores["fecha"] = "La factura no puede ser de una fecha futura."
    else:
        if not datos.get("vencimiento"):
            dias = ordenes[0].dias_credito if ordenes else 0
            datos["vencimiento"] = fecha + timedelta(days=dias)
        if datos["vencimiento"] < fecha:
            errores["vencimiento"] = "No puede vencer antes de su fecha."
    for orden in ordenes:
        if proveedor is not None and orden.proveedor_id != proveedor.pk:
            errores["ordenes"] = f"La orden {orden.folio} es de otro proveedor."
        elif orden.estado not in EstadoOrden.comprometidas():
            errores["ordenes"] = f"La orden {orden.folio} está {orden.get_estado_display().lower()}."
        elif orden.moneda != datos.get("moneda"):
            errores["ordenes"] = f"La orden {orden.folio} es en {orden.moneda} y la factura en {datos.get('moneda')}."
    if errores:
        raise ValidationError(errores)
    return datos


def por_facturar(ordenes, sin=None) -> Decimal:
    """Lo recibido de las órdenes (su valor con impuestos, djangom.impuestos) menos lo que ya tienen facturado en otras
    facturas vigentes: lo que una factura nueva de esas órdenes debería sumar."""
    from .servicios import valor_recibido

    recibido = CERO
    for orden in ordenes:
        documento = valor_recibido(orden)
        recibido += documento.total if documento is not None else CERO
    otras = FacturaProveedor.objects.filter(ordenes__in=ordenes).exclude(estado=EstadoFactura.CANCELADA).distinct()
    if sin is not None:
        otras = otras.exclude(pk=sin.pk)
    return recibido - sum((f.total for f in otras), CERO)


def _comparar(total: Decimal, ordenes: list, avisos: list[str]) -> None:
    if not ordenes:
        return
    esperado = por_facturar(ordenes)
    diferencia = total - esperado
    if abs(diferencia) > tolerancia():
        folios = ", ".join(o.folio for o in ordenes)
        sentido = "más" if diferencia > 0 else "menos"
        avisos.append(
            f"El total (${total:,.2f}) no cuadra con lo recibido por facturar de {folios} (${esperado:,.2f}): "
            f"${abs(diferencia):,.2f} de {sentido}."
        )


def _adjuntar(factura, xml, pdf, datos_xml: bytes | None, usuario) -> None:
    """El XML y el PDF de la factura como adjuntos (djangom.adjuntos, si está instalado). El proyecto debe aceptar la
    extensión «xml» en ADJUNTOS_EXTENSIONES; si no, el alta falla con el motivo."""
    if not apps.is_installed("djangom.adjuntos"):
        return
    from djangom.adjuntos.servicios import ArchivoRechazado, subir

    archivos = []
    if datos_xml is not None:
        nombre = getattr(xml, "name", "") or f"{factura.uuid or factura.numero}.xml"
        archivos.append(("xml", ContentFile(datos_xml, name=nombre), "XML del CFDI"))
    if pdf is not None:
        archivos.append(("pdf", pdf, "PDF de la factura"))
    for campo, archivo, descripcion in archivos:
        try:
            subir(factura, archivo, usuario, descripcion=descripcion)
        except ArchivoRechazado as error:
            raise ValidationError({campo: error.messages[0]}) from None


def registrar_factura(usuario, datos: dict, *, ordenes=(), xml=None, pdf=None) -> FacturaProveedor:
    """Da de alta la factura de un proveedor. `datos`: llaves de CAMPOS_FACTURA (con XML basta el proveedor, o ni eso:
    se busca por el RFC del emisor; el vencimiento, si no se da, es la fecha más los días de crédito de la primera
    orden). `ordenes`: las órdenes de compra que factura. `xml` y `pdf`: archivos (o bytes, el XML).
    Devuelve la factura; sus `avisos` dicen lo que no cuadró sin impedir el alta."""
    datos = {c: v for c, v in datos.items() if c in CAMPOS_FACTURA}
    ordenes = list(ordenes)
    organizacion = organizacion_comun(ordenes) or para_alta(usuario)
    avisos: list[str] = []
    datos_xml = None
    if xml is not None:
        datos_xml = cfdi_recibido._bytes(xml)
        cfdi = cfdi_recibido.leer(datos_xml)
        datos = _de_cfdi(cfdi, datos)
        datos["proveedor"] = _proveedor_del_cfdi(cfdi, datos.get("proveedor"), avisos, organizacion)
        avisos.extend(cfdi.avisos)
    datos.setdefault("moneda", Moneda.MXN)
    datos = _revisar(datos, ordenes, con_xml=xml is not None)
    with transaction.atomic(using=_db()):
        uuid_fiscal.exigir_libre(datos["uuid"], organizacion, modulo="compras", using=_db())
        if datos["uuid"]:
            vivas = FacturaProveedor.objects.exclude(estado=EstadoFactura.CANCELADA)
            ya = vivas.select_for_update().filter(uuid=datos["uuid"]).first()
            if ya is not None:
                # De otra organización no se dice cuál es: el título lleva su folio.
                propia = ya.organizacion_id in (None, getattr(organizacion, "pk", organizacion))
                donde = f" ({ya.titulo})" if propia else " en otra organización"
                raise ValidationError({"uuid": f"El CFDI {datos['uuid']} ya está registrado{donde}."})
        _comparar(datos["total"], ordenes, avisos)
        factura = FacturaProveedor(**datos, creado_por=usuario, avisos=avisos, organizacion=organizacion)
        if xml is not None:
            factura.rfc_emisor, factura.nombre_emisor = cfdi.emisor_rfc, cfdi.emisor_nombre[:300]
            factura.cfdi = cfdi.resumen()
        else:
            factura.rfc_emisor = normalizar_rfc(datos["proveedor"].rfc)
            factura.nombre_emisor = datos["proveedor"].razon_social or datos["proveedor"].nombre
        try:
            with transaction.atomic(using=_db()):
                factura.save()
        except IntegrityError:
            raise ValidationError({"uuid": f"El CFDI {datos['uuid']} ya está registrado."}) from None
        factura.ordenes.set(ordenes)
        registrar(
            factura, usuario, Evento.CREADO, nota=oracion(f"{factura.titulo} de {factura.proveedor}"),
            datos={"total": str(factura.total), "uuid": factura.uuid, "avisos": avisos},
        )  # fmt: skip
        for orden in ordenes:
            registrar(orden, usuario, Evento.NOTA, nota=f"Se registró la {minuscula_inicial(factura.titulo)}.",
                      datos={"factura": factura.pk})  # fmt: skip
        _adjuntar(factura, xml, pdf, datos_xml, usuario)
    return factura


def cancelar_factura(factura: FacturaProveedor, usuario, motivo: str) -> FacturaProveedor:
    """La factura deja de deberse (el proveedor la canceló o se registró por error). Con pagos vivos no se puede:
    primero se revierten en pagos."""
    from djangom.pagos.servicios import estado_de

    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError({"motivo": "Escribe el motivo de la cancelación."})
    with transaction.atomic(using=_db()):
        factura = FacturaProveedor.objects.select_for_update().get(pk=factura.pk)
        if factura.estado == EstadoFactura.CANCELADA:
            raise ValidationError("Ya estaba cancelada.")
        if estado_de(factura).pagado:
            raise ValidationError("Tiene pagos: revísalos y reviértelos en pagos antes de cancelarla.")
        antes = foto(factura, ["estado"])
        factura.estado, factura.cancelada_el, factura.motivo_cancelacion = (
            EstadoFactura.CANCELADA,
            timezone.now(),
            motivo,
        )
        factura.save(update_fields=["estado", "cancelada_el", "motivo_cancelacion", "actualizado"])
        registrar(factura, usuario, Evento.ESTADO, cambios_entre(antes, factura, ["estado"]), motivo, estado="estado")
    return factura


def pagar_factura(factura: FacturaProveedor, usuario, monto, *, fecha=None, forma_pago: str = "", referencia: str = "",
                  notas: str = "", grupo=None) -> list:  # fmt: skip
    """Registra un pago al proveedor por esta factura con djangom.pagos (una fila en su única tabla). No paga más que
    el saldo ni una factura cancelada; el estado de la factura se mueve solo (sincronizar_estado). Devuelve las filas
    del recibo de pagos."""
    from djangom.pagos.servicios import registrar_pago_a_proveedor

    if factura.estado == EstadoFactura.CANCELADA:
        raise ValidationError("La factura está cancelada: no se paga.")
    return registrar_pago_a_proveedor(
        factura.proveedor, monto, documentos=[(factura, monto)], forma_pago=forma_pago, fecha=fecha,
        referencia=referencia, notas=notas, usuario=usuario, moneda=factura.moneda, tipo_cambio=factura.tipo_cambio,
        grupo=grupo,
    )  # fmt: skip


def estado_por_saldo(factura: FacturaProveedor) -> str:
    """Por pagar, pagada en parte o pagada según su saldo en djangom.pagos (la cancelada se queda cancelada)."""
    from djangom.pagos.servicios import estado_de

    if factura.estado == EstadoFactura.CANCELADA:
        return EstadoFactura.CANCELADA
    estado = estado_de(factura)
    if estado.saldo <= 0:
        return EstadoFactura.PAGADA
    return EstadoFactura.PAGADA_PARCIAL if estado.pagado > 0 else EstadoFactura.POR_PAGAR


def sincronizar_estado(factura: FacturaProveedor) -> FacturaProveedor:
    """Pone en `estado` lo que dice su saldo. Lo llama la señal de cada fila nueva de Pago de la factura, dentro de la
    transacción del pago: un pago o un reverso hecho desde pagos también la mueve."""
    nuevo = estado_por_saldo(factura)
    if nuevo != factura.estado:
        FacturaProveedor.objects.filter(pk=factura.pk).update(estado=nuevo, actualizado=timezone.now())
        factura.estado = nuevo
    return factura


def _url(factura) -> str:
    try:
        return reverse("djangom_compras:factura", args=[factura.pk])
    except NoReverseMatch:
        return ""


def _local(momento):
    return None if momento is None else timezone.localdate(momento)


def fuente():
    """La fuente de djangom.pagos para las facturas de proveedor: lo que se le debe a quién y desde cuándo."""
    from djangom.pagos.fuentes import Fuente, cancelado_el_sql
    from djangom.pagos.models import Direccion

    return Fuente(
        modelo=FacturaProveedor,
        direccion=Direccion.PAGO,
        contacto="proveedor",
        abiertos=lambda qs: qs,
        fecha=lambda f: f.fecha,
        cancelado=lambda f: _local(f.cancelada_el) if f.estado == EstadoFactura.CANCELADA else None,
        dias_credito=lambda f: max((f.vencimiento - f.fecha).days, 0),
        titulo=lambda f: f.titulo,
        url=_url,
        busqueda=("busqueda", "proveedor__busqueda_fiscal"),  # sin correo ni razón social (consejo 2026-10-31)
        fecha_sql=F("fecha"),
        cancelado_sql=cancelado_el_sql(EstadoFactura.CANCELADA),
        vence_sql=Case(When(vencimiento__lt=F("fecha"), then=F("fecha")), default=F("vencimiento")),
    )


def al_registrar_pago(sender, instance, created, **kwargs) -> None:
    """Receptor de post_save de Pago (conectado en apps.ready): si la fila es de una factura de proveedor, su estado
    se pone al día en la misma transacción."""
    if not created or instance.documento_tipo_id is None:
        return
    from django.contrib.contenttypes.models import ContentType

    if instance.documento_tipo_id != ContentType.objects.get_for_model(FacturaProveedor).pk:
        return
    factura = FacturaProveedor.objects.filter(pk=instance.documento_id).first()
    if factura is not None:
        sincronizar_estado(factura)


def ordenes_abiertas_de(proveedor):
    """Las órdenes del proveedor que se pueden facturar: enviadas o con algo recibido."""
    return de_organizacion(OrdenCompra.objects.filter(proveedor=proveedor, estado__in=EstadoOrden.comprometidas()))
