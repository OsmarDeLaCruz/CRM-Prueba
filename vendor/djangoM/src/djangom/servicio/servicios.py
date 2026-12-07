"""Escritura de tickets, en `transaction.atomic`, con el ticket bloqueado y su bitácora.

Quien no administra solo escribe en lo suyo (`_bloquear_para_escribir`), y sobre un ticket sin asignar el único camino es
`tomar`. Se revisa con la fila bloqueada porque otra persona puede tomar entre la carga y la escritura. Con `usuario=None`
escribe el sistema, y una automatización escribe con la cuenta de su regla: ninguno es una persona que se salte la cola.

La bitácora guarda valores de estado, prioridad, categoría y asignado, nunca asunto, descripción ni comentarios: pueden
venir de fuera, un comentario interno no debe verse en el historial y `auditoria.historial` no marca contaminación.
Errores de regla: ValidationError por campo.
"""

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError, router, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from djangom import contexto
from djangom.acciones.models import Evento as EventoDeAccion
from djangom.auditoria import Evento, cambios_entre, foto, registrar
from djangom.candados import bloquear
from djangom.documentos.servicios import folio as folio_de_serie

from . import reloj
from .apps import MODULO, limitado
from .models import AvisoVencimiento, Categoria, Comentario, Estado, PoliticaTiempo, Prioridad, Ticket
from .reloj import DETIENEN, FINALES, VIVOS, GrupoEstado

CAMPOS_ALTA = ("contacto", "asunto", "descripcion", "prioridad", "categoria", "asignado", "creado", "extra")
CAMPOS_EDITABLES = ("asunto", "descripcion", "categoria", "extra")
CAMPOS_AUDITADOS = (
    "contacto", "prioridad", "categoria", "estado", "asignado", "vence_respuesta", "vence_resolucion",
)  # fmt: skip
CAMPOS_ESTADO = ("nombre", "orden", "grupo", "tono", "activo")
CAMPOS_CATEGORIA = ("nombre", "orden", "activa")
CAMPOS_POLITICA = ("horas_respuesta", "horas_resolucion")
ESTADO = "estado"
EVENTO_VENCIDO = "servicio.vencido"
TEXTOS_VENCIDO = {"respuesta": "Venció el tiempo de respuesta.", "resolucion": "Venció el tiempo de resolución."}


def _asignar_campos(objeto, datos: dict, permitidos) -> None:
    sobran = sorted(set(datos) - set(permitidos))
    if sobran:
        raise ValueError(f"Campos que no se pueden escribir aquí: {', '.join(sobran)}.")
    for nombre, valor in datos.items():
        setattr(objeto, nombre, valor)


def _bloquear(t: Ticket) -> Ticket:
    return bloquear(Ticket.objects.all()).select_related("estado").get(pk=t.pk)


def puede_escribir(t: Ticket, usuario) -> bool:
    """La regla, sin lanzar nada, para decidir qué ofrece una pantalla. Lo que vale es la revisión con la fila bloqueada."""
    if usuario is None or contexto.actual().via == "automatizacion" or not limitado(usuario):
        return True
    return t.asignado_id is not None and t.asignado_id == usuario.pk


def _bloquear_para_escribir(t: Ticket, usuario) -> Ticket:
    actual = _bloquear(t)
    if not puede_escribir(actual, usuario):
        if actual.asignado_id is None and actual.estado.grupo in FINALES:
            raise ValidationError({"asignado": "Este ticket ya no está abierto y no se puede tomar: lo reabre quien administra."})
        if actual.asignado_id is None:
            raise ValidationError({"asignado": "Este ticket está en la cola: tómalo antes de escribir en él."})
        raise ValidationError({"asignado": "Este ticket ya es de otra persona."})
    return actual


def _es_de_fuera(externo: bool) -> bool:
    """Si el texto que entra se trata como de terceros: lo dice quien llama, o entró por una vía de agente."""
    ctx = contexto.actual()
    return bool(externo or ctx.es_agente or ctx.contaminado)


