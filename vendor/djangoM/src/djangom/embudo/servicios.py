"""Escritura de oportunidades: alta, edición, mover de etapa, ganar, perder, reabrir y enlazar su documento.
Todo dentro de `transaction.atomic`, con la oportunidad bloqueada, y auditado en su bitácora (djangom.auditoria).

    from djangom.embudo import servicios as embudo
    o = embudo.crear(request.user, {"titulo": "Equipo para planta", "contacto": cliente, "monto": Decimal("85000")})
    o = embudo.editar(o, request.user, {"probabilidad": 60, "cierre_estimado": date(2026, 11, 30)})
    o = embudo.mover(o, etapa, request.user)                       # perdida: motivo obligatorio
    o = embudo.perder(o, request.user, motivo, nota="Se fue con otro proveedor")
    o = embudo.ganar(o, request.user)
    o = embudo.reabrir(o, request.user)                            # vuelve a la última etapa abierta en que estuvo

Cada cambio de etapa se registra con `estado="etapa"` (el valor es la pk de la etapa), también la etapa del alta,
como el `CambioEtapa` de cimejal con etapa anterior vacía: de esos registros salen la conversión entre etapas y el
tiempo en cada una (djangom.embudo.indicadores). Errores de validación: ValidationError por campo, como full_clean.
"""

from datetime import date, datetime

from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.module_loading import import_string

from djangom.auditoria import Evento, cambios_entre, foto, registrar, registros_de
from djangom.candados import bloquear
from djangom.conf import ajuste

from .models import Etapa, MotivoPerdida, Oportunidad, TipoEtapa
from .senales import oportunidad_ganada

__all__ = [
    "CAMPOS",
    "CAMPOS_ALTA",
    "crear",
    "crear_documento",
    "editar",
    "enlazar_documento",
    "etapa_inicial",
    "ganar",
    "mover",
    "perder",
    "permiso_de_documento",
    "reabrir",
    "seguir_documento",
]

# Lo que se edita con el formulario. La etapa, el cierre y la pérdida solo cambian con mover (y sus atajos).
CAMPOS = (
    "titulo", "contacto", "persona", "responsable", "monto", "moneda", "probabilidad", "cierre_estimado", "origen",
    "notas",
)  # fmt: skip
CAMPOS_ALTA = (*CAMPOS, "etapa", "motivo_perdida", "nota_perdida", "fecha_cierre", "creado")
CAMPOS_AUDITADOS = (*CAMPOS, "etapa", "motivo_perdida", "nota_perdida", "fecha_cierre")
CAMPOS_DE_ETAPA = ("etapa", "motivo_perdida", "nota_perdida", "fecha_cierre", "probabilidad")
ESTADO = "etapa"


def _asignar(objeto, datos: dict, permitidos) -> None:
    sobran = sorted(set(datos) - set(permitidos))
    if sobran:
        raise ValueError(f"Campos que no se pueden escribir aquí: {', '.join(sobran)}.")
    for nombre, valor in datos.items():
        setattr(objeto, nombre, valor)


def etapa_inicial() -> Etapa:
    """La primera etapa abierta activa (la de entrada, por orden)."""
    etapa = Etapa.objects.filter(activa=True, tipo=TipoEtapa.ABIERTA).order_by("orden", "pk").first()
    if etapa is None:
        raise ValidationError("No hay etapas abiertas activas: configura el embudo antes de dar de alta.")
    return etapa


def _etapa_de_tipo(tipo: str) -> Etapa:
    etapa = Etapa.objects.filter(activa=True, tipo=tipo).order_by("orden", "pk").first()
    if etapa is None:
        raise ValidationError(f"No hay una etapa activa de tipo «{TipoEtapa(tipo).label}».")
    return etapa


def _ajustar_cierre(o: Oportunidad, etapa: Etapa, motivo, nota: str, fecha: date | None) -> None:
    """Lo que acompaña a la etapa: ganar o perder fija la fecha de cierre (hoy, o la dada); perder exige el motivo;
    volver a una abierta (reabrir) quita cierre, motivo y nota. Pasar de ganada a perdida (o al revés) es otro
    cierre: cambia su fecha."""
    if etapa.abierta:
        o.fecha_cierre, o.motivo_perdida, o.nota_perdida = None, None, ""
        return
    o.fecha_cierre = fecha or timezone.localdate()
    if etapa.perdida:
        if motivo is None:
            raise ValidationError({"motivo_perdida": ["Elige el motivo de la pérdida."]})
        o.motivo_perdida = motivo if isinstance(motivo, MotivoPerdida) else MotivoPerdida.objects.get(pk=motivo)
        o.nota_perdida = (nota or "").strip()
    else:
        o.motivo_perdida, o.nota_perdida = None, ""


