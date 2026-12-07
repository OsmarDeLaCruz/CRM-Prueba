"""Escritura de gastos y categorías: cada función valida, guarda y deja bitácora en una transacción.

Una regla de negocio es un ValidationError, por campo cuando se puede. Las vistas y los agentes entran por `acciones.py`; un
CRM puede llamar aquí directo.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, router, transaction
from django.utils import timezone

from djangom import permisos, uuid_fiscal
from djangom.adjuntos import servicios as adjuntos
from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.compras import cfdi_recibido
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.documentos.pdf import emisor
from djangom.documentos.servicios import TOPE, folio
from djangom.formato import decimal_de
from djangom.impuestos import ConfiguracionFiscal, ErrorImpuestos
from djangom.organizacion.activa import para_alta
from djangom.pagos import servicios as pagos
from djangom.sat import Moneda, normalizar_rfc

from . import calculo
from .apps import MODULO
from .models import TRANSICIONES, CategoriaGasto, Estado, FormaPagoGasto, Gasto

ESTADO = "estado"
ADMINISTRAR = f"{MODULO}.administrar"
FISCAL_DEFECTO = {"objeto_impuesto": "02", "iva": "16"}
DESCRIPCION_XML = "XML del CFDI"
MAXIMO_MONTO = Decimal("999999999999.99")  # lo que cabe en max_digits=14, decimal_places=2
CAMPOS = ("categoria", "proveedor", "concepto", "fecha", "moneda", "tipo_cambio", "importe", "incluye_impuestos", "fiscal",
          "forma_pago", "uuid", "notas", "extra")  # fmt: skip
CAMPOS_DEL_CFDI = ("fecha", "moneda", "tipo_cambio", "importe", "incluye_impuestos", "fiscal", "uuid")
CAMPOS_CATEGORIA = ("nombre", "tope", "exige_comprobante", "fiscal", "activo", "orden", "extra")
CAMPOS_MONTOS = ("subtotal", "descuento", "traslados", "retenciones", "total", "total_mxn")


def _db() -> str:
    return router.db_for_write(Gasto)


def _bloqueado(gasto: Gasto) -> Gasto:
    return Gasto.objects.select_for_update().get(pk=gasto.pk)


def _exigir_transicion(gasto: Gasto, destino: str) -> None:
    if destino not in TRANSICIONES[Estado(gasto.estado)]:
        raise ValidationError(
            {ESTADO: f"Un gasto {gasto.get_estado_display().lower()} no pasa a {Estado(destino).label.lower()}."}
        )


def _exigir_suyo(gasto: Gasto, usuario) -> None:
    """Quien aprueba no debe poder retocar lo que va a aprobar: el borrador lo mueve solo quien lo hizo o lo capturó."""
    if usuario is None or usuario.pk not in (gasto.hecho_por_id, gasto.creado_por_id):
        raise ValidationError("Solo quien hizo el gasto o quien lo capturó puede cambiarlo.")


def _exigir_otro(gasto: Gasto, usuario) -> None:
    """Capturar por otro y luego aprobarlo también sería aprobarse a sí mismo."""
    if usuario is None or usuario.pk in (gasto.hecho_por_id, gasto.creado_por_id):
        raise ValidationError("Quien aprueba no puede ser quien hizo o capturó el gasto.")


def _mover(gasto: Gasto, usuario, destino: str, campos: dict, nota: str = "") -> Gasto:
    """Cambia de estado con sus `campos`, sobre la fila ya bloqueada, y deja la bitácora."""
    antes = foto(gasto, [ESTADO])
    gasto.estado = destino
    for campo, valor in campos.items():
        setattr(gasto, campo, valor)
    gasto.save(update_fields=[ESTADO, *campos, "actualizado"])
    registrar(gasto, usuario, Evento.ESTADO, cambios_entre(antes, gasto, [ESTADO]), nota, estado=ESTADO)
    return gasto


def _texto_requerido(valor, campo: str, mensaje: str) -> str:
    texto = (valor or "").strip()
    if not texto:
        raise ValidationError({campo: mensaje})
    return texto


def _fiscal_en_json(fiscal):
    """El dict de djangom.impuestos admite Decimal; un JSONField, no."""
    if not isinstance(fiscal, dict):
        return fiscal
    return {k: str(v) if isinstance(v, Decimal) else v for k, v in fiscal.items()}


def _rfc_empresa(organizacion) -> str:
    return normalizar_rfc(
        getattr(organizacion, "rfc", "") or ajuste("GASTOS_RFC_EMPRESA", "") or ajuste("COMPRAS_RFC_EMPRESA", "")
        or emisor()["rfc"]
    )  # fmt: skip


def _proveedor_del_cfdi(cfdi, proveedor, usuario, avisos: list[str]):
    """El elegido, revisado contra el emisor, o el proveedor visible con ese RFC. Sin proveedor no es error: es opcional."""
    if proveedor is None:
        candidatos = Contacto.objects.filter(es_proveedor=True, activo=True, rfc__iexact=cfdi.emisor_rfc)
        if usuario is not None:
            candidatos = permisos.visibles(usuario, candidatos)
        # El RFC se repite en los genéricos (XAXX/XEXX): con más de uno no se adivina.
        elegibles = list(candidatos.order_by("pk")[:2])
        return elegibles[0] if len(elegibles) == 1 else None
    propio = normalizar_rfc(proveedor.rfc)
    if not propio:
        avisos.append(f"{proveedor.nombre} no tiene RFC en su ficha: el CFDI lo emitió {cfdi.emisor_rfc}.")
    elif propio != cfdi.emisor_rfc:
        raise ValidationError({"xml": f"El CFDI lo emitió {cfdi.emisor_rfc} y {proveedor.nombre} tiene RFC {propio}."})
    return proveedor


def _tomar_xml(gasto: Gasto, xml, usuario):
    """Lee el CFDI y lo pone encima de lo capturado. No guarda nada: un XML malicioso o ajeno sale de aquí como error."""
    try:
        cfdi = cfdi_recibido.leer(xml)
    except cfdi_recibido.CfdiInvalido as error:
        raise ValidationError({"xml": error.messages}) from None
    avisos: list[str] = []
    receptor = _rfc_empresa(gasto.organizacion)
    if not receptor:
        avisos.append("No está configurado el RFC de la empresa: no se revisó el receptor del CFDI.")
    elif cfdi.receptor_rfc != receptor:
        raise ValidationError({"xml": f"El CFDI se emitió a {cfdi.receptor_rfc}, no al RFC de la empresa ({receptor})."})
    gasto.proveedor = _proveedor_del_cfdi(cfdi, gasto.proveedor if gasto.proveedor_id else None, usuario, avisos)
    gasto.cfdi = cfdi.resumen()
    gasto.uuid, gasto.fecha, gasto.moneda, gasto.tipo_cambio = cfdi.uuid, cfdi.fecha, cfdi.moneda, cfdi.tipo_cambio
    gasto.importe, gasto.incluye_impuestos, gasto.fiscal = cfdi.total, True, {}
    gasto.concepto = (gasto.concepto or "").strip() or cfdi.emisor_nombre[:200] or cfdi.emisor_rfc
    gasto.avisos = [*avisos, *cfdi.avisos]
    return cfdi


def _revisar_tipo_cambio(gasto: Gasto, errores: dict) -> None:
    """Como en ventas: en pesos vale 1 y en otra moneda hay que escribirlo."""
    if gasto.moneda not in Moneda.values:
        errores["moneda"] = "Elige una moneda del catálogo."
    elif gasto.moneda == Moneda.MXN:
        gasto.tipo_cambio = Decimal("1")
    else:
        try:
            valor = decimal_de(gasto.tipo_cambio, 6, "El tipo de cambio", maximo=cfdi_recibido.TOPE_TIPO_CAMBIO)
        except ValidationError:
            valor = None
        if valor is None or valor <= 0 or valor == 1:
            errores["tipo_cambio"] = f"Escribe el tipo de cambio de {gasto.moneda} a pesos."
        else:
            gasto.tipo_cambio = valor


def _revisar_categoria(gasto: Gasto, errores: dict) -> None:
    categoria = gasto.categoria if gasto.categoria_id else None
    if categoria is None:
        errores["categoria"] = "Elige la categoría."
    elif not categoria.activo:
        errores["categoria"] = f"La categoría «{categoria}» está inactiva."
    elif categoria.organizacion_id not in (None, gasto.organizacion_id):
        errores["categoria"] = f"La categoría «{categoria}» es de otra organización."


def _poner_montos(gasto: Gasto, importes, errores: dict) -> None:
    if importes.total_mxn > MAXIMO_MONTO:
        errores["tipo_cambio"] = "El total en pesos es demasiado grande."
        return
    for campo in CAMPOS_MONTOS:
        setattr(gasto, campo, getattr(importes, campo))


def _calcular(gasto: Gasto, errores: dict) -> None:
    """Los montos, de lo capturado. Un error de captura se queda en `errores` para decirlos todos juntos."""
    try:
        gasto.importe = decimal_de(gasto.importe, 2, "El importe", maximo=TOPE)
    except ValidationError:
        errores["importe"] = "Escribe el importe."
        return
    if gasto.importe <= 0:
        errores["importe"] = "El importe tiene que ser mayor que cero."
    if errores:
        return
    fiscal = gasto.fiscal or gasto.categoria.fiscal or ajuste("GASTOS_FISCAL", FISCAL_DEFECTO)
    try:
        importes = calculo.calcular_importes(
            gasto.importe, fiscal, incluye_impuestos=gasto.incluye_impuestos, moneda=gasto.moneda,
            tipo_cambio=gasto.tipo_cambio, redondeo=ajuste("GASTOS_REDONDEO", "partida"),
        )  # fmt: skip
    except ErrorImpuestos as error:
        errores["fiscal"] = str(error)
        return
    _poner_montos(gasto, importes, errores)


def _revisar(gasto: Gasto, cfdi=None) -> None:
    """Valida y completa el gasto, sin guardarlo. Con `cfdi` los montos son los suyos; uno leído antes conserva los que hay."""
    errores = {}
    _revisar_categoria(gasto, errores)
    gasto.concepto = (gasto.concepto or "").strip()
    if not gasto.concepto:
        errores["concepto"] = "Escribe el concepto."
    if not isinstance(gasto.fecha, date):
        errores["fecha"] = "Escribe la fecha del gasto."
    elif gasto.fecha > timezone.localdate():
        errores["fecha"] = "El gasto no puede ser de una fecha futura."
    if gasto.forma_pago not in FormaPagoGasto.values:
        errores["forma_pago"] = "Elige quién puso el dinero: el empleado o la empresa."
    if gasto.proveedor_id and not (gasto.proveedor.activo and gasto.proveedor.es_proveedor):
        errores["proveedor"] = f"«{gasto.proveedor}» no está activo como proveedor."
    gasto.uuid = (gasto.uuid or "").strip().upper()
    if gasto.uuid and not cfdi_recibido.UUID.fullmatch(gasto.uuid):
        errores["uuid"] = "El UUID tiene la forma 8-4-4-4-12 (letras A-F y números)."
    if not isinstance(gasto.extra, dict):
        errores["extra"] = "`extra` es un objeto."
    gasto.fiscal = _fiscal_en_json(gasto.fiscal)
    _revisar_tipo_cambio(gasto, errores)
    if cfdi is not None:
        _poner_montos(gasto, calculo.de_cfdi(cfdi), errores)
    elif not gasto.cfdi:
        _calcular(gasto, errores)
    if errores:
        raise ValidationError(errores)


def _guardar(gasto: Gasto, uuid_anterior: str = "") -> None:
    """Con el UUID en la base no se cuenta el folio del otro gasto: puede ser de otra organización o de otra persona. Contra
    otros módulos solo se revisa un UUID nuevo, para que un repetido de antes de esa regla se pueda seguir editando."""
    repetido = ValidationError({"uuid": f"El CFDI {gasto.uuid} ya está registrado en otro gasto."})
    if gasto.uuid != uuid_fiscal.normalizar(uuid_anterior):
        uuid_fiscal.exigir_libre(gasto.uuid, gasto.organizacion_id, modulo=MODULO, using=_db())
    if gasto.uuid:
        iguales = Gasto.objects.select_for_update().filter(uuid=gasto.uuid).exclude(estado=Estado.CANCELADO)
        if iguales.exclude(pk=gasto.pk).exists():
            raise repetido
    try:
        with transaction.atomic(using=_db()):
            gasto.save()
    except IntegrityError:
        raise repetido from None


def _adjuntar_xml(gasto: Gasto, xml, usuario) -> None:
    """El XML queda como comprobante. El proyecto debe aceptar «xml» en ADJUNTOS_EXTENSIONES; si no, falla con el motivo."""
    archivo = xml if hasattr(xml, "read") else ContentFile(xml, name=f"{gasto.uuid}.xml")
    for anterior in adjuntos.adjuntos_de(gasto).filter(descripcion=DESCRIPCION_XML):
        adjuntos.archivar(anterior, usuario, "Se reemplazó el XML.")
    try:
        adjuntos.subir(gasto, archivo, usuario, descripcion=DESCRIPCION_XML)
    except adjuntos.ArchivoRechazado as error:
        raise ValidationError({"xml": error.messages[0]}) from None


def crear(usuario, datos: dict, *, hecho_por=None, xml=None) -> Gasto:
    """Un borrador, de `usuario` o de `hecho_por` si quien captura administra. `datos`: llaves de CAMPOS. `xml`: un archivo o
    bytes; su CFDI manda sobre lo capturado. Los `avisos` del gasto dicen lo que no cuadró sin impedir el alta."""
    desconocidos = set(datos) - set(CAMPOS)
    if desconocidos:
        raise ValueError(f"Campos desconocidos: {sorted(desconocidos)}.")
    hecho_por = hecho_por or usuario
    if hecho_por is None:
        raise ValidationError({"hecho_por": "Di quién hizo el gasto."})
    if usuario is not None and hecho_por.pk != usuario.pk and not permisos.puede(usuario, ADMINISTRAR):
        raise ValidationError({"hecho_por": "Solo quien administra gastos captura los de otra persona."})
    gasto = Gasto(hecho_por=hecho_por, creado_por=usuario, organizacion=para_alta(usuario))
    for campo, valor in datos.items():
        setattr(gasto, campo, valor)
    cfdi = _tomar_xml(gasto, xml, usuario) if xml is not None else None
    _revisar(gasto, cfdi)
    with transaction.atomic(using=_db()):
        gasto.folio = folio("GASTOS_SERIE", "gastos", "GASTOS_PREFIJO", "GTO-", gasto.fecha, gasto.organizacion)
        gasto.clean_fields()
        _guardar(gasto)
        registrar(gasto, usuario, Evento.CREADO, datos={"total": str(gasto.total), "uuid": gasto.uuid}, estado=ESTADO)
        if xml is not None:
            _adjuntar_xml(gasto, xml, usuario)
    return gasto


def editar(gasto: Gasto, usuario, datos: dict, *, xml=None) -> Gasto:
    """Cambia lo que venga en `datos`, solo en borrador. Un gasto que salió de un CFDI ignora los CAMPOS_DEL_CFDI: para
    cambiarlos se manda otro `xml`."""
    desconocidos = set(datos) - set(CAMPOS)
    if desconocidos:
        raise ValueError(f"Campos desconocidos: {sorted(desconocidos)}.")
    with transaction.atomic(using=_db()):
        gasto = _bloqueado(gasto)
        _exigir_suyo(gasto, usuario)
        if not gasto.editable:
            raise ValidationError("Solo se edita un gasto en borrador.")
        vigilados = [*CAMPOS, *CAMPOS_MONTOS]
        antes = foto(gasto, vigilados)
        uuid_anterior = gasto.uuid
        for campo, valor in datos.items():
            if not (gasto.cfdi and campo in CAMPOS_DEL_CFDI):
                setattr(gasto, campo, valor)
        cfdi = _tomar_xml(gasto, xml, usuario) if xml is not None else None
        _revisar(gasto, cfdi)
        gasto.clean_fields()
        _guardar(gasto, uuid_anterior)
        registrar(gasto, usuario, Evento.CAMPO, cambios_entre(antes, gasto, vigilados))
        if xml is not None:
            _adjuntar_xml(gasto, xml, usuario)
    return gasto


def adjuntar_comprobante(gasto: Gasto, usuario, archivo, descripcion: str = ""):
    """Un archivo más de comprobante (ticket, foto, PDF), solo en borrador. ArchivoRechazado si no pasa la revisión."""
    with transaction.atomic(using=_db()):
        gasto = _bloqueado(gasto)
        _exigir_suyo(gasto, usuario)
        if not gasto.editable:
            raise ValidationError("Solo un gasto en borrador acepta comprobantes.")
        return adjuntos.subir(gasto, archivo, usuario, descripcion=descripcion)


def quitar_comprobante(gasto: Gasto, usuario, adjunto, nota: str = ""):
    """Lo archiva, sin borrarlo, solo en borrador. Quitar el XML no quita sus datos: para eso, otro XML o cancelar."""
    with transaction.atomic(using=_db()):
        gasto = _bloqueado(gasto)
        _exigir_suyo(gasto, usuario)
        if not gasto.editable:
            raise ValidationError("Solo un gasto en borrador deja quitar comprobantes.")
        return adjuntos.archivar(adjunto, usuario, nota)


def enviar(gasto: Gasto, usuario) -> Gasto:
    """Borrador → enviado: queda congelado. Aquí se revisan el tope y el comprobante de su categoría."""
    with transaction.atomic(using=_db()):
        gasto = _bloqueado(gasto)
        _exigir_suyo(gasto, usuario)
        _exigir_transicion(gasto, Estado.ENVIADO)
        categoria = gasto.categoria
        if categoria.tope is not None and gasto.total_mxn > categoria.tope:
            raise ValidationError(
                {"total": f"El gasto (${gasto.total_mxn:,.2f}) rebasa el tope de {categoria} (${categoria.tope:,.2f})."}
            )
        if categoria.exige_comprobante and not adjuntos.adjuntos_de(gasto).exists():
            raise ValidationError({"comprobante": f"La categoría {categoria} exige comprobante: adjúntalo antes de enviar."})
        return _mover(gasto, usuario, Estado.ENVIADO, {"enviado_el": timezone.now()})


def aprobar(gasto: Gasto, usuario, nota: str = "") -> Gasto:
    """Enviado → aprobado. Quien lo hizo o lo capturó no lo aprueba."""
    with transaction.atomic(using=_db()):
        gasto = _bloqueado(gasto)
        _exigir_otro(gasto, usuario)
        _exigir_transicion(gasto, Estado.APROBADO)
        return _mover(gasto, usuario, Estado.APROBADO, {"revisado_por": usuario, "revisado_el": timezone.now()}, nota)


def rechazar(gasto: Gasto, usuario, motivo: str) -> Gasto:
    """Enviado → rechazado, con motivo. Quien lo hizo vuelve a borrador con `corregir` o lo cancela."""
    motivo = _texto_requerido(motivo, "motivo", "Escribe el motivo del rechazo.")
    with transaction.atomic(using=_db()):
        gasto = _bloqueado(gasto)
        _exigir_otro(gasto, usuario)
        _exigir_transicion(gasto, Estado.RECHAZADO)
        campos = {"revisado_por": usuario, "revisado_el": timezone.now(), "motivo_rechazo": motivo}
        return _mover(gasto, usuario, Estado.RECHAZADO, campos, motivo)


def corregir(gasto: Gasto, usuario) -> Gasto:
    """Rechazado → borrador, para corregirlo y enviarlo otra vez. Limpia la revisión anterior; queda en la bitácora."""
    with transaction.atomic(using=_db()):
        gasto = _bloqueado(gasto)
        _exigir_suyo(gasto, usuario)
        _exigir_transicion(gasto, Estado.BORRADOR)
        campos = {"revisado_por": None, "revisado_el": None, "motivo_rechazo": "", "enviado_el": None}
        return _mover(gasto, usuario, Estado.BORRADOR, campos)


def reembolsar(gasto: Gasto, usuario, referencia: str, *, fecha: date | None = None, forma_pago: str = "") -> Gasto:
    """Aprobado → reembolsado: el total sale como una fila de djangom.pagos a quien hizo el gasto, en esta transacción, y
    queda ligada. El candado del gasto y su estado impiden pagarlo dos veces. Lo que pagó la empresa no se reembolsa."""
    referencia = _texto_requerido(referencia, "referencia", "Escribe la referencia del pago.")
    fecha = fecha or timezone.localdate()
    if fecha > timezone.localdate():
        raise ValidationError({"fecha": "El reembolso no puede ser de una fecha futura."})
    if len(referencia) > Gasto._meta.get_field("reembolso_referencia").max_length:
        raise ValidationError({"referencia": "La referencia es demasiado larga."})
    with transaction.atomic(using=_db()):
        gasto = _bloqueado(gasto)
        _exigir_transicion(gasto, Estado.REEMBOLSADO)
        if gasto.forma_pago != FormaPagoGasto.EMPLEADO:
            raise ValidationError("Lo pagó la empresa: no hay nada que reembolsar.")
        filas = pagos.registrar_pago_a_persona(
            gasto.hecho_por, gasto.total, documento=gasto, documento_texto=f"Gasto {gasto.folio}", forma_pago=forma_pago,
            fecha=fecha, referencia=referencia, notas=f"Reembolso del gasto {gasto.folio}", usuario=usuario,
            moneda=gasto.moneda, tipo_cambio=gasto.tipo_cambio,
        )  # fmt: skip
        campos = {"reembolso_referencia": referencia, "reembolso_fecha": fecha, "reembolso_forma_pago": forma_pago,
                  "reembolsado_por": usuario, "pago": filas[0]}  # fmt: skip
        return _mover(gasto, usuario, Estado.REEMBOLSADO, campos, f"Referencia {referencia}, pago {filas[0].folio}.")


def revertir_reembolso(gasto: Gasto, usuario, motivo: str) -> Gasto:
    """Revierte el pago del reembolso; el gasto vuelve a aprobado por `al_revertir_pagos`. Un histórico, sin fila en pagos,
    no se revierte: no hay dinero registrado que anular. Toma los candados en el orden de pagos.revertir: primero el pago."""
    motivo = _texto_requerido(motivo, "motivo", "Escribe el motivo del reverso.")
    if gasto.estado != Estado.REEMBOLSADO:
        raise ValidationError({ESTADO: "Este gasto no está reembolsado."})
    if gasto.pago_id is None:
        raise ValidationError("Este reembolso es histórico: su dinero no está en pagos y no hay fila que revertir.")
    pagos.revertir(gasto.pago, motivo, usuario)
    return Gasto.objects.get(pk=gasto.pk)


def al_revertir_pagos(sender, filas, motivo, usuario, **kwargs) -> None:
    """Receptor de pagos.senales.por_revertir: revertir el pago de un reembolso, venga de donde venga, regresa el gasto a
    aprobado y lo suelta, para volver a reembolsarlo o cancelarlo. La bitácora conserva el reembolso anterior."""
    folios = {f.pk: f.folio for f in filas}
    for gasto in Gasto.objects.select_for_update().filter(pago__in=folios).order_by("pk"):
        nota = f"Se revirtió el pago {folios[gasto.pago_id]}: {motivo}"
        campos = {"reembolso_referencia": "", "reembolso_fecha": None, "reembolso_forma_pago": "",
                  "reembolsado_por": None, "pago": None}  # fmt: skip
        _mover(gasto, usuario, Estado.APROBADO, campos, nota)


def cancelar(gasto: Gasto, usuario, motivo: str) -> Gasto:
    """Con motivo, desde cualquiera menos reembolsado. Libera su UUID."""
    motivo = _texto_requerido(motivo, "motivo", "Escribe el motivo de la cancelación.")
    with transaction.atomic(using=_db()):
        gasto = _bloqueado(gasto)
        _exigir_transicion(gasto, Estado.CANCELADO)
        return _mover(gasto, usuario, Estado.CANCELADO, {"motivo_cancelacion": motivo}, motivo)


def _revisar_datos_categoria(categoria: CategoriaGasto) -> None:
    categoria.nombre = (categoria.nombre or "").strip()
    categoria.fiscal = _fiscal_en_json(categoria.fiscal)
    errores = {}
    if categoria.tope is not None:
        try:
            categoria.tope = decimal_de(categoria.tope, 2, "El tope", maximo=TOPE)
        except ValidationError as error:
            errores["tope"] = error.messages
        else:
            if categoria.tope < 0:
                errores["tope"] = "El tope no puede ser negativo."
    if categoria.fiscal:
        try:
            ConfiguracionFiscal.desde_dict(categoria.fiscal)
        except (ErrorImpuestos, TypeError, AttributeError) as error:
            errores["fiscal"] = str(error)
    if errores:
        raise ValidationError(errores)
    categoria.full_clean(validate_constraints=False, validate_unique=False)
    iguales = CategoriaGasto.objects.filter(nombre__iexact=categoria.nombre, organizacion=categoria.organizacion)
    if iguales.exclude(pk=categoria.pk).exists():
        raise ValidationError({"nombre": f"Ya hay una categoría «{categoria.nombre}»."})


def _guardar_categoria(categoria: CategoriaGasto) -> None:
    try:
        with transaction.atomic(using=_db()):
            categoria.save()
    except IntegrityError:
        raise ValidationError({"nombre": f"Ya hay una categoría «{categoria.nombre}»."}) from None


def crear_categoria(usuario, datos: dict) -> CategoriaGasto:
    """En la organización activa; sin ella, para todas."""
    desconocidos = set(datos) - set(CAMPOS_CATEGORIA)
    if desconocidos:
        raise ValueError(f"Campos desconocidos: {sorted(desconocidos)}.")
    categoria = CategoriaGasto(organizacion=para_alta(usuario, exigir=False))
    for campo, valor in datos.items():
        setattr(categoria, campo, valor)
    _revisar_datos_categoria(categoria)
    with transaction.atomic(using=_db()):
        _guardar_categoria(categoria)
        registrar(categoria, usuario, Evento.CREADO)
    return categoria


def editar_categoria(categoria: CategoriaGasto, usuario, datos: dict) -> CategoriaGasto:
    """Lo que ya se envió no se revisa contra el tope nuevo."""
    desconocidos = set(datos) - set(CAMPOS_CATEGORIA)
    if desconocidos:
        raise ValueError(f"Campos desconocidos: {sorted(desconocidos)}.")
    with transaction.atomic(using=_db()):
        categoria = CategoriaGasto.objects.select_for_update().get(pk=categoria.pk)
        antes = foto(categoria, CAMPOS_CATEGORIA)
        for campo, valor in datos.items():
            setattr(categoria, campo, valor)
        _revisar_datos_categoria(categoria)
        _guardar_categoria(categoria)
        registrar(categoria, usuario, Evento.CAMPO, cambios_entre(antes, categoria, CAMPOS_CATEGORIA))
    return categoria