def estado_inicial() -> Estado:
    """El primer estado activo del grupo abierto."""
    estado = Estado.objects.filter(activo=True, grupo=GrupoEstado.ABIERTO).order_by("orden", "pk").first()
    if estado is None:
        raise ValidationError({"estado": "No hay un estado activo del grupo «Abierto»: configura los estados."})
    return estado


def politica_de(prioridad: str) -> PoliticaTiempo | None:
    return PoliticaTiempo.objects.filter(prioridad=prioridad).first()


def _fijar_vencimientos(t: Ticket) -> None:
    politica = politica_de(t.prioridad)
    t.vence_respuesta = reloj.vencimiento(t.creado, politica and politica.horas_respuesta, t.pausa_segundos)
    t.vence_resolucion = reloj.vencimiento(t.creado, politica and politica.horas_resolucion, t.pausa_segundos)


def crear(usuario, datos: dict, *, externo: bool = False, origen: str = "") -> Ticket:
    """Da de alta un ticket con `datos` (CAMPOS_ALTA) en el estado inicial, con folio y vencimientos de su política.
    `externo`: asunto y descripción vienen de fuera del CRM (un formulario público, un correo)."""
    with transaction.atomic():
        t = Ticket(creado_por=usuario)
        _asignar_campos(t, datos, CAMPOS_ALTA)
        t.estado = estado_inicial()
        t.contaminado = _es_de_fuera(externo)
        t.folio = folio_de_serie("SERVICIO_SERIE", "tickets", "SERVICIO_PREFIJO", "TKT-", timezone.localtime(t.creado))
        _fijar_vencimientos(t)
        t.full_clean()
        t.save()
        cambios = cambios_entre(dict.fromkeys(CAMPOS_AUDITADOS), t, CAMPOS_AUDITADOS)
        registrar(t, usuario, Evento.CREADO, cambios, estado=ESTADO, origen=origen, fecha=t.creado)
    return t


def editar(t: Ticket, usuario, datos: dict, *, origen: str = "") -> Ticket:
    """Cambia CAMPOS_EDITABLES. Lo contaminado sigue así aunque lo edite una persona: pudo conservar parte del texto."""
    with transaction.atomic():
        actual = _bloquear_para_escribir(t, usuario)
        antes = foto(actual, CAMPOS_AUDITADOS)
        texto_antes = (actual.asunto, actual.descripcion)
        _asignar_campos(actual, datos, CAMPOS_EDITABLES)
        actual.full_clean()
        cambio_texto = texto_antes != (actual.asunto, actual.descripcion)
        actual.contaminado = actual.contaminado or (cambio_texto and _es_de_fuera(False))
        actual.save()
        nota = "Se editó el asunto o la descripción." if cambio_texto else ""
        registrar(actual, usuario, Evento.CAMPO, cambios_entre(antes, actual, CAMPOS_AUDITADOS), nota, origen=origen)
    return actual


def asignables():
    """Usuarios activos que ven el módulo: a nadie más se le puede asignar un ticket."""
    from djangom.permisos import registro
    from djangom.permisos.nucleo import APP

    Usuario = get_user_model()
    codigo = f"ver_{MODULO}"
    condicion = (
        Q(is_superuser=True)
        | Q(groups__permissions__content_type__app_label=APP, groups__permissions__codename=codigo)
        | Q(user_permissions__content_type__app_label=APP, user_permissions__codename=codigo)
    )
    todo = [rol.nombre for rol in registro.roles.values() if rol.todo]
    if todo:
        condicion |= Q(groups__name__in=todo)
    candidatos = Usuario._default_manager.filter(condicion, is_active=True).values("pk")
    return Usuario._default_manager.filter(pk__in=candidatos).order_by(Usuario.USERNAME_FIELD)