def crear(usuario, datos: dict, *, origen: str = "") -> Oportunidad:
    """Da de alta una oportunidad con `datos` ({campo: valor} de CAMPOS_ALTA y `extra`). Sin etapa, la de entrada.

    Puede nacer cerrada (una importación de historia): ganada o perdida fija `fecha_cierre` (la dada o hoy) y
    perdida exige `motivo_perdida`. La etapa del alta queda en la bitácora como paso de estado.
    """
    with transaction.atomic():
        o = Oportunidad()
        datos = dict(datos)
        motivo, nota, cierre = (
            datos.pop("motivo_perdida", None),
            datos.pop("nota_perdida", ""),
            datos.pop("fecha_cierre", None),
        )
        _asignar(o, datos, (*CAMPOS_ALTA, "extra"))
        if o.etapa_id is None:
            o.etapa = etapa_inicial()
        o.etapa_desde = o.creado
        _ajustar_cierre(o, o.etapa, motivo, nota, cierre)
        o.full_clean()
        o.save()
        cambios = {
            k: v
            for k, v in cambios_entre(dict.fromkeys(CAMPOS_AUDITADOS), o, CAMPOS_AUDITADOS).items()
            if v[1] not in (None, "", False)
        }
        registrar(o, usuario, Evento.CREADO, cambios, estado=ESTADO, origen=origen, fecha=o.creado)
        if o.etapa.ganada:
            _avisar_ganada(o, usuario, nueva=True)
    return o


def _avisar_ganada(o: Oportunidad, usuario, *, nueva: bool) -> None:
    transaction.on_commit(
        lambda: oportunidad_ganada.send(sender=Oportunidad, oportunidad=o, usuario=usuario, nueva=nueva), robust=True
    )


def _bloquear(o: Oportunidad) -> Oportunidad:
    return bloquear(Oportunidad.objects.all()).select_related("etapa").get(pk=o.pk)


def editar(o: Oportunidad, usuario, datos: dict, *, origen: str = "") -> Oportunidad:
    """Cambia los campos de `datos` (CAMPOS y `extra`; la etapa no: eso es `mover`). Devuelve la oportunidad leída
    de la base con candado: la que llega pudo cambiarla ya un ModelForm."""
    with transaction.atomic():
        actual = _bloquear(o)
        antes = foto(actual, CAMPOS_AUDITADOS)
        _asignar(actual, datos, (*CAMPOS, "extra"))
        actual.full_clean()
        actual.save()
        registrar(actual, usuario, Evento.CAMPO, cambios_entre(antes, actual, CAMPOS_AUDITADOS), origen=origen)
    return actual


def mover(
    o: Oportunidad, etapa: Etapa, usuario, *, motivo=None, nota: str = "", fecha: date | None = None,
    probabilidad=None, cuando: datetime | None = None,
) -> Oportunidad:  # fmt: skip
    """Pasa la oportunidad a `etapa`. Perdida exige `motivo` (MotivoPerdida o su pk) y guarda `nota`; ganar o perder
    fija la fecha de cierre (`fecha` o hoy); volver a una abierta la reabre. `probabilidad` (opcional) la fija al
    llegar; si no, la que se escribió a mano se conserva. `cuando` es el momento del paso (ahora; una importación de
    historia da el suyo). Misma etapa: no hace nada. Etapa inactiva: error.

    Es lo que llama el tablero (djangom.tablero) al soltar una tarjeta, y los botones del detalle.
    """
    if not etapa.activa:
        raise ValidationError({"etapa": [f"La etapa «{etapa}» está desactivada."]})
    with transaction.atomic():
        actual = _bloquear(o)
        if actual.etapa_id == etapa.pk:
            return actual
        antes = foto(actual, CAMPOS_AUDITADOS)
        ya_ganada = actual.etapa.ganada
        actual.etapa = etapa
        actual.etapa_desde = cuando or timezone.now()
        _ajustar_cierre(actual, etapa, motivo, nota, fecha or (timezone.localdate(cuando) if cuando else None))
        if probabilidad is not None:
            actual.probabilidad = probabilidad
        actual.full_clean()
        actual.save()
        cambios = cambios_entre(antes, actual, CAMPOS_AUDITADOS)
        # La nota de una pérdida ya va en sus cambios (nota_perdida): no se repite como nota del registro.
        registrar(
            actual,
            usuario,
            Evento.ESTADO,
            cambios,
            "" if etapa.perdida else nota,
            estado=ESTADO,
            fecha=actual.etapa_desde,
        )
        if etapa.ganada and not ya_ganada:
            _avisar_ganada(actual, usuario, nueva=False)
    return actual


