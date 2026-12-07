"""Escrituras del CRM: oportunidades (djangom.embudo con su ficha COEBSA), seguimientos, catálogos del embudo y el enlace
con las cotizaciones.

Una cotización pertenece a una oportunidad (`Cotizacion.oportunidad`): sus versiones y copias comparten la misma, y
`Oportunidad.documento` apunta a la que el CRM muestra. La oportunidad que nace sola de una cotización lleva
`extra[AUTOMATICA]` y sigue sus datos mientras esté abierta; la capturada a mano conserva los suyos.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.embudo import servicios as embudo
from djangom.embudo.models import Etapa, MotivoPerdida, Oportunidad, TipoEtapa
from djangom.ventas.models import Venta

from .models import Cotizacion, EstadoCotizacion, FichaOportunidad, ProximaAccion, ResultadoSeguimiento

E = EstadoCotizacion
AUTOMATICA = "de_cotizacion"


def crear_oportunidad(usuario, *, razon_social, datos: dict, ficha: dict | None = None) -> Oportunidad:
    """Oportunidad de djangom.embudo (`datos`: titulo, contacto, monto, moneda, etapa, cierre_estimado, probabilidad,
    responsable…) con su ficha COEBSA (`ficha`: categoria_forecast, disponibilidad, proxima_accion…)."""
    with transaction.atomic():
        oportunidad = embudo.crear(usuario, {"responsable": usuario, **datos})
        FichaOportunidad.objects.create(oportunidad=oportunidad, razon_social=razon_social, **(ficha or {}))
    return oportunidad


CAMPOS_FICHA = ("categoria_forecast", "disponibilidad", "proxima_accion", "fecha_proxima_accion")


def editar_oportunidad(oportunidad: Oportunidad, usuario, *, datos: dict | None = None, ficha: dict | None = None):
    """Cambia la oportunidad (`datos`, por djangom.embudo.editar: título, monto, moneda, cierre, probabilidad, notas)
    y su ficha COEBSA (`ficha`: categoría, disponibilidad, próxima acción). La etapa no: eso es embudo.mover."""
    with transaction.atomic():
        if datos:
            oportunidad = embudo.editar(oportunidad, usuario, datos)
        if ficha:
            actual = FichaOportunidad.objects.select_for_update().get(pk=oportunidad.pk)
            antes = foto(actual, CAMPOS_FICHA)
            for campo, valor in ficha.items():
                if campo not in CAMPOS_FICHA:
                    raise ValueError(f"La ficha no escribe «{campo}».")
                setattr(actual, campo, valor)
            actual.full_clean()
            actual.save()
            cambios = {
                str(FichaOportunidad._meta.get_field(k).verbose_name).capitalize(): v
                for k, v in cambios_entre(antes, actual, CAMPOS_FICHA).items()
            }
            if cambios:
                registrar(oportunidad, usuario, Evento.CAMPO, cambios)
    return oportunidad


def registrar_seguimiento(oportunidad: Oportunidad, usuario, *, tipo: str, descripcion: str, resultado=None,
                          proxima_accion: str = "", fecha_proxima_accion=None):  # fmt: skip
    """Un seguimiento es una actividad de djangom.actividades ya hecha sobre la oportunidad, con el resultado del
    catálogo en `extra["resultado"]`. Cierra la próxima acción pendiente (queda encadenada como `anterior`), agenda la
    siguiente si se da y la copia a la ficha, que es de donde leen el CRM y el aviso de vencidas."""
    from djangom.actividades import servicios as actividades
    from djangom.actividades.models import Actividad, Estado

    descripcion = (descripcion or "").strip()
    if not descripcion:
        raise ValidationError({"descripcion": "Escribe qué pasó."})
    proxima_accion = (proxima_accion or "").strip()
    if bool(proxima_accion) != bool(fecha_proxima_accion):
        raise ValidationError({"fecha_proxima_accion": "La próxima acción lleva texto y fecha."})
    if fecha_proxima_accion and fecha_proxima_accion < timezone.localdate():
        raise ValidationError({"fecha_proxima_accion": "La fecha de la próxima acción no puede ser pasada."})
    with transaction.atomic():
        pendientes = list(actividades.del_objeto(oportunidad, Actividad.objects.filter(estado=Estado.PENDIENTE)))
        extra = {"seguimiento": True}
        if resultado is not None:
            extra |= {"resultado": resultado.pk, "resultado_nombre": resultado.nombre}
        seguimiento = actividades.crear(
            usuario, titulo=descripcion[:200], notas=descripcion, tipo=tipo, vence=timezone.localdate(),
            objeto=oportunidad, anterior=pendientes[0] if pendientes else None, extra=extra,
        )  # fmt: skip
        for p in pendientes:
            actividades.completar(p, usuario, f"Atendida en el seguimiento: {descripcion[:150]}")
        siguiente = {"titulo": proxima_accion, "vence": fecha_proxima_accion} if proxima_accion else None
        actividades.completar(seguimiento, usuario, descripcion, siguiente=siguiente)
        editar_oportunidad(oportunidad, usuario, ficha={"proxima_accion": proxima_accion,
                                                        "fecha_proxima_accion": fecha_proxima_accion})  # fmt: skip
    return seguimiento


def oportunidad_de(cotizacion: Cotizacion) -> Oportunidad | None:
    """La oportunidad de la cotización. Sin `Cotizacion.oportunidad`, la que la tenga como documento: lo ligado antes
    de existir el campo, mientras no se corra `ligar_cotizaciones`."""
    if cotizacion.oportunidad_id:
        return cotizacion.oportunidad
    tipo = ContentType.objects.get_for_model(Venta)
    return Oportunidad.objects.filter(documento_tipo=tipo, documento_id=str(cotizacion.venta_id)).order_by("pk").first()


def _es_automatica(oportunidad: Oportunidad) -> bool:
    return bool(oportunidad.extra.get(AUTOMATICA))


def _muestra(oportunidad: Oportunidad, cotizacion: Cotizacion) -> bool:
    tipo = ContentType.objects.get_for_model(Venta)
    return oportunidad.documento_tipo_id == tipo.pk and oportunidad.documento_id == str(cotizacion.venta_id)


def anotar(cotizacion: Cotizacion, oportunidad: Oportunidad | None) -> None:
    if cotizacion.oportunidad_id != getattr(oportunidad, "pk", None):
        Cotizacion.objects.filter(pk=cotizacion.pk).update(oportunidad=oportunidad)
    cotizacion.oportunidad = oportunidad


def _mostrar(cotizacion: Cotizacion, oportunidad: Oportunidad, usuario) -> Oportunidad:
    """La oportunidad pasa a mostrar esta cotización, que le pertenece."""
    oportunidad = embudo.enlazar_documento(oportunidad, usuario, cotizacion.venta)
    anotar(cotizacion, oportunidad)
    return oportunidad


def _datos_de(cotizacion: Cotizacion) -> dict:
    """Lo que la oportunidad toma de su cotización. El monto va sin impuestos, como la venta por marca de `crm.importes`."""
    venta = Venta.objects.select_related("cliente", "vendedor").get(pk=cotizacion.venta_id)
    return {"contacto": venta.cliente, "responsable": venta.vendedor, "monto": venta.subtotal - venta.descuento,
            "moneda": venta.moneda, "cierre_estimado": venta.vigencia}  # fmt: skip


def crear_de(cotizacion: Cotizacion, usuario) -> Oportunidad | None:
    """La oportunidad nueva de una cotización. None si el embudo no tiene etapa de entrada: la falta de configuración
    del CRM no impide cotizar."""
    if not Etapa.objects.filter(activa=True, tipo=TipoEtapa.ABIERTA).exists():
        return None
    datos = {k: v for k, v in _datos_de(cotizacion).items() if v is not None}
    oportunidad = crear_oportunidad(usuario, razon_social=cotizacion.razon_social, datos={
        "titulo": f"Cotización {cotizacion.folio_base}", "extra": {AUTOMATICA: True}, **datos,
    })  # fmt: skip
    return _mostrar(cotizacion, oportunidad, usuario)


def _seguir(oportunidad: Oportunidad, cotizacion: Cotizacion, usuario) -> None:
    """La oportunidad automática y abierta copia los datos de la cotización que muestra; un cierre no se reescribe."""
    if not (_es_automatica(oportunidad) and oportunidad.etapa.abierta and _muestra(oportunidad, cotizacion)):
        return
    datos = _datos_de(cotizacion)
    if datos["responsable"] is None:
        del datos["responsable"]
    cambios = {k: v for k, v in datos.items() if getattr(oportunidad, k) != v}
    if cambios:
        embudo.editar(oportunidad, usuario, cambios)


def _soltar(oportunidad: Oportunidad, cotizacion: Cotizacion, usuario) -> None:
    if _muestra(oportunidad, cotizacion):
        embudo.enlazar_documento(oportunidad, usuario, None)
    anotar(cotizacion, None)


def al_guardar(cotizacion: Cotizacion, usuario, *, nueva: bool, elegida=None, copia_de: Cotizacion | None = None,
               crear: bool = True) -> None:  # fmt: skip
    """Toda cotización guardada queda en el CRM sin capturar dos veces: con la oportunidad `elegida` (pk), la de su
    versión anterior o la de la cotización que copia, o una nueva (solo con `crear`; sin él queda sin oportunidad y la
    abre el siguiente guardado que sí la cree)."""
    cliente = cotizacion.venta.cliente_id
    if nueva:
        padre = cotizacion.padre
        previa = Oportunidad.objects.filter(pk=elegida, contacto_id=cliente).first() if elegida else None
        if previa is not None:
            _mostrar(cotizacion, previa, usuario)
            return
        origen = padre or copia_de
        previa = oportunidad_de(origen) if origen else None
        if previa is None:
            if crear:
                crear_de(cotizacion, usuario)
            return
        if padre is not None and _muestra(previa, padre):
            _mostrar(cotizacion, previa, usuario)
        else:
            anotar(cotizacion, previa)
        return
    actual = oportunidad_de(cotizacion)
    if actual is None:
        if crear:
            crear_de(cotizacion, usuario)
        return
    if actual.contacto_id != cliente:
        hermanas = Cotizacion.objects.filter(oportunidad=actual).exclude(pk=cotizacion.pk).exclude(estado=E.REEMPLAZADA)
        la_sigue = _es_automatica(actual) and actual.etapa.abierta and _muestra(actual, cotizacion)
        if not la_sigue or hermanas.exists():
            _soltar(actual, cotizacion, usuario)
            if crear:
                crear_de(cotizacion, usuario)
            return
    anotar(cotizacion, actual)
    _seguir(actual, cotizacion, usuario)


def al_aceptar(cotizacion: Cotizacion, usuario, *, fecha=None) -> Oportunidad | None:
    """La oportunidad de la cotización aceptada queda ganada y la muestra. Si ya la ganó otra cotización aceptada (una
    copia que también se vendió), esta es otra venta y lleva la suya."""
    actual = oportunidad_de(cotizacion)
    if actual is not None and actual.etapa.ganada:
        otras = Cotizacion.objects.filter(oportunidad=actual, estado=E.ACEPTADA).exclude(pk=cotizacion.pk)
        if otras.exists():
            actual = None
    if actual is None:
        actual = crear_de(cotizacion, usuario)
        if actual is None:
            return None
    else:
        actual = _mostrar(cotizacion, actual, usuario)
        _seguir(actual, cotizacion, usuario)
    tipo = ContentType.objects.get_for_model(Venta)
    # Datos de antes pueden traer el mismo documento en más de una oportunidad.
    ligadas = Oportunidad.objects.filter(documento_tipo=tipo, documento_id=str(cotizacion.venta_id))
    nota = f"Cotización {cotizacion.folio} aceptada"
    # Sin etapa ganada activa no se bloquea la aceptación, que ya mueve inventario y documentos.
    if Etapa.objects.filter(activa=True, tipo=TipoEtapa.GANADA).exists():
        for oportunidad in ligadas.select_related("etapa"):
            if not oportunidad.etapa.ganada:
                embudo.ganar(oportunidad, usuario, fecha=fecha, nota=nota)
    return Oportunidad.objects.select_related("etapa").get(pk=actual.pk)


def _sin_historia(oportunidad: Oportunidad) -> bool:
    from djangom.actividades.models import Actividad
    from djangom.actividades.servicios import del_objeto
    from djangom.adjuntos import servicios as adjuntos

    ficha = FichaOportunidad.objects.filter(pk=oportunidad.pk).first()
    return not (del_objeto(oportunidad, Actividad.objects.all()).exists() or adjuntos.adjuntos_de(oportunidad).exists()
                or (ficha is not None and ficha.proxima_accion))  # fmt: skip


def ligar_cotizacion(oportunidad: Oportunidad, usuario, cotizacion: Cotizacion | None) -> Oportunidad:
    """Liga la oportunidad con una cotización del mismo cliente (el documento del embudo es su Venta); None la
    desliga con todas las que le pertenecen, versiones y copias, que nada en la oportunidad deja desligar después. Si la cotización ya traía la oportunidad automática, sin historia, esta la sustituye para no dejar dos."""
    with transaction.atomic():
        if cotizacion is None:
            Cotizacion.objects.filter(oportunidad=oportunidad).update(oportunidad=None)
            return embudo.enlazar_documento(oportunidad, usuario, None)
        if cotizacion.venta.cliente_id != oportunidad.contacto_id:
            raise ValidationError("La cotización es de otro cliente.")
        if cotizacion.estado == EstadoCotizacion.REEMPLAZADA:
            raise ValidationError("Esa cotización ya tiene otra versión: liga la vigente.")
        otra = oportunidad_de(cotizacion)
        if otra is not None and otra.pk != oportunidad.pk:
            if not (_es_automatica(otra) and otra.etapa.abierta and _sin_historia(otra)):
                raise ValidationError(f"La cotización {cotizacion.folio} ya está en la oportunidad «{otra}»: "
                                      "desligala ahí primero.")  # fmt: skip
            Cotizacion.objects.filter(oportunidad=otra).update(oportunidad=oportunidad)
            registrar(oportunidad, usuario, Evento.NOTA, nota=f"Sustituye a la oportunidad automática «{otra}»")
            otra.delete()
        return _mostrar(cotizacion, oportunidad, usuario)


def guardar_etapa(etapa, usuario, datos: dict):
    """Alta o edición de una etapa del embudo (djangom.embudo.Etapa: nombre, orden, probabilidad, tipo, tono, activa).
    Sin orden en el alta, va al final."""
    campos = ("nombre", "orden", "probabilidad", "tipo", "tono", "activa")
    with transaction.atomic():
        nueva = etapa is None
        if datos.get("orden") is None:
            datos = {k: v for k, v in datos.items() if k != "orden"}
        if nueva:
            etapa = Etapa()
            if "orden" not in datos:
                ultimo = Etapa.objects.order_by("-orden").values_list("orden", flat=True).first()
                datos = {**datos, "orden": (ultimo or 0) + 1}
        antes = foto(etapa, campos)
        for campo, valor in datos.items():
            if campo not in campos:
                raise ValueError(f"La etapa no escribe «{campo}».")
            setattr(etapa, campo, valor)
        etapa.full_clean()
        etapa.save()
        registrar(etapa, usuario, Evento.CREADO if nueva else Evento.CAMPO, cambios_entre(antes, etapa, campos))
    return etapa


def eliminar_etapa(etapa, usuario) -> None:
    """Solo se borra una etapa sin oportunidades; con historia se desactiva."""
    with transaction.atomic():
        if etapa.oportunidades.exists():
            raise ValidationError("No se puede eliminar: hay oportunidades en esta etapa. Desactívala.")
        registrar(etapa, usuario, Evento.NOTA, nota=f"Etapa «{etapa}» eliminada")
        etapa.delete()


def guardar_resultado(resultado: ResultadoSeguimiento | None, usuario, datos: dict) -> ResultadoSeguimiento:
    campos = ("nombre", "orden", "activo")
    with transaction.atomic():
        nuevo = resultado is None
        resultado = resultado or ResultadoSeguimiento()
        antes = foto(resultado, campos)
        for campo, valor in datos.items():
            if campo not in campos:
                raise ValueError(f"El resultado no escribe «{campo}».")
            setattr(resultado, campo, valor.strip() if isinstance(valor, str) else valor)
        duplicado = ResultadoSeguimiento.objects.filter(nombre__iexact=resultado.nombre).exclude(pk=resultado.pk)
        if duplicado.exists():
            raise ValidationError({"nombre": "Ese resultado ya existe."})
        resultado.full_clean()
        resultado.save()
        registrar(resultado, usuario, Evento.CREADO if nuevo else Evento.CAMPO, cambios_entre(antes, resultado, campos))
    return resultado


def eliminar_resultado(resultado: ResultadoSeguimiento, usuario) -> None:
    """Solo se borra un resultado que ningún seguimiento usa; si no, se desactiva."""
    from djangom.actividades.models import Actividad

    with transaction.atomic():
        if Actividad.objects.filter(extra__resultado=resultado.pk).exists():
            raise ValidationError("No se puede eliminar: hay seguimientos con este resultado. Desactívalo.")
        registrar(resultado, usuario, Evento.NOTA, nota=f"Resultado «{resultado}» eliminado")
        resultado.delete()


def guardar_motivo_perdida(motivo: MotivoPerdida | None, usuario, datos: dict) -> MotivoPerdida:
    """Alta o edición de un motivo de pérdida (el catálogo de djangom.embudo que se elige al perder una oportunidad)."""
    campos = ("nombre", "orden", "activo")
    with transaction.atomic():
        nuevo = motivo is None
        motivo = motivo or MotivoPerdida()
        antes = foto(motivo, campos)
        for campo, valor in datos.items():
            if campo not in campos:
                raise ValueError(f"El motivo de pérdida no escribe «{campo}».")
            setattr(motivo, campo, valor.strip() if isinstance(valor, str) else valor)
        motivo.nombre = " ".join((motivo.nombre or "").split())
        if MotivoPerdida.objects.filter(nombre__iexact=motivo.nombre).exclude(pk=motivo.pk).exists():
            raise ValidationError({"nombre": "Ese motivo ya existe."})
        motivo.full_clean()
        motivo.save()
        registrar(motivo, usuario, Evento.CREADO if nuevo else Evento.CAMPO, cambios_entre(antes, motivo, campos))
    return motivo


def eliminar_motivo_perdida(motivo: MotivoPerdida, usuario) -> None:
    """Solo se borra un motivo que ninguna oportunidad perdida usa; si no, se desactiva."""
    with transaction.atomic():
        if Oportunidad.objects.filter(motivo_perdida=motivo).exists():
            raise ValidationError("No se puede eliminar: hay oportunidades perdidas con este motivo. Desactívalo.")
        registrar(motivo, usuario, Evento.NOTA, nota=f"Motivo de pérdida «{motivo}» eliminado")
        motivo.delete()


def guardar_proxima_accion(accion: ProximaAccion | None, usuario, datos: dict) -> ProximaAccion:
    campos = ("nombre", "orden", "activo")
    with transaction.atomic():
        nueva = accion is None
        accion = accion or ProximaAccion()
        antes = foto(accion, campos)
        for campo, valor in datos.items():
            if campo not in campos:
                raise ValueError(f"La próxima acción no escribe «{campo}».")
            setattr(accion, campo, valor.strip() if isinstance(valor, str) else valor)
        if ProximaAccion.objects.filter(nombre__iexact=accion.nombre).exclude(pk=accion.pk).exists():
            raise ValidationError({"nombre": "Esa próxima acción ya existe."})
        accion.full_clean()
        accion.save()
        registrar(accion, usuario, Evento.CREADO if nueva else Evento.CAMPO, cambios_entre(antes, accion, campos))
    return accion


def eliminar_proxima_accion(accion: ProximaAccion, usuario) -> None:
    """La ficha guarda el texto, no la opción: se borra solo si ninguna oportunidad lo tiene; si no, se desactiva."""
    with transaction.atomic():
        if FichaOportunidad.objects.filter(proxima_accion=accion.nombre).exists():
            raise ValidationError("No se puede eliminar: hay oportunidades con esta próxima acción. Desactívala.")
        registrar(accion, usuario, Evento.NOTA, nota=f"Próxima acción «{accion}» eliminada")
        accion.delete()