def asignar(t: Ticket, asignado, usuario, *, origen: str = "") -> Ticket:
    """Asigna, o quita la asignación con None."""
    with transaction.atomic():
        actual = _bloquear_para_escribir(t, usuario)
        if asignado is not None and not asignables().filter(pk=asignado.pk).exists():
            raise ValidationError({"asignado": "Esa persona no existe o no puede atender tickets."})
        antes = foto(actual, ["asignado"])
        actual.asignado = asignado
        actual.save()
        registrar(actual, usuario, Evento.CAMPO, cambios_entre(antes, actual, ["asignado"]), origen=origen)
    return actual


def tomar(t: Ticket, usuario, *, origen: str = "") -> Ticket:
    """Asigna a `usuario` un ticket vivo sin asignar. Decide un UPDATE condicionado, no una lectura previa: de dos a la vez
    gana uno, también en SQLite, donde select_for_update no bloquea. `asignado` se filtra directo sobre la fila, sin join: con
    un join, Django metería a Ticket en un subquery que en Postgres se evalúa con la foto vieja y dejaría ganar a los dos. El
    subquery de `vivos` solo lee el catálogo de estados."""
    if not asignables().filter(pk=usuario.pk).exists():
        raise ValidationError({"asignado": "Tu usuario no puede atender tickets."})
    vivos = Estado.objects.filter(grupo__in=VIVOS)
    with transaction.atomic(using=router.db_for_write(Ticket)):
        ganado = Ticket.objects.filter(pk=t.pk, asignado__isnull=True, estado__in=vivos).update(asignado=usuario)
        actual = _bloquear(t)
        if not ganado:
            if actual.asignado_id == usuario.pk:
                raise ValidationError({"asignado": "Este ticket ya es tuyo."})
            if actual.asignado_id is not None:
                raise ValidationError({"asignado": "Otra persona ya tomó este ticket."})
            raise ValidationError({"estado": "Este ticket ya no está abierto: no se puede tomar."})
        registrar(actual, usuario, Evento.CAMPO, cambios_entre({"asignado": None}, actual, ["asignado"]), origen=origen)
    return actual


def transicion_permitida(de: str, a: str) -> bool:
    """Un ticket vivo va a cualquier estado; uno resuelto solo a otro final; uno cerrado solo a otro cerrado. Volver a
    trabajarlo es `reabrir`, que deja rastro propio."""
    if de not in FINALES:
        return True
    return a in FINALES if de == GrupoEstado.RESUELTO else a == GrupoEstado.CERRADO


def _mover_reloj(t: Ticket, grupo: str, ahora) -> None:
    if grupo in DETIENEN:
        t.detenido_desde = t.detenido_desde or ahora
    elif t.detenido_desde is not None:
        t.vence_respuesta = reloj.recorrer(t.vence_respuesta, t.detenido_desde, ahora)
        t.vence_resolucion = reloj.recorrer(t.vence_resolucion, t.detenido_desde, ahora)
        t.pausa_segundos += int((ahora - t.detenido_desde).total_seconds())
        t.detenido_desde = None


def _pasar_a(t: Ticket, estado: Estado, usuario, nota: str, origen: str) -> None:
    """Lo común a cambiar de estado y reabrir. Primero el reloj: los segundos de resolución dependen de la pausa que
    queda abierta."""
    ahora = timezone.now()
    antes = foto(t, CAMPOS_AUDITADOS)
    t.estado = estado
    _mover_reloj(t, estado.grupo, ahora)
    if estado.grupo == GrupoEstado.RESUELTO:
        t.resuelto_en = t.resuelto_en or ahora
        if t.segundos_resolucion is None:
            t.segundos_resolucion = reloj.transcurrido(t.creado, ahora, t.pausa_segundos, t.detenido_desde)
    elif estado.grupo == GrupoEstado.CERRADO:
        t.cerrado_en = t.cerrado_en or ahora
    else:
        t.resuelto_en, t.cerrado_en, t.segundos_resolucion = None, None, None
    t.save()
    cambios = cambios_entre(antes, t, CAMPOS_AUDITADOS)
    registrar(t, usuario, Evento.ESTADO, cambios, nota, estado=ESTADO, origen=origen, fecha=ahora)