def ganar(o: Oportunidad, usuario, *, fecha: date | None = None, nota: str = "", cuando=None) -> Oportunidad:
    """A la primera etapa ganada activa, con cierre hoy (o `fecha`)."""
    return mover(o, _etapa_de_tipo(TipoEtapa.GANADA), usuario, fecha=fecha, nota=nota, cuando=cuando)


def perder(o: Oportunidad, usuario, motivo, *, nota: str = "", fecha: date | None = None, cuando=None) -> Oportunidad:
    """A la primera etapa perdida activa, con su motivo (obligatorio) y nota."""
    perdida = _etapa_de_tipo(TipoEtapa.PERDIDA)
    return mover(o, perdida, usuario, motivo=motivo, nota=nota, fecha=fecha, cuando=cuando)


def ultima_abierta(o: Oportunidad) -> Etapa | None:
    """La última etapa abierta y activa en que estuvo, según la bitácora (None si nunca estuvo en una)."""
    abiertas = {str(e.pk): e for e in Etapa.objects.filter(activa=True, tipo=TipoEtapa.ABIERTA)}
    pasos = (
        registros_de(Oportunidad)
        .filter(object_id=str(o.pk), estado_campo=ESTADO)
        .values_list("estado_valor", flat=True)
    )
    return next((abiertas[v] for v in pasos if v in abiertas), None)


def reabrir(o: Oportunidad, usuario, etapa: Etapa | None = None, *, nota: str = "", cuando=None) -> Oportunidad:
    """De ganada o perdida a una abierta: la dada, la última abierta en que estuvo o la de entrada. Quita la fecha de
    cierre y el motivo de la pérdida (quedan en el historial)."""
    if etapa is None:
        etapa = ultima_abierta(o) or etapa_inicial()
    if not etapa.abierta:
        raise ValidationError({"etapa": ["Para reabrir, elige una etapa abierta."]})
    if o.etapa.abierta:
        raise ValidationError("La oportunidad ya está abierta.")
    return mover(o, etapa, usuario, nota=nota, cuando=cuando)


def _modelos_de_documento() -> set[str]:
    """Los «app_label.modelo» que se pueden enlazar como documento: DJANGOM["EMBUDO_DOCUMENTOS_MODELOS"] o, sin el
    ajuste, la venta de djangom.ventas si está instalada (si no, ninguno)."""
    defecto = ["djangom_ventas.venta"] if apps.is_installed("djangom.ventas") else []
    return {m.lower() for m in ajuste("EMBUDO_DOCUMENTOS_MODELOS", defecto)}


def enlazar_documento(o: Oportunidad, usuario, documento) -> Oportunidad:
    """Apunta la oportunidad a su documento (cotización, pedido); None lo quita. Solo de los modelos de
    DJANGOM["EMBUDO_DOCUMENTOS_MODELOS"]: sin la lista, cualquier registro que el usuario viera quedaba enlazado y
    pintado en el detalle."""
    if documento is not None:
        meta = documento._meta
        if f"{meta.app_label}.{meta.model_name}" not in _modelos_de_documento():
            raise ValidationError(
                {"documento": [f"Una oportunidad no se enlaza con un registro de «{meta.verbose_name}»."]}
            )
    return _enlazar(o, usuario, documento)


def _enlazar(o: Oportunidad, usuario, documento) -> Oportunidad:
    """El enlace sin la lista blanca: lo usan `enlazar_documento` (tras revisarla) y `crear_documento` (lo que crea la
    función del propio CRM es de confianza). Privado a propósito: ninguna acción llega aquí sin pasar por la lista."""
    with transaction.atomic():
        actual = _bloquear(o)
        anterior = str(actual.documento) if actual.documento_id else None
        if documento is None:
            actual.documento_tipo, actual.documento_id = None, ""
        else:
            actual.documento_tipo = ContentType.objects.get_for_model(documento)
            actual.documento_id = str(documento.pk)
        actual.save(update_fields=["documento_tipo", "documento_id", "actualizado"])
        nuevo = str(documento) if documento is not None else None
        if anterior != nuevo:
            registrar(actual, usuario, Evento.CAMPO, {"Documento": [anterior, nuevo]})
    return actual


def seguir_documento(anterior, nuevo, usuario) -> list[Oportunidad]:
    """Las oportunidades enlazadas a `anterior` pasan a `nuevo`, cada una con candado y su cambio en la bitácora: la
    versión nueva de una cotización (ventas.nueva_version) reemplaza a la que el embudo seguía. Solo mueve lo que hoy
    apunta a `anterior`; una oportunidad que se desligó no vuelve a la cadena (coebsa 2f139db). Sin la lista de
    EMBUDO_DOCUMENTOS_MODELOS: `nuevo` es del mismo modelo que un documento ya enlazado."""
    tipo = ContentType.objects.get_for_model(anterior)
    with transaction.atomic():
        enlazadas = bloquear(Oportunidad.objects.filter(documento_tipo=tipo, documento_id=str(anterior.pk)))
        return [_enlazar(o, usuario, nuevo) for o in enlazadas.order_by("pk")]


def permiso_de_documento() -> str:
    """El permiso «modulo.nivel» que pide crear el documento, además de embudo.editar: DJANGOM["EMBUDO_PERMISO_DOCUMENTO"]
    o, sin el ajuste, ventas.editar si djangom.ventas está instalado. Vacío: sin revisión extra."""
    defecto = "ventas.editar" if apps.is_installed("djangom.ventas") else ""
    return ajuste("EMBUDO_PERMISO_DOCUMENTO", defecto) or ""


def creador_de_documento():
    """La función de DJANGOM["EMBUDO_CREAR_DOCUMENTO"] (ruta o función), o None si el proyecto no la configuró."""
    valor = ajuste("EMBUDO_CREAR_DOCUMENTO", None)
    if not valor:
        return None
    return import_string(valor) if isinstance(valor, str) else valor


def crear_documento(o: Oportunidad, usuario):
    """Llama a la función configurada `(oportunidad, usuario) -> objeto` (p. ej. la que arma la cotización en
    djangom.ventas) dentro de la misma transacción y enlaza lo que devuelve. Sin configurar: ImproperlyConfigured.

    Una oportunidad tiene un solo documento: si ya hay uno enlazado, ValidationError (un reintento o un doble clic
    creaba otra cotización). Reabrir no lo cambia: la oportunidad vuelve con la cotización que ya tenía. Para rehacerlo
    (la cotización se canceló, era de otro cliente) se quita primero con `enlazar_documento(o, usuario, None)`, una
    decisión explícita y auditada; el embudo no sabe qué estados de un documento ajeno cuentan como «muerto». Un enlace
    a un registro que ya no existe no protege nada: ahí sí se crea otro.

    Lo que devuelve la función se enlaza sin la lista de EMBUDO_DOCUMENTOS_MODELOS: es código del CRM, no una referencia
    que escribió una persona o un agente. El permiso de EMBUDO_PERMISO_DOCUMENTO lo revisa la acción.
    """
    crear_doc = creador_de_documento()
    if crear_doc is None:
        raise ImproperlyConfigured("Falta DJANGOM['EMBUDO_CREAR_DOCUMENTO'] para crear el documento.")
    with transaction.atomic():
        actual = _bloquear(o)
        existente = actual.documento if actual.documento_id else None
        if existente is not None:
            raise ValidationError(f"Esta oportunidad ya tiene su documento: «{existente}».")
        documento = crear_doc(actual, usuario)
        if documento is None:
            raise ValidationError("No se creó el documento.")
        _enlazar(actual, usuario, documento)
    return documento