def cambiar_estado(t: Ticket, estado: Estado, usuario, *, nota: str = "", origen: str = "") -> Ticket:
    """Pasa el ticket a `estado`. Entrar a espera detiene el reloj y salir de ella recorre los vencimientos."""
    with transaction.atomic():
        actual = _bloquear_para_escribir(t, usuario)
        if estado.pk == actual.estado_id:
            return actual
        if not estado.activo:
            raise ValidationError({"estado": "Ese estado ya no está activo."})
        if not transicion_permitida(actual.estado.grupo, estado.grupo):
            raise ValidationError(
                {"estado": f"Un ticket en «{actual.estado}» no pasa a «{estado}»: primero se reabre."}
            )
        _pasar_a(actual, estado, usuario, nota, origen)
    return actual


def reabrir(t: Ticket, usuario, *, estado: Estado | None = None, motivo: str = "", origen: str = "") -> Ticket:
    """Vuelve a trabajar un ticket resuelto o cerrado. El tiempo que estuvo final no cuenta: es otra pausa."""
    with transaction.atomic():
        actual = _bloquear_para_escribir(t, usuario)
        if not actual.estado.final:
            raise ValidationError({"estado": "Solo se reabre un ticket resuelto o cerrado."})
        destino = estado or estado_inicial()
        if not destino.activo or destino.final:
            raise ValidationError({"estado": "Se reabre a un estado activo que no sea final."})
        _pasar_a(actual, destino, usuario, motivo, origen)
    return actual


def cambiar_prioridad(t: Ticket, prioridad: str, usuario, *, origen: str = "") -> Ticket:
    """Cambia la prioridad y recalcula desde el alta con la política nueva, sin contar las pausas. Lo ya respondido
    conserva su vencimiento de respuesta y un ticket final, los dos."""
    if prioridad not in Prioridad.values:
        raise ValidationError({"prioridad": "Prioridad desconocida."})
    with transaction.atomic():
        actual = _bloquear_para_escribir(t, usuario)
        antes = foto(actual, CAMPOS_AUDITADOS)
        actual.prioridad = prioridad
        if not actual.estado.final:
            respuesta = actual.vence_respuesta
            _fijar_vencimientos(actual)
            if actual.primera_respuesta is not None:
                actual.vence_respuesta = respuesta
        actual.save()
        registrar(actual, usuario, Evento.CAMPO, cambios_entre(antes, actual, CAMPOS_AUDITADOS), origen=origen)
    return actual


def comentar(
    t: Ticket, usuario, texto: str, *, publico: bool = False, externo: bool = False, autor_externo: str = "",
    origen: str = "",
) -> Comentario:  # fmt: skip
    """Agrega un comentario. Todo público se marca contaminado: se lee por la vía externa junto con lo del cliente. El
    primero público nuestro (no `externo`) es la primera respuesta. Un ticket cerrado se reabre antes de comentar."""
    texto = (texto or "").strip()
    if not texto:
        raise ValidationError({"texto": "Escribe el comentario."})
    if externo and not publico:
        raise ValidationError({"publico": "Lo que escribe el cliente es público."})
    with transaction.atomic():
        actual = _bloquear_para_escribir(t, usuario)
        if actual.estado.grupo == GrupoEstado.CERRADO:
            raise ValidationError({"texto": "El ticket está cerrado: reábrelo para comentar."})
        ahora = timezone.now()
        comentario = Comentario.objects.create(
            ticket=actual, autor=usuario, autor_externo=autor_externo.strip() if externo else "", texto=texto,
            publico=publico, externo=externo, contaminado=publico or _es_de_fuera(externo), creado=ahora,
        )  # fmt: skip
        if publico and not externo and actual.primera_respuesta is None:
            actual.primera_respuesta = ahora
            actual.segundos_respuesta = reloj.transcurrido(
                actual.creado, ahora, actual.pausa_segundos, actual.detenido_desde
            )
        actual.save()
        tipo = "externo" if externo else ("público" if publico else "interno")
        nota = f"Comentario {tipo} n.º {comentario.pk}."
        registrar(actual, usuario, Evento.NOTA, nota=nota, origen=origen, fecha=ahora)
    return comentario


def _vencidos_sin_aviso(tipo: str, ahora):
    campo = reloj.TIPOS[tipo]
    avisado = AvisoVencimiento.objects.filter(ticket=OuterRef("pk"), tipo=tipo, vence=OuterRef(campo))
    return Ticket.objects.filter(reloj.q_vencido(tipo, ahora)).filter(~Exists(avisado)).order_by("pk")


def publicar_vencidos(*, ahora=None, simular: bool = False) -> dict:
    """Publica `servicio.vencido` una sola vez por ticket, tipo y fecha de vencimiento. Cada ticket va en su transacción:
    un error a media corrida no repite lo ya publicado. Con `simular` solo cuenta."""
    ahora = ahora or timezone.now()
    resultado = {"respuesta": 0, "resolucion": 0, "publicados": 0}
    tipo_ticket = ContentType.objects.get_for_model(Ticket)
    for tipo, campo in reloj.TIPOS.items():
        for t in _vencidos_sin_aviso(tipo, ahora).iterator():
            if simular or _publicar_vencido(t, tipo, getattr(t, campo), tipo_ticket):
                resultado[tipo] += 1
                resultado["publicados"] += 1
    return resultado


def _publicar_vencido(t: Ticket, tipo: str, vence, tipo_ticket: ContentType) -> bool:
    try:
        with transaction.atomic():
            AvisoVencimiento.objects.create(ticket=t, tipo=tipo, vence=vence)
            EventoDeAccion.objects.create(
                nombre=EVENTO_VENCIDO, content_type=tipo_ticket, object_id=str(t.pk),
                datos={"accion": None, "salida": {
                    "id": t.pk, "folio": t.folio, "tipo": tipo, "vence": vence.isoformat(),
                    "prioridad": t.prioridad, "asignado": t.asignado_id,
                }},
            )  # fmt: skip
            registrar(t, None, Evento.NOTA, nota=TEXTOS_VENCIDO[tipo])
    except IntegrityError:  # otra corrida lo publicó entre la consulta y aquí
        return False
    return True


def _guardar_catalogo(objeto, usuario, datos: dict, campos) -> None:
    antes = foto(objeto, campos) if objeto.pk else None
    _asignar_campos(objeto, datos, campos)
    objeto.full_clean()
    objeto.save()
    if antes is None:
        registrar(objeto, usuario, Evento.CREADO, cambios_entre(dict.fromkeys(campos), objeto, campos))
    else:
        registrar(objeto, usuario, Evento.CAMPO, cambios_entre(antes, objeto, campos))


def guardar_estado(usuario, datos: dict, estado: Estado | None = None) -> Estado:
    """Alta o cambio de un estado. Se desactiva con `activo`; nunca se borra."""
    estado = estado or Estado()
    with transaction.atomic():
        _guardar_catalogo(estado, usuario, datos, CAMPOS_ESTADO)
    return estado


def guardar_categoria(usuario, datos: dict, categoria: Categoria | None = None) -> Categoria:
    categoria = categoria or Categoria()
    with transaction.atomic():
        _guardar_catalogo(categoria, usuario, datos, CAMPOS_CATEGORIA)
    return categoria


def fijar_politica(usuario, prioridad: str, horas_respuesta: int, horas_resolucion: int) -> PoliticaTiempo:
    """Crea o cambia las horas de una prioridad. Rige para los tickets nuevos y los que cambien de prioridad."""
    with transaction.atomic():
        politica = politica_de(prioridad) or PoliticaTiempo(prioridad=prioridad)
        antes = foto(politica, CAMPOS_POLITICA) if politica.pk else dict.fromkeys(CAMPOS_POLITICA)
        politica.horas_respuesta, politica.horas_resolucion = horas_respuesta, horas_resolucion
        politica.full_clean()
        politica.save()
        registrar(politica, usuario, Evento.CAMPO, cambios_entre(antes, politica, CAMPOS_POLITICA))
    return politica
